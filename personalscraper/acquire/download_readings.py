"""What the watcher last read of the downloads under way, over the ``download_reading`` table (migration 061).

The supervisor asks the client, once per watch cycle, for the torrents the wanted rows hold
(:class:`DownloadReader`) and keeps what it answered. The queue reads that beside the client's own answer, for the
three things one answer cannot say:

- since when a download stands still: the first cycle that read it with no transfer and no progress gained since;
- that it was REMOVED from the client: two answers in a row without it. One is no proof, a torrent just added or a
  client that starts not listing it yet;
- how it stood when the client last answered, while it does not: a silent client proves nothing.

It reads and says. No torrent is paused, resumed, removed or searched again from here: the engine's own readings
(``stall_watch``, the reconciliation's ``absent_since:`` marks and their thirty minutes) are apart, and decide.

Reads are lock-free (WAL). Writes use ``BEGIN IMMEDIATE`` via the shared ``_write_tx`` context manager.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Collection, Iterable, Mapping
from contextlib import AbstractContextManager
from dataclasses import astuple, dataclass, fields, replace
from enum import StrEnum
from typing import TYPE_CHECKING, Final

from personalscraper.acquire._stall import _STALLED_STATES
from personalscraper.acquire.events import DownloadsMoved
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.core.event_bus import EventBus

__all__ = ["DownloadReader", "DownloadReading", "DownloadStanding", "read_again", "standing_of"]

log = get_logger("acquire.download_readings")

#: How long a torrent the watcher NEVER read in the client is given before its absence is one: as long as the
#: reconciliation waits, a torrent just added being listed late.
NEVER_LISTED_AFTER_S: Final = 1800


class DownloadStanding(StrEnum):
    """How a download stands, the contract's ``DownloadStanding.state``."""

    RUNNING = "running"
    PAUSED = "paused"
    QUEUED = "queued"
    STILL = "still"
    BROKEN = "broken"
    REMOVED = "removed"


_PAUSED_STATES: Final = frozenset({"pauseddl", "pausedup", "stoppeddl", "stoppedup", "paused", "stopped"})
_QUEUED_STATES: Final = frozenset({"queueddl", "queued", "checkingdl", "checkingresumedata", "check pending", "moving"})


@dataclass(frozen=True)
class DownloadReading:
    """What the watcher holds of one torrent.

    Attributes:
        info_hash: The torrent's info hash, lower-case.
        state: How it stood at the last answer that listed it; ``None`` when none did.
        progress: Its progress then, ``0.0`` to ``1.0``; ``None`` when none did.
        answered_at: When that answer came, Unix epoch seconds.
        still_since: Since when it stands still with no progress gained; ``None`` while it moves.
        missed_at: The first of the answers in a row without it; ``None`` while the client lists it.
        removed_at: When a second answer in a row lacked it too; ``None`` before.
    """

    info_hash: str
    state: str | None = None
    progress: float | None = None
    answered_at: int | None = None
    still_since: int | None = None
    missed_at: int | None = None
    removed_at: int | None = None

    def says(self) -> tuple[object, ...]:
        """What a screen says of it, to tell a reading that moved something from one that moved nothing.

        Returns:
            Its state, its whole percent, since when it stands still and whether it was removed.
        """
        percent = None if self.progress is None else int(self.progress * 100 + 1e-6)
        return self.state, percent, self.still_since, self.removed_at is not None


_COLUMNS: Final = tuple(one.name for one in fields(DownloadReading))


def standing_of(item: object) -> DownloadStanding:
    """Read how a torrent of the client stands.

    Args:
        item: The torrent, as the client gives it.

    Returns:
        Its standing. ``STILL`` for one with nobody to download from: a single reading, dated by the watcher alone.
    """
    if getattr(item, "error_code", None) is not None:
        return DownloadStanding.BROKEN
    state = str(getattr(item, "state", "") or "").strip().lower()
    if state in _PAUSED_STATES:
        return DownloadStanding.PAUSED
    if state in _QUEUED_STATES:
        return DownloadStanding.QUEUED
    still = state in _STALLED_STATES and float(getattr(item, "progress", 1.0) or 0.0) < 1.0
    return DownloadStanding.STILL if still else DownloadStanding.RUNNING


def read_again(info_hash: str, held: DownloadReading | None, item: object | None, now: int) -> DownloadReading:
    """Read one torrent again from an answer of the client.

    Args:
        info_hash: The torrent's info hash, lower-case.
        held: What the watcher held of it; ``None`` at its first reading.
        item: The torrent as the client lists it; ``None`` when the answer lacks it.
        now: When the client answered, Unix epoch seconds.

    Returns:
        The reading to hold from now on.
    """
    before = held or DownloadReading(info_hash)
    if item is None:
        if before.missed_at is None:
            return replace(before, missed_at=now)
        listed = before.answered_at is not None or now - before.missed_at >= NEVER_LISTED_AFTER_S
        return before if before.removed_at is not None or not listed else replace(before, removed_at=now)
    progress = float(getattr(item, "progress", 0.0) or 0.0)
    state = standing_of(item)
    since: int | None = None
    if state in (DownloadStanding.STILL, DownloadStanding.BROKEN):
        gained = before.progress is None or progress > before.progress
        since = now if before.still_since is None or gained else before.still_since
    return DownloadReading(info_hash, state.value, progress, now, since)


