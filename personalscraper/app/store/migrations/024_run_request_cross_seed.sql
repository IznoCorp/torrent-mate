-- The cross-seed's own request kind (K6, DESIGN § 2.5).
--
-- ``run_request``  the kind widened: ``cross_seed`` (one origin torrent offered to the other trackers, in
--                  a lane of its own). SQLite cannot alter a ``CHECK``, so the table is rebuilt as 023
--                  rebuilt it: the new one is created, every row copied column for column, the old one
--                  dropped (its ``run_request_state_asked`` index goes with it), the new one renamed and
--                  the index created again. What the new kind was asked goes in ``options_json``. Nothing
--                  references ``run_request``.
--
-- Times are epoch ``time.time()``. ``PRAGMA user_version`` inside the transaction: the rebuild and the
-- version commit together.

BEGIN TRANSACTION;

CREATE TABLE run_request_new (
    uid TEXT PRIMARY KEY,
    kind TEXT NOT NULL CHECK (kind IN ('pipeline', 'rescrape', 'acquisition', 'tunnel', 'maintenance', 'job', 'cross_seed')),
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

PRAGMA user_version = 24;

COMMIT;
