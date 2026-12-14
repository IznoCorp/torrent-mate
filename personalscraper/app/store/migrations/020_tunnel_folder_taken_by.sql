-- Which medium took a closed tunnel's held folder away (K4b, DESIGN § 2.8, § 2.12).
--
-- A tunnel closed ``superseded`` holds its folder's name. Removing that folder where a
-- reclassification put it ends the hold, so the app must know which medium it is. Deriving it from
-- the standing records fails once the folder is restored: its records go, and another folder moved
-- out of the name since reads as the held one. ``folder_taken_by`` keeps the ``medium`` of the
-- first reclassification out of the held name, until that medium is back or its records are
-- forgotten. NULL while the folder is at its name.
--
-- Additive: one nullable column, no row touched. ``PRAGMA user_version`` inside the transaction.

BEGIN TRANSACTION;

ALTER TABLE tunnel ADD COLUMN folder_taken_by TEXT;

PRAGMA user_version = 20;

COMMIT;
