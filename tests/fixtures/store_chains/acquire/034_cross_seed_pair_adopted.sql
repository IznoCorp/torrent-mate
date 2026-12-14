-- 034: a cross-seed pair says whether its entry was adopted.
--
-- Additive: one column on ``cross_seed_pair``, no row changed.
--   * ``adopted``: 1 when the engine found the entry already in the client and took it as the pair's,
--     0 when it injected it. An adopted entry may be the operator's own grab: stopping the pair neither
--     removes it nor releases its obligation. A row written before this reads 0.
--
-- Wrapped in one transaction (008/009/024/025/026/027/028/029/030/031/032/033 pattern) so the DDL and
-- the user_version bump commit together.

BEGIN TRANSACTION;

ALTER TABLE cross_seed_pair ADD COLUMN adopted INTEGER NOT NULL DEFAULT 0;

INSERT OR IGNORE INTO schema_version(version) VALUES (34);
PRAGMA user_version = 34;

COMMIT;