class _DownloadReadingsSubStore:
    """Writer + reader for the ``download_reading`` table, bound to the shared ``acquire.db`` connection."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        write_tx: Callable[[sqlite3.Connection], AbstractContextManager[None]],
    ) -> None:
        """Initialise with the shared connection and write-tx context manager.

        Args:
            conn: Shared :class:`sqlite3.Connection` to ``acquire.db``.
            write_tx: The ``_write_tx`` context manager of :mod:`personalscraper.acquire.store`, passed in to avoid a
                circular import.
        """
        self._conn = conn
        self._write_tx = write_tx

    def every(self) -> dict[str, DownloadReading]:
        """Read every torrent the watcher holds a reading of.

        Returns:
            The readings, by lower-case hash.
        """
        rows = self._conn.execute(f"SELECT {', '.join(_COLUMNS)} FROM download_reading").fetchall()  # noqa: S608
        return {row[0]: DownloadReading(*tuple(row)) for row in rows}

    def get(self, info_hash: str) -> DownloadReading | None:
        """Read one torrent's reading.

        Args:
            info_hash: Its info hash, in any letter case.

        Returns:
            The reading; ``None`` when the watcher holds none.
        """
        row = self._conn.execute(
            f"SELECT {', '.join(_COLUMNS)} FROM download_reading WHERE info_hash = ?",  # noqa: S608
            (info_hash.lower(),),
        ).fetchone()
        return DownloadReading(*tuple(row)) if row else None

    def settle(self, readings: Iterable[DownloadReading], dropped: Collection[str] = ()) -> None:
        """Write a cycle's readings and drop those no row holds any more, in one transaction.

        Args:
            readings: The readings to hold.
            dropped: The hashes to forget.
        """
        rows = [astuple(one) for one in readings]
        if not rows and not dropped:
            return
        with self._write_tx(self._conn):
            self._conn.executemany("DELETE FROM download_reading WHERE info_hash = ?", [(one,) for one in dropped])
            self._conn.executemany(
                f"INSERT OR REPLACE INTO download_reading ({', '.join(_COLUMNS)}) "  # noqa: S608
                f"VALUES ({', '.join('?' for _ in _COLUMNS)})",
                rows,
            )


class DownloadReader:
    """Reads the downloads under way once per watch cycle, and says when what a screen shows of them moved."""

    def __init__(
        self,
        open_store: Callable[[], AbstractContextManager[AcquireStore]],
        listed: Callable[[Collection[str]], Mapping[str, object]],
        bus: EventBus,
    ) -> None:
        """Hold what it reads and where it says it; nothing is contacted yet.

        Args:
            open_store: Opens the acquire store for one cycle.
            listed: Of some hashes, the torrents the client holds, by lower-case hash; it raises when the client does
                not answer, which proves nothing of any torrent.
            bus: The process's bus.
        """
        self._open_store = open_store
        self._listed = listed
        self._bus = bus
        self._silent = False

    def tick(self, now: float) -> None:
        """Read them once. It never raises: the next cycle reads again.

        Args:
            now: The cycle's instant, Unix epoch seconds.
        """
        try:
            moved = self._read(int(now))
        except Exception:  # a look never stops the supervisor's loop
            log.exception("acquire.download_readings.failed")
            return
        if moved:
            self._bus.emit(DownloadsMoved())

    def _read(self, now: int) -> bool:
        """Ask the client and hold its answer.

        Args:
            now: The instant, Unix epoch seconds.

        Returns:
            Whether a screen says something else than before.
        """
        with self._open_store() as store:
            hashes = {
                item.grabbed_hash.lower()
                for item in [*store.wanted.list_grabbed(), *store.wanted.list_fallback_episodes()]
                if item.grabbed_hash
            }
            held = store.download_readings.every()
        answer: Mapping[str, object] = {}
        if hashes:
            try:
                # Outside the store: the client can wait out a timeout.
                answer = self._listed(hashes)
            except Exception as exc:  # noqa: BLE001 — a client that does not answer proves nothing of any torrent
                log.info("acquire.download_readings.client_silent", error=type(exc).__name__)
                first, self._silent = not self._silent, True
                return first
        spoke, self._silent = self._silent, False
        readings = {one: read_again(one, held.get(one), answer.get(one), now) for one in hashes}
        dropped = held.keys() - hashes
        with self._open_store() as store:
            store.download_readings.settle([one for key, one in readings.items() if one != held.get(key)], dropped)
        return spoke or any(key not in held or one.says() != held[key].says() for key, one in readings.items())
