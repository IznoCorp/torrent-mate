-- 058: every id a Plex item carries, so that a medium asked by any provider finds its viewings.
--
-- A viewing is named by one provider's id; the item it was played from may carry the others. The item is the film's, or
-- the SHOW's for an episode (``viewing.rating_key`` or ``viewing.show_key``).

BEGIN TRANSACTION;

CREATE TABLE plex_item_id (
    item_key    TEXT NOT NULL,
    provider    TEXT NOT NULL,
    provider_id TEXT NOT NULL,
    PRIMARY KEY (item_key, provider)
);

CREATE INDEX plex_item_id_by_ref ON plex_item_id (provider, provider_id);

PRAGMA user_version = 58;

COMMIT;
