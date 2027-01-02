-- 061: the Plex profiles an account shares beside its own (the operator, 2027-01-02).
--
-- Two people watch on one profile of the owner's Plex Home: what is watched there counts as watched by each account it
-- is given to, for the new seasons, the suggestions and the titles seen. Only an Admin writes it. A row leaves with
-- its account.

BEGIN TRANSACTION;

CREATE TABLE shared_plex_profile (
    account_id TEXT    NOT NULL REFERENCES account (id) ON DELETE CASCADE,
    person_id  INTEGER NOT NULL REFERENCES plex_person (id) ON DELETE CASCADE,
    PRIMARY KEY (account_id, person_id)
);

PRAGMA user_version = 61;

COMMIT;
