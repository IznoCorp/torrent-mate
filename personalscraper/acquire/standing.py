"""The ratio standing: where a tracker's ratio stands against its own economy (K3 DESIGN § 2.10).

One derivation, read by the grab orchestrator (it fills ``TrackerResult.tracker_ratio_state``
before ``dedup()`` and ``rank()``) and by the ranking preview, so the preview can never show a state
the engine would not score. The standing is derived from facts the engine already holds — the observed
ratio in ``ratio_state`` and the tracker's ``economy`` block — never fetched and never computed here.

``ratio_state`` is written by the account-statistics poll (``app/trackers/stats_poll.py``), for the
trackers whose client publishes a finite ratio; every other tracker's standing reads ``None``. A
score moves only when the operator names ``tracker_ratio_state`` in a ranking criterion; no default
criterion ships.

Import direction: ``acquire/`` imports ``conf/`` downward only.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from personalscraper.acquire._ports import RatioSubStore
    from personalscraper.conf.models.api_config import TrackerEconomyConfig, TrackerProviderConfig

__all__ = ["RatioStanding", "TrackerRatioState", "seed_time_resolver", "tracker_economies"]

#: The members of a tracker's standing — the contract's ``trackerRatioState`` enum, minus its null.
TrackerRatioState = Literal["under_floor", "under_target", "comfortable"]


def tracker_economies(providers: Mapping[str, TrackerProviderConfig]) -> dict[str, TrackerEconomyConfig]:
    """Collect the ``economy`` blocks of the configured trackers.

    The ONE derivation of the tracker → economy map the delete authority, the grab's standing
    resolver and the ``grab --dry-run`` preview all read, so none can see a tracker the others
    do not.

    Args:
        providers: The configured trackers by name (``config.tracker.providers``).

    Returns:
        Tracker name → its economy, for the trackers that declare one; a tracker with no
        ``economy`` block is absent.
    """
    return {name: provider.economy for name, provider in providers.items() if provider.economy is not None}


def seed_time_resolver(economies: Mapping[str, TrackerEconomyConfig]) -> Callable[[str], int | None]:
    """Read the seeding time each tracker's written rule asks for a torrent taken from it.

    Args:
        economies: Tracker name → its economy (:func:`tracker_economies`).

    Returns:
        Tracker name → its ``min_seed_time`` in seconds; ``None`` for a tracker whose rule is not written.
    """
    return lambda tracker: economies[tracker].min_seed_time if tracker in economies else None


class RatioStanding:
    """A tracker's ratio read against that tracker's own economy.

    Holds the ``ratio_state`` reader and the economy map and answers per tracker; the pure
    rule itself is :meth:`classify`.
    """

    def __init__(self, ratio: RatioSubStore, economy: Mapping[str, TrackerEconomyConfig]) -> None:
        """Hold the two sources of a standing.

        Args:
            ratio: The ``ratio_state`` reader (``store.ratio``); read on every :meth:`of`, so a
                ratio written after construction is seen by the next call.
            economy: Tracker name → its ``economy`` block, for the trackers that declare one.
        """
        self._ratio = ratio
        self._economy = economy

    @staticmethod
    def classify(observed: float | None, economy: TrackerEconomyConfig | None) -> TrackerRatioState | None:
        """Classify an observed ratio against an economy.

        Args:
            observed: The last observed ratio, or ``None`` when none was ever recorded. NaN is no
                observation (it compares false to every threshold); ``inf`` — an account that never
                downloaded — is a ratio like any other.
            economy: The tracker's economy block, or ``None`` when it declares none.

        Returns:
            ``"under_floor"`` below the account's floor ``account_min_ratio``; ``"under_target"``
            from it up to below ``target_ratio``; ``"comfortable"`` from ``target_ratio`` up; ``None``
            when there is no economy (no policy) or no observed ratio (no fact). With no
            ``account_min_ratio`` written there is no floor to be under: below ``target_ratio`` reads
            ``"under_target"``. ``min_ratio`` is never read here: it is each obligation's per-torrent
            floor, not the account's (rows 826, 832).
        """
        if economy is None or observed is None or math.isnan(observed):
            return None
        if economy.account_min_ratio is not None and observed < economy.account_min_ratio:
            return "under_floor"
        if observed < economy.target_ratio:
            return "under_target"
        return "comfortable"

    def of(self, tracker: str) -> TrackerRatioState | None:
        """Say where a tracker's ratio stands now.

        Args:
            tracker: The tracker's name, as ``ratio_state`` and the economy map key it.

        Returns:
            The standing, or ``None`` when the tracker declares no economy or has no recorded ratio.
        """
        economy = self._economy.get(tracker)
        if economy is None:
            # No policy: skip the store read, a ratio alone says nothing without a floor.
            return None
        state = self._ratio.get(tracker)
        return self.classify(state.observed_ratio if state is not None else None, economy)
