"""How the outage of a service looked at in a loop is logged: a line at its start, one an hour, one at its end.

The supervisor reads the torrent client several times a minute. While the client is down every read fails the
same way, and a traceback at each one wrote tens of megabytes a day without saying more than the first line.
:class:`OutageLog` keeps, for the process, which service is silent since when; each reader hands it the failure
it met, and logs by itself, traceback included, what is no outage.

- :meth:`OutageLog.silent` takes a failed read; ``False`` says it is no known outage, and is left to the reader.
- :meth:`OutageLog.answered` takes a read that succeeded, and says the end of the outage it closes.

Nothing here decides anything: the reader skips its cycle, waits and tells people exactly as it would without it.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Final

import requests

from personalscraper.core._contracts import ApiError
from personalscraper.logger import get_logger

__all__ = ["OUTAGES", "OutageLog", "outage_cause"]

log = get_logger("core.outages")

#: Seconds between two lines of an outage that lasts: a day of it is two dozen lines, and any hour of the log shows it.
REMIND_EVERY_S: Final = 3600.0

#: The answers of a service that is there and cannot serve now, or refuses the sign-in: its message says what to do.
_OUTAGE_STATUSES: Final = frozenset({401, 403, 502, 503, 504})


def _chain(exc: BaseException) -> Iterator[BaseException]:
    """Walk an exception and what caused it, the outermost first.

    Args:
        exc: The exception caught.

    Yields:
        It, then each cause down to the first.
    """
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        yield current
        current = current.__cause__ or (None if current.__suppress_context__ else current.__context__)


def _status(exc: BaseException) -> int:
    """Read the HTTP status an exception carries.

    Args:
        exc: One exception of the chain: ours, ``qbittorrentapi``'s or ``requests``'s.

    Returns:
        The status; ``0`` when it carries none.
    """
    for carried in (
        getattr(exc, "http_status", None),
        getattr(exc, "http_status_code", None),
        getattr(getattr(exc, "response", None), "status_code", None),
    ):
        if isinstance(carried, int) and carried:
            return carried
    return 0


def outage_cause(exc: BaseException) -> str | None:
    """Say which known outage a failed read is.

    Args:
        exc: What the read raised.

    Returns:
        ``http_<status>``, ``timeout``, ``connection_refused`` or ``unreachable``; ``None`` for anything else, an
        answer such as 404 or 500 included: that is a fault to look into, and its traceback is wanted.
    """
    chain = list(_chain(exc))
    status = next(filter(None, map(_status, chain)), 0)
    if status:
        return f"http_{status}" if status in _OUTAGE_STATUSES else None
    if any(isinstance(one, requests.Timeout | TimeoutError) for one in chain):
        return "timeout"
    if any(isinstance(one, ConnectionRefusedError) for one in chain):
        return "connection_refused"
    # An ``ApiError`` of status 0 is a client's own word that no answer came.
    if any(isinstance(one, requests.ConnectionError | ConnectionError | ApiError) for one in chain):
        return "unreachable"
    return None


@dataclass(slots=True)
class _Outage:
    """One outage under way.

    Attributes:
        since: When its first read failed.
        said_at: When a line last told it.
        cause: The cause that line gave.
        failed_reads: How many reads failed since the first.
    """

    since: float
    said_at: float
    cause: str
    failed_reads: int = 0


class OutageLog:
    """The outages of this process's services, each one written once at its start, hourly, and at its end."""

    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        """Start with every service answering.

        Args:
            clock: The seconds the durations are counted in.
        """
        self._clock = clock
        self._outages: dict[str, _Outage] = {}
        # The supervisor's component looks run in a thread of their own.
        self._lock = threading.Lock()

    def silent(self, service: str, exc: BaseException) -> bool:
        """Take a read that failed, and log it when it says something new.

        Args:
            service: The service read (``qbittorrent``).
            exc: What the read raised.

        Returns:
            Whether it is a known outage; ``False`` leaves the exception, unlogged, to the caller.
        """
        cause = outage_cause(exc)
        if cause is None:
            return False
        with self._lock:
            now = self._clock()
            outage = self._outages.get(service)
            if outage is None:
                self._outages[service] = _Outage(since=now, said_at=now, cause=cause, failed_reads=1)
                log.warning("service_outage_started", service=service, cause=cause, error=str(exc))
                return True
            outage.failed_reads += 1
            if cause != outage.cause or now - outage.said_at >= REMIND_EVERY_S:
                outage.cause, outage.said_at = cause, now
                log.warning(
                    "service_outage_lasts",
                    service=service,
                    cause=cause,
                    error=str(exc),
                    lasted_s=int(now - outage.since),
                    failed_reads=outage.failed_reads,
                )
        return True

    def answered(self, service: str) -> None:
        """Take a read that succeeded, and say the end of the outage it closes.

        Args:
            service: The service read.
        """
        with self._lock:
            outage = self._outages.pop(service, None)
            if outage is not None:
                log.warning(
                    "service_outage_ended",
                    service=service,
                    lasted_s=int(self._clock() - outage.since),
                    failed_reads=outage.failed_reads,
                )

    def forget(self) -> None:
        """Forget every outage, unsaid: a test starts with every service answering."""
        with self._lock:
            self._outages.clear()


#: The one log of the process: its readers share it, so an outage they all meet is told once.
OUTAGES: Final = OutageLog()
