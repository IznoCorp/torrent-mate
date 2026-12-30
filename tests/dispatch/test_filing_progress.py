"""The progress of a filing: what one rsync says turned into facts, and a copy that never pays for being read.

The meter is read against the lines rsync 3.4.1 and 3.5 write (their figures grouped by the locale). The
copies below are real rsyncs over small trees on ``tmp_path``.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from personalscraper.core.event_bus import EventBus
from personalscraper.dispatch import _transfer, _tv, filing_progress
from personalscraper.dispatch.events import FilingProgressed
from personalscraper.dispatch.filing_progress import (
    CopyMeter,
    FilingProgress,
    FilingState,
    announce_destination,
    announce_turn,
    following_item,
    reporting_filings,
)
from personalscraper.indexer._fs_capability import NTFS_MACFUSE

_MIB = 1024 * 1024
_GIB = 1024 * _MIB


class _Clock:
    """A clock the test moves.

    Attributes:
        now: The time it reads.
    """

    def __init__(self) -> None:
        """Start at 1000 s."""
        self.now = 1000.0

    def __call__(self) -> float:
        """Read it.

        Returns:
            The time.
        """
        return self.now


class _Board:
    """A board that keeps every report.

    Attributes:
        written: The reports, oldest first.
        cleared: How many times it was cleared.
        shown: The report standing now.
    """

    def __init__(self) -> None:
        """Hold nothing."""
        self.written: list[FilingProgress] = []
        self.cleared = 0
        self.shown: FilingProgress | None = None

    def write(self, progress: FilingProgress) -> None:
        """Keep a report.

        Args:
            progress: The report.
        """
        self.written.append(progress)
        self.shown = progress

    def clear(self) -> None:
        """Forget the standing report."""
        self.cleared += 1
        self.shown = None


@pytest.fixture
def clock() -> _Clock:
    """A clock at rest.

    Returns:
        It.
    """
    return _Clock()


@pytest.fixture(autouse=True)
def _forget_the_rsync() -> Iterator[None]:
    """Ask the rsync in use for its version anew in each test.

    Yields:
        Once.
    """
    # Held here: a test may replace the function, and its patch is undone after this one.
    asked = filing_progress._rsync_says_progress
    asked.cache_clear()
    yield
    asked.cache_clear()


# ── The meter ──


@pytest.mark.parametrize(
    "line",
    [
        "\r      5.341.184  28%    4,61MB/s    0:00:02 ",
        "\r      5,341,184  28%    4.61MB/s    0:00:02 ",
        "\r      5341184  28%    4.61MB/s    0:00:02 ",
        "\r      5 341 184  28%    4,61MB/s    0:00:02 ",
        "\r      5'341'184  28%    4.61MB/s    0:00:02 (xfr#1, to-chk=0/2)\n",
        "\r      5,341,184B  28%   4.61MB/s    0:00:02 ",
    ],
)
def test_the_bytes_are_read_whatever_the_locale_groups_them_by(clock: _Clock, line: str) -> None:
    """The digits alone are the figure: a French rsync writes ``5.341.184``, rsync 3.5 ``5,341,184B``."""
    meter = CopyMeter(18 * _MIB, clock=clock)

    meter.hear(line)

    assert (meter.done, meter.state) == (5_341_184, FilingState.COPYING)


def test_a_line_cut_between_two_reads_is_read_once_whole(clock: _Clock) -> None:
    """A pipe gives what it holds: a line cut mid-figure is never read as a smaller one."""
    meter = CopyMeter(18 * _MIB, clock=clock)

    meter.hear("\r      5.341.1")
    assert meter.done == 0
    meter.hear("84  28%    4,61MB/s    0:00:02 ")

    assert meter.done == 5_341_184


def test_a_line_that_is_no_progress_says_nothing(clock: _Clock) -> None:
    """A warning or a file's name on the output moves nothing."""
    meter = CopyMeter(18 * _MIB, clock=clock)

    meter.hear("rsync: warning 42% of something\n./\nfilm 12 34%off.mkv\n")

    assert meter.done == 0


