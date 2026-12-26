# personalscraper/core/sqlite/_migrate.py
"""SQL migration applier — applies pending *.sql scripts in sorted order.

Event-free: no EventBus, no domain imports.
"""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Callable
from pathlib import Path

from personalscraper.core.sqlite.errors import SqliteBaselineError, SqliteMigrationError, SqliteSchemaNewerError
from personalscraper.logger import get_logger

log = get_logger("core.sqlite.migrate")


def safe_rollback(conn: sqlite3.Connection) -> None:
    """Roll back *conn* best-effort, ignoring "no transaction active" errors.

    Args:
        conn: The connection to roll back.
    """
    try:
        conn.execute("ROLLBACK")
    except sqlite3.Error:
        pass


def _migration_version(sql_path: Path) -> int:
    """Extract the leading integer from a migration filename.

    For example, ``001_init.sql`` → ``1``, ``042_add_col.sql`` → ``42``.

    Args:
        sql_path: Path to a ``*.sql`` migration file.

    Returns:
        The leading integer portion of the filename as an ``int``.

    Raises:
        ValueError: If the filename does not start with a numeric prefix.
    """
    stem = sql_path.stem  # e.g. "001_init"
    prefix = stem.split("_")[0]
    return int(prefix)


def _db_path_from_conn(conn: sqlite3.Connection) -> Path | None:
    """Attempt to derive the filesystem path of an open connection.

    Queries ``PRAGMA database_list`` for the ``main`` database filename.
    Returns ``None`` for in-memory or unnamed databases.

    Args:
        conn: An open :class:`sqlite3.Connection`.

    Returns:
        The :class:`~pathlib.Path` of the DB file, or ``None`` if in-memory.
    """
    for _seq, _name, filename in conn.execute("PRAGMA database_list"):
        if _name == "main" and filename:
            return Path(filename)
    return None


def _snapshot(conn: sqlite3.Connection, bak_path: Path) -> None:
    """Write a whole, self-contained copy of the store *conn* is open on to *bak_path*.

    The copy is made by SQLite's backup API into a temporary file beside it, then moved into
    place: a backup interrupted halfway leaves the previous ``.bak`` as it was, never a torn file
    under the final name. A ``.bak`` of the same version left by an earlier attempt is replaced.

    Args:
        conn: Open connection to the store; it must not be inside a transaction.
        bak_path: Where the backup is to be.
    """
    partial = bak_path.with_name(bak_path.name + ".partial")
    partial.unlink(missing_ok=True)
    target = sqlite3.connect(partial)
    try:
        conn.backup(target)
    except BaseException:
        target.close()
        partial.unlink(missing_ok=True)
        raise
    target.close()
    os.replace(partial, bak_path)


def _schema_state(conn: sqlite3.Connection) -> tuple[int, int]:
    """Read what tells whether a script changed the store's schema: its version and its schema cookie.

    Args:
        conn: Open connection to the store.

    Returns:
        ``PRAGMA user_version`` and ``PRAGMA schema_version`` (SQLite raises the second at every
        schema change).
    """
    return (
        conn.execute("PRAGMA user_version").fetchone()[0],
        conn.execute("PRAGMA schema_version").fetchone()[0],
    )


def _commits_seen(witness: sqlite3.Connection | None) -> int | None:
    """Read, from a second connection, the counter SQLite raises at every commit made to the store.

    ``PRAGMA data_version`` changes on a connection when ANOTHER connection commits, and only
    then: a transaction that was rolled back, by the script, by the runner or by SQLite itself
    (a full disk, an I/O error), leaves it as it was.

    Args:
        witness: A connection to the store other than the one the script runs on, or ``None``.

    Returns:
        The counter, or ``None`` when there is no witness or it could not read the store.
    """
    if witness is None:
        return None
    try:
        version: int = witness.execute("PRAGMA data_version").fetchone()[0]
    except sqlite3.Error:
        return None
    return version


def _restore(conn: sqlite3.Connection, bak_path: Path) -> None:
    """Copy a pre-migration backup back into the store *conn* is open on, through SQLite.

    The backup API writes the store's pages in one write transaction of *conn*: in WAL mode the
    restore goes through the WAL like any commit, so a process holding the store open reads the
    restored store whole, and the file is never rewritten under it.

    Args:
        conn: Open connection to the store, outside any transaction.
        bak_path: The backup taken before the failed script.
    """
    source = sqlite3.connect(bak_path)
    try:
        source.backup(conn)
    finally:
        source.close()


