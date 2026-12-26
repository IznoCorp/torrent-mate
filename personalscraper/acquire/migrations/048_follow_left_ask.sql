-- 048: the ask the last requester of a follow left with.
--
-- Removing a follow deleted the leaver's ``acquisition_requester`` row, with its quality floor and the date
-- it asked. « Annuler » then restored the follow under a blank ask dated from the row's first-ever
-- ``added_at``: the floor was gone without a word and the date was another one, so a follow removed and
-- put back at once was not « as it was ». The ask is kept on the removed row (the requester table holds
-- only the asks of standing follows, which every reader of it relies on) and handed back to the same
-- account by the restore. It is cleared when the follow stands again.
--
-- Additive: NULL on every existing row, which reads as « no ask kept » and restores as before.

BEGIN TRANSACTION;

ALTER TABLE followed_series ADD COLUMN left_ask_json TEXT;

INSERT OR IGNORE INTO schema_version(version) VALUES (48);
PRAGMA user_version = 48;

COMMIT;
