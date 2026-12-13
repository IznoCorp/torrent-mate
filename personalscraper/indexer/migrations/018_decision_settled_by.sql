-- Schema migration 018 — who settled a scrape decision (K4b, DESIGN § 2.10, ruling O-9 A).
--
-- ``settled_by`` names who settled a resolved decision: ``operator`` (a person picked the
-- identity) or ``engine`` (the tunnel path's clean auto-match, which writes a resolved row with
-- its candidates). NULL for every row written before it, and for a row still pending.
--
-- Additive: existing rows keep every value and read NULL. The column moves to app.db with the
-- decisions at K9's baseline (O-9 A).

-- One transaction: a crash mid-script leaves the store as it was before it, so the
-- next attempt snapshots a whole store into its .bak, never a half-applied one.
BEGIN TRANSACTION;

ALTER TABLE scrape_decision ADD COLUMN settled_by TEXT CHECK (settled_by IN ('operator', 'engine'));

INSERT INTO schema_version (version) VALUES (18);
PRAGMA user_version = 18;

COMMIT;
