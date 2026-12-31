"""CLI commands for the trailers feature.

Sub-app mounted at ``personalscraper trailers`` via typer.

Subcommands:
    scan      - Dry-run: list media missing trailers
    download  - Discover and download missing trailers
    audit     - Audit existing trailers (size, extension)
    purge     - Remove orphan trailers (media parent absent)
    remove-vertical - Move the vertical trailers out of their folders

Common filters (scan, download, verify, purge)::
    --disk DISK_ID
    --category CATEGORY_ID
    --since YYYY-MM-DD
    --limit N
    --no-refresh   (skip library cache refresh)
    --level {show|season|both}
    --season N

Flags specific to ``download`` and ``purge`` only::
    --dry-run
"""

from __future__ import annotations

import subprocess
import unicodedata
from contextlib import contextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple
from uuid import uuid4

import typer
from rich.console import Console
from rich.table import Table

from personalscraper import cli_helpers
from personalscraper.app.composition import build_app_context
from personalscraper.app.notifications.wiring import AttachedRelay, attach_push_relay
from personalscraper.conf.ids import TV_CATEGORY_IDS
from personalscraper.conf.sandbox_guard import SandboxGuardError, assert_within_sandbox
from personalscraper.conf.staging import media_folder_names
from personalscraper.core.clips import read_videos
from personalscraper.core.closing import close_each
from personalscraper.core.event_bus import current_correlation_id
from personalscraper.core.media_types import film_trailers, find_trailer, trailer_folders_in
from personalscraper.core.sqlite._fs_probe import is_mounted
from personalscraper.i18n import t, t_code
from personalscraper.logger import get_logger
from personalscraper.naming_patterns import SEASON_DIR_RE
from personalscraper.trailers.lacking import vertical_trailers
from personalscraper.trailers.orchestrator import TrailersOrchestrator
from personalscraper.trailers.purge_fs import (
    _heal_index_gaps,
    _HealTarget,
    _staging_root,
)
from personalscraper.trailers.scanner import ScanItem, Scanner
from personalscraper.trailers.state import TrailerStateLocked, TrailerStateStore
from personalscraper.trailers.vertical import Outcome, settle
from personalscraper.written_files import is_trailers_folder

if TYPE_CHECKING:
    from personalscraper.indexer.schema import MediaItemKind


@contextmanager
def _trailers_boundary(config: Any, *, trial: bool = False):  # type: ignore[no-untyped-def]
    """Build :class:`AppContext` + bind ``current_correlation_id`` for a trailers command.

    Yields the :class:`AppContext` so the command body can pass
    ``event_bus=app_context.event_bus`` to downstream orchestrators
    (Sub-phase 2.5 boundary-only rule). The ``current_correlation_id``
    ContextVar is bound to a fresh ``uuid4()`` for the duration of the
    body and reset in the ``finally`` clause even on exception, mirroring
    the lifecycle locked in :meth:`Pipeline.run` (Sub-phase 2.3).

    Args:
        config: The typed JSON5 ``Config`` loaded by ``cli.main``.
        trial: A dry run: what it meets is pushed to nobody.

    Yields:
        The freshly-built :class:`AppContext` carrying ``config``,
        ``settings``, and a fresh :class:`EventBus`.
    """
    settings = cli_helpers.get_settings()
    app_context = build_app_context(config, settings)
    # A provider's or YouTube's breaker opening during the command is pushed to the accounts that receive it (K5).
    push_relay = AttachedRelay(None) if trial else attach_push_relay(config, settings, app_context.event_bus)
    token = current_correlation_id.set(str(uuid4()))
    try:
        yield app_context
    finally:
        close_each(push_relay.close, lambda: current_correlation_id.reset(token))


log = get_logger("trailers.cli")

app = typer.Typer(name="trailers", help=t("cli_trailers.app_help"))

_VALID_LEVELS = {"show", "season", "both"}


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


def _parse_since(since: str | None) -> datetime | None:
    """Parse a YYYY-MM-DD string into a UTC midnight datetime.

    Args:
        since: Date string in YYYY-MM-DD format, or None.

    Returns:
        UTC midnight datetime, or None when ``since`` is None.

    Raises:
        typer.Exit: With code 2 when the date string is malformed.
    """
    if since is None:
        return None
    try:
        return datetime.strptime(since, "%Y-%m-%d").replace(tzinfo=UTC)
    except ValueError:
        typer.echo(t("cli_trailers.since_invalid", since=repr(since)), err=True)
        raise typer.Exit(code=2)


def _item_added_at(item: ScanItem) -> datetime:
    """Return the added timestamp for a ScanItem for --since filtering.

    Uses the NFO file mtime when present; falls back to the media directory
    mtime. Returned as a UTC-aware datetime.

    Args:
        item: The ScanItem to inspect.

    Returns:
        UTC-aware datetime representing when the item was added.
    """
    source: Path = item.nfo_path if item.nfo_path is not None and item.nfo_path.exists() else item.path
    try:
        mtime = source.stat().st_mtime
    except OSError:
        return datetime.fromtimestamp(0, tz=UTC)
    return datetime.fromtimestamp(mtime, tz=UTC)


def _filter_since(items: list[ScanItem], since_dt: datetime | None) -> list[ScanItem]:
    """Drop ScanItems added before ``since_dt``.

    Args:
        items: List of ScanItems to filter.
        since_dt: UTC cutoff datetime; items strictly before this are dropped.
            None means no filtering.

    Returns:
        Filtered list.
    """
    if since_dt is None:
        return items
    return [item for item in items if _item_added_at(item) >= since_dt]


