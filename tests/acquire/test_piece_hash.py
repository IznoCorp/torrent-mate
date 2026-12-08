"""Tests for the bounded piece hashing (``acquire._piece_hash``).

Real files of a few MiB in ``tmp_path`` and a fake clock: the throttle never sleeps for real, and its
``sleep`` hook is also how a test changes a file in the middle of the read.
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Callable
from pathlib import Path

import pytest

from personalscraper.acquire._piece_hash import PieceHashError, hash_pieces
from tests._media_files import write_placeholder_media

_MIB = 1024 * 1024
# Fast enough that a test which does not look at the throttle never meets it.
_UNBOUND_RATE = 1_000_000


class _FakeClock:
    """Monotonic fake clock whose ``sleep`` advances it, running a hook once on the first sleep."""

    def __init__(self, on_first_sleep: Callable[[], None] | None = None) -> None:
        """Start at zero, with an optional action to run in the middle of the read.

        Args:
            on_first_sleep: Called once, the first time the throttle makes the reader wait.
        """
        self.t = 0.0
        self._on_first_sleep = on_first_sleep

    def now(self) -> float:
        """Return the fake time in seconds."""
        return self.t

    def sleep(self, seconds: float) -> None:
        """Advance the fake time and run the pending hook.

        Args:
            seconds: How long the throttle asked to wait.
        """
        self.t += seconds
        hook, self._on_first_sleep = self._on_first_sleep, None
        if hook is not None:
            hook()


def _write(root: Path, name: str, size: int, seed: int = 0) -> bytes:
    """Write a file of non-repeating bytes under ``root`` and return its content.

    Args:
        root: Folder the file is written under.
        name: Slash-separated path relative to ``root``.
        size: Number of bytes.
        seed: Makes two files of one size differ.

    Returns:
        The bytes written.
    """
    content = hashlib.shake_256(f"{seed}:{name}".encode()).digest(size)
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return content


def _plain_pieces(content: bytes, piece_length: int) -> bytes:
    """Return the concatenated SHA-1 of each ``piece_length`` slice of ``content``."""
    return b"".join(
        hashlib.sha1(content[start : start + piece_length]).digest() for start in range(0, len(content), piece_length)
    )


def _read_during(root: Path, files: list[tuple[str, int]], change: Callable[[], None]) -> bytes:
    """Hash ``files`` at 1 MB/s and run ``change`` once the first megabyte has been counted."""
    clock = _FakeClock(on_first_sleep=change)
    return hash_pieces(root, files, _MIB, rate_mb_per_sec=1, clock=clock.now, sleep=clock.sleep)


def test_pieces_cross_from_one_file_to_the_next(tmp_path: Path) -> None:
    """The files are one stream in the given order, whatever their boundaries."""
    names = ["Season 01/episode 02.mkv", "Season 01/episode 01.mkv", "empty.txt", "notes.nfo"]
    sizes = [2 * _MIB + 17, _MIB + 3, 0, 40]
    contents = [_write(tmp_path, name, size) for name, size in zip(names, sizes, strict=True)]

    pieces = hash_pieces(tmp_path, list(zip(names, sizes, strict=True)), _MIB // 2, rate_mb_per_sec=_UNBOUND_RATE)

    assert pieces == _plain_pieces(b"".join(contents), _MIB // 2)


def test_content_ending_on_a_piece_boundary_adds_no_empty_piece(tmp_path: Path) -> None:
    """Two pieces of content give two digests, not three."""
    content = _write(tmp_path, "film.mkv", 4 * _MIB)

    pieces = hash_pieces(tmp_path, [("film.mkv", 4 * _MIB)], 2 * _MIB, rate_mb_per_sec=_UNBOUND_RATE)

    assert len(pieces) == 2 * 20
    assert pieces == _plain_pieces(content, 2 * _MIB)


def test_default_rate_holds_800_mb_for_nine_seconds(tmp_path: Path) -> None:
    """At the default cap, 800 MB take 9 s at least: the bucket starts with one second of credit."""
    size = 800_000_000
    write_placeholder_media(tmp_path / "film.mkv", size)
    clock = _FakeClock()

    hash_pieces(tmp_path, [("film.mkv", size)], 16 * _MIB, clock=clock.now, sleep=clock.sleep)

    assert 9.0 - 1e-6 <= clock.t < 9.5


def test_cache_is_bypassed_on_every_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Each file read asks the kernel to keep none of it."""
    _write(tmp_path, "a.mkv", 10)
    _write(tmp_path, "b.mkv", 10)
    bypassed: list[int] = []

    def record(fd: int) -> None:
        bypassed.append(os.fstat(fd).st_ino)

    monkeypatch.setattr("personalscraper.acquire._piece_hash.disable_cache", record)

    hash_pieces(tmp_path, [("a.mkv", 10), ("b.mkv", 10)], _MIB, rate_mb_per_sec=_UNBOUND_RATE)

    assert bypassed == [(tmp_path / "a.mkv").stat().st_ino, (tmp_path / "b.mkv").stat().st_ino]


def test_file_truncated_during_the_read_is_refused(tmp_path: Path) -> None:
    """A file that shrinks under the reader gives no pieces."""
    _write(tmp_path, "film.mkv", 3 * _MIB)

    with pytest.raises(PieceHashError, match="film.mkv"):
        _read_during(tmp_path, [("film.mkv", 3 * _MIB)], lambda: os.truncate(tmp_path / "film.mkv", _MIB))


