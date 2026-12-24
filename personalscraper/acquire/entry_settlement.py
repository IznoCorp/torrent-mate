"""What follows a client entry the application itself removed: its obligations, pairs and announcements.

One settlement for every removal the application makes, after a delete call that did not raise: the
operator's « Retirer de qBittorrent » (:mod:`personalscraper.app.trackers.removal`), a cross-seed's
removal (:mod:`personalscraper.app.trackers.cross_seed`) and the reswitch of a dead grab
(:mod:`personalscraper.acquire._reswitch`). Each obligation of the entry is released ``removedHere`` —
never left to the reconcile sweep, which would release it ``goneFromClient``, a false cause — the pairs
it was the cross-seed of are stopped, its gone mark is claimed so the reconcile does not announce it a
second time, and ``TorrentRemoved`` is emitted. A client answers a delete before its files are gone:
the settlement follows the gesture, not the disk.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Final

from personalscraper.acquire.events import SeedObligationReleased, TorrentRemoved
from personalscraper.acquire.obligations import judge
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.domain import CrossSeedStopCause
    from personalscraper.conf.models.api_config import TrackerEconomyConfig
    from personalscraper.core.event_bus import EventBus

log = get_logger("acquire.entry_settlement")

#: The reason the released obligations and the emitted events carry.
_REMOVED_HERE: Final = "removedHere"


def release_entry(
    info_hash: str,
    tracker: str | None,
    *,
    store: AcquireStore,
    event_bus: EventBus,
    clock: Callable[[], float],
    cause: CrossSeedStopCause = "removed",
    economies: Mapping[str, TrackerEconomyConfig] | None = None,
) -> list[str]:
    """Settle what follows an entry the application has just removed from the client, fail-soft.

    Its obligations are released ``removedHere``, the pairs it was the cross-seed of are stopped *cause*,
    its hash is marked gone and ``TorrentRemoved`` is emitted.

    Args:
        info_hash: The removed entry's lower-case hash.
        tracker: The tracker the entry ran on, ``None`` when unknown.
        store: The acquire store.
        event_bus: The bus the events are emitted on.
        clock: The wall clock, in epoch seconds.
        cause: Why the pairs stop.
        economies: The trackers' rules today, which judge whether an obligation still ran when released
            (:func:`release_obligations`); ``None`` reads each row's written rule alone.

    Returns:
        The tracker of each running obligation released (:func:`release_obligations`).
    """
    released = release_obligations(info_hash, store=store, event_bus=event_bus, clock=clock, economies=economies)
    _stop_pairs(info_hash, cause, store=store, clock=clock)
    # The mark is claimed so the reconcile pass that later sees this hash gone does not announce
    # it a second time, as « goneFromClient », for a removal the application made.
    _claim_gone(info_hash, store=store)
    event_bus.emit(TorrentRemoved(info_hash=info_hash, tracker=tracker, by=_REMOVED_HERE))
    return released


def _stop_pairs(info_hash: str, cause: CrossSeedStopCause, *, store: AcquireStore, clock: Callable[[], float]) -> None:
    """Stop the running pairs whose cross-seed was the removed entry, fail-soft.

    Nothing is excluded here: removing a torrent is no refusal of a tracker.

    Args:
        info_hash: The removed entry's lower-case hash.
        cause: Why they stop.
        store: The acquire store.
        clock: The wall clock, in epoch seconds.
    """
    try:
        for pair in store.cross_seed_pairs.by_entry(info_hash):
            store.cross_seed_pairs.stop(pair.source_hash, pair.tracker, cause, clock())
    except Exception as exc:  # noqa: BLE001 — fail-soft: the removal is done
        log.error("acquire.entry_settlement.pair_stop_failed", info_hash=info_hash, error=str(exc))


def _claim_gone(info_hash: str, *, store: AcquireStore) -> None:
    """Mark a removed hash as announced gone, fail-soft: the removal itself is done.

    Args:
        info_hash: The removed entry's lower-case hash.
        store: The acquire store.
    """
    try:
        store.download_marks.try_mark_gone(info_hash)
    except Exception as exc:  # noqa: BLE001 — fail-soft: an advisory mark never undoes a removal
        log.warning("acquire.entry_settlement.gone_mark_failed", info_hash=info_hash, error=str(exc))


def release_obligations(
    info_hash: str,
    *,
    store: AcquireStore,
    event_bus: EventBus,
    clock: Callable[[], float],
    economies: Mapping[str, TrackerEconomyConfig] | None = None,
) -> list[str]:
    """Release the obligations of one removed entry, fail-soft.

    The entry has left: a store fault is logged, and the sweep releases ``goneFromClient`` what this
    could not.

    Args:
        info_hash: The removed entry's lower-case hash.
        store: The acquire store.
        event_bus: The bus ``SeedObligationReleased`` is emitted on.
        clock: The wall clock, in epoch seconds.
        economies: The trackers' rules today; ``None`` reads each row's written rule alone.

    Returns:
        The tracker of each obligation this call released while it was still running (neither met under
        its binding rule, :func:`~personalscraper.acquire.obligations.judge`, nor broken). Each one released
        is announced by ``SeedObligationReleased`` once stored; an obligation already released stays so and
        is not announced.
    """
    try:
        return _release_unsafe(info_hash, store=store, event_bus=event_bus, clock=clock, economies=economies)
    except Exception as exc:  # noqa: BLE001 — fail-soft: the removal is done; the sweep is the fallback
        log.error("acquire.entry_settlement.release_failed", info_hash=info_hash, error=str(exc))
        return []


def _release_unsafe(
    info_hash: str,
    *,
    store: AcquireStore,
    event_bus: EventBus,
    clock: Callable[[], float],
    economies: Mapping[str, TrackerEconomyConfig] | None,
) -> list[str]:
    """Release the obligations of one removed entry, letting a store fault through.

    Args:
        info_hash: The removed entry's lower-case hash.
        store: The acquire store.
        event_bus: The bus ``SeedObligationReleased`` is emitted on.
        clock: The wall clock, in epoch seconds.
        economies: The trackers' rules today; ``None`` reads each row's written rule alone.

    Returns:
        The trackers of the running obligations released.
    """
    now = int(clock())
    released: list[str] = []
    for obligation in store.seed.list_unreleased():
        if obligation.info_hash.lower() != info_hash or obligation.id is None:
            continue
        # JUDGED BEFORE THE RELEASE (row 960): a stamp under a looser rule than today's still ran.
        ran = obligation.breached_at is None and not judge(obligation, economies).met
        if store.seed.release(obligation.id, now, _REMOVED_HERE):
            if ran:
                released.append(obligation.source_tracker)
            # After the write: the push says « released » only of an obligation that is.
            event_bus.emit(
                SeedObligationReleased(
                    info_hash=info_hash, source_tracker=obligation.source_tracker, released_by=_REMOVED_HERE
                )
            )
    return released
