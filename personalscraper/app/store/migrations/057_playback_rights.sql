-- 057: nobody but the Admin, who holds no row, sees who watches what (the operator, 2027-01-01, 16:15).
--
-- « Les infos de qui lit quoi [...] sont réservées à l'admin uniquement » : no role receives ``playback.view``,
-- ``playback.see.home`` nor ``playback.see.all``. Comptes gives them to whoever the Admin chooses.

BEGIN TRANSACTION;

PRAGMA user_version = 57;

COMMIT;
