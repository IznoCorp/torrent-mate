-- 033: an act asked by hand waits in the queue, and says what became of it (product-intent, section 6).
--
-- A deletion, a staged medium's act or a journey's abandon was refused while a run or a dispatch held what it
-- touches. It is now a request of the one queue, of kind ``act``. ``run_request.kind`` carries a CHECK listing
-- the kinds, which SQLite cannot change in place: the table is rebuilt with the value added, every column copied
-- by name, every row kept. ``outcome_json`` is new: what the act's worker says of it, null for every other kind.
--
-- No table references ``run_request`` and its one index is created again as the baseline has it. One
-- transaction: a failing statement leaves the store at 32, unchanged.

BEGIN TRANSACTION;

CREATE TABLE run_request_new (
    uid TEXT PRIMARY KEY,
    kind TEXT NOT NULL CHECK (kind IN (
        'pipeline', 'rescrape', 'acquisition', 'tunnel', 'maintenance', 'job', 'cross_seed', 'act'
    )),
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
    wait_reason TEXT,
    child_pid INTEGER,
    outcome_json TEXT
);

INSERT INTO run_request_new (
    uid, kind, trigger, options_json, asked_by, asked_at, state, admitted_at, worker_pid, heartbeat_at,
    settled_at, settlement, wait_reason, child_pid
)
SELECT
    uid, kind, trigger, options_json, asked_by, asked_at, state, admitted_at, worker_pid, heartbeat_at,
    settled_at, settlement, wait_reason, child_pid
FROM run_request
ORDER BY rowid;

DROP TABLE run_request;
ALTER TABLE run_request_new RENAME TO run_request;

CREATE INDEX run_request_state_asked ON run_request (state, asked_at);

PRAGMA user_version = 33;

COMMIT;
