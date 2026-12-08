"""The one quota and the one delay every cross-seed search takes its turn on (K6 DESIGN § 2.4).

Both live in ``acquire.db``, so a completion, a hand search, a sweep and the CLI share them across
processes.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire._ports import CrossSeedSubStore
    from personalscraper.conf.models.watch_seed import CrossSeedConfig

logger = get_logger(__name__)


def take_search_turn(
    store: CrossSeedSubStore,
    config: CrossSeedConfig,
    *,
    wall_clock: Callable[[], float],
    sleep: Callable[[float], None],
) -> bool:
    """Wait out the delay since the last search, then count one unit.

    Another process may claim during a wait, so the claim is made again after each one.

    Args:
        store: The sub-store holding the quota and the clock.
        config: The daily quota and the delay.
        wall_clock: Epoch clock shared with the other processes.
        sleep: Waits the given seconds.

    Returns:
        ``True`` when the search is counted and may go; ``False`` when today has no unit left.
    """
    while True:
        claim = store.claim_search(config.max_searches_per_day, config.min_delay_between_searches_s, wall_clock())
        if claim.spent:
            return False
        if not claim.wait_s:
            return True
        logger.debug("acquire.cross_seed.search_delayed", wait_s=claim.wait_s)
        sleep(claim.wait_s)
