"""RWK's request in its worker: one pass, or one candidate taken by hand.

The pass and the take themselves are :mod:`personalscraper.app.trackers.ratio_pass`; here they are given the
engine of one invocation (the trackers' own clients, so the same rate limits and breakers, and the download
client), the settings read as the files say them now, and the request's ``pipeline_run`` row.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, Protocol

from personalscraper.acquire.events import RatioPassChanged
from personalscraper.api.tracker import RecentListable
from personalscraper.app.configuration.switches import LiveSwitches
from personalscraper.app.trackers.ratio_pass import RatioDeps, RatioRunner, history_of, last_pass, took
from personalscraper.app.trackers.ratio_rules import Titles
from personalscraper.conf.loader import resolve_config_path
from personalscraper.indexer.library_view import IndexUnavailable, LibraryIndex
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire.context import AcquireContext
    from personalscraper.api.torrent.qbittorrent import QBitClient
    from personalscraper.conf.models.config import Config
    from personalscraper.config import Settings
    from personalscraper.core.event_bus import EventBus
    from personalscraper.reports.reasons import StepReason

log = get_logger("app.supervisor.ratio_execution")


class Record(Protocol):
    """Writes a pass's numbers and what it took on its run's row."""

    def __call__(self, counts: dict[str, int], *, reasons: Sequence[StepReason] = ()) -> None:
        """Write them.

        Args:
            counts: The numbers.
            reasons: What is said beside them.
        """


def library_titles(config: Config) -> Titles:
    """Read the titles the library holds.

    Args:
        config: Loaded configuration.

    Returns:
        Them, under their local and original names.

    Raises:
        IndexUnavailable: The library's index cannot be read.
    """
    db_path = config.indexer.db_path
    if db_path is None:
        raise IndexUnavailable("no library index is configured")
    with LibraryIndex(db_path).reader() as reader:
        rows = reader.live_items()
    return Titles.of(
        (tmdb if isinstance(tmdb := row.ids.get("tmdb"), int) else None, title, row.year)
        for row in rows
        for title in (row.title, row.original_title)
    )


def ratio_deps(
    config: Config,
    acquire: AcquireContext | None,
    client: QBitClient | None,
    event_bus: EventBus,
    switches: Callable[[], Config],
) -> RatioDeps | None:
    """Fill what a pass works with from one invocation's engine.

    Args:
        config: Loaded configuration.
        acquire: The invocation's acquisition services.
        client: Its download client.
        event_bus: Its bus.
        switches: The settings as the files say them now.

    Returns:
        It, ``None`` when the acquisition store is not wired.
    """
    if acquire is None or acquire.store is None:
        return None
    registry = acquire.tracker_registry
    return RatioDeps(
        config=switches,
        store=acquire.store,
        # A client that cannot list every torrent cannot count the room: nothing is taken through it.
        client=client if hasattr(client, "every_torrent") else None,
        trackers={name: one for name, one in registry.clients().items() if isinstance(one, RecentListable)},
        transports=registry.transports(),
        library=lambda: library_titles(config),
        publish=lambda run_uid: event_bus.emit(RatioPassChanged(run_uid=run_uid)),
    )


def run_ratio(
    config: Config,
    settings: Settings,
    *,
    run_uid: str,
    candidate: str | None,
    by_hand: bool,
    record: Record | None = None,
) -> int:
    """Run one pass, or take one candidate by hand.

    Args:
        config: Loaded configuration.
        settings: Loaded settings.
        run_uid: The request.
        candidate: The candidate to take; ``None`` for a pass.
        by_hand: Whether a person asked for the pass.
        record: Writes on the run's row what it did.

    Returns:
        The exit code: 0, or 1 when the acquisition store is not wired. A candidate not taken is no failure: why
        is kept on it.
    """
    from personalscraper.cli_helpers import per_step_boundary  # noqa: PLC0415 — the command layer
    from personalscraper.subscribers import redis_stream  # noqa: PLC0415 — idem

    switches = LiveSwitches(resolve_config_path(), config).read
    rwk = switches().rwk
    if not rwk.active_trackers() and candidate is None:
        return 0
    with per_step_boundary(config, settings, build_torrent_client=True, torrent_client_awaited=True) as context:
        publisher = redis_stream.build_redis_publisher(context.event_bus, config.web, origin="worker")
        try:
            deps = ratio_deps(config, context.acquire, context.torrent_client, context.event_bus, switches)
            if deps is None:
                return 1
            runner = RatioRunner(deps)
            if candidate is None:
                said = runner.run(run_uid, by_hand=by_hand)
                if said is not None and record is not None:
                    counts, took_ones = history_of(said)
                    record(counts, reasons=took_ones)
            else:
                why = runner.take(run_uid, candidate)
                log.info("ratio_take_by_hand", taken=why is None, why=why)
                if record is not None:
                    last = last_pass(deps.store)
                    taken = [one for one in last.candidates if why is None and one.id == candidate] if last else []
                    record({"ratio_taken": len(taken)}, reasons=[took(one) for one in taken])
            return 0
        finally:
            if publisher is not None:
                publisher.close()
