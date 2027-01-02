"""Unit tests for the login rate limiter (tm-shell feature).

Pure unit tests for :class:`SlidingWindowRateLimiter` — no FastAPI, no
TestClient.  A deterministic injected clock replaces wall-clock time so the
window-expiry test needs no ``sleep`` and cannot flake.

See docs/features/tm-shell/DESIGN.md §4.4.
"""

from __future__ import annotations

from personalscraper.app.accounts.ratelimit import SlidingWindowRateLimiter, rate_limit_key


class _FakeClock:
    """A manually-advanced monotonic clock for deterministic window tests."""

    def __init__(self, start: float = 1000.0) -> None:
        """Initialise the clock at *start* seconds.

        Args:
            start: The initial time value.
        """
        self.now = start

    def __call__(self) -> float:
        """Return the current fake time.

        Returns:
            The current clock value in seconds.
        """
        return self.now


class TestThreshold:
    """Allow/block behaviour around the failed-attempt threshold."""

    def test_allows_until_threshold_then_blocks(self) -> None:
        """Five failures are permitted; the limiter blocks once the fifth lands."""
        limiter = SlidingWindowRateLimiter(max_attempts=5, window_seconds=60.0, clock=_FakeClock())
        key = "1.2.3.4"
        for _ in range(5):
            assert limiter.take(key) is not None
        # Threshold reached → further attempts are blocked.
        assert limiter.take(key) is None

    def test_reset_clears_key(self) -> None:
        """``reset`` restores a blocked key to allowed."""
        limiter = SlidingWindowRateLimiter(max_attempts=5, window_seconds=60.0, clock=_FakeClock())
        key = "1.2.3.4"
        for _ in range(5):
            limiter.take(key)
        assert limiter.take(key) is None
        limiter.reset(key)
        assert limiter.take(key) is not None

    def test_clear_resets_all_keys(self) -> None:
        """``clear`` drops the failure history for every key."""
        limiter = SlidingWindowRateLimiter(max_attempts=2, window_seconds=60.0, clock=_FakeClock())
        for key in ("a", "b"):
            limiter.take(key)
            limiter.take(key)
            assert limiter.take(key) is None
        limiter.clear()
        assert limiter.take("a") is not None
        assert limiter.take("b") is not None


class TestGiveBack:
    """An attempt that did not fail returns its own place, and no other."""

    def test_only_the_place_given_back_returns(self) -> None:
        """One failure and one good attempt leave one failure spent."""
        clock = _FakeClock()
        limiter = SlidingWindowRateLimiter(max_attempts=2, window_seconds=60.0, clock=clock)
        limiter.take("a")
        clock.now += 1.0
        place = limiter.take("a")
        assert place is not None

        limiter.give_back("a", place)

        assert limiter.take("a") is not None
        assert limiter.take("a") is None


class TestKeyIsolation:
    """One client's lockout must not affect another key."""

    def test_keys_are_independent(self) -> None:
        """Blocking one key leaves a different key fully allowed."""
        limiter = SlidingWindowRateLimiter(max_attempts=5, window_seconds=60.0, clock=_FakeClock())
        blocked = "10.0.0.1"
        other = "10.0.0.2"
        for _ in range(5):
            limiter.take(blocked)
        assert limiter.take(blocked) is None
        # A different client is unaffected.
        assert limiter.take(other) is not None


class TestWindowExpiry:
    """Failures age out of the rolling window."""

    def test_window_expiry_reallows(self) -> None:
        """Once the window elapses, a previously blocked key is allowed again."""
        clock = _FakeClock(start=1000.0)
        limiter = SlidingWindowRateLimiter(max_attempts=5, window_seconds=60.0, clock=clock)
        key = "1.2.3.4"
        for _ in range(5):
            limiter.take(key)
        assert limiter.take(key) is None

        # Advance past the window — all recorded failures expire.
        clock.now += 61.0
        assert limiter.take(key) is not None


class TestClientKeyXffSpoofing:
    """The limiter key is the RIGHTMOST ``X-Forwarded-For`` entry behind the loopback proxy.

    Behind Caddy the app's peer is always loopback, and Caddy APPENDS the real client address to any
    client-supplied ``X-Forwarded-For``. Keying on the leftmost entry let an attacker rotate a fake
    value per POST and get a fresh window every time, which made the login cap unenforceable.
    """

    def test_loopback_peer_keys_on_rightmost_xff(self) -> None:
        """The proxy-appended (rightmost) address is the limiter key."""
        assert rate_limit_key("127.0.0.1", "6.6.6.6, 203.0.113.7") == "203.0.113.7"

    def test_spoofed_leftmost_xff_does_not_create_new_limiter_key(self) -> None:
        """Rotating the client-controlled leftmost entry never changes the key."""
        keys = {rate_limit_key("127.0.0.1", f"fake-{i}.invalid, 203.0.113.7") for i in range(5)}
        assert keys == {"203.0.113.7"}

    def test_non_loopback_peer_ignores_xff(self) -> None:
        """A direct (non-proxy) peer is keyed on its own address, the header ignored."""
        assert rate_limit_key("198.51.100.2", "6.6.6.6, 203.0.113.7") == "198.51.100.2"

    def test_loopback_peer_without_xff_keys_on_peer(self) -> None:
        """A loopback peer with no header falls back to the peer address."""
        assert rate_limit_key("127.0.0.1", None) == "127.0.0.1"
