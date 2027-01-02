"""Scan and reconciliation indexer command functions."""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING

import typer

from personalscraper.conf.environment import is_sandboxed
from personalscraper.conf.sandbox_guard import sandbox_roots
from personalscraper.core.event_bus import EventBus

# Kept under this module's name: the scan and the repair commands, and their tests, read it here.
from personalscraper.core.run_history_port import INCOMPLETE_EXIT as INCOMPLETE_EXIT
from personalscraper.i18n import t
from personalscraper.indexer import cli as indexer_cli
from personalscraper.indexer.failures import failure_words
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from typing import Any

    from personalscraper.conf.models.disks import DiskConfig
    from personalscraper.indexer.scanner import ScanRunResult
    from personalscraper.indexer.schema import DiskRow

log = get_logger("indexer.cli")


def incomplete_run_exit(result: ScanRunResult) -> int:
    """Return the exit code a finished scan's *result* earns: ``0``, or :data:`INCOMPLETE_EXIT`.

    The budget stopping a walk is the run's own plan (the next run resumes), so it
    exits ``0``. A signal cutting the walk, or a requested disk left unwalked for any
    other cause (no mount path, open breaker, unmounted, aborted on an I/O error), is
    not: the job recorded success having read nothing, and the scheduler, the jobs
    lane and the operator's terminal could not tell (J-7).

    Args:
        result: The scan's :class:`~personalscraper.indexer.scanner.ScanRunResult`.

    Returns:
        ``0`` when the run read everything it was asked to, or stopped at its budget;
        :data:`INCOMPLETE_EXIT` otherwise.
    """
    if result.interrupted:
        return INCOMPLETE_EXIT
    if result.unfinished_disk_ids and not result.budget_exhausted:
        return INCOMPLETE_EXIT
    return 0


def _trial_copy(conn: sqlite3.Connection) -> sqlite3.Connection:
    """The index copied in memory, for a trial to work on.

    A savepoint rolled back did not hold a trial: each checkpoint of the walk committed it, so past a hundred files the
    trial wrote; and with two disks, walked by a connection each, it locked them out and failed.

    Args:
        conn: Open connection on the index.

    Returns:
        A connection on the copy, which goes with it.
    """
    from personalscraper.indexer.db import _apply_pragmas  # noqa: PLC0415

    copy = sqlite3.connect(":memory:", isolation_level=None, check_same_thread=False)
    _apply_pragmas(copy)
    conn.backup(copy)
    return copy


def _disks_agreeing(conn: sqlite3.Connection, disks: Sequence[DiskRow], overrides: dict[str, str]) -> set[int]:
    """The disks whose index is as its stored fingerprint says.

    Args:
        conn: Open connection on the index.
        disks: The disks a run is about.
        overrides: The operator's file system overrides, by disk label.

    Returns:
        Their ids; a disk never fingerprinted is among them, having nothing to disagree with.
    """
    from personalscraper.indexer.reconcile import detect_merkle_drift  # noqa: PLC0415

    return {disk.id for disk in disks} - set(detect_merkle_drift(conn, fs_type_overrides=overrides))


def _refresh_fingerprints(conn: sqlite3.Connection, disk_ids: set[int], overrides: dict[str, str]) -> None:
    """Take the fingerprint of the index anew for disks whose index is known to be up to date.

    A full walk left the fingerprint of the disk's first scan, and what the run itself then changed (a file retired, a
    file read in detail) was a drift the diagnosis reported for ever, whatever was indexed again.

    Args:
        conn: Open connection on the index.
        disk_ids: The disks.
        overrides: The operator's file system overrides, by disk label.
    """
    from personalscraper.indexer.repair import _refresh_disk_merkle  # noqa: PLC0415

    for disk_id in sorted(disk_ids):
        try:
            _refresh_disk_merkle(conn, disk_id, overrides)
        except sqlite3.Error as exc:
            log.warning(
                "indexer.cli.index.fingerprint_failed",
                disk_id=disk_id,
                error=str(exc),
                error_type=type(exc).__name__,
            )
    if conn.in_transaction:
        conn.commit()


def _take_replacement(conn: sqlite3.Connection, listed: Sequence[DiskConfig], label: str | None) -> bool:
    """Give a disk said replaced its new identity, and say what the index held on the former one.

    Args:
        conn: The index, or its copy for a dry run.
        listed: The configured disks.
        label: The disk said replaced.

    Returns:
        Whether it was taken; the refusal is printed.
    """
    from personalscraper.indexer.commands._bootstrap import ReplacedDiskRefused, adopt_replaced_disk  # noqa: PLC0415

    try:
        for one in listed:
            if one.id == label:
                held = adopt_replaced_disk(conn, one)
                typer.echo(t("cli_library.indexer_scan.disk_replaced", disk=one.id, files=held), err=True)
                return True
        raise ReplacedDiskRefused(f"{label} is not a configured disk")
    except ReplacedDiskRefused as exc:
        typer.echo(t("cli_library.indexer_scan.disk_not_replaced", reason=str(exc)), err=True)
        return False


