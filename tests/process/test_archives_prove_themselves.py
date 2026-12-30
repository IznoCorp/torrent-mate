"""An archive set is removed only once every file it lists is on the disk, whole: it may be the only copy."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from unittest.mock import patch

import pytest

from personalscraper.models import StepReport
from personalscraper.process import extract
from personalscraper.process.extract import extract_release_archives, strip_sample_artifacts
from personalscraper.reports.reasons import StepReasonCode
from tests._archives import rar_reader
from tests._destruction_journal import RecordingJournal
from tests._real_archives import BLAKE2, CRC32, E02, E03, LOCKED, PART_1, PART_2, VERSIONS, damaged_at, rar3, rar5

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


def _clean(category: Path) -> list[StepReasonCode]:
    """Extract the archives of a category with the real reader, and say how each ended."""
    return [one.code for one in extract_release_archives(category, journal=RecordingJournal()).reasons]


@pytest.mark.parametrize(
    "archive",
    [
        damaged_at(CRC32, "Show.S01E03.mkv"),
        CRC32[: CRC32.index(b"Show.S01E03.mkv")],
        damaged_at(rar3([("Show.S01E02.mkv", E02), ("Show.S01E03.mkv", E03)]), "Show.S01E03.mkv"),
        rar3([("Show.S01E02.mkv", E02), ("Show.S01E03.mkv", E03)], end=False)[:-700],
    ],
    ids=["header-damaged", "cut-short", "rar3-header-damaged", "rar3-cut-short"],
)
def test_a_list_read_in_part_proves_nothing(tmp_path: Path, archive: bytes) -> None:
    """E03's header cannot be read, and the reader lists E02 alone: nothing comes out, the archive stays."""
    folder = _files(tmp_path / "Show (2020)", {"pack.rar": archive})

    assert _clean(tmp_path) == [StepReasonCode.CLEAN_EXTRACT_FAILED]
    assert _held(folder) == {"pack.rar": archive}


@pytest.mark.parametrize(
    "second",
    [None, PART_2[:40], damaged_at(PART_2, "Show.S01E03.mkv"), PART_1],
    ids=["missing", "cut-short", "header-damaged", "another-volume"],
)
def test_a_volume_not_read_to_its_end_keeps_the_set(tmp_path: Path, second: bytes | None) -> None:
    """The second volume is missing, cut, damaged or another: E02, whole in the first, does not take E03 away."""
    before = {"set.part1.rar": PART_1, **({} if second is None else {"set.part2.rar": second})}
    folder = _files(tmp_path / "Show (2020)", before)

    assert _clean(tmp_path) == [StepReasonCode.CLEAN_EXTRACT_FAILED]
    assert _held(folder) == before


@pytest.mark.parametrize(
    "files",
    [
        {"pack.rar": CRC32},
        {"pack.rar": BLAKE2},
        {"set.part1.rar": PART_1, "set.part2.rar": PART_2},
        {"pack.rar": rar3([("Show.S01E02.mkv", E02), ("Show.S01E03.mkv", E03)])},
        {"pack.rar": rar3([("Show.S01E02.mkv", E02), ("Show.S01E03.mkv", E03)], end=False)},
    ],
    ids=["crc32", "blake2", "volumes", "rar3", "without-an-end-block"],
)
@pytest.mark.parametrize("there", [{}, {"Show.S01E02.mkv": E02}], ids=["fresh", "half-out-already"])
def test_a_set_read_whole_is_consumed(tmp_path: Path, files: dict[str, bytes], there: dict[str, bytes]) -> None:
    """Every kind of archive a release comes in still leaves its episodes alone in the folder."""
    folder = _files(tmp_path / "Show (2020)", files | there)

    assert _clean(tmp_path) == [StepReasonCode.CLEAN_EXTRACTED]
    assert _held(folder) == {"Show.S01E02.mkv": E02, "Show.S01E03.mkv": E03}


def test_the_size_alone_never_proves_a_file(tmp_path: Path) -> None:
    """A set with no CRC32, and a file of the same name and size with other content: both stay."""
    before = {"pack.rar": BLAKE2, "Show.S01E02.mkv": b"x" * len(E02), "Show.S01E03.mkv": E03}
    folder = _files(tmp_path / "Show (2020)", before)

    assert _clean(tmp_path) == [StepReasonCode.CLEAN_EXTRACT_FAILED]
    assert _held(folder) == before


