"""Audit Typer commands for the library."""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Any

import typer

from personalscraper.cli_app import app
from personalscraper.cli_helpers import CommandContext, boundary, handle_cli_errors
from personalscraper.cli_helpers.output import for_interface, print_payload
from personalscraper.cli_state import state
from personalscraper.core.run_history_port import FINDINGS_EXIT
from personalscraper.core.sqlite import refuse_newer_schema
from personalscraper.core.sqlite._fs_probe import is_mounted
from personalscraper.i18n import t, t_code
from personalscraper.indexer.migrations import MIGRATIONS_DIR as LIBRARY_MIGRATIONS_DIR
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    import sqlite3

log = get_logger("cli")


class ReconcileSample(StrEnum):
    """The reconcile checks whose findings are listed as a sample of ids; the value names the check."""

    DISPATCH_PATH_MISSING = "dispatch_path_missing"
    RELEASE_ORPHANS = "release_orphans"
    SEASON_COUNT_DRIFT = "season_count_drift"
    ITEMS_WITHOUT_FILES = "items_without_files"
    PATH_MISSING = "path_missing"


_BOLD_GREEN = "bold green"
_BOLD_RED = "bold red"


def _styled(style: str, text: str) -> str:
    """Wrap a looked-up line in a Rich style tag (markup stays in code, never in the catalogue).

    Args:
        style: The Rich style name, e.g. ``"red"`` or ``"bold green"``.
        text: The already translated text.

    Returns:
        ``text`` between the opening and closing tags of ``style``.
    """
    return f"[{style}]{text}[/{style}]"


