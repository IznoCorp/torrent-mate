-- 061: what the watcher last read of the downloads under way.
--
-- One row per torrent a wanted row holds, written by the supervisor at each watch cycle in which the client answered:
-- how far the download was, how it stood, since when it stands still, and whether the client lists it no more. The
-- queue reads it beside the client: a torrent absent once is not said removed, and a silent client leaves the last
-- state it gave. The engine's own marks (`stall_watch`, `watch_state` `absent_since:`) are apart and unchanged: nothing
-- here decides a search nor touches a torrent.
--
-- `progress` and `state` are NULL for a torrent never read present. `answered_at` is the last answer that listed it.
-- Additive, no backfill: the first cycle after the deployment writes the rows.

BEGIN TRANSACTION;

CREATE TABLE download_reading (
    info_hash    TEXT PRIMARY KEY,
    state        TEXT CHECK (state IS NULL OR state IN ('running', 'paused', 'queued', 'still', 'broken')),
    progress     REAL,
    answered_at  INTEGER,
    still_since  INTEGER,
    missed_at    INTEGER,
    removed_at   INTEGER
);

INSERT OR IGNORE INTO schema_version(version) VALUES (61);
PRAGMA user_version = 61;

COMMIT;
