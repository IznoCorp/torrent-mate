-- 044: a sheet's category a person chose stays theirs through every rescrape.
--
-- A sheet the application wrote is judged again at each scrape, category included. The one it writes over a sheet a
-- person edited keeps their category: recorded as the application's own and nothing more, the next scrape judged that
-- category again and lost it. Whether it is theirs is kept here with the content that holds it.

BEGIN TRANSACTION;

ALTER TABLE written_file ADD COLUMN category_by_person INTEGER NOT NULL DEFAULT 0 CHECK (category_by_person IN (0, 1));

PRAGMA user_version = 44;

COMMIT;
