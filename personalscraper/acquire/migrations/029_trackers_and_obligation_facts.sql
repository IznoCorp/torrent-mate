-- 029: obligation facts, tracker observations and tracker health (K5 P1, DESIGN § 2.2-2.4).
--
-- Additive: no existing row is rewritten and no existing column changes meaning; every new
-- column is nullable (or defaulted) and nothing is backfilled, so an obligation written before
-- this script reads « not judged yet » for each new fact. Timestamps are unix epoch INTEGER
-- seconds, as ``025``.
--
-- ``seed_obligation`` learns WHY a row is met, WHY it ended, whether its breach was seen, whose
-- copy it is, and the torrent's own figures at the last sweep:
--   * ``satisfied_by``: ``seedTime`` or ``ratio`` (the rule that was met; seed time is judged first).
--   * ``released_by``: ``removedHere`` (a gesture of the application released it at the gesture) or
--     ``goneFromClient`` (the sweep saw the torrent absent for the confirmation delay).
--   * ``breach_seen_at``: when the operator marked a broken obligation seen (it stays listed).
--   * ``cross_seed_of``: the origin's info hash for a cross-seed copy; NULL for the rows written before.
--   * ``observed_ratio`` / ``observed_seed_time_s`` / ``observed_at``: the figures of the torrent
--     itself, as the client gave them at the last sweep (O-12), never a tracker's account figure.
--
-- ``tracker_observation`` is the account's figures as a tracker published them, one row per
-- poll. ``ratio`` is NULL when the tracker published volumes and no ratio, or when the ratio is
-- infinite; ``ratio_infinite = 1`` tells the second case from the first (a tracker's ``ratio: null``
-- means infinite). ``bonus`` and ``hnr_count`` are NULL when the tracker does not publish them. The
-- trend compares the latest row with the newest one at least 24 h older; the table is pruned.
--
-- ``tracker_health`` is the outcome of every real call into a tracker, and the switch-off a failure
-- caused (T2): the state lives here, never in the operator's overlay. One row per tracker, made by the
-- first call recorded. ``reachable`` goes to 0 at the first unanswered call (``unreachable_since`` dates
-- it) and back to 1 at the next answer. ``auth_failures`` counts the consecutive refusals, the first
-- dated by ``first_auth_failure_at``. ``disabled_reason`` is ``identifierRefused`` or ``unreachable``
-- (NULL = not disabled), with its ``disabled_message`` and ``disabled_since``. ``ratio_alerted_at``
-- dates the ratio alert so it is sent once until the ratio recovers.
--
-- Wrapped in one transaction (008/009/024/025/026/027/028 pattern) so the DDL and the
-- user_version bump commit together.

BEGIN TRANSACTION;

ALTER TABLE seed_obligation ADD COLUMN satisfied_by TEXT
    CHECK (satisfied_by IN ('seedTime', 'ratio'));
ALTER TABLE seed_obligation ADD COLUMN released_by TEXT
    CHECK (released_by IN ('removedHere', 'goneFromClient'));
ALTER TABLE seed_obligation ADD COLUMN breach_seen_at INTEGER;
ALTER TABLE seed_obligation ADD COLUMN cross_seed_of TEXT;
ALTER TABLE seed_obligation ADD COLUMN observed_ratio REAL;
ALTER TABLE seed_obligation ADD COLUMN observed_seed_time_s INTEGER;
ALTER TABLE seed_obligation ADD COLUMN observed_at INTEGER;

CREATE TABLE tracker_observation (
    tracker          TEXT    NOT NULL,
    observed_at      INTEGER NOT NULL,
    uploaded_bytes   INTEGER NOT NULL,
    downloaded_bytes INTEGER NOT NULL,
    ratio            REAL,
    ratio_infinite   INTEGER NOT NULL DEFAULT 0 CHECK (ratio_infinite IN (0, 1)),
    bonus            REAL,
    hnr_count        INTEGER,
    PRIMARY KEY (tracker, observed_at)
);

CREATE TABLE tracker_health (
    tracker               TEXT    PRIMARY KEY,
    reachable             INTEGER NOT NULL DEFAULT 1 CHECK (reachable IN (0, 1)),
    unreachable_since     INTEGER,
    last_ok_at            INTEGER,
    last_failure_at       INTEGER,
    failure_kind          TEXT,
    auth_failures         INTEGER NOT NULL DEFAULT 0,
    first_auth_failure_at INTEGER,
    disabled_reason       TEXT    CHECK (disabled_reason IN ('identifierRefused', 'unreachable')),
    disabled_message      TEXT,
    disabled_since        INTEGER,
    ratio_alerted_at      INTEGER,
    updated_at            INTEGER NOT NULL
);

INSERT OR IGNORE INTO schema_version(version) VALUES (29);
PRAGMA user_version = 29;

COMMIT;
