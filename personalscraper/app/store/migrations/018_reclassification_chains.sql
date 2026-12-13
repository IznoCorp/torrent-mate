-- The reclassification records older than 017 are read as chains (K4b, DESIGN § 2.12).
--
-- 017 made each record it found a medium of its own. A medium moved twice before it then held two
-- media, and the first claimed the place it had only passed through: another folder put there
-- answered for it, so removing that folder forgot a move of the held one.
--
-- A record goes on from an earlier one when it moves out of the folder that one put a folder in, and
-- no record between them moved out of it: the first move out since is the same folder's, any later
-- one another's. A chain takes the ``medium`` of its first record. The records 017's verbs wrote
-- already share one along each chain.
--
-- Data only. ``PRAGMA user_version`` inside the transaction.

BEGIN TRANSACTION;

WITH RECURSIVE
    link (id, previous) AS (
        SELECT
            move.id,
            (
                SELECT earlier.id
                FROM reclassification AS earlier
                WHERE earlier.to_path = move.from_path
                    AND earlier.id < move.id
                    AND NOT EXISTS (
                        SELECT 1
                        FROM reclassification AS since
                        WHERE since.from_path = earlier.to_path AND since.id > earlier.id AND since.id < move.id
                    )
                ORDER BY earlier.id DESC
                LIMIT 1
            )
        FROM reclassification AS move
    ),
    chain (id, head) AS (
        SELECT id, id FROM link WHERE previous IS NULL
        UNION ALL
        SELECT link.id, chain.head FROM link JOIN chain ON link.previous = chain.id
    )
UPDATE reclassification
SET medium = (
    SELECT head.medium
    FROM chain JOIN reclassification AS head ON head.id = chain.head
    WHERE chain.id = reclassification.id
);

PRAGMA user_version = 18;

COMMIT;
