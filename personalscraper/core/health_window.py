"""A sliding health score of one provider, fed by the calls really made to it.

The circuit breaker (:mod:`personalscraper.core.circuit`) counts failures in a row and stops the calls to a
provider that is down. This window sees what it cannot: a provider that fails most of the time with an answer
now and then. The provider registry tries such a provider after the others.

Nothing is asked for the score's sake. A provider tried last may never be asked again, so each outcome is
forgotten after :data:`MEMORY_S`: the provider then takes its place back and real calls judge it anew.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from typing import Final

#: The most outcomes remembered.
WINDOW: Final = 20
#: Seconds an outcome is remembered.
MEMORY_S: Final = 300.0
#: The fewest remembered calls that say anything of a provider.
MIN_CALLS: Final = 4
#: Under this share of good answers, the provider is tried after the others.
THRESHOLD: Final = 0.5


class HealthWindow:
    """The last outcomes of one provider's calls, thread-safe."""

    def __init__(self) -> None:
        """Start with nothing known."""
        self._outcomes: deque[tuple[float, bool]] = deque(maxlen=WINDOW)
        self._lock = threading.Lock()

    def record(self, good: bool) -> None:
        """Remember one call's outcome.

        Args:
            good: Whether the provider answered as it should; « not found » is such an answer.
        """
        with self._lock:
            self._outcomes.append((time.monotonic(), good))

    def clear(self) -> None:
        """Forget every outcome."""
        with self._lock:
            self._outcomes.clear()

    def score(self) -> float | None:
        """Give the share of good answers among the remembered calls.

        Returns:
            From 0.0 to 1.0; ``None`` when no call is remembered.
        """
        recent = self._recent()
        return sum(recent) / len(recent) if recent else None

    def poor(self) -> bool:
        """Say whether the provider is to be tried after the others.

        Returns:
            Whether at least :data:`MIN_CALLS` calls are remembered and their score is under :data:`THRESHOLD`.
        """
        recent = self._recent()
        return len(recent) >= MIN_CALLS and sum(recent) / len(recent) < THRESHOLD

    def _recent(self) -> list[bool]:
        """Drop the outcomes older than the memory and give the others.

        Returns:
            The remembered outcomes, the oldest first.
        """
        with self._lock:
            oldest = time.monotonic() - MEMORY_S
            while self._outcomes and self._outcomes[0][0] < oldest:
                self._outcomes.popleft()
            return [good for _, good in self._outcomes]