def test_a_resumed_copy_counts_what_was_already_there(clock: _Clock) -> None:
    """A resumed rsync never counts the files it skips: they are added, and the first figure ends the check."""
    meter = CopyMeter(18 * _MIB, already=6 * _MIB, resuming=True, clock=clock)
    clock.now += 300
    meter.look()
    # A long check of what is there is no stall.
    assert (meter.state, meter.done, meter.eta_s) == (FilingState.RESUMING, 6 * _MIB, None)

    meter.hear("\r      5.341.184  28%    4,61MB/s    0:00:02 ")

    assert (meter.state, meter.done) == (FilingState.COPYING, 6 * _MIB + 5_341_184)


def test_the_check_of_what_is_already_there_is_neither_a_copy_nor_a_stall(clock: _Clock) -> None:
    """The rsync counts a kept start as it reads it on the fast source, then waits for the slow disk to read it too."""
    meter = CopyMeter(40 * _GIB, kept=30 * _GIB, cut=40 * _GIB, resuming=True, clock=clock)
    assert (meter.state, meter.done) == (FilingState.RESUMING, 30 * _GIB)

    # The source is read in seconds, a little of the missing end fills the pipes, then nothing for minutes.
    for figure in (6 * _GIB, 20 * _GIB, 30 * _GIB + 98_304):
        clock.now += 1
        _say(meter, figure)
        assert (meter.state, meter.done, meter.eta_s) == (FilingState.RESUMING, 30 * _GIB, None)
    clock.now += 270
    meter.look()
    assert meter.state is FilingState.RESUMING

    # The check over, the missing end is copied, and only that founds the time left.
    for second in range(1, 41):
        clock.now += 1
        _say(meter, 30 * _GIB + second * 100 * _MIB)
    assert (meter.state, meter.done) == (FilingState.COPYING, 30 * _GIB + 4000 * _MIB)
    assert meter.eta_s == pytest.approx((10 * _GIB - 4000 * _MIB) / (100 * _MIB), rel=0.05)


def test_a_copy_that_missed_almost_nothing_is_checking_until_rsync_ends(clock: _Clock) -> None:
    """The source sends the last bytes at once, long before the disk has checked the ones it holds."""
    meter = CopyMeter(4 * _GIB, kept=4 * _GIB - 1000, cut=4 * _GIB, resuming=True, clock=clock)

    _say(meter, 4 * _GIB)

    assert meter.state is FilingState.RESUMING


def test_a_kept_start_found_wrong_is_copied_again_and_said_so(clock: _Clock) -> None:
    """The file is sent whole, counted on top of the total: the copy goes back, moves on, can stall, and ends."""
    meter = CopyMeter(12 * _GIB, already=4 * _GIB, kept=6 * _GIB, cut=8 * _GIB, resuming=True, clock=clock)
    _say(meter, 7 * _GIB)
    _say(meter, 8 * _GIB)
    assert (meter.state, meter.done) == (FilingState.FINISHING, 12 * _GIB)

    clock.now += 1
    _say(meter, 9 * _GIB)
    assert (meter.state, meter.done) == (FilingState.COPYING, 5 * _GIB)

    clock.now += 60
    meter.look()
    assert meter.state is FilingState.STALLED

    _say(meter, 16 * _GIB)
    assert (meter.state, meter.done) == (FilingState.FINISHING, 12 * _GIB)


def _say(meter: CopyMeter, done: int) -> None:
    """Have rsync say a figure.

    Args:
        meter: The meter.
        done: The bytes.
    """
    meter.hear(f"\r  {done}  1%    1.00MB/s    0:00:01 ")
    meter.look()


