-- 049: what « Ce n'est pas un média » ended, so its undo puts it back as it was.
--
-- The folder alone was put back: the journeys the answer ended, the requests they answered and the question it closed
-- were guessed. They are recorded with the move, as they stood right before it.

BEGIN TRANSACTION;

-- The journeys, requests and question the move ended (app.tunnels.staging.Before, JSON); NULL: it ended nothing.
ALTER TABLE reclassification ADD COLUMN before_json TEXT;

PRAGMA user_version = 49;

COMMIT;
