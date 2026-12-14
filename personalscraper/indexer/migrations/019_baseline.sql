-- library.db — the index's baseline, schema version 19 (k9 P17a).
--
-- ``library.db`` holds the index alone: what the disks hold, rebuildable by a scan followed by
-- the link (``library-index --mode full``, then ``library-relink --apply``). It replaces the
-- chain 001–018 (git keeps it), which differed from this schema by four things:
--
--   * ``pipeline_run``, ``scrape_decision`` and ``destructive_op`` are not the index: they live
--     in ``app.db`` (``app/store/migrations/026_history_decisions_journal.sql``);
--   * the unique index ``idx_item_title_kind_year`` ``UNIQUE(title, kind, year)`` is gone: a
--     medium is told by its provider ids, never by its title, and two films of the same title and
--     year are two rows (K2);
--   * ``_migration_007_changes``, the scratch table of one data migration, is gone;
--   * ``schema_version`` holds a row for every number up to the baseline's, as the chain it replaces
--     left it: the audit table stays one row per version, whatever built the store.
--
-- A store that is neither empty nor at 19 is refused (``core/sqlite/_baseline.py``), never
-- half-written: the scan rebuilds it.

BEGIN TRANSACTION;

CREATE TABLE disk (
  id           INTEGER PRIMARY KEY,
  uuid         TEXT NOT NULL UNIQUE,        -- volume UUID (from `diskutil info -plist`)
  label        TEXT NOT NULL,               -- display label (e.g. "Disk1")
  mount_path   TEXT,                        -- current mount, may change
  last_seen_at INTEGER,                     -- unix epoch seconds; NULL = never
  merkle_root  TEXT,                        -- xxh3_64 hex; NULL until first scan
  is_mounted   INTEGER NOT NULL DEFAULT 0 CHECK(is_mounted IN (0,1)),
  unreachable_strikes INTEGER NOT NULL DEFAULT 0,
  CHECK ((is_mounted = 0 AND mount_path IS NULL) OR (is_mounted = 1 AND mount_path IS NOT NULL))
);

CREATE TABLE path (
  id        INTEGER PRIMARY KEY,
  disk_id   INTEGER NOT NULL REFERENCES disk(id) ON DELETE RESTRICT,
  rel_path  TEXT NOT NULL,
  dir_mtime_ns INTEGER,                     -- for subtree skip optimization
  last_walked_at INTEGER,                   -- epoch s; used by `library status` to display
                                            -- per-subtree freshness; also feeds the "paranoia
                                            -- branch" in §17.1 (paths walked < 24 h ago short-
                                            -- circuit on dir-mtime, paths older are always re-stat'd)
  UNIQUE(disk_id, rel_path)
);

CREATE TABLE media_item (
  id            INTEGER PRIMARY KEY,
  kind          TEXT NOT NULL CHECK(kind IN ('movie','show')),
  title         TEXT NOT NULL,
  title_sort    TEXT NOT NULL,
  original_title TEXT,
  year          INTEGER,
  category_id   TEXT NOT NULL,              -- ref logical category from config
  nfo_status    TEXT CHECK(nfo_status IN ('missing','invalid','valid')),
  artwork_json  TEXT,                       -- {"poster":1,"fanart":1,...}
  date_created           INTEGER NOT NULL,  -- unix s
  date_modified          INTEGER NOT NULL,  -- last index update
  date_metadata_refreshed INTEGER,          -- last TMDB/TVDB scrape
  is_locked     INTEGER NOT NULL DEFAULT 0, -- skip auto-rescrape if 1
  preferred_lang TEXT NOT NULL DEFAULT 'fr'
, has_poster INTEGER
  GENERATED ALWAYS AS (json_extract(artwork_json, '$.poster')) VIRTUAL, has_fanart INTEGER
  GENERATED ALWAYS AS (json_extract(artwork_json, '$.fanart')) VIRTUAL, external_ids_json TEXT NOT NULL DEFAULT '{}', ratings_json      TEXT, canonical_provider TEXT CHECK(canonical_provider IN ('tvdb', 'tmdb')), overview TEXT, poster_url TEXT, date_provider_read REAL);

CREATE TABLE item_attribute (
  item_id INTEGER NOT NULL REFERENCES media_item(id) ON DELETE CASCADE,
  key     TEXT NOT NULL,
  value   TEXT,
  PRIMARY KEY(item_id, key)
);

CREATE TABLE season (
  id            INTEGER PRIMARY KEY,
  item_id       INTEGER NOT NULL REFERENCES media_item(id) ON DELETE CASCADE,
  number        INTEGER NOT NULL CHECK(number >= 0),
  episode_count INTEGER NOT NULL DEFAULT 0,
  has_poster    INTEGER NOT NULL DEFAULT 0 CHECK(has_poster IN (0,1)),
  episodes_with_nfo INTEGER NOT NULL DEFAULT 0,
  UNIQUE(item_id, number)
);

