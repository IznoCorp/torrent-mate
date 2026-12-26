"""The account-statistics poll: one account call per tracker per pass (K5 DESIGN § 2.2, O-2 A).

:class:`AccountStatsPoll` runs inside ``seed sweep``. For each enabled tracker whose client claims
:class:`~personalscraper.api.tracker.AccountStatsReadable`, it makes ONE ``account_stats()`` call through that
client's own transport, then:

- keeps the reading in ``tracker_observation``;
- keeps a finite ratio as the latest in ``ratio_state`` and emits ``RatioMeasured``, and removes the tracker's
  row when the ratio it published is infinite or absent;
- records the call's outcome in the tracker's health, a failure writing no figure.

A key that lacks the right to the statistics alone (C411's without the profile scope) gets a second call,
``t=caps``, and that call's outcome is what the health records: the pass still ends a run of refusals when the
key works. The tracker is counted as failed.

A tracker whose client does not claim the capability is UNKNOWN: nothing is derived, read or written for it
(NE-DOIT-PAS-1). The readings are folded into ``tracker_day`` (:mod:`~personalscraper.app.trackers.ledger`),
then those older than :data:`OBSERVATION_RETENTION_SECONDS` are pruned; a fold that fails prunes nothing.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

import requests

from personalscraper.acquire.domain import TRACKER_STATS_REFUSAL_SCOPE, RatioState, TrackerObservation
from personalscraper.acquire.events import RatioMeasured
from personalscraper.api.tracker import AccountStatsReadable, CategoryListable, failure_kind
from personalscraper.app.trackers.activation import PROBE_FAILURES, lacks_statistics_right
from personalscraper.app.trackers.health import TrackerHealth
from personalscraper.app.trackers.ledger import fresh_days
from personalscraper.conf.models.api_config import DEFAULT_ALERT_THRESHOLD
from personalscraper.core import ApiError, CircuitOpenError
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.api.tracker._registry import TrackerRegistry
    from personalscraper.conf.models.api_config import TrackerEconomyConfig
    from personalscraper.core.event_bus import EventBus

__all__ = ["OBSERVATION_RETENTION_SECONDS", "AccountStatsPoll", "StatsPollReport"]

log = get_logger("app.trackers.stats_poll")

#: How long a reading is kept: the history the trend compares against (O-3 A).
OBSERVATION_RETENTION_SECONDS: Final = 30 * 24 * 60 * 60


@dataclass(frozen=True)
class StatsPollReport:
    """What one pass of :meth:`AccountStatsPoll.run` did, in trackers.

    Attributes:
        observed: Trackers whose account was read and kept.
        unknown: Trackers whose client does not publish account statistics.
        failed: Trackers whose account could not be read.
    """

    observed: int
    unknown: int
    failed: int


class AccountStatsPoll:
    """Read each claiming tracker's account once and keep the figures the tracker published."""

    def __init__(
        self,
        registry: TrackerRegistry,
        store: AcquireStore,
        event_bus: EventBus,
        clock: Callable[[], float],
        *,
        economy: Mapping[str, TrackerEconomyConfig] | None = None,
    ) -> None:
        """Hold the clients, the store, the bus and the clock.

        Args:
            registry: The enabled trackers' clients (each with its own rate limit and circuit).
            store: The acquire store: ``tracker_observations``, ``ratio`` and ``tracker_health``.
            event_bus: Where ``RatioMeasured`` goes, and T2's ``TrackerDisabled`` / ``TrackerReenabled``.
            clock: Unix epoch seconds now (``time.time``; a test moves its own).
            economy: Tracker name → its ``economy`` block, for ``RatioMeasured.target_ratio``. A tracker
                with none is measured against :data:`DEFAULT_ALERT_THRESHOLD`, the threshold it is alerted at.
        """
        self._registry = registry
        self._store = store
        self._bus = event_bus
        self._clock = clock
        self._economy = economy or {}

    def run(self) -> StatsPollReport:
        """Make one pass over the enabled trackers.

        A fault on one tracker is logged and counted, and never stops the pass over the others.

        Returns:
            How many trackers were observed, are unknown, or failed.
        """
        observed = unknown = failed = 0
        for name, client in self._registry.clients().items():
            if not isinstance(client, AccountStatsReadable):
                unknown += 1
                continue
            try:
                if self._read(name, client):
                    observed += 1
                else:
                    failed += 1
            except Exception:  # one tracker's fault must not stop the pass over the others
                log.warning("tracker_stats_poll_faulted", tracker=name, exc_info=True)
                failed += 1
        if observed or failed:
            self._fold_then_prune()
        log.info("tracker_stats_polled", observed=observed, unknown=unknown, failed=failed)
        return StatsPollReport(observed=observed, unknown=unknown, failed=failed)

    def _fold_then_prune(self) -> None:
        """Keep the days of every tracker's readings, then delete the readings past their retention.

        A tracker that is no longer read is folded too: its readings leave with the others'. A fold that
        fails is logged and the readings stay, for the next pass to fold.
        """
        readings = self._store.tracker_observations
        try:
            for tracker in readings.trackers():
                readings.keep_days(fresh_days(readings, tracker))
        except Exception:  # the ledger is a side record: its fault must not end the pass
            log.warning("tracker_days_fold_failed", exc_info=True)
            return
        readings.prune_before(int(self._clock()) - OBSERVATION_RETENTION_SECONDS)

    def _read(self, name: str, client: AccountStatsReadable) -> bool:
        """Make the account call of a tracker and keep what it answered.

        Args:
            name: The tracker's configured name.
            client: Its client.

        Returns:
            ``True`` when the figures were kept, ``False`` when the call failed (no figure written; the health
            records that failure, or what ``t=caps`` answered when the key lacks the statistics right alone).
        """
        health = TrackerHealth(self._store.tracker_health, self._clock, event_bus=self._bus)
        try:
            stats = client.account_stats()
        except (ApiError, CircuitOpenError, requests.RequestException) as exc:
            # The kind only: a connection error's text carries the request URL.
            kind = failure_kind(exc)
            log.warning("tracker_stats_failed", tracker=name, kind=kind)
            scope = lacks_statistics_right(exc)
            # The account read's own outcome, kept apart from the call that judges the key: it is the reason the
            # tracker's card gives for an unknown ratio (a key without the scope reads fine on ``t=caps``).
            health.record_stats_refusal(name, TRACKER_STATS_REFUSAL_SCOPE if scope else kind)
            if scope and isinstance(client, CategoryListable):
                _record_caps(health, name, client)
            else:
                health.record_failure(name, kind)
            return False
        # Recorded as a real call, so the pass's health probe does not call the tracker a second time.
        health.record_ok(name)
        health.record_stats_refusal(name, None)

        observed_at = int(stats.observed_at)
        finite = stats.ratio is not None and not stats.infinite and math.isfinite(stats.ratio)
        ratio = stats.ratio if finite else None
        self._store.tracker_observations.append(
            TrackerObservation(
                tracker=name,
                observed_at=observed_at,
                uploaded_bytes=stats.uploaded.bytes,
                downloaded_bytes=stats.downloaded.bytes,
                ratio=ratio,
                ratio_infinite=stats.infinite,
                bonus=stats.bonus,
                hnr_count=stats.hnr_count,
            )
        )
        if ratio is None:
            # ``ratio_state.observed_ratio`` is NOT NULL: an infinite or absent ratio has no row to be, and an
            # earlier finite one is no longer the tracker's figure, so the standing reads unknown again.
            self._store.ratio.delete(name)
            return True
        self._store.ratio.upsert(
            RatioState(
                tracker_name=name,
                observed_ratio=ratio,
                accumulated_seed_time_s=0,
                hnr_count=stats.hnr_count or 0,
                updated_at=observed_at,
            )
        )
        economy = self._economy.get(name)
        target = economy.target_ratio if economy is not None else DEFAULT_ALERT_THRESHOLD
        self._bus.emit(RatioMeasured(tracker=name, observed_ratio=ratio, target_ratio=target))
        return True


def _record_caps(health: TrackerHealth, name: str, client: CategoryListable) -> None:
    """Ask ``t=caps`` and record its outcome as the tracker's health.

    Args:
        health: Where the outcome is recorded.
        name: The tracker's configured name.
        client: Its client.
    """
    try:
        client.get_categories()
    except PROBE_FAILURES as exc:
        health.record_failure(name, failure_kind(exc))
    else:
        health.record_ok(name)
