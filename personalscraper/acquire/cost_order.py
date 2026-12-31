"""The order of releases of ONE quality by what they cost in ratio (ratio module, form B, second half).

The one derivation of it: the search, the grab, the picker's words and the replay of past picks all read it. Under
``acquire.prefer_low_ratio_cost``, off by default, among releases of the same quality for the profile: freeleech first
(the operator's ruling of 2026-12-25), then the lightest (his of 2026-12-30, the later one). The tracker's comfort
decides only between releases of one weight, and between copies of one release.

``rank_candidates`` takes the cheaper copy of each release and marks its quality; :func:`order_by_cost` orders the
releases, LAST, after every filter and reordering of a pick, and says why the first one is first.

COST NEVER BEATS QUALITY. The ranking says which qualities go before which, and they keep their places: only the
releases of one quality change places among themselves.

WHAT IS NOT READ MOVES NOTHING. A release whose cost is unknown is never free. A tracker's comfort moves releases
only when every one of those it would order has its cost and its tracker's standing read; otherwise they keep the
ranking's order. Nothing here refuses a release.
"""

from __future__ import annotations

from collections.abc import Callable, Hashable, Sequence
from dataclasses import replace
from typing import Final, Literal

from personalscraper.acquire.ratio_cost import RatioCost
from personalscraper.api.tracker._base import TrackerResult

__all__ = ["CostReason", "cheapest_first", "order_by_cost"]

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


def _by_comfort(releases: list[TrackerResult], standing_of: Callable[[str], str | None]) -> list[TrackerResult]:
    """Order releases by their tracker's comfort, then their weight; as they stand when one is not read."""
    comforts = {one.provider: _comfort(one, standing_of) for one in releases}
    if any(_counted(one) is None or comforts[one.provider] is None for one in releases):
        return releases
    return sorted(releases, key=lambda one: (comforts[one.provider], _weight(one)))


def cheapest_first(
    releases: Sequence[TrackerResult],
    *,
    quality_of: Callable[[TrackerResult], Hashable],
    standing_of: Callable[[str], str | None],
    copies: bool = False,
) -> list[TrackerResult]:
    """Put the releases of each quality in the order of what they cost, the qualities staying where they are.

    The free ones go first, the lightest first. The counted ones follow, the lightest first, those of one weight by
    their tracker's comfort.

    Args:
        releases: The releases, the ranking's first first.
        quality_of: Names a release's quality for the profile: two that share it may change places.
        standing_of: Tracker name to its ratio standing, ``None`` when not read.
        copies: Whether they are the copies of ONE release: the counted ones then go by comfort before weight,
            their weights being one but for a tracker's rounding.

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
        if copies:
            counted = _by_comfort(counted, standing_of)
        else:
            weights: dict[tuple[bool, int], list[TrackerResult]] = {}
            for one in sorted(counted, key=_weight):
                weights.setdefault(_weight(one), []).append(one)
            counted = [one for equal in weights.values() for one in _by_comfort(equal, standing_of)]
        for place, release in zip(slots, [*free, *counted], strict=True):
            ordered[place] = release
    return ordered


def _reason(was: TrackerResult, now: TrackerResult, standing_of: Callable[[str], str | None]) -> CostReason | None:
    """Say why cost put *now* first where the ranking alone put *was*; ``None`` when cost did not decide it."""
    if (was.provider, was.tracker_id, was.title) == (now.provider, now.tracker_id, now.title):
        return None
    if _counted(now) == 0:
        return None if _counted(was) == 0 else "freeleech"
    mine, theirs = _comfort(now, standing_of), _comfort(was, standing_of)
    return "tracker" if mine is not None and theirs is not None and mine < theirs else None


def order_by_cost(
    ranked: list[tuple[TrackerResult, int]],
    sure: int,
    *,
    standing_of: Callable[[str], str | None] | None,
) -> list[tuple[TrackerResult, int]]:
    """Order a pick's releases by their cost, and mark why the first one is first: the LAST step of a pick.

    Args:
        ranked: The ``(release, score)`` pairs as every filter and reordering left them.
        sure: How many of the first ones a later step may not put another behind (the releases that say which film
            or show they are); each side of that line is ordered within itself.
        standing_of: Tracker name to its ratio standing; ``None`` reads none.

    Returns:
        The same pairs, reordered, the first release carrying ``first_for_cost`` when cost decided it; unchanged
        for a pick made with the setting off (no release carries a ``cost_quality``).
    """
    if not ranked or ranked[0][0].cost_quality is None:
        return ranked
    read: Callable[[str], str | None] = standing_of or (lambda _tracker: None)
    cut = sure if 0 < sure < len(ranked) else len(ranked)
    scores = {id(one): score for one, score in ranked}
    ordered = [
        one
        for part in (ranked[:cut], ranked[cut:])
        for one in cheapest_first([one for one, _score in part], quality_of=lambda r: r.cost_quality, standing_of=read)
    ]
    was = ranked[0][0].instead_of or ranked[0][0]
    why = _reason(was, ordered[0], read)
    pairs = [(one, scores[id(one)]) for one in ordered]
    if why is not None:
        pairs[0] = (replace(ordered[0], first_for_cost=why), pairs[0][1])
    return pairs
