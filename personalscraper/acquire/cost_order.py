"""The order of releases of ONE quality by what they cost in ratio (ratio module, form B, second half).

The one derivation of it: the pick (``rank_candidates``), the picker's words and the replay of past picks all read
it. Under ``acquire.prefer_low_ratio_cost``, off by default, among releases of the same quality for the profile:
freeleech first, then the most comfortable tracker, then the smallest release (the operator's ruling of 2026-12-25).

COST NEVER BEATS QUALITY. The ranking says which qualities go before which, and they keep their places: only the
releases of one quality change places among themselves.

WHAT IS NOT READ MOVES NOTHING. A release whose cost is unknown is never free. The counted releases of a quality
change places only when every one's cost and every one's tracker standing are read; otherwise they keep the
ranking's order, behind the free ones. Nothing here refuses a release.
"""

from __future__ import annotations

from collections.abc import Callable, Hashable, Sequence
from typing import Final, Literal

from personalscraper.acquire.ratio_cost import RatioCost
from personalscraper.api.tracker._base import TrackerResult

__all__ = ["CostReason", "cheapest_first", "cost_reason"]

#: Why cost put a release first: it is free, or its tracker's account stands better. The lightest release going first
#: is the ranking's own doing, never a reason of cost.
CostReason = Literal["freeleech", "tracker"]

#: The standings of ``acquire.standing``, the most comfortable first.
_COMFORT: Final = {"comfortable": 0, "under_target": 1, "under_floor": 2}


def _counted(release: TrackerResult) -> int | None:
    """The bytes a release's tracker would count; ``None`` when unknown."""
    return RatioCost(release.size.bytes, release.download_factor).cost_bytes


def _weight(release: TrackerResult) -> tuple[bool, int]:
    """Order releases by their weight; a size the tracker does not state is never a light one."""
    return release.size.bytes <= 0, release.size.bytes


def _comfort(release: TrackerResult, standing_of: Callable[[str], str | None]) -> int | None:
    """Place a release's tracker by its ratio standing, 0 the most comfortable; ``None`` when not read."""
    standing = standing_of(release.provider)
    return None if standing is None else _COMFORT.get(standing)


def cheapest_first(
    releases: Sequence[TrackerResult],
    *,
    quality_of: Callable[[TrackerResult], Hashable],
    standing_of: Callable[[str], str | None],
) -> list[TrackerResult]:
    """Put the releases of each quality in the order of what they cost, the qualities staying where they are.

    Args:
        releases: The releases, the ranking's first first.
        quality_of: Names a release's quality for the profile: two that share it may change places.
        standing_of: Tracker name to its ratio standing, ``None`` when not read.

    Returns:
        The same releases, reordered.
    """
    places: dict[Hashable, list[int]] = {}
    for place, release in enumerate(releases):
        places.setdefault(quality_of(release), []).append(place)
    ordered = list(releases)
    for slots in places.values():
        members = [releases[place] for place in slots]
        free = sorted((one for one in members if _counted(one) == 0), key=_weight)
        counted = [one for one in members if _counted(one) != 0]
        comforts = {one.provider: _comfort(one, standing_of) for one in counted}
        if all(_counted(one) is not None and comforts[one.provider] is not None for one in counted):
            counted.sort(key=lambda one: (comforts[one.provider], _weight(one)))
        for place, release in zip(slots, [*free, *counted], strict=True):
            ordered[place] = release
    return ordered


def cost_reason(
    was: TrackerResult, now: TrackerResult, *, standing_of: Callable[[str], str | None]
) -> CostReason | None:
    """Say why cost put *now* first where the ranking alone put *was*.

    Args:
        was: The release the ranking puts first, its freeleech points left out.
        now: The release put first with cost counted, of the same quality.
        standing_of: Tracker name to its ratio standing.

    Returns:
        The reason; ``None`` when cost did not decide it.
    """
    if (was.provider, was.tracker_id, was.title) == (now.provider, now.tracker_id, now.title):
        return None
    if _counted(now) == 0:
        return None if _counted(was) == 0 else "freeleech"
    mine, theirs = _comfort(now, standing_of), _comfort(was, standing_of)
    return "tracker" if mine is not None and theirs is not None and mine < theirs else None
