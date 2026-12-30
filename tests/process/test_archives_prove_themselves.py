"""An archive set is removed only once every file it lists is on the disk, whole: it may be the only copy."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from unittest.mock import patch

import pytest

from personalscraper.models import StepReport
from personalscraper.process.extract import extract_release_archives
from personalscraper.reports.reasons import StepReasonCode
from tests._archives import rar_reader
from tests._destruction_journal import RecordingJournal

_EPISODE = b"the second episode" * 40
_SET = {"e02.rar": {"Show.S01E02.mkv": _EPISODE}}


def _files(folder: Path, files: Mapping[str, bytes]) -> Path:
    """Write files in a folder of the staging's shows."""
    for name, content in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(content)
    return folder


def _held(folder: Path) -> dict[str, bytes]:
    """What a folder holds, landings included."""
    return {path.relative_to(folder).as_posix(): path.read_bytes() for path in folder.rglob("*") if path.is_file()}


def _extract(category: Path, reader: type) -> StepReport:
    """Extract the archives of a category."""
    with patch("rarfile.RarFile", reader):
        return extract_release_archives(category, journal=RecordingJournal())


@pytest.mark.parametrize(
    ("out", "lacking"),
    [({}, "Show.S01E02.mkv"), ({"Show.S01E02.mkv": _EPISODE[:100]}, "Show.S01E02.mkv")],
    ids=["nothing-out", "cut-short"],
)
def test_the_episode_that_stood_there_proves_nothing_of_the_other(
    tmp_path: Path, out: dict[str, bytes], lacking: str
) -> None:
    """« E01.mkv » beside the archives of E02, whose extraction brings nothing or half of it: they stay, said."""
    before = {"Show.S01E01.mkv": b"the first", "e02.rar": b"set"}
    folder = _files(tmp_path / "Show (2020)" / "Show.S01-GRP", before)

    report = _extract(tmp_path, rar_reader(_SET, out={"e02.rar": out}))

    assert _held(folder) == before
    assert [(one.code, one.params) for one in report.reasons] == [
        (StepReasonCode.CLEAN_EXTRACT_INCOMPLETE, {"name": "e02.rar", "files": lacking})
    ]
    assert (report.success_count, report.error_count) == (0, 1)


def test_a_file_missing_beside_the_video_keeps_the_set(tmp_path: Path) -> None:
    """The set is judged whole: its video out and its subtitle missing, it stays, and nothing is placed."""
    held = {"e02.rar": {**_SET["e02.rar"], "Show.S01E02.srt": b"subtitle"}}
    folder = _files(tmp_path / "Show (2020)", {"e02.rar": b"set"})

    _extract(tmp_path, rar_reader(held, out=_SET))

    assert _held(folder) == {"e02.rar": b"set"}


def test_a_set_of_subtitles_is_judged_on_its_own_files(tmp_path: Path) -> None:
    """Of an index and its images, the index alone comes out: the film beside says nothing, the set stays."""
    held = {"film.subs.rar": {"film.idx": b"id: fr", "film.sub": b"images"}}
    film = _files(tmp_path / "Film (2020)", {"film.mkv": b"film", "Subs/film.subs.rar": b"set"})

    _extract(tmp_path, rar_reader(held, out={"film.subs.rar": {"film.idx": b"id: fr"}}))
    assert _held(film) == {"film.mkv": b"film", "Subs/film.subs.rar": b"set"}

    _extract(tmp_path, rar_reader(held))
    assert _held(film) == {"film.mkv": b"film", "Subs/film.idx": b"id: fr", "Subs/film.sub": b"images"}


def test_an_ordinary_release_still_loses_its_archives(tmp_path: Path) -> None:
    """Every file out, whole: the set goes, and the video stays."""
    folder = _files(tmp_path / "Show (2020)", {"Show.S01E01.mkv": b"the first", "e02.rar": b"set", "e02.sfv": b"sum"})

    report = _extract(tmp_path, rar_reader(_SET))

    assert _held(folder) == {"Show.S01E01.mkv": b"the first", "Show.S01E02.mkv": _EPISODE}
    assert (report.success_count, report.error_count) == (1, 0)


