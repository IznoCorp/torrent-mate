-- 059: the last pass of a job, the passes that run and a page of the history, found without reading every pass.
--
-- The hourly jobs write more than forty thousand rows a year, each holding the end of what its command printed.

BEGIN TRANSACTION;

CREATE INDEX idx_pipeline_run_command ON pipeline_run (command, started_at DESC, dry_run, outcome, kind, ended_at);

-- Nothing reads it any more, and it names a command as the one above does.
DROP INDEX idx_pipeline_run_open_command;

CREATE INDEX idx_pipeline_run_running ON pipeline_run (started_at) WHERE outcome = 'running';

-- The journeys of a torrent, the closed ones included: the unique index above them holds the open ones alone.
CREATE INDEX tunnel_torrent ON tunnel (info_hash);

PRAGMA user_version = 59;

COMMIT;
