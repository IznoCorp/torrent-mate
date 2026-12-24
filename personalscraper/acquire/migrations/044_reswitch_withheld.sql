-- 044: which grabbed downloads the reswitch holds back the replacement of, why, and since when (row 954).
--
-- A pass that judged a download dead and still switched nothing (every incomplete grab stalled together, a
-- client that reads disconnected, a download folder absent…) said so on its console line and in the log, and on
-- no screen: the follows tab read « en cours d'acquisition », the downloads tab « Bloqué », for ever. The pass now
-- leaves what it knows here, one row per download whose replacement it holds back, so the screens can say it.
--
-- A row STAYS until a pass switches the download, reads it with progress beyond ``progress`` (the progress it
-- had when it was first held back), complete or in a state that is not stalled or broken, or no longer finds it
-- among the grabbed torrents the client reports: a withholding resets the clock that made it dead, so the next
-- pass reads it merely stalled, and the screens must not fall silent for a whole deadline.
-- ``since`` is the start of the run, whatever the cause. ``reason`` and ``read_at`` are those of the latest
-- pass that held it back.
-- Keyed by the torrent's hash, like ``stall_watch``, never a column of ``wanted``. Additive, no backfill: until
-- the next pass no download is read as held back.

BEGIN TRANSACTION;

CREATE TABLE reswitch_withheld (
    info_hash TEXT PRIMARY KEY,
    reason    TEXT NOT NULL,
    since     INTEGER NOT NULL,
    read_at   INTEGER NOT NULL,
    progress  REAL NOT NULL
);

INSERT OR IGNORE INTO schema_version(version) VALUES (44);
PRAGMA user_version = 44;

COMMIT;
