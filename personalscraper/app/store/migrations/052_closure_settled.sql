-- 052: a closed journey is marked seen once, for everybody.
--
-- The mark was kept per account: a card one person had settled months ago came back whole to an account just allowed to
-- see the others' acquisitions. It stands on the closure now, with who set it and when; a closure somebody had already
-- marked is settled for all, by the first who did. No key to ``account``: deleting one would bring its closures back.
-- ``closure_seen`` stays as it was, for the version before this one.

BEGIN TRANSACTION;

ALTER TABLE tunnel ADD COLUMN closure_seen_at INTEGER;     -- NULL: still to read
ALTER TABLE tunnel ADD COLUMN closure_seen_by TEXT;        -- the account

UPDATE tunnel SET
    closure_seen_at = (SELECT min(seen_at) FROM closure_seen WHERE tunnel_id = tunnel.id),
    closure_seen_by = (SELECT account_id FROM closure_seen WHERE tunnel_id = tunnel.id ORDER BY seen_at, rowid LIMIT 1)
WHERE id IN (SELECT tunnel_id FROM closure_seen);

PRAGMA user_version = 52;

COMMIT;
