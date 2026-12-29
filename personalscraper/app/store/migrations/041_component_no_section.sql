-- 041: Plex answers, and shows nothing of a category no section of it covers.
--
-- Each environment has its own Plex sections, made by hand. A category of the configuration whose folder is in
-- none was said medium by medium, once each was filed. The row of a dependency now keeps the folders the last look
-- found uncovered, as a JSON list of ``[category, folder]`` pairs; every row there is starts empty, and the next
-- look writes what it saw.

BEGIN TRANSACTION;

ALTER TABLE component_state ADD COLUMN no_section TEXT NOT NULL DEFAULT '[]';

PRAGMA user_version = 41;

COMMIT;
