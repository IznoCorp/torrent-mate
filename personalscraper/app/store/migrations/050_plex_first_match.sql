-- 050: the match Plex itself gave a filed medium, which tells one a person made in Plex after it.
--
-- Plex does not say who made a match. The check of a medium just filed puts Plex's own match right by the id held, and
-- undid in passing one a person had made meanwhile. The first match an item shows is now kept with its journey: another
-- one after it, that nothing here sent, is a person's.

BEGIN TRANSACTION;

-- « <rating key> <the item's own guid> », « <rating key> unmatched »; NULL: Plex did not list the item yet.
ALTER TABLE tunnel ADD COLUMN plex_first_match TEXT;

PRAGMA user_version = 50;

COMMIT;