def _resolve_level_and_season(
    level: str,
    season: int | None,
    seasons_enabled: bool,
) -> tuple[str, int | None]:
    """Normalise the --level / --season pair before filtering.

    Rules (evaluated in order):
    1. ``level`` must be one of ``show | season | both``; invalid => exit code 2.
    2. When ``season`` is not None, force ``level="season"`` (explicit season wins).
    3. When ``seasons_enabled`` is False, any season-level work becomes a no-op:
       ``level="season"`` silently collapses to ``"show"`` and ``season`` is set to
       None, matching the silently ignored UX described in the help text.

    Args:
        level: Raw ``--level`` value from the CLI.
        season: Raw ``--season`` value, or None.
        seasons_enabled: Whether ``config.trailers.seasons.enabled`` is True.

    Returns:
        Resolved ``(level, season)`` tuple.

    Raises:
        typer.Exit: With code 2 when ``level`` is not a valid value.
    """
    if level not in _VALID_LEVELS:
        typer.echo(
            t("cli_trailers.level_invalid", level=repr(level), choices=", ".join(sorted(_VALID_LEVELS))),
            err=True,
        )
        raise typer.Exit(code=2)

    # An explicit --season N forces level=season
    if season is not None:
        level = "season"

    # When seasons are disabled, collapse any season-level intent to a no-op
    if not seasons_enabled and level == "season":
        log.warning(
            "trailers_seasons_disabled_skipping_season_level",
            requested_level=level,
            requested_season=season,
        )
        level = "show"
        season = None

    return level, season


def _apply_level_filter(items: list[ScanItem], level: str, season: int | None) -> list[ScanItem]:
    """Filter ScanItems based on resolved level and season.

    Args:
        items: List of ScanItems to filter.
        level: Resolved level string: ``show``, ``season``, or ``both``.
        season: Specific season number to narrow to, or None.

    Returns:
        Filtered list.
    """
    if level == "both":
        return items
    if level == "show":
        return [item for item in items if item.season_number is None]
    # level == "season"
    season_items = [item for item in items if item.season_number is not None]
    if season is not None:
        season_items = [item for item in season_items if item.season_number == season]
    return season_items


def _seasons_enabled_from_config(config: Any) -> bool:
    """Extract ``config.trailers.seasons.enabled`` with a safe fallback.

    Args:
        config: Loaded pipeline Config.

    Returns:
        True when seasons are enabled in config; False otherwise.
    """
    try:
        return bool(config.trailers.seasons.enabled)
    except AttributeError:
        return False


def _min_file_size(config: Any) -> int:
    """Return ``config.trailers.filters.min_file_size_bytes`` safely.

    Args:
        config: Loaded pipeline Config.

    Returns:
        Minimum file size in bytes (default 102400 when missing).
    """
    try:
        return int(config.trailers.filters.min_file_size_bytes)
    except AttributeError:
        return 102400


def _allowed_extensions(config: Any) -> set[str]:
    """Return the allowed trailer extensions from config.

    Args:
        config: Loaded pipeline Config.

    Returns:
        Set of lowercase extension strings without leading dot.
    """
    try:
        return set(config.trailers.filters.allowed_extensions)
    except AttributeError:
        return {"mp4", "mkv", "webm"}


def _resolve_category_token(config: Any, category: str) -> str:
    """Resolve a --category token to the staging folder name to match against.

    The CLI accepts any of: the staging entry ``name`` (e.g. ``tvshows``),
    its ``file_type`` (``tvshow``), or the on-disk folder name
    (``002-TVSHOWS``). All resolve to the canonical folder name. When nothing
    matches we return the raw token so the legacy substring behaviour still
    works for ad-hoc paths.

    Args:
        config: Loaded pipeline Config (may have ``staging_dirs``).
        category: Raw ``--category`` value from the CLI.

    Returns:
        A path-substring guaranteed to live inside the canonical folder when
        the token resolves; otherwise the raw token.
    """
    from personalscraper.conf.staging import folder_name

    try:
        entries = list(config.staging_dirs)
    except (AttributeError, TypeError):
        return category
    token = category.strip()
    token_lower = token.lower()
    for entry in entries:
        candidates = {
            getattr(entry, "name", "").lower(),
            (getattr(entry, "file_type", "") or "").lower(),
            folder_name(entry).lower(),
        }
        if token_lower in candidates:
            return folder_name(entry)
    return category


def _apply_filters(
    items: list[ScanItem],
    config: Any,
    *,
    disk: str | None,
    category: str | None,
    since_dt: datetime | None,
    level: str,
    season: int | None,
    limit: int | None,
) -> list[ScanItem]:
    """Apply the full filter chain to a ScanItem list.

    Centralises the filtering so the dry-run path AND the real download path
    apply EXACTLY the same predicates. Without this helper, the real download
    path historically silently ignored every CLI filter (see commit 28d9f75).

    Args:
        items: ScanItems produced by ``Scanner.scan_staging``.
        config: Loaded pipeline Config (used by --disk and --category).
        disk: Optional disk ID; when set, drop items not under the disk path.
        category: Optional category token; resolved via
            ``_resolve_category_token``, then applied as a path substring.
        since_dt: Optional UTC cutoff for item age (NFO/dir mtime).
        level: Resolved level (``show``/``season``/``both``).
        season: Optional explicit season filter.
        limit: Optional max item count.

    Returns:
        The filtered list, in the same order as the input.
    """
    items = _filter_since(items, since_dt)
    items = _apply_level_filter(items, level, season)
    if disk is not None:
        disk_paths: list[Path] = []
        try:
            for d in config.disks:
                if d.id == disk:
                    disk_paths.append(Path(str(d.path)))
        except (AttributeError, TypeError):
            pass
        if disk_paths:
            items = [item for item in items if any(str(item.path).startswith(str(dp)) for dp in disk_paths)]
    if category is not None:
        token = _resolve_category_token(config, category)
        items = [item for item in items if token in str(item.path)]
    if limit is not None:
        items = items[:limit]
    return items