def test_no_time_left_is_said_before_the_rate_was_measured(clock: _Clock) -> None:
    """Under thirty seconds of figures nothing founds an estimate; past them the rate does."""
    meter = CopyMeter(10 * _GIB, clock=clock)
    for second in range(30):
        clock.now += 1
        _say(meter, (second + 1) * 10 * _MIB)
        assert meter.eta_s is None

    clock.now += 1
    _say(meter, 31 * 10 * _MIB)

    # 10 MiB a second, over what is left.
    assert meter.eta_s == round((10 * _GIB - 310 * _MIB) / (10 * _MIB))


def test_the_time_left_follows_the_last_stretch_not_the_whole_copy(clock: _Clock) -> None:
    """A disk fast at first, its cache filling, then ten times slower: the estimate forgets the start."""
    meter = CopyMeter(100 * _GIB, clock=clock)
    done = 0
    for rate, seconds in ((100 * _MIB, 60), (10 * _MIB, 300)):
        for _ in range(seconds):
            clock.now += 1
            done += rate
            _say(meter, done)

    assert meter.eta_s == pytest.approx((100 * _GIB - done) / (10 * _MIB), rel=0.02)


def test_a_copy_that_no_longer_moves_is_stalled_since_its_last_byte_and_estimates_nothing(clock: _Clock) -> None:
    """A minute with no byte: stalled, dated from the last one; a byte later it copies again, unfounded at first."""
    meter = CopyMeter(10 * _GIB, clock=clock)
    for second in range(40):
        clock.now += 1
        _say(meter, (second + 1) * 10 * _MIB)
    last = clock.now
    clock.now += 59
    _say(meter, 400 * _MIB)
    assert meter.state is FilingState.COPYING

    clock.now += 1
    _say(meter, 400 * _MIB)
    assert (meter.state, meter.since, meter.eta_s) == (FilingState.STALLED, last, None)

    clock.now += 5
    _say(meter, 410 * _MIB)
    assert (meter.state, meter.since, meter.eta_s) == (FilingState.COPYING, clock.now, None)


def test_a_copy_whose_every_byte_is_there_finishes(clock: _Clock) -> None:
    """At the total it is no copy that stalls while the disk flushes: it finishes."""
    meter = CopyMeter(4 * _MIB, clock=clock)
    _say(meter, 4 * _MIB)
    clock.now += 600
    meter.look()

    assert (meter.state, meter.done) == (FilingState.FINISHING, 4 * _MIB)


def test_a_file_is_the_same_whichever_way_its_accents_are_spelt(tmp_path: Path) -> None:
    """A disk may give back an accented letter in two characters: what it holds of the film still counts."""
    composed = _tree(tmp_path / "a", {"Caf\u00e9.mkv": 5})
    decomposed = _tree(tmp_path / "b", {"Cafe\u0301.mkv": 5})

    assert filing_progress._sizes(composed) == filing_progress._sizes(decomposed)


# ── A real rsync ──


def _tree(root: Path, sizes: dict[str, int]) -> Path:
    """Write a small tree.

    Args:
        root: Its root.
        sizes: Each file's size.

    Returns:
        The root.
    """
    for name, size in sizes.items():
        file = root / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(bytes(size))
    return root


def _slowed(monkeypatch: pytest.MonkeyPatch) -> None:
    """Have rsync write some four megabytes a second, and every figure it says reported.

    Args:
        monkeypatch: Pytest's patcher.
    """
    real = _transfer._build_rsync_cmd

    def build(*args: object, **kwargs: object) -> list[str]:
        cmd = real(*args, **kwargs)  # type: ignore[arg-type] — passed through
        return [cmd[0], "--bwlimit=4000", *cmd[1:]]

    monkeypatch.setattr(_transfer, "_build_rsync_cmd", build)
    monkeypatch.setattr(filing_progress, "MIN_INTERVAL_S", 0.0)


@pytest.fixture
def needs_rsync() -> None:
    """Skip where no rsync says its progress (macOS's own does not)."""
    if shutil.which("rsync") is None or not filing_progress._rsync_says_progress():
        pytest.skip("no rsync with --info=progress2")


