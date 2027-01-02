"""Unit tests for the web layer's shared torrent-client session cache.

Guards the anti-login-storm contract (prod IP-ban incident 2026-07-15): one
client build (= one qBittorrent login) per web process, invalidation on any
error raised while the client is borrowed, TTL-bounded staleness, and the
``None`` (unconfigured client) case never being cached.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
import requests

from personalscraper.api.torrent import TorrentUnreachableError
from personalscraper.app import torrent_session
from personalscraper.app.torrent_session import (
    shared_torrent_client,
)
from personalscraper.core._contracts import ApiError

_FACTORY = "personalscraper.app.torrent_session.build_active_torrent_client"


def test_second_borrow_reuses_cached_client() -> None:
    """Two consecutive borrows build (login) exactly once."""
    client = MagicMock()
    with patch(_FACTORY, return_value=client) as factory:
        with shared_torrent_client(MagicMock()) as first:
            assert first is client
        with shared_torrent_client(MagicMock()) as second:
            assert second is client
    assert factory.call_count == 1


def test_error_while_borrowed_invalidates_then_rebuilds() -> None:
    """An exception inside the borrow drops the session; next borrow re-logs-in."""
    with patch(_FACTORY, side_effect=[MagicMock(), MagicMock()]) as factory:
        with pytest.raises(RuntimeError), shared_torrent_client(MagicMock()):
            raise RuntimeError("qbit session died mid-request")
        with shared_torrent_client(MagicMock()) as rebuilt:
            assert rebuilt is not None
    assert factory.call_count == 2


def test_ttl_expiry_rebuilds_client() -> None:
    """A borrow past the TTL rebuilds the client (config changes picked up)."""
    with patch(_FACTORY, side_effect=[MagicMock(), MagicMock()]) as factory:
        with shared_torrent_client(MagicMock()):
            pass
        # Age the cached session past the TTL (monotonic() is always > 0).
        torrent_session._built_at = -torrent_session._TTL_SECONDS
        with shared_torrent_client(MagicMock()):
            pass
    assert factory.call_count == 2


def test_unconfigured_client_yields_none_and_is_not_cached() -> None:
    """A ``None`` factory result is yielded but never cached.

    A client enabled later is picked up on the very next borrow.
    """
    real_client = MagicMock()
    with patch(_FACTORY, side_effect=[None, real_client]) as factory:
        with shared_torrent_client(MagicMock()) as first:
            assert first is None
        with shared_torrent_client(MagicMock()) as second:
            assert second is real_client
    assert factory.call_count == 2


class _Clock:
    """A monotonic clock a test moves."""

    def __init__(self) -> None:
        """Start well past zero, as the machine's does."""
        self.now = 10_000.0

    def __call__(self) -> float:
        """Read it.

        Returns:
            The time.
        """
        return self.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> _Clock:
    """Put the session on a clock the test moves.

    Args:
        monkeypatch: Pytest's monkeypatch fixture.

    Returns:
        The clock.
    """
    moved = _Clock()
    monkeypatch.setattr(torrent_session.time, "monotonic", moved)
    return moved


def test_a_client_that_kept_one_waiting_keeps_nobody_else(clock: _Clock) -> None:
    """Pages waiting behind a sign-in that timed out are told at once, then the client is asked again."""

    def hang(_config: object) -> None:
        """Time out after five seconds."""
        clock.now += 5
        raise requests.ConnectTimeout("no answer")

    with patch(_FACTORY, side_effect=hang) as factory:
        with pytest.raises(requests.ConnectTimeout), shared_torrent_client(MagicMock()):
            pass
        for _page in range(3):
            with pytest.raises(TorrentUnreachableError), shared_torrent_client(MagicMock()):
                pass
        assert factory.call_count == 1
    clock.now += torrent_session._SILENCE_SECONDS
    with patch(_FACTORY, return_value=MagicMock()) as factory, shared_torrent_client(MagicMock()) as client:
        assert client is not None
    assert factory.call_count == 1


def test_a_read_that_hangs_is_remembered_too(clock: _Clock) -> None:
    """The client signed in, then silent at a read: the next borrower waits for nothing."""
    with patch(_FACTORY, return_value=MagicMock()):
        with pytest.raises(TorrentUnreachableError), shared_torrent_client(MagicMock()):
            clock.now += 30
            raise TorrentUnreachableError(provider="qbittorrent", http_status=0, message="timeout")
        with pytest.raises(TorrentUnreachableError, match="just now"), shared_torrent_client(MagicMock()):
            pass


def test_what_made_nobody_wait_and_what_is_not_the_client_are_forgotten(clock: _Clock) -> None:
    """A refusal at once, or another service's slowness inside a borrow, closes the client to nobody."""
    with patch(_FACTORY, return_value=MagicMock()) as factory:
        with pytest.raises(TorrentUnreachableError), shared_torrent_client(MagicMock()):
            raise TorrentUnreachableError(provider="qbittorrent", http_status=0, message="refused")
        with pytest.raises(ApiError), shared_torrent_client(MagicMock()):
            clock.now += 30
            raise ApiError(provider="a-tracker", http_status=0, message="timeout")
        with shared_torrent_client(MagicMock()) as client:
            assert client is not None
    assert factory.call_count == 3
