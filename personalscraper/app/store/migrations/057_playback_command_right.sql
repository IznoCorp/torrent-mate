-- 057: who holds PlexRemote's rights by default (the operator, 2027-01-01).
--
-- The home commands its televisions (``playback.command``). Who watches what (``playback.view``) and stopping
-- anybody's playback (``playback.stop``) are the Admin's alone, who holds no row. A role deleted since the baseline is
-- left deleted.

BEGIN TRANSACTION;

INSERT OR IGNORE INTO role_right (role_id, right_name)
SELECT id, 'playback.command' FROM role WHERE id = 'household';

PRAGMA user_version = 57;

COMMIT;
