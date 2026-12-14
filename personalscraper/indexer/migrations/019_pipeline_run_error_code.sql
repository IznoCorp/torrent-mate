-- Schema migration 019 — the code of a run's failure, with its facts (i18n W-2, DESIGN § 2).
--
-- ``error`` keeps the text of a failure verbatim: an exception's message, a child's output tail.
-- ``error_code`` names the three failures the engine composes itself (``queue_timeout``,
-- ``requeue_timeout``, ``step_timeout``) and ``error_params`` holds their facts as a JSON object
-- (``seconds``, ``step``), so the interface words them in the reader's language instead of
-- printing a sentence written in one.
--
-- Additive: existing rows keep every value and read NULL, which is what an exception reads.

-- One transaction: a crash mid-script leaves the store as it was before it, so the
-- next attempt snapshots a whole store into its .bak, never a half-applied one.
BEGIN TRANSACTION;

ALTER TABLE pipeline_run ADD COLUMN error_code   TEXT NULL;
ALTER TABLE pipeline_run ADD COLUMN error_params TEXT NULL;

INSERT INTO schema_version (version) VALUES (19);
PRAGMA user_version = 19;

COMMIT;
