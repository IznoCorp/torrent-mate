"""How long the episodes of a season last: what tells a fake episode, or a fake season pack, by its weight.

The lightest release of a quality is taken first, and the lightest of all is often a fake or a sample. A film's is told
by the film's length (``film_length.py``). An episode's is told by its own length, and a pack's by the lengths of the
episodes it holds: a sketch of three minutes, a cartoon of seven and a film-long finale are each judged by theirs.

The provider whose numbering the show is followed in is asked, only when a release is light enough to be doubted: each
episode's minutes, and the show's own figure for an episode that has none.
"""

from __future__ import annotations

import re
import threading
from collections import OrderedDict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date
from typing import TYPE_CHECKING, Final, cast

from personalscraper.acquire._catalogue_titles import CACHE_ENTRIES, CACHE_SECONDS, ProviderLookup, monotonic
from personalscraper.api.metadata.title_mode import TitleMode, title_mode
from personalscraper.core._contracts import ApiError
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from collections.abc import Callable

    from personalscraper.api.metadata.tmdb import TMDBClient
    from personalscraper.api.metadata.tvdb import TVDBClient
    from personalscraper.core.identity import MediaRef

log = get_logger(__name__)

#: An episode's length past which a release is not doubted, so that its catalogue is not read: one episode in five
#: hundred of a library of 10 919 lasts longer (read 2026-12-30), and four in ten weigh little enough to be read for.
LONGEST_EPISODE_MINUTES: Final = 90

#: The episodes counted in a whole season's pack when nothing says how many are out: its catalogue is then read.
_MANY_EPISODES: Final = 100

#: The episodes a name states, the first and those written after it: ``S01E05E06``, ``S01E05-E06``, ``S01E01-10``.
#: Never the number a title or a resolution begins with (``S01E05.6.Feet``, ``S01E05-1080p``).
_EPISODES_RE: Final = re.compile(
    r"(?<![a-z0-9])s\d{1,3}[-._ ]?e(?P<first>\d{1,4})(?P<rest>(?:[-._ ]{0,3}e\d{1,4}(?![0-9])|-\d{1,3}(?![0-9a-z]))*)",
    re.IGNORECASE,
)


def episodes_stated(release_name: str) -> tuple[int, ...]:
    """Read the episodes a release's name says it holds.

    Args:
        release_name: The release's name.

    Returns:
        Their numbers; empty for a name that states none, a whole season's.
    """
    found = _EPISODES_RE.search(release_name)
    if found is None:
        return ()
    first, rest = int(found["first"]), [int(one) for one in re.findall(r"\d+", found["rest"])]
    if len(rest) == 1 and "-" in found["rest"] and rest[0] > first:
        return tuple(range(first, rest[0] + 1))
    return tuple(dict.fromkeys((first, *rest)))


def longest_held(release_name: str, aired_count: int | None) -> int:
    """Say how long what a release holds may last at the most, before its catalogue is read.

    Args:
        release_name: The release's name.
        aired_count: How many episodes of the season are out; ``None`` when unknown.

    Returns:
        The minutes.
    """
    return LONGEST_EPISODE_MINUTES * (len(episodes_stated(release_name)) or aired_count or _MANY_EPISODES)


@dataclass(frozen=True)
class SeasonLength:
    """How long the episodes of one season last.

    Attributes:
        own: The show's own minutes an episode; 0 when its provider gives none.
        episodes: The minutes of each episode the provider lists, 0 for one it gives none of.
        aired: Those of them out by the day of the read, or every one when none is dated: what a whole season's pack
            holds.
    """

    own: int = 0
    episodes: Mapping[int, int] = field(default_factory=dict)
    aired: tuple[int, ...] = ()

    def minutes_of(self, stated: Iterable[int]) -> int:
        """Add up the minutes a release holds.

        An episode of no known length adds nothing: the sum is then under the real one, and a real release passes.

        Args:
            stated: The episodes its name states; none for a whole season.

        Returns:
            The minutes; 0 when nothing tells them, which judges nothing.
        """
        return sum(self.episodes.get(number, 0) or self.own for number in tuple(stated) or self.aired)


class ProviderShowLength:
    """Answers « how long do this season's episodes last » from the show's provider, each answer kept a day."""

    def __init__(self, providers: ProviderLookup, *, clock: Callable[[], float] = monotonic) -> None:
        """Read through *providers*.

        Args:
            providers: The process's metadata registry.
            clock: A monotonic clock, for the answers' ages.
        """
        self._providers = providers
        self._clock = clock
        self._lock = threading.Lock()
        self._read: OrderedDict[tuple[MediaRef, int], tuple[float, SeasonLength]] = OrderedDict()

    def __call__(self, media_ref: MediaRef, season: int) -> SeasonLength | None:
        """Read a season's lengths.

        Args:
            media_ref: The show's provider ids.
            season: The season, in the numbering the show is followed in.

        Returns:
            Them, empty when the provider gives none or the show holds no id it answers: nothing is judged by it.
            ``None`` when the provider could not be read.
        """
        key, now = (media_ref, season), self._clock()
        with self._lock:
            held = self._read.get(key)
        if held is not None and now - held[0] < CACHE_SECONDS:
            return held[1]
        try:
            length = self._ask(media_ref, season)
        except Exception as exc:  # noqa: BLE001 — any failure is « not read », never « no length »
            log.warning("acquire.show_length.unread", season=season, error=str(exc))
            return None
        with self._lock:
            self._read[key] = (now, length)
            self._read.move_to_end(key)
            while len(self._read) > CACHE_ENTRIES:
                self._read.popitem(last=False)
        return length

    def _ask(self, media_ref: MediaRef, season: int) -> SeasonLength:
        """Ask the show's provider: TVDB's for a show followed by its TVDB id, else TMDB, which numbers otherwise.

        A show or a season it does not hold has no length: that is an answer, not an outage.

        Args:
            media_ref: The show's provider ids.
            season: The season.

        Returns:
            The lengths it gives. The show's own figure is read only when an episode has none.

        Raises:
            Exception: The provider's own, when it could not be read.
        """
        name, show_id = ("tvdb", media_ref.tvdb_id) if media_ref.tvdb_id is not None else ("tmdb", media_ref.tmdb_id)
        if show_id is None:
            return SeasonLength()
        provider = cast("TVDBClient | TMDBClient", self._providers.get(name))
        listed = _held(lambda: provider.get_episodes(show_id, season)) or []
        minutes = {one.episode_number: one.runtime_minutes or 0 for one in listed}
        own = 0
        if not all(minutes.values()) or not minutes:
            # The length is read, never the title: one the provider serves corrupted stops nothing.
            with title_mode(TitleMode.AS_SERVED):
                show = _held(lambda: provider.get_tv(show_id))
            own = 0 if show is None else show.runtime_minutes or 0
        today = date.today().isoformat()  # ISO dates order as text
        out = [one.episode_number for one in listed if one.air_date and one.air_date[:10] <= today]
        dated = any(one.air_date for one in listed)
        return SeasonLength(own=own, episodes=minutes, aired=tuple(out if dated else minutes))


def _held[T](ask: Callable[[], T]) -> T | None:
    """Ask a provider for what it may not hold.

    Args:
        ask: The question.

    Returns:
        Its answer; ``None`` when it answers that it holds no such thing.

    Raises:
        ApiError: Any other failure.
    """
    try:
        return ask()
    except ApiError as exc:
        if exc.http_status != 404:
            raise
        return None


__all__ = ["LONGEST_EPISODE_MINUTES", "ProviderShowLength", "SeasonLength", "episodes_stated", "longest_held"]
