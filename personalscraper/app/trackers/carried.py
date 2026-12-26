"""The carried writes of the trackers' memory, for the reprise of v0's data.

An obligation is a debt towards a tracker: it is written with its floors and its dates, once per
(hash, tracker), never over one. A tracker the roster lists none of is refused. A cross-seed search
is a date alone: it makes no pair, and a tracker no longer known keeps its own. One-off: deleted
with the reprise.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Collection
from contextlib import closing
from dataclasses import replace
from typing import TYPE_CHECKING

from personalscraper.app.carried import invalid, require_text
from personalscraper.app.trackers.entry_tracker import TRACKER_BASE_URLS
from personalscraper.core.carried import CarriedAnswer

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.domain import SeedObligation

__all__ = ["carry_obligation", "carry_search"]


def carry_obligation(
    open_store: Callable[[], AcquireStore],
    configured: Collection[str],
    obligation: SeedObligation,
) -> CarriedAnswer:
    """Write an obligation as v0 held it.

    Args:
        open_store: Opens the acquire store for the call.
        configured: The configured trackers' names (``tracker.providers``).
        obligation: The obligation; its ``id`` is v0's and is not carried.

    Returns:
        ``carried``; ``already there``; ``differs`` when v1 holds the (hash, tracker) otherwise.

    Raises:
        AppBadRequest: ``request.invalid`` naming ``infoHash``, ``tracker`` or ``minimumRatio``.
    """
    require_text(obligation.info_hash, "infoHash")
    tracker = obligation.source_tracker
    if tracker not in configured or tracker not in TRACKER_BASE_URLS:
        raise invalid("tracker", "Unknown tracker.")
    if not math.isfinite(obligation.min_ratio):
        raise invalid("minimumRatio", "A ratio is a number.")
    asked = obligation.info_hash.lower()
    with closing(open_store()) as store, store.transaction():
        held = [
            record.obligation
            for record in store.seed.list_records()
            if record.obligation.info_hash.lower() == asked and record.obligation.source_tracker == tracker
        ]
        if held:
            same = any(_comparable(one) == _comparable(obligation) for one in held)
            return CarriedAnswer.ALREADY_THERE if same else CarriedAnswer.DIFFERS
        # Stored lower-case, as every v1 writer stores a hash (row 922): the readers fold the case, and a
        # row kept in v0's letter case would be one a byte-exact match misses.
        store.seed.add(replace(obligation, info_hash=asked))
    return CarriedAnswer.CARRIED


def carry_search(
    open_store: Callable[[], AcquireStore],
    source_hash: str,
    tracker: str,
    searched_at: float,
) -> CarriedAnswer:
    """Write a cross-seed search as v0 held it: its date, and nothing more.

    Args:
        open_store: Opens the acquire store for the call.
        source_hash: The origin's info-hash.
        tracker: The tracker searched, known to the code or not.
        searched_at: Unix epoch seconds of the search.

    Returns:
        ``carried``; ``already there``; ``differs`` when v1 searched the pair at another instant.

    Raises:
        AppBadRequest: ``request.invalid`` naming ``infoHash``, ``tracker`` or ``date``.
    """
    require_text(source_hash, "infoHash")
    require_text(tracker, "tracker")
    if not math.isfinite(searched_at) or searched_at <= 0:
        raise invalid("date", "Not a date.")
    with closing(open_store()) as store:
        return store.cross_seed.carry_search(source_hash, tracker, searched_at)


def _comparable(obligation: SeedObligation) -> SeedObligation:
    """An obligation as it is compared: without its row id and its hash's case.

    Args:
        obligation: One carried, or one stored.

    Returns:
        It, comparable with another.
    """
    return replace(obligation, id=None, info_hash=obligation.info_hash.lower())
