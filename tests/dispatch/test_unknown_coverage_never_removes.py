"""A name of unknown coverage never decides a removal, on either side of the dispatch.

Unknown: the spelled-out form (« Saison 1 Episode 1 & Episode 2 »), or a further episode marker after the
ones read (``S01E01 & E02``, ``S01E01.E02``, ``S01E01-S01E02``, ``1x01-1x02``), as v0's purge reads it. The
merge purge keeps such a library file; the filing precedence files a staged one by its first episode, never
sets it aside (the aside is removed once the show is filed), and never supersedes a show holding one.
Every tree is real, under ``tmp_path``; each precedence test runs the whole dispatch pass.
"""

# ruff: noqa: F811 — an imported fixture is a test's parameter of the same name

from __future__ import annotations

from pathlib import Path

import pytest

from personalscraper.app.tunnels.model import FilingUnit
from personalscraper.conf import ids as CID
from personalscraper.conf.models.config import Config
from personalscraper.dispatch import covered_episodes
from personalscraper.dispatch._item import _covered_episodes, _episodes_of
from personalscraper.dispatch._tv import purge_episode_conflicts
from tests.dispatch.test_filing_precedence import (  # noqa: F401 — fixtures
    _SEASON,
    _SHOW,
    _dispatch,
    _in_place,
    _on_disk,
    _precedence,
    _rsync_available,
    _staged_show,
    config,
    disk,
)

#: A spelled-out double, read by its first episode only.
_SPELLED = "Silo Saison 1 Episode 1 & Episode 2"  # french-ok: a release's spelled-out episode name

#: A later choice holds episode 1 in the library.
_NEWER_E1 = _in_place(FilingUnit(_SHOW, 1, 1), "Silo.S01E01.2160p", chosen_at=200)


@pytest.mark.parametrize(
    "name",
    [
        "Show S01E01 & E02.mkv",
        "Show.S01E01.E02.mkv",
        "Show.S01E01-S01E02.mkv",
        "Show S01E01 S01E02.mkv",
        "Show.S01E01+E02.mkv",
        "Show.S01E01,E02.mkv",
        "Show.1x01-1x02.mkv",
    ],
)
def test_a_further_episode_marker_makes_the_coverage_unknown(name: str) -> None:
    """Before: each name read as ``((1, 1),)``, a known single episode."""
    assert _covered_episodes(name) is None
    assert covered_episodes(name, marked_only=True) == (((1, 1),) if "S01E01" in name else ())


@pytest.mark.parametrize(
    ("name", "covered"),
    [
        ("Show.S01E01E02.mkv", ((1, 1), (1, 2))),
        ("Show.S01E01-E02.mkv", ((1, 1), (1, 2))),
        ("Show.S01E01.1080p.x265-GRP.mkv", ((1, 1),)),
        ("S01E01 - Pilot.mkv", ((1, 1),)),
        ("Show.1x04.mkv", ((1, 4),)),
    ],
)
def test_the_markers_read_keep_their_coverage(name: str, covered: tuple[tuple[int, int], ...]) -> None:
    """The control: a chained or spanned marker, and a single one, are read as before."""
    assert _covered_episodes(name) == covered


def test_the_merge_purge_keeps_a_library_double_with_a_further_marker(tmp_path: Path) -> None:
    """A library ``S01E01 & E02 - Pilot.mkv`` and a staged ``S01E01 - New.mkv``: the double stays, E02 with it.

    Before: the double read as S01E01, inside the staged coverage, and went to the merge backup.
    """
    staged = tmp_path / "staging" / "Show (2020)"
    library = tmp_path / "disk" / "Show (2020)"
    backup = tmp_path / "backup"
    (staged / _SEASON).mkdir(parents=True)
    (library / _SEASON).mkdir(parents=True)
    (staged / _SEASON / "S01E01 - New.mkv").write_bytes(b"NEW E01")
    double = library / _SEASON / "S01E01 & E02 - Pilot.mkv"
    double.write_bytes(b"E01 AND E02")

    purge_episode_conflicts(staged, library, backup)

    assert double.read_bytes() == b"E01 AND E02"


def test_a_staged_file_of_unknown_coverage_files_its_first_episode(tmp_path: Path) -> None:
    """``_episodes_of``: a spelled-out file is never « no episode »: its first episode is recorded filed."""
    show = tmp_path / "Silo (2023)"
    (show / _SEASON).mkdir(parents=True)
    (show / _SEASON / f"{_SPELLED}.mkv").write_bytes(b"x")

    assert _episodes_of(show) == ((1, 1),)


def _library_holding_e1(config: Config, disk: Path) -> Path:
    """The show in the library with its episode 1, filed by a release chosen later.

    Args:
        config: The config.
        disk: The disk root.

    Returns:
        Its folder.
    """
    return _on_disk(
        config,
        disk,
        CID.TV_SHOWS,
        "Silo (2023)",
        {
            "tvshow.nfo": b"<tvshow/>",
            f"{_SEASON}/Silo S01E01 - The Newer.mkv": b"newer-e1",
            f"{_SEASON}/Silo S01E01 - The Newer.nfo": b"<episodedetails/>",
        },
    )