# ---------------------------------------------------------------------------
# scan
# ---------------------------------------------------------------------------


@app.command(help=t("cli_trailers.scan.help"))
def scan(
    ctx: typer.Context,
    disk: str | None = typer.Option(None, "--disk", help=t("cli_trailers.opt.disk")),
    category: str | None = typer.Option(None, "--category", help=t("cli_trailers.opt.category")),
    since: str | None = typer.Option(None, "--since", help=t("cli_trailers.opt.since")),
    limit: int | None = typer.Option(None, "--limit", help=t("cli_trailers.opt.limit_scan")),
    no_refresh: bool = typer.Option(False, "--no-refresh", help=t("cli_trailers.opt.no_refresh_scan")),
    level: str = typer.Option(
        "both",
        "--level",
        help=t("cli_trailers.opt.level_list"),
    ),
    season: int | None = typer.Option(
        None,
        "--season",
        help=t("cli_trailers.opt.season"),
    ),
) -> None:
    """Dry-run: list media items missing trailers.

    Args:
        ctx: Typer context carrying AppCtx (config available via ctx.obj.config).
        disk: Optional disk ID filter.
        category: Optional category ID filter.
        since: Optional ISO date lower bound for item age.
        limit: Optional max item count.
        no_refresh: Skip library cache refresh when True.
        level: Trailer level filter (show / season / both).
        season: Specific season number; implies --level=season.
    """
    config = ctx.obj.config
    console = Console()

    with _trailers_boundary(config):
        seasons_enabled = _seasons_enabled_from_config(config)
        resolved_level, resolved_season = _resolve_level_and_season(level, season, seasons_enabled)
        since_dt = _parse_since(since)

        scanner = Scanner(
            min_file_size_bytes=_min_file_size(config),
            seasons_enabled=seasons_enabled,
        )

        staging_dir: Path = Path(str(config.paths.staging_dir))
        items = scanner.scan_staging(staging_dir, config)
        items = _apply_filters(
            items,
            config,
            disk=disk,
            category=category,
            since_dt=since_dt,
            level=resolved_level,
            season=resolved_season,
            limit=limit,
        )

        log.info("trailers_scan_complete", count=len(items), disk=disk, category=category)

        if not items:
            console.print("[green]" + t("cli_trailers.scan.none") + "[/green]")
            return

        table = Table(title=t("cli_trailers.scan.table_title", items=len(items)), show_header=True)
        table.add_column(t("cli_trailers.column.title"))
        table.add_column(t("cli_trailers.column.type"))
        table.add_column(t("cli_trailers.column.season"), justify="right")
        table.add_column(t("cli_trailers.column.path"))

        for item in items:
            season_col = str(item.season_number) if item.season_number is not None else "-"
            table.add_row(item.title, item.media_type, season_col, str(item.path))

        console.print(table)


# ---------------------------------------------------------------------------
# download
# ---------------------------------------------------------------------------


@app.command(help=t("cli_trailers.download.help"))
def download(
    ctx: typer.Context,
    disk: str | None = typer.Option(None, "--disk", help=t("cli_trailers.opt.disk")),
    category: str | None = typer.Option(None, "--category", help=t("cli_trailers.opt.category")),
    since: str | None = typer.Option(None, "--since", help=t("cli_trailers.opt.since")),
    limit: int | None = typer.Option(None, "--limit", help=t("cli_trailers.opt.limit_process")),
    dry_run: bool = typer.Option(False, "--dry-run", help=t("cli_trailers.opt.dry_run_download")),
    no_refresh: bool = typer.Option(False, "--no-refresh", help=t("cli_trailers.opt.no_refresh_download")),
    level: str = typer.Option(
        "both",
        "--level",
        help=t("cli_trailers.opt.level_process"),
    ),
    season: int | None = typer.Option(
        None,
        "--season",
        help=t("cli_trailers.opt.season"),
    ),
) -> None:
    """Discover and download missing trailers.

    Args:
        ctx: Typer context carrying AppCtx (config available via ctx.obj.config).
        disk: Optional disk ID filter.
        category: Optional category ID filter.
        since: Optional ISO date lower bound for item age.
        limit: Optional max item count.
        dry_run: When True, show candidates without downloading.
        no_refresh: Skip library cache refresh when True.
        level: Trailer level filter (show / season / both).
        season: Specific season number; implies --level=season.
    """
    config = ctx.obj.config
    console = Console()

    with _trailers_boundary(config, trial=dry_run) as app_context:
        seasons_enabled = _seasons_enabled_from_config(config)
        resolved_level, resolved_season = _resolve_level_and_season(level, season, seasons_enabled)
        since_dt = _parse_since(since)

        # Build the filtered candidate list ONCE, then either show it (dry-run)
        # or hand it to the orchestrator (real). Sharing the same _apply_filters
        # path is the load-bearing invariant: it makes the dry-run faithfully
        # represent the real run, and prevents the real run from silently
        # ignoring CLI filters (see commit 28d9f75).
        scanner = Scanner(
            min_file_size_bytes=_min_file_size(config),
            seasons_enabled=seasons_enabled,
        )
        staging_dir = Path(str(config.paths.staging_dir))
        items = scanner.scan_staging(staging_dir, config)
        items = _apply_filters(
            items,
            config,
            disk=disk,
            category=category,
            since_dt=since_dt,
            level=resolved_level,
            season=resolved_season,
            limit=limit,
        )

        if dry_run:
            console.print(
                "[yellow]"
                + t("cli_trailers.dry_run_label")
                + "[/yellow] "
                + t("cli_trailers.download.would_attempt", items=len(items))
            )
            for item in items:
                season_col = (
                    t("cli_trailers.download.season_suffix", season=item.season_number)
                    if item.season_number is not None
                    else ""
                )
                console.print("  - " + item.title + season_col + "  [dim]" + str(item.path) + "[/dim]")
            return

        orchestrator = TrailersOrchestrator(
            config=config,
            staging_dir=staging_dir,
            event_bus=app_context.event_bus,
            registry=app_context.provider_registry,
        )
        counts = orchestrator.run(items=items)

        # Asked by hand, a source that did not answer is the command's failure.
        error_count = counts.get("error", 0) + counts.get("unanswered", 0)

        table = Table(title=t("cli_trailers.download.summary_title"), show_header=True)
        table.add_column(t("cli_trailers.column.status"))
        table.add_column(t("cli_trailers.column.count"), justify="right")
        for status, count in counts.items():
            table.add_row(status.replace("_", " ").capitalize(), str(count))
        console.print(table)

        if error_count > 0:
            raise typer.Exit(code=1)


