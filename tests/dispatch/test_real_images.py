"""A filing never loses a real image of the library to one the application took from a video."""

from __future__ import annotations

from pathlib import Path

import pytest

from personalscraper.dispatch import _movie, _transfer
from personalscraper.dispatch.real_images import drop_needless_stand_ins
from tests._images import jpeg, stand_in

_NAME = "Film (2020)"


@pytest.fixture(autouse=True)
def _decoder(monkeypatch: pytest.MonkeyPatch) -> None:
    """Have every whole image decode, where ``ffmpeg`` is not installed too: ``test_image_file.py`` asks the real one.

    Args:
        monkeypatch: Pytest's patcher.
    """
    monkeypatch.setattr("personalscraper.core.image_file._decoded", lambda *_: True)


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


def _folder(folder: Path, files: dict[str, bytes]) -> Path:
    """Lay a folder.

    Args:
        folder: It.
        files: Its files, by path below it.

    Returns:
        It.
    """
    for name, content in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(content)
    return folder


@pytest.mark.parametrize(
    ("old", "new", "kept"),
    [
        (jpeg(10), stand_in(), jpeg(10)),
        (jpeg(10), None, jpeg(10)),
        (jpeg(10), jpeg(200), jpeg(200)),
        (jpeg()[:-30], stand_in(), stand_in()),
    ],
    ids=["over-the-video-s", "over-none", "never-over-a-real-one", "a-broken-one-goes"],
)
def test_a_replaced_film_keeps_its_real_poster(tmp_path: Path, old: bytes, new: bytes | None, kept: bytes) -> None:
    """The library's poster follows the new copy when that one has no real one of its own.

    Design: docs/reference/scraping.md#images-where-they-come-from
    Contract: a filing never loses a real image to one of the video.
    """
    dest = _folder(tmp_path / "Disk1" / "films" / _NAME, {"Film.mkv": b"old", "folder.jpg": old})
    files = {"Film.mkv": b"new", **({} if new is None else {"Film-poster.jpg": new})}
    source = _folder(tmp_path / "staging" / _NAME, files)

    assert _movie.replace(source, dest)

    held = {one.name: one.read_bytes() for one in dest.iterdir()}
    assert held == {"Film.mkv": b"new", "folder.jpg" if new is None else "Film-poster.jpg": kept}


def test_a_show_s_real_images_are_not_merged_over(tmp_path: Path) -> None:
    """The staged images of the video whose place the library fills for real go; the others are merged."""
    library = _folder(
        tmp_path / "library",
        {"folder.jpg": jpeg(), "season01-poster.jpg": jpeg()[:-30], "Saison 01/S01E01 - T-thumb.jpg": jpeg()},
    )
    staged = _folder(
        tmp_path / "staged",
        {
            "poster.jpg": stand_in(),
            "landscape.jpg": stand_in(),
            "season01-poster.jpg": stand_in(),
            "Saison 01/S01E01 - T-thumb.jpg": stand_in(),
            "Saison 01/S01E02 - T-thumb.jpg": stand_in(),
        },
    )

    drop_needless_stand_ins(staged, library)

    left = {str(one.relative_to(staged)) for one in staged.rglob("*.jpg")}
    assert left == {"landscape.jpg", "season01-poster.jpg", "Saison 01/S01E02 - T-thumb.jpg"}


def test_a_real_staged_image_is_merged_as_ever(tmp_path: Path) -> None:
    """Only the application's own mark lets an image go: a real one replaces the library's, as every merge does."""
    library = _folder(tmp_path / "library", {"poster.jpg": jpeg(10)})
    staged = _folder(tmp_path / "staged", {"poster.jpg": jpeg(200)})

    drop_needless_stand_ins(staged, library)

    assert (staged / "poster.jpg").read_bytes() == jpeg(200)


@pytest.mark.parametrize(
    ("new", "held"),
    [
        ({}, {"folder.jpg": jpeg(10)}),
        ({"folder.jpg": stand_in()}, {"folder.jpg": jpeg(10)}),
        ({"Film-poster.jpg": stand_in()}, {"Film-poster.jpg": jpeg(10)}),
        ({"folder.jpg": jpeg(200)}, {"folder.jpg": jpeg(200)}),
        ({"folder.jpg": b"cut"}, {"folder.jpg": b"cut"}),
        ({"Film-poster.jpg": b"cut"}, {"Film-poster.jpg": b"cut", "folder.jpg": jpeg(10)}),
    ],
    ids=["none", "of-the-video", "of-the-video-elsewhere", "another", "broken", "broken-elsewhere"],
)
def test_a_library_image_nothing_could_judge_outlives_the_video_s(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, new: dict[str, bytes], held: dict[str, bytes]
) -> None:
    """Without a decoder it still takes the place of an image of the video, whatever their names, and no other's."""
    monkeypatch.setattr("personalscraper.core.image_file._decoded", lambda *_: None)
    dest = _folder(tmp_path / "Disk1" / "films" / _NAME, {"Film.mkv": b"old", "folder.jpg": jpeg(10)})
    source = _folder(tmp_path / "staging" / _NAME, {"Film.mkv": b"new", **new})

    assert _movie.replace(source, dest)

    assert {one.name: one.read_bytes() for one in dest.glob("*.jpg")} == held


def test_a_show_s_unjudged_image_is_not_merged_over_by_the_video_s(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The same in a merge: the staged image of the video goes."""
    monkeypatch.setattr("personalscraper.core.image_file._decoded", lambda *_: None)
    library = _folder(tmp_path / "library", {"poster.jpg": jpeg(10)})
    staged = _folder(tmp_path / "staged", {"poster.jpg": stand_in()})

    drop_needless_stand_ins(staged, library)

    assert list(staged.iterdir()) == []
