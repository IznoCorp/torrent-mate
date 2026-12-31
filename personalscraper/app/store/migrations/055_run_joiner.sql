-- 055: who else asked a queued run.
--
-- Two equal asks queued together are one request, and ``run_request.asked_by`` names the first alone. Whoever
-- joined it asked it too, and is the only other one told how it ended (``readAcquisitionStatus``): without a
-- row of its own, the second of two members searching a follow they share heard nothing.

BEGIN TRANSACTION;

CREATE TABLE run_joiner (
    uid TEXT NOT NULL,
    account_id TEXT NOT NULL,
    PRIMARY KEY (uid, account_id)
);

PRAGMA user_version = 55;

COMMIT;