# ---------------------------------------------------------------------------
# audit
# ---------------------------------------------------------------------------


def _audit_impl(
    ctx: typer.Context,
    *,
    disk: str | None,
    category: str | None,
    since: str | None,
    deep: bool,
    level: str,
    season: int | None,
) -> None:
    """Shared body for the ``trailers audit`` command.

    Extracted from the typer entrypoint so the implementation can be reused
    by direct callers (tests, future scripted access) without going through
    the typer wrapper.

    Args:
        ctx: Typer context carrying AppCtx (config available via ``ctx.obj.config``).
        disk: Optional disk ID filter.
        category: Optional category ID filter.
        since: Optional ISO date lower bound for item age.
        deep: When True, run ffprobe playability check (expensive).
        level: Trailer level filter (``show`` / ``season`` / ``both``).
        season: Specific season number; implies ``--level=season``.
    """
    import sqlite3  # noqa: PLC0415 — deferred to avoid top-level import cost

    from personalscraper.indexer.db import open_db  # noqa: PLC0415
    from personalscraper.trailers.placement import (  # noqa: PLC0415
        trailer_path_for,
        trailer_path_for_season,
    )

    config = ctx.obj.config
    console = Console()

    with _trailers_boundary(config) as app_context:
        seasons_enabled = _seasons_enabled_from_config(config)
        resolved_level, resolved_season = _resolve_level_and_season(level, season, seasons_enabled)
        since_dt = _parse_since(since)

        min_size = _min_file_size(config)
        allowed_exts = _allowed_extensions(config)

        scanner = Scanner(min_file_size_bytes=min_size, seasons_enabled=seasons_enabled)

        # Audit is a filesystem probe over the WHOLE library (constitution P26:
        # the filesystem is the single truth for trailer existence). We enumerate
        # ALL dispatched items (scan_library_all — no trailer_found predicate) and
        # probe the disk ourselves so the audit can SHOW what exists, not only
        # what is missing (F6 / §8).
        db_path = config.indexer.db_path
        conn: sqlite3.Connection = open_db(db_path, event_bus=app_context.event_bus)
        try:
            items = scanner.scan_library_all(
                conn=conn,
                disk_filter=disk,
                category_filter=category,
            )
            vertical = {_normalize_path(path) for path in vertical_trailers(conn)}
        finally:
            conn.close()

        items = _filter_since(items, since_dt)
        items = _apply_level_filter(items, resolved_level, resolved_season)

        existing: list[tuple[str, str]] = []  # (title, trailer_path_str)
        issues: list[tuple[str, str, str]] = []  # (title, trailer_path_str, issue_category)
        ffprobe_error = False

        for item in items:
            media_name = item.path.name
            # Locate the trailer on disk (the FS truth). Show/movie-level items
            # scan every known extension; season-level items probe the single
            # seasonal placement slot.
            if item.season_number is not None:
                seasonal_p = trailer_path_for_season(item.path, item.season_number, "mp4")
                found: Path | None = seasonal_p if seasonal_p.exists() else None
                trailer_p = seasonal_p
            else:
                # The SAME rule the download decision uses. When these two
                # disagree the audit reports "missing" for exactly the shows
                # the runner answers "already present" for.
                is_show = item.media_type == "tvshow"
                found = find_trailer(item.path, is_show=is_show, minimum_size_bytes=min_size) or find_trailer(
                    item.path, is_show=is_show
                )
                trailer_p = (
                    found if found is not None else trailer_path_for(item.path, media_name, media_type=item.media_type)
                )

            if found is None:
                issues.append((item.title, str(trailer_p), "missing"))
                continue

            actual_size = found.stat().st_size
            if actual_size < min_size:
                issues.append((item.title, str(found), "undersized"))
                continue

            ext = found.suffix.lstrip(".").lower()
            if ext not in allowed_exts:
                issues.append((item.title, str(found), "wrong_extension"))
                continue

            if _normalize_path(found) in vertical:
                issues.append((item.title, str(found), "vertical"))
                continue

            if deep:
                # Minimal duration probe via ffprobe. A more thorough playability
                # check (codec, bitrate, audio track presence) would require parsing
                # the full ffprobe JSON output and is intentionally out of scope.
                log.debug(
                    "trailers_verify_deep_probe",
                    trailer_path=str(found),
                )
                try:
                    result = subprocess.run(
                        [
                            "ffprobe",
                            "-v",
                            "error",
                            "-show_entries",
                            "format=duration",
                            "-of",
                            "default=noprint_wrappers=1:nokey=1",
                            str(found),
                        ],
                        capture_output=True,
                        text=True,
                        timeout=30,
                    )
                    # Flag corrupt files (non-zero returncode or empty output) and
                    # zero-duration files (ffprobe parsed a 0.0 or negative value).
                    duration_str = result.stdout.strip()
                    try:
                        duration_val = float(duration_str) if duration_str else 0.0
                    except ValueError:
                        duration_val = 0.0
                    if result.returncode != 0 or duration_val <= 0.0:
                        issues.append((item.title, str(found), "unplayable"))
                        continue
                except (subprocess.SubprocessError, FileNotFoundError, OSError) as exc:
                    log.error("trailers_verify_ffprobe_error", trailer_path=str(found), error=str(exc))
                    ffprobe_error = True
                    continue

            # Passed every applicable check — a healthy, present trailer (F6).
            existing.append((item.title, str(found)))

        if ffprobe_error:
            console.print("[red]" + t("cli_trailers.audit.ffprobe_error") + "[/red]")
            raise typer.Exit(code=4)

        # F6 / §8: always SHOW what exists on disk, not only what is missing.
        if existing:
            existing_table = Table(
                title=t("cli_trailers.audit.existing_title", existing=len(existing)), show_header=True
            )
            existing_table.add_column(t("cli_trailers.column.title"))
            existing_table.add_column(t("cli_trailers.column.path"))
            for title, path in existing:
                existing_table.add_row(title, path)
            console.print(existing_table)
        else:
            console.print("[dim]" + t("cli_trailers.audit.no_existing") + "[/dim]")

        if issues:
            table = Table(title=t("cli_trailers.audit.issues_title", found=len(issues)), show_header=True)
            table.add_column(t("cli_trailers.column.title"))
            table.add_column(t("cli_trailers.column.issue"))
            table.add_column(t("cli_trailers.column.path"))
            for title, path, issue in issues:
                table.add_row(title, issue, path)
            console.print(table)
            raise typer.Exit(code=2)

        console.print("[green]" + t("cli_trailers.audit.all_ok", existing=len(existing)) + "[/green]")