def test_file_grown_during_the_read_is_refused(tmp_path: Path) -> None:
    """A file that grows keeps every announced byte, and is refused all the same."""
    _write(tmp_path, "film.mkv", 3 * _MIB)

    with pytest.raises(PieceHashError, match="film.mkv"):
        _read_during(tmp_path, [("film.mkv", 3 * _MIB)], lambda: os.truncate(tmp_path / "film.mkv", 4 * _MIB))


def test_file_replaced_during_the_read_is_refused(tmp_path: Path) -> None:
    """Another file renamed over the path, same size and date, is not the file that was read."""
    _write(tmp_path, "film.mkv", 3 * _MIB, seed=1)
    _write(tmp_path, "other.mkv", 3 * _MIB, seed=2)
    before = (tmp_path / "film.mkv").stat()
    os.utime(tmp_path / "other.mkv", ns=(before.st_atime_ns, before.st_mtime_ns))

    with pytest.raises(PieceHashError, match="film.mkv"):
        _read_during(
            tmp_path, [("film.mkv", 3 * _MIB)], lambda: os.replace(tmp_path / "other.mkv", tmp_path / "film.mkv")
        )


def test_file_already_read_then_rewritten_is_refused(tmp_path: Path) -> None:
    """The check holds from the first byte of the content to the last, across files."""
    _write(tmp_path, "first.mkv", 100)
    _write(tmp_path, "second.mkv", 3 * _MIB)

    def rewrite_first() -> None:
        (tmp_path / "first.mkv").write_bytes(b"x" * 100)
        os.utime(tmp_path / "first.mkv", ns=(1, 1))

    with pytest.raises(PieceHashError, match="first.mkv"):
        _read_during(tmp_path, [("first.mkv", 100), ("second.mkv", 3 * _MIB)], rewrite_first)


def test_size_other_than_announced_is_refused(tmp_path: Path) -> None:
    """The announced size is checked before anything is read."""
    _write(tmp_path, "a.mkv", 3 * _MIB)
    _write(tmp_path, "b.mkv", 100)
    clock = _FakeClock()

    with pytest.raises(PieceHashError, match="b.mkv"):
        hash_pieces(
            tmp_path,
            [("a.mkv", 3 * _MIB), ("b.mkv", 99)],
            _MIB,
            rate_mb_per_sec=1,
            clock=clock.now,
            sleep=clock.sleep,
        )

    assert clock.t == 0.0


def test_link_to_a_file_outside_is_refused(tmp_path: Path) -> None:
    """A link is never followed, even to a file of the announced size."""
    root = tmp_path / "root"
    root.mkdir()
    _write(tmp_path, "secret.bin", 100)
    (root / "film.mkv").symlink_to(tmp_path / "secret.bin")

    with pytest.raises(PieceHashError, match="film.mkv"):
        hash_pieces(root, [("film.mkv", 100)], _MIB)


def test_link_to_a_file_inside_is_refused(tmp_path: Path) -> None:
    """A link is refused for being a link, wherever it points."""
    _write(tmp_path, "film.mkv", 100)
    (tmp_path / "again.mkv").symlink_to(tmp_path / "film.mkv")

    with pytest.raises(PieceHashError, match="again.mkv"):
        hash_pieces(tmp_path, [("again.mkv", 100)], _MIB)


def test_linked_folder_is_refused(tmp_path: Path) -> None:
    """A folder of the path that is a link is not walked through."""
    root = tmp_path / "root"
    root.mkdir()
    _write(tmp_path, "elsewhere/film.mkv", 100)
    (root / "Season 01").symlink_to(tmp_path / "elsewhere")

    with pytest.raises(PieceHashError, match="Season 01/film.mkv"):
        hash_pieces(root, [("Season 01/film.mkv", 100)], _MIB)


@pytest.mark.parametrize("name", ["../secret.bin", "sub/../../secret.bin", "", "./film.mkv", "sub//film.mkv"])
def test_path_that_leaves_the_root_or_is_not_plain_is_refused(tmp_path: Path, name: str) -> None:
    """Only plain names under the root are read."""
    root = tmp_path / "root"
    (root / "sub").mkdir(parents=True)
    _write(tmp_path, "secret.bin", 100)
    _write(root, "film.mkv", 100)
    _write(root, "sub/film.mkv", 100)

    with pytest.raises(PieceHashError):
        hash_pieces(root, [(name, 100)], _MIB)


def test_absolute_path_is_refused(tmp_path: Path) -> None:
    """An absolute path is refused even when it points under the root."""
    _write(tmp_path, "film.mkv", 100)

    with pytest.raises(PieceHashError):
        hash_pieces(tmp_path, [(str(tmp_path / "film.mkv"), 100)], _MIB)


def test_missing_file_and_folder_in_place_of_a_file_are_refused(tmp_path: Path) -> None:
    """Only a regular file that is there is read."""
    (tmp_path / "folder").mkdir()
    os.mkfifo(tmp_path / "pipe")

    for name in ("absent.mkv", "folder", "pipe"):
        with pytest.raises(PieceHashError, match=name):
            hash_pieces(tmp_path, [(name, 0)], _MIB)
