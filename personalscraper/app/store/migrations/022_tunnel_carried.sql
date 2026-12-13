-- The episodes a tunnel's release carries, learned at its sort (K4b, DESIGN § 2.8).
--
-- A season pack's name covers no episode, and its tunnel learned what it carried only at its own
-- filing: a pack sorted into a show folder another tunnel then filed had nothing to be judged by, and
-- resumed over a folder that was gone. The sort now reads the file names of the medium before it
-- moves it, and keeps the ``(season, episode)`` pairs here, a JSON array of two-element arrays.
-- NULL until sorted, and for a medium whose files name no episode.
--
-- Additive: one nullable column, no row touched. ``PRAGMA user_version`` inside the transaction.

BEGIN TRANSACTION;

ALTER TABLE tunnel ADD COLUMN carried_json TEXT;

PRAGMA user_version = 22;

COMMIT;
