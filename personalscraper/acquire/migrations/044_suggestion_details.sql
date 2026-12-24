-- 044: when a suggestion's title and poster were taken from TMDB (rows 941, 942).
--
-- The deck's first source serves its titles in English and no poster: every card drew initials under an English
-- title for a French reader. The suggestions refresh now takes the title in the configured metadata language and
-- the poster from TMDB by the card's TMDB id, and stores them in the row's own ``title`` and ``poster``.
-- ``details_at`` says that was done: the unix time TMDB answered for the card (a « not found » is an answer: the
-- provider's title stays and the card is not asked again); NULL while it is not done, a card TMDB could not be
-- asked for (an outage, a timeout, a 429, a 5xx, or the run's bound reached) being taken again by the next refresh.
--
-- Additive, no backfill: every card stored before reads as « not done » and is completed by the next refresh.

BEGIN TRANSACTION;

ALTER TABLE suggestion ADD COLUMN details_at INTEGER;

INSERT OR IGNORE INTO schema_version(version) VALUES (44);
PRAGMA user_version = 44;

COMMIT;