def _filed(
    board: _Board, copy: Callable[[], bool], *, total: int, bus: EventBus | None = None, waits: bool = False
) -> bool:
    """Run one copy as the dispatch does, followed.

    Args:
        board: The board.
        copy: The copy.
        total: Its bytes.
        bus: The bus.
        waits: Whether another filing holds the disk.

    Returns:
        What the copy answered.
    """
    with reporting_filings(board), following_item("Film (2024)", bus or EventBus()) as keep:
        announce_destination("disk1", "movies/Film (2024)", total=total, waits=waits)
        copied = copy()
        if copied:
            keep()
    return copied


@pytest.mark.usefixtures("needs_rsync")
def test_a_copy_says_its_bytes_while_it_runs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The figures grow between nothing and the total while rsync writes, each kept before its event goes out.

    Design: docs/reference/pipeline-internals.md#the-progress-of-a-copy
    Contract: The bytes copied are read from rsync while it runs.
    """
    _slowed(monkeypatch)
    source = _tree(tmp_path / "src", {"film.mkv": 8 * _MIB, "Subs/fr.srt": 1000})
    total = 8 * _MIB + 1000
    board = _Board()
    bus = EventBus()
    heard: list[tuple[FilingProgressed, FilingProgress | None]] = []
    bus.subscribe(FilingProgressed, lambda event: heard.append((event, board.shown)))

    assert _filed(
        board, lambda: _transfer.rsync(source, tmp_path / "dst", capability=NTFS_MACFUSE), total=total, bus=bus
    )

    figures = [one.bytes_done or 0 for one in board.written]
    assert figures == sorted(figures)
    assert [figure for figure in figures if 0 < figure < total], figures
    assert (board.written[0].bytes_done, board.written[0].disk, board.written[0].folder) == (
        0,
        "disk1",
        "movies/Film (2024)",
    )
    assert (board.written[-1].state, board.written[-1].bytes_done) == (FilingState.FINISHING, total)
    assert all(shown is not None and shown.bytes_done == event.bytes_done for event, shown in heard)
    assert len(heard) == len(board.written)
    assert (tmp_path / "dst" / "film.mkv").stat().st_size == 8 * _MIB


@pytest.mark.usefixtures("needs_rsync")
def test_an_interrupted_copy_taken_up_again_starts_from_what_it_left(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A whole file and a quarter of another left: the figures start at both, and end at the total."""
    _slowed(monkeypatch)
    source = _tree(tmp_path / "src", {"e01.mkv": 4 * _MIB, "e02.mkv": 8 * _MIB})
    left = _tree(tmp_path / "dst", {"e01.mkv": 4 * _MIB, "e02.mkv": 2 * _MIB})
    board = _Board()

    assert _filed(board, lambda: _transfer.rsync(source, left, delete=True, resume=True), total=12 * _MIB)

    assert [one.state for one in board.written][:2] == [FilingState.COPYING, FilingState.RESUMING]
    assert {one.bytes_done for one in board.written if one.state is FilingState.RESUMING} == {6 * _MIB}
    figures = [one.bytes_done or 0 for one in board.written[1:]]
    assert figures == sorted(figures)
    assert (board.written[-1].state, board.written[-1].bytes_done) == (FilingState.FINISHING, 12 * _MIB)
    assert (left / "e02.mkv").stat().st_size == 8 * _MIB


