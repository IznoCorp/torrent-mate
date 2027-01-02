"""Process-wide cached torrent-client session for web endpoints.

The web UI polls acquisition endpoints every few seconds (downloads panel,
watcher status, dashboard summary). Building a fresh torrent client per
request performs a full qBittorrent WebUI login each time — a sustained
login storm whose transient rejections feed qBittorrent's failed-auth
counter and eventually trip its IP ban (observed in prod 2026-07-15).

This module keeps ONE authenticated client per web process, guarded by a
lock (the underlying ``requests.Session`` is not thread-safe, and FastAPI
sync endpoints run in a threadpool). Endpoints borrow the client through a
context manager that holds the lock for the duration of the request's
client work — operations are short (localhost round-trips), so
serialization is negligible next to the polling interval.

The cached session is dropped on any error raised while borrowed (next
borrow rebuilds and re-authenticates) and refreshed after a TTL so config
changes are eventually picked up without a web restart.

A client that keeps its callers waiting is not asked by each of them in turn:
every borrower waits for the one before, so a household's pages would hold the
server's threads for minutes. Its silence is remembered for a few seconds, and
those who come meanwhile are told at once.
"""

from __future__ import annotations

import threading
import time
from contextlib import contextmanager
from typing import TYPE_CHECKING

from personalscraper.api.torrent import TorrentUnreachableError, build_active_torrent_client
from personalscraper.core.outages import outage_cause
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from collections.abc import Iterator

    from personalscraper.api.torrent.qbittorrent import QBitClient
    from personalscraper.conf.models.api_config import TorrentConfig

    # The factory returns the union of the two concrete implementations
    # (the monolithic TorrentClient protocol was dropped in 0.16.0).
    TorrentClient = QBitClient

log = get_logger(__name__)

#: Cached session lifetime. With 3-second polls the session never idles
#: server-side; the TTL only bounds how long a stale config can linger.
_TTL_SECONDS = 900.0

#: How long a silence that made its caller wait is taken as still true.
_SILENCE_SECONDS = 10.0

#: How long a borrower waits for its turn: what one request waits for its answer. A client that takes the connection and
#: never answers holds the one before for minutes, a sign-in being several requests, each tried again.
_TURN_SECONDS = 30.0

_lock = threading.Lock()
_client: TorrentClient | None = None
_built_at: float = 0.0
_silent_until: float | None = None


def _note_silence(exc: Exception) -> None:
    """Remember a client whose answer was waited for in vain.

    ONLY A REQUEST THAT RAN OUT OF TIME COUNTS, whatever the borrower did besides: a client that refuses at once keeps
    nobody waiting, and is asked again by the next.

    Args:
        exc: What the client's request raised.
    """
    global _silent_until
    if outage_cause(exc) == "timeout":
        _silent_until = time.monotonic() + _SILENCE_SECONDS


def _refuse_if_silent() -> None:
    """Refuse a borrower that comes just after a silence.

    Raises:
        TorrentUnreachableError: A request ran out of time a few seconds ago.
    """
    if _silent_until is not None and time.monotonic() < _silent_until:
        raise TorrentUnreachableError(provider="torrent", http_status=0, message="no answer just now")


@contextmanager
def shared_torrent_client(torrent_config: TorrentConfig) -> Iterator[TorrentClient | None]:
    """Borrow the process-wide torrent client, building it on first use.

    Holds the module lock while the caller uses the client, so concurrent
    web requests are serialized instead of racing on one HTTP session.

    Args:
        torrent_config: The ``torrent`` section of the loaded config.

    Yields:
        The cached authenticated client, or ``None`` when no torrent client
        is configured/active (``None`` is never cached — a client enabled
        later is picked up on the next borrow).

    Raises:
        TorrentUnreachableError: A request to the client ran out of time a few seconds ago, or the borrower before
            keeps it for longer than a request may last.
        Exception: Whatever the factory or the caller's client work raises;
            the cached session is invalidated first so the next borrow
            starts from a fresh login.
    """
    global _client, _built_at
    _refuse_if_silent()
    if not _lock.acquire(timeout=_TURN_SECONDS):
        raise TorrentUnreachableError(provider="torrent", http_status=0, message="still held by another request")
    try:
        _refuse_if_silent()
        now = time.monotonic()
        if _client is None or now - _built_at > _TTL_SECONDS:
            try:
                _client = build_active_torrent_client(torrent_config)
            except Exception as exc:
                _note_silence(exc)
                raise
            _built_at = now
            if _client is not None:
                log.debug("torrent_session_built")
        try:
            yield _client
        except Exception as exc:
            # ANOTHER SERVICE'S SLOWNESS inside a borrow is not the client's.
            if isinstance(exc, TorrentUnreachableError):
                _note_silence(exc)
            # Fail-closed on ANY error: a dead/expired session must not be
            # served to the next request — drop it and let the next borrow
            # re-authenticate once instead of erroring forever.
            _client = None
            raise
    finally:
        _lock.release()


__all__ = ["shared_torrent_client"]
