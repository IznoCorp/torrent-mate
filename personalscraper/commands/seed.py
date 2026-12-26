"""CLI command group: ``personalscraper seed`` — manual seed-pure tagger (O1).

Sub-commands:
- ``seed mark <info_hash>``   — apply the ``seed-pure`` tag to a torrent.
- ``seed unmark <info_hash>`` — remove the ``seed-pure`` tag from a torrent.
- ``seed list``               — list all completed torrents tagged ``seed-pure``.
- ``seed sweep``              — one obligation sweep: stamp ``satisfied_at`` / ``released_at``
  (``--silent``: telling nobody, with no supervisor running).
- ``seed ledger [TRACKER]``    — what each tracker's account moves day by day, and its room (a read).
- ``seed purge``              — a sandbox's nightly purge of its met torrents (preprod and dev, never prod).

Registered as a Typer sub-group (``seed_app = typer.Typer(...)`` mounted via
``_root_app.add_typer``). Sub-commands use ``@seed_app.command("name")``
(NOT ``@command_with_telemetry`` which is root-app-only).
Uses ``@handle_cli_errors``, ``per_step_boundary``,
``build_torrent_client=True`` (every sub-command but ``ledger`` touches the torrent client, and
``sweep`` also guards the acquire store; the guard ``torrent_client is not None``
is checked at command entry and exits 1 with a clear message otherwise).

The sweep's and the purge's bodies are :mod:`personalscraper.app.jobs`'s.

Import direction: commands/ imports app/, core/, conf/, acquire/, api/, cli_app, cli_helpers.
"""

from __future__ import annotations

import json
import time
from contextlib import nullcontext
from typing import TYPE_CHECKING, Any

import typer
from rich.console import Console
from rich.table import Table

from personalscraper import cli_helpers
from personalscraper.acquire.preprod_purge import PurgeDecision, purge_preprod_downloads
from personalscraper.acquire.store import build_acquire_store
from personalscraper.api.torrent._base import lookup_scoped, scoped, tags_to_take, triage_skip_reason
from personalscraper.api.torrent._contracts import CategoryLister
from personalscraper.api.tracker._factory import build_tracker_client
from personalscraper.app.jobs import seed_purge as seed_purge_job
from personalscraper.app.jobs import seed_sweep as seed_sweep_job
from personalscraper.app.notifications.wiring import attach_push_relay
from personalscraper.app.trackers.activation import (
    TrackerActivation as TrackerActivation,  # re-exported: the tests patch its probe here
)
from personalscraper.app.trackers.ledger import (
    LEDGER_DAYS,
    DayState,
    LedgerRead,
    LedgerThreshold,
    Outlook,
    RoomUnknownReason,
    ThresholdKind,
    TrackerLedger,
    calendar_day,
)
from personalscraper.app.trackers.stats_poll import (
    AccountStatsPoll as AccountStatsPoll,  # re-exported: the tests patch its run here
)
from personalscraper.cli_app import app as _root_app
from personalscraper.cli_helpers import handle_cli_errors, per_step_boundary
from personalscraper.commands import run_follow
from personalscraper.commands._cli_run_row import cli_run_row
from personalscraper.conf.environment import store_path
from personalscraper.conf.models.api_config import ProductionScope, TorrentScope
from personalscraper.core.event_bus import EventBus
from personalscraper.core.tags import SEED_ONLY, SEED_PURE
from personalscraper.i18n import format_decimal, t
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.api.torrent._base import HashLookup, TorrentItem
    from personalscraper.conf.models.api_config import ClientScope
    from personalscraper.conf.models.config import Config

log = get_logger("cli.seed")

# Typer sub-group for the ``seed`` command.
seed_app = typer.Typer(help=t("cli_acquisition.seed.group_help"))

console = Console()


def _seed_tag(scope: object) -> str:
    """Return the tag ``seed`` writes and lists: the one the instance's own triage skips.

    A scoped instance, production or a sandbox, never reads ``seed-pure``: every torrent a
    sandbox adds may carry it for v0. Its triage skips ``seed-only`` beside its instance tags
    (``api.torrent._base.triage_skip_reason``), so that is the tag a scoped ``seed mark`` writes.

    Args:
        scope: The active client's scope.

    Returns:
        ``seed-only`` under a scope (production's or a sandbox's), else ``seed-pure``.
    """
    return SEED_ONLY if isinstance(scope, (ProductionScope, TorrentScope)) else SEED_PURE