@pytest.mark.usefixtures("needs_rsync")
def test_a_kept_start_that_is_wrong_is_never_said_finished_while_it_is_copied_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The stage holds other bytes than the source: the real rsync sends the file twice, and the second is said too."""
    _slowed(monkeypatch)
    source = _tree(tmp_path / "src", {"film.mkv": 0})
    # Bytes that never repeat: rsync would find zeroes again in what it had just written, and send nothing.
    (source / "film.mkv").write_bytes(os.urandom(12 * _MIB))
    left = tmp_path / "dst"
    left.mkdir()
    (left / "film.mkv").write_bytes(b"x" * (6 * _MIB))
    board = _Board()

    assert _filed(board, lambda: _transfer.rsync(source, left, delete=True, resume=True), total=12 * _MIB)

    states = [one.state for one in board.written]
    again = board.written[states.index(FilingState.FINISHING) + 1 :]
    copied = [one.bytes_done or 0 for one in again if one.state is FilingState.COPYING]
    assert copied and copied == sorted(copied), board.written
    assert copied[0] < 12 * _MIB
    assert (board.written[-1].state, board.written[-1].bytes_done) == (FilingState.FINISHING, 12 * _MIB)
    assert (left / "film.mkv").read_bytes() == (source / "film.mkv").read_bytes()


@pytest.mark.usefixtures("needs_rsync")
def test_a_merge_says_its_bytes(tmp_path: Path) -> None:
    """The merge's copy is read like the others."""
    source = _tree(tmp_path / "src", {"Saison 01/e02.mkv": 2 * _MIB, "Saison 01/e01.mkv": 3 * _MIB})
    dest = _tree(tmp_path / "disk" / "shows" / "Show", {"Saison 01/e01.mkv": 1 * _MIB})
    board = _Board()

    assert _filed(board, lambda: _tv.merge(source, dest), total=5 * _MIB)

    assert (board.written[-1].state, board.written[-1].bytes_done) == (FilingState.FINISHING, 5 * _MIB)
    assert (dest / "Saison 01/e01.mkv").stat().st_size == 3 * _MIB


@pytest.mark.usefixtures("needs_rsync")
def test_a_copy_that_only_moves_on_is_reported_at_a_bounded_rate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Inside one interval, a copy of two seconds says its start and its end, not each of rsync's lines."""
    _slowed(monkeypatch)
    monkeypatch.setattr(filing_progress, "MIN_INTERVAL_S", 10.0)
    monkeypatch.setattr(filing_progress, "FIRST_INTERVAL_S", 10.0)
    source = _tree(tmp_path / "src", {"film.mkv": 8 * _MIB})
    board = _Board()

    assert _filed(board, lambda: _transfer.rsync(source, tmp_path / "dst"), total=8 * _MIB)

    assert [one.state for one in board.written] == [FilingState.COPYING, FilingState.FINISHING]