@app.command("library-reconcile", help=t("cli_library.audit.reconcile_command_help"))
@handle_cli_errors
@boundary(needs="app", lock=False, journal=False, staging=False)
def library_reconcile(
    ctx: typer.Context,
    scope: list[str] = typer.Option(
        [],
        "--scope",
        help=t("cli_library.audit.reconcile_scope_help"),
    ),
    read_only: bool = typer.Option(
        False,
        "--read-only",
        help=t("cli_library.audit.reconcile_read_only_help"),
    ),
    dry_run: bool = typer.Option(
        False,
        "--dry-run",
        help=t("cli_library.audit.reconcile_dry_run_help"),
    ),
    enqueue_repairs: bool = typer.Option(
        False,
        "--enqueue-repairs",
        help=t("cli_library.audit.reconcile_enqueue_repairs_help"),
    ),
    clean_fk_orphans: bool = typer.Option(
        False,
        "--clean-fk-orphans",
        help=t("cli_library.audit.reconcile_clean_fk_orphans_help"),
    ),
    config: Path | None = typer.Option(None, "--config", "-c", help=t("cli_library.audit.reconcile_config_help")),
    *,
    bundle: CommandContext,
) -> None:
    """Detect index ↔ filesystem divergences without a full rescan.

    Read-only by default — runs DB-only checks (one ``Path.exists()``
    for the dispatch_path detector — every other detector is pure SQL)
    and prints a JSON report of findings.  Optionally enqueues each
    finding into ``repair_queue`` so ``library-repair`` can fix them
    within a bounded budget (opt-in via ``--enqueue-repairs``).

    Mode summary:

    - Default (no flags) — read-only: report divergences, no writes.
    - ``--read-only`` — explicit alias for the default read-only mode.
    - ``--dry-run`` — alias for ``--read-only`` (same behaviour).
    - ``--enqueue-repairs`` — opt-in write mode; pushes findings into
      ``repair_queue``.

    Detector scopes:

    - ``merkle`` — disk merkle drift between stored and computed roots.
    - ``dispatch_path`` — items whose dispatch_path attribute is gone.
    - ``enrich`` — files whose enriched_at is older than mtime.
    - ``release`` — orphan media_release rows + null-release files.
    - ``season`` — denormalised season.episode_count drift.
    - ``item`` — media_item rows with no file evidence.
    - ``path_missing`` — path rows whose resolved absolute path no longer
      exists on the filesystem (mounted disks only).

    Examples:
        personalscraper library-reconcile
        personalscraper library-reconcile --read-only
        personalscraper library-reconcile --dry-run
        personalscraper library-reconcile --scope enrich --scope release
        personalscraper library-reconcile --scope path_missing
        personalscraper library-reconcile --enqueue-repairs
    """
    from personalscraper.cli_helpers.output import emit  # noqa: PLC0415
    from personalscraper.indexer.cli import library_reconcile_command  # noqa: PLC0415

    # --read-only / --dry-run are mutually exclusive with --enqueue-repairs.
    # Both flags mean the same thing: stay in the default read-only mode.
    if enqueue_repairs and (read_only or dry_run):
        typer.echo(t("cli_library.audit.reconcile_modes_exclusive"), err=True)
        raise typer.Exit(1)

    # --read-only and --dry-run are aliases for each other; both simply
    # assert the default mode.  No flag means read-only as well.
    effective_enqueue = enqueue_repairs

    # FK-orphan cleanup is a write; applied only when not in a read-only/dry-run
    # preview (dry-run-first: the FK-orphan counts + cascade impact are always
    # reported, and --clean-fk-orphans --dry-run previews without deleting).
    apply_fk_clean = clean_fk_orphans and not (read_only or dry_run)

    effective_config: Path | None = config or (ctx.obj.config_override if ctx.obj else None)

    # The boundary's "app" tier already built the process-scoped AppContext (via
    # per_step_boundary, binding a fresh correlation_id) so the pre-open
    # free-space guard inside ``open_db`` emits ``DiskFullWarning`` on the bus
    # subscribers are wired to (consistency with library-index).
    app_context = bundle.app_context
    assert app_context is not None
    loaded_config = ctx.obj.config
    rc, payload = library_reconcile_command(
        scopes=scope if scope else None,
        enqueue_repairs=effective_enqueue,
        clean_fk_orphans=apply_fk_clean,
        config_path=effective_config,
        event_bus=app_context.event_bus,
    )

    # Proactive no-NFO visibility (DESIGN decision #3): surface items the
    # scanner flagged with the folder-name fallback so the audit output points
    # the operator straight at the repair command.
    if isinstance(payload, dict):
        payload.setdefault("nfo_missing_count", _count_nfo_missing(loaded_config))

    worded_elsewhere = for_interface() and "error" not in payload
    emit(
        payload,
        rich_renderer=lambda: (
            print_payload(_reconcile_counts(payload)) if worded_elsewhere else _print_reconcile_rich(payload)
        ),
    )
    if rc != 0:
        raise typer.Exit(rc)


def _reconcile_counts(payload: dict[str, Any]) -> dict[str, int]:
    """The findings as the interface words them: one count each, no internal number.

    Args:
        payload: The summary of :func:`~personalscraper.indexer.cli.library_reconcile_command`.

    Returns:
        The counts, the total first.
    """
    return {
        "total_findings": payload["total_findings"],
        "path_missing_count": payload["path_missing_count"],
        "dispatch_path_missing_count": payload["dispatch_path_missing_count"],
        "items_without_files_count": payload["items_without_files_count"],
        "files_without_release": payload["files_without_release"],
        "release_orphans_count": payload["release_orphans_count"],
        "season_count_drift_count": payload["season_count_drift_count"],
        "enrich_stale": payload["enrich_stale"],
        "drifted_disks": len(payload["merkle_drift"]),
        "nfo_missing_count": payload["nfo_missing_count"],
        "broken_links": payload["fk_orphans"]["total"],
    }


