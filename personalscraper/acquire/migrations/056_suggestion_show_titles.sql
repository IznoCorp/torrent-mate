-- 056: the suggested shows are read again, to take the title their sheet carries.
--
-- A card's title was TMDB's for every medium, while a show known to TVDB opens the sheet TVDB answers: the two carried
-- two titles (« Leave It to Beaver » on the card, the localized title on its sheet). The suggestions refresh now reads
-- a show's title where its sheet reads it. The shows stored before read as « not done » (``details_at`` NULL, 045):
-- they keep their title and poster meanwhile, and the next refresh takes them again.

BEGIN TRANSACTION;

UPDATE suggestion SET details_at = NULL WHERE kind = 'show';

INSERT OR IGNORE INTO schema_version(version) VALUES (56);
PRAGMA user_version = 56;

COMMIT;
