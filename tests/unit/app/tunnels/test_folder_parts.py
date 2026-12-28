"""What a staged folder holds, and which of it is one journey's own (``app/tunnels/folder_parts.py``)."""

from __future__ import annotations

import unicodedata
from pathlib import Path

import pytest

from personalscraper.app.tunnels.folder_parts import (
    files_with,
    label_of,
    own_videos,
    unclaimed,
    units_of,
    videos_in,
)
from personalscraper.app.tunnels.model import Tunnel, TunnelId


def _journey(tunnel_id: str, release: str, carried: tuple[tuple[int, int], ...] = ()) -> Tunnel:
    """A journey of a release.

    Args:
        tunnel_id: Its id.
        release: The release.
        carried: The episodes its sort read.

    Returns:
        It.
    """
    return Tunnel(id=TunnelId(tunnel_id), created_at=1, updated_at=1, release_name=release, carried=carried)


@pytest.mark.parametrize(
    ("releases", "own"),
    [
        (("Silo.S01E01", "Silo.S01E02"), ("S/Silo.S01E01.mkv",)),
        (("Silo.S01E01", "Silo.S01E01.REPACK"), ()),
        (("Silo.S01E03E04", "Silo.S01E01"), ("S/Silo.S01E03-E04.mkv",)),
        (("Silo.S01E03", "Silo.S01E04"), ()),
        (("Silo", "Silo.S01E01"), ()),
        (("Silo.S01E01", "Silo"), ()),
    ],
    ids=[
        "its-episode",
        "covered-by-both",
        "a-double-it-covers-whole",
        "half-of-a-double",
        "a-name-that-says-none",
        "beside-a-name-that-says-none",
    ],
)
def test_a_video_is_a_journey_s_own_only_when_no_other_can_claim_it(
    releases: tuple[str, str], own: tuple[str, ...]
) -> None:
    """What cannot be told apart goes with the whole folder or not at all."""
    first, second = _journey("one", releases[0]), _journey("two", releases[1])
    names = ("S/Silo.S01E01.mkv", "S/Silo.S01E02.mkv", "S/Silo.S01E03-E04.mkv", "S/bonus.mkv")

    assert own_videos(first, (first, second), names) == own


def test_a_pack_s_own_are_those_its_sort_read() -> None:
    """A season pack names no episode: its sort did."""
    pack, other = _journey("one", "Silo.S01", ((1, 1), (1, 2))), _journey("two", "Silo.S01E02")

    assert own_videos(pack, (pack, other), ("Silo.S01E01.mkv", "Silo.S01E02.mkv")) == ("Silo.S01E01.mkv",)


def test_units_are_said_as_a_person_reads_them() -> None:
    """Runs as one, two episodes named each, a file that marks none by its name."""
    names = [f"Silo.S01E{at:02d}.mkv" for at in (1, 2, 4, 5, 6)] + ["bonus.mkv"]

    assert units_of(names) == ("S01E01", "S01E02", "S01E04-E06", "bonus.mkv")
    assert label_of("Silo", names[:1]) == "Silo · S01E01"
    assert label_of("Dune", ["Dune.mkv"]) == "Dune"


def test_only_a_video_s_own_companions_go_with_it(tmp_path: Path) -> None:
    """Named after it, or in a directory of its episode: never what is named after another video, nor the show's."""
    stays = ["tvshow.nfo", "poster.jpg", "S/season.nfo", "S/A.S01E01-E02.mkv", "S/A.S01E01-E02.srt", "S/A.S01E010.srt"]
    goes = ["S/A.S01E01.mkv", "S/A.S01E01.fr.srt", "S/A.S01E01-thumb.jpg", "A.S01E01.Subs/2_French.srt"]
    for name in (*stays, *goes):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_bytes(b"x")

    going = files_with(tmp_path, ["S/A.S01E01.mkv"], ["S/A.S01E01.mkv", "S/A.S01E01-E02.mkv"])

    # The video last: what a removal that stops part way leaves is still an episode of the journey's.
    assert going[-1] == tmp_path / "S/A.S01E01.mkv"
    assert sorted(one.relative_to(tmp_path).as_posix() for one in going) == sorted(goes)


