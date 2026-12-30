"""A copy whose worker was killed: one writer only, and nothing of another release in the library.

Real rsyncs, slowed by their own ``--bwlimit``, run by a child process killed outright.
"""

from __future__ import annotations

import errno
import os
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from personalscraper.dispatch import _movie, _tv, copy_hold
from personalscraper.dispatch.crash_recovery import (
    RootKind,
    SweepRoot,
    dispatch_tmp_dir,
    merge_tmp_dir,
    replace_tmp_dirs,
    sweep_orphans,
)
from personalscraper.dispatch.dispatcher import Dispatcher

pytestmark = pytest.mark.skipif(shutil.which("rsync") is None, reason="needs the rsync binary")

_SIZE = 3 * 1024 * 1024
_SLOW_KIB = 1024

#: What a worker does, slowly: argv is the act, the source, the destination.
_WORKER = f"""
import dataclasses, sys
from pathlib import Path
from personalscraper.dispatch import _movie, _tv
from personalscraper.dispatch.dispatcher import Dispatcher
from personalscraper.indexer._fs_capability import NTFS_MACFUSE
act, source, dest = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
slow = dataclasses.replace(NTFS_MACFUSE, rsync_flags=(*NTFS_MACFUSE.rsync_flags, "--bwlimit={_SLOW_KIB}"))
if act == "move":
    Dispatcher._move_new(Dispatcher.__new__(Dispatcher), source, dest, capability=slow)
else:
    (_movie.replace if act == "replace" else _tv.merge)(source, dest, slow)
"""


def _rsyncs(dest: Path) -> list[int]:
    """The live rsync processes that write *dest*.

    Args:
        dest: What they copy into.

    Returns:
        Their process numbers.
    """
    said = subprocess.run(["ps", "-axww", "-o", "pid=,stat=,command="], capture_output=True, text=True).stdout
    # ps escapes an accent, or not, with the locale: the path is looked for up to its first one.
    written = str(dest).split("\u00e9")[0]
    return [
        int(line.split()[0])
        for line in said.splitlines()
        if written in line and line.split()[2].endswith("rsync") and not line.split()[1].startswith("Z")
    ]


def _until(what: Callable[[], bool], seconds: float = 20.0) -> None:
    """Wait for something.

    Args:
        what: Whether it is there.
        seconds: How long at most.
    """
    end = time.monotonic() + seconds
    while not what():
        assert time.monotonic() < end, "never happened"
        time.sleep(0.05)


@pytest.fixture
def kill_mid_copy() -> Iterator[Callable[[str, Path, Path, Path], None]]:
    """Kill a worker outright once its copy has begun; whatever rsync a failed test left is stopped at the end.

    Yields:
        What does it: the act, its source, its destination, the folder rsync writes.
    """
    written: list[Path] = []

    def kill(act: str, source: Path, dest: Path, writes: Path) -> None:
        written.append(writes)
        worker = subprocess.Popen([sys.executable, "-c", _WORKER, act, str(source), str(dest)])
        _until(lambda: any(p.stat().st_size > 256 * 1024 for p in writes.rglob("film.mkv")))
        worker.send_signal(signal.SIGKILL)
        worker.wait()

    yield kill
    for folder in written:
        for pid in _rsyncs(folder):
            os.kill(pid, signal.SIGKILL)


def _staged(folder: Path, video: bytes) -> Path:
    """A staged film.

    Args:
        folder: Its folder.
        video: Its video.

    Returns:
        The folder.
    """
    folder.mkdir(parents=True)
    (folder / "film.mkv").write_bytes(video)
    (folder / "film.nfo").write_text("<movie/>")
    return folder


def _file_again(act: str, source: Path, dest: Path) -> bool:
    """File a film as the next worker does, at full speed.

    Args:
        act: ``move``, ``replace`` or ``merge``.
        source: The staged film.
        dest: The library folder.

    Returns:
        Whether it was filed.
    """
    if act == "move":
        return Dispatcher._move_new(Dispatcher.__new__(Dispatcher), source, dest)
    return (_movie.replace if act == "replace" else _tv.merge)(source, dest)


def _stage_of(act: str, dest: Path) -> Path:
    """The stage of a film's copy.

    Args:
        act: ``move``, ``replace`` or ``merge``.
        dest: The library folder.

    Returns:
        The stage.
    """
    if act == "merge":
        return merge_tmp_dir(dest)
    return dispatch_tmp_dir(dest) if act == "move" else replace_tmp_dirs(dest)[0]


def _library(act: str, tmp_path: Path) -> Path:
    """The library folder a film goes to: there when files are merged into it, held by an old copy when it is replaced.

    Args:
        act: ``move``, ``replace`` or ``merge``.
        tmp_path: The test's folder.

    Returns:
        The folder.
    """
    dest = tmp_path / "disk" / "movies" / "Am\u00e9lie (2001)"
    dest.parent.mkdir(parents=True)
    if act == "replace":
        _staged(dest, b"the old copy")
    if act == "merge":
        dest.mkdir()
    return dest


