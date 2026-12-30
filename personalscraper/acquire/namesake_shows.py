"""Whose a release is, when the followed show's title carries a year because other shows bear it too.

« Doctor Who (2005) » is searched without its year too, most names leaving it out (:func:`~personalscraper.acquire.
_query.search_spellings`): the answers may then be the show of 1963's, or that of 2023. The name tells by the year it
states. One that states none is nobody's for sure while another show of the title holds the season wanted: the engine
never takes it, and the search keeps it for a person to pick from, as it does a film's
(``RefusalCause.YEAR``). A show whose title carries no year asks nothing here.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from enum import Enum
from typing import TYPE_CHECKING

from personalscraper.acquire._filters import release_year
from personalscraper.acquire._query import show_year_of

if TYPE_CHECKING:
    from personalscraper.acquire.domain import WantedItem
    from personalscraper.api.tracker._base import TrackerResult

#: Reads the years of the other shows of the title that hold the season wanted, ``None`` for one the provider does not
#: date; ``None`` in place of the whole answer when the catalogue could not be read.
Namesakes = Callable[[], "tuple[int | None, ...] | None"]


class Whose(Enum):
    """Whose a release is."""

    OWN = "own"
    ANOTHER = "another"
    #: It states no year, and another show of the title holds the season.
    UNSAID = "unsaid"
    #: The catalogue could not be read: nothing is concluded.
    UNREAD = "unread"


class ShowJudge:
    """Tells the releases of one search of a show from those of its namesakes."""

    def __init__(self, item: WantedItem, titles: Sequence[str | None], namesakes: Namesakes | None) -> None:
        """Judge the releases found for *item*.

        Args:
            item: The wanted item.
            titles: The follow's known titles, empty entries ignored.
            namesakes: Reads the other shows of the title; asked only for a release that does not state the followed
                show's year. ``None`` to ask nothing: every release is then the show's.
        """
        self._year = show_year_of(titles) if item.kind in ("episode", "season") else None
        self._tmdb_id = item.media_ref.tmdb_id
        self._namesakes = namesakes

    def whose(self, result: TrackerResult) -> Whose:
        """Tell whose a release is.

        Args:
            result: The release, its title and its season already matched.

        Returns:
            ``OWN`` when it states the show's year, its tracker files it under the show's TMDB id, or no other show of
            the title holds the season; ``ANOTHER`` when it states the year of one that does.
        """
        if self._year is None or self._namesakes is None:
            return Whose.OWN
        stated = release_year(result.title)
        if stated == self._year or (self._tmdb_id is not None and result.tmdb_id == self._tmdb_id):
            return Whose.OWN
        others = self._namesakes()
        if others is None:
            return Whose.UNREAD
        if stated is None:
            return Whose.UNSAID if others else Whose.OWN
        # Another year than the show's is its season's (« Show.2017.S10 »), unless a namesake began that very year.
        return Whose.ANOTHER if stated in others else Whose.OWN

    def without_another_s(self, results: list[TrackerResult]) -> list[TrackerResult]:
        """Drop the releases that state a namesake's year.

        Args:
            results: The releases.

        Returns:
            The others, in order.
        """
        return [one for one in results if self.whose(one) is not Whose.ANOTHER]

    def own(self, results: list[TrackerResult]) -> list[TrackerResult]:
        """Keep the releases that are the show's for sure.

        Args:
            results: The releases.

        Returns:
            Those, in order.
        """
        return [one for one in results if self.whose(one) is Whose.OWN]

    def own_first(
        self, ranked: list[tuple[TrackerResult, int]]
    ) -> tuple[list[tuple[TrackerResult, int]], int, bool | None]:
        """Put the releases that are the show's for sure before the others, each group in its rank order.

        Args:
            ranked: The ranked ``(release, score)`` pairs.

        Returns:
            The pairs, how many are sure, and whether a namesake is why none is: ``None`` when none is because the
            catalogue could not be read.
        """
        whose = [self.whose(one) for one, _score in ranked]
        sure = [pair for pair, of in zip(ranked, whose, strict=True) if of is Whose.OWN]
        rest = [pair for pair, of in zip(ranked, whose, strict=True) if of is not Whose.OWN]
        namesake = None if not sure and Whose.UNREAD in whose else bool(rest) and not sure
        return [*sure, *rest], len(sure), namesake


def leaves_the_year_unsaid(release_name: str, titles: Sequence[str | None]) -> bool:
    """Whether a release of a show whose title carries its year states none: its name does not tell which show it is.

    Args:
        release_name: The release's name.
        titles: The show's titles.

    Returns:
        Whether it does; ``False`` for a show whose title carries no year, which has no namesake to be told from.
    """
    return show_year_of(titles) is not None and release_year(release_name) is None


__all__ = ["Namesakes", "ShowJudge", "Whose", "leaves_the_year_unsaid"]
