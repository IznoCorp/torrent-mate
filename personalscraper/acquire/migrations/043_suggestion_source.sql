-- 043: what the last suggestions refresh came to with each recommendation source (row 916).
--
-- Trakt refused the key at every call of the refresh (403) and Découvrir only showed an empty deck: the refusal
-- reached the log and nothing else. ``suggestion_source`` keeps, per source the last refresh asked, how that ask
-- ended: ``answered`` (at least one call answered), ``refused`` (none answered and a call was refused, 401 or 403,
-- ``http_status`` the status), ``unreachable`` (none answered and none refused: a timeout, a lost connection, a 5xx,
-- a 429, an open circuit; ``http_status`` the last status, ``NULL`` when no status came). ``asked_at`` is the
-- refresh's unix time. A source no refresh asked has no row. Additive, no backfill: one new table, no other touched.

BEGIN TRANSACTION;

CREATE TABLE suggestion_source (
    provider    TEXT    PRIMARY KEY,
    outcome     TEXT    NOT NULL CHECK (outcome IN ('answered', 'refused', 'unreachable')),
    http_status INTEGER,
    asked_at    INTEGER NOT NULL
);

INSERT OR IGNORE INTO schema_version(version) VALUES (43);
PRAGMA user_version = 43;

COMMIT;