def _count_nfo_missing(loaded_config: object) -> int:
    """Count distinct items flagged ``nfo_missing`` / ``nfo_incomplete``.

    A read-only helper for the proactive no-NFO line in ``library-reconcile``
    output. Returns 0 for the benign pre-migration / missing-table case
    (``sqlite3.OperationalError``) — and logs a warning first so the advisory
    line is silently dropped only when the ``item_issue`` table genuinely does
    not exist yet. A real DB error (corruption, lock) is a different
    ``sqlite3.Error`` subclass and is intentionally allowed to propagate rather
    than masquerading as "0 items without NFO" (mirrors the narrowed contract
    of ``doctor._check_nfo_missing``).

    Args:
        loaded_config: The loaded config object (``ctx.obj.config``), or ``None``.

    Returns:
        Number of distinct items with a missing/incomplete NFO, or 0 when the
        ``item_issue`` table is absent (pre-migration DB).

    Raises:
        sqlite3.Error: For non-OperationalError DB failures (corruption, lock,
            disk failure) — surfaced instead of silently returning 0.
    """
    import sqlite3 as _sqlite3  # noqa: PLC0415

    from personalscraper.indexer.db import _apply_pragmas  # noqa: PLC0415

    if loaded_config is None:
        return 0
    db_path = getattr(getattr(loaded_config, "indexer", None), "db_path", None)
    if db_path is None or not Path(db_path).exists():
        return 0
    try:
        conn = _sqlite3.connect(str(db_path))
        _apply_pragmas(conn)
        try:
            row = conn.execute(
                "SELECT COUNT(DISTINCT item_id) FROM item_issue WHERE type IN ('nfo_missing','nfo_incomplete')"
            ).fetchone()
        finally:
            conn.close()
    except _sqlite3.OperationalError as exc:
        # Pre-migration / missing-table case only (mirrors
        # ``doctor._check_nfo_missing``): the ``item_issue`` table does not
        # exist yet. A genuine DB error (corruption, lock, disk failure) is a
        # different sqlite3.Error subclass and is intentionally NOT swallowed
        # here so it surfaces instead of reading as "0 items without NFO".
        log.warning("nfo_missing_count_unavailable", db_path=str(db_path), error=str(exc))
        return 0
    return int(row[0]) if row and row[0] is not None else 0


def _print_reconcile_rich(payload: dict[str, object]) -> None:
    """Render a reconcile summary via Rich with severity-coloured counts.

    Args:
        payload: The summary dict returned by :func:`~personalscraper.indexer.cli.library_reconcile_command`.
    """
    from typing import cast  # noqa: PLC0415

    from personalscraper.cli_state import state  # noqa: PLC0415

    console = state["console"]
    if "error" in payload:
        console.print(_styled("red", t("cli_library.audit.error_label")) + " " + str(payload["error"]))
        return

    console.print(
        _styled("bold", t("cli_library.audit.total_findings_label")) + " " + str(payload.get("total_findings", 0))
    )
    console.print(t("cli_library.audit.merkle_drift", value=str(payload.get("merkle_drift", 0))))
    console.print(
        t("cli_library.audit.dispatch_path_missing_count", value=str(payload.get("dispatch_path_missing_count", 0)))
    )
    console.print(t("cli_library.audit.enrich_stale", value=str(payload.get("enrich_stale", 0))))
    console.print(t("cli_library.audit.release_orphans_count", value=str(payload.get("release_orphans_count", 0))))
    console.print(t("cli_library.audit.files_without_release", value=str(payload.get("files_without_release", 0))))
    console.print(
        t("cli_library.audit.season_count_drift_count", value=str(payload.get("season_count_drift_count", 0)))
    )
    console.print(
        t("cli_library.audit.items_without_files_count", value=str(payload.get("items_without_files_count", 0)))
    )
    console.print(t("cli_library.audit.path_missing_count", value=str(payload.get("path_missing_count", 0))))

    for check in ReconcileSample:
        sample = cast("list[int]", payload.get(f"{check}_sample", []))
        if sample:
            label = t_code("cli_maintenance.audit_sample", check)
            console.print(_styled("yellow", t("cli_library.audit.sample_header", label=label, number=len(sample))))
            for s in sample[:5]:
                console.print("  " + str(s))

    if payload.get("enqueued_repairs", 0):
        console.print(
            _styled(_BOLD_GREEN, t("cli_library.audit.enqueued_repairs_label")) + " " + str(payload["enqueued_repairs"])
        )

    # Proactive no-NFO visibility (DESIGN decision #3): a yellow advisory line
    # pointing the operator at the targeted re-scrape repair command.
    nfo_missing_count = cast("int", payload.get("nfo_missing_count", 0))
    if nfo_missing_count > 0:
        console.print(_styled("yellow", t("cli_library.audit.nfo_missing_advisory", number=nfo_missing_count)))