def _instance_torrents(client: Any, scope: ClientScope | None) -> list[TorrentItem]:
    """Return the torrents ``seed list`` reads its marks from.

    A sandbox's own torrents are listed in any state, so a mark on a download in progress
    shows; elsewhere the completed ones, as before.

    Args:
        client: The torrent client.
        scope: The instance's scope.

    Returns:
        The instance's torrents to look the mark up on.
    """
    if isinstance(scope, TorrentScope) and isinstance(client, CategoryLister):
        return scoped(client.get_by_category(scope.category), scope)
    return scoped(client.get_completed(), scope)


def _own_torrent(client: HashLookup, info_hash: str, scope: ClientScope) -> TorrentItem:
    """Return the torrent of a hash, refusing one that is not this instance's.

    Args:
        client: The torrent client.
        info_hash: The hash asked for.
        scope: The instance's scope.

    Returns:
        The torrent.

    Raises:
        typer.Exit: Code 1 when the client holds no such torrent, or another instance does.
    """
    own, _foreign = lookup_scoped(client, {info_hash.lower()}, scope)
    if not own:
        log.error("seed_not_own", info_hash=info_hash)
        console.print(
            "[red]"
            + t("cli_acquisition.seed.error_label")
            + "[/red] "
            + t("cli_acquisition.seed.not_own", info_hash=info_hash)
        )
        raise typer.Exit(code=1)
    return own[0]


@seed_app.command("mark", help=t("cli_acquisition.seed.mark.help"))
@handle_cli_errors
def seed_mark(
    ctx: typer.Context,
    info_hash: str = typer.Argument(..., help=t("cli_acquisition.seed.mark.hash_help")),
) -> None:
    """Mark a torrent already in the client as seeded only, never triaged.

    The tag is ``seed-pure``; under a scope (production's or a sandbox's) it is ``seed-only``,
    the one that instance's triage skips, written with the instance tag it is read with. Under
    any scope it is refused on a torrent that is not the instance's. Idempotent: tagging a torrent
    that already carries them is a no-op at the client level.

    Args:
        ctx: Typer context carrying the loaded ``Config`` in ``ctx.obj``.
        info_hash: Lowercase-hex info hash of the torrent to tag.

    Raises:
        typer.Exit: Exit code 1 when no torrent client is configured, or, under a scope,
            when the torrent is not the instance's.
    """
    config = ctx.obj.config
    settings = cli_helpers.get_settings()
    with per_step_boundary(config, settings, build_torrent_client=True) as app_context:
        if app_context.torrent_client is None:
            log.error("seed_mark_no_client", info_hash=info_hash)
            console.print(
                "[red]" + t("cli_acquisition.seed.error_label") + "[/red] " + t("cli_acquisition.seed.no_client")
            )
            raise typer.Exit(code=1)
        scope = config.torrent.active_scope()
        marker = _seed_tag(scope)
        tags = [marker]
        if scope is not None:
            # A sandbox's seed-pure decides what prod v0 ingests: never on another instance's torrent.
            tags += tags_to_take(_own_torrent(app_context.torrent_client, info_hash, scope), scope)
        app_context.torrent_client.add_tags(info_hash, tags)
        log.info("seed_marked", info_hash=info_hash, tag=marker)
        tag = "[bold]" + marker + "[/bold]"
        done = t("cli_acquisition.seed.mark.done", info_hash=info_hash, tag=tag)
        console.print("[green]" + t("cli_acquisition.seed.mark.done_label") + "[/green] " + str(done))


