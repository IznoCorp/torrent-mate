"""The trackers' acts for a signed-in actor (K5 DESIGN § 2.1; § 18, DOIT-13, NE-DOIT-PAS-1).

Each method authorises its actor against its operation, then asks
:class:`~personalscraper.app.trackers.roster.TrackerRoster`; neither calls a tracker.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import TYPE_CHECKING

from personalscraper.app.accounts.authorise import requires
from personalscraper.app.errors import AppNotFound, RefusalCode

if TYPE_CHECKING:
    from personalscraper.app.accounts.actor import Actor
    from personalscraper.app.trackers.model import BrokenObligation, Tracker
    from personalscraper.app.trackers.roster import TrackerRoster

__all__ = ["TrackerService"]


class TrackerService:
    """``readTrackers`` and ``markBrokenObligationSeen``."""

    def __init__(self, roster: TrackerRoster, clock: Callable[[], float] = time.time) -> None:
        """Wire the acts.

        Args:
            roster: Reads the configured trackers and marks their broken obligations.
            clock: Unix epoch seconds now, which dates a seen mark.
        """
        self._roster = roster
        self._clock = clock

    @requires("readTrackers")
    def read(self, actor: Actor) -> tuple[Tracker, ...]:
        """Read every configured tracker.

        Args:
            actor: Who asks; needs ``trackers.view``.

        Returns:
            The trackers, in the configuration's order.
        """
        return self._roster.read()

    @requires("markBrokenObligationSeen")
    def mark_broken_obligation_seen(self, actor: Actor, tracker: str, info_hash: str) -> BrokenObligation:
        """Mark one broken obligation of a tracker seen.

        Args:
            actor: Who asks; needs ``trackers.control``.
            tracker: The tracker's configured name.
            info_hash: The torrent the obligation was owed on.

        Returns:
            The broken obligation as it now reads, marked seen.

        Raises:
            AppNotFound: ``tracker.broken_obligation_not_found``.
        """
        broken = self._roster.mark_seen(tracker, info_hash, int(self._clock()))
        if broken is None:
            raise AppNotFound(
                "That tracker has no broken obligation on that torrent.",
                code=RefusalCode.TRACKER_BROKEN_OBLIGATION_NOT_FOUND,
            )
        return broken
