"""``library-keep-best-copy`` at its limits: a container that says only what it holds, subtitles in ``Subs/``."""

from __future__ import annotations

import pytest

from personalscraper.cli_helpers.volume import volume
from tests.integration.test_keep_best_copy_cli import _FOLDER, _HD, _SEASON, Shelf, shelf

__all__ = ["shelf"]

_HD_720 = ("V_MPEG4/ISO/AVC", 1280, 720)


@pytest.mark.parametrize("name", ["Film.ts", "Film.m2ts", "Film.avi"])
@pytest.mark.parametrize(("short_ms", "goes"), [(100_000, 0), (20_000, 1)])
def test_a_kept_video_whose_end_cannot_be_read_and_runs_shorter_keeps_every_copy(
    shelf: Shelf, name: str, short_ms: int, goes: int
) -> None:
    """Cut, such a file only says less: more than 30 s under a copy that would go, nothing goes, trial and apply."""
    release = shelf.movie()
    best = shelf.file(release, 1, _FOLDER, name, duration=6_000_000 - short_ms)
    lesser = shelf.file(release, 2, _FOLDER, "Film.mkv", video=_HD_720, duration=6_000_000)

    dry = shelf.payload()
    done = shelf.payload("--apply")

    assert (dry["to_delete"], done["deleted"]) == (goes, goes)
    assert best.exists() and lesser.exists() is not bool(goes)
    if not goes:
        assert dry["groups"][0]["reason"] == done["groups"][0]["reason"] == "durations_differ"


def test_a_matroska_that_runs_shorter_within_the_tolerance_still_takes_the_lesser_copy_s_place(shelf: Shelf) -> None:
    """Its end is read on the disk: its header's length is not all that says it is whole."""
    release = shelf.movie()
    shelf.file(release, 1, _FOLDER, "Film.mkv", video=_HD, duration=5_900_000)
    lesser = shelf.file(release, 2, _FOLDER, "Film.mkv", video=_HD_720, duration=6_000_000)

    assert shelf.payload("--apply")["deleted"] == 1
    assert not lesser.exists()


def test_the_episode_kept_in_a_folder_is_asked_the_same_of_its_length(shelf: Shelf) -> None:
    """``--in-folder`` too."""
    [release] = shelf.show(1)
    best = shelf.file(release, 1, _SEASON, "S01E01 - A.ts", duration=1_400_000, size=8)
    lesser = shelf.file(release, 1, _SEASON, "Show.S01E01.mkv", video=_HD_720, duration=1_450_000)

    dry = shelf.payload("--in-folder")
    done = shelf.payload("--in-folder", "--apply")

    assert (dry["to_delete"], done["deleted"]) == (0, 0)
    assert dry["episodes"][0]["reason"] == done["episodes"][0]["reason"] == "durations_differ"
    assert best.exists() and lesser.exists()


@pytest.mark.parametrize("folder", ["Subs", "Subtitles"])
def test_the_deleted_episode_s_subtitle_in_its_subtitles_folder_goes_with_it(shelf: Shelf, folder: str) -> None:
    """Only the one bearing its exact name: the kept video's, another episode's and an unnamed one stay."""
    [first, second] = shelf.show(2)
    shelf.file(first, 1, _SEASON, "S01E01 - A.mkv", video=_HD)
    shelf.file(first, 1, _SEASON, "Show.S01E01.mkv", video=_HD_720)
    shelf.file(second, 1, _SEASON, "Show.S01E02.mkv", video=_HD)
    subs = shelf.roots[1] / _SEASON / folder
    subs.mkdir()
    gone = [subs / "Show.S01E01.fr.srt", subs / "Show.S01E01.srt"]
    stay = [
        subs / "S01E01 - A.fr.srt",
        subs / "Show.S01E02.fr.srt",
        subs / "Show.S01E01 (2).fr.srt",
        subs / "French.srt",
    ]
    for path in (*gone, *stay):
        path.write_bytes(b"1")

    done = shelf.payload("--in-folder", "--apply")

    assert done["deleted"] == 1
    assert [path.name for path in gone if path.exists()] == []
    assert [path.name for path in stay if not path.exists()] == []
    assert set(map(str, gone)) <= set(shelf.journal())


def test_a_small_file_is_never_written_as_nothing(shelf: Shelf) -> None:
    """``--in-folder`` writes each volume in a unit that holds it (the two-folder form writes the exact bytes)."""
    [release] = shelf.show(1)
    shelf.file(release, 1, _SEASON, "S01E01 - A.mkv", video=_HD, size=2048)
    shelf.file(release, 1, _SEASON, "Show.S01E01.mkv", video=_HD_720, size=2048)

    printed = shelf.run("library-keep-best-copy", "--in-folder")

    assert printed.exit_code == 0, printed.output
    assert volume(2048) in printed.output, printed.output