@seed_app.command("unmark", help=t("cli_acquisition.seed.unmark.help"))
@handle_cli_errors
def seed_unmark(
    ctx: typer.Context,
    info_hash: str = typer.Argument(..., help=t("cli_acquisition.seed.unmark.hash_help")),
) -> None:
    """Remove the seeded-only mark from a torrent in the client.

    The tag is ``seed-pure``; under a scope (production's or a sandbox's) it is ``seed-only``,
    the instance tag staying. Under any scope it is refused on a torrent that is not the instance's.
    Idempotent: removing the tag from a torrent that does not carry it is a no-op at the
    client level.

    Args:
        ctx: Typer context carrying the loaded ``Config`` in ``ctx.obj``.
        info_hash: Lowercase-hex info hash of the torrent to untag.

    Raises:
        typer.Exit: Exit code 1 when no torrent client is configured, or, under a scope,
            when the torrent is not the instance's.
    """
    config = ctx.obj.config
    settings = cli_helpers.get_settings()
    with per_step_boundary(config, settings, build_torrent_client=True) as app_context:
        if app_context.torrent_client is None:
            log.error("seed_unmark_no_client", info_hash=info_hash)
            console.print(
                "[red]" + t("cli_acquisition.seed.error_label") + "[/red] " + t("cli_acquisition.seed.no_client")
            )
            raise typer.Exit(code=1)
        scope = config.torrent.active_scope()
        marker = _seed_tag(scope)
        if scope is not None:
            _own_torrent(app_context.torrent_client, info_hash, scope)
        app_context.torrent_client.remove_tags(info_hash, [marker])
        log.info("seed_unmarked", info_hash=info_hash, tag=marker)
        tag = "[bold]" + marker + "[/bold]"
        done = t("cli_acquisition.seed.unmark.done", info_hash=info_hash, tag=tag)
        console.print("[green]" + t("cli_acquisition.seed.unmark.done_label") + "[/green] " + str(done))


@seed_app.command("list", help=t("cli_acquisition.seed.list.help"))
@handle_cli_errors
def seed_list(ctx: typer.Context) -> None:
    """List the torrents currently marked as seeded only.

    Unscoped, the completed torrents whose ``tags`` hold ``seed-pure``. Under a scope, the
    instance's torrents its own triage skips for their ``seed-only`` mark; a sandbox's are
    read in any state, so a mark on a download in progress shows. Output is a Rich table with columns: Hash,
    Name, Tags, State.

    Args:
        ctx: Typer context carrying the loaded ``Config`` in ``ctx.obj``.

    Raises:
        typer.Exit: Exit code 1 when no torrent client is configured.
    """
    config = ctx.obj.config
    settings = cli_helpers.get_settings()
    with per_step_boundary(config, settings, build_torrent_client=True) as app_context:
        if app_context.torrent_client is None:
            log.error("seed_list_no_client")
            console.print(
                "[red]" + t("cli_acquisition.seed.error_label") + "[/red] " + t("cli_acquisition.seed.no_client")
            )
            raise typer.Exit(code=1)
        scope = config.torrent.active_scope()
        marker = _seed_tag(scope)
        torrents = _instance_torrents(app_context.torrent_client, scope)
        if isinstance(scope, (ProductionScope, TorrentScope)):
            marked = [x for x in torrents if triage_skip_reason(x, scope) == "seed_only"]
        else:
            marked = [x for x in torrents if SEED_PURE in (getattr(x, "tags", None) or [])]
        log.info("seed_list", total=len(torrents), marked=len(marked), tag=marker)
        if not marked:
            console.print(t("cli_acquisition.seed.list.none", tag="[bold]" + marker + "[/bold]"))
            return
        table = Table(title=t("cli_acquisition.seed.list.title", tag=marker), show_lines=True)
        table.add_column(t("cli_acquisition.seed.list.col_hash"), style="dim", no_wrap=True)
        table.add_column(t("cli_acquisition.seed.list.col_name"))
        table.add_column(t("cli_acquisition.seed.list.col_tags"))
        table.add_column(t("cli_acquisition.seed.list.col_state"))
        for torrent in marked:
            table.add_row(
                torrent.hash,
                torrent.name,
                ", ".join(torrent.tags),
                torrent.state,
            )
        console.print(table)


def _probe_trackers(config: Config, store: AcquireStore, event_bus: EventBus) -> None:
    """Probe the idle trackers with this module's client builder (see ``seed_sweep.probe_trackers``).

    Args:
        config: Loaded configuration.
        store: The acquire store holding ``tracker_health``.
        event_bus: Where ``TrackerDisabled`` / ``TrackerReenabled`` are emitted.
    """
    seed_sweep_job.probe_trackers(config, store, event_bus, build_client=build_tracker_client)


_poll_account_stats = seed_sweep_job.poll_account_stats


def _print_error(message: str) -> None:
    """Print an error line.

    Args:
        message: The error, already translated.
    """
    console.print("[red]" + t("cli_acquisition.seed.error_label") + "[/red] " + message)