@app.command("library-ghost-audit", help=t("cli_library.audit.ghost_command_help"))
@handle_cli_errors
def library_ghost_audit(
    ctx: typer.Context,
    disk: str = typer.Option(None, "--disk", help=t("cli_library.audit.ghost_disk_help")),
    config: Path | None = typer.Option(None, "--config", "-c", help=t("cli_library.audit.ghost_config_help")),
) -> None:
    """Audit storage disks for NTFS-via-macFUSE ghost dirents.

    Walks every directory on each storage disk and lists every entry
    that ``os.scandir`` reports but ``os.stat`` cannot reach. These
    "ghost" entries are produced by macFUSE-NTFS when the directory
    listing returns a filename in one Unicode normalisation form (NFD)
    while the kernel inode is keyed under the other (NFC). Once a ghost
    exists, the directory cannot be emptied — neither ``rm -rf`` nor
    the project's own ``_scandir_rmtree`` walker can remove it.

    The audit is read-only: it only reports the paths. Recovery
    requires unmounting the affected NTFS volume and either running
    fsck on it or mounting it on a Windows host that can repair the
    directory entry.

    Output: per-disk count and a sample list of ghost paths.

    Examples:
        personalscraper library-ghost-audit
        personalscraper library-ghost-audit --disk Disk1
    """
    import os as _os  # noqa: PLC0415

    console = state["console"]
    cfg = ctx.obj.config
    assert cfg is not None

    worded_elsewhere = for_interface()
    checked = 0
    unmounted: list[str] = []
    unread: list[str] = []
    entries: list[str] = []

    def say(line: str) -> None:
        """Print one line of the terminal's view, which the interface does not read."""
        if not worded_elsewhere:
            console.print(line)

    total_ghosts = 0
    for d in cfg.disks:
        if disk and d.id != disk:
            continue
        if not is_mounted(d.path):
            say(_styled("yellow", t("cli_library.audit.ghost_not_mounted", disk=d.id)))
            unmounted.append(d.id)
            continue
        ghosts: list[str] = []
        try:
            for root, dirs, files in _os.walk(str(d.path)):
                for entry_name in list(dirs) + list(files):
                    full = _os.path.join(root, entry_name)
                    try:
                        _os.stat(full)
                    except FileNotFoundError:
                        ghosts.append(full)
                    except OSError:
                        # Permission denied / EIO are not ghosts; skip.
                        continue
        except OSError as exc:
            say(_styled("red", t("cli_library.audit.ghost_walk_error", disk=d.id, error=str(exc))))
            unread.append(d.id)
            continue

        total_ghosts += len(ghosts)
        checked += 1
        entries.extend(f"{d.id} : {_os.path.relpath(ghost, d.path)}" for ghost in ghosts)
        if ghosts:
            say(_styled("red", t("cli_library.audit.ghost_found", disk=d.id, number=len(ghosts))))
            for g in ghosts[:10]:
                say("  " + g)
            if len(ghosts) > 10:
                say("  " + t("cli_library.audit.ghost_more", number=len(ghosts) - 10))
        else:
            say(_styled("green", t("cli_library.audit.ghost_clean", disk=d.id)))

    if worded_elsewhere:
        print_payload(
            {
                "disks_checked": checked,
                "unmounted_disks": unmounted,
                "unread_disks": unread,
                "ghost_entries": entries,
            }
        )
    if total_ghosts == 0:
        say(_styled(_BOLD_GREEN, t("cli_library.audit.ghost_all_clean")))
    else:
        say(
            _styled(_BOLD_RED, t("cli_library.audit.ghost_total", number=total_ghosts))
            + "\n"
            + t("cli_library.audit.ghost_recovery")
        )
        raise typer.Exit(FINDINGS_EXIT)


