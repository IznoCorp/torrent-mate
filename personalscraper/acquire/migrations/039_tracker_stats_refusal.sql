-- 039: what the last account read of a tracker came to when it gave no figure (row 535).
--
-- c411 answered the hourly ``GET /api/user/profile`` with 403 « the key lacks profile:read » for a week and the
-- tracker's card read « Ratio inconnu » with no reason: the refusal was asked ``t=caps`` after, and only that
-- outcome reached ``tracker_health``. ``stats_refusal`` keeps the account read's own outcome: ``NULL`` when the
-- last read gave figures (or none was made), else the failure's kind (``scope`` for a key without the right,
-- ``auth``, ``api``, ``circuit``, ``timeout``…). The roster turns it into the reason the card says.
--
-- A row written before this keeps ``NULL``: the next poll writes the real outcome.

BEGIN TRANSACTION;

ALTER TABLE tracker_health ADD COLUMN stats_refusal TEXT;

INSERT OR IGNORE INTO schema_version(version) VALUES (39);
PRAGMA user_version = 39;

COMMIT;
