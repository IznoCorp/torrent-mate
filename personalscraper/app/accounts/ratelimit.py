"""In-process sliding-window rate limiter for login attempts (tm-shell feature).

Dependency-free brute-force mitigation: caps the number of *failed* login
attempts per client key within a rolling time window.  This replaces the former
blocking ``time.sleep`` throttle inside the synchronous login handler — that
sleep both weakened brute-force protection and exhausted the sync threadpool
under load (a trivial DoS).  See docs/features/tm-shell/DESIGN.md §4.4.

The limiter is intentionally process-local and dependency-free: a single-user
self-hosted deployment needs brute-force friction, not a distributed quota
store.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

#: Maximum number of failed attempts allowed within the window before lockout.
MAX_FAILED_ATTEMPTS = 5

#: Rolling window length in seconds over which failed attempts are counted.
WINDOW_SECONDS = 60.0

# Hosts treated as the local reverse proxy (Caddy) so its X-Forwarded-For is
# trusted for per-real-client keying.
#: How many clients one limiter holds at once.
MAX_KEYS = 10_000

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})


def rate_limit_key(peer: str | None, forwarded_for: str | None) -> str:
    """Derive the rate-limit key identifying the client behind a request.

    Uses the peer IP normally.  When the peer is loopback — the Caddy TLS proxy
    terminating in front of the app — and an ``X-Forwarded-For`` header is
    present, the LAST forwarded address is used so per-real-client limiting
    survives the reverse proxy.  The rightmost entry is the one appended by
    the trusted local proxy (the address it directly accepted the connection
    from); any earlier entries arrive verbatim from the client and are
    spoofable — keying on them let an attacker rotate a fake leftmost value
    to dodge the login rate limit (R13).

    Args:
        peer: The connection's peer host, or ``None`` when unknown.
        forwarded_for: The raw ``X-Forwarded-For`` header value, if any.

    Returns:
        A stable string key identifying the client.
    """
    peer = peer if peer is not None else "unknown"
    if peer in _LOOPBACK_HOSTS and forwarded_for:
        return forwarded_for.split(",")[-1].strip()
    return peer


class SlidingWindowRateLimiter:
    """Thread-safe sliding-window counter of failed attempts, keyed per client.

    Each key (typically a client IP) maps to a list of failure timestamps.
    Timestamps older than the window are pruned on every access, so memory stays
    bounded to the active window.  All mutating operations hold an internal
    ``threading.Lock`` because the FastAPI login handler runs in a threadpool.
    """

    def __init__(
        self,
        max_attempts: int = MAX_FAILED_ATTEMPTS,
        window_seconds: float = WINDOW_SECONDS,
        clock: Callable[[], float] = time.monotonic,
        max_keys: int = MAX_KEYS,
    ) -> None:
        """Initialise an empty limiter.

        Args:
            max_attempts: Failures permitted per key within the window before
                :meth:`take` starts returning ``None``.
            window_seconds: Length of the rolling window in seconds.
            clock: Monotonic time source (injected for deterministic testing).
            max_keys: Keys held at once; a new one past it drops the expired, then the oldest.
        """
        self._max_attempts = max_attempts
        self._window_seconds = window_seconds
        self._clock = clock
        self._max_keys = max_keys
        self._failures: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def _prune_locked(self, key: str, now: float) -> list[float]:
        """Drop expired timestamps for *key* and return the survivors.

        The caller MUST hold ``self._lock``.

        Args:
            key: The client key to prune.
            now: The current time from :attr:`_clock`.

        Returns:
            The remaining (in-window) failure timestamps for *key*.
        """
        cutoff = now - self._window_seconds
        kept = [ts for ts in self._failures.get(key, ()) if ts > cutoff]
        if kept:
            self._failures[key] = kept
        else:
            self._failures.pop(key, None)
        return kept

    def _make_room_locked(self, now: float) -> None:
        """Drop the expired keys, then the longest held, until one more fits.

        The caller MUST hold ``self._lock``.

        Args:
            now: The current time from :attr:`_clock`.
        """
        for key in list(self._failures):
            self._prune_locked(key, now)
        while len(self._failures) >= self._max_keys:
            del self._failures[next(iter(self._failures))]

    def take(self, key: str) -> float | None:
        """Take one place of *key*'s budget before an attempt whose outcome is not known yet.

        Reading the count and spending the place are one step, so attempts made at once
        cannot all pass on the same count.

        Args:
            key: The client identity.

        Returns:
            The place taken, counted as a failure unless :meth:`give_back` returns it;
            ``None`` when the budget is spent, and nothing is recorded.
        """
        now = self._clock()
        with self._lock:
            kept = self._prune_locked(key, now)
            if len(kept) >= self._max_attempts:
                return None
            if not kept and len(self._failures) >= self._max_keys:
                self._make_room_locked(now)
            kept.append(now)
            self._failures[key] = kept
            return now

    def give_back(self, key: str, place: float) -> None:
        """Return the place of an attempt that did not fail; the others stay.

        Args:
            key: The client identity.
            place: What :meth:`take` answered.
        """
        with self._lock:
            kept = self._failures.get(key)
            if kept is not None and place in kept:
                kept.remove(place)
                if not kept:
                    del self._failures[key]

    def reset(self, key: str) -> None:
        """Clear all recorded failures for *key* (e.g. after a success).

        Args:
            key: The client identity to clear.
        """
        with self._lock:
            self._failures.pop(key, None)

    def clear(self) -> None:
        """Drop all recorded failures for every key (test/reset helper)."""
        with self._lock:
            self._failures.clear()
