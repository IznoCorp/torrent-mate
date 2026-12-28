"""What a staged folder holds (``app/tunnels/staged_contents.py``)."""

from __future__ import annotations

from pathlib import Path

import pytest

from personalscraper.app.tunnels.model import ClosureReason, Tunnel, TunnelId
from personalscraper.app.tunnels.staged_contents import (
    journeys_on,
    label_of,
    unclaimed,
    units_of,
    videos_in,
)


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


def test_units_are_said_as_a_person_reads_them() -> None:
    """Runs as one, two episodes named each, a file that marks none by its name."""
    names = [f"Silo.S01E{at:02d}.mkv" for at in (1, 2, 4, 5, 6)] + ["bonus.mkv"]

    assert units_of(names) == ("S01E01", "S01E02", "S01E04-E06", "bonus.mkv")
    assert label_of("Silo", names[:1]) == "Silo · S01E01"
    assert label_of("Dune", ["Dune.mkv"]) == "Dune"


def test_a_folder_that_cannot_be_read_whole_is_no_list(tmp_path: Path) -> None:
    """A list without the directory nobody could read would be confirmed as the whole."""
    (tmp_path / "A.S01E01.mkv").write_bytes(b"x")
    locked = tmp_path / "Season 02"
    locked.mkdir()
    locked.chmod(0)
    try:
        assert videos_in(tmp_path) is None
    finally:
        locked.chmod(0o755)


def test_a_folder_that_is_a_link_is_not_read(tmp_path: Path) -> None:
    """What it holds is outside the staging."""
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
        (("Silo",), ("Silo.S01E01.mkv", "Silo.S01E09.mkv"), True),
        ((), ("Silo.S01E01.mkv",), False),
        (("Dune.2021",), ("Dune.mkv", "Dune-trailer.mkv"), False),
    ],
    ids=[
        "all-claimed",
        "an-episode-nobody-brought",
        "a-video-that-names-none",
        "a-name-that-says-none",
        "no-journey",
        "a-film",
    ],
)
def test_a_video_no_journey_brought_is_said(releases: tuple[str, ...], names: tuple[str, ...], said: bool) -> None:
    """Nobody can tell whether another copy of it exists."""
    assert unclaimed([_journey(str(at), one) for at, one in enumerate(releases)], names) is said


def test_a_journey_stopped_before_its_filing_is_on_the_folder_until_a_later_one_filed_it() -> None:
    """Its files are there still; a later journey that filed the folder took them along."""
    going, stopped, filed = (
        _journey("going", "Silo.S01E03"),
        _journey("stopped", "Silo.S01E02"),
        _journey("filed", "Silo"),
    )
    stopped.close(ClosureReason.SUPERSEDED, "another", 2)
    filed.filed_path = "/library/Silo (2023)"

    assert journeys_on([going, stopped]) == [going, stopped]
    assert journeys_on([going, filed, stopped]) == [going]
    stopped.folder_left(3)
    assert journeys_on([going, stopped]) == [going]