def _refuse_beside_a_supervisor(config: Config) -> None:
    """Refuse a silent sweep while a supervisor runs: its own sweep speaks of the same obligations.

    Args:
        config: Loaded configuration.

    Raises:
        typer.Exit: Code 2 when the lease is live, or cannot be read.
    """
    try:
        supervised = run_follow.lease_live(config)
    except run_follow.SupervisorStateUnreadable:
        _print_error(t("cli_acquisition.seed.sweep.lease_unreadable"))
        raise typer.Exit(code=2) from None
    if supervised:
        _print_error(t("cli_acquisition.seed.sweep.supervisor_running"))
        raise typer.Exit(code=2)


@seed_app.command("sweep", help=t("cli_acquisition.seed.sweep.help"))
@handle_cli_errors
def seed_sweep(
    ctx: typer.Context,
    silent: bool = typer.Option(False, "--silent", help=t("cli_acquisition.seed.sweep.silent_help")),
) -> None:
    """Run one seed-obligation sweep and print its report as one JSON line.

    Asks the torrent client once about every open obligation, stamps
    ``satisfied_at`` on those whose floor is reached and ``released_at`` on those
    whose torrent stayed gone for the confirmation delay, and emits the matching
    events. Then reads the account statistics of the trackers that publish them
    (one call each, its ``observed`` / ``unknown`` / ``failed`` counts added to
    the line) and looks after the trackers' health (one bounded probe per idle
    tracker, T2's switch-off and lift); neither changes the sweep's own figures
    or the exit code. A ratio under its tracker's threshold raises the ratio
    alert, and the pass's events are pushed to the accounts that receive them
    and published on the web's live stream. Meant to run under ``personalscraper schedule`` (hourly).

    ``--silent`` settles the obligations and tells nobody: nothing is pushed nor streamed, and no
    tracker is read. It is the first sweep after the reprise, run twice at least 30 minutes apart,
    and it is refused while a supervisor holds its lease.

    Args:
        ctx: Typer context carrying the loaded ``Config`` in ``ctx.obj``.
        silent: Settle the obligations on a bus nobody listens to.

    Raises:
        typer.Exit: Exit code 1 when no torrent client or no acquire store is
            configured, or when the client failed (nothing was written); 2 when a silent
            sweep is refused because a supervisor holds its lease, or its lease cannot be read.
    """
    config = ctx.obj.config
    settings = cli_helpers.get_settings()
    if silent:
        _refuse_beside_a_supervisor(config)
    with cli_run_row(config, "seed-sweep") as run_rec:
        result = seed_sweep_job.run(
            config,
            settings,
            event_bus=EventBus(),
            row=run_rec,
            step_boundary=per_step_boundary,
            attach_relay=attach_push_relay,
            poll=_poll_account_stats,
            probe=_probe_trackers,
            on_refusal=_print_error,
            on_report=lambda line: typer.echo(json.dumps(line)),
            silent=silent,
        )
        # Raised inside the row's context: the row ends in error.
        if result.code:
            raise typer.Exit(code=result.code)


def _say_purge(dry_run: bool, decisions: list[PurgeDecision], purged: int, kept: int) -> None:
    """Print one line per decision, then the summary.

    Args:
        dry_run: Whether nothing was deleted.
        decisions: The purge's decisions.
        purged: How many were purged (would be, on a dry run).
        kept: How many were kept.
    """
    for decision in decisions:
        typer.echo(
            t(
                "cli_acquisition.seed.purge.decision",
                verdict=decision.verdict.value,
                info_hash=decision.info_hash,
                name=decision.name,
            )
        )
    if dry_run:
        typer.echo(t("cli_acquisition.seed.purge.summary_dry_run", purged=purged, kept=kept))
    else:
        typer.echo(t("cli_acquisition.seed.purge.summary", purged=purged, kept=kept))


