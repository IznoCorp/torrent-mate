-- A release back later opens a new tunnel on its hash (K4b, DESIGN § 2.6).
--
-- A tunnel closed ``files_absent`` or ``torrent_removed`` kept its hash for good: 014's unique index
-- forbade a second tunnel on it, so files back on the disk, or a torrent added again, had no way
-- back. The index now covers the tunnels not closed: a hash has one tunnel on its way or done, and
-- any number of closed ones beside it. ``TunnelRepository.by_hash`` reads the open one first.
--
-- No row touched: the rows 014 allowed are all allowed here. ``PRAGMA user_version`` inside the
-- transaction.

BEGIN TRANSACTION;

DROP INDEX tunnel_info_hash;

CREATE UNIQUE INDEX tunnel_info_hash ON tunnel (info_hash) WHERE info_hash IS NOT NULL AND state != 'closed';

PRAGMA user_version = 21;

COMMIT;
