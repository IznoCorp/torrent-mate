"""The carried write of a seed obligation, for the reprise of v0's data.

An obligation is a debt towards a tracker: it is written with its floors and its dates, once per
(hash, tracker), never over one. A tracker the roster lists none of is refused. One-off: deleted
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

__all__ = ["carry_obligation"]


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
        store.seed.add(obligation)
    return CarriedAnswer.CARRIED


def _comparable(obligation: SeedObligation) -> SeedObligation:
    """An obligation as it is compared: without its row id, its absence mark and its hash's case.

    Args:
        obligation: One carried, or one stored.

    Returns:
        It, comparable with another.
    """
    return replace(obligation, id=None, absent_since=None, info_hash=obligation.info_hash.lower())
