-- 062: the named accesses an account gives to an assistant (the operator, 2027-01-02).
--
-- One row per access: the sha256 of its key (the key itself is never stored), its reach, its last use and its
-- expiry. A revoked row is kept, dated; a row leaves with its account.

BEGIN TRANSACTION;

CREATE TABLE assistant_access (
    id           INTEGER PRIMARY KEY,
    account_id   TEXT    NOT NULL REFERENCES account (id) ON DELETE CASCADE,
    name         TEXT    NOT NULL,
    key_hash     TEXT    NOT NULL UNIQUE,
    reach        TEXT    NOT NULL CHECK (reach IN ('read', 'full')),
    created_at   REAL    NOT NULL,
    expires_at   REAL    NOT NULL,
    last_used_at REAL,
    revoked_at   REAL
);

CREATE INDEX idx_assistant_access_account ON assistant_access (account_id);

PRAGMA user_version = 62;

COMMIT;
