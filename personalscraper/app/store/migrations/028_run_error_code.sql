-- A run's engine-composed error is a code with its facts (i18n W-2, DESIGN § 9).
--
-- ``pipeline_run.error_code``    why the run failed when the engine itself says so: ``queue_timeout``,
--                  ``requeue_timeout`` or ``step_timeout``. NULL for an exception, whose text stays in
--                  ``error`` verbatim, and for every row written before this script.
-- ``pipeline_run.error_params``  the facts the code's words name, a JSON object (``seconds``, ``step``).
--                  NULL without a code.
--
-- Additive: two columns, no row is rewritten. ``error`` keeps the log line of the failure (English for the
-- three codes); the interface words the code from its facts in the reader's language. ``PRAGMA
-- user_version`` inside the transaction: the columns and the version commit together.

BEGIN TRANSACTION;

ALTER TABLE pipeline_run ADD COLUMN error_code TEXT;

ALTER TABLE pipeline_run ADD COLUMN error_params TEXT;

PRAGMA user_version = 28;

COMMIT;
