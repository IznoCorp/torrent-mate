"""The ``seed-sweep`` job: one obligation sweep, the torrents' uploads, then the trackers' statistics and health."""

from __future__ import annotations

import dataclasses
import os
import time
from collections.abc import Callable, Collection, Iterator
from contextlib import closing
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any

from personalscraper.acquire.client_comparison import ComparisonHeld
from personalscraper.acquire.entry_tracker import EntryTracker
from personalscraper.acquire.obligation_backfill import is_filed_video
from personalscraper.acquire.obligations import DEFAULT_SEED_RULE, ObligationSweepReport, sweep_obligations
from personalscraper.acquire.ratio_cost import UploadReading
from personalscraper.acquire.restored_store import DiskAway, RestoredClient, client_short, place_again
from personalscraper.acquire.standing import tracker_economies
from personalscraper.acquire.store import ConcreteAcquireStore
from personalscraper.api.torrent import scoped
from personalscraper.api.tracker import build_tracker_client, resolve_active
from personalscraper.app.jobs.base import JobBoundary, JobResult, job_boundary
from personalscraper.app.notifications.wiring import AttachedRelay, attach_push_relay
from personalscraper.app.trackers.activation import TrackerActivation
from personalscraper.app.trackers.alert import RatioAlert
from personalscraper.app.trackers.health import TrackerHealth
from personalscraper.app.trackers.stats_poll import AccountStatsPoll
from personalscraper.core.event_bus import EventBus
from personalscraper.core.media_types import MEDIA_FOLDER_DEPTH, media_folder_of
from personalscraper.core.sqlite import is_mounted, names_a_volume
from personalscraper.i18n import t
from personalscraper.indexer.library_view import LibraryIndex
from personalscraper.ingest.tracker import IngestTracker, tracker_file
from personalscraper.logger import get_logger
from personalscraper.subscribers.redis_stream import build_redis_publisher

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.context import AcquireContext
    from personalscraper.api.torrent._base import HashLookup
    from personalscraper.api.torrent._contracts import TorrentLister
    from personalscraper.app.supervisor.execution import RunRecorder
    from personalscraper.conf.models.config import Config
    from personalscraper.config import Settings

# The seed commands' logger: the sweep's lines keep the name they are read by.
log = get_logger("cli.seed")


def probe_trackers(
    config: Config,
    store: AcquireStore,
    event_bus: EventBus,
    *,
    build_client: Callable[..., Any] = build_tracker_client,
) -> None:
    """Look after the trackers' health at the sweep's pass: one bounded probe per idle tracker, then T2's judgement.

    A tracker no real call touched for 30 minutes gets ONE call (``t=caps``, or ``account_stats`` where its
    client claims it); a tracker unreachable for an hour or refusing its identifier on two passes is switched
    off, and an unreachable one lifts on its answer (K5 DESIGN § 2.4, O-6 A, O-7 A). Fail-soft: the pass is a
    side job of the sweep, whose report and exit code it never changes.

    Args:
        config: Loaded configuration (the trackers' ``enabled`` flags and credentials).
        store: The acquire store holding ``tracker_health``.
        event_bus: Where ``TrackerDisabled`` / ``TrackerReenabled`` are emitted.
        build_client: Builds a tracker's client for its probe.
    """
    try:
        names = resolve_active(config.tracker.providers, "tracker")
        if not names:
            return
        health = TrackerHealth(store.tracker_health, time.time, event_bus=event_bus, trackers=names)
        activation = TrackerActivation(health, lambda name: build_client(name, config.tracker, event_bus=event_bus))
        report = activation.probe_idle(names)
        log.info("seed_sweep_tracker_probe", trackers=len(names), probed=report.probed, failed=report.failed)
    except Exception:
        log.warning("seed_sweep_tracker_probe_failed", exc_info=True)


def poll_account_stats(
    config: Config, acquire: AcquireContext | None, store: AcquireStore, event_bus: EventBus
) -> dict[str, int]:
    """Read the claiming trackers' account statistics at the sweep's pass, one call each.

    A key lacking the right to the statistics alone gets one ``t=caps`` call more (:class:`AccountStatsPoll`).

    The ratios it measures raise the ratio alert (:class:`RatioAlert`) on the same bus.

    Fail-soft: the poll is a side job of the sweep. A poll that raises is logged, adds no count to the
    report line and leaves the exit code alone.

    Args:
        config: Loaded configuration (the trackers' economy blocks).
        acquire: The acquisition context holding the tracker registry.
        store: The acquire store the figures are kept in.
        event_bus: Where ``RatioMeasured``, ``RatioAlertRaised`` and T2's events are emitted.

    Returns:
        The report line's ``observed`` / ``unknown`` / ``failed`` counts, empty when the poll raised.
    """
    try:
        assert acquire is not None  # the store the caller checked comes from it
        RatioAlert(store.tracker_health, config.tracker, event_bus=event_bus).subscribe()
        poll = AccountStatsPoll(
            acquire.tracker_registry,
            store,
            event_bus,
            time.time,
            economy=tracker_economies(config.tracker.providers),
        )
        return dataclasses.asdict(poll.run())
    except Exception:
        log.warning("seed_sweep_stats_poll_failed", exc_info=True)
        return {}


