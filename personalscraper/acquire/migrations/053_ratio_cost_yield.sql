-- 053: what a release costs in ratio, and what a held torrent gives back.
--
-- The operator's ratio module, form B (2026-12-25), parts 2 and 4: it measures and shows, nothing here
-- decides a download, a removal or a seeding obligation.
--
-- `wanted_candidate.download_factor` keeps the share of the size the tracker counts, as its search stated
-- it (0 freeleech, 0.5 silverleech, 1 counted), NULL when it stated none. `freeleech` (049) stays: a
-- candidate stored before this script with `freeleech` 0 was counted in whole or in half, which nothing
-- kept, so its factor stays NULL; one stored with `freeleech` 1 has the factor 0.
--
-- `grab_cost` keeps a grab's cost, fixed at the instant of the take. The candidate cannot: its set is
-- replaced by the next search and leaves with its wanted row. A hash taken again after its torrent left
-- the client is a second download, hence the key. No row is written for the grabs made before this
-- script: `watch_state.grab_cost_since` dates the recording, so an earlier period reads as not recorded
-- and never as nothing taken.
--
-- `torrent_upload` holds one row per torrent of this environment, kept after its removal:
-- `counter_bytes` is the client's own counter as last read, `uploaded_bytes` what was sent since its first
-- add, which a counter started again (the torrent removed, then added again) does not lose.
-- `torrent_upload_day` holds one figure per torrent and Paris day, pruned by age, for the last days' yield.
--
-- Additive: no existing row is lost.

BEGIN TRANSACTION;

ALTER TABLE wanted_candidate ADD COLUMN download_factor REAL;
UPDATE wanted_candidate SET download_factor = 0 WHERE freeleech = 1;

CREATE TABLE grab_cost (
    info_hash       TEXT    NOT NULL,
    taken_at        INTEGER NOT NULL,
    tracker         TEXT    NOT NULL,
    size_bytes      INTEGER NOT NULL,
    download_factor REAL,
    PRIMARY KEY (info_hash, taken_at)
);

CREATE INDEX idx_grab_cost_taken_at ON grab_cost (taken_at);

INSERT OR IGNORE INTO watch_state (key, value) VALUES ('grab_cost_since', CAST(strftime('%s', 'now') AS REAL));

CREATE TABLE torrent_upload (
    info_hash        TEXT    PRIMARY KEY,
    name             TEXT    NOT NULL,
    tracker          TEXT,
    size_bytes       INTEGER NOT NULL,
    first_added_at   INTEGER,
    added_at         INTEGER,
    counter_bytes    INTEGER NOT NULL,
    uploaded_bytes   INTEGER NOT NULL,
    sampled_at       INTEGER NOT NULL
);

CREATE TABLE torrent_upload_day (
    info_hash      TEXT    NOT NULL REFERENCES torrent_upload(info_hash) ON DELETE CASCADE,
    day            TEXT    NOT NULL,
    sampled_at     INTEGER NOT NULL,
    uploaded_bytes INTEGER NOT NULL,
    PRIMARY KEY (info_hash, day)
);

INSERT OR IGNORE INTO schema_version(version) VALUES (53);
PRAGMA user_version = 53;

COMMIT;
