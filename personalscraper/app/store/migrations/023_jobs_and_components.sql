-- The scheduled jobs, the maintenance runs and the component watch (K8, DESIGN § 2.11).
--
-- ``run_request``        the kind widened: ``maintenance`` (a live maintenance write, in the pipeline's
--                        lane) and ``job`` (a scheduled job, or a read-only or dry maintenance action, in
--                        the jobs lane). SQLite cannot alter a ``CHECK``, so the table is rebuilt as 013
--                        rebuilt it: the new one is created, every row copied column for column, the old
--                        one dropped (its ``run_request_state_asked`` index goes with it), the new one
--                        renamed and the index created again. What a new kind was asked goes in
--                        ``options_json``. Nothing references ``run_request``.
-- ``schedule_state``     where each scheduled job stands: the last boundary handled, and the last ask.
-- ``component_state``    what the watch last saw of each service and dependency. ``state`` and ``since``
--                        are NULL while a component has only failed looks, too few to call it offline.
-- ``configuration_boot`` the digests of what each long-running process loaded when it started.
--
-- Times are epoch ``time.time()``. ``PRAGMA user_version`` inside the transaction: the rebuild, the
-- tables and the version commit together.

BEGIN TRANSACTION;

CREATE TABLE run_request_new (
    uid TEXT PRIMARY KEY,
    kind TEXT NOT NULL CHECK (kind IN ('pipeline', 'rescrape', 'acquisition', 'tunnel', 'maintenance', 'job')),
    trigger TEXT NOT NULL,
    options_json TEXT NOT NULL,
    asked_by TEXT NOT NULL,
    asked_at REAL NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('queued', 'running', 'settled')),
    admitted_at REAL,
    worker_pid INTEGER,
    heartbeat_at REAL,
    settled_at REAL,
    settlement TEXT CHECK (settlement IN ('success', 'error', 'killed', 'interrupted', 'abandoned')),
    wait_reason TEXT
);

INSERT INTO run_request_new (
    uid, kind, trigger, options_json, asked_by, asked_at, state, admitted_at, worker_pid,
    heartbeat_at, settled_at, settlement, wait_reason
)
SELECT
    uid, kind, trigger, options_json, asked_by, asked_at, state, admitted_at, worker_pid,
    heartbeat_at, settled_at, settlement, wait_reason
FROM run_request;

DROP TABLE run_request;

ALTER TABLE run_request_new RENAME TO run_request;

CREATE INDEX run_request_state_asked ON run_request (state, asked_at);

CREATE TABLE schedule_state (
    job           TEXT PRIMARY KEY,
    last_boundary REAL NOT NULL,
    last_asked_at REAL,
    last_uid      TEXT
);

CREATE TABLE component_state (
    kind       TEXT NOT NULL CHECK (kind IN ('service', 'dependency')),
    id         TEXT NOT NULL,
    state      TEXT CHECK (state IN ('reachable', 'offline')),
    since      REAL,
    checked_at REAL NOT NULL,
    failures   INTEGER NOT NULL,
    PRIMARY KEY (kind, id)
);

CREATE TABLE configuration_boot (
    process      TEXT PRIMARY KEY,
    booted_at    REAL NOT NULL,
    digests_json TEXT NOT NULL
);

PRAGMA user_version = 23;

COMMIT;
