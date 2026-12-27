-- 055: the synopsis of a medium of the library, in the metadata language.
--
-- The library's list gives the synopsis of the NFO, English for a medium scraped before its translation existed,
-- while the medium's sheet prefers the provider's text in the configured language. No NFO says which language its
-- text is in, and a list asks no provider. The daily suggestions refresh fills this table with what is left of its
-- bound on provider calls, and the list reads it; the NFO is never written.
--
-- One row per provider id the refresh asked by, kind and language: `overview` is the provider's text in that
-- language, NULL when it holds none (an answer: the row is asked again after a month, a translation being often
-- written late); `read_at` is the unix time it answered. A medium with no row is one nobody has answered for yet.
--
-- Additive, no backfill: the media already held are filled by the next refreshes.

BEGIN TRANSACTION;

CREATE TABLE library_synopsis (
    kind        TEXT    NOT NULL CHECK (kind IN ('movie', 'show')),
    provider    TEXT    NOT NULL,
    provider_id TEXT    NOT NULL,
    language    TEXT    NOT NULL,
    overview    TEXT,
    read_at     INTEGER NOT NULL,
    PRIMARY KEY (kind, provider, provider_id, language)
) WITHOUT ROWID;

INSERT OR IGNORE INTO schema_version(version) VALUES (55);
PRAGMA user_version = 55;

COMMIT;
