"""What a filing is doing while its copy runs: the bytes copied, the time left, a stall.

The copy itself is untouched. rsync is asked to say its own progress (``--info=progress2``) on a pipe
this module reads: no second look at either disk, nothing between rsync and the bytes it writes. The
command, its timeout, its kill and its exit code stay :mod:`personalscraper.dispatch._transfer`'s.

What is read goes to a board (:class:`FilingBoard`) an application layer hands in with
:func:`reporting_filings`, then to the bus as one ``FilingProgressed``. Like
:mod:`personalscraper.dispatch.filing_signal`, everything goes through the context: the moves have
nothing to say about it, and a dispatch nobody watches runs exactly as it did before, its rsync command
included. The rate is bounded (:data:`MIN_INTERVAL_S`), a change of state being said at once.

Nothing here may cost a copy: a board that fails is logged and the copy goes on, and the pipe is drained
to its end whatever happens to what is read from it, since a full pipe would block rsync.
"""

from __future__ import annotations

import contextvars
import os
import re
import select
import subprocess
import threading
import time
import unicodedata
from collections import deque
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from enum import StrEnum
from functools import lru_cache
from pathlib import Path
from typing import Final, Protocol

from personalscraper.core.event_bus import EventBus
from personalscraper.dispatch.events import FilingProgressed
from personalscraper.logger import get_logger
from personalscraper.verify.unplaced import is_unplaced

__all__ = [
    "CopyMeter",
    "FilingBoard",
    "FilingProgress",
    "FilingState",
    "announce_copied",
    "announce_destination",
    "announce_turn",
    "following_item",
    "reading_copy",
    "reporting_filings",
    "rsync_appends",
]

log = get_logger("dispatcher.filing_progress")

#: Between two reports of one copy that only moved on: the interface reads again on each.
MIN_INTERVAL_S: Final = 10.0
#: The same while a copy has just begun: a film copied in under ten seconds was at 0 % until it was whole.
FIRST_INTERVAL_S: Final = 2.0
#: How long a copy counts as just begun.
JUST_BEGUN_S: Final = 20.0
#: A copy whose byte count has not moved for that long is stalled. The disks write through macFUSE, whose
#: flushes hold a write for seconds, never for a minute.
STALL_AFTER_S: Final = 60.0
#: No time left is said before the rate was measured over that long: a disk's cache takes the first
#: gigabytes far faster than the disk does.
ETA_AFTER_S: Final = 30.0
#: The time left is founded on the rate of that last stretch.
ETA_WINDOW_S: Final = 120.0
#: How far past the bytes it checks again rsync's count may run while its receiver still reads them: what the
#: pipes between its two sides hold. Measured at a tenth of a megabyte, taken wide.
_LEAD_BYTES: Final = 4 * 1024 * 1024
#: How often the reader looks at its clock while rsync says nothing.
_TICK_S: Final = 1.0
#: How long the end of a copy waits for its reader, past which the reader is left behind, silenced.
_JOIN_S: Final = 5.0
#: What is kept of an output line not ended yet.
_TAIL_CHARS: Final = 256

#: The first figure of an ``--info=progress2`` line, grouped by the locale: ``  5.341.184  28%  4,61MB/s``.
#: rsync 3.5 writes its unit after it: ``  5,341,184B  28%   4.61MB/s``.
_PROGRESS: Final = re.compile(r"^[ \t]*(\d[\d.,'   ]*?)B?[ \t]+\d{1,3}%[ \t]", re.MULTILINE)
#: The first line of the rsync that knows ``--info``; macOS's own is « openrsync ».
_VERSION: Final = re.compile(r"^rsync\s+version\s+v?(\d+)\.(\d+)")
#: The first rsync with ``--info=progress2``.
_FIRST_WITH_PROGRESS: Final = (3, 1)
#: The first rsync with ``--append-verify``.
_FIRST_WITH_APPEND: Final = (3, 0)


class FilingState(StrEnum):
    """What a filing is doing."""

    #: Another filing holds the destination disk.
    WAITING = "waiting"
    #: An interrupted copy is taken up again: what it left is checked before anything new is written.
    RESUMING = "resuming"
    COPYING = "copying"
    #: No byte was copied for :data:`STALL_AFTER_S`.
    STALLED = "stalled"
    #: Every byte is there: the copy is checked, put in place, and the library brought up to date.
    FINISHING = "finishing"


