-- The records a later filing replaced (K4b P11, DESIGN § 2.8, ruling O-2 A).
--
-- ``filed_release`` holds one record per filed unit: the release in place. A tunnel filing a unit
-- again replaces it, and what was in place before is kept here with ``replaced_at`` (the later
-- filing's ``filed_at``), so a season pack's card still names the episodes it left in place once
-- another tunnel files them again (« rangé »'s ``keptNewer``). Same columns as ``filed_release``,
-- the unit not unique: one unit is replaced any number of times. The rows go with their tunnel.
--
-- Additive: no existing table is touched. ``PRAGMA user_version`` inside the transaction.

BEGIN TRANSACTION;

CREATE TABLE filed_release_history (
    media_key    TEXT NOT NULL,
    season       INTEGER,
    episode      INTEGER,
    tunnel_id    TEXT NOT NULL REFERENCES tunnel(id) ON DELETE CASCADE,
    info_hash    TEXT,
    release_name TEXT NOT NULL,
    chosen_at    INTEGER NOT NULL,
    filed_at     INTEGER NOT NULL,
    replaced_at  INTEGER NOT NULL
);

CREATE INDEX filed_release_history_medium ON filed_release_history (media_key);
CREATE INDEX filed_release_history_tunnel ON filed_release_history (tunnel_id);

PRAGMA user_version = 15;

COMMIT;