def test_a_run_interrupted_before_the_removal_is_taken_up_again(tmp_path: Path) -> None:
    """The files out already are recognised by their size and their checksum: nothing is extracted twice."""
    folder = _files(tmp_path / "Show (2020)", {"e02.rar": b"set", **_SET["e02.rar"]})
    reader = rar_reader(_SET)

    _extract(tmp_path, reader)

    assert _held(folder) == _SET["e02.rar"]
    assert reader.extracted == []  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    "stood", [_EPISODE[:100], b"x" * len(_EPISODE)], ids=["cut-short", "another-content-of-its-size"]
)
def test_a_file_that_is_not_the_archive_s_keeps_the_set(tmp_path: Path, stood: bytes) -> None:
    """The name alone proves nothing: neither the file there nor the archive goes."""
    before = {"e02.rar": b"set", "Show.S01E02.mkv": stood}
    folder = _files(tmp_path / "Show (2020)", before)

    report = _extract(tmp_path, rar_reader(_SET))

    assert _held(folder) == before
    assert report.error_count == 1


def test_a_run_interrupted_halfway_is_ended_by_the_next(tmp_path: Path) -> None:
    """A landing left half-written is thrown away, and the set extracted again."""
    folder = _files(tmp_path / "Show (2020)", {"e02.rar": b"set", ".extracting-e02/Show.S01E02.mkv": b"half"})

    _extract(tmp_path, rar_reader(_SET))

    assert _held(folder) == _SET["e02.rar"]


@pytest.mark.parametrize("inner_out", [True, False])
def test_an_archive_in_an_archive_is_judged_in_its_turn(tmp_path: Path, inner_out: bool) -> None:
    """The outer set goes once the inner one is out, whole; the inner one, once its video is."""
    held = {"outer.rar": {"inner.rar": b"inner set", "film.srt": b"subtitle"}, "inner.rar": {"film.mkv": b"film"}}
    folder = _files(tmp_path / "Film (2020)", {"outer.rar": b"outer set"})

    _extract(tmp_path, rar_reader(held, out=held if inner_out else {"outer.rar": held["outer.rar"]}))

    left = {"film.mkv": b"film"} if inner_out else {"inner.rar": b"inner set"}
    assert _held(folder) == {"film.srt": b"subtitle", **left}


def test_a_video_renamed_since_keeps_its_set_and_is_said(tmp_path: Path) -> None:
    """The scrape named the episode, and its archives had stayed: not extracted a second time, not removed, said."""
    show = tmp_path / "Show (2020)"
    before = {"Show.S01-GRP/e02.rar": b"set", "Saison 01/S01E02 - The Second.mkv": _EPISODE}
    _files(show, before)
    reader = rar_reader(_SET)

    report = _extract(tmp_path, reader)

    assert _held(show) == before
    assert reader.extracted == []  # type: ignore[attr-defined]
    assert [(one.code, one.params) for one in report.reasons] == [
        (StepReasonCode.CLEAN_EXTRACT_RENAMED, {"name": "e02.rar", "file": "S01E02 - The Second.mkv"})
    ]


def test_an_archive_whose_list_cannot_be_read_stays(tmp_path: Path) -> None:
    """A reader that fails, or lists nothing, proves nothing: the video beside does not either."""
    before = {"film.mkv": b"film", "other.rar": b"not an archive"}
    folder = _files(tmp_path / "Film (2020)", before)

    report = extract_release_archives(tmp_path, journal=RecordingJournal())
    assert (_held(folder), report.reasons[0].code) == (before, StepReasonCode.CLEAN_EXTRACT_FAILED)

    report = _extract(tmp_path, rar_reader({"other.rar": {}}))
    assert (_held(folder), report.reasons[0].code) == (before, StepReasonCode.CLEAN_EXTRACT_NO_VIDEO)