CREATE TABLE episode (
  id        INTEGER PRIMARY KEY,
  season_id INTEGER NOT NULL REFERENCES season(id) ON DELETE CASCADE,
  number    INTEGER NOT NULL CHECK(number >= 0),
  title     TEXT,
  UNIQUE(season_id, number)
);

CREATE TABLE media_release (
  id           INTEGER PRIMARY KEY,
  item_id      INTEGER REFERENCES media_item(id) ON DELETE CASCADE,
  episode_id   INTEGER REFERENCES episode(id) ON DELETE CASCADE,
  quality      TEXT,                        -- '1080p','2160p','SD'
  edition      TEXT,                        -- 'Director Cut','Extended'
  primary_lang TEXT, episode_end_id INTEGER REFERENCES episode(id),
  CHECK ((item_id IS NULL) <> (episode_id IS NULL)),
  -- Two releases of the same work cannot share the same (quality, edition,
  -- primary_lang) triple. NULLs are distinct in SQLite UNIQUE, so a partial
  -- index handles the all-NULL "default release" case.
  UNIQUE(item_id, episode_id, quality, edition, primary_lang)
);

CREATE TABLE media_stream (
  id        INTEGER PRIMARY KEY,
  file_id   INTEGER NOT NULL REFERENCES media_file(id) ON DELETE CASCADE,
  idx       INTEGER NOT NULL,
  kind      TEXT NOT NULL CHECK(kind IN ('video','audio','subtitle')),
  codec     TEXT,
  lang      TEXT,
  channels  INTEGER,
  width     INTEGER,
  height    INTEGER,
  duration_ms INTEGER,
  bitrate   INTEGER, hdr_format TEXT, is_atmos   INTEGER, is_default INTEGER, forced     INTEGER, format     TEXT,
  UNIQUE(file_id, idx)
);

CREATE TABLE item_issue (
  item_id INTEGER NOT NULL REFERENCES media_item(id) ON DELETE CASCADE,
  type    TEXT NOT NULL,                    -- 'junk_files','ntfs_unsafe',...
  detail  TEXT,
  detected_at INTEGER NOT NULL,
  PRIMARY KEY(item_id, type)
);

CREATE TABLE index_outbox (
  id           INTEGER PRIMARY KEY,
  source       TEXT NOT NULL CHECK(source IN ('dispatch','scraper','trailers','scanner')),
  op           TEXT NOT NULL CHECK(op IN ('move','nfo_write','artwork_write','trailer_download')),
  payload_json TEXT NOT NULL,
  created_at   INTEGER NOT NULL,
  processed_at INTEGER,
  status       TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','done','failed','deferred'))
);

CREATE TABLE pending_op (
  id           INTEGER PRIMARY KEY,
  disk_id      INTEGER NOT NULL REFERENCES disk(id) ON DELETE CASCADE,
  op           TEXT NOT NULL,
  payload_json TEXT NOT NULL,
  created_at   INTEGER NOT NULL,
  replayed_at  INTEGER
);