@pytest.mark.parametrize("act", ["move", "replace", "merge"])
def test_the_rsync_of_a_killed_worker_is_over_before_its_copy_is_resumed(
    act: str,
    tmp_path: Path,
    kill_mid_copy: Callable[[str, Path, Path, Path], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The rsync that outlived its worker is stopped, the copy goes on where it stood, the film is the source's.

    Two rsyncs wrote one stage: the one left by the killed worker and the one that resumed.
    """
    dest, video = _library(act, tmp_path), os.urandom(_SIZE)
    source = _staged(tmp_path / "staging" / "movies" / dest.name, video)
    stage = _stage_of(act, dest)
    kill_mid_copy(act, source, dest, stage)
    assert _rsyncs(stage), "the rsync did not outlive its worker: the test proves nothing"
    shown = [one.read_bytes() for one in dest.glob("*.mkv")]
    assert shown == ([b"the old copy"] if act == "replace" else []), "a video cut short bears its final name"
    others: list[list[int]] = []
    resumed: list[bool] = []
    real = _movie._transfer.rsync

    def rsync(source: Path, dest: Path, *args: object, **kwargs: object) -> bool:
        others.append(_rsyncs(stage))
        resumed.append(bool(kwargs["resume"]))
        return real(source, dest, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(_movie._transfer, "rsync", rsync)
    assert _file_again(act, source, dest)

    assert others == [[]]
    assert resumed == [True]
    assert (dest / "film.mkv").read_bytes() == video
    assert sorted(p.name for p in dest.iterdir()) == ["film.mkv", "film.nfo"]
    assert [p.name for p in dest.parent.parent.iterdir()] == ["movies"], "a stage or a record was left behind"


@pytest.mark.parametrize("act", ["move", "replace", "merge"])
def test_a_stage_of_another_release_of_the_same_size_never_lands(
    act: str, tmp_path: Path, kill_mid_copy: Callable[[str, Path, Path, Path], None]
) -> None:
    """A whole video of another release, equal in size to the byte, was skipped by the resume and filed."""
    dest = _library(act, tmp_path)
    folder = tmp_path / "staging" / "movies" / dest.name
    source, stage = _staged(folder, os.urandom(_SIZE)), _stage_of(act, dest)
    kill_mid_copy(act, source, dest, stage)
    _until(lambda: not _rsyncs(stage))
    assert (stage / "film.mkv").stat().st_size == _SIZE
    (stage / "sample.mkv").write_bytes(b"of the other release")
    (stage / "._film.mkv").write_bytes(b"of the other release")
    shutil.rmtree(folder)
    other = os.urandom(_SIZE)
    _staged(folder, other)

    assert _file_again(act, source, dest)

    assert (dest / "film.mkv").read_bytes() == other
    assert sorted(p.name for p in dest.iterdir()) == ["film.mkv", "film.nfo"]


@pytest.mark.parametrize("act", ["move", "replace", "merge"])
def test_a_stage_no_record_speaks_of_starts_again(act: str, tmp_path: Path) -> None:
    """What cannot be proven to come from the source is not kept, whatever its names and sizes."""
    dest, video = _library(act, tmp_path), os.urandom(4096)
    source = _staged(tmp_path / "staging" / "movies" / dest.name, video)
    _staged(_stage_of(act, dest), os.urandom(4096))

    assert _file_again(act, source, dest)

    assert (dest / "film.mkv").read_bytes() == video


def test_an_edited_nfo_is_copied_again_and_the_video_kept(
    tmp_path: Path, kill_mid_copy: Callable[[str, Path, Path, Path], None], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The proof is each file's: a sheet corrected between the two workers does not cost the video."""
    dest, video = _library("replace", tmp_path), os.urandom(_SIZE)
    source = _staged(tmp_path / "staging" / "movies" / dest.name, video)
    stage = _stage_of("replace", dest)
    kill_mid_copy("replace", source, dest, stage)
    _until(lambda: not _rsyncs(stage))
    (source / "film.nfo").write_text("<tv_sh/>")  # as long as the first
    kept: list[list[str]] = []
    real = _movie._transfer.rsync

    def rsync(source: Path, dest: Path, *args: object, **kwargs: object) -> bool:
        kept.append([p.name for p in dest.iterdir()])
        return real(source, dest, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(_movie._transfer, "rsync", rsync)
    assert _movie.replace(source, dest)

    assert kept == [["film.mkv"]]
    assert (dest / "film.nfo").read_text() == "<tv_sh/>"
    assert (dest / "film.mkv").read_bytes() == video


def test_a_process_not_proven_to_be_the_leftover_is_never_signalled(
    tmp_path: Path, kill_mid_copy: Callable[[str, Path, Path, Path], None], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The same number with another command, or another start: the copy is waited for, nothing is killed."""
    from personalscraper.dispatch import copy_hold  # noqa: PLC0415 — the other tests hold without this module

    dest, video = _library("replace", tmp_path), os.urandom(_SIZE)
    source = _staged(tmp_path / "staging" / "movies" / dest.name, video)
    stage = _stage_of("replace", dest)
    kill_mid_copy("replace", source, dest, stage)
    (left, *_) = _rsyncs(stage)
    signalled: list[tuple[int, int]] = []
    real_kill = os.kill

    def kill(pid: int, signum: int) -> None:
        if signum:
            signalled.append((pid, signum))
        else:
            real_kill(pid, signum)

    real_identity = copy_hold._identity
    monkeypatch.setattr(copy_hold.os, "kill", kill)
    monkeypatch.setattr(copy_hold, "STOP_WAIT_S", 0.2)
    monkeypatch.setattr(
        copy_hold, "_identity", lambda pid: [str(pid), "another start", "rsync"] if pid == left else real_identity(pid)
    )

    assert _movie.replace(source, dest)

    assert signalled == []
    assert (dest / "film.mkv").read_bytes() == video


def test_a_copy_whose_worker_lives_is_neither_stopped_nor_joined(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A second filing of one stage gives up after its wait; the library and the first copy are untouched."""
    from personalscraper.dispatch import copy_hold  # noqa: PLC0415 — idem

    monkeypatch.setattr(copy_hold, "LEFTOVER_WAIT_S", 1.0)
    dest, video = _library("replace", tmp_path), os.urandom(_SIZE)
    source = _staged(tmp_path / "staging" / "movies" / dest.name, video)
    stage = _stage_of("replace", dest)
    worker = subprocess.Popen([sys.executable, "-c", _WORKER, "replace", str(source), str(dest)])
    _until(lambda: (stage / "film.mkv").exists())

    assert not _movie.replace(source, dest)

    assert (dest / "film.mkv").read_bytes() == b"the old copy"
    assert worker.wait(timeout=60) == 0
    assert (dest / "film.mkv").read_bytes() == video


def test_the_sweep_leaves_a_stage_an_rsync_still_writes_and_forgets_the_record_of_one_that_is_gone(
    tmp_path: Path, kill_mid_copy: Callable[[str, Path, Path, Path], None]
) -> None:
    """The stage of a medium no longer staged goes, but not under the rsync that writes it."""
    dest = _library("move", tmp_path)
    source = _staged(tmp_path / "elsewhere" / dest.name, os.urandom(_SIZE))
    stage = _stage_of("move", dest)
    kill_mid_copy("move", source, dest, stage)
    roots = [SweepRoot(tmp_path / "disk", RootKind.MEDIA_TREE)]

    sweep_orphans(roots, dry_run=False, resumable_from=tmp_path / "staging")
    assert stage.exists()

    _until(lambda: not _rsyncs(stage))
    sweep_orphans(roots, dry_run=False, resumable_from=tmp_path / "staging")
    sweep_orphans(roots, dry_run=False, resumable_from=tmp_path / "staging")
    assert [p.name for p in (tmp_path / "disk").iterdir()] == ["movies"]


def test_a_record_the_disk_does_not_let_read_is_left_with_its_stage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Taken for one cut while it was written, it went, and the copy it proves began again from nothing."""
    source, stage = tmp_path / "staged", tmp_path / "disk" / ".tmp_dispatch_6_films_A film"
    for folder, content in ((source, b"whole"), (stage, b"wh")):
        folder.mkdir(parents=True)
        (folder / "film.mkv").write_bytes(content)
    with copy_hold.holding_copy(stage) as hold:
        shutil.move(stage, tmp_path / "aside")
        hold.keep_what_is_of(source)
        shutil.move(tmp_path / "aside", stage)
    [record] = stage.parent.glob(".tmp_copy_*")

    def refused(*_args: object) -> bytes:
        """The disk answers an error."""
        raise OSError(errno.EIO, "Input/output error")

    with monkeypatch.context() as disk:
        disk.setattr(os, "pread", refused)
        copy_hold.forget_ended_copy(record)
        with copy_hold.recorded_stage(stage) as files:
            assert files is None
        with pytest.raises(OSError, match="Input/output"), copy_hold.holding_copy(stage) as hold:
            hold.keep_what_is_of(source)
    assert record.exists() and (stage / "film.mkv").read_bytes() == b"wh"

    with copy_hold.holding_copy(stage) as hold:
        assert hold.keep_what_is_of(source), "the copy goes on from its half"