@pytest.mark.usefixtures("needs_rsync")
def test_a_short_copy_says_how_far_it_is_before_it_ends(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A copy that has just begun is reported more often: one under ten seconds stood at 0 % until it was whole."""
    _slowed(monkeypatch)
    monkeypatch.setattr(filing_progress, "MIN_INTERVAL_S", 10.0)
    monkeypatch.setattr(filing_progress, "FIRST_INTERVAL_S", 0.3)
    source = _tree(tmp_path / "src", {"film.mkv": 8 * _MIB})
    board = _Board()

    assert _filed(board, lambda: _transfer.rsync(source, tmp_path / "dst"), total=8 * _MIB)

    assert any(0 < one.bytes_done < 8 * _MIB for one in board.written if one.state is FilingState.COPYING)


@pytest.mark.usefixtures("needs_rsync")
def test_a_board_that_fails_costs_the_copy_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every report refused, the clear too: the medium is copied whole, and no event speaks of a report not kept.

    Design: docs/reference/pipeline-internals.md#the-progress-of-a-copy
    Contract: A report that cannot be kept never costs the copy.
    """

    class _Broken(_Board):
        def write(self, progress: FilingProgress) -> None:
            raise OSError("app.db is gone")

        def clear(self) -> None:
            raise OSError("app.db is gone")

    monkeypatch.setattr(filing_progress, "MIN_INTERVAL_S", 0.0)
    source = _tree(tmp_path / "src", {"film.mkv": 3 * _MIB})
    bus = EventBus()
    heard: list[FilingProgressed] = []
    bus.subscribe(FilingProgressed, heard.append)

    assert _filed(_Broken(), lambda: _transfer.rsync(source, tmp_path / "dst"), total=3 * _MIB, bus=bus)

    assert (tmp_path / "dst" / "film.mkv").stat().st_size == 3 * _MIB
    assert heard == []


@pytest.mark.usefixtures("needs_rsync")
def test_a_copy_that_fails_is_never_said_finished_and_leaves_no_report(tmp_path: Path) -> None:
    """A destination that cannot be made: the copy answers as before, and nothing stands after it."""
    source = _tree(tmp_path / "src", {"film.mkv": 2 * _MIB})
    (tmp_path / "blocked").write_text("a file, not a folder")
    board = _Board()

    assert not _filed(board, lambda: _transfer.rsync(source, tmp_path / "blocked" / "dst"), total=2 * _MIB)

    assert FilingState.FINISHING not in {one.state for one in board.written}
    assert board.shown is None


def test_a_copy_killed_at_its_timeout_leaves_no_reader_behind(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The timeout stays ``subprocess.run``'s: the copy answers False, and its reading thread is over."""
    monkeypatch.setattr(filing_progress, "_rsync_says_progress", lambda: True)

    def _times_out(cmd: list[str], **kwargs: object) -> None:
        assert kwargs["timeout"] == 3600
        raise subprocess.TimeoutExpired(cmd, 3600)

    monkeypatch.setattr(_transfer, "run_rsync", _times_out)
    source = _tree(tmp_path / "src", {"film.mkv": 10})

    assert not _filed(_Board(), lambda: _transfer.rsync(source, tmp_path / "dst"), total=10)

    assert not [thread for thread in threading.enumerate() if thread.name == "filing-progress"]


# ── When nobody follows, or rsync cannot say ──


def _command(monkeypatch: pytest.MonkeyPatch) -> list[tuple[list[str], object]]:
    """Record the rsync commands instead of running them.

    Args:
        monkeypatch: Pytest's patcher.

    Returns:
        Each command with its ``stdout``.
    """
    seen: list[tuple[list[str], object]] = []

    def run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        seen.append((cmd, kwargs["stdout"]))
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(_transfer, "run_rsync", run)
    return seen


def test_a_copy_nobody_follows_runs_the_command_it_always_did(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """No board: rsync is asked for nothing more, and its output is captured as before.

    Design: docs/reference/pipeline-internals.md#the-progress-of-a-copy
    Contract: A copy nobody follows runs the same command.
    """
    seen = _command(monkeypatch)
    source = _tree(tmp_path / "src", {"film.mkv": 10})

    assert _transfer.rsync(source, tmp_path / "dst")

    ((cmd, stdout),) = seen
    assert not [part for part in cmd if part.startswith("--info")]
    assert stdout == subprocess.PIPE


@pytest.mark.parametrize(
    ("said", "knows"),
    [
        ("rsync  version 3.4.1  protocol version 32\n", True),
        ("rsync  version v3.2.7  protocol version 31\n", True),
        ("rsync  version 2.6.9  protocol version 29\n", False),
        ("openrsync: protocol version 29\nrsync version 2.6.9 compatible\n", False),
        ("", False),
    ],
)
def test_only_an_rsync_that_knows_the_option_is_given_it(
    said: str, knows: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The rsync of macOS rsync refuses ``--info``: given it, the copy itself would fail."""
    monkeypatch.setattr(
        filing_progress.subprocess, "run", lambda cmd, **kwargs: subprocess.CompletedProcess(cmd, 0, said, "")
    )

    assert filing_progress._rsync_says_progress() is knows


@pytest.mark.parametrize(
    ("said", "knows"),
    [
        ("rsync  version 3.4.1  protocol version 32\n", True),
        ("rsync  version 3.0.9  protocol version 30\n", True),
        ("openrsync: protocol version 29\nrsync version 2.6.9 compatible\n", False),
        (None, True),  # it did not answer in time: a copy is not started over on a slow machine
    ],
)
def test_a_copy_is_taken_up_only_by_an_rsync_that_can(
    said: str | None, knows: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The rsync of macOS refuses ``--append-verify``: every attempt after a cut failed, for ever. It starts over."""

    def answer(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        if said is None:
            raise subprocess.TimeoutExpired(cmd, 1)
        return subprocess.CompletedProcess(cmd, 0, said, "")

    monkeypatch.setattr(filing_progress.subprocess, "run", answer)
    seen: list[tuple[list[str], bool]] = []

    def run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        seen.append((cmd, (stage / "film.mkv").exists()))
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(_transfer, "run_rsync", run)
    source, stage = _tree(tmp_path / "src", {"film.mkv": 10}), _tree(tmp_path / "stage", {"film.mkv": 4})

    assert _transfer.rsync(source, stage, resume=True)

    ((cmd, kept),) = seen
    assert ("--append-verify" in cmd, kept) == (knows, knows)


def test_an_rsync_that_cannot_say_its_progress_copies_with_its_bytes_unknown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The command is untouched; the report says the total and that the bytes copied are not known."""
    seen = _command(monkeypatch)
    monkeypatch.setattr(filing_progress, "_rsync_says_progress", lambda: False)
    source = _tree(tmp_path / "src", {"film.mkv": 10})
    board = _Board()

    assert _filed(board, lambda: _transfer.rsync(source, tmp_path / "dst"), total=10, waits=True)

    assert not [part for part in seen[0][0] if part.startswith("--info")]
    assert [(one.state, one.bytes_done, one.bytes_total) for one in board.written] == [
        (FilingState.WAITING, 0, 10),
        (FilingState.COPYING, None, 10),
        (FilingState.FINISHING, 10, 10),
    ]


# ── The board's life ──


def test_the_turn_of_a_run_that_files_several_is_on_its_reports() -> None:
    """The third of twelve, until the board is given back."""
    board = _Board()
    with reporting_filings(board):
        announce_turn(3, 12)
        with following_item("Film (2024)", EventBus()):
            announce_destination("disk1", "movies/Film (2024)", total=5, waits=False)

    ((report,)) = board.written
    assert (report.position, report.queue_length, report.state) == (3, 12, FilingState.COPYING)


def test_a_filed_item_stands_until_the_next_one_or_the_end_and_one_that_is_not_leaves_nothing() -> None:
    """Between its copy and the end of its dispatch a filed item still says it finishes."""
    board = _Board()
    with reporting_filings(board):
        assert board.cleared == 1  # what a killed worker left
        with following_item("One", EventBus()) as keep:
            announce_destination("disk1", "movies/One", total=5, waits=False)
            keep()
        assert board.shown is not None and board.shown.item == "One"
        with following_item("Two", EventBus()):
            announce_destination("disk1", "movies/Two", total=5, waits=False)
        assert board.shown is None
    assert board.shown is None


def test_no_board_says_nothing() -> None:
    """Without a board an item is filed as if nobody spoke of it: no event goes out."""
    bus = EventBus()
    heard: list[FilingProgressed] = []
    bus.subscribe(FilingProgressed, heard.append)

    announce_turn(1, 2)
    with following_item("Film (2024)", bus) as keep:
        announce_destination("disk1", "movies/Film (2024)", total=5, waits=True)
        keep()

    assert heard == []


def test_a_wait_that_ends_is_said_and_keeps_its_arrival() -> None:
    """The disk free, the item no longer waits; its rank among those that asked for the disk is its first call's."""
    board = _Board()
    with reporting_filings(board), following_item("Film (2024)", EventBus()):
        announce_destination("disk1", "movies/Film (2024)", total=5, waits=True)
        announce_destination("disk1", "movies/Film (2024)", total=5, waits=False)

    waiting, copying = board.written
    assert (waiting.state, copying.state) == (FilingState.WAITING, FilingState.COPYING)
    assert copying.arrived_at == waiting.arrived_at
