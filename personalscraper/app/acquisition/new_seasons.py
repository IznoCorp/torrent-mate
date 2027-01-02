"""The shows of the library a season newer than the last one held is worth proposing of (the operator, 2027-01-02).

A SHOW THAT LACKS EPISODES NEVER ASKS BECAUSE OF THEM: a hole, an older season, the end of the last one, two episodes in
one file, all stand at or before the last season held. Only a season AFTER it is new.

:func:`season_to_propose` says which season, and :meth:`NewSeason.out_lately` whether everybody is told of it: one out
for longer is proposed only to who watches the show. One announced is proposed a month before it starts, not sooner.
Their five constants are the only settings.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Collection, Iterable
from contextlib import AbstractContextManager, closing
from dataclasses import dataclass
from datetime import date, timedelta
from typing import TYPE_CHECKING, Final, Protocol

from personalscraper.app.library.poster import poster_of_medium
from personalscraper.indexer.library_view import IndexUnavailable
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.core.identity import ItemId
    from personalscraper.indexer.episode_files import EpisodeFile
    from personalscraper.indexer.library_view import IndexItem

__all__ = ["NewSeason", "NewSeasons", "season_to_propose"]

log = get_logger("app.acquisition.new_seasons")

#: For how long a season out is still new to who watches the show.
NEW_FOR: Final = timedelta(days=365)

#: For how long it is to everybody.
LATELY: Final = timedelta(days=92)

#: How long before its first episode an announced season is proposed (the operator, 2027-01-02: « 1 mois avant »).
AHEAD: Final = timedelta(days=30)

#: The share of the last season held that says the show is kept up, not merely tried: one or two episodes apart, which
#: a file holding two of them explains.
KEPT_UP: Final = 0.8

#: The share of the seasons up to the last one held that says so too.
SEASONS_KEPT: Final = 0.5

#: How long one reading of the library is served again, in seconds.
_KEPT_S: Final = 300.0


@dataclass(frozen=True)
class NewSeason:
    """A show of the library and the season to propose of it.

    Attributes:
        provider: The provider that announced it.
        provider_id: The show's id there.
        title: The library's title.
        year: The library's year.
        poster: The library's poster.
        season: The first season after the last one held.
        airs_on: When it starts, or started.
        known_as: Every provider id of the show.
    """

    provider: str
    provider_id: str
    title: str
    year: int | None
    poster: str | None
    season: int
    airs_on: date
    known_as: tuple[tuple[str, str], ...]

    def out_lately(self, today: date) -> bool:
        """Whether everybody is told of it, the watching aside.

        Args:
            today: The reference date.

        Returns:
            True for a season about to start, or started within :data:`LATELY`.
        """
        return self.airs_on >= today - LATELY


def season_to_propose(
    held: Collection[tuple[int, int]], listed: Iterable[tuple[int, int, date | None]], today: date
) -> tuple[int, date] | None:
    """Say which season of a held show is worth proposing.

    Args:
        held: The episodes the library holds, ``(season, episode)``.
        listed: The episodes its provider lists, ``(season, episode, air date)``.
        today: The reference date.

    Returns:
        The first season after the last one held, and its first day; ``None`` when no later season starts within
        :data:`AHEAD` or is out lately, or when the show is not kept up.
    """
    kept = {(season, episode) for season, episode in held if season > 0}
    if not kept:
        return None
    last = max(season for season, _ in kept)
    dated = [(season, episode, day) for season, episode, day in listed if season > 0 and day is not None]
    starts: dict[int, date] = {}
    for season, _, day in dated:
        if season > last:
            starts[season] = min(day, starts.get(season, day))
    # One too far ahead does not count, nor does it bring back an older one that nobody took.
    starts = {season: day for season, day in starts.items() if day <= today + AHEAD}
    if not starts or max(starts.values()) < today - NEW_FOR:
        return None
    aired = {(season, episode) for season, episode, day in dated if season <= last and day <= today}
    of_last = {one for one in aired if one[0] == last}
    seasons = {season for season, _ in aired}
    if len(of_last & kept) < KEPT_UP * len(of_last):
        return None
    if len({season for season, _ in kept} & seasons) < SEASONS_KEPT * len(seasons):
        return None
    first = min(starts)
    return first, starts[first]


class _Reader(Protocol):
    """What is read of the library index."""

    def live_items(self, kind: str | None = None) -> list[IndexItem]:
        """Read every live, identified row of a kind."""
        ...

    def episode_files(self) -> list[EpisodeFile]:
        """Read every live episode video."""
        ...


class NewSeasons:
    """Reads the shows of the library with a season to propose."""

    def __init__(
        self,
        *,
        open_index: Callable[[], AbstractContextManager[_Reader]],
        open_store: Callable[[], AcquireStore],
        clock: Callable[[], float] = time.time,
    ) -> None:
        """Hold where the facts are read; nothing is opened yet.

        Args:
            open_index: Opens the library index for one call; raises ``IndexUnavailable`` when it cannot be read.
            open_store: Opens the acquire store for one call, closed after it: the aired catalogue.
            clock: The epoch clock.
        """
        self._open_index = open_index
        self._open_store = open_store
        self._clock = clock
        self._read: tuple[float, tuple[NewSeason, ...]] | None = None

    def read(self) -> tuple[NewSeason, ...]:
        """List them, the latest season first; served again for five minutes.

        Returns:
            The shows; empty when the library cannot be read.
        """
        now = self._clock()
        if self._read is not None and 0 <= now - self._read[0] < _KEPT_S:
            return self._read[1]
        try:
            found = self._find(date.fromtimestamp(now))
        except IndexUnavailable:
            log.warning("app.acquisition.new_seasons.index_unavailable")
            return ()
        self._read = (now, found)
        return found

    def _find(self, today: date) -> tuple[NewSeason, ...]:
        """Read the library and the catalogue.

        Args:
            today: The reference date.

        Returns:
            The shows, the latest season first.
        """
        with self._open_index() as index:
            shows = index.live_items("show")
            held: dict[ItemId, set[tuple[int, int]]] = {}
            for file in index.episode_files():
                held.setdefault(file.item_id, set()).update((file.season, number) for number in file.numbers)
        found: dict[tuple[str, str], NewSeason] = {}
        with closing(self._open_store()) as store:
            # ONE SHOW IN TWO FOLDERS IS ONE SHOW: what each holds counts.
            by_key: dict[tuple[str, str], list[IndexItem]] = {}
            for show in shows:
                key = next(((one, str(show.ids[one])) for one in ("tvdb", "tmdb") if one in show.ids), None)
                if key is not None:
                    by_key.setdefault(key, []).append(show)
            for (provider, provider_id), rows in by_key.items():
                listed = store.catalogue.episodes(provider, provider_id) or []
                season = season_to_propose(
                    {one for row in rows for one in held.get(row.item_id, ())},
                    ((one.season, one.episode, one.air_date) for one in listed),
                    today,
                )
                if season is None:
                    continue
                row = rows[0]
                found[(provider, provider_id)] = NewSeason(
                    provider=provider,
                    provider_id=provider_id,
                    title=row.title,
                    year=row.year,
                    poster=poster_of_medium("show", row.ids, row.has_local_poster, row.poster_url),
                    season=season[0],
                    airs_on=season[1],
                    known_as=tuple((name, str(value)) for name, value in row.ids.items()),
                )
        return tuple(sorted(found.values(), key=lambda one: (one.airs_on, one.title), reverse=True))