def library_index_command(
    *,
    mode: str = "full",
    disk: str | None = None,
    budget_seconds: int | None = None,
    no_budget: bool = False,
    backfill_streams: bool = False,
    dry_run: bool = False,
    wait_for_lock_seconds: int = 0,
    config_path: Path | None = None,
    confirm_bulk_change: bool = False,
    rebuild: bool = False,
    replaced: bool = False,
    event_bus: EventBus,
) -> int:
    """Run an indexer scan (full / quick / incremental / enrich) and print a JSON summary.

    Loads config, acquires the writer lock, opens (or creates) the indexer
    database, applies pending migrations, resolves the disk list, then calls
    :func:`~personalscraper.indexer.scanner.scan` with the requested mode.
    After the scan, :func:`~personalscraper.indexer.outbox.drain_if_present`
    is called so Phase 5 can hook in event dispatch without a signature change.

    Args:
        mode: Scan mode — ``"full"``, ``"quick"``, ``"incremental"``, or ``"enrich"``.
        disk: If provided, restrict the scan to the disk with this label.
            On ``IndexerConfigError("no disk with label 'X'")`` the error
            is printed to stderr and exit code 2 is returned.
        budget_seconds: Maximum wall-clock seconds for the scan.  ``None`` falls
            back to ``cfg.indexer.scan.budget_seconds`` (cron-friendly default).
        no_budget: When ``True``, ignore both ``budget_seconds`` and the config
            default and run with no wall-clock cap.  Use for manual passes that
            must drain every pending file in one go (full enrich after a cold
            Stage A walk); the writer lock is held for the full duration.
        backfill_streams: When ``True`` and ``mode == "enrich"``, runs the
            targeted backfill that re-extracts streams only for files whose
            ``media_stream`` rows are missing migration-004 columns and
            UPDATEs only those columns in place. Rejected with exit code 1
            when paired with any other mode.
        dry_run: When ``True``, the run works on a copy of the index held in
            memory (:func:`_trial_copy`), so no row is persisted.
        wait_for_lock_seconds: Seconds to wait for the writer lock before
            giving up.  ``0`` = fail immediately if locked.
        config_path: Optional explicit path to config.json5 or config
            directory.  When ``None`` the standard resolution order is used.
        confirm_bulk_change: When ``True``, bypass the Merkle delta freeze guard
            in quick mode.  Pass ``--confirm-bulk-change`` to enable.
        rebuild: When ``True`` (``--rebuild``), bypass the corrupt-DB refusal:
            quarantine the existing DB if any and create a fresh one, then run
            a full Stage-A rescan from scratch.  DESIGN §17.1.
        replaced: When ``True`` (``--replaced``), *disk* is a new volume in the place of one that will not come
            back: its identity is taken before the walk. Wants *disk* and the full mode.
        event_bus: Required :class:`~personalscraper.core.event_bus.EventBus`
            threaded from the launchd command boundary. The scanner emits
            :class:`LibraryScanCompleted` once per call; the bus is also
            forwarded to ``open_db`` so the pre-open free-space guard can
            emit :class:`DiskFullWarning`.

    Returns:
        ``0`` on success, ``1`` on infrastructure error, ``2`` on unknown disk,
        ``3`` when a bulk-change freeze is triggered on a disk, ``4``
        (:data:`INCOMPLETE_EXIT`) when the run did not read what it was asked to:
        a shutdown signal cut it, or a requested disk's walk did not finish for a
        reason other than the budget (skipped unmounted or behind an open breaker,
        aborted on an I/O error).
    """
    import json  # noqa: PLC0415

    from personalscraper.conf.loader import (  # noqa: PLC0415
        ConfigNotFoundError,
        ConfigValidationError,
        load_config,
        resolve_config_path,
    )
    from personalscraper.core.sqlite import SqliteMigrationError  # noqa: PLC0415
    from personalscraper.indexer import migrations as _migrations_pkg  # noqa: PLC0415
    from personalscraper.indexer.db import (  # noqa: PLC0415
        IndexerCorruptError,
        IndexerDiskFullError,
        IndexerInvalidPathError,
        IndexerLockError,
        apply_migrations,
        indexer_lock,
        open_db,
    )
    from personalscraper.indexer.merkle import DiskBulkChangeDetected  # noqa: PLC0415
    from personalscraper.indexer.outbox._drain import drain_if_present  # noqa: PLC0415
    from personalscraper.indexer.scanner import (  # noqa: PLC0415
        IndexerConfigError,
        ScanMode,
        ScanRequest,
        filter_disks,
        scan_with,
    )
    from personalscraper.indexer.schema import DiskRow  # noqa: PLC0415

    log.info(
        "indexer.cli.index",
        mode=mode,
        disk=disk,
        dry_run=dry_run,
        rebuild=rebuild,
        no_budget=no_budget,
        config_path=str(config_path) if config_path else None,
    )

    # --- Load config ---
    try:
        cfg = load_config(resolve_config_path(config_path))
    except (ConfigNotFoundError, ConfigValidationError) as exc:
        typer.echo(t("cli_library.indexer_scan.config_error", error=str(exc)), err=True)
        return 1

    db_path = cfg.indexer.db_path
    assert db_path is not None, "indexer.db_path must be resolved"
    migrations_dir = Path(_migrations_pkg.__file__).parent

    # --- Validate mode early (before acquiring the lock) ---
    try:
        scan_mode = ScanMode(mode)
    except ValueError:
        valid_modes = ", ".join(m.value for m in ScanMode)
        typer.echo(t("cli_library.indexer_scan.invalid_mode", mode=mode, valid_modes=valid_modes), err=True)
        return 1

    # --backfill-streams only makes sense for enrich mode (it targets
    # already-enriched files whose stream rows lack the new columns).
    if backfill_streams and scan_mode != ScanMode.enrich:
        typer.echo(t("cli_library.indexer_scan.backfill_requires_enrich"), err=True)
        return 1

    if replaced and (disk is None or scan_mode is not ScanMode.full):
        typer.echo(t("cli_library.indexer_scan.replaced_requires_disk"), err=True)
        return 1

    from contextlib import ExitStack, closing  # noqa: PLC0415

    # --- Acquire writer lock ---
    try:
        with indexer_lock(db_path, timeout=wait_for_lock_seconds):
            # --- Open DB and apply pending migrations ---
            try:
                db_path.parent.mkdir(parents=True, exist_ok=True)
                # Pass rebuild=True to open_db so a corrupt DB is quarantined and a
                # fresh one is created rather than raising IndexerCorruptError.
                conn = open_db(db_path, rebuild=rebuild, event_bus=event_bus)
            except (
                IndexerLockError,
                IndexerCorruptError,
                IndexerDiskFullError,
                IndexerInvalidPathError,
                SqliteMigrationError,  # the base: a failed script or a newer schema
            ) as exc:
                typer.echo(failure_words(exc), err=True)
                return 1

            with closing(conn), ExitStack() as trial:
                try:
                    apply_migrations(conn, migrations_dir)
                except (
                    IndexerLockError,
                    IndexerCorruptError,
                    IndexerDiskFullError,
                    IndexerInvalidPathError,
                    SqliteMigrationError,  # the base: a failed script or a newer schema
                ) as exc:
                    typer.echo(failure_words(exc), err=True)
                    return 1

                if dry_run:
                    conn = trial.enter_context(closing(_trial_copy(conn)))

                # --- Bootstrap disk table on first run if empty ---
                # When the DB is freshly created the ``disk`` table is empty.
                # Without bootstrapping, ``scan`` would silently do nothing.
                # We populate the table from ``Config.disks`` so that the
                # very first ``library-index --mode full`` works out of the box.
                disk_count_row = conn.execute("SELECT COUNT(*) FROM disk").fetchone()
                disk_table_empty: bool = disk_count_row[0] == 0
                disks_bootstrapped: int = 0
                if disk_table_empty and cfg.disks:
                    log.info(
                        "indexer.bootstrap.starting",
                        disk_count=len(cfg.disks),
                    )
                    disks_bootstrapped = indexer_cli._bootstrap_disks_from_config(conn, cfg.disks)
                    log.info(
                        "indexer.bootstrap.done",
                        disks_registered=disks_bootstrapped,
                    )

                # --- Restore the mount of every configured disk that verifies ---
                # A walk on a volume that went away marks its disk unmounted; this
                # is the way back, so a disk returns to the scan, the outbox and
                # deletions as soon as its volume answers again.
                if not dry_run:
                    indexer_cli._restore_disk_mounts(conn, cfg.disks)
                    # A disk listed since the table was filled gets its row here, before the rows are
                    # read: its first scan walks it (row 728).
                    if not disk_table_empty:
                        disks_bootstrapped += indexer_cli._register_newly_listed_disks(conn, cfg.disks)

                # --- A disk said replaced takes its new identity (on the copy, for a dry run) ---
                if replaced and not _take_replacement(conn, cfg.disks, disk):
                    return 1

                # --- Resolve disk list from the ``disk`` table ---
                conn.row_factory = sqlite3.Row
                raw_rows = conn.execute(
                    "SELECT id, uuid, label, mount_path, last_seen_at, merkle_root, "
                    "is_mounted, unreachable_strikes FROM disk"
                ).fetchall()
                disks: list[DiskRow] = [
                    DiskRow(
                        id=r["id"],
                        uuid=r["uuid"],
                        label=r["label"],
                        mount_path=r["mount_path"],
                        last_seen_at=r["last_seen_at"],
                        merkle_root=r["merkle_root"],
                        is_mounted=r["is_mounted"],
                        unreachable_strikes=r["unreachable_strikes"],
                    )
                    for r in raw_rows
                ]

                # --- A sandbox walks no disk row mounted outside its own roots (row 815) ---
                if is_sandboxed():
                    foreign = indexer_cli._rows_outside_sandbox(disks, sandbox_roots(cfg))
                    for row in foreign:
                        typer.echo(
                            t(
                                "cli_library.indexer_scan.disk_outside_sandbox",
                                disk=row.label,
                                path=str(row.mount_path),
                            ),
                            err=True,
                        )
                    if foreign:
                        refused = {row.id for row in foreign}
                        disks = [row for row in disks if row.id not in refused]

                # --- Filter to requested disk label (if provided) ---
                try:
                    filtered_disks = filter_disks(disks, disk)
                except IndexerConfigError as exc:
                    typer.echo(failure_words(exc), err=True)
                    return 2

                # --- Allocate next scan generation ---
                gen_row = conn.execute("SELECT MAX(scan_generation) FROM media_file").fetchone()
                next_gen: int = (gen_row[0] or 0) + 1

                # A walk reads the disk itself; any other pass only adds to what the index held, so it
                # vouches for the disks whose index agreed with its fingerprint before it.
                fs_type_overrides = indexer_cli.build_fs_type_overrides(cfg.disks)
                walks = scan_mode in (ScanMode.full, ScanMode.quick, ScanMode.incremental)
                agreeing = set() if dry_run or walks else _disks_agreeing(conn, filtered_disks, fs_type_overrides)

                # --- Run scan ---
                if no_budget:
                    effective_budget_seconds: int | None = None
                elif budget_seconds is not None:
                    effective_budget_seconds = budget_seconds
                else:
                    effective_budget_seconds = cfg.indexer.scan.budget_seconds

                # The lost outbox rows a completed walk retires must predate the walk.
                walk_started_at = int(time.time())
                try:
                    result = scan_with(
                        ScanRequest(
                            disks=filtered_disks,
                            mode=scan_mode,
                            generation=next_gen,
                            conn=conn,
                            disk_filter=disk,
                            drop_indexes=cfg.indexer.scan.drop_indexes_during_full_scan,
                            budget_seconds=effective_budget_seconds,
                            # A trial's copy has no path: one connection walks every disk in turn.
                            db_path=None if dry_run else db_path,
                            checkpoint_every_n_files=cfg.indexer.scan.checkpoint_every_n_files,
                            confirm_bulk_change=confirm_bulk_change,
                            merkle_delta_freeze_threshold=cfg.indexer.drift.merkle_delta_freeze_threshold,
                            backfill_streams=backfill_streams,
                            max_workers=cfg.indexer.scan.max_workers_total,
                            read_rate_mb_per_sec=cfg.indexer.scan.read_rate_mb_per_sec,
                            paranoia_window_seconds=cfg.indexer.scan.paranoia_window_seconds,
                            # Thread the operator ``DiskConfig.fs_type`` overrides into
                            # the scanner so capability resolution is consistent with
                            # the dispatch (transfer) layer. The map is keyed on the
                            # STABLE ``DiskConfig.id`` (persisted as the immutable
                            # ``DiskRow.label`` by ``_bootstrap_disks_from_config``),
                            # NOT on the mutable ``DiskRow.mount_path`` (rewritten on
                            # remount, NULL on unmount) — so the scanner's per-disk
                            # ``ctx.fs_type_overrides.get(disk.label)`` lookup can never
                            # diverge from the transfer layer after a mount_path change.
                            fs_type_overrides=fs_type_overrides,
                            event_bus=event_bus,
                            # DESIGN §4.1/§5 — pass the loaded config so the
                            # full-mode branch runs the item stage (pass 1) exactly
                            # once, library-wide, before the per-disk file walk.
                            config=cfg,
                        )
                    )
                except DiskBulkChangeDetected as bulk_exc:
                    typer.echo(
                        t(
                            "cli_library.indexer_scan.bulk_restore",
                            disk=repr(bulk_exc.disk_uuid),
                            delta=f"{bulk_exc.delta:.0%}",
                            gone=bulk_exc.gone,
                            changed=bulk_exc.changed,
                            unreadable=bulk_exc.unreadable,
                            asked=bulk_exc.asked,
                        ),
                        err=True,
                    )
                    return 3
                except (IndexerCorruptError, IndexerDiskFullError) as exc:
                    typer.echo(failure_words(exc), err=True)
                    return 1

                # --- Mark missed files (DEV #18 — drift mechanism wire) ---
                # Files on each disk whose ``scan_generation < next_gen`` AND
                # ``deleted_at IS NULL`` have their ``miss_strikes`` incremented.
                # Without this call, ``apply_soft_deletes`` below could never
                # tombstone anything: ``miss_strikes`` would stay at 0 forever.
                # Restricted to ``full`` mode because quick/incremental do not
                # walk every file — bumping strikes there would incorrectly
                # mark visited-but-not-walked files as missed. Skipped on
                # ``dry_run``: a trial counts no miss, and says those counted.
                # A strike claims a file was LOOKED FOR and not found, and three of
                # them tombstone the row. So it may only be raised over ground the
                # walk actually covered — twice guarded below, because a walk can
                # fall short in two unrelated ways and NEITHER was checked:
                #
                #  * the run stopped early. ``budget_exhausted`` covers both the
                #    wall-clock cap and a SIGTERM (the walker raises the same flag
                #    for both). Everything past the stopping point kept its old
                #    generation and would be struck for an absence nobody checked.
                #    The guard is run-level, not per-disk: a truncated run skips
                #    the strike on the disks it DID finish too. Delaying a
                #    legitimate strike by one run is recoverable; a false one is
                #    three runs from a tombstone.
                #  * a disk could not be confirmed. ``mark_missed_files``'s own
                #    docstring states the contract — « the disk must be mounted
                #    (the caller is responsible for checking mount status) » — and
                #    DESIGN §8.2 requires the counters to FREEZE for an
                #    unreachable disk. The product already ships the decision
                #    table for exactly this, tested, and it had never been wired
                #    to anything: ``should_apply_drift_for_disk`` over a live
                #    ``verify_disk_mounted``. It is asked HERE, after the walk,
                #    because a disk can go away mid-run.
                #
                #    The ``disk.is_mounted`` column is NOT the signal, and reading
                #    it instead is a trap worth naming: exactly one code path in
                #    the package ever writes it (the errno branch in
                #    ``_scan_orchestrator``), so a physically unmounted disk, a
                #    sentinel mismatch and an open circuit breaker all leave the
                #    row reading ``is_mounted = 1`` while the walk touched not one
                #    of their files.
                #
                #  * a disk's walk did not finish: skipped behind an open circuit
                #    breaker, or aborted on an I/O error (the run itself recorded
                #    ``ok``). The scan reports those disks in
                #    ``result.unfinished_disk_ids``; none of them is struck.
                #
                # This has fired on the operator's library: 49 553 rows were
                # tombstoned with ``reason='n_strikes'`` on 2026-06-30, on a disk
                # holding 49 476 files, from three truncated full runs at ~1 file
                # visited (scan_run 83, 85, 89). They were NOT consecutive — a
                # complete 49 476-file walk (run 87) sits between the second and
                # the third and did nothing to stop it, because ``miss_strikes``
                # was then a LIFETIME counter; a sighting clears it now
                # (``scanner/_db_writes.py``).
                # One import for the strikes and the ghost pass below, which
                # both ask a live mount verification after the walk.
                from personalscraper.indexer.merkle import verify_disk_mounted  # noqa: PLC0415

                if not dry_run and scan_mode in (ScanMode.full,) and not result.budget_exhausted:
                    from personalscraper.indexer.drift import (  # noqa: PLC0415
                        mark_missed_files,
                        should_apply_drift_for_disk,
                    )

                    completed: list[int] = []
                    for d in filtered_disks:
                        if d.id in result.unfinished_disk_ids:
                            continue
                        if not should_apply_drift_for_disk(d, verify_disk_mounted(d)):
                            continue
                        completed.append(d.id)
                        try:
                            mark_missed_files(conn, d.id, next_gen)
                        except sqlite3.Error as miss_exc:
                            log.warning(
                                "indexer.cli.index.mark_missed_failed",
                                disk_id=d.id,
                                error=str(miss_exc),
                                error_type=type(miss_exc).__name__,
                            )
                    # The same « walk went to its end » fact retires the lost outbox
                    # rows of those disks: the walk re-read what their change was about.
                    from personalscraper.indexer.outbox._drain import retire_lost_rows  # noqa: PLC0415

                    # A row naming no disk is about one of them: it retires only when the
                    # run walked EVERY disk the config lists to its end (each listed disk has
                    # its row and completed; a --disk filter leaves the others unwalked).
                    rowed = {d.label: d.id for d in filtered_disks}
                    every_disk_completed = bool(cfg.disks) and all(
                        dc.id in rowed and rowed[dc.id] in completed for dc in cfg.disks
                    )
                    try:
                        retire_lost_rows(
                            conn,
                            completed,
                            walk_started_at=walk_started_at,
                            every_disk_completed=every_disk_completed,
                        )
                    except sqlite3.Error as retire_exc:
                        log.warning(
                            "indexer.cli.index.retire_lost_rows_failed",
                            error=str(retire_exc),
                            error_type=type(retire_exc).__name__,
                        )
                elif not dry_run and scan_mode in (ScanMode.full,) and result.budget_exhausted:
                    log.warning(
                        "indexer.cli.index.mark_missed_skipped_truncated",
                        scan_run_id=result.scan_run_id,
                        files_visited=result.files_visited,
                    )

                # --- Apply soft-deletes (per disk, post-walk) ---
                # Files that exceeded the miss-strike threshold during the
                # walk are now finalised: deleted_at is set, a deleted_item
                # tombstone is inserted (atomic via SAVEPOINT in
                # drift.apply_soft_deletes).  Skipped on dry_run, on
                # verify mode (which by contract does NOT soft-delete),
                # and on quick mode (no strikes accumulated this walk).
                from personalscraper.indexer.drift import apply_soft_deletes, pending_misses  # noqa: PLC0415

                soft_deleted = 0
                n_strikes = int(cfg.indexer.scan.n_strikes_for_softdelete)
                if not dry_run and scan_mode in (ScanMode.full, ScanMode.incremental):
                    for d in filtered_disks:
                        try:
                            soft_deleted += apply_soft_deletes(conn, d.id, n_strikes)
                        except sqlite3.Error as soft_exc:
                            log.warning(
                                "indexer.cli.index.soft_delete_failed",
                                disk_id=d.id,
                                error=str(soft_exc),
                                error_type=type(soft_exc).__name__,
                            )
                    if soft_deleted:
                        conn.commit()
                # A FILE NOT FOUND IS STILL OWNED until the threshold: the run says how many are in that wait, where it
                # used to say 0 and the page went on showing them as owned with no reason given. READ WHATEVER THE
                # RUN: a trial, or a pass that counts no miss, still names those the earlier ones counted, never « 0 ».
                files_not_found = pending_misses(conn, [d.id for d in filtered_disks], n_strikes)

                # --- Retire ghost items (full mode, post soft-delete) ---
                # An item whose folder is gone and whose files are all
                # tombstoned is deleted, under the 10 % per-disk cap. Asked after
                # the soft-deletes so the files tombstoned by this very run count.
                # Same truncation and mount guards as the strikes above; a dry
                # run reports what would go and writes nothing — and, having
                # skipped the strikes and soft-deletes, it lists only the items
                # whose files were ALREADY tombstoned: a lower bound.
                ghost_items: list[dict[str, object]] = []
                ghost_capped: list[str] = []
                ghost_failed: list[str] = []
                if scan_mode is ScanMode.full and not result.budget_exhausted:
                    # The strikes above are this run's own writes: committed
                    # here, the ghost pass opens a transaction of its own (it
                    # refuses to commit or roll back a caller's).
                    if conn.in_transaction:
                        conn.commit()
                    from personalscraper.indexer.ghost_items import (  # noqa: PLC0415
                        configured_disks,
                        retire_ghost_items,
                    )

                    for d in configured_disks(filtered_disks, cfg):
                        try:
                            ghost_report = retire_ghost_items(conn, d, verify_disk_mounted(d), dry_run=dry_run)
                        except sqlite3.Error as ghost_exc:
                            log.warning(
                                "indexer.cli.index.ghost_items_failed",
                                disk_id=d.id,
                                error=str(ghost_exc),
                                error_type=type(ghost_exc).__name__,
                                exc_info=True,
                            )
                            ghost_failed.append(d.label)
                            continue
                        if ghost_report.capped:
                            ghost_capped.append(d.label)
                            continue
                        ghost_items.extend(
                            {
                                "disk": d.label,
                                "item_id": ghost.item_id,
                                "title": ghost.title,
                                "dispatch_path": ghost.dispatch_path,
                                "reason": ghost.reason,
                            }
                            for ghost in ghost_report.ghosts
                        )

                # --- Drain outbox ---
                drained = drain_if_present(conn, cfg.indexer)
                log.debug("indexer.cli.index.outbox_drained", count=drained)

                # --- Settle the folders gone (full mode, after the ghosts and the pending deletions) ---
                # A walk visits what is there: the row of a folder deleted earlier was never read again.
                gone_folders = 0
                if scan_mode is ScanMode.full and not result.budget_exhausted:
                    from personalscraper.indexer.repair import settle_gone_folders  # noqa: PLC0415

                    for d in filtered_disks:
                        # A disk whose ghosts were too many to retire keeps its folders too.
                        if d.id in result.unfinished_disk_ids or d.label in (*ghost_capped, *ghost_failed):
                            continue
                        try:
                            gone_folders += settle_gone_folders(conn, d, dry_run=dry_run)
                        except sqlite3.Error as folder_exc:
                            log.warning(
                                "indexer.cli.index.gone_folders_failed",
                                disk_id=d.id,
                                error=str(folder_exc),
                                error_type=type(folder_exc).__name__,
                            )
                    if conn.in_transaction:
                        conn.commit()

                # --- Take the fingerprint of what this run left ---
                if not dry_run:
                    walked = {d.id for d in filtered_disks} - set(result.unfinished_disk_ids) if walks else agreeing
                    _refresh_fingerprints(conn, walked, fs_type_overrides)

                # --- Print JSON summary to stdout ---
                summary = {
                    "mode": scan_mode.value,
                    "files_walked": result.files_visited,
                    "dirs_walked": result.dirs_visited,
                    "disks_skipped": result.disks_skipped,
                    "disks_bootstrapped": disks_bootstrapped,
                    "scan_run_id": result.scan_run_id,
                    "status": result.status,
                    # The real value, not a literal. It was hardcoded ``False``
                    # while ``ScanRunResult`` carried the truth, so a run that
                    # stopped at its 30-minute cap read exactly like one that
                    # walked the whole library — in the operator's terminal and in
                    # every cron log. A scan that silently covers less than it
                    # claims is the premise of the strike guard above.
                    "budget_exhausted": result.budget_exhausted,
                    "soft_deleted": soft_deleted,
                    # The files looked for and not found, kept until they are missed often enough.
                    "files_not_found": files_not_found,
                    # Retired, or on a dry run the ones that would be.
                    "ghost_items": ghost_items,
                    "ghost_items_capped": ghost_capped,
                    # Disks whose ghost pass failed (rolled back, logged).
                    "ghost_items_failed": ghost_failed,
                    # A dry run strikes nothing, so an item whose last live
                    # files this run would tombstone is not listed yet.
                    "ghost_items_lower_bound": dry_run,
                    # Folders of deleted media taken out of the index, or that would be.
                    "gone_folders": gone_folders,
                    "dry_run": dry_run,
                    "rebuild": rebuild,
                    # The requested disks whose walk did not finish, and whether a
                    # signal cut the run: a run that read nothing used to exit 0
                    # with a summary that said so nowhere (J-7).
                    "disks_unfinished": len(result.unfinished_disk_ids),
                    "interrupted": result.interrupted,
                    # Rename candidates an incremental walk could not settle: no repair
                    # handler treats them, so the queue keeps them out and they are counted here.
                    "oshash_collisions": result.oshash_collisions,
                    # Full mode: the media folders the item stage could not give an item, per reason
                    # (never silent: each is also logged with its folder).
                    "folders_without_identity": result.folders_without_identity,
                }
                typer.echo(json.dumps(summary))
                return incomplete_run_exit(result)

    except IndexerLockError as exc:
        typer.echo(failure_words(exc), err=True)
        return 1