def _undo_failed_script(
    conn: sqlite3.Connection,
    ver: int,
    bak_path: Path | None,
    schema_before: tuple[int, int],
    witness: sqlite3.Connection | None,
    commits_before: int | None,
) -> None:
    """Undo a script that failed, never by writing over the store file, then close *conn* and *witness*.

    The store is shared by the processes of its environment, in WAL mode. Writing the backup's
    bytes over the main file left their ``-wal`` untouched (a half-applied change stayed what every
    reader saw, over a file that no longer matched it) and erased whatever another process had
    committed since the snapshot. So:

    - a script of which nothing was committed is undone by the rollback (its own transaction still
      open, or one SQLite ended itself on a full disk or an I/O error), and the store is then as
      it was before the script: nothing is restored, nothing overwritten;
    - a script that committed part of itself is restored through SQLite's backup API onto *conn*:
      one write transaction every open connection reads whole.

    What tells the two apart is whether a commit reached the store: the schema state *conn* reads,
    and the commit counter the witness reads. A witness that could not read counts as a commit
    only when the script had left its transaction.

    A restore that fails in its turn (a full disk fails it as it failed the script) is logged with
    the backup's path and raises nothing: the script's failure is what the caller is told, and the
    connections are closed whatever happened.

    Args:
        conn: The connection the script failed on.
        ver: The script's number.
        bak_path: The snapshot taken before the script, or ``None`` when none was.
        schema_before: :func:`_schema_state` read before the script.
        witness: The second connection opened before the script, or ``None``.
        commits_before: :func:`_commits_seen` read on the witness before the script.
    """
    failed_in_transaction = conn.in_transaction
    safe_rollback(conn)
    try:
        commits_after = _commits_seen(witness)
        if commits_before is None or commits_after is None:
            committed = not failed_in_transaction
        else:
            committed = commits_after != commits_before
        if (committed or _schema_state(conn) != schema_before) and bak_path is not None and bak_path.exists():
            _restore(conn, bak_path)
    except (sqlite3.Error, OSError) as restore_exc:
        log.error(
            "core.sqlite.migration.restore_failed",
            version=ver,
            backup=str(bak_path) if bak_path is not None else None,
            error=str(restore_exc),
        )
    finally:
        if witness is not None:
            witness.close()
        conn.close()


def refuse_shared_numbers(conn: sqlite3.Connection, dir_: Path) -> None:
    """Refuse a directory in which two scripts share a number.

    The runner applies the scripts above the store's version in number order: of two scripts
    sharing a number, the first raised the version and the second was skipped, saying nothing.

    Args:
        conn: Open :class:`sqlite3.Connection` to the store; closed before the refusal.
        dir_: Directory that holds the store's ``*.sql`` scripts.

    Raises:
        SqliteMigrationError: Two scripts share a number; the message names them, and nothing
            was snapshotted, migrated or written.
    """
    by_number: dict[int, list[str]] = {}
    for path in sorted(dir_.glob("*.sql")):
        if not path.is_file():
            continue
        try:
            by_number.setdefault(_migration_version(path), []).append(path.name)
        except (ValueError, IndexError):
            continue  # the runner warns of an unparseable name and skips it
    shared = [names for names in by_number.values() if len(names) > 1]
    if not shared:
        return
    named = "; ".join(" and ".join(names) for names in shared)
    log.error("core.sqlite.migration.shared_number", scripts=named)
    conn.close()
    raise SqliteMigrationError(f"Migration scripts share a number, one would be skipped: {named}")


def refuse_newer_schema(conn: sqlite3.Connection, dir_: Path) -> None:
    """Refuse a store whose schema is newer than the code's highest migration.

    The checkouts of this host share their stores, so a store may have been
    migrated by a newer checkout: code that does not know its tables must
    neither migrate nor write it. :func:`apply_migrations` runs this check
    first; a writer that opens a store with a raw ``sqlite3.connect`` runs it
    right after the connect, before its first write.

    Args:
        conn: Open :class:`sqlite3.Connection` to the store.
        dir_: Directory that holds the store's ``*.sql`` migration scripts.

    Raises:
        SqliteSchemaNewerError: The store's ``PRAGMA user_version`` is higher
            than the highest script number in *dir_*; ``store.schema_newer_than_code``
            is logged (path, found, known) and *conn* is closed first.
    """
    current_version: int = conn.execute("PRAGMA user_version").fetchone()[0]
    known_version = max((_migration_version(p) for p in dir_.glob("*.sql") if p.is_file()), default=0)
    if current_version <= known_version:
        return
    db_path = _db_path_from_conn(conn)
    log.error(
        "store.schema_newer_than_code",
        path=str(db_path) if db_path is not None else ":memory:",
        found=current_version,
        known=known_version,
    )
    conn.close()
    raise SqliteSchemaNewerError(
        f"{db_path or ':memory:'} is at schema version {current_version}, newer than the "
        f"highest migration this code knows ({known_version}); refusing to open it",
        db_path=str(db_path or ":memory:"),
        found=current_version,
        known=known_version,
    )


