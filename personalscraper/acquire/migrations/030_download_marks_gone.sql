-- 030: the mark that a hash was announced gone from the client (K5 P13, DESIGN § 2.6).
--
-- ``TorrentRemoved`` says once that a torrent left the client: the application's removal says it
-- ``removedHere``, and the reconcile pass that first sees the hash gone says it ``goneFromClient``.
-- ``gone_announced`` is set, before the emit, by whichever says it first, so the other (and every
-- later pass, when a tunnel keeps the wanted row on its hash) stays silent. The mark lives with the
-- row it belongs to and is pruned with it, as the other emission marks.
--
-- Additive: no existing row is rewritten, the new column defaults to 0 (not announced).
--
-- Wrapped in one transaction (008/009/024/025/026/027/028/029 pattern) so the DDL and the
-- user_version bump commit together.

BEGIN TRANSACTION;

ALTER TABLE download_marks ADD COLUMN gone_announced INTEGER NOT NULL DEFAULT 0
    CHECK (gone_announced IN (0, 1));

INSERT OR IGNORE INTO schema_version(version) VALUES (30);
PRAGMA user_version = 30;

COMMIT;