@dataclass(frozen=True)
class FilingProgress:
    """Where one filing stands.

    Attributes:
        item: The staged folder's name.
        disk: The destination disk's id.
        folder: The destination folder, relative to the disk's root.
        state: What it is doing.
        since: Since when, epoch seconds; for a stall, when the last byte was copied.
        arrived_at: When its destination was known, epoch seconds: its rank among those waiting for a disk.
        bytes_done: The bytes copied; ``None`` when the copy cannot say it.
        bytes_total: The bytes to copy.
        eta_s: The seconds left at the rate measured; ``None`` while nothing founds it.
        position: Its rank in the queue: of the run that files several media one after the other, or of those
            that wait for its disk; ``None`` when it is alone.
        queue_length: How many that queue holds.
    """

    item: str
    disk: str
    folder: str
    state: FilingState
    since: float
    arrived_at: float
    bytes_done: int | None = None
    bytes_total: int | None = None
    eta_s: int | None = None
    position: int | None = None
    queue_length: int | None = None


class FilingBoard(Protocol):
    """Where the reports are kept for whoever reads them; one filing at a time."""

    def write(self, progress: FilingProgress) -> None:
        """Keep a report in place of the one before.

        Args:
            progress: Where the filing stands.
        """
        ...

    def clear(self) -> None:
        """Forget the report: nothing is being filed."""
        ...


class CopyMeter:
    """Turns what one rsync says into a state, a byte count and a time left.

    A resumed rsync counts the start of a cut file as it checks it, on the fast source; its receiver reads the
    same bytes again from the slow disk before one is written. Its figures say nothing of the copy until they
    pass what was kept. When what was kept turns out wrong, it sends those files a second time, whole, and
    counts them again on top of the total.
    """

    def __init__(
        self,
        total: int,
        *,
        already: int = 0,
        kept: int = 0,
        cut: int = 0,
        resuming: bool = False,
        clock: Callable[[], float],
    ) -> None:
        """Start the measure of one copy.

        Args:
            total: The bytes of the source.
            already: The bytes of the files an interrupted copy left whole: rsync skips them and never counts them.
            kept: The bytes the files it left cut hold: rsync counts them while it checks them.
            cut: The whole size of those files.
            resuming: Whether an interrupted copy is taken up again.
            clock: The time, in seconds.
        """
        self._total = total
        self._already = min(already, total)
        self._kept = kept
        self._cut = cut
        self._said = 0
        self._clock = clock
        self._tail = ""
        now = clock()
        self.state = FilingState.RESUMING if resuming else FilingState.COPYING
        self.since = now
        self.done = min(self._already + kept, total)
        self._moved_at = now
        self._samples: deque[tuple[float, int]] = deque()

    def hear(self, text: str) -> None:
        """Take a piece of rsync's output, cut anywhere.

        Args:
            text: The piece.
        """
        lines = (self._tail + text).replace("\r", "\n")
        said = _PROGRESS.findall(lines)
        # The last line may go on in the next piece; one heard twice says the same figure.
        self._tail = lines.rsplit("\n", 1)[-1][-_TAIL_CHARS:]
        if not said:
            return
        figure = int(re.sub(r"\D", "", said[-1]))
        if figure <= self._said:
            return
        self._said = figure
        if self.state is FilingState.RESUMING and self._kept and figure <= self._kept + _LEAD_BYTES:
            return
        done = self._already + figure
        if done > self._total:
            # Past the total, the files that were cut are copied again: all of them but what the excess counts.
            done = min(self._total - self._cut + (done - self._total), self._total)
        if done == self.done:
            return
        now = self._clock()
        if self.state is not FilingState.COPYING:
            # What was checked, or the silence that ends, is no copying time: the rate starts again.
            self._samples.clear()
            self.state = FilingState.COPYING
            self.since = now
        self.done = done
        self._moved_at = now
        self._samples.append((now, done))

    def look(self) -> None:
        """Let the time say what rsync does not: a copy that no longer moves, one that is over."""
        if self._total > 0 and self.done >= self._total:
            if self.state is not FilingState.FINISHING:
                self.state = FilingState.FINISHING
                self.since = self._clock()
        elif self.state is FilingState.COPYING and self._clock() - self._moved_at >= STALL_AFTER_S:
            self.state = FilingState.STALLED
            self.since = self._moved_at

    @property
    def eta_s(self) -> int | None:
        """The seconds left at the rate of the last stretch.

        Returns:
            Them; ``None`` while the rate was not measured long enough, or when the copy does not move.
        """
        if self.state is not FilingState.COPYING or not self._samples:
            return None
        newest = self._samples[-1][0]
        while len(self._samples) > 2 and newest - self._samples[1][0] >= ETA_WINDOW_S:
            self._samples.popleft()
        began, first = self._samples[0]
        copied = self.done - first
        if newest - began < ETA_AFTER_S or copied <= 0:
            return None
        # The time since the last byte was heard counts against the rate: a copy that slows down says more.
        return round((self._total - self.done) * (self._clock() - began) / copied)