def _baseline_of(dir_: Path) -> int | None:
    """Return the number of the baseline a script directory holds, if it holds one.

    A baseline is a script named ``<NNN>_baseline.sql``: it builds the whole schema at version
    ``NNN`` instead of stepping from an older one.

    Args:
        dir_: Directory that holds the store's ``*.sql`` scripts.

    Returns:
        The baseline's number, or ``None`` for a plain chain of migrations.
    """
    numbers = [_migration_version(p) for p in dir_.glob("*_baseline.sql") if p.is_file()]
    return max(numbers) if numbers else None


def refuse_unbaselined(conn: sqlite3.Connection, dir_: Path) -> None:
    """Refuse a store of a baseline directory that is neither empty nor at the baseline's number or above.

    A baseline has no step from an older schema: applying it on a store made by the chain it
    replaced would half-write it. The store is left as it is, *conn* is closed, and the error names
    the file and the two numbers, so its owner knows what to rebuild. A directory that holds no
    baseline is not concerned.

    Args:
        conn: Open :class:`sqlite3.Connection` to the store.
        dir_: Directory that holds the store's ``*.sql`` scripts.

    Raises:
        SqliteBaselineError: The directory holds a baseline, and the store has a schema (a table, or
            a ``PRAGMA user_version``) below the baseline's number; ``store.not_at_baseline``
            is logged (path, found, baseline).
    """
    baseline = _baseline_of(dir_)
    if baseline is None:
        return
    found: int = conn.execute("PRAGMA user_version").fetchone()[0]
    if found >= baseline:
        return  # at the baseline, or past it by the ordinary migrations that follow it
    if found == 0 and conn.execute("SELECT count(*) FROM sqlite_master").fetchone()[0] == 0:
        return
    db_path = _db_path_from_conn(conn)
    log.error(
        "store.not_at_baseline",
        path=str(db_path) if db_path is not None else ":memory:",
        found=found,
        baseline=baseline,
    )
    conn.close()
    raise SqliteBaselineError(
        f"{db_path or ':memory:'} is at schema version {found}, neither empty nor at or above the baseline "
        f"({baseline}); refusing to open it, rebuild it"
    )


