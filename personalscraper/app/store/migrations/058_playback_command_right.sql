-- 058: the home commands the televisions of the home by default, and not the guests (the operator, 2027-01-01).
--
-- Stopping anybody's playback stays the Admin's, who holds no row.

BEGIN TRANSACTION;

INSERT OR IGNORE INTO role_right (role_id, right_name)
SELECT id, 'playback.command' FROM role WHERE id = 'household';

PRAGMA user_version = 58;

COMMIT;
