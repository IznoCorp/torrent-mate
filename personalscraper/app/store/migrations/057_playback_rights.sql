-- 057: who holds PlexRemote's reads by default (the operator, 2027-01-01).
--
-- Everyone sees their own history; the home also sees what plays now at home. Everybody's history and stopping
-- anybody's playback stay the Admin's, who holds no row. A role deleted since the baseline is left deleted.

BEGIN TRANSACTION;

INSERT OR IGNORE INTO role_right (role_id, right_name)
SELECT id, 'playback.view' FROM role WHERE id IN ('household', 'plex-guest', 'requester', 'local-guest');

INSERT OR IGNORE INTO role_right (role_id, right_name)
SELECT id, 'playback.see.home' FROM role WHERE id = 'household';

PRAGMA user_version = 57;

COMMIT;
