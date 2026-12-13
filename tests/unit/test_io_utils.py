"""Tests for io_utils atomic write helpers."""

import errno
import json
import os
from pathlib import Path

import pytest

from personalscraper.io_utils import (
    _atomic_write_bytes,
    atomic_write_json,
    atomic_write_text,
)


def test_atomic_write_text_writes_content(tmp_path: Path) -> None:
    """Round-trip: written content is readable back."""
    path = tmp_path / "test.txt"
    atomic_write_text(path, "hello world")
    assert path.read_text() == "hello world"


def test_atomic_write_text_fsyncs_file_and_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Both the file fd and the parent dir fd receive fsync."""
    calls: list[int] = []
    monkeypatch.setattr(os, "fsync", lambda fd: calls.append(fd))
    path = tmp_path / "test.txt"
    atomic_write_text(path, "hello")
    assert len(calls) >= 2, f"expected >= 2 fsync calls, got {len(calls)}"


def test_atomic_write_text_creates_parent_dir(tmp_path: Path) -> None:
    """Parent directories are created automatically."""
    path = tmp_path / "nested" / "dir" / "test.txt"
    atomic_write_text(path, "content")
    assert path.read_text() == "content"


def test_atomic_write_text_overwrites_existing(tmp_path: Path) -> None:
    """Overwriting an existing file works and leaves no .tmp residue."""
    path = tmp_path / "test.txt"
    atomic_write_text(path, "first")
    assert path.read_text() == "first"
    atomic_write_text(path, "second")
    assert path.read_text() == "second"
    assert not path.with_suffix(path.suffix + ".tmp").exists()


def test_atomic_write_text_custom_encoding(tmp_path: Path) -> None:
    """Non-UTF-8 encoding round-trips correctly."""
    path = tmp_path / "test.txt"
    content = "café"
    atomic_write_text(path, content, encoding="latin-1")
    assert path.read_bytes().decode("latin-1") == content


def test_atomic_write_text_mode_makes_file_owner_only(tmp_path: Path) -> None:
    """An explicit ``mode=0o600`` yields an owner-only file (no world-read window).

    The temp fd is fchmod-ed to the requested mode BEFORE the payload is
    written, so a secrets file routed through the shared writer is never
    group/other-readable at any instant (PR #316 review Finding B).
    """
    import stat

    path = tmp_path / "secret.env"
    old_umask = os.umask(0o022)
    try:
        atomic_write_text(path, "SECRET=shh", mode=0o600)
    finally:
        os.umask(old_umask)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_atomic_write_text_default_mode_unchanged(tmp_path: Path) -> None:
    """The default mode stays 0o644 (no behaviour change for non-secret callers)."""
    import stat

    path = tmp_path / "public.txt"
    old_umask = os.umask(0o022)
    try:
        atomic_write_text(path, "hello")
    finally:
        os.umask(old_umask)
    assert stat.S_IMODE(path.stat().st_mode) == 0o644


def test_atomic_write_json_still_works_after_refactor(tmp_path: Path) -> None:
    """Regression: atomic_write_json still produces correct JSON.

    Internal refactor to _atomic_write_bytes should not change behaviour.
    """
    path = tmp_path / "data.json"
    data = {"key": "value", "nested": {"a": 1}, "unicode": "café"}
    atomic_write_json(path, data)
    assert json.loads(path.read_text()) == data


def test_atomic_write_json_indent_still_works(tmp_path: Path) -> None:
    """Regression: indent parameter of atomic_write_json still honoured."""
    path = tmp_path / "data.json"
    atomic_write_json(path, {"a": 1}, indent=4)
    raw = path.read_text()
    assert "    " in raw
    assert json.loads(raw) == {"a": 1}


def test_atomic_write_bytes_direct(tmp_path: Path) -> None:
    """_atomic_write_bytes can be called directly."""
    path = tmp_path / "test.bin"
    _atomic_write_bytes(path, b"\x00\x01\x02")
    assert path.read_bytes() == b"\x00\x01\x02"


def test_atomic_write_bytes_finishes_a_short_write(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A write the system takes in several parts still lands whole."""
    real_write = os.write
    monkeypatch.setattr(os, "write", lambda fd, data: real_write(fd, bytes(data[:3])))
    path = tmp_path / "settings.env"
    _atomic_write_bytes(path, b"KEY=a-long-value\n")
    assert path.read_bytes() == b"KEY=a-long-value\n"


def test_atomic_write_bytes_keeps_the_target_when_the_disk_fills(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A disk that fills after a short write raises, and the existing file stays whole."""
    real_write = os.write
    path = tmp_path / "settings.env"
    path.write_bytes(b"KEY=before\n")
    calls: list[int] = []

    def fill_the_disk(fd: int, data: bytes) -> int:
        calls.append(fd)
        if len(calls) > 1:
            raise OSError(errno.ENOSPC, "No space left on device")
        return real_write(fd, bytes(data[:3]))

    monkeypatch.setattr(os, "write", fill_the_disk)
    with pytest.raises(OSError, match="No space left"):
        _atomic_write_bytes(path, b"KEY=after\n")
    assert path.read_bytes() == b"KEY=before\n"
