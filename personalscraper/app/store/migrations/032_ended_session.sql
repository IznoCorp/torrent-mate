-- 032: why a session ended, kept a bounded time for the browser that still holds its cookie.
--
-- A deleted account takes its sessions with it, and a password an administrator changed only marks them
-- revoked: the person read « session expired » and tried a password that no longer was one. A row keeps the
-- hash of the cookie value and the reason, and nothing of the account: no key, no name, no e-mail. Only the
-- browser that presents that value is answered, so nobody learns whether an e-mail has an account.
--
-- ``session_id`` keeps the key of a session deleted with its account from being given again: a replaced cookie
-- value and an open event stream name their session by that key.

BEGIN TRANSACTION;

CREATE TABLE ended_session (
    session_id INTEGER PRIMARY KEY,
    token_hash TEXT NOT NULL UNIQUE,            -- sha256 hex of the cookie value, as ``session`` keeps it
    reason     TEXT NOT NULL CHECK (reason IN ('account_deleted', 'password_reset')),
    ended_at   REAL NOT NULL
);

PRAGMA user_version = 32;

COMMIT;
