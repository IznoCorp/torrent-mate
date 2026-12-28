-- 035: the other ids of a title an account rejected.
--
-- A card is rejected under the id of the provider that recommended it, a Trakt slug for one. The same film comes back
-- under its TMDB id from another source, or from a follow rule: compared by the first id alone, it read as never
-- refused, and a rule allowed to ask by itself would have asked for it. The ids known when it was rejected are kept
-- beside it, as « provider:id » separated by spaces; a rejection made before this names none.

BEGIN TRANSACTION;

ALTER TABLE suggestion_rejection ADD COLUMN also_ids TEXT NOT NULL DEFAULT '';

PRAGMA user_version = 35;

COMMIT;