@app.command("audit", help=t("cli_trailers.audit.help"))
def audit(
    ctx: typer.Context,
    disk: str | None = typer.Option(None, "--disk", help=t("cli_trailers.opt.disk")),
    category: str | None = typer.Option(None, "--category", help=t("cli_trailers.opt.category")),
    since: str | None = typer.Option(None, "--since", help=t("cli_trailers.opt.since")),
    deep: bool = typer.Option(False, "--deep", help=t("cli_trailers.opt.deep")),
    level: str = typer.Option(
        "both",
        "--level",
        help=t("cli_trailers.opt.level_audit"),
    ),
    season: int | None = typer.Option(
        None,
        "--season",
        help=t("cli_trailers.opt.season"),
    ),
) -> None:
    """Audit existing trailers (canonical command).

    Runs five checks per trailer:
    1. Existence - trailer file present at the expected placement path.
    2. Size - file size >= config.trailers.filters.min_file_size_bytes.
    3. Extension - file suffix in config.trailers.filters.allowed_extensions.
    4. Shape - not taller than wide, by what the index read of it.
    5. Playable (opt-in, --deep) - ffprobe returns non-zero duration.

    Failures report a category: missing, undersized, wrong_extension, vertical, unplayable.
    Exit codes: 0 if all pass, 2 if any functional check fails,
    4 if a --deep ffprobe call errors out (probe itself broken).

    Args:
        ctx: Typer context carrying AppCtx (config available via ctx.obj.config).
        disk: Optional disk ID filter.
        category: Optional category ID filter.
        since: Optional ISO date lower bound for item age.
        deep: When True, run ffprobe playability check (expensive).
        level: Trailer level filter (show / season / both).
        season: Specific season number; implies --level=season.
    """
    _audit_impl(
        ctx,
        disk=disk,
        category=category,
        since=since,
        deep=deep,
        level=level,
        season=season,
    )


@app.command("remove-vertical", help=t("cli_trailers.vertical.help"))
def remove_vertical(
    ctx: typer.Context,
    apply: bool = typer.Option(False, "--apply", help=t("cli_trailers.vertical.apply_help")),
) -> None:
    """List the vertical trailers, or with ``--apply`` move them out of their folders.

    Args:
        ctx: Typer context carrying the loaded configuration.
        apply: Act; the default only says what would be done.

    Raises:
        typer.Exit: Code 1 when one that should have gone did not.
    """
    results = settle(ctx.obj.config, apply=apply)
    console = Console()
    for trailer, outcome in results:
        said = t_code("cli_trailers.vertical", outcome.value)
        console.print(said + "  " + str(trailer), soft_wrap=True, markup=False)
    gone = sum(outcome in (Outcome.WOULD_REMOVE, Outcome.REMOVED) for _, outcome in results)
    found = len(results)
    total = (
        t("cli_trailers.vertical.removed_total", gone=gone, found=found)
        if apply
        else t("cli_trailers.vertical.would_total", gone=gone, found=found)
    )
    console.print(total, markup=False)
    if any(outcome in (Outcome.BUSY, Outcome.FAILED, Outcome.OUTSIDE) for _, outcome in results):
        raise typer.Exit(code=1)


# ---------------------------------------------------------------------------
# purge — filesystem-truth orphan detection (P6.4 single-truth)
# ---------------------------------------------------------------------------


def _normalize_path(p: Path) -> str:
    """Return an NFC-normalized string form of *p* for stable set membership.

    macOS (macFUSE/HFS+) yields NFD path components from ``iterdir`` while the
    indexer stores NFC, so a naive ``==`` between a walked path and an indexer
    item path silently misses. NFC-normalizing BOTH sides makes the cross-
    reference reliable (project NFC/NFD dedup gotcha).

    Args:
        p: The path to normalize.

    Returns:
        The NFC-normalized ``str(p)``.
    """
    return unicodedata.normalize("NFC", str(p))


def _disk_paths_for(config: Any, disk: str | None) -> list[Path]:
    """Return the on-disk root paths for a ``--disk`` id (empty when unknown).

    Args:
        config: Loaded pipeline Config.
        disk: The disk id to resolve, or None.

    Returns:
        A list of matching disk root paths (usually one), or empty.
    """
    if disk is None:
        return []
    paths: list[Path] = []
    try:
        for d in config.disks:
            if d.id == disk:
                paths.append(Path(str(d.path)))
    except (AttributeError, TypeError):
        pass
    return paths


