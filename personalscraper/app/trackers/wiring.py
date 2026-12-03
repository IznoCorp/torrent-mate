"""The composition root's tracker health: built over the lazy acquire store, read fail-open (K5 P11b).

:func:`build_tracker_health` makes the process's one :class:`~personalscraper.app.trackers.health.TrackerHealth`.
It is built before the tracker registry, whose factory asks it which trackers are switched off, and the store it
reads is the one the acquisition context later holds, still unopened: the sub-store is reached on the first call,
never at construction.

The factory's question is asked at boot, for every enabled tracker, in every command. A health record that cannot be
read (``acquire.db`` locked, corrupt, a migration refused) must not stop that boot: :func:`fail_open` answers
« not switched off » then, and logs it, which is what a process had before the record existed.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import TYPE_CHECKING, cast

from personalscraper.app.trackers.health import TrackerHealth
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore, TrackerHealthSubStore
    from personalscraper.conf.models.config import Config
    from personalscraper.core.event_bus import EventBus

log = get_logger("app.trackers.wiring")

__all__ = ["build_tracker_health", "fail_open"]


class _LazyHealthStore:
    """The ``tracker_health`` sub-store of a store that opens on its first access, reached call by call."""

    def __init__(self, store: AcquireStore) -> None:
        """Hold the store without touching it.

        Args:
            store: The acquire store; opening it is deferred to the first call made on this proxy.
        """
        self._store = store

    def __getattr__(self, name: str) -> object:
        """Forward a sub-store method to ``store.tracker_health``, which opens ``acquire.db`` when first read.

        Args:
            name: The method asked for (``get``, ``record_ok``, ``disable``…).

        Returns:
            The sub-store's bound method.
        """
        return getattr(self._store.tracker_health, name)


def build_tracker_health(config: Config, store: AcquireStore, event_bus: EventBus) -> TrackerHealth:
    """Build the process's tracker health over ``acquire.db``, without opening it.

    Args:
        config: The typed configuration; its ``tracker.providers`` are the trackers a breaker event is recorded for.
        store: The acquire store the acquisition context will hold (inert until a sub-store is read).
        event_bus: The process's bus, where ``TrackerDisabled`` and ``TrackerReenabled`` are emitted.

    Returns:
        The health, reading and writing ``tracker_health`` on its first call.
    """
    return TrackerHealth(
        cast("TrackerHealthSubStore", _LazyHealthStore(store)),
        time.time,
        event_bus=event_bus,
        trackers=config.tracker.providers,
    )


def fail_open(health: TrackerHealth) -> Callable[[str], bool]:
    """Make the tracker factory's ``health`` callable: ``TrackerHealth.disabled``, answering ``False`` on a fault.

    Args:
        health: The process's tracker health.

    Returns:
        A callable that says whether a tracker is switched off, and that never raises: a record that cannot be
        read switches nothing off.
    """

    def disabled(tracker: str) -> bool:
        try:
            return health.disabled(tracker)
        except Exception:  # the health is a side record: an unreadable one must not stop the boot
            log.warning("tracker_health_unreadable", tracker=tracker, exc_info=True)
            return False

    return disabled
