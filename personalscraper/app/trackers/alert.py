"""The ratio alert: one signal per crossing under a tracker's threshold (K5 DESIGN § 2.7, O-4 A, O-5 A).

:class:`RatioAlert` listens to ``RatioMeasured``, which the stats poll emits only for a ratio the tracker
published (an UNKNOWN tracker is therefore never alerted). Under the tracker's threshold and not already
alerted, it marks the alert in ``tracker_health`` and emits ``RatioAlertRaised``. It stays quiet while the
ratio is under, and re-arms once the ratio is back at the threshold plus :data:`REARM_MARGIN`, so a ratio
hovering at the threshold alerts once.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Final

from personalscraper.acquire.events import RatioAlertRaised, RatioMeasured
from personalscraper.conf.models.api_config import alert_threshold_of

if TYPE_CHECKING:
    from personalscraper.acquire._ports import TrackerHealthSubStore
    from personalscraper.conf.models.api_config import TrackerConfig
    from personalscraper.core.event_bus import EventBus, SubscriptionToken

__all__ = ["REARM_MARGIN", "RatioAlert"]

#: How far above its threshold a ratio must be back before the next crossing alerts again (O-4 A).
REARM_MARGIN: Final = 0.05


class RatioAlert:
    """Raise ``RatioAlertRaised`` once per crossing of a tracker's alert threshold."""

    def __init__(
        self,
        store: TrackerHealthSubStore,
        config: TrackerConfig,
        *,
        event_bus: EventBus,
        clock: Callable[[], float] = time.time,
    ) -> None:
        """Hold the mark's store, the thresholds, the bus and the clock.

        Args:
            store: The ``tracker_health`` sub-store of ``acquire.db``, which keeps the alert's mark.
            config: The configured trackers, whose thresholds are crossed.
            event_bus: Where ``RatioMeasured`` comes from and ``RatioAlertRaised`` goes.
            clock: Unix epoch seconds now (``time.time``; a test moves its own).
        """
        self._store = store
        self._config = config
        self._bus = event_bus
        self._clock = clock

    def subscribe(self) -> SubscriptionToken:
        """Listen for the measured ratios.

        Returns:
            The subscription's token.
        """
        return self._bus.subscribe(RatioMeasured, self.on_ratio_measured)

    def on_ratio_measured(self, event: RatioMeasured) -> None:
        """Alert on a crossing, or re-arm on a recovery.

        A tracker the configuration does not name, and one whose threshold is an explicit ``null``, are
        never alerted.

        Args:
            event: The tracker's published ratio.
        """
        provider = self._config.providers.get(event.tracker)
        if provider is None:
            return
        threshold = alert_threshold_of(provider)
        if threshold is None:
            return
        if event.observed_ratio < threshold:
            row = self._store.get(event.tracker)
            if row is not None and row.ratio_alerted_at is not None:
                return
            # Marked before the event goes out, so a pass interrupted in a subscriber does not alert twice.
            self._store.mark_alerted(event.tracker, int(self._clock()))
            self._bus.emit(RatioAlertRaised(tracker=event.tracker, ratio=event.observed_ratio, threshold=threshold))
        # Rounded so that a ratio exactly at the margin is not held back by float arithmetic.
        elif round(event.observed_ratio - threshold, 9) >= REARM_MARGIN:
            self._store.clear_alerted(event.tracker, int(self._clock()))