def apply_migrations(
    conn: sqlite3.Connection,
    dir_: Path,
    *,
    error_factory: Callable[[int], BaseException] | None = None,
) -> None:
    """Apply pending SQL migration scripts to *conn* in version order.

    Discovers every ``*.sql`` file in *dir_* whose leading numeric prefix is
    greater than the current ``PRAGMA user_version``, sorts them by that
    number, and applies each in turn.

    For each pending migration:

    1. **Snapshot** — write a ``.pre-migration-<ver>.bak`` backup of the DB
       file (sibling of the DB, via :meth:`~pathlib.Path.read_bytes` /
       :meth:`~pathlib.Path.write_bytes`).  Skipped — with a warning — when
       the connection is in-memory (no derivable DB path), and skipped for
       every script of the run when the store is new and empty (no schema
       object, ``user_version`` 0): there is nothing to protect.
    2. **Apply** — execute the script via :meth:`~sqlite3.Connection.executescript`.
       ``executescript`` auto-commits every statement that runs outside an
       explicit transaction, so each script owns ONE ``BEGIN … COMMIT`` holding
       its whole body and its ``PRAGMA user_version`` bump (only the
       ``PRAGMA foreign_keys`` toggles, no-ops inside a transaction, sit
       outside it). A crash mid-script then leaves the store as it was before
       the script, and the next attempt snapshots a whole store, never a
       half-applied one.
    3. **Success** — log ``core.sqlite.migration.applied`` with the version number.
    4. **Failure** — log ``core.sqlite.migration.failed``, roll back, and raise an exception
       (chained from the original exception). A script of which nothing was committed (it failed
       inside its own transaction, or SQLite ended that transaction itself: a full disk, an I/O
       error) is undone by the rollback and nothing is restored; one that committed part of
       itself is restored from the snapshot (if one was taken) through SQLite's backup API, never
       by writing over the store file: the processes that hold the store open read the restore
       whole. A restore that fails in its turn is logged (``core.sqlite.migration.restore_failed``,
       with the backup's path) and changes nothing to what is raised.

    A directory that holds a baseline (``<NNN>_baseline.sql``, the whole schema at version ``NNN``)
    is no chain: an empty store takes the script, a store at ``NNN`` is left alone, and any other
    is refused by :func:`refuse_unbaselined` before anything is snapshotted or written.

    The function is idempotent: if all migrations are already applied
    (``PRAGMA user_version`` = highest script number), it is a no-op.

    **Newer schema refused**: a store whose ``PRAGMA user_version`` is HIGHER
    than the highest script number was migrated by a newer checkout of the code
    (the checkouts of this host share their stores). It is refused before
    anything is snapshotted, migrated or written: ``store.schema_newer_than_code``
    is logged, *conn* is closed and :class:`SqliteSchemaNewerError` raised —
    never ``error_factory``'s « migration N failed », since none was attempted.

    Args:
        conn: Open :class:`sqlite3.Connection` to the database.
        dir_: Directory that contains the ``*.sql`` migration scripts.
        error_factory: Optional callable that builds a rich exception from
            the failed migration version.  When ``None``, a bare
            :class:`SqliteMigrationError` with a human-readable message is raised.

    Raises:
        SqliteSchemaNewerError: When the store's ``user_version`` is higher than
            the highest script number in *dir_*.
        SqliteMigrationError: Also when two scripts of *dir_* share a number
            (:func:`refuse_shared_numbers`), whatever ``error_factory`` is: none was attempted.
        SqliteBaselineError: When *dir_* holds a baseline (``<NNN>_baseline.sql``) and the store
            is neither empty nor at ``NNN``; it is refused whole, before any snapshot.
        SqliteMigrationError: When a migration script fails and no
            ``error_factory`` is supplied.
        BaseException: Whatever ``error_factory(version)`` returns, when supplied.

            **Closed-connection invariant**: on EVERY failure path *conn* has
            already been ``.close()``-d, a failed restore included: a script that
            fails inside its own ``BEGIN`` leaves an open transaction holding the
            writer lock — the connection is rolled back and closed rather than
            handed back poisoned. Callers MUST re-open a fresh connection before
            issuing further queries; reusing the closed *conn* will raise
            ``sqlite3.ProgrammingError``.
    """
    # Resolve current schema version from the database.
    current_version: int = conn.execute("PRAGMA user_version").fetchone()[0]

    # Collect and sort all *.sql migration scripts by their leading number.
    scripts = sorted(
        (p for p in dir_.glob("*.sql") if p.is_file()),
        key=_migration_version,
    )

    db_path: Path | None = _db_path_from_conn(conn)

    refuse_newer_schema(conn, dir_)
    refuse_unbaselined(conn, dir_)
    refuse_shared_numbers(conn, dir_)

    # A store with no schema object at all (a file just created, or left empty) has nothing a
    # snapshot could protect: judged once, before the first script, so the later scripts of the
    # same run — each of which sees the tables of the one before — are not snapshotted either.
    # A failed script then leaves a partly migrated NEW store, which the next attempt resumes.
    store_was_empty = current_version == 0 and conn.execute("SELECT count(*) FROM sqlite_master").fetchone()[0] == 0

    for script in scripts:
        try:
            ver = _migration_version(script)
        except (ValueError, IndexError):
            log.warning("core.sqlite.migration.skip_unparseable", file=str(script))
            continue

        if ver <= current_version:
            # Already applied; idempotent skip.
            continue

        # --- Step 1: take a pre-migration snapshot ---
        # Through SQLite's backup API, which reads the database as the connection sees it,
        # WAL included. A raw copy of the main file lacks whatever the WAL still holds, and a
        # checkpoint cannot be forced while a reader pins an older snapshot of the WAL.
        bak_path: Path | None = None
        if store_was_empty:
            log.debug("core.sqlite.migration.no_snapshot", version=ver, reason="new empty database; nothing to protect")
        elif db_path is not None:
            bak_path = db_path.parent / f"{db_path.name}.pre-migration-{ver}.bak"
            _snapshot(conn, bak_path)
        else:
            log.warning(
                "core.sqlite.migration.no_snapshot",
                version=ver,
                reason="in-memory database; skipping backup",
            )

        # --- Step 2: apply the script ---
        sql_text = script.read_text(encoding="utf-8")
        before = _schema_state(conn)
        # Only a store that has a snapshot can be restored, so only it needs the witness.
        witness = sqlite3.connect(db_path) if bak_path is not None and db_path is not None else None
        commits_before = _commits_seen(witness)
        try:
            conn.executescript(sql_text)
        except Exception as exc:  # catch-all so we can restore + re-raise
            log.error(
                "core.sqlite.migration.failed",
                version=ver,
                error=str(exc),
            )
            _undo_failed_script(conn, ver, bak_path, before, witness, commits_before)
            raise (
                error_factory(ver) if error_factory is not None else SqliteMigrationError(f"Migration {ver} failed")
            ) from exc
        if witness is not None:
            witness.close()

        # --- Step 3 (success): log and advance current_version tracker ---
        log.info(
            "core.sqlite.migration.applied",
            version=ver,
            script=script.name,
        )
        current_version = ver