class _Reports:
    """The board of a dispatch, and the turn of the item it files."""

    def __init__(self, board: FilingBoard) -> None:
        """Bind the board.

        Args:
            board: Where the reports are kept.
        """
        self.board = board
        self.turn: tuple[int, int] | None = None

    def clear(self) -> None:
        """Forget the last report; never raises."""
        try:
            self.board.clear()
        except Exception:  # the filing is over whatever its report says
            log.warning("dispatch.filing_report_not_cleared", exc_info=True)


class _Filing:
    """One item's filing: its last report, given to the board then to the bus."""

    def __init__(self, reports: _Reports, item: str, bus: EventBus) -> None:
        """Follow one item.

        Args:
            reports: Where its reports go.
            item: The staged folder's name.
            bus: The dispatch's bus.
        """
        self._reports = reports
        self._item = item
        self._bus = bus
        self._last: FilingProgress | None = None
        self._said_at = 0.0
        # Since when it is in its state, on the monotonic clock.
        self._began_at = time.monotonic()

    def destined(self, disk: str, folder: str, *, waits: bool, total: int) -> None:
        """Say where the item goes, before a byte is written, then that its wait for the disk is over.

        Args:
            disk: The destination disk's id.
            folder: The destination folder, relative to the disk's root.
            waits: Whether another filing holds the disk.
            total: The bytes to copy.
        """
        now = time.time()
        if self._last is not None:
            self.move(FilingState.COPYING, since=now, done=0, total=total, eta_s=None)
            return
        position, queue_length = self._reports.turn or (None, None)
        self._say(
            FilingProgress(
                item=self._item,
                disk=disk,
                folder=folder,
                state=FilingState.WAITING if waits else FilingState.COPYING,
                since=now,
                arrived_at=now,
                bytes_done=0,
                bytes_total=total,
                position=position,
                queue_length=queue_length,
            )
        )

    def move(self, state: FilingState, *, since: float, done: int | None, total: int, eta_s: int | None) -> None:
        """Say where the copy stands, unless it was just said.

        Called by the thread that copies before and after its rsync, by the reader in between: never by both
        at once.

        Args:
            state: What it is doing.
            since: Since when.
            done: The bytes copied; ``None`` when the copy cannot say it.
            total: The bytes to copy.
            eta_s: The seconds left, when something founds them.
        """
        last = self._last
        if last is None:
            return
        now = time.monotonic()
        interval = MIN_INTERVAL_S if now - self._began_at >= JUST_BEGUN_S else min(FIRST_INTERVAL_S, MIN_INTERVAL_S)
        if state is last.state and (done == last.bytes_done or now - self._said_at < interval):
            return
        if state is not last.state:
            self._began_at = now
        self._say(replace(last, state=state, since=since, bytes_done=done, bytes_total=total, eta_s=eta_s))

    def copied(self) -> None:
        """Say every byte is there."""
        last = self._last
        if last is not None:
            total = last.bytes_total or 0
            self.move(FilingState.FINISHING, since=time.time(), done=total, total=total, eta_s=None)

    def _say(self, progress: FilingProgress) -> None:
        """Give a report to the board, then to the bus: whoever hears the event reads the report.

        Args:
            progress: The report.
        """
        self._last = progress
        self._said_at = time.monotonic()
        try:
            self._reports.board.write(progress)
        except Exception:  # a report never costs the copy it speaks of
            log.warning("dispatch.filing_report_failed", item=progress.item, exc_info=True)
            return
        self._bus.emit(
            FilingProgressed(
                item=progress.item,
                disk=progress.disk,
                state=progress.state.value,
                bytes_done=progress.bytes_done,
                bytes_total=progress.bytes_total,
            )
        )


_REPORTS: ContextVar[_Reports | None] = ContextVar("filing_reports", default=None)
_FILING: ContextVar[_Filing | None] = ContextVar("filing_followed", default=None)


