-- The three tables that are not the index move out of library.db into app.db (k9 P17a, DESIGN § 2.6).
--
-- ``pipeline_run``     the history of the runs: one row per pipeline run, maintenance action or
--                      direct CLI step, with its steps, its outcome and the tail of its log.
-- ``scrape_decision``  the scraping decisions: what the arbiter asked about a staged folder, and
--                      how it was settled.
-- ``destructive_op``   the journal of what the application destroyed, overwrote or moved.
--
-- The engine writes them and reads none of them through ``app``: it holds a port declared in
-- ``core/`` (``run_history_port``, ``decision_port``, ``destruction_port``) that the composition root
-- gives it, and the history, the decisions and the journal are read from here. The shapes are those
-- library.db's chain ended on (011, 012, 013, 015, 016, 018): a run, a decision and a line of the
-- journal keep every column they had. Rows are not carried: the run history and the settled decisions
-- start empty, the journal is carried by the reprise (K9 Q3).
--
-- Times are epoch ``time.time()``. ``PRAGMA user_version`` inside the transaction: the tables, the
-- indexes and the version commit together.

BEGIN TRANSACTION;

CREATE TABLE pipeline_run (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    run_uid      TEXT    UNIQUE NOT NULL,
    trigger      TEXT    NOT NULL,           -- 'web' | 'cli' | 'safety_net' | ...
    dry_run      INTEGER NOT NULL DEFAULT 0,
    started_at   REAL    NOT NULL,
    ended_at     REAL,                       -- NULL while the run is open
    outcome      TEXT,                       -- 'running' | 'success' | 'error' | 'killed' | ...
    steps_json   TEXT,                       -- JSON array, one object per step
    error        TEXT,
    pid          INTEGER,
    kind         TEXT    NOT NULL DEFAULT 'pipeline',  -- 'pipeline' | 'maintenance'
    command      TEXT,                       -- the step or the maintenance action
    options_json TEXT,
    output_tail  TEXT                        -- the last 64 KiB of the run's log
);

CREATE INDEX idx_pipeline_run_started ON pipeline_run(started_at);
CREATE INDEX idx_pipeline_run_kind ON pipeline_run(kind);
-- « is this action already running? » reads the open rows alone.
CREATE INDEX idx_pipeline_run_open_command ON pipeline_run (command) WHERE ended_at IS NULL;

CREATE TABLE scrape_decision (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    staging_path    TEXT    UNIQUE NOT NULL,   -- NFC-normalized by the writer
    media_kind      TEXT    NOT NULL,           -- 'movie' | 'tvshow'
    extracted_title TEXT    NOT NULL,           -- title guessed from the folder name
    extracted_year  INTEGER,                    -- year guessed, NULL if none
    "trigger"       TEXT    NOT NULL,           -- 'below_threshold' | 'mid_band' | 'ambiguous'
    candidates_json TEXT    NOT NULL,           -- snapshot: top-5 scored candidates (JSON array)
    status          TEXT    NOT NULL DEFAULT 'pending',  -- 'pending' | 'resolved' | 'dismissed' | 'superseded'
    resolution_json TEXT,                       -- {provider, provider_id, via, ...}
    run_uid         TEXT,                       -- run that enqueued (or last refreshed) the row
    created_at      REAL    NOT NULL,
    updated_at      REAL    NOT NULL,
    resolved_at     REAL,                       -- NULL until resolved
    settled_by      TEXT CHECK (settled_by IN ('operator', 'engine'))
);

CREATE INDEX idx_scrape_decision_status ON scrape_decision(status);

CREATE TABLE destructive_op (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    ts       REAL    NOT NULL,          -- epoch of the operation
    op       TEXT    NOT NULL,          -- 'overwrite' | 'delete' | 'metadata-refresh' | 'move'
    path     TEXT    NOT NULL,          -- the path acted on; for a move, the one before it
    actor    TEXT    NOT NULL,          -- 'dispatch' | 'disk-clean' | 'web:<account>' | ...
    detail   TEXT,                      -- context, as the actor worded it
    run_uid  TEXT                       -- the run it belongs to, when known
);

CREATE INDEX idx_destructive_op_ts ON destructive_op(ts);

PRAGMA user_version = 26;

COMMIT;