@pytest.mark.parametrize("archive", [CRC32, BLAKE2], ids=["crc32", "blake2"])
def test_a_video_renamed_does_not_hold_the_others_back(tmp_path: Path, archive: bytes) -> None:
    """E02 bears its new name: E03 comes out, E02 not a second time; the next clean finds both, and says it."""
    before = {"pack.rar": archive, "Saison 01/S01E02 - The Second.mkv": E02}
    folder = _files(tmp_path / "Show (2020)", before)

    report = extract_release_archives(tmp_path, journal=RecordingJournal())

    assert _held(folder) == {**before, "Show.S01E03.mkv": E03}
    named = {"name": "pack.rar", "out": "Show.S01E03.mkv", "file": "S01E02 - The Second.mkv"}
    assert [(one.code, one.params) for one in report.reasons] == [(StepReasonCode.CLEAN_EXTRACT_PARTLY, named)]

    (folder / "Show.S01E03.mkv").rename(folder / "Saison 01/S01E03 - The Third.mkv")
    after = _held(folder)
    assert _clean(tmp_path) == [StepReasonCode.CLEAN_EXTRACT_RENAMED]
    assert _held(folder) == after


@pytest.mark.parametrize(
    "archive",
    [VERSIONS, LOCKED, rar3([("Show.S01E02.mkv", E02), ("Show.S01E02.mkv", E03)])],
    ids=["an-older-version", "under-a-password", "one-name-twice"],
)
def test_what_the_list_passes_over_keeps_the_archive(tmp_path: Path, archive: bytes) -> None:
    """A file the reader does not list, or that another would take the place of, is in the archive alone."""
    folder = _files(tmp_path / "Show (2020)", {"pack.rar": archive})

    extract_release_archives(tmp_path, journal=RecordingJournal())

    assert _held(folder) == {"pack.rar": archive}


def test_what_an_earlier_run_brought_out_stays_while_the_archive_cannot_be_read(tmp_path: Path) -> None:
    """A run cut short left E02 whole in its landing, and the archive was damaged since: E02 is nowhere else."""
    before = {"pack.rar": CRC32[:200], ".extracting-pack/Show.S01E02.mkv": E02}
    folder = _files(tmp_path / "Show (2020)", before)

    assert _clean(tmp_path) == [StepReasonCode.CLEAN_EXTRACT_FAILED]
    assert _held(folder) == before


def test_a_landing_left_goes_once_its_set_is_out(tmp_path: Path) -> None:
    """The set reads whole: what earlier runs left half-written goes with it."""
    left = {".extracting-pack/Show.S01E02.mkv": b"half", ".extracting-pack~2/Show.S01E03.mkv": b"half"}
    folder = _files(tmp_path / "Show (2020)", {"pack.rar": CRC32, **left})

    assert _clean(tmp_path) == [StepReasonCode.CLEAN_EXTRACTED]
    assert _held(folder) == {"Show.S01E02.mkv": E02, "Show.S01E03.mkv": E03}


