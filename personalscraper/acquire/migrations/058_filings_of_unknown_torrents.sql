-- 058: a filing always says which torrents' files it takes, or that it does not know.
--
-- A seeding obligation holds the library folder its torrent was filed in. Three filings named no torrent, and their
-- library folder read as free to delete: that of a torrent added by hand, which `staging_provenance` had no row for;
-- that of a folder a merge had moved a part of a torrent into; and that of a folder nothing is recorded of.
--
-- `staging_provenance.by_hand` marks the row the ingest now writes for a torrent no follow grabbed: its folder is
-- followed as any other's, and the reads that ask for a follow's journey leave it out.
--
-- `loose_filing` names a folder that holds, or may hold, files of a torrent recorded elsewhere or nowhere:
-- `staged_path` while it is in the staging, `dispatch_path` once filed. A torrent may have several.
--
-- Additive, no backfill.

BEGIN TRANSACTION;

ALTER TABLE staging_provenance ADD COLUMN by_hand INTEGER NOT NULL DEFAULT 0 CHECK (by_hand IN (0, 1));

CREATE TABLE loose_filing (
    info_hash     TEXT NOT NULL,
    staged_path   TEXT,
    dispatch_path TEXT,
    CHECK ((staged_path IS NULL) <> (dispatch_path IS NULL))
);

CREATE INDEX ix_loose_filing_hash ON loose_filing (info_hash);

INSERT OR IGNORE INTO schema_version(version) VALUES (58);
PRAGMA user_version = 58;

COMMIT;