def _rebind_item_level_episode_files(
    conn: sqlite3.Connection, disks: dict[int, Path]
) -> tuple[list[tuple[str, int, int]], int]:
    """Re-link the show files held on an item-level release that now read as episodes.

    A file inside a season directory whose name the episode marker parser reads
    belongs to an episode release; one still on its show's item-level release was
    linked while the parser could not read it (four-digit seasons, « S1934E06 »).
    Each is replayed through :func:`link_file_to_release`, which writes in the open
    transaction. A file whose replay stays item-level is left as it was and not
    counted, so a second run reports nothing.

    Args:
        conn: Library connection inside the command's ``BEGIN IMMEDIATE``.
        disks: Mount path of every mounted disk, by disk id.

    Returns:
        ``([(show title, files rebound, episode rows created), ...], errors)``, one
        entry per show with at least one file rebound, in title order.
    """
    from personalscraper.indexer.release_linker import link_file_to_release, parse_episode_span  # noqa: PLC0415
    from personalscraper.naming_patterns import season_number_from_dir  # noqa: PLC0415

    rows = conn.execute(
        """
        SELECT mf.id, mf.filename, p.disk_id, p.rel_path, mi.id, mi.title
        FROM media_file mf
        JOIN path p ON p.id = mf.path_id
        JOIN media_release mr ON mr.id = mf.release_id
        JOIN media_item mi ON mi.id = mr.item_id
        WHERE mi.kind = 'show' AND mf.deleted_at IS NULL
        """,
    ).fetchall()
    episodes_of_item = "SELECT COUNT(*) FROM episode e JOIN season s ON s.id = e.season_id WHERE s.item_id = ?"
    counts: dict[int, list[int]] = {}  # item id → [files rebound, episodes before]
    titles: dict[int, str] = {}
    errors = 0
    for mf_id, filename, disk_id, rel_path, item_id, title in rows:
        mount = disks.get(disk_id)
        if mount is None or season_number_from_dir(Path(rel_path).name) is None or parse_episode_span(filename) is None:
            continue
        if item_id not in counts:
            counts[item_id] = [0, conn.execute(episodes_of_item, (item_id,)).fetchone()[0]]
            titles[item_id] = title
        abs_path = mount / rel_path / filename
        try:
            release_id = link_file_to_release(conn, mf_id, str(abs_path))
        except Exception as exc:  # noqa: BLE001
            errors += 1
            log.warning("library_relink_rebind_failed", file_id=mf_id, path=str(abs_path), error=str(exc))
            continue
        if release_id is None:
            continue
        bound = conn.execute("SELECT episode_id FROM media_release WHERE id = ?", (release_id,)).fetchone()
        if bound is not None and bound[0] is not None:
            counts[item_id][0] += 1
    shows = [
        (titles[item_id], files, conn.execute(episodes_of_item, (item_id,)).fetchone()[0] - before)
        for item_id, (files, before) in counts.items()
        if files
    ]
    return sorted(shows), errors


