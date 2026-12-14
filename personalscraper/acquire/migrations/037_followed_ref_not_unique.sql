-- 037: a follow is no longer unique by the whole text of its ids (k9 P17a, DESIGN § 2.6, K3).
--
-- ``ux_followed_media_ref`` (004) made ``followed_series.media_ref_json`` unique as a whole text: the
-- same show stored ``{tvdb: X}`` and later ``{tvdb: X, tmdb: Y}`` was two rows it never caught, and a
-- film and a show holding the same text could not both exist. A follow is found by its ids and its
-- kind (``FollowRepository.find_all_by_ref``), which ``add`` merges into one row in one transaction:
-- the index was only a backstop, and now stands in its way. ``add`` writes a plain ``INSERT``.
--
-- The rows are untouched: dropping an index loses no data. A duplicate written before the merge
-- existed stays what it is, listed by the reprise (K3 O-13), never folded here.
--
-- Wrapped in one transaction (the pattern of 008 onwards) so the DDL and the user_version bump commit
-- together.

BEGIN TRANSACTION;

DROP INDEX IF EXISTS ux_followed_media_ref;

INSERT OR IGNORE INTO schema_version(version) VALUES (37);
PRAGMA user_version = 37;

COMMIT;