# ---------------------------------------------------------------------------
# library-verify
# ---------------------------------------------------------------------------


def library_reconcile_command(
    *,
    scopes: Sequence[str] | None = None,
    enqueue_repairs: bool = False,
    clean_fk_orphans: bool = False,
    config_path: Path | None = None,
    event_bus: EventBus,
) -> tuple[int, dict[str, Any]]:
    """Detect index ↔ filesystem divergences without a full rescan.

    Runs the DB-only checks in :mod:`personalscraper.indexer.reconcile`
    and returns a ``(rc, summary)`` tuple.  When ``enqueue_repairs`` is
    True, every divergence is also pushed into ``repair_queue`` so that
    ``library-repair`` can drain them with a wall-clock budget.  The
    partial UNIQUE INDEX from migration 003 deduplicates findings the
    last reconcile already enqueued, so re-running is safe.

    Args:
        scopes: Subset of detector scopes to run.  ``None`` runs all six
            (``merkle``, ``dispatch_path``, ``enrich``, ``release``,
            ``season``, ``item``).
        enqueue_repairs: When True, push findings into ``repair_queue``.
        clean_fk_orphans: When True, delete foreign-key orphan rows (parent
            ``media_item`` gone) under CASCADE (DEV #3). When False (default),
            FK orphans are only detected and reported in the summary so the
            operator can preview the cascade impact before applying.
        config_path: Optional explicit path to config.json5 or config dir.
        event_bus: Required in-process :class:`EventBus`. Threaded from the
            CLI boundary so the pre-open free-space guard inside ``open_db``
            can emit :class:`DiskFullWarning` on the same bus subscribers
            are wired to.

    Returns:
        ``(0, summary_dict)`` on success, ``(1, {"error": str})`` on
        infrastructure error.
    """
    from typing import cast  # noqa: PLC0415

    from personalscraper.conf.loader import (  # noqa: PLC0415
        ConfigNotFoundError,
        ConfigValidationError,
        load_config,
        resolve_config_path,
    )
    from personalscraper.indexer.commands._ceremony import (  # noqa: PLC0415
        IndexerCeremonyError,
        open_indexer_db,
    )
    from personalscraper.indexer.reconcile import (  # noqa: PLC0415
        ReconcileScope,
        detect_fk_orphans,
        reconcile,
    )
    from personalscraper.indexer.reconcile import clean_fk_orphans as _clean_fk_orphans  # noqa: PLC0415

    log.info(
        "indexer.cli.reconcile",
        scopes=list(scopes) if scopes else None,
        enqueue=enqueue_repairs,
        clean_fk_orphans=clean_fk_orphans,
    )

    try:
        cfg = load_config(resolve_config_path(config_path))
    except (ConfigNotFoundError, ConfigValidationError) as exc:
        typer.echo(t("cli_library.indexer_scan.config_error", error=str(exc)), err=True)
        return 1, {"error": str(exc)}

    db_path = cfg.indexer.db_path
    assert db_path is not None, "indexer.db_path must be resolved"

    try:
        # Tolerant open: reconcile is the tool that REPAIRS FK orphans, so it
        # must be able to open a dirty DB the strict guard would reject (DEV #3).
        with open_indexer_db(db_path, event_bus=event_bus, allow_fk_orphans=True) as conn:
            # Type cast: typer hands us Sequence[str], reconcile() requires the
            # narrower Literal-typed list.  The detector itself silently ignores
            # unknown scope strings so the cast is safe at runtime — invalid
            # values surface as "no detector ran" rather than a TypeError.
            report = reconcile(
                conn,
                scopes=cast("list[ReconcileScope]", list(scopes)) if scopes else None,
                enqueue_repairs=enqueue_repairs,
            )
            if enqueue_repairs:
                conn.commit()

            # FK-orphan detection / cleanup (DEV #3). Always report; delete only
            # when clean_fk_orphans is set (the operator previews the cascade first).
            fk_report = _clean_fk_orphans(conn, dry_run=False) if clean_fk_orphans else detect_fk_orphans(conn)

            summary = {
                "merkle_drift": report.merkle_drift,
                "dispatch_path_missing_count": len(report.dispatch_path_missing),
                "dispatch_path_missing_sample": report.dispatch_path_missing[:10],
                "enrich_stale": report.enrich_stale,
                "release_orphans_count": len(report.release_orphans),
                "release_orphans_sample": report.release_orphans[:10],
                "files_without_release": report.files_without_release,
                "season_count_drift_count": len(report.season_count_drift),
                "season_count_drift_sample": report.season_count_drift[:10],
                "items_without_files_count": len(report.items_without_files),
                "items_without_files_sample": report.items_without_files[:10],
                "path_missing_count": len(report.path_missing),
                "path_missing_sample": report.path_missing[:10],
                "total_findings": report.total_findings,
                "enqueued_repairs": report.enqueued_repairs,
                "fk_orphans": {
                    "by_table": fk_report.by_table,
                    "total": fk_report.total_orphans,
                    "cascade_media_files": fk_report.cascade_media_files,
                    "cascade_media_streams": fk_report.cascade_media_streams,
                    "cleaned": clean_fk_orphans,
                },
            }
            return 0, summary
    except IndexerCeremonyError as exc:
        return 1, {"error": exc.message}


# ---------------------------------------------------------------------------
# library-repair
# ---------------------------------------------------------------------------