@app.command("library-relink", help=t("cli_library.audit.relink_command_help"))
@handle_cli_errors
def library_relink(
    ctx: typer.Context,
    apply: bool = typer.Option(False, "--apply", help=t("cli_library.audit.relink_apply_help")),
    dry_run: bool = typer.Option(
        False,
        "--dry-run",
        help=t("cli_library.audit.relink_dry_run_help"),
    ),
    config: Path | None = typer.Option(None, "--config", "-c", help=t("cli_library.audit.relink_config_help")),
) -> None:
    """Relink ``media_file`` rows whose ``release_id`` is NULL.

    Walks every ``media_file`` row with ``release_id IS NULL AND
    deleted_at IS NULL`` and replays
    :func:`~personalscraper.indexer.release_linker.link_file_to_release`
    against the file's absolute path. The function resolves the owning
    item via the same dispatch_path / title / title-year strategies the
    enrich pass uses, so this is a self-healing recovery for files that
    were inserted before their item was dispatched (cold Stage A) or
    after a release_linker bug left the link behind.

    It also re-links the show files a season directory holds that sit on the
    show's item-level release while their name now reads as an episode
    (« Saison 1934/S1934E06 »), and prints one line per show: the files it
    rebinds and the episode rows it creates.

    Output is the count of (linked, unmatched, errored) files. Use
    ``--apply`` to commit; ``--dry-run`` or the default no-flag mode
    reports the same numbers without touching the database.

    Examples:
        personalscraper library-relink
        personalscraper library-relink --dry-run
        personalscraper library-relink --apply
    """
    import sqlite3 as _sqlite3  # noqa: PLC0415
    from pathlib import Path as _Path  # noqa: PLC0415

    from personalscraper.indexer.db import _apply_pragmas  # noqa: PLC0415
    from personalscraper.indexer.release_linker import link_file_to_release, parse_episode_span  # noqa: PLC0415

    console = state["console"]

    worded_elsewhere = for_interface()

    def say(line: str) -> None:
        """Print one line of the terminal's view, which the interface does not read."""
        if not worded_elsewhere:
            console.print(line)

    # --dry-run and --apply are mutually exclusive.
    if dry_run and apply:
        console.print(_styled("red", t("cli_library.audit.relink_modes_exclusive")))
        raise typer.Exit(1)

    cfg = ctx.obj.config
    assert cfg is not None
    db_path = cfg.indexer.db_path

    conn = _sqlite3.connect(str(db_path), isolation_level=None, check_same_thread=False)
    refuse_newer_schema(conn, LIBRARY_MIGRATIONS_DIR)
    _apply_pragmas(conn)
    try:
        conn.execute("BEGIN IMMEDIATE")
        disks = {did: _Path(mp) for did, mp in conn.execute("SELECT id, mount_path FROM disk WHERE is_mounted = 1")}
        if not disks:
            console.print(_styled("yellow", t("cli_library.audit.relink_no_disks")))
            raise typer.Exit(0)

        rows = list(
            conn.execute(
                """
                SELECT mf.id, mf.filename, p.disk_id, p.rel_path
                FROM media_file mf
                JOIN path p ON p.id = mf.path_id
                WHERE mf.release_id IS NULL AND mf.deleted_at IS NULL
                """,
            )
        )
        linked = unmatched = errors = 0
        unmatched_files: list[str] = []
        if rows:
            say(t("cli_library.audit.relink_found", number=_styled("bold", str(len(rows)))))
            for mf_id, filename, disk_id, rel_path in rows:
                mount = disks.get(disk_id)
                if mount is None:
                    continue
                abs_path = mount / rel_path / filename
                try:
                    result = link_file_to_release(conn, mf_id, str(abs_path))
                    if result is not None:
                        linked += 1
                    else:
                        unmatched += 1
                        unmatched_files.append(filename)
                except Exception as exc:  # noqa: BLE001
                    errors += 1
                    log.warning("library_relink_failed", file_id=mf_id, path=str(abs_path), error=str(exc))
        else:
            say(_styled("green", t("cli_library.audit.relink_none")))

        # Pass 2 — span repair: files linked BEFORE multi-episode support
        # (migration 014) carry a release whose episode_end_id is NULL even
        # though the filename covers a span (« S09E23-24 »). Re-linking such a
        # file is idempotent and upgrades the release in place, creating the
        # covered episode rows (Friends double finales stayed « manquant »
        # without this).
        span_rows = list(
            conn.execute(
                """
                SELECT mf.id, mf.filename, p.disk_id, p.rel_path
                FROM media_file mf
                JOIN path p ON p.id = mf.path_id
                JOIN media_release mr ON mr.id = mf.release_id
                WHERE mr.episode_id IS NOT NULL
                  AND mr.episode_end_id IS NULL
                  AND mf.deleted_at IS NULL
                  AND (mf.filename GLOB '*[sS][0-9]*[eE][0-9]*-*'
                       OR mf.filename GLOB '*[sS][0-9]*[eE][0-9]*–*')
                """,
            )
        )
        span_repaired = 0
        for mf_id, filename, disk_id, rel_path in span_rows:
            span = parse_episode_span(filename)
            if span is None or span[1] <= span[0]:
                continue  # GLOB over-matches (`E23 - title`); the parser is the authority.
            mount = disks.get(disk_id)
            if mount is None:
                continue
            abs_path = mount / rel_path / filename
            try:
                if link_file_to_release(conn, mf_id, str(abs_path)) is not None:
                    span_repaired += 1
            except Exception as exc:  # noqa: BLE001
                errors += 1
                log.warning("library_relink_span_repair_failed", file_id=mf_id, path=str(abs_path), error=str(exc))

        # Pass 3 — episode rebind: a show file the marker parser could not read when it
        # was linked (a year-numbered season, « Saison 1934/S1934E06 ») sits on the show's
        # item-level release; passes 1 and 2 never revisit it.
        rebound_shows, rebind_errors = _rebind_item_level_episode_files(conn, disks)
        errors += rebind_errors
        for title, files, episodes in rebound_shows:
            say(t("cli_library.audit.relink_rebound_show", title=title, files=files, episodes=episodes))
        rebound = sum(files for _title, files, _episodes in rebound_shows)

        if apply:
            conn.commit()
            say(
                t(
                    "cli_library.audit.relink_applied",
                    label=_styled("green", t("cli_library.audit.applied_label")),
                    linked=linked,
                    unmatched=unmatched,
                    span_repaired=span_repaired,
                    rebound=rebound,
                    errors=errors,
                ),
            )
        else:
            conn.rollback()
            say(
                t(
                    "cli_library.audit.relink_dry_run",
                    label=_styled("yellow", t("cli_library.audit.dry_run_label")),
                    linked=linked,
                    unmatched=unmatched,
                    span_repaired=span_repaired,
                    rebound=rebound,
                    errors=errors,
                ),
            )
        if worded_elsewhere:
            print_payload(
                {
                    "apply": apply,
                    "linked" if apply else "would_link": linked,
                    "unmatched": unmatched_files,
                    "span_repaired": span_repaired,
                    "rebound": rebound,
                    "errors": errors,
                }
            )
    finally:
        conn.close()


