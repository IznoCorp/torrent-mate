-- 065: what an account's points earn, beside their balance.
--
-- `tracker_observation.bonus` holds the balance, in the tracker's own unit (C411's Zen, v3x's tokens). A balance
-- falls when points are spent, so it cannot say what seeding brings. Two published figures can:
--   * `bonus_per_hour`: v3x's own hourly rate;
--   * `bonus_earned`: the total C411 ever paid the account, spent ones included. It pays once a night, and the
--     difference between two readings is what was earned in between.
--
-- Additive: NULL on every existing row, and wherever a tracker does not publish the figure.

BEGIN TRANSACTION;

ALTER TABLE tracker_observation ADD COLUMN bonus_per_hour REAL;
ALTER TABLE tracker_observation ADD COLUMN bonus_earned REAL;

INSERT OR IGNORE INTO schema_version(version) VALUES (65);
PRAGMA user_version = 65;

COMMIT;
