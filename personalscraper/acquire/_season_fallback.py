"""The R6 season → episodes fallback, shared by its two triggers.

A season ``wanted`` row is an all-or-nothing bet on one release carrying a whole
season. When that bet is over and the season is still incomplete, the row goes
terminal (``fallback_episodes``) and the episodes it did not bring are re-queued
individually, so the per-episode retry loop can still resolve them.

Two things end the bet, and they are unrelated:

- **the cadence cutoff** — the season row aged out without ever finding a pack
  (:meth:`~personalscraper.acquire._pass_gates.PassGatesMixin._apply_cutoff_gate`);
- **a landed but incomplete pack** — the grab was dispatched to the library and
  did not carry every aired episode
  (:func:`~personalscraper.acquire.reconcile.reconcile_wanted`).

The transition itself is identical in both, which is why it lives here and not
in either caller. The difference is WHICH episodes get re-queued: the cutoff
path knows nothing about ownership and re-enqueues the whole aired season (the
detect pass skips the owned ones), while the landed path has just computed the
missing set episode by episode and passes exactly that — re-queuing the twelve
episodes a pack DID deliver would churn twelve rows the very next sweep closes.

Import direction: acquire/ inward only — ports and domain, never a pass.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING

from personalscraper.acquire.domain import OPEN_WANTED_STATUSES, WantedItem, aired_of_season
from personalscraper.acquire.events import SeasonFellBackToEpisodes
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from collections.abc import Iterable

    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.core.event_bus import EventBus


log = get_logger("acquire.season_fallback")


@dataclass(frozen=True)
class SeasonFallback:
    """What one call to :func:`fall_back_to_episodes` actually did.

    Two zeros need telling apart and a bare count cannot do it: « I transitioned
    the row and every gap already had an open row » and « another pass got there
    first » both re-queue nothing, and only the first is this pass's work.

    Attributes:
        claimed: Whether THIS call transitioned the season row. ``False`` means
            a concurrent pass won the guarded UPDATE; nothing was announced.
        reenqueued: Episode rows actually created by this call.
        kept: Whether the season row was left as it is because no episode carries its request on:
            nothing was queued and none of its episodes holds an open row (row 727).
    """

    claimed: bool
    reenqueued: int
    kept: bool = False


def fall_back_to_episodes(
    store: AcquireStore,
    item: WantedItem,
    *,
    now: int,
    event_bus: EventBus,
    episodes: Iterable[int] | None = None,
) -> SeasonFallback:
    """Re-queue a season's episodes individually and close the season row (R6).

    Re-enqueues each requested episode that does not already hold an OPEN row
    (a live row is reused as-is — a duplicate ``(follow, season, episode)``
    would double-search and double-grab), transitions the season row to
    ``fallback_episodes``, then emits :class:`SeasonFellBackToEpisodes` — but
    only if the transition was actually THIS call's to make.

    Emit-after-persist, as everywhere else: the status write lands first, so a
    crash between the two loses the announcement rather than announcing a
    transition that did not happen.

    The episodes are queued BEFORE the season row goes terminal, and that order
    is load-bearing the other way round: a crash in the gap leaves the gaps
    queued under a season row still open, which the next pass re-runs
    idempotently (the ``find`` skips them) — where the reverse order would leave
    a terminal season whose gaps were never queued at all, and nothing walks a
    terminal row again.

    A row that already holds a terminal/absorbed status DOES get a fresh one:
    absorption is irreversible by design, so the fallback re-mints it.

    A fallback with no episode to hand the request to closes nothing: when it
    queues no row and none of the season's episodes holds an open one (the aired
    cache knows no episode of the season), a terminal season row would end the
    request in silence. The season row is then left as it is and logged.

    Args:
        store: The acquire store.
        item: The season ``wanted`` row (``id``, ``followed_id`` and ``season``
            non-None — the callers assert it).
        now: Unix epoch seconds, stamped on the re-enqueued rows.
        event_bus: The bus the announcement fires on (REQUIRED — project
            contract: every emission site takes the bus explicitly).
        episodes: The episode numbers to re-queue. ``None`` means « every aired
            episode of the season », read from the follow's catalog cache.

    Returns:
        Whether this call claimed the transition, and how many episode rows it
        created. Each caller logs its own line from it, so the two triggers stay
        distinguishable in the journal.
    """
    assert item.id is not None  # ensured by the callers' SELECTs
    assert item.season is not None
    season_wanted_id = item.id
    followed_id = item.followed_id
    season_number = item.season

    if episodes is None:
        aired_rows = store.aired.list_for_followed(followed_id)
        # Aired by the pass's day (row 706): an announced episode is not searchable, and gets no row.
        episode_numbers = sorted(
            int(r.episode) for r in aired_of_season(aired_rows, season_number, date.fromtimestamp(now))
        )
    else:
        episode_numbers = sorted(set(episodes))

    reenqueued = _reenqueue_episodes(store, item, episode_numbers, now=now)
    if reenqueued == 0 and not _carried_by_an_open_episode(store, item, episode_numbers):
        log.warning(
            "acquire.season_fallback.nothing_to_requeue",
            wanted_id=season_wanted_id,
            followed_id=followed_id,
            season=season_number,
        )
        return SeasonFallback(claimed=False, reenqueued=0, kept=True)

    # The CLAIM, and the whole reason it is read: ``fallback_season`` is guarded
    # in SQL on kind + open status, so of two passes racing on one row exactly
    # one transitions it. Announcing without reading that answer let the LOSER
    # fire a second operator notification for a single transition — saying
    # « 0 re-mis en file », which is the loser describing the winner's work.
    if not store.wanted.fallback_season(season_wanted_id):
        return SeasonFallback(claimed=False, reenqueued=reenqueued)

    event_bus.emit(
        SeasonFellBackToEpisodes(
            season_wanted_id=season_wanted_id,
            media_ref=item.media_ref,
            season=season_number,
            reenqueued_count=reenqueued,
        ),
    )
    return SeasonFallback(claimed=True, reenqueued=reenqueued)


def _carried_by_an_open_episode(store: AcquireStore, item: WantedItem, episode_numbers: Iterable[int]) -> bool:
    """Say whether one of the season's episodes already holds an OPEN row.

    Args:
        store: The acquire store.
        item: The season ``wanted`` row (``followed_id`` and ``season`` non-None).
        episode_numbers: The episode numbers the fallback was to re-queue.

    Returns:
        ``True`` when at least one of them is being searched or downloaded on its own.
    """
    open_statuses = tuple(sorted(OPEN_WANTED_STATUSES))
    return any(
        store.wanted.find(
            followed_id=item.followed_id, kind="episode", season=item.season, episode=number, statuses=open_statuses
        )
        is not None
        for number in episode_numbers
    )


def _reenqueue_episodes(store: AcquireStore, item: WantedItem, episode_numbers: Iterable[int], *, now: int) -> int:
    """Queue each episode of the season row that holds no OPEN row yet.

    A live row is reused as-is — a duplicate ``(follow, season, episode)`` would
    double-search and double-grab. A row that only holds a terminal/absorbed
    status DOES get a fresh one: absorption is irreversible by design. The rows
    are an engine writer's, so they carry ``trigger='automatic'`` (SR5).

    Args:
        store: The acquire store.
        item: The season ``wanted`` row (``followed_id`` and ``season`` non-None).
        episode_numbers: The episode numbers to re-queue.
        now: Unix epoch seconds, stamped on the re-enqueued rows.

    Returns:
        How many episode rows this call created.
    """
    assert item.season is not None
    open_statuses = tuple(sorted(OPEN_WANTED_STATUSES))
    reenqueued = 0
    for episode_number in episode_numbers:
        existing = store.wanted.find(
            followed_id=item.followed_id,
            kind="episode",
            season=item.season,
            episode=episode_number,
            statuses=open_statuses,
        )
        if existing is not None:
            continue
        # An episode a person stopped waiting for is not handed a fresh row (``episode_set_aside``).
        if store.set_aside.holds(item.followed_id, item.season, episode_number):
            continue
        store.wanted.add(
            WantedItem(
                media_ref=item.media_ref,
                kind="episode",
                status="pending",
                enqueued_at=now,
                followed_id=item.followed_id,
                season=item.season,
                episode=episode_number,
                trigger="automatic",
            ),
        )
        reenqueued += 1
    return reenqueued


def remint_absorbed_episodes(store: AcquireStore, item: WantedItem, *, now: int) -> int:
    """Re-queue the episodes a season row absorbed, before it closes ``abandoned``.

    A terminal verdict (a confirmed broken passkey on the search, a terminal
    grab) closes a season row ``abandoned`` rather than through the R6 fallback.
    Its absorbed episodes would then stay ``absorbed`` for good, under a season
    that will never bring them: they are re-minted as R6 does (review-930
    ruling). Called BEFORE the season row goes terminal, for R6's reason: a
    crash in the gap leaves the episodes queued under a row still open, which
    the next pass absorbs and re-mints again, rather than a terminal season
    whose episodes were never queued.

    Args:
        store: The acquire store.
        item: The season ``wanted`` row about to be abandoned.
        now: Unix epoch seconds, stamped on the re-enqueued rows.

    Returns:
        How many episode rows were created (0 for a non-season row).
    """
    if item.kind != "season" or item.id is None or item.season is None:
        return 0
    absorbed = sorted(
        {
            int(row.episode)
            for row in store.wanted.list_for_followed(item.followed_id, kind="episode")
            if row.status == "absorbed" and row.absorbed_by == item.id and row.episode is not None
        }
    )
    return _reenqueue_episodes(store, item, absorbed, now=now)


__all__ = ["SeasonFallback", "fall_back_to_episodes", "remint_absorbed_episodes"]
