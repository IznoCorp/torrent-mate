"""``SharedReading``: identical readings asked together are computed once, never older than what asked them.

Every open page reads the queue again at each event. A request must never be answered with a reading begun
before it arrived: that reading may not hold what the event it follows changed. So a request arriving while one
is under way does not join it; it joins the NEXT one, which starts once that one ends, and which every request
arrived meanwhile shares. However many ask, at most one reading runs and one waits.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Hashable

__all__ = ["SharedReading"]


class _Flight[T]:
    """One reading not begun yet, and those who will share it."""

    def __init__(self) -> None:
        """Nothing is read yet."""
        self.done = threading.Event()
        self.value: T | None = None
        self.failed = True


class SharedReading[T]:
    """Readings shared by key: equal keys must read equal answers."""

    def __init__(self) -> None:
        """Nothing is under way."""
        self._lock = threading.Lock()
        #: By key, the reading that has not begun: joining it is safe.
        self._next: dict[Hashable, _Flight[T]] = {}
        #: By key, held by the reading under way.
        self._running: dict[Hashable, threading.Lock] = {}

    def read(self, key: Hashable, compute: Callable[[], T]) -> T:
        """Read, or share a reading that begins after this call.

        Args:
            key: What the answer depends on, the reader included.
            compute: Reads it.

        Returns:
            The answer.
        """
        with self._lock:
            flight = self._next.get(key)
            leads = flight is None
            if flight is None:
                flight = self._next[key] = _Flight()
            gate = self._running.setdefault(key, threading.Lock())
        if not leads:
            flight.done.wait()
            # A reading that failed answers nobody else: each reads for itself, and meets its own refusal.
            return compute() if flight.failed else flight.value  # type: ignore[return-value]
        try:
            with gate:
                with self._lock:
                    # From here on, a new request waits for the reading after this one.
                    del self._next[key]
                flight.value = compute()
                flight.failed = False
        finally:
            with self._lock:
                if self._next.get(key) is flight:
                    del self._next[key]
            flight.done.set()
        return flight.value
