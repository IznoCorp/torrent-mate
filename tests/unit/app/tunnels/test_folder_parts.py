"""What a staged folder holds, and which of it is one journey's own (``app/tunnels/folder_parts.py``)."""

from __future__ import annotations

from pathlib import Path

import pytest

from personalscraper.app.tunnels.folder_parts import files_with, label_of, own_videos, units_of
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
    ],
    ids=["its-episode", "covered-by-both", "a-double-it-covers-whole", "half-of-a-double", "a-name-that-says-none"],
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

    assert going[0] == tmp_path / "S/A.S01E01.mkv"
    assert sorted(one.relative_to(tmp_path).as_posix() for one in going) == sorted(goes)