def test_files_the_disk_did_not_take_keep_the_archive(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The writes ended without an error, and the disk says its failure when asked: the archive stays."""

    def failing(_descriptor: int) -> None:
        """Fail as a disk taken away does."""
        raise OSError(5, "Input/output error")

    monkeypatch.setattr(extract.os, "fsync", failing)
    folder = _files(tmp_path / "Show (2020)", {"pack.rar": CRC32})

    assert _clean(tmp_path) == [StepReasonCode.CLEAN_EXTRACT_FAILED]
    assert _held(folder)["pack.rar"] == CRC32


@pytest.mark.parametrize(
    "files",
    [{"film.rar": b"r" * 60, "film.r00": b"r" * 60}, {"film.iso": b"i" * 120}],
    ids=["archives", "a-disc-image"],
)
def test_a_sample_folder_holding_what_nothing_read_stays(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, files: dict[str, bytes]
) -> None:
    """« Sample/ » holds archives of a film's size together, or a disc image: its name is no proof of a preview."""
    monkeypatch.setattr(extract, "_SAMPLE_MAX_BYTES", 100)
    folder = _files(tmp_path / "Film (2020)" / "Sample", files)

    report = strip_sample_artifacts(tmp_path, journal=RecordingJournal())

    assert _held(folder) == files
    assert [one.code for one in report.reasons] == [StepReasonCode.CLEAN_SAMPLE_DIR_KEPT]


_BOTH = [("Show.S01E02.mkv", E02), ("Show.S01E03.mkv", E03)]


def test_the_archives_built_by_hand_are_read_as_any_other(tmp_path: Path) -> None:
    """The control of the refusals below: with nothing amiss in it, the same archive is consumed."""
    folder = _files(tmp_path / "Show (2020)", {"pack.rar": rar5(_BOTH)})

    assert _clean(tmp_path) == [StepReasonCode.CLEAN_EXTRACTED]
    assert _held(folder) == dict(_BOTH)


@pytest.mark.parametrize(
    ("archive", "said"),
    [
        (rar5(_BOTH, unknown="Show.S01E03.mkv"), "BadRarFile"),
        (rar5(_BOTH, unproved="Show.S01E03.mkv"), "BadRarFile"),
        (rar5(_BOTH, unsized="Show.S01E03.mkv"), "BadRarFile"),
        (rar3(_BOTH, older="Show.S01E03.mkv"), "BadRarFile"),
        (LOCKED, "PasswordRequired"),
    ],
    ids=["a-block-unknown", "no-checksum", "no-size", "an-older-version", "under-a-password"],
)
def test_what_the_reader_passes_over_without_an_error_is_refused(tmp_path: Path, archive: bytes, said: str) -> None:
    """The reader raises nothing on these, and E03 is not in its list or cannot be proved: nothing leaves."""
    folder = _files(tmp_path / "Show (2020)", {"pack.rar": archive})

    report = extract_release_archives(tmp_path, journal=RecordingJournal())

    assert [(one.code, one.params["errorClass"]) for one in report.reasons] == [
        (StepReasonCode.CLEAN_EXTRACT_FAILED, said)
    ]
    assert _held(folder) == {"pack.rar": archive}


@pytest.mark.parametrize(
    "second",
    [rar5([("Show.S01E03.mkv", E03)], volume=2), PART_2[:8]],
    ids=["a-volume-skipped", "a-volume-empty"],
)
def test_a_volume_that_is_not_the_one_expected_keeps_the_set(tmp_path: Path, second: bytes) -> None:
    """The third volume bears the second's name, or the second holds nothing: what is missing is in no list."""
    first = rar5([("Show.S01E02.mkv", E02)], goes_on=True)
    before = {"set.part1.rar": first, "set.part2.rar": second}
    folder = _files(tmp_path / "Show (2020)", before)

    assert _clean(tmp_path) == [StepReasonCode.CLEAN_EXTRACT_FAILED]
    assert _held(folder) == before


def test_a_file_that_did_not_reach_its_place_keeps_the_archive(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The move out of the landing ended without an error, and moved nothing: the archive stays."""
    monkeypatch.setattr(extract, "_place_landed_members", lambda *_: None)
    folder = _files(tmp_path / "Show (2020)", {"pack.rar": CRC32})

    assert _clean(tmp_path) == [StepReasonCode.CLEAN_EXTRACT_INCOMPLETE]
    assert _held(folder) == {"pack.rar": CRC32}


#: What a run cut short may leave of a film packed in « sample.rar ».
_CUT = {
    "half-written": {".extracting-sample/Show.S01E02.mkv": E02[:100]},
    "whole-in-its-landing": {".extracting-sample/Show.S01E02.mkv": E02},
    "two-landings": {".extracting-sample/Show.S01E02.mkv": b"s", ".extracting-sample~2/Show.S01E03.mkv": E03},
    "half-placed": {"Show.S01E02.mkv": E02, ".extracting-sample/Show.S01E03.mkv": E03[:1]},
    "all-placed": {"Show.S01E02.mkv": E02, "Show.S01E03.mkv": E03},
}


@pytest.mark.parametrize("archive", [CRC32, BLAKE2], ids=["crc32", "blake2"])
@pytest.mark.parametrize("left", _CUT.values(), ids=_CUT.keys())
@pytest.mark.parametrize("name", ["sample.rar", "pack.rar"])
def test_a_release_packed_as_a_sample_is_taken_again_as_any_other(
    tmp_path: Path, archive: bytes, left: dict[str, bytes], name: str
) -> None:
    """What the run cut short had brought out counted as another film: the archive stayed packed for ever."""
    named = {one.replace("extracting-sample", f"extracting-{name[:-4]}"): held for one, held in left.items()}
    folder = _files(tmp_path / "Show (2020)", {name: archive, **named})

    assert _clean(tmp_path) == [StepReasonCode.CLEAN_EXTRACTED]
    assert _held(folder) == {"Show.S01E02.mkv": E02, "Show.S01E03.mkv": E03}


@pytest.mark.parametrize("archive", [CRC32, BLAKE2], ids=["crc32", "blake2"])
@pytest.mark.parametrize(
    "own",
    [
        {"Film.mkv": b"a person's"},
        {"Film.mkv": b"x" * len(E02)},
        {"Show.S01E02.mkv": E02 + b"longer"},
        {"Show.S01E02.mkv": E02[:100]},
        {"Show.S01E02.mkv": E02, "Film.mkv": b"a person's"},
        {".extracting-sample/Show.S01E02.mkv": E02, "Film.mkv": b"a person's"},
        {".extracting-sample/Film.mkv": b"a person's"},
        {".extracting-sample/Show.S01E02.mkv": E02 + b"longer"},
        {".extracting-other/Show.S01E02.mkv": E02[:100]},
    ],
    ids=[
        "another",
        "another-of-its-size",
        "its-name-longer",
        "its-name-shorter",
        "beside-the-product",
        "beside-a-landing",
        "unlisted-in-the-landing",
        "too-long-in-the-landing",
        "another-set-s-landing",
    ],
)
def test_a_persons_video_is_never_taken_for_what_a_sample_archive_held(
    tmp_path: Path, archive: bytes, own: dict[str, bytes]
) -> None:
    """What the archive's own list does not prove is another film: the sample stays packed, and nothing moves."""
    before = {"sample.rar": archive, **own}
    folder = _files(tmp_path / "Show (2020)", before)

    assert _clean(tmp_path) == []
    assert _held(folder) == before


@pytest.mark.parametrize("archive", [CRC32, BLAKE2], ids=["crc32", "blake2"])
def test_a_video_of_the_name_and_the_size_of_a_member_is_kept_with_the_sample(tmp_path: Path, archive: bytes) -> None:
    """Same name, same size, another content: with no CRC32 the extraction itself compares them, and refuses."""
    before = {"sample.rar": archive, "Show.S01E02.mkv": b"x" * len(E02)}
    folder = _files(tmp_path / "Show (2020)", before)

    assert _clean(tmp_path) == ([] if archive is CRC32 else [StepReasonCode.CLEAN_EXTRACT_FAILED])
    assert _held(folder) == before


def test_a_damaged_sample_archive_says_so_beside_its_landing_alone(tmp_path: Path) -> None:
    """Damaged since, it accounts for no file put down; its own landing left, it is refused as any other, and said."""
    damaged = damaged_at(CRC32, "Show.S01E03.mkv")
    landed = {"sample.rar": damaged, ".extracting-sample/Show.S01E02.mkv": E02}
    folder = _files(tmp_path / "Show (2020)", landed)
    assert _clean(tmp_path) == [StepReasonCode.CLEAN_EXTRACT_FAILED]
    assert _held(folder) == landed

    _files(folder, {"Show.S01E02.mkv": E02})
    assert _clean(tmp_path) == []


def test_a_sample_that_came_out_of_an_archive_is_judged_in_its_whole_medium(tmp_path: Path) -> None:
    """Alone in the folder it came out in, beside the film all the same: it stays packed."""
    held = {
        "extras.rar": {"clip-sample.rar": b"clip", "film.srt": b"subtitle"},
        "clip-sample.rar": {"clip.mkv": b"clip"},
    }
    film = _files(tmp_path / "Film (2020)", {"film.mkv": b"film", "Extras/extras.rar": b"set"})

    _extract(tmp_path, rar_reader(held))

    assert _held(film) == {"film.mkv": b"film", "Extras/clip-sample.rar": b"clip", "Extras/film.srt": b"subtitle"}