@seed_app.command("purge", help=t("cli_acquisition.seed.purge.help"))
@handle_cli_errors
def seed_purge(
    ctx: typer.Context,
    dry_run: bool = typer.Option(False, "--dry-run", help=t("cli_acquisition.seed.purge.dry_run_help")),
    max_purged: int = typer.Option(
        seed_purge_job.DEFAULT_MAX_PURGED, "--max", min=1, help=t("cli_acquisition.seed.purge.max_help")
    ),
) -> None:
    """Run a sandbox's purge: delete its torrents whose seed obligation is met, keep every other.

    Refused in prod before the client is built. Prints one line per
    decision (verdict code, info hash, name), then a summary.

    Args:
        ctx: Typer context carrying the loaded ``Config`` in ``ctx.obj``.
        dry_run: Decide and report only; nothing is deleted, released or journaled.
        max_purged: The most torrents this run deletes.

    Raises:
        typer.Exit: Exit code 2 in prod, when the sandbox's library store (the
            journal) is absent, or when the client scope is refused; 1 when no
            torrent client or acquire store is configured, or the client cannot
            list its torrents.
    """
    outside = seed_purge_job.environment_refusal()
    if outside is not None:
        _print_error(outside)
        raise typer.Exit(code=2)
    config = ctx.obj.config
    # A dry run deletes nothing and records no row: `cli_run_row` closes every row it opens as a
    # success, and a dry run must not stand as the cron's last run on Système. A real run opens its
    # row before the job's refusals, so a missing journal fails the row instead of staying silent.
    row = nullcontext() if dry_run else cli_run_row(config, "seed-purge")
    with row as run_rec:
        result = seed_purge_job.run(
            config,
            cli_helpers.get_settings(),
            event_bus=EventBus(),
            row=run_rec,
            dry_run=dry_run,
            max_purged=max_purged,
            step_boundary=per_step_boundary,
            purge=purge_preprod_downloads,
            resolve_store=store_path,
            on_refusal=_print_error,
            on_report=lambda decisions, purged, kept: _say_purge(dry_run, decisions, purged, kept),
        )
        if result.code:
            raise typer.Exit(code=result.code)


#: The units a volume is written in, each 1024 of the one before, with the decimals it carries.
_VOLUME_UNITS = (("b", 0), ("kib", 1), ("mib", 1), ("gib", 1), ("tib", 3))


def _volume(size: int | None) -> str:
    """Write an account volume in the largest unit that keeps it at one or more: only 0 reads 0.

    Args:
        size: Bytes, ``None`` when unknown.

    Returns:
        « 40.0 MiB », « 12.3 GiB », « 1.234 TiB », or the word for unknown.
    """
    words = {
        "b": t("cli_acquisition.seed.ledger.units.b"),
        "kib": t("cli_acquisition.seed.ledger.units.kib"),
        "mib": t("cli_acquisition.seed.ledger.units.mib"),
        "gib": t("cli_acquisition.seed.ledger.units.gib"),
        "tib": t("cli_acquisition.seed.ledger.units.tib"),
    }
    if size is None:
        return str(t("cli_acquisition.seed.ledger.unknown"))
    value, rank = float(size), 0
    # Rounded before the unit is chosen: a volume just under the next unit is never « 1024.0 » of its own.
    while round(value, 1) >= 1024 and rank < len(_VOLUME_UNITS) - 1:
        value, rank = value / 1024, rank + 1
    unit, decimals = _VOLUME_UNITS[rank]
    return f"{format_decimal(value, decimals)} {words[unit]}"


def _threshold_line(threshold: LedgerThreshold) -> str:
    """Say one threshold: the room before it, and when the present rate crosses it.

    Args:
        threshold: The threshold.

    Returns:
        The line.
    """
    kinds = {
        ThresholdKind.ALERT: t("cli_acquisition.seed.ledger.kinds.alert"),
        ThresholdKind.FLOOR: t("cli_acquisition.seed.ledger.kinds.floor"),
        ThresholdKind.TARGET: t("cli_acquisition.seed.ledger.kinds.target"),
    }
    day = "" if threshold.crosses_at is None else calendar_day(threshold.crosses_at)
    if threshold.below:
        room = t("cli_acquisition.seed.ledger.missing", volume=_volume(threshold.upload_missing_bytes))
        outlooks = {
            Outlook.DATED: t("cli_acquisition.seed.ledger.back_dated", day=day),
            Outlook.BEYOND_YEAR: t("cli_acquisition.seed.ledger.back_beyond_year"),
            Outlook.NEVER: t("cli_acquisition.seed.ledger.back_never"),
        }
    else:
        room = (
            t("cli_acquisition.seed.ledger.room_unknown")
            if threshold.below is None
            else t("cli_acquisition.seed.ledger.room", volume=_volume(threshold.download_room_bytes))
        )
        outlooks = {
            Outlook.DATED: t("cli_acquisition.seed.ledger.under_dated", day=day),
            Outlook.BEYOND_YEAR: t("cli_acquisition.seed.ledger.under_beyond_year"),
            Outlook.NEVER: t("cli_acquisition.seed.ledger.under_never"),
        }
    return str(
        t(
            "cli_acquisition.seed.ledger.threshold",
            kind=kinds[threshold.kind],
            ratio=format_decimal(threshold.ratio, 2),
            room=room,
            when=outlooks.get(threshold.outlook, t("cli_acquisition.seed.ledger.outlook_unknown")),
        )
    )