@contextmanager
def reporting_filings(board: FilingBoard) -> Iterator[None]:
    """Have every filing of the block reported to *board*, which is left empty at the end.

    Args:
        board: Where the reports are kept.

    Yields:
        Once, the board in place.
    """
    reports = _Reports(board)
    # What a worker killed mid-copy left says nothing of this dispatch.
    reports.clear()
    token = _REPORTS.set(reports)
    try:
        yield
    finally:
        _REPORTS.reset(token)
        reports.clear()


def announce_turn(position: int, queue_length: int) -> None:
    """Say which item of a run that files several is being filed.

    Args:
        position: Its rank, from 1.
        queue_length: How many the run files.
    """
    reports = _REPORTS.get()
    if reports is not None:
        reports.turn = (position, queue_length)


@contextmanager
def following_item(item: str, bus: EventBus) -> Iterator[Callable[[], None]]:
    """Follow one item's filing within the block, when a board is in place.

    Args:
        item: The staged folder's name.
        bus: The dispatch's bus.

    Yields:
        What the block calls once the item is filed: its report still says it finishes, until the board is
        cleared or the next item takes its place. An item that was not filed leaves no report.
    """
    kept = threading.Event()
    reports = _REPORTS.get()
    if reports is None:
        yield kept.set
        return
    token = _FILING.set(_Filing(reports, item, bus))
    try:
        yield kept.set
    finally:
        _FILING.reset(token)
        if not kept.is_set():
            reports.clear()


def announce_destination(disk: str, folder: str, *, total: int, waits: bool) -> None:
    """Say where the item followed goes, before a byte is written; again once its wait for the disk is over.

    Args:
        disk: The destination disk's id.
        folder: The destination folder, relative to the disk's root.
        total: The bytes to copy.
        waits: Whether another filing holds the disk.
    """
    filing = _FILING.get()
    if filing is not None:
        filing.destined(disk, folder, waits=waits, total=total)


def announce_copied() -> None:
    """Say the copy of the item followed succeeded: what is left is to check it and put it in place."""
    filing = _FILING.get()
    if filing is not None:
        filing.copied()


@lru_cache(maxsize=1)
def _rsync_says_progress() -> bool:
    """Whether the ``rsync`` in use knows ``--info=progress2``: an unknown option would refuse the copy.

    Returns:
        ``False`` for macOS's own openrsync, an older rsync, and one that does not say its version.
    """
    return _rsync_is_at_least(_FIRST_WITH_PROGRESS) is True


def rsync_appends() -> bool:
    """Whether the ``rsync`` in use knows ``--append-verify``, which takes an interrupted copy up again.

    Returns:
        ``False`` for macOS's own openrsync and an older rsync; ``True`` when it did not answer: a copy is not started
        over on a slow machine.
    """
    return _rsync_is_at_least(_FIRST_WITH_APPEND) is not False


