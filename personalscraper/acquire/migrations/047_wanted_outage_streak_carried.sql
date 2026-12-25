-- 047: two facts a wanted row holds about itself.
--
-- ``outage_streak``: how many searches in a row an outage ended. A search no tracker answered
-- (``trackers_unavailable``, ``circuit_open``, ``search_api_error``) is retried one hot interval later instead
-- of a whole cadence tier later. With no count that retry had no end: an outage lasting a week kept every
-- affected row on the hot interval for the week, on the operator's tracker accounts. The count is written with
-- each search's verdict and goes back to zero on any search a tracker answered; past
-- ``cadence.MAX_OUTAGE_RETRIES`` the row waits its own tier.
--
-- ``carried``: the row was written by the reprise from v0's store, with the status v0 left it in. The
-- detection now reads a ``done`` row as history once the library answers « not owned » (the medium was
-- acquired, then removed, and is asked again). That holds for a row v1 closed on its own index's answer, never
-- for what v0 had ended: the reprise carries v0's closed rows of media the library does not hold precisely so
-- that the switchover asks for none of them again.
--
-- Additive. ``outage_streak`` starts at zero everywhere: a row an outage left before this migration is retried
-- soon three more times at most. ``carried`` is set on the rows that name no trigger: every row v1 writes
-- names one, the reprise's rows name none.

BEGIN TRANSACTION;

ALTER TABLE wanted ADD COLUMN outage_streak INTEGER NOT NULL DEFAULT 0;
ALTER TABLE wanted ADD COLUMN carried INTEGER NOT NULL DEFAULT 0;
UPDATE wanted SET carried = 1 WHERE trigger IS NULL;

INSERT OR IGNORE INTO schema_version(version) VALUES (47);
PRAGMA user_version = 47;

COMMIT;