def _say_ledger(ledger: TrackerLedger) -> None:
    """Print one tracker's ledger: its days, its rate, its thresholds.

    Args:
        ledger: The ledger.
    """
    if ledger.observed_at is None:
        console.print(t("cli_acquisition.seed.ledger.never_read", tracker=ledger.tracker))
        return
    states = {
        DayState.WHOLE: "",
        DayState.RUNNING: t("cli_acquisition.seed.ledger.states.running"),
        DayState.PARTIAL: t("cli_acquisition.seed.ledger.states.partial"),
        DayState.UNMEASURED: t("cli_acquisition.seed.ledger.states.unmeasured"),
        DayState.UNREAD: t("cli_acquisition.seed.ledger.states.unread"),
    }
    table = Table(title=t("cli_acquisition.seed.ledger.title", tracker=ledger.tracker))
    table.add_column(t("cli_acquisition.seed.ledger.col_day"), no_wrap=True)
    table.add_column(t("cli_acquisition.seed.ledger.col_uploaded"), justify="right")
    table.add_column(t("cli_acquisition.seed.ledger.col_downloaded"), justify="right")
    table.add_column(t("cli_acquisition.seed.ledger.col_state"))
    for day in ledger.days:
        table.add_row(day.day, _volume(day.uploaded_bytes), _volume(day.downloaded_bytes), states[day.state])
    console.print(table)
    if ledger.trend is None:
        console.print(t("cli_acquisition.seed.ledger.no_trend"))
    else:
        console.print(
            t(
                "cli_acquisition.seed.ledger.trend",
                since=calendar_day(ledger.trend.since),
                until=calendar_day(ledger.trend.until),
                uploaded=_volume(ledger.trend.uploaded_per_day),
                downloaded=_volume(ledger.trend.downloaded_per_day),
            )
        )
    for threshold in ledger.thresholds:
        console.print(_threshold_line(threshold))
    # An account never read returned above: its reason is that line.
    if ledger.room_unknown_reason is RoomUnknownReason.RATIO_NOT_PUBLISHED:
        console.print(t("cli_acquisition.seed.ledger.reasons.ratioNotPublished"))
    elif ledger.room_unknown_reason is RoomUnknownReason.RATIO_NOT_FROM_VOLUMES:
        console.print(t("cli_acquisition.seed.ledger.reasons.ratioNotFromVolumes"))


@seed_app.command("ledger", help=t("cli_acquisition.seed.ledger.help"))
@handle_cli_errors
def seed_ledger(
    ctx: typer.Context,
    tracker: str = typer.Argument(None, help=t("cli_acquisition.seed.ledger.tracker_help")),
    days: int = typer.Option(LEDGER_DAYS, "--days", min=1, max=3660, help=t("cli_acquisition.seed.ledger.days_help")),
) -> None:
    """Print what each tracker's account moved day by day, its rate and its room before each threshold.

    A read of ``acquire.db``: no tracker is called and nothing is written.

    Args:
        ctx: Typer context carrying the loaded ``Config`` in ``ctx.obj``.
        tracker: One tracker's configured name; every tracker switched on when omitted.
        days: How many days are read, today included; the rate rests on the same ones.

    Raises:
        typer.Exit: Exit code 1 when the configuration names no such tracker.
    """
    config = ctx.obj.config
    read = LedgerRead(config, lambda: build_acquire_store(config.acquire))
    providers = config.tracker.providers
    names = [tracker] if tracker else [name for name, provider in providers.items() if provider.enabled]
    for name in names:
        ledger = read.read(name, time.time(), days)
        if ledger is None:
            _print_error(t("cli_acquisition.seed.ledger.not_found", tracker=name))
            raise typer.Exit(code=1)
        _say_ledger(ledger)
    console.print(t("cli_acquisition.seed.ledger.shared"))


# Register the seed sub-group on the root Typer app (import side-effect, called by cli.py).
_root_app.add_typer(seed_app, name="seed")

__all__ = ["seed_app", "seed_ledger", "seed_list", "seed_mark", "seed_purge", "seed_sweep", "seed_unmark"]
