"""The season's exclusivity: while a season wanted is open, no episode of it goes on its own (SR3).

The one owner of that rule (K3 DESIGN § 2.8). Three doors read it: detect does not enqueue an
episode of a covered season, the search pass absorbs a ``pending`` episode row of one instead of
searching it, and the grab pass absorbs an ``available`` one instead of grabbing it.

The rule composes with the other season guards rather than overriding them: the R6 fallback
(#542) re-enqueues episodes only after it moved the season row to ``fallback_episodes``, out of
the open set, so a fallen-back season covers nothing; the R2/D1 conversion creates the covering
row and absorbs in the same call.

Import direction: ``acquire/`` only.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from personalscraper.acquire.domain import HOLD_REASONS, OPEN_WANTED_STATUSES
from personalscraper.acquire.events import SeasonAbsorbedEpisodes
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable

    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.domain import WantedItem
    from personalscraper.core.event_bus import EventBus

log = get_logger("acquire.season")

__all__ = ["SeasonRecovery", "covers_its_episodes", "without_covered"]


def covers_its_episodes(row: WantedItem) -> bool:
    """Tell whether a season row stands for its season's episodes: while it is open, and no longer.

    A season fallen back to its episodes handed the request to them, whatever torrent it still holds.

    Args:
        row: A wanted row, of any kind.

    Returns:
        ``True`` for a season row whose status is in :data:`OPEN_WANTED_STATUSES`.
    """
    return row.kind == "season" and row.status in OPEN_WANTED_STATUSES


def without_covered(items: Iterable[WantedItem], held_for_a_person: Collection[int]) -> list[WantedItem]:
    """Leave out the episodes an open season row of the same follow asks for already.

    The passes absorb such an episode when they reach it; until then a list and a count would say the season's
    ask and its episodes' both. An episode holding a torrent is on its way by itself, and one held for a
    person's choice waits on them: both stay.

    Args:
        items: Wanted rows, of any follow; a season row that is open no more covers nothing.
        held_for_a_person: The rows whose last grab attempt waits on a person (``HOLD_REASONS``).

    Returns:
        The others, in their order.
    """
    rows = list(items)
    covered = {(one.followed_id, one.season) for one in rows if covers_its_episodes(one)}
    return [
        one
        for one in rows
        if one.kind != "episode"
        or one.grabbed_hash is not None
        or one.id in held_for_a_person
        or (one.followed_id, one.season) not in covered
    ]


class SeasonRecovery:
    """Answer whether a follow's season is under recovery, and absorb an episode it covers."""

    def __init__(self, store: AcquireStore) -> None:
        """Keep the store the cover is read from.

        Args:
            store: The acquire store.
        """
        self._store = store

    def covering(self, followed_id: int, season: int | None) -> WantedItem | None:
        """Return the open season wanted covering this follow's season, if any.

        The follow's season rows are read whole (a handful per follow) and the open one picked
        here, by the one rule :func:`covers_its_episodes`.

        Args:
            followed_id: The follow the episode belongs to.
            season: The episode's season number, or ``None``.

        Returns:
            The oldest open season row of that follow and season, or ``None``.
        """
        if season is None:
            return None
        for row in self._store.wanted.list_for_followed(followed_id, kind="season"):
            if row.season == season and covers_its_episodes(row):
                return row
        return None

    def overlapping(self, wanted_id: int) -> tuple[int, ...]:
        """The other rows whose release would bring what this one's would: a season's episodes, an episode's season.

        Args:
            wanted_id: The row.

        Returns:
            Their ids, whatever their status; none for a film.
        """
        item = self._store.wanted.get(wanted_id)
        if item is None or item.season is None:
            return ()
        rows = self._store.wanted.list_for_followed(
            item.followed_id, kind="episode" if item.kind == "season" else "season"
        )
        return tuple(row.id for row in rows if row.id is not None and row.season == item.season)

    def absorb_if_covered(self, item: WantedItem, *, event_bus: EventBus, door: str) -> bool:
        """Absorb an episode row into the open season wanted covering it, if one does.

        The search and grab passes' door: a covered episode is absorbed instead of being
        searched or grabbed. A covered row already holding a torrent (``grabbed_hash`` set — the
        D2 crash window) is never absorbed: it only receives the season pointer (SR2) and goes on
        through the pass's own gates, which leave it to the reconciliation.

        Args:
            item: The queued row (``item.id`` non-None). Only an ``episode`` row can be covered.
            event_bus: The bus :class:`SeasonAbsorbedEpisodes` fires on.
            door: The pass that asks (``"search"`` or ``"grab"``), logged.

        Returns:
            ``True`` when this call moved the row to ``absorbed`` — the caller must then neither
            search nor grab it. ``False`` otherwise, including a covered row the guarded UPDATE
            could not move (logged): the caller's own claim then decides.
        """
        if item.kind != "episode" or item.id is None or item.season is None:
            return False
        cover = self.covering(item.followed_id, item.season)
        if cover is None or cover.id is None:
            return False
        moved = self._store.wanted.absorb_episodes(cover.id, (item.id,))
        if not moved:
            if item.id in self._store.wanted.ids_with_grab_reason(HOLD_REASONS):
                # Held for a person's pick, so the store leaves it live on purpose: not a miss, said at debug.
                log.debug(
                    "acquire.season.held_left_live",
                    door=door,
                    wanted_id=item.id,
                    season=item.season,
                    season_wanted_id=cover.id,
                )
            elif item.grabbed_hash is not None:
                # The store pointed it instead: a row holding a torrent is reconciled, never absorbed.
                log.info(
                    "acquire.season.pointed_on_pass",
                    door=door,
                    wanted_id=item.id,
                    season=item.season,
                    season_wanted_id=cover.id,
                )
            else:
                log.warning(
                    "acquire.season.absorb_missed",
                    door=door,
                    wanted_id=item.id,
                    status=item.status,
                    season=item.season,
                    season_wanted_id=cover.id,
                )
            return False
        event_bus.emit(
            SeasonAbsorbedEpisodes(
                season_wanted_id=cover.id,
                media_ref=item.media_ref,
                season=item.season,
                absorbed_ids=(item.id,),
            ),
        )
        log.info(
            "acquire.season.absorbed_on_pass",
            door=door,
            wanted_id=item.id,
            season=item.season,
            season_wanted_id=cover.id,
        )
        return True
