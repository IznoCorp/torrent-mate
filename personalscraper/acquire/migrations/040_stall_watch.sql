-- 040: the instant a grabbed torrent was first read stalled, and how far it had got (row 647, audit A2).
--
-- The reswitch deleted a download with its files on ONE reading of « stalled », timed from the grab: a pack at
-- 80 % two hours after its grab, its peers gone at the instant of the reading, was thrown away. A switch now needs
-- a stall that LASTED: the first reading writes the mark, a later one switches only when the torrent is still
-- stalled, has gained no progress since the mark, and the mark is older than the deadline.
--
-- Keyed by the torrent's hash, never a column of ``wanted``: ``grabbed_hash`` has several writers, and a mark one of
-- them forgot to clear would hand an old stall instant to a NEW torrent. A mark older than the torrent's add time is
-- void for the same reason. Additive, no backfill: every grabbed torrent starts unmarked.

BEGIN TRANSACTION;

CREATE TABLE stall_watch (
    info_hash     TEXT PRIMARY KEY,
    stalled_since INTEGER NOT NULL,
    progress      REAL NOT NULL
);

INSERT OR IGNORE INTO schema_version(version) VALUES (40);
PRAGMA user_version = 40;

COMMIT;