def _live_item_dirs(
    config: Any,
    app_context: Any,
    disk: str | None,
    *,
    seasons_enabled: bool,
    min_size: int,
) -> set[str] | None:
    """Return the NFC set of current library item directories (indexer truth).

    Mirrors the audit FS probe: enumerates every dispatched item via
    :meth:`Scanner.scan_library_all` and returns their media directories,
    NFC-normalized. This is the cross-reference the FS orphan walk uses to
    decide whether a trailer's media is still in the library.

    Returns ``None`` — NOT an empty set — when the index is unavailable
    (no resolved ``db_path``, or the open/scan fails). ``None`` tells the
    caller to SKIP the FS walk entirely so an unreadable index can never make
    every on-disk trailer look orphaned (a destructive false-positive).

    Args:
        config: Loaded pipeline Config.
        app_context: The AppContext (supplies the shared ``event_bus``).
        disk: Optional ``--disk`` id forwarded to the library scan.
        seasons_enabled: Whether season-level items are enumerated.
        min_size: Minimum trailer size forwarded to the scanner constructor.

    Returns:
        NFC-normalized set of live item directories, or ``None`` when the
        index is unavailable.
    """
    import sqlite3  # noqa: PLC0415 — deferred to avoid top-level import cost

    from personalscraper.indexer.db import open_db  # noqa: PLC0415

    db_path = getattr(getattr(config, "indexer", None), "db_path", None)
    if not isinstance(db_path, (str, Path)):
        return None

    scanner = Scanner(min_file_size_bytes=min_size, seasons_enabled=seasons_enabled)
    try:
        conn = open_db(Path(db_path), event_bus=app_context.event_bus)
    except (sqlite3.Error, OSError):
        log.warning("trailers_purge_index_unavailable", db_path=str(db_path))
        return None
    try:
        items = scanner.scan_library_all(conn=conn, disk_filter=disk, category_filter=None)
    except (sqlite3.Error, OSError):
        log.warning("trailers_purge_index_scan_failed", db_path=str(db_path))
        return None
    finally:
        conn.close()
    return {_normalize_path(item.path) for item in items}


def _trailers_in_media_dir(media_dir: Path) -> list[Path]:
    """Return every trailer file physically present under a media directory.

    Covers all placement conventions (see ``trailers.placement``): flat movie
    ``*-trailer.<ext>``, TV show ``Trailers/*.<ext>`` and season
    ``Saison NN/Trailers/*.<ext>``.

    Args:
        media_dir: The media directory to probe.

    Returns:
        Trailer files found inside ``media_dir`` (possibly empty).
    """
    from personalscraper.trailers.placement import (  # noqa: PLC0415
        _KNOWN_TRAILER_EXTENSIONS,
    )

    found: list[Path] = []
    # Flat movie-style trailers next to the media file.
    with suppress(OSError):
        found.extend(film_trailers(media_dir))
    # Show-level trailer subfolder and per-season Saison NN/ ones. Matched
    # case-insensitively, like every other trailer probe: naming one spelling
    # here while `_media_dir_has_content` skips both means a legacy-layout dir
    # is classified as holding no media AND yields no orphan files, so it is
    # dropped silently on every run instead of being healed or cleaned.
    subfolders = list(trailer_folders_in(media_dir))
    try:
        for season_dir in media_dir.glob("Saison *"):
            if season_dir.is_dir():
                subfolders.extend(trailer_folders_in(season_dir))
    except OSError:
        pass
    for sub in subfolders:
        if sub.is_dir():
            for ext in _KNOWN_TRAILER_EXTENSIONS:
                found.extend(p for p in sub.glob(f"*.{ext}") if p.is_file())
    return found


class _Found(NamedTuple):
    """What the walk of the disks and of the staging found.

    Attributes:
        orphans: The trailers whose medium is gone.
        gaps: The media present, missing from the index.
        left: The videos named as a clip, alone in their folder, that may be the film: nothing of it goes.
        unread: The folders that cannot be read: what they hold is unknown, and nothing of it goes.
    """

    orphans: list[Path]
    gaps: list[_HealTarget]
    left: list[Path]
    unread: list[Path]


