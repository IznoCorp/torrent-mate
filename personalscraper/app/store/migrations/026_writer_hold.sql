-- What the writer of the staging and the library is read from: the child's pid, and the lease's holder kind.
--
-- ``run_request.child_pid``       the process a maintenance request's worker spawned to run its command,
--                  recorded by the worker at spawn, before the child writes anything. NULL for every other
--                  request and for one whose worker has not spawned yet. A worker killed outright leaves
--                  it behind, which is how the request is still read as a writer while the child runs.
-- ``run_lease.holder_kind``       who holds the lease: the supervisor (every row until this script, and the
--                  default) or a hand command that took it for its life.
-- ``run_lease.holder_command``    the command's name, when ``holder_kind`` is ``command``; NULL otherwise.
--
-- Additive: three columns, no row is rewritten and nothing reads them yet but ``hold.writer``. Times are
-- epoch ``time.time()``. ``PRAGMA user_version`` inside the transaction: the columns and the version
-- commit together.

BEGIN TRANSACTION;

ALTER TABLE run_request ADD COLUMN child_pid INTEGER;

ALTER TABLE run_lease ADD COLUMN holder_kind TEXT NOT NULL DEFAULT 'supervisor' CHECK (holder_kind IN ('supervisor', 'command'));

ALTER TABLE run_lease ADD COLUMN holder_command TEXT;

PRAGMA user_version = 26;

COMMIT;
