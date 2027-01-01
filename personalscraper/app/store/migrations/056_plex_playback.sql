-- 056: what plays on the Plex server and what was watched, by whom, on what.
--
-- The people and devices are named by TorrentMate's own numbers: Plex's identifiers stay on the server. A viewing is
-- heard live ('heard') or only known by Plex's history ('plex'); the two of one watching are one row, which holds
-- Plex's key once matched, so that reading the history again adds nothing. No address is kept.

BEGIN TRANSACTION;

CREATE TABLE plex_person (
    id                INTEGER PRIMARY KEY,
    server_account_id INTEGER NOT NULL UNIQUE,   -- what sessions and history carry; 1 = the owner
    plex_id           INTEGER,                   -- plex.tv's id, what plex_link.plex_id holds
    name              TEXT    NOT NULL,
    circle            TEXT    NOT NULL CHECK (circle IN ('owner', 'home', 'friend')),
    read_at           REAL    NOT NULL
);

CREATE TABLE plex_device (
    id           INTEGER PRIMARY KEY,
    machine_id   TEXT    NOT NULL UNIQUE,        -- Plex's clientIdentifier
    name         TEXT    NOT NULL,
    platform     TEXT    NOT NULL DEFAULT '',
    product      TEXT    NOT NULL DEFAULT '',
    version      TEXT    NOT NULL DEFAULT '',
    capabilities TEXT    NOT NULL DEFAULT '[]',  -- JSON, from /clients
    listed_at    REAL,                           -- last seen in /clients: it could be commanded then
    seen_at      REAL    NOT NULL,
    last_act     TEXT,
    last_act_by  TEXT    REFERENCES account (id) ON DELETE SET NULL,
    last_act_at  REAL,
    held_queue   TEXT                            -- JSON: what « stop after this one » took out of its queue
);

CREATE TABLE viewing (
    id              INTEGER PRIMARY KEY,
    person_id       INTEGER NOT NULL REFERENCES plex_person (id),
    device_id       INTEGER REFERENCES plex_device (id),
    source          TEXT    NOT NULL CHECK (source IN ('heard', 'plex')),
    marked          INTEGER NOT NULL DEFAULT 0,  -- marked as watched by hand, not watched
    kind            TEXT    NOT NULL CHECK (kind IN ('movie', 'episode')),
    provider        TEXT,                        -- the film's or the SHOW's id; NULL when no longer known
    provider_id     TEXT,
    title           TEXT,
    show_title      TEXT,
    season          INTEGER,
    episode         INTEGER,
    year            INTEGER,
    rating_key      TEXT,
    show_key        TEXT,
    started_at      REAL,                        -- NULL for source 'plex'
    ended_at        REAL,                        -- NULL while it plays; viewedAt for source 'plex'
    saved_at        REAL,                        -- when a heard one was last written
    watched_s       INTEGER,
    duration_s      INTEGER,
    last_position_s INTEGER,
    finished        INTEGER NOT NULL,
    at_home         INTEGER,
    delivery        TEXT    CHECK (delivery IN ('direct', 'copy', 'converted')),
    resolution_from TEXT,
    resolution_to   TEXT,
    mean_kbps       INTEGER,
    history_key     TEXT    UNIQUE
);

CREATE INDEX viewing_by_end ON viewing (COALESCE(ended_at, started_at) DESC, id DESC);
CREATE INDEX viewing_by_person ON viewing (person_id, ended_at DESC);
CREATE INDEX viewing_by_medium ON viewing (provider, provider_id, kind);
CREATE INDEX viewing_by_item ON viewing (person_id, rating_key);

CREATE TABLE playback_now (
    session_key   TEXT    PRIMARY KEY,
    viewing_id    INTEGER NOT NULL REFERENCES viewing (id) ON DELETE CASCADE,
    session_id    TEXT,                          -- what ending it needs
    state         TEXT    NOT NULL CHECK (state IN ('playing', 'paused', 'buffering')),
    position_ms   INTEGER NOT NULL,
    position_at   REAL    NOT NULL,
    kbps          INTEGER,
    reason        TEXT,                          -- why it is converted, as a code
    play_id       TEXT    NOT NULL UNIQUE        -- what the contract names
);

PRAGMA user_version = 56;

COMMIT;