def _discover_fs_orphan_trailers(
    config: Any,
    app_context: Any,
    *,
    disk: str | None,
    seasons_enabled: bool,
    min_size: int,
) -> _Found:
    """Classify on-disk trailers into true orphans vs index gaps (P6.4 FS-truth).

    Since P6.4 a successful download CLEARS its ledger entry, so the ledger can
    no longer be the source of orphan detection. This walks the storage disks
    (scanner-parity iteration so each dir resolves to a correct
    ``(disk_cfg, category_id, kind)``) plus the staging root, and for every
    media directory decides:

    * in the index (``live_dirs``) → the trailer is legitimate, skip;
    * absent from the index BUT holding real media (:func:`read_videos`) → NOT an
      orphan; the media is present but unindexed, so the dir is returned as an
      index gap to re-index;
    * holding a video that may be the medium itself, or not readable → returned
      apart, to be said, and nothing of its folder goes;
    * absent from the index AND holding no media video → its trailers are true
      orphans (the media is genuinely gone) and returned for deletion.

    Deletion is therefore driven by filesystem truth, never by index membership
    alone — a present but non-dispatched media dir (MediaElch-managed,
    scanned-not-yet-dispatched, or predating dispatch tracking) never loses its
    trailer. Staging is walked for orphan deletion only (it is not a library
    disk and cannot be re-indexed).

    Safety: when the index is unavailable (:func:`_live_item_dirs` returns
    ``None``) the whole walk is skipped — neither deletion nor healing runs.

    Args:
        config: Loaded pipeline Config.
        app_context: The AppContext (supplies the shared ``event_bus``).
        disk: Optional ``--disk`` id restricting the walk.
        seasons_enabled: Whether season-level items are enumerated.
        min_size: Minimum trailer size forwarded to the scanner constructor.

    Returns:
        What was found, each list possibly empty.
    """
    from personalscraper.indexer.scanner._modes._item_stage import _category_dirs_on_disk  # noqa: PLC0415

    live_dirs = _live_item_dirs(config, app_context, disk, seasons_enabled=seasons_enabled, min_size=min_size)
    if live_dirs is None:
        # Index unavailable — do NOT purge or heal on FS alone (would flag everything).
        log.warning("trailers_purge_fs_skipped_index_unavailable")
        return _Found([], [], [], [])

    found = _Found([], [], [], [])

    def sort_out(media_dir: Path, gap: _HealTarget | None) -> None:
        """Say what a folder the index does not know is; *gap*, how to index it, is ``None`` in the staging."""
        try:
            videos = read_videos(media_dir)
        except OSError as exc:
            log.warning("trailers_purge_folder_unread", path=str(media_dir), error=str(exc))
            found.unread.append(media_dir)
            return
        if videos.medium or videos.film_beside:
            if gap is not None:
                found.gaps.append(gap)
        elif videos.doubtful:
            found.left.extend(sorted(videos.doubtful))
        else:
            found.orphans.extend(one for one in _trailers_in_media_dir(media_dir) if one in videos.clips)

    # 1. Storage disks — scanner-parity iteration (video category folders present)
    #    so each gap carries the correct (disk_cfg, category_id, kind) for healing.
    for disk_cfg in getattr(config, "disks", []):
        if disk is not None and getattr(disk_cfg, "id", None) != disk:
            continue
        disk_path = Path(str(disk_cfg.path))
        if not is_mounted(disk_path):
            continue
        # ``categories`` gate where NEW media go, not what exists: a disk frozen to
        # ["audiobooks"] still holds films and series (the helper skips non-video ones).
        for category_id, category_dir in _category_dirs_on_disk(config, disk_cfg):
            kind: MediaItemKind = "show" if category_id in TV_CATEGORY_IDS else "movie"
            try:
                media_dirs = [m for m in category_dir.iterdir() if m.is_dir() and not m.name.startswith(".")]
            except OSError:
                found.unread.append(category_dir)
                continue
            for media_dir in media_dirs:
                if _normalize_path(media_dir) in live_dirs:
                    continue  # indexed library item — its trailers are legitimate
                sort_out(media_dir, _HealTarget(disk_cfg, category_id, kind, media_dir))

    # 2. Staging root (disk=None only) — deletion by FS truth, no heal (not a disk). Its film and
    #    show directories alone: elsewhere a file named as a trailer is a person's.
    if disk is None:
        staging = _staging_root(config)
        if staging is not None:
            try:
                media = media_folder_names(config)
                categories = [c for c in staging.iterdir() if c.name in media and c.is_dir()]
            except OSError:
                categories = []
            for category in categories:
                try:
                    media_dirs = [m for m in category.iterdir() if m.is_dir()]
                except OSError:
                    found.unread.append(category)
                    continue
                for media_dir in media_dirs:
                    if _normalize_path(media_dir) not in live_dirs:
                        sort_out(media_dir, None)

    return found


def _medium_folder_of(trailer: Path) -> Path:
    """The folder of the medium a trailer lies with: its own, or the one its ``Trailers/`` folder belongs to."""
    if not is_trailers_folder(trailer.parent):
        return trailer.parent
    above = trailer.parent.parent
    return above.parent if SEASON_DIR_RE.match(above.name) else above


# ---------------------------------------------------------------------------
# purge
# ---------------------------------------------------------------------------


