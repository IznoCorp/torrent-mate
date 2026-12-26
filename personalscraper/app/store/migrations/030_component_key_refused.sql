-- 030: a dependency that refuses its key is not said silent ([947]).
--
-- A metadata provider answering 401 or 403 answers: it refuses the key it is given. ``component_state`` held
-- two judged states and no cause, so Système's card and the push said such a provider « does not answer ».
-- The row now keeps whether its last failed look was a refused key; every row there is starts at 0, and the
-- next look writes what it saw.

BEGIN TRANSACTION;

ALTER TABLE component_state ADD COLUMN key_refused INTEGER NOT NULL DEFAULT 0 CHECK (key_refused IN (0, 1));

PRAGMA user_version = 30;

COMMIT;