def test_a_directory_two_videos_share_keeps_what_is_the_other_s(tmp_path: Path) -> None:
    """« Subs » holds both episodes' subtitles: one's own go, the other's and the one that names none stay."""
    (tmp_path / "Subs").mkdir()
    for name in ("A.S01E01.mkv", "A.S01E02.mkv", "Subs/A.S01E01.srt", "Subs/A.S01E02.srt", "Subs/readme.txt"):
        (tmp_path / name).write_bytes(b"x")

    going = files_with(tmp_path, ["A.S01E01.mkv"], ["A.S01E01.mkv", "A.S01E02.mkv"])

    assert not {"A.S01E02.srt", "readme.txt", "A.S01E02.mkv"} & {one.name for one in going}


def test_a_name_the_disk_spells_decomposed_is_found_with_its_companions(tmp_path: Path) -> None:
    """MacOS may list « é » as two characters: the video read and the video removed are the same file."""
    for name in ("Enqu\u00eate.S01E01.mkv", "Enqu\u00eate.S01E01.fr.srt", "Enqu\u00eate.S01E02.mkv"):
        (tmp_path / unicodedata.normalize("NFD", name)).write_bytes(b"x")
    shown = [one.name for one in videos_in(tmp_path) or ()]

    going = files_with(tmp_path, shown[:1], shown)

    assert [unicodedata.normalize("NFC", one.name) for one in going] == [
        "Enqu\u00eate.S01E01.fr.srt",
        "Enqu\u00eate.S01E01.mkv",
    ]


def test_a_video_that_is_not_found_leaves_nothing_to_remove(tmp_path: Path) -> None:
    """Its companions alone would have gone."""
    (tmp_path / "A.S01E01.fr.srt").write_bytes(b"x")

    with pytest.raises(OSError, match="not in"):
        files_with(tmp_path, ["A.S01E01.mkv"], ["A.S01E01.mkv"])


def test_a_directory_that_cannot_be_read_stops_the_listing(tmp_path: Path) -> None:
    """It was skipped: a video in it was confirmed as going, and stayed unsaid."""
    (tmp_path / "A.S01E01.mkv").write_bytes(b"x")
    locked = tmp_path / "Season 02"
    locked.mkdir()
    locked.chmod(0)
    try:
        with pytest.raises(OSError, match="Permission denied"):
            files_with(tmp_path, ["A.S01E01.mkv"], ["A.S01E01.mkv"])
        assert videos_in(tmp_path) is None
    finally:
        locked.chmod(0o755)


def test_a_folder_that_is_a_link_is_not_read(tmp_path: Path) -> None:
    """What it holds is outside the staging: a part's removal followed it there."""
    (tmp_path / "library").mkdir()
    (tmp_path / "library" / "A.S01E01.mkv").write_bytes(b"x")
    (tmp_path / "staged").symlink_to(tmp_path / "library", target_is_directory=True)

    assert videos_in(tmp_path / "staged") is None


@pytest.mark.parametrize(
    ("releases", "names", "said"),
    [
        (("Silo.S01E01",), ("Silo.S01E01.mkv",), False),
        (("Silo.S01E01",), ("Silo.S01E01.mkv", "Silo.S01E09.mkv"), True),
        (("Silo.S01E01",), ("Silo.S01E01.mkv", "bonus.mkv"), True),
        (("Silo.S01E01", "Silo"), ("Silo.S01E01.mkv", "Silo.S01E09.mkv"), False),
        ((), ("Silo.S01E01.mkv",), False),
    ],
    ids=["all-claimed", "an-episode-nobody-brought", "a-video-that-names-none", "a-journey-of-any", "no-journey"],
)
def test_a_video_no_journey_brought_is_said(releases: tuple[str, ...], names: tuple[str, ...], said: bool) -> None:
    """Nobody can tell whether another copy of it exists."""
    assert unclaimed([_journey(str(at), one) for at, one in enumerate(releases)], names) is said
