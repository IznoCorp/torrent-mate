"""What RWK would take: which releases it refuses, and in what order it takes the others.

Pure functions over one tracker's listing (``docs/features/rwk/DESIGN.md`` « What is taken »): nothing here
searches, reads the client or writes. A release is taken only when its tracker STATES it free; the size
bound and every other refusal come before the ordering.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from personalscraper.conf.models.rwk import RwkTracker
from personalscraper.core.title_search import folded
from personalscraper.sorter.cleaner import NameCleaner

if TYPE_CHECKING:
    from personalscraper.api.tracker._base import TrackerResult

_GIB: Final = 1024**3
_GB: Final = 1000**3
_MARKER: Final = re.compile(r"\s+S\d{2}(?:E\d{2,})?$")


@dataclass(frozen=True)
class Target:
    """What RWK looks for on one tracker.

    Attributes:
        max_seeders: A release with more seeders is left.
        max_bytes: A larger release is left: it would not end quickly.
        max_held: The most of its ratio torrents held at once, ``None`` for no such limit.
    """

    max_seeders: int
    max_bytes: int
    max_held: int | None = None


#: The design's table. draupnirr counts seed time at the full rate on ten torrents at most.
TARGETS: Final[dict[RwkTracker, Target]] = {
    RwkTracker.V3X: Target(max_seeders=3, max_bytes=2 * _GIB),
    RwkTracker.DRAUPNIRR: Target(max_seeders=3, max_bytes=8 * _GIB, max_held=10),
    RwkTracker.C411: Target(max_seeders=10, max_bytes=8 * _GIB),
}


def text_key(text: str) -> str:
    """Reduce a name to its letters and digits, without accents or case.

    Args:
        text: A title or a release's name.

    Returns:
        The key two spellings of it share.
    """
    return "".join(char for char in folded(text) if char.isalnum())


@dataclass(frozen=True)
class Titles:
    """The titles something already holds or wants.

    Attributes:
        ids: The TMDB ids.
        names: The titles' keys (:func:`text_key`), each with the years known for it; an empty set when none is.
    """

    ids: frozenset[int]
    names: dict[str, frozenset[int]]

    @classmethod
    def of(cls, entries: Iterable[tuple[int | None, str | None, int | None]]) -> Titles:
        """Gather titles.

        Args:
            entries: ``(tmdb_id, title, year)`` of each; any of them may be ``None``.

        Returns:
            The titles.
        """
        ids: set[int] = set()
        names: dict[str, set[int]] = {}
        for tmdb_id, title, year in entries:
            if tmdb_id is not None:
                ids.add(tmdb_id)
            key = text_key(title) if title else ""
            if key:
                years = names.setdefault(key, set())
                if year is not None:
                    years.add(year)
        return cls(ids=frozenset(ids), names={key: frozenset(years) for key, years in names.items()})

    def holds(self, result: TrackerResult) -> bool:
        """Say whether a release is of one of these titles, erring towards yes.

        Args:
            result: The release.

        Returns:
            Whether its TMDB id or its title is among them, the years not more than one apart when both are known.
        """
        if result.tmdb_id is not None and result.tmdb_id in self.ids:
            return True
        cleaner = NameCleaner()
        years = self.names.get(text_key(_MARKER.sub("", cleaner.clean(result.title))))
        if years is None:
            return False
        year = cleaner.extract_year(result.title)
        return year is None or not years or any(abs(year - known) <= 1 for known in years)


def refusal(
    result: TrackerResult,
    tracker: RwkTracker,
    *,
    library: Titles,
    followed: Titles,
    client_hashes: frozenset[str],
    client_names: frozenset[str],
) -> str | None:
    """Say why RWK never takes a release, if it does not.

    Args:
        result: The release, as the tracker listed it.
        tracker: Whose listing it is.
        library: What the library holds.
        followed: What a follow wants or holds.
        client_hashes: The info-hashes of every torrent of the client, lower-case.
        client_names: Their names' keys.

    Returns:
        The contract's ``RwkRefusal`` code, ``None`` when it may be taken.
    """
    target = TARGETS[tracker]
    size = int(result.size)
    if not result.freeleech_stated or result.download_factor is None:
        return "freeleech_unstated"
    if result.download_factor != 0:
        return "not_free"
    if result.seeders <= 0:
        return "no_seeder"
    if size <= 0:
        return "size_unknown"
    if size > target.max_bytes:
        return "too_large"
    if result.seeders > target.max_seeders:
        return "too_many_seeders"
    if followed.holds(result):
        return "followed"
    if library.holds(result):
        return "in_library"
    if (result.info_hash or "").lower() in client_hashes or text_key(result.title) in client_names:
        return "in_client"
    return None


@dataclass(frozen=True)
class Yield:
    """What a release is expected to earn.

    Attributes:
        points_per_day: The points the whole release earns a day, ``None`` when no rule says.
        points_per_gib_day: The same for each GiB of disk it takes.
        source: ``published`` (the tracker's rule), ``estimate`` or ``none``.
    """

    points_per_day: float | None
    points_per_gib_day: float | None
    source: str

    @property
    def ranked_by(self) -> str:
        """Say what orders the release.

        Returns:
            ``points`` when a figure exists, else ``seeders``.
        """
        return "seeders" if self.points_per_gib_day is None else "points"


def expected_yield(tracker: RwkTracker, size_bytes: int, seeders: int) -> Yield:
    """Work out the points a release earns a day once this account seeds it too.

    v3x publishes its rule. C411 publishes the shape of its weight alone: rarity and age are taken as
    nothing. draupnirr publishes none.

    Args:
        tracker: The tracker.
        size_bytes: The release's size, positive.
        seeders: Its seeders now.

    Returns:
        The yield.
    """
    gibibytes = size_bytes / _GIB
    if tracker is RwkTracker.V3X:
        hourly = min(15.0, 0.7 * max(math.log2(1 + gibibytes), 0.5) / (1 + math.log2(2 + seeders) / 2))
        daily, source = hourly * 24, "published"
    elif tracker is RwkTracker.C411:
        daily, source = _c411_weight(size_bytes / _GB) / 7, "estimate"
    else:
        return Yield(points_per_day=None, points_per_gib_day=None, source="none")
    return Yield(points_per_day=daily, points_per_gib_day=daily / gibibytes, source=source)


def _c411_weight(gigabytes: float) -> float:
    """Read C411's size weight: linear under 4 GB, then between its published points.

    Args:
        gigabytes: The size.

    Returns:
        The weight.
    """
    if gigabytes < 4:
        return gigabytes / 4
    points = ((4.0, 1.0), (25.0, 1.26), (60.0, 1.40), (200.0, 1.64))
    for (low, low_weight), (high, high_weight) in zip(points, points[1:], strict=False):
        if gigabytes <= high:
            return low_weight + (high_weight - low_weight) * (gigabytes - low) / (high - low)
    return points[-1][1]


def in_order(tracker: RwkTracker, results: Iterable[TrackerResult]) -> list[TrackerResult]:
    """Order one tracker's releases: the most points a day for one take first, then the fewest seeders.

    A tracker is allowed few takes a day, so what one take earns counts, not what a GiB of it does: the
    smallest releases earn the most per GiB and next to nothing each. What does not fit the room left is
    refused when its turn comes, and the next one is tried.

    Args:
        tracker: The tracker.
        results: Releases it may take.

    Returns:
        Them, first to take first; at the same points, or with no figure, fewest seeders then smallest first.
    """

    def key(result: TrackerResult) -> tuple[float, int, int]:
        """Rank one release.

        Args:
            result: The release.

        Returns:
            Its sort key.
        """
        points = expected_yield(tracker, int(result.size), result.seeders).points_per_day
        return (-(points or 0.0), result.seeders, int(result.size))

    return sorted(results, key=key)


def interleave[T](lists: Sequence[Sequence[T]]) -> list[T]:
    """Take one of each list in turn: the trackers' points do not compare.

    Args:
        lists: Each tracker's releases, in the trackers' order.

    Returns:
        All of them.
    """
    longest = max((len(items) for items in lists), default=0)
    return [items[index] for index in range(longest) for items in lists if index < len(items)]