def sample_uploads(config: Config, store: AcquireStore, client: TorrentLister, now: int) -> None:
    """Keep what each complete torrent of this environment has sent, for its yield (ratio module, form B).

    The client's own counters, one listing and no tracker call. Only measured: no obligation, no torrent
    and no download is touched. Fail-soft: the sample is a side job of the sweep, whose report and exit code
    it never changes, and a missed pass is caught up by the next one's counters.

    Args:
        config: Loaded configuration (the instance's scope in the client, the trackers' names).
        store: The acquire store the figures are kept in.
        client: The torrent client.
        now: Unix epoch seconds of the pass.
    """
    try:
        tracker_of = EntryTracker(config).of
        readings = [
            UploadReading(
                info_hash=item.hash.lower(),
                name=item.name,
                tracker=tracker_of(item),
                size_bytes=item.size_bytes,
                added_at=None if item.added_on is None else int(item.added_on.timestamp()),
                counter_bytes=item.uploaded_bytes,
            )
            for item in scoped(client.get_completed(), config.torrent.active_scope())
            # A client that does not serve the counter says nothing: no row, never a zero.
            if item.uploaded_bytes is not None and item.size_bytes > 0
        ]
        store.torrent_uploads.sample(readings, now)
        log.info("seed_sweep_uploads_sampled", torrents=len(readings))
    except Exception:
        log.warning("seed_sweep_uploads_sample_failed", exc_info=True)


def _folders_holding(config: Config) -> Callable[[Collection[int]], dict[int, set[Path]]]:
    """Give the reading of where the library holds the videos of a torrent, by their exact sizes.

    Args:
        config: The configuration, naming the library's index.

    Returns:
        The reading: it raises ``IndexUnavailable`` when the index cannot be read, which places nothing.
    """

    def read(sizes: Collection[int]) -> dict[int, set[Path]]:
        if config.indexer.db_path is None:
            return {}
        with LibraryIndex(config.indexer.db_path).reader() as reader:
            return reader.folders_holding(sizes)

    return read


def _videos_below(category: Path) -> Iterator[Path]:
    """List the videos of a category's folder, as the disk holds them.

    Args:
        category: The folder; absent, it holds none.

    Yields:
        Each video.

    Raises:
        OSError: A folder cannot be listed: what it holds is unknown.
    """

    def unread(error: OSError) -> None:
        raise error

    if category.is_dir():
        for folder, _below, files in os.walk(category, onerror=unread):
            yield from (Path(folder) / name for name in files if is_filed_video(PurePosixPath(name)))


def _videos_on_disks(config: Config) -> Callable[[], dict[Path, set[int]]]:
    """Give the reading of the videos of each media folder, by their sizes, read on the disks themselves.

    For a store put back from a backup: the index may be as old as the store, and knows no file filed since.

    Args:
        config: The configuration, naming the disks and the categories' folders.

    Returns:
        The reading: it raises ``OSError`` when a disk is away or a folder cannot be listed, which places nothing.
    """

    def read() -> dict[Path, set[int]]:
        found: dict[Path, set[int]] = {}
        names = sorted({config.category(one).folder_name for one in config.all_category_ids})
        for disk in config.disks:
            if not disk.path.is_dir() or (names_a_volume(str(disk.path)) and not is_mounted(disk.path)):
                raise DiskAway(disk.id)
            for category in names:
                for video in _videos_below(disk.path / category):
                    place = media_folder_of(video.parent.relative_to(disk.path))
                    if len(place.parts) == MEDIA_FOLDER_DEPTH:
                        found.setdefault(disk.path / place, set()).add(video.stat().st_size)
        return found

    return read