@app.command("library-refresh-path", help=t("cli_library.audit.refresh_path_command_help"))
@handle_cli_errors
def library_refresh_path(
    ctx: typer.Context,
    paths: list[str] = typer.Argument(..., help=t("cli_library.audit.refresh_path_paths_help")),
    dry_run: bool = typer.Option(
        False,
        "--dry-run",
        help=t("cli_library.audit.refresh_path_dry_run_help"),
    ),
) -> None:
    """Targeted index reconciliation after a MANUAL rename/move/delete of folders.

    The incremental scan short-circuits unchanged subtrees, so a folder the
    operator renamed by hand can stay invisible to the index exactly like a
    dispatched merge (NTFS/macFUSE mtime blindness). This command touches ONLY the
    given paths — nothing else on the disk is walked, relinked, recounted or
    repaired:

    * a path that exists is re-walked in full (rename detection via OSHash drift),
      then its files are relinked, its seasons recounted and its repairs drained;
    * a path that no longer exists is removed from the index (its live files are
      soft-deleted with a tombstone, like the scanner does).

    Give a rename's NEW path and its OLD path together; the new one is processed first
    so the rows follow the files instead of being retired.

    Examples:
        personalscraper library-refresh-path "/Volumes/Disk1/medias/series/Show (2020)" --dry-run
        personalscraper library-refresh-path "/Volumes/Disk1/medias/series/New" "/Volumes/Disk1/medias/series/Old"
    """
    from personalscraper.dispatch.post_maintenance import (  # noqa: PLC0415
        ScopedRefreshIncomplete,
        run_scoped_refresh,
    )

    console = state["console"]
    cfg = ctx.obj.config
    assert cfg is not None

    targets = [Path(p) for p in paths]
    for target in targets:
        if not target.is_absolute():
            console.print(_styled("red", t("cli_library.audit.refresh_path_not_absolute")) + " " + str(target))
            raise typer.Exit(2)

    # Resolve the owning disk of each path: the config disk whose root is an ancestor.
    owners: dict[str, str] = {}
    for target in targets:
        for disk_cfg in cfg.disks:
            try:
                target.relative_to(disk_cfg.path)
            except ValueError:
                continue
            owners[str(target)] = disk_cfg.id
            break
        else:
            console.print(
                _styled("red", t("cli_library.audit.refresh_path_no_disk"))
                + " "
                + t("cli_library.audit.refresh_path_disks", disks=", ".join(d.id for d in cfg.disks))
            )
            raise typer.Exit(2)
    labels = set(owners.values())
    if len(labels) != 1:
        console.print(
            _styled(
                "red",
                t("cli_library.audit.refresh_path_several_disks", disks=", ".join(sorted(labels))),
            )
        )
        raise typer.Exit(2)
    (label,) = labels

    try:
        report = run_scoped_refresh(cfg, label, targets, dry_run=dry_run)
    except ValueError as exc:
        console.print(_styled("red", str(exc)))
        raise typer.Exit(2) from exc
    except ScopedRefreshIncomplete as exc:
        console.print(_styled("red", str(exc)))
        raise typer.Exit(1) from exc

    if dry_run:
        flag = _styled("yellow", t("cli_library.audit.dry_run_label"))
    else:
        flag = _styled("green", t("cli_library.audit.done_label"))
    for scanned in report.scanned:
        shown = _styled("bold", str(scanned))
        if dry_run:
            console.print(t("cli_library.audit.refresh_path_would_rescan", label=flag, target=shown, disk=label))
        else:
            console.print(t("cli_library.audit.refresh_path_rescanned", label=flag, target=shown, disk=label))
    for removed in report.removed:
        shown = _styled("bold", str(removed))
        if dry_run:
            console.print(t("cli_library.audit.refresh_path_would_remove", label=flag, target=shown, disk=label))
        else:
            console.print(t("cli_library.audit.refresh_path_removed", label=flag, target=shown, disk=label))
    for unreadable in report.unreadable:
        shown = _styled("bold", str(unreadable))
        console.print(
            t(
                "cli_library.audit.refresh_path_unreadable",
                label=_styled("yellow", t("cli_library.audit.unreadable_label")),
                target=shown,
            )
        )
    if dry_run:
        console.print(
            t(
                "cli_library.audit.refresh_path_dry_run_summary",
                label=_styled("yellow", t("cli_library.audit.dry_run_label")),
                files=report.files_removed,
            )
        )
        return
    console.print(
        t(
            "cli_library.audit.refresh_path_totals",
            scanned=report.files_scanned,
            removed=report.files_removed,
            relinked=report.relinked,
            seasons=report.seasons_fixed,
        )
    )
    if report.failed_steps:
        console.print(
            _styled(
                "red",
                t("cli_library.audit.refresh_path_failed_steps", steps=", ".join(report.failed_steps)),
            )
        )
        raise typer.Exit(1)
