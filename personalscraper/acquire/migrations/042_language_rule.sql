-- 042: a followed medium's original language, and what refused the releases of a search (row 857).
--
-- The acquisition now takes a release only with French audio, unless the quality profile accepts another
-- language. An untagged release is taken only when the medium's original language is French, so the follow
-- holds that language: ``original_language``, the provider's code folded to two letters (``fr``), ``und`` when
-- the provider answered with none, NULL until the detect pass heals the row (an untagged release is refused
-- meanwhile). A search that found releases and kept none says which demand of the profile refused them:
-- ``last_search_refusals_json`` holds the raw count found, the count per refusal cause and the accepted audio
-- the search ran with, written with the search's verdict and cleared by the next one.
--
-- Additive, no backfill: every follow starts with no language and every wanted row with no refusal.

BEGIN TRANSACTION;

ALTER TABLE followed_series ADD COLUMN original_language TEXT;
ALTER TABLE wanted ADD COLUMN last_search_refusals_json TEXT;

INSERT OR IGNORE INTO schema_version(version) VALUES (42);
PRAGMA user_version = 42;

COMMIT;