def _settle_comparison(
    config: Config,
    store: AcquireStore,
    client: RestoredClient,
    client_is_whole: bool,
    on_refusal: Callable[[str], None] | None,
) -> None:
    """Record that the client was read against this store, one put back from a backup being looked through first.

    Until then every deleter refuses (:mod:`personalscraper.acquire.client_comparison`). Fail-soft: what cannot be
    read or written leaves the store unknown, and the next pass begins again.

    Args:
        config: Loaded configuration.
        store: The acquire store, just swept.
        client: The torrent client.
        client_is_whole: A person said to go on without the torrents that are not settled.
        on_refusal: Told why deletions stay refused, in words.
    """
    try:
        if not store.compared:
            placed = place_again(
                store,
                client,
                scope=config.torrent.active_scope(),
                tracker_of=EntryTracker(config).of,
                library=_videos_on_disks(config),
            )
            # Filed already: the restored journal of the ingest does not know it, and would take it in again.
            ingested = IngestTracker(tracker_file(config.paths.data_dir))
            for item, folder in placed.filed:
                if not ingested.is_ingested(item.hash):
                    ingested.mark_ingested(item.hash, item.name, "copied", str(folder))
            if not placed.whole:
                away = placed.disk_away
                store.hold_comparison(ComparisonHeld("disk_away", disk=away) if away else ComparisonHeld("unread"))
                log.error("seed_sweep_store_not_compared", consequence="every deletion is refused until a whole pass")
                return
            if placed.unsettled and not client_is_whole:
                store.hold_comparison(ComparisonHeld("unsettled"))
                log.error("seed_sweep_store_not_compared", unsettled=placed.unsettled)
                if on_refusal is not None:
                    on_refusal(t("cli_acquisition.seed.sweep.unsettled", torrents=placed.unsettled))
                return
            log.info("seed_sweep_store_compared", filed=len(placed.filed))
        store.mark_compared()
    except Exception:
        log.error("seed_sweep_comparison_failed", exc_info=True)


def _may_sweep(
    config: Config,
    store: AcquireStore,
    client: HashLookup,
    client_is_whole: bool,
    on_refusal: Callable[[str], None] | None,
) -> bool:
    """Say whether the store may be swept with the client as it is: one no sweep has settled asks more of it.

    What is missing is kept in the store, for the screens.

    Args:
        config: Loaded configuration.
        store: The acquire store.
        client: The torrent client.
        client_is_whole: A person said that what the client holds is all there will be.
        on_refusal: Told why not, in words.

    Returns:
        ``False`` when the client is silent or holds too few of the torrents that owe.
    """
    if client_is_whole or store.compared:
        return True
    try:
        held = client_short(store, client, scope=config.torrent.active_scope())
    except Exception as exc:  # noqa: BLE001 — a silent client compares nothing, and the next pass asks again
        log.warning("seed_sweep_client_silent", error=str(exc) or type(exc).__name__)
        held = ComparisonHeld("client_silent")
    if held is None:
        return True
    store.hold_comparison(held)
    log.error("seed_sweep_client_not_trusted", cause=held.cause, owed=held.owed, present=held.present)
    if on_refusal is not None:
        on_refusal(
            t("cli_acquisition.seed.sweep.client_short", owed=held.owed or 0, present=held.present or 0)
            if held.cause == "client_short"
            else t("cli_acquisition.seed.sweep.client_silent")
        )
    return False


def _sweep(
    config: Config,
    store: AcquireStore,
    client: RestoredClient,
    event_bus: EventBus,
    *,
    client_is_whole: bool,
    on_refusal: Callable[[str], None] | None,
) -> ObligationSweepReport:
    """Sweep the obligations, then settle whether the client was read against this store.

    Args:
        config: Loaded configuration.
        store: The acquire store.
        client: The torrent client.
        event_bus: The bus the pass speaks on.
        client_is_whole: A person said that what the client holds is all there will be.
        on_refusal: Told why a restored store is not swept, in words.

    Returns:
        The pass's figures; a client error, with nothing written, when a restored store expects more of the client.
    """
    if not _may_sweep(config, store, client, client_is_whole, on_refusal):
        return ObligationSweepReport(len(store.seed.list_unreleased()), 0, 0, 0, client_error=True)
    report = sweep_obligations(
        store,
        client,
        now=int(time.time()),
        rule=DEFAULT_SEED_RULE,
        event_bus=event_bus,
        scope=config.torrent.active_scope(),
        economies=tracker_economies(config.tracker.providers),
        # Row 873: the pass first writes the rows no writer recorded, trackers resolved as everywhere.
        tracker_of=EntryTracker(config).of,
        folders_holding=_folders_holding(config),
    )
    if not report.client_error and not report.backfill_error:
        _settle_comparison(config, store, client, client_is_whole, on_refusal)
    return report


def awaits_comparison(config: Config) -> bool:
    """Say whether the store waits for a first sweep: every deletion is refused until then.

    Args:
        config: Loaded configuration.

    Returns:
        ``True`` for a store put back from a backup, or never swept; ``False`` with no torrent client or no store.

    Raises:
        sqlite3.Error: ``acquire.db`` cannot be read.
    """
    if config.torrent.client_off() or config.acquire.db_path is None:
        return False
    with closing(ConcreteAcquireStore.read_only(Path(config.acquire.db_path))) as store:
        return not store.compared


