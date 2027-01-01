"""What the watcher last read of the downloads under way, over the ``download_reading`` table (migration 061).

The supervisor asks the client for the torrents the wanted rows hold (:class:`DownloadReader`), every
:data:`READ_EVERY_S` while one of them downloads and every :data:`PROOF_APART_S` else, and keeps what it answered. The
queue reads that beside the client's own answer, for the three things one answer cannot say:

- since when a download stands still: the first answer that read it with no transfer and no progress gained since;
- that it was REMOVED from the client: answers in a row without it, :data:`PROOF_APART_S` from the first to the last.
  One is no proof, a torrent just added being listed late, and a client that STARTS lists its torrents bit by bit:
  what tells the two apart is its whole list, and how long it has answered (:class:`DownloadReader`);
- how it stood when the client last answered, while it does not: a silent client proves nothing.

It reads and says. No torrent is paused, resumed, removed or searched again from here: the engine's own readings
(``stall_watch``, the reconciliation's ``absent_since:`` marks and their thirty minutes) decide. A removal read here
only starts the reconciliation's count, which waited for its next pass.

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
from personalscraper.acquire.reconcile import ABSENT_SINCE
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.core.event_bus import EventBus

__all__ = ["DownloadReader", "DownloadReading", "DownloadStanding", "read_again", "standing_of"]

log = get_logger("acquire.download_readings")

#: How often the client is asked while a download is under way: the figure on a screen follows it.
READ_EVERY_S: Final = 10

#: How far apart two answers must be to prove a removal or a standstill: closer, they prove no more than one.
PROOF_APART_S: Final = 60

#: How long a torrent the watcher NEVER read in the client is given before its absence is one: as long as the
#: reconciliation waits, a torrent just added being listed late.
NEVER_LISTED_AFTER_S: Final = 1800

#: How long after it answers again a client may still be loading its torrents: an absence first read then is given
#: :data:`NEVER_LISTED_AFTER_S`, as is one read in a list with nothing in it.
LOADING_S: Final = 300

#: How many torrents a person removes at once, or a tenth of the list if that is more: beyond, an absence that comes
#: with theirs is read as a client still loading.
REMOVED_TOGETHER: Final = 3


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
        removed_at: When an answer :data:`PROOF_APART_S` later lacked it too; ``None`` before.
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
        return self.state, percent, self.said().still_since, self.removed_at is not None

    def said(self) -> DownloadReading:
        """The reading as it is written: a standstill too short to be said has no beginning yet.

        Returns:
            It.
        """
        return replace(self, still_since=None) if self.state == DownloadStanding.RUNNING else self

    def under_way(self) -> bool:
        """Whether its figure may move, or a torrent just added is still to be listed.

        Returns:
            ``True`` for one worth asking again at once.
        """
        if self.progress is None:
            return self.removed_at is None
        return self.progress < 1.0 and self.missed_at is None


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


def read_again(
    info_hash: str, held: DownloadReading | None, item: object | None, now: int, *, loading: bool = False
) -> DownloadReading:
    """Read one torrent again from an answer of the client.

    Args:
        info_hash: The torrent's info hash, lower-case.
        held: What the watcher held of it; ``None`` at its first reading.
        item: The torrent as the client lists it; ``None`` when the answer lacks it.
        now: When the client answered, Unix epoch seconds.
        loading: Whether the client may still be loading its torrents: an absence then takes the longer proof.

    Returns:
        The reading to hold from now on.
    """
    before = held or DownloadReading(info_hash)
    if item is None:
        if before.missed_at is None:
            return replace(before, missed_at=now)
        proof = NEVER_LISTED_AFTER_S if loading or before.answered_at is None else PROOF_APART_S
        early = now - before.missed_at < proof
        return before if before.removed_at is not None or early else replace(before, removed_at=now)
    progress = float(getattr(item, "progress", 0.0) or 0.0)
    state = standing_of(item)
    since: int | None = None
    if state in (DownloadStanding.STILL, DownloadStanding.BROKEN):
        gained = before.progress is None or progress > before.progress
        since = now if before.still_since is None or gained else before.still_since
        if state is DownloadStanding.STILL and now - since < PROOF_APART_S:
            state = DownloadStanding.RUNNING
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
    """Reads the downloads under way, and says when what a screen shows of them moved.

    What it read is held here, and written only when what is said of it changed: a restart loses less than a percent,
    and begins again to count an absence or a standstill not said yet.

    A CLIENT THAT RESTARTS answers before it has loaded its torrents, with a list empty or partial. An absence is
    counted only over answers of a client that has all of them:

    - a silence ends the count, and so does this process's own start: the client may have restarted meanwhile;
    - a list that is not the one of the last answer ends it too: it was still loading;
    - an absence is given :data:`NEVER_LISTED_AFTER_S` instead of :data:`PROOF_APART_S` when it was first read within
      :data:`LOADING_S` of the client answering again, or when the list is empty or lacks many others with it.
    """

    def __init__(
        self,
        open_store: Callable[[], AbstractContextManager[AcquireStore]],
        listed: Callable[[Collection[str]], Mapping[str, object]],
        every: Callable[[], Collection[str]],
        bus: EventBus,
    ) -> None:
        """Hold what it reads and where it says it; nothing is contacted yet.

        Args:
            open_store: Opens the acquire store for one cycle.
            listed: Of some hashes, the torrents the client holds, by lower-case hash; it raises when the client does
                not answer, which proves nothing of any torrent.
            every: The lower-case hash of every torrent the client holds, whoever's; it raises as *listed* does. Asked
                every :data:`READ_EVERY_S`, so that one added by hand is said at once.
            bus: The process's bus.
        """
        self._open_store = open_store
        self._listed = listed
        self._every = every
        self._bus = bus
        self._back_at: int | None = None
        self._whole: frozenset[str] | None = None
        self._loaded: frozenset[str] = frozenset()
        self._loaded_at = 0
        self._silent = False
        self._held: dict[str, DownloadReading] | None = None
        self._asked_at = 0
        self._coming = False
        self._shown: frozenset[str] | None = None
        self._shown_at = 0

    def tick(self, now: float) -> None:
        """Read them if it is time to. It never raises: the next tick reads again.

        Args:
            now: The tick's instant, Unix epoch seconds.
        """
        try:
            moved = self._read(int(now))
            moved = self._holds_new_ones(int(now)) or moved
        except Exception:  # a look never stops the supervisor's loop
            log.exception("acquire.download_readings.failed")
            return
        if moved:
            self._bus.emit(DownloadsMoved(coming=self._coming))

    def _holds_new_ones(self, now: int) -> bool:
        """Whether the client holds a torrent it did not at the last look, whoever added it.

        One added by hand is no request's, so no reading is held of it: « Trackers » said « Rien en cours » until the
        watcher's next poll, a minute away. One that left is not said here: one absent answer proves nothing of it.

        Args:
            now: The instant, Unix epoch seconds.

        Returns:
            Whether one appeared; ``False`` at the first look, between two looks :data:`READ_EVERY_S` apart, and while
            the client does not answer.
        """
        if now - self._shown_at < READ_EVERY_S:
            return False
        self._shown_at = now
        try:
            listed = frozenset(self._every())
        except Exception as exc:  # noqa: BLE001 — a client that does not answer proves nothing of any torrent
            log.debug("acquire.download_readings.client_silent", error=type(exc).__name__)
            return False
        before, self._shown = self._shown, listed
        return before is not None and bool(listed - before)

    def _read(self, now: int) -> bool:
        """Ask the client and hold its answer.

        Args:
            now: The instant, Unix epoch seconds.

        Returns:
            Whether a screen says something else than before; ``_coming`` then says whether what comes changed.
        """
        self._coming = False
        with self._open_store() as store:
            hashes = {
                item.grabbed_hash.lower()
                for item in [*store.wanted.list_grabbed(), *store.wanted.list_fallback_episodes()]
                if item.grabbed_hash
            }
            held = store.download_readings.every() if self._held is None else self._held
        # A TORRENT NEW HERE, OR ONE STILL COMING, is asked at each tick; the others, and a silent client, at leisure.
        at_once = not self._silent and any(one not in held or held[one].under_way() for one in hashes)
        if hashes and not at_once and now - self._asked_at < PROOF_APART_S:
            return False
        self._asked_at = now
        answer: Mapping[str, object] = {}
        whole: frozenset[str] | None = None
        if hashes:
            try:
                # Outside the store: the client can wait out a timeout.
                answer = self._listed(hashes)
                whole = self._whole_list(hashes - answer.keys(), held, now)
            except Exception as exc:  # noqa: BLE001 — a client that does not answer proves nothing of any torrent
                log.info("acquire.download_readings.client_silent", error=type(exc).__name__)
                if self._silent:
                    return False
                with self._open_store() as store:  # when each was last heard of, which no write followed
                    store.download_readings.settle([one.said() for key, one in held.items() if key in hashes])
                self._silent, self._back_at, self._whole = True, None, None
                return True
        spoke, self._silent = self._silent, False
        readings = self._readings(hashes, held, answer, whole, now)
        dropped = held.keys() - hashes
        moved = [one for key, one in readings.items() if key not in held or one.says() != held[key].says()]
        if moved or dropped:
            # THE RECONCILIATION'S FIRST READING, dated from the first answer without it: its second one, thirty
            # minutes later, still decides alone. A torrent back in the client ends that count.
            lost = {one.info_hash: float(one.missed_at or now) for one in moved if one.removed_at is not None}
            back = {one.info_hash for one in moved if (was := held.get(one.info_hash)) is not None and was.removed_at}
            self._coming = bool(back) or any(key not in held or held[key].removed_at is None for key in lost)
            with self._open_store() as store:
                store.download_readings.settle([one.said() for one in moved], dropped)
                counted = store.watch.get_marks(ABSENT_SINCE) if lost else {}
                store.watch.set_marks(
                    ABSENT_SINCE, {key: at for key, at in lost.items() if key not in counted}, delete=back - lost.keys()
                )
        self._held = readings
        return spoke or bool(moved)

    def _whole_list(
        self, missing: Collection[str], held: Mapping[str, DownloadReading], now: int
    ) -> frozenset[str] | None:
        """Every torrent the client holds, for the absences being counted; with none, kept to compare the next with.

        Args:
            missing: The hashes its answer lacks.
            held: What is held of each.
            now: The instant, Unix epoch seconds.

        Returns:
            Their hashes; ``None`` when no absence is counted.
        """
        counted = [one for one in missing if (was := held.get(one)) is None or was.removed_at is None]
        if counted:
            return frozenset(self._every())
        if now - self._loaded_at >= PROOF_APART_S:
            self._loaded, self._loaded_at = frozenset(self._every()), now
        return None

    def _readings(
        self,
        hashes: Collection[str],
        held: Mapping[str, DownloadReading],
        answer: Mapping[str, object],
        whole: frozenset[str] | None,
        now: int,
    ) -> dict[str, DownloadReading]:
        """Read each torrent again, an absence counted only over a client that has loaded its torrents.

        Args:
            hashes: The torrents the rows hold.
            held: What is held of each.
            answer: Those the client listed.
            whole: Every torrent it holds; ``None`` when no absence is counted.
            now: When it answered, Unix epoch seconds.

        Returns:
            The readings, by hash.
        """
        returned, self._back_at = self._back_at is None, now if self._back_at is None else self._back_at
        restarted = returned or (whole is not None and self._whole is not None and whole != self._whole)
        many = max(REMOVED_TOGETHER, len(self._loaded) // 10)
        partial = not whole or len(self._loaded - whole - set(hashes)) > many
        self._whole = whole
        readings: dict[str, DownloadReading] = {}
        for one in hashes:
            was, item = held.get(one), answer.get(one)
            if item is None and was is not None and was.removed_at is None:
                if whole is not None and one in whole:  # it holds it after all: no absence
                    readings[one] = replace(was, missed_at=None)
                    continue
                if restarted:
                    was = replace(was, missed_at=None)
            since = now if was is None or was.missed_at is None else was.missed_at
            loading = partial or since - self._back_at < LOADING_S
            readings[one] = read_again(one, was, item, now, loading=loading)
        return readings
