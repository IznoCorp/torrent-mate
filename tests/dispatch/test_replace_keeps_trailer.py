"""A film replaced keeps the trailer it had when its replacement came without one, and never over a new one."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from personalscraper.dispatch import _movie, _transfer

_NAME = "Film (2020)"


@pytest.fixture(autouse=True)
def _plain_copy(monkeypatch: pytest.MonkeyPatch) -> None:
    """Copy without rsync: what is judged is the swap.

    Args:
        monkeypatch: Pytest's patcher.
    """

    def copy(source: Path, dest: Path, **_: object) -> bool:
        """Copy a flat folder."""
        dest.mkdir(parents=True, exist_ok=True)
        for file in source.iterdir():
            (dest / file.name).write_bytes(file.read_bytes())
        return True

    monkeypatch.setattr(_transfer, "rsync", copy)


def _folders(tmp_path: Path, old: dict[str, bytes], new: dict[str, bytes]) -> tuple[Path, Path]:
    """Lay the film on its disk and its replacement in the staging.

    Args:
        tmp_path: Pytest's temporary directory.
        old: The library's files.
        new: The replacement's.

    Returns:
        The replacement's folder and the library's.
    """
    source, dest = tmp_path / "staging" / _NAME, tmp_path / "Disk1" / "films" / _NAME
    for folder, files in ((source, new), (dest, old)):
        folder.mkdir(parents=True)
        for name, content in files.items():
            (folder / name).write_bytes(content)
    return source, dest


def _held(folder: Path) -> dict[str, bytes]:
    """What a folder holds.

    Args:
        folder: The folder.

    Returns:
        Its files' content, by name.
    """
    return {file.name: file.read_bytes() for file in folder.iterdir()}


def test_the_old_trailer_is_carried_when_the_new_copy_has_none(tmp_path: Path) -> None:
    """The trailer's download failed: the replacement takes the film, not the trailer the library had."""
    old = {f"{_NAME}.mkv": b"old film", f"{_NAME}-trailer.mp4": b"old trailer", f"{_NAME}.nfo": b"old sheet"}
    source, dest = _folders(tmp_path, old, {f"{_NAME}.mkv": b"new film"})

    assert _movie.replace(source, dest)

    assert _held(dest) == {f"{_NAME}.mkv": b"new film", f"{_NAME}-trailer.mp4": b"old trailer"}
    assert not source.exists()
    assert os.listdir(dest.parent.parent) == ["films"], "nothing of the replacement is left on the disk"


@pytest.mark.parametrize("extension", ["mp4", "webm"])
def test_a_new_trailer_is_never_written_over_nor_doubled(tmp_path: Path, extension: str) -> None:
    """The new one stays, alone, whatever its container."""
    new = {f"{_NAME}.mkv": b"new film", f"{_NAME}-trailer.{extension}": b"new trailer"}
    source, dest = _folders(tmp_path, {f"{_NAME}.mkv": b"old", f"{_NAME}-trailer.mp4": b"old trailer"}, new)

    assert _movie.replace(source, dest)

    assert _held(dest) == new


def test_an_interrupted_download_is_no_trailer_to_carry(tmp_path: Path) -> None:
    """An empty file, or a stream yt-dlp never merged, goes with the old copy."""
    old = {f"{_NAME}.mkv": b"old", f"{_NAME}-trailer.mp4": b"", f"{_NAME}-trailer.f137.mp4": b"half"}
    source, dest = _folders(tmp_path, old, {f"{_NAME}.mkv": b"new film"})

    assert _movie.replace(source, dest)

    assert _held(dest) == {f"{_NAME}.mkv": b"new film"}


def test_a_trailer_that_cannot_be_moved_costs_the_replacement_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The film is filed already: the failure is logged, and the old copy goes as it always did."""
    source, dest = _folders(
        tmp_path, {f"{_NAME}.mkv": b"old", f"{_NAME}-trailer.mp4": b"old trailer"}, {f"{_NAME}.mkv": b"new film"}
    )
    real = os.rename

    def refuse(one: Path, other: Path) -> None:
        """Refuse the trailer's move alone."""
        if Path(one).name.endswith("-trailer.mp4"):
            raise OSError("the disk refuses")
        real(one, other)

    monkeypatch.setattr(_movie.os, "rename", refuse)

    assert _movie.replace(source, dest)

    assert _held(dest) == {f"{_NAME}.mkv": b"new film"}


def test_every_trailer_an_earlier_version_wrote_is_carried(tmp_path: Path) -> None:
    """Several, under its own names: all are the film's, and all follow it.

    Design: docs/reference/trailers.md#which-trailers-a-medium-already-holds
    Contract: a film replaced by a copy without a trailer keeps them all.
    """
    held = {f"{_NAME} - trailer #{number} -trailer.mp4": b"old trailer %d" % number for number in (1, 2)}
    held["Film-trailer.mp4"] = b"older trailer"
    source, dest = _folders(tmp_path, {f"{_NAME}.mkv": b"old film", **held}, {f"{_NAME}.mkv": b"new film"})

    assert _movie.replace(source, dest)

    assert _held(dest) == {f"{_NAME}.mkv": b"new film", **held}


def test_a_film_titled_trailer_is_not_carried_as_its_own(tmp_path: Path) -> None:
    """Replaced by a copy in another container: the old film goes, its trailer alone follows."""
    name = "The Long-trailer (1954)"
    source, dest = tmp_path / "staging" / name, tmp_path / "Disk1" / "films" / name
    for folder in (source, dest):
        folder.mkdir(parents=True)
    (source / "The Long-trailer.mkv").write_bytes(b"new film")
    (dest / "The Long-trailer.avi").write_bytes(b"old film")
    (dest / f"{name}-trailer.mp4").write_bytes(b"trailer")

    assert _movie.replace(source, dest)

    assert _held(dest) == {"The Long-trailer.mkv": b"new film", f"{name}-trailer.mp4": b"trailer"}