CREATE TABLE repair_queue (
  id           INTEGER PRIMARY KEY,
  scope        TEXT NOT NULL CHECK(scope IN ('file','item','release','subtree','path','disk')),
  scope_id     INTEGER,                     -- application-managed soft FK depending on scope
  reason       TEXT NOT NULL,
  payload_json TEXT,
  enqueued_at  INTEGER NOT NULL,
  status       TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','running','done','failed')),
  attempted_at INTEGER,
  attempts     INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE scan_run (
  id          INTEGER PRIMARY KEY,
  generation  INTEGER NOT NULL,
  mode        TEXT NOT NULL CHECK(mode IN ('quick','incremental','enrich','full','verify','repair')),
  disk_filter TEXT,                        -- NULL when scanning all disks; disk.label when scoped via --disk
  started_at  INTEGER NOT NULL,
  finished_at INTEGER,
  last_path   TEXT,                          -- for crash-resume
  status      TEXT NOT NULL DEFAULT 'running' CHECK(status IN ('running','ok','failed','aborted')),
  stats_json  TEXT
);

CREATE TABLE scan_event (
  id        INTEGER PRIMARY KEY,
  scan_id   INTEGER NOT NULL REFERENCES scan_run(id) ON DELETE CASCADE,
  ts        INTEGER NOT NULL,
  item_id   INTEGER REFERENCES media_item(id) ON DELETE SET NULL,
  file_id   INTEGER REFERENCES media_file(id) ON DELETE SET NULL,
  event     TEXT NOT NULL,
  payload_json TEXT
);

CREATE TABLE deleted_item (
  id          INTEGER PRIMARY KEY,
  kind        TEXT NOT NULL CHECK(kind IN ('item','file','release')),
  original_id INTEGER NOT NULL,
  deleted_at  INTEGER NOT NULL,
  reason      TEXT,
  payload_json TEXT
);

CREATE TABLE schema_version (version INTEGER PRIMARY KEY);

CREATE TABLE media_file (
  id              INTEGER PRIMARY KEY,
  release_id      INTEGER REFERENCES media_release(id) ON DELETE CASCADE,
  path_id         INTEGER NOT NULL REFERENCES path(id) ON DELETE RESTRICT,
  filename        TEXT NOT NULL,
  size_bytes      INTEGER NOT NULL CHECK(size_bytes >= 0),
  mtime_ns        INTEGER NOT NULL CHECK(mtime_ns >= 0),
  ctime_ns        INTEGER,
  oshash          TEXT,
  xxh3_partial    TEXT,
  xxh3_full       TEXT,
  scan_generation INTEGER NOT NULL,
  last_verified_at INTEGER NOT NULL,
  enriched_at     INTEGER,
  miss_strikes    INTEGER NOT NULL DEFAULT 0,
  deleted_at      INTEGER,
  UNIQUE(path_id, filename)
);

CREATE INDEX idx_path_disk_rel ON path(disk_id, rel_path);

CREATE INDEX idx_item_kind_sort ON media_item(kind, title_sort);

CREATE INDEX idx_item_category ON media_item(category_id);

CREATE INDEX idx_attr_key_value ON item_attribute(key, value);

CREATE TRIGGER trg_season_requires_show
BEFORE INSERT ON season
BEGIN
  SELECT RAISE(ABORT, 'season.item_id must reference a media_item with kind=''show''')
  WHERE (SELECT kind FROM media_item WHERE id = NEW.item_id) <> 'show';
END;

CREATE INDEX idx_release_item ON media_release(item_id);

CREATE INDEX idx_release_episode ON media_release(episode_id);

CREATE INDEX idx_stream_kind_codec ON media_stream(kind, codec);

CREATE INDEX idx_stream_lang ON media_stream(lang);

CREATE INDEX idx_outbox_pending ON index_outbox(status, created_at) WHERE status='pending';

CREATE INDEX idx_pending_disk ON pending_op(disk_id);

CREATE INDEX idx_repair_pending ON repair_queue(status, enqueued_at) WHERE status='pending';

CREATE INDEX idx_event_scan_event ON scan_event(scan_id, event);

CREATE INDEX idx_event_item_ts ON scan_event(item_id, ts);

CREATE INDEX idx_deleted_at ON deleted_item(deleted_at);

CREATE INDEX idx_item_has_poster ON media_item(has_poster) WHERE has_poster = 1;

CREATE INDEX idx_item_has_fanart ON media_item(has_fanart) WHERE has_fanart = 1;

CREATE UNIQUE INDEX idx_repair_pending_dedup
  ON repair_queue (scope, scope_id)
  WHERE status = 'pending';

CREATE INDEX idx_external_ids_tvdb ON media_item(json_extract(external_ids_json, '$.tvdb.series_id'));

CREATE INDEX idx_external_ids_tmdb ON media_item(json_extract(external_ids_json, '$.tmdb.series_id'));

CREATE INDEX idx_external_ids_imdb ON media_item(json_extract(external_ids_json, '$.imdb.series_id'));

CREATE TRIGGER trg_season_episode_count_after_insert
AFTER INSERT ON episode
BEGIN
  UPDATE season
  SET episode_count = (SELECT COUNT(*) FROM episode WHERE season_id = NEW.season_id)
  WHERE id = NEW.season_id;
END;

CREATE TRIGGER trg_season_episode_count_after_delete
AFTER DELETE ON episode
BEGIN
  UPDATE season
  SET episode_count = (SELECT COUNT(*) FROM episode WHERE season_id = OLD.season_id)
  WHERE id = OLD.season_id;
END;

CREATE TRIGGER trg_season_episode_count_after_update
AFTER UPDATE OF season_id ON episode
WHEN NEW.season_id != OLD.season_id
BEGIN
  UPDATE season
  SET episode_count = (SELECT COUNT(*) FROM episode WHERE season_id = OLD.season_id)
  WHERE id = OLD.season_id;
  UPDATE season
  SET episode_count = (SELECT COUNT(*) FROM episode WHERE season_id = NEW.season_id)
  WHERE id = NEW.season_id;
END;

CREATE INDEX idx_file_release ON media_file(release_id);

CREATE INDEX idx_file_oshash ON media_file(oshash);

CREATE INDEX idx_file_scan_gen ON media_file(scan_generation);

CREATE INDEX idx_file_deleted ON media_file(deleted_at) WHERE deleted_at IS NOT NULL;

CREATE INDEX idx_file_enrich_pending ON media_file(enriched_at) WHERE enriched_at IS NULL AND deleted_at IS NULL;

INSERT INTO schema_version (version)
VALUES (1), (2), (3), (4), (5), (6), (7), (8), (9), (10), (11), (12), (13), (14), (15), (16), (17), (18), (19);
PRAGMA user_version = 19;

COMMIT;