def test_a_staged_spelled_out_double_over_a_held_first_episode_lands_beside_it(
    config: Config, disk: Path, tmp_path: Path
) -> None:
    """(a) A later choice holds E01; the staged double is filed beside the held copy, never set aside and removed.

    Before: read on E01 alone, the double was set aside with the held episode and removed with the aside: E02 lost.
    """
    in_place = _library_holding_e1(config, disk)
    source = _staged_show(tmp_path, _SPELLED, "Silo S01E03")

    result = _dispatch(config, source, CID.TV_SHOWS, _precedence(_SHOW, 100, _NEWER_E1))

    assert result.action == "merged"
    assert (in_place / _SEASON / f"{_SPELLED}.mkv").read_bytes() == _SPELLED.encode()
    assert (in_place / _SEASON / "Silo S01E01 - The Newer.mkv").read_bytes() == b"newer-e1"
    assert result.kept_newer == ()


def test_a_staged_double_of_unknown_coverage_never_goes_aside_with_a_held_single(
    config: Config, disk: Path, tmp_path: Path
) -> None:
    """(a) with an aside: the staged ``S01E01`` single is held and set aside; the double beside it is filed.

    The aside is removed once the show is filed: a double set aside with the single would go with it, E02 lost.
    """
    in_place = _library_holding_e1(config, disk)
    source = _staged_show(tmp_path, _SPELLED, "Silo S01E01", "Silo S01E03")

    result = _dispatch(config, source, CID.TV_SHOWS, _precedence(_SHOW, 100, _NEWER_E1))

    assert result.action == "merged"
    assert result.kept_newer == ((1, 1),)
    assert result.episodes_filed == ((1, 1), (1, 3))
    assert (in_place / _SEASON / f"{_SPELLED}.mkv").read_bytes() == _SPELLED.encode()
    assert (in_place / _SEASON / "Silo S01E01 - The Newer.mkv").read_bytes() == b"newer-e1"
    assert not (in_place / _SEASON / "Silo S01E01.mkv").exists()


def test_a_staged_single_never_removes_a_library_spelled_out_double(config: Config, disk: Path, tmp_path: Path) -> None:
    """(b) A staged ``S01E01 - New`` filed into a library holding the spelled-out double: the double stays."""
    in_place = _on_disk(
        config,
        disk,
        CID.TV_SHOWS,
        "Silo (2023)",
        {"tvshow.nfo": b"<tvshow/>", f"{_SEASON}/{_SPELLED}.mkv": b"E01 AND E02"},
    )
    source = _staged_show(tmp_path, "Silo S01E01 - New")

    result = _dispatch(config, source, CID.TV_SHOWS, _precedence(_SHOW, 100))

    assert result.action == "merged"
    assert (in_place / _SEASON / f"{_SPELLED}.mkv").read_bytes() == b"E01 AND E02"
    assert (in_place / _SEASON / "Silo S01E01 - New.mkv").exists()


def test_a_show_holding_only_a_spelled_out_double_over_a_held_episode_is_filed_not_superseded(
    config: Config, disk: Path, tmp_path: Path
) -> None:
    """(c) The staged show's only file is the double, its first episode held: filed beside, not superseded."""
    in_place = _library_holding_e1(config, disk)
    source = _staged_show(tmp_path, _SPELLED)

    result = _dispatch(config, source, CID.TV_SHOWS, _precedence(_SHOW, 100, _NEWER_E1))

    assert result.action == "merged"
    assert (in_place / _SEASON / f"{_SPELLED}.mkv").read_bytes() == _SPELLED.encode()
    assert (in_place / _SEASON / "Silo S01E01 - The Newer.mkv").read_bytes() == b"newer-e1"


def test_a_show_holding_a_held_single_and_a_spelled_out_double_is_never_superseded(
    config: Config, disk: Path, tmp_path: Path
) -> None:
    """A staged show of a held ``S01E01`` and a spelled-out double: never superseded as a whole; the double is filed.

    Before: the double was no episode, the held single was all the show filed, and the whole show was superseded.
    """
    in_place = _library_holding_e1(config, disk)
    source = _staged_show(tmp_path, _SPELLED, "Silo S01E01")

    result = _dispatch(config, source, CID.TV_SHOWS, _precedence(_SHOW, 100, _NEWER_E1))

    assert result.action == "merged"
    assert (in_place / _SEASON / f"{_SPELLED}.mkv").read_bytes() == _SPELLED.encode()
    assert (in_place / _SEASON / "Silo S01E01 - The Newer.mkv").read_bytes() == b"newer-e1"