def run(
    config: Config,
    settings: Settings,
    *,
    event_bus: EventBus,
    row: RunRecorder | None,
    step_boundary: JobBoundary | None = None,
    attach_relay: Callable[..., AttachedRelay] = attach_push_relay,
    poll: Callable[[Config, AcquireContext | None, AcquireStore, EventBus], dict[str, int]] = poll_account_stats,
    probe: Callable[[Config, AcquireStore, EventBus], None] = probe_trackers,
    on_refusal: Callable[[str], None] | None = None,
    on_report: Callable[[dict[str, Any]], None] | None = None,
    silent: bool = False,
    client_is_whole: bool = False,
) -> JobResult:
    """Run one seed-obligation sweep.

    Asks the torrent client once about every open obligation, keeps what each torrent sent, then reads
    the account statistics of the trackers that publish them and looks after the trackers' health. The pass's events are
    pushed to the accounts that receive them and published on the web's live stream.

    A silent pass settles the obligations on a bus of its own, which nobody listens to: nothing is
    pushed nor streamed. It reads no tracker: an alert raised there is marked as told, so it would be
    lost for good, and the next normal pass raises it instead.

    Args:
        config: Loaded configuration.
        settings: Loaded settings.
        event_bus: Hears what the sweep emits.
        row: The caller's run row, or ``None``.
        step_boundary: Opens the context; ``None`` opens ``per_step_boundary``.
        attach_relay: Attaches the push relay to the sweep's bus.
        poll: Reads the account statistics.
        probe: Looks after the trackers' health.
        on_refusal: Told why the sweep cannot run, in words.
        on_report: Told the report line (the sweep's figures, then the poll's).
        client_is_whole: A person said that the client will hold no more than it does: a restored store is then swept
            though torrents that owe are not in it.
        silent: Whether the pass tells nobody and leaves the trackers alone (K9, the first sweep).

    Returns:
        Code 0 with the sweep's figures; 1 with none when no torrent client or no acquire store
        is configured, when the client failed (nothing was written), or when a restored store expects more of it.
    """
    with (
        job_boundary(step_boundary, config, settings, event_bus=event_bus, build_torrent_client=True) as app_context,
        closing(
            AttachedRelay(None)
            if silent
            else attach_relay(config, settings, app_context.event_bus, torrent_client=app_context.torrent_client)
        ) as relay,
    ):
        store = app_context.acquire.store if app_context.acquire is not None else None
        if app_context.torrent_client is None or store is None:
            log.error(
                "seed_sweep_not_configured",
                has_client=app_context.torrent_client is not None,
                has_store=store is not None,
            )
            if on_refusal is not None:
                on_refusal(t("cli_acquisition.seed.sweep.not_configured"))
            return JobResult(1)
        # Built by hand, not through the boundary's ``stream_events``: it is flushed before the report line.
        redis_publisher = None if silent else build_redis_publisher(app_context.event_bus, config.web, origin="cli")
        polled: dict[str, int] = {}
        try:
            report = _sweep(
                config,
                store,
                app_context.torrent_client,
                EventBus() if silent else app_context.event_bus,
                client_is_whole=client_is_whole,
                on_refusal=on_refusal,
            )
            sample_uploads(config, store, app_context.torrent_client, int(time.time()))
            if not silent:
                # Before the probe: a tracker the poll just called is no longer idle, so it is called once per pass.
                polled = poll(config, app_context.acquire, store, app_context.event_bus)
                probe(config, store, app_context.event_bus)
        finally:
            if redis_publisher is not None:
                redis_publisher.close()
        # Drained here: the pass's pushes are sent, and nothing the relay logs follows the report line.
        relay.close()
        if on_report is not None:
            on_report({**dataclasses.asdict(report), **polled})
        if report.client_error:
            return JobResult(1)
        # §5 « résultat chiffré »: the pass's numbers on its pipeline_run row, so
        # Système shows the sweep's last run like the other scheduled jobs.
        counts = {
            "open": report.open,
            "satisfied": report.satisfied,
            "marked_absent": report.marked_absent,
            "released": report.released,
            "backfilled": report.backfilled,
            "written_absent": report.written_absent,
            "backfill_skipped": report.backfill_skipped,
            "backfill_error": int(report.backfill_error),
            "files_unknown": report.files_unknown,
        }
        if row is not None:
            row.record_counts(counts)
    return JobResult(0, counts)
