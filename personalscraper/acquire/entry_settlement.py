"""What follows a client entry the application itself removed: its obligations, pairs and announcements.

One settlement for every removal the application makes, after a delete call that did not raise: the
operator's « Retirer de qBittorrent » (:mod:`personalscraper.app.trackers.removal`), a cross-seed's
removal (:mod:`personalscraper.app.trackers.cross_seed`) and the reswitch of a dead grab
(:mod:`personalscraper.acquire._reswitch`). Each obligation of the entry is released ``removedHere`` —
never left to the reconcile sweep, which would release it ``goneFromClient``, a false cause — the pairs
it was the cross-seed of are stopped, its gone mark is claimed so the reconcile does not announce it a
second time, and ``TorrentRemoved`` is emitted. A client answers a delete before its files are gone:
the settlement follows the gesture, not the disk.

A removal that asks it (``breach_owed``: the operator's « Retirer de qBittorrent », the only caller that
does) stamps broken, before the release, each obligation KNOWN owed at the gesture
(:func:`~personalscraper.acquire.obligations.owed_now`), and announces it (``SeedObligationBreached``):
the torrent stopped seeding while it still owed. The entry's own figures, read before it left
(``leaving``), judge it: a download that never completed owes nothing, and its ratio and seed time say
whether it was met. A row whose rules are not written is unknown, never stamped; a met one owed
nothing, whatever rule its tracker has written since. A cross-seed's cut, a switch's stop and the
reswitch of a dead grab release without stamping.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Final

from personalscraper.acquire.events import SeedObligationBreached, SeedObligationReleased, TorrentRemoved
from personalscraper.acquire.obligations import Leaving, judge, owed_now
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
    breach_owed: bool = False,
    leaving: Leaving | None = None,
) -> list[str]:
    """Settle what follows an entry the application has just removed from the client, fail-soft.

    Its obligations are released ``removedHere`` (the owed ones stamped broken first when *breach_owed*),
    the pairs it was the cross-seed of are stopped *cause*, its hash is marked gone and ``TorrentRemoved``
    is emitted.

    Args:
        info_hash: The removed entry's lower-case hash.
        tracker: The tracker the entry ran on, ``None`` when unknown.
        store: The acquire store.
        event_bus: The bus the events are emitted on.
        clock: The wall clock, in epoch seconds.
        cause: Why the pairs stop.
        economies: The trackers' rules today, which judge whether an obligation still ran when released
            (:func:`release_obligations`); ``None`` reads each row's written rule alone.
        breach_owed: Whether an obligation judged owed is stamped broken (:func:`release_obligations`).
        leaving: What the client said of the entry before it left (:func:`release_obligations`).

    Returns:
        The tracker of each running obligation released (:func:`release_obligations`).
    """
    released = release_obligations(
        info_hash,
        store=store,
        event_bus=event_bus,
        clock=clock,
        economies=economies,
        breach_owed=breach_owed,
        leaving=leaving,
    )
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
    breach_owed: bool = False,
    leaving: Leaving | None = None,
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
        breach_owed: Whether a row known owed at the gesture
            (:func:`~personalscraper.acquire.obligations.owed_now`) is stamped broken before its
            release, and announced by ``SeedObligationBreached``. Read only with *economies*: with none,
            a row whose rules are not written cannot be told from an owed one, and unknown is never
            stamped.
        leaving: What the client said of the entry before it left: whether its download completed, its
            ratio and seed time. ``None`` when nobody read it: a row no sweep saw seeding is then not
            stamped.

    Returns:
        The tracker of each obligation this call released while it was still running (neither met under
        its binding rule, :func:`~personalscraper.acquire.obligations.judge`, nor broken). Each one released
        is announced by ``SeedObligationReleased`` once stored; an obligation already released stays so and
        is not announced.
    """
    try:
        return _release_unsafe(
            info_hash,
            store=store,
            event_bus=event_bus,
            clock=clock,
            economies=economies,
            breach_owed=breach_owed,
            leaving=leaving,
        )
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
    breach_owed: bool,
    leaving: Leaving | None,
) -> list[str]:
    """Release the obligations of one removed entry, letting a store fault through.

    Args:
        info_hash: The removed entry's lower-case hash.
        store: The acquire store.
        event_bus: The bus ``SeedObligationReleased`` and ``SeedObligationBreached`` are emitted on.
        clock: The wall clock, in epoch seconds.
        economies: The trackers' rules today; ``None`` reads each row's written rule alone.
        breach_owed: Whether a row known owed is stamped broken before its release.
        leaving: What the client said of the entry before it left, ``None`` when nobody read it.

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
        # The removal ends a seeding that was still owed: said as what it is, a broken obligation, before
        # the release closes the row. Only what a tracker counts broken: the entry's own figures judge it,
        # a download never completed and a row already met owe nothing.
        broken = breach_owed and economies is not None and owed_now(obligation, economies, now, leaving=leaving)
        if broken:
            store.seed.mark_breached(obligation.id, now)
        if store.seed.release(obligation.id, now, _REMOVED_HERE):
            if ran:
                released.append(obligation.source_tracker)
            if broken:
                event_bus.emit(
                    SeedObligationBreached(
                        info_hash=info_hash,
                        source_tracker=obligation.source_tracker,
                        dispatched_path=obligation.dispatched_path,
                        cause=_REMOVED_HERE,
                    )
                )
            # After the write: the push says « released » only of an obligation that is.
            event_bus.emit(
                SeedObligationReleased(
                    info_hash=info_hash,
                    source_tracker=obligation.source_tracker,
                    released_by=_REMOVED_HERE,
                    breached=broken,
                    cross_seed=obligation.cross_seed_of is not None,
                )
            )
    return released
