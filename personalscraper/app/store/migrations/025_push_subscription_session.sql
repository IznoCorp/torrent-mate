-- A push device is registered for a session, and goes silent when that session ends.
--
-- ``push_subscription.session_id``  the session whose request last sent the token. NULL for a device
--                  registered before this script: no session's end touches it, until its next
--                  registration ties it. No foreign key: a session row is deleted only with its
--                  account, which takes the account's devices with it.
-- ``push_subscription_signed_out``  every revocation of a session — signing out, from Profil, a
--                  password change or reset, an account cut — writes ``session.revoked_at``; the
--                  trigger revokes the session's devices in that same statement.
--
-- Times are epoch ``time.time()``. ``PRAGMA user_version`` inside the transaction: the column, the
-- trigger and the version commit together.

BEGIN TRANSACTION;

ALTER TABLE push_subscription ADD COLUMN session_id INTEGER;

CREATE INDEX push_subscription_session ON push_subscription(session_id) WHERE revoked_at IS NULL;

CREATE TRIGGER push_subscription_signed_out
AFTER UPDATE OF revoked_at ON session
WHEN NEW.revoked_at IS NOT NULL
BEGIN
    UPDATE push_subscription SET revoked_at = NEW.revoked_at, revoked_reason = 'signed_out'
    WHERE session_id = NEW.id AND revoked_at IS NULL;
END;

PRAGMA user_version = 25;

COMMIT;