@app.command(help=t("cli_trailers.purge.help"))
def purge(
    ctx: typer.Context,
    disk: str | None = typer.Option(None, "--disk", help=t("cli_trailers.opt.disk")),
    since: str | None = typer.Option(None, "--since", help=t("cli_trailers.opt.since")),
    dry_run: bool = typer.Option(False, "--dry-run", help=t("cli_trailers.opt.dry_run_purge")),
    include_state: bool = typer.Option(
        False,
        "--include-state",
        help=t("cli_trailers.opt.include_state"),
    ),
    level: str = typer.Option(
        "both",
        "--level",
        help=t("cli_trailers.opt.level_purge"),
    ),
    season: int | None = typer.Option(
        None,
        "--season",
        help=t("cli_trailers.opt.season"),
    ),
) -> None:
    """Remove orphan trailers whose media video is gone; heal index gaps.

    A trailer is orphan only when its media directory holds no real media video
    (FS truth) — present media, even if absent from the index, is never touched,
    and a video that may be the medium itself stays and is listed.
    A present-but-unindexed media dir is instead re-indexed (via the scanner's
    single-dir stage), so ``purge`` writes to ``library.db`` on a real run.

    When --include-state is set, after the filesystem purge completes call
    state_store.purge_orphans() and log the count in the CLI output.

    Args:
        ctx: Typer context carrying AppCtx (config available via ctx.obj.config).
        disk: Optional disk ID filter.
        since: Optional ISO date lower bound for item age.
        dry_run: When True, show orphans without deleting.
        include_state: When True, also call state_store.purge_orphans().
        level: Trailer level filter (show / season / both).
        season: Specific season number; implies --level=season.
    """
    config = ctx.obj.config
    console = Console()

    with _trailers_boundary(config, trial=dry_run) as app_context:
        seasons_enabled = _seasons_enabled_from_config(config)
        _resolve_level_and_season(level, season, seasons_enabled)  # validate args eagerly
        _parse_since(since)  # validate date format eagerly
        min_size = _min_file_size(config)

        state_file = Path(str(config.trailers.state_file))
        state_store = TrailerStateStore(state_file=state_file)

        # Orphan trailers come from the FILESYSTEM (P6.4 single-truth): a
        # successful download no longer records a ledger row, so the ledger
        # cannot be the source of orphan detection. The FS walk cross-references
        # on-disk trailer files against the indexer item set (mirrors the audit
        # FS probe). Legacy ledger entries are still honoured as HINTS (union)
        # so pre-P6.4 rows aren't lost. Keyed by NFC path to dedupe FS vs ledger.
        orphan_by_path: dict[str, Path] = {}

        # 1. FS truth (primary) — finds orphans regardless of ledger state, and
        #    surfaces present-but-unindexed media dirs as index gaps to re-index.
        fs_orphans, index_gaps, left, unread = _discover_fs_orphan_trailers(
            config,
            app_context,
            disk=disk,
            seasons_enabled=seasons_enabled,
            min_size=min_size,
        )
        for trailer_p in fs_orphans:
            orphan_by_path[_normalize_path(trailer_p)] = trailer_p

        # 2. Legacy ledger hints — entries whose media_path is gone but whose
        #    trailer_path still exists on disk (pre-P6.4 DOWNLOADED rows).
        for _key, entry_state in state_store.all_entries().items():
            media_path_str = getattr(entry_state, "media_path", None)
            if media_path_str and not Path(str(media_path_str)).exists():
                trailer_path_str = getattr(entry_state, "trailer_path", None)
                if trailer_path_str:
                    trailer_p = Path(str(trailer_path_str))
                    if trailer_p.exists() and _normalize_path(trailer_p) not in orphan_by_path:
                        # A row says where a trailer was written, not what stands there today: its folder does.
                        folder = _medium_folder_of(trailer_p)
                        try:
                            videos = read_videos(folder)
                        except OSError:
                            unread += [] if folder in unread else [folder]
                            continue
                        if videos.medium or videos.film_beside:
                            continue
                        if videos.doubtful:
                            left += sorted(videos.doubtful.difference(left))
                        elif trailer_p in videos.clips:
                            orphan_by_path[_normalize_path(trailer_p)] = trailer_p

        orphan_trailer_paths = list(orphan_by_path.values())

        # Apply --disk filter uniformly (FS roots are already disk-scoped; this
        # also scopes the ledger hints, whose paths can live anywhere).
        disk_paths = _disk_paths_for(config, disk)
        if disk_paths:
            orphan_trailer_paths = [
                p for p in orphan_trailer_paths if any(str(p).startswith(str(dp)) for dp in disk_paths)
            ]
            left = [p for p in left if any(str(p).startswith(str(dp)) for dp in disk_paths)]
            unread = [p for p in unread if any(str(p).startswith(str(dp)) for dp in disk_paths)]

        # Said before anything goes, on a trial and on a real purge alike (§8, rien en silence).
        for kept, said in (
            (left, t("cli_trailers.purge.left", left=len(left))),
            (unread, t("cli_trailers.purge.unread", unread=len(unread))),
        ):
            if kept:
                log.warning("trailers_purge_left", paths=[str(p) for p in kept], unread=kept is unread)
                console.print("[yellow]" + said + "[/yellow]")
                for one in kept:
                    console.print("  ? " + str(one), soft_wrap=True, markup=False)

        if dry_run:
            console.print(
                "[yellow]"
                + t("cli_trailers.dry_run_label")
                + "[/yellow] "
                + t("cli_trailers.purge.would_purge", orphans=len(orphan_trailer_paths))
            )
            # §8 (rien en silence): show WHICH trailers, not just a count.
            # ``soft_wrap`` keeps long paths on one line (no width-dependent crop).
            for trailer_p in orphan_trailer_paths:
                console.print("  - " + str(trailer_p), soft_wrap=True)
            if index_gaps:
                console.print(
                    "[yellow]"
                    + t("cli_trailers.dry_run_label")
                    + "[/yellow] "
                    + t("cli_trailers.purge.would_reindex", gaps=len(index_gaps))
                )
                for target in index_gaps:
                    console.print("  ~ " + str(target.media_dir), soft_wrap=True)
            if include_state:
                console.print(
                    "[yellow]"
                    + t("cli_trailers.dry_run_label")
                    + "[/yellow] "
                    + t("cli_trailers.purge.would_wipe_state")
                )
            return

        deleted = 0
        for trailer_p in orphan_trailer_paths:
            try:
                # Sandbox guard (a no-op in prod): a purge stays inside the sandbox's own roots.
                assert_within_sandbox(config, trailer_p)
                trailer_p.unlink()
                deleted += 1
                log.info("trailers_purge_deleted", path=str(trailer_p))
            except SandboxGuardError as exc:
                log.error("preprod_trailer_purge_refused", path=str(trailer_p), error=str(exc))
            except OSError as exc:
                log.warning("trailers_purge_delete_failed", path=str(trailer_p), error=str(exc))

        console.print("[green]" + t("cli_trailers.purge.purged", deleted=deleted) + "[/green]")

        # Heal the index for present-but-unindexed media dirs (writes to library.db).
        healed = _heal_index_gaps(config, app_context, index_gaps)
        if healed:
            console.print("[green]" + t("cli_trailers.purge.reindexed", healed=healed) + "[/green]")

        if include_state:
            try:
                purged_state = state_store.purge_orphans()
            except TrailerStateLocked:
                console.print("[red]" + t("cli_trailers.purge.locked") + "[/red]")
                raise typer.Exit(1)
            console.print("[green]" + t("cli_trailers.purge.purged_state", purged=purged_state) + "[/green]")
            log.info("trailers_purge_state_entries", count=purged_state)
