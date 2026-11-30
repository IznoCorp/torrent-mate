-- The media folder a tunnel's dispatch filed it into (K4b, DESIGN § 2.11).
--
-- The Plex check, the tunnel's last rung, compares Plex's match on that folder with the identity
-- its NFO names. The staging path is gone once filed, and no other record is keyed by tunnel:
-- ``seed_obligation`` and ``staging_provenance`` (acquire.db) hold a path for tracked torrents only.
-- Written when the dispatch files; NULL before.
--
-- Additive: one nullable column, no row touched. ``PRAGMA user_version`` inside the transaction.

BEGIN TRANSACTION;

ALTER TABLE tunnel ADD COLUMN filed_path TEXT;

PRAGMA user_version = 17;

COMMIT;
