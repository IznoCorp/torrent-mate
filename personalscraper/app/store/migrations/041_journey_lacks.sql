-- 041: what a journey's scrape could not put in place.
--
-- A scrape that succeeds can still lack a poster, an episode's image or its sheet. It said so in its result, which the
-- journey dropped: the medium was filed and nothing told what it lacked. The reasons are kept here, as the scrape gave
-- them; the next scrape of the journey replaces them.

BEGIN TRANSACTION;

ALTER TABLE tunnel ADD COLUMN lacks_json TEXT;

PRAGMA user_version = 41;

COMMIT;