def _rsync_is_at_least(wanted: tuple[int, int]) -> bool | None:
    """Whether the ``rsync`` in use is of a version, or a later one.

    Args:
        wanted: The version.

    Returns:
        ``False`` for macOS's own openrsync, and one that does not say its version; ``None`` when it did not answer.
    """
    try:
        said = subprocess.run(["rsync", "--version"], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    version = _VERSION.match(said)
    return version is not None and (int(version[1]), int(version[2])) >= wanted


def _sizes(folder: Path) -> dict[str, int]:
    """The size of every file of a tree, by its path relative to it, its accents in one form.

    A disk may spell an accent otherwise than the staging does (:mod:`personalscraper.core.path_forms`): two
    spellings of one file are one key.

    Args:
        folder: The tree; one that does not exist holds nothing.

    Returns:
        The sizes; an entry that cannot be read, and a link, are left out.
    """
    sizes: dict[str, int] = {}
    for base, _dirs, names in os.walk(folder):
        for name in names:
            path = Path(base) / name
            try:
                if not path.is_symlink():
                    sizes[unicodedata.normalize("NFC", str(path.relative_to(folder)))] = path.stat().st_size
            except OSError:
                continue
    return sizes


class _CopyReader:
    """Reads one rsync's progress from a pipe, on its own thread, and drains it to the end."""

    def __init__(self, filing: _Filing, meter: CopyMeter, total: int) -> None:
        """Open the pipe and start reading it.

        Args:
            filing: The filing the copy is of.
            meter: The copy's measure.
            total: The bytes to copy.

        Raises:
            OSError: No pipe could be opened.
            RuntimeError: No thread could be started; the pipe is closed.
        """
        self._filing = filing
        self._meter = meter
        self._total = total
        self._over = threading.Event()
        self._read_end, self.write_end = os.pipe()
        # In the caller's context, so that its events carry the run's correlation id.
        self._thread = threading.Thread(
            target=contextvars.copy_context().run, args=(self._drain,), daemon=True, name="filing-progress"
        )
        try:
            self._thread.start()
        except RuntimeError:
            os.close(self._read_end)
            os.close(self.write_end)
            raise

    def close(self) -> None:
        """End the reading once rsync is gone."""
        self._over.set()
        os.close(self.write_end)
        self._thread.join(timeout=_JOIN_S)
        if self._thread.is_alive():
            # Held by a board that does not answer: it ends on its own, its pipe with the process.
            log.warning("dispatch.copy_reader_left_behind")
        else:
            os.close(self._read_end)

    def _drain(self) -> None:
        """Read until rsync closes its end, reporting on the way."""
        while True:
            try:
                ready = select.select([self._read_end], [], [], _TICK_S)[0]
                piece = os.read(self._read_end, 65536) if ready else None
            except OSError:
                return
            if piece == b"" or (piece is None and self._over.is_set()):
                return
            try:
                if piece:
                    self._meter.hear(piece.decode("utf-8", errors="replace"))
                self._report()
            except Exception:  # the pipe is drained whatever is read from it
                log.warning("dispatch.copy_progress_unread", exc_info=True)

    def _report(self) -> None:
        """Report where the copy stands, unless it is over: its end is the caller's to say."""
        self._meter.look()
        if not self._over.is_set():
            self._filing.move(
                self._meter.state,
                since=self._meter.since,
                done=self._meter.done,
                total=self._total,
                eta_s=self._meter.eta_s,
            )


def _reader_for(
    filing: _Filing, source: Path, dest: Path, *, resume: bool, leave: frozenset[Path] = frozenset()
) -> _CopyReader | None:
    """Say the copy begins, and open what reads its progress.

    Args:
        filing: The filing the copy is of.
        source: What is copied.
        dest: Where; read only for what an interrupted copy left there.
        resume: Whether an interrupted copy is taken up again.
        leave: What is not copied, by path below *source*.

    Returns:
        The reader; ``None`` when the rsync in use cannot say its progress, or no pipe could be opened: the
        copy then runs as if nobody followed it, and its report says the bytes copied are not known.
    """
    # Both spelled as :func:`_sizes` spells them.
    skipped = {Path(unicodedata.normalize("NFC", str(path))) for path in leave}
    wanted = {path: size for path, size in _sizes(source).items() if not is_unplaced(Path(path), skipped)}
    total = sum(wanted.values())
    try:
        if _rsync_says_progress():
            left = _sizes(dest) if resume else {}
            already = sum(size for path, size in left.items() if wanted.get(path) == size)
            cut = [path for path, size in left.items() if 0 < size < wanted.get(path, 0)]
            meter = CopyMeter(
                total,
                already=already,
                kept=sum(left[path] for path in cut),
                cut=sum(wanted[path] for path in cut),
                resuming=resume,
                clock=time.time,
            )
            filing.move(meter.state, since=meter.since, done=meter.done, total=total, eta_s=None)
            return _CopyReader(filing, meter, total)
    except (OSError, RuntimeError):
        log.warning("dispatch.copy_progress_unavailable", source=source.name, exc_info=True)
    filing.move(FilingState.COPYING, since=time.time(), done=None, total=total, eta_s=None)
    return None


@contextmanager
def reading_copy(
    cmd: list[str], source: Path, dest: Path, *, resume: bool = False, leave: frozenset[Path] = frozenset()
) -> Iterator[tuple[list[str], int]]:
    """Have one rsync's progress read while it runs, when the filing it is of is followed.

    Args:
        cmd: The rsync command.
        source: What it copies.
        dest: Where.
        resume: Whether it takes an interrupted copy up again.
        leave: What it does not copy, by path below *source*.

    Yields:
        The command to run and what to give it as ``stdout``: *cmd* itself and ``subprocess.PIPE`` when
        nobody follows, *cmd* asking rsync for its progress and the pipe it is read from otherwise.
    """
    filing = _FILING.get()
    reader = None if filing is None else _reader_for(filing, source, dest, resume=resume, leave=leave)
    if reader is None:
        yield cmd, subprocess.PIPE
        return
    try:
        yield [cmd[0], "--info=progress2", *cmd[1:]], reader.write_end
    finally:
        reader.close()
