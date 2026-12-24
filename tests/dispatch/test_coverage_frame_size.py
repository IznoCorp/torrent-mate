"""A resolution after an ``SxxEyy`` marker is no further episode marker (row 795, the auditor's ruling).

``_covered_episodes`` reads a name whose ``SxxEyy`` is followed by another marker as of unknown coverage
(v0's purge rule). Its search took a frame size (``S01E04.1920x1080``) for a ``1x02`` marker, so an
ordinary single episode read unknown: the scraper kept it under its raw name, and every destroying reader
kept it where a same-named copy would have gone. A ``WxH`` token is a resolution when its height has three
digits or more and its width lies between 1.2 and 2.5 times it; the search goes on after it. Every tree
is real, under ``tmp_path``; titles are invented.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from personalscraper.dispatch import _tv
from personalscraper.dispatch._item import _covered_episodes
from personalscraper.naming_patterns import NamingPatterns
from personalscraper.scraper.existing_validator import _replace_organised_episode
from personalscraper.scraper.existing_validator_repair import _dedup_and_move_root_episode
from tests._destruction_journal import RecordingJournal


@pytest.mark.parametrize(
    ("name", "covered"),
    [
        ("Show.S01E04.1920x1080.mkv", ((1, 4),)),
        ("Show.S01E04.1280x720.mkv", ((1, 4),)),
        ("Show.S01E04.720x576.mkv", ((1, 4),)),
        ("Show.S01E04.3840x1600.mkv", ((1, 4),)),
        ("Show.S01E01E02.1920x800.mkv", ((1, 1), (1, 2))),
    ],
)
def test_a_resolution_after_the_marker_leaves_the_coverage_known(name: str, covered: tuple) -> None:
    """Before: ``None``, the frame size read as a further ``NxM`` marker."""
    assert _covered_episodes(name) == covered


@pytest.mark.parametrize(
    "name",
    [
        "Show.S01E04-1x05.mkv",
        "Show.S01E04.1920x1080.E05.mkv",
        "Show.S01E04.2024x250.mkv",
    ],
    ids=["bare-marker", "search-goes-on", "year-by-episode"],
)
def test_a_real_further_marker_still_leaves_the_coverage_unknown(name: str) -> None:
    """A ``1x05`` marker, an ``E05`` after a resolution, a ``2024x250`` season-by-episode: still unknown."""
    assert _covered_episodes(name) is None


@pytest.mark.parametrize(
    ("token", "resolution"),
    [
        ("180x90", False),  # the height bound: two digits is no frame height
        ("600x500", True),  # 1.2 exactly: the lower bound holds
        ("599x500", False),  # just under 1.2
        ("1250x500", True),  # 2.5 exactly: the upper bound holds
        ("1251x500", False),  # just over 2.5
    ],
)
def test_each_bound_of_the_frame_size(token: str, resolution: bool) -> None:
    """Each bound of the predicate, at its edge: known when a resolution, unknown when a marker."""
    covered = _covered_episodes(f"Show.S01E04.{token}.mkv")

    assert covered == (((1, 4),) if resolution else None)


def test_the_bare_fallback_is_untouched() -> None:
    """A name with no ``SxxEyy``: the scraper's bare ``NxM`` fallback reads the frame size, as before."""
    assert _covered_episodes("Show - 04 [1920x1080].mkv") == ((20, 108),)


# ---------------------------------------------------------------------------
# Each destroying reader answers for a name with a resolution as for the same name without it
# ---------------------------------------------------------------------------


def _tree(root: Path, files: dict[str, bytes]) -> Path:
    """Create *root* holding *files* (relative path → bytes).

    Args:
        root: The folder.
        files: Its files.

    Returns:
        *root*.
    """
    for rel, data in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(data)
    return root


def _purged(tmp_path: Path, library_name: str) -> bool:
    """Run the merge's conflict purge over one library episode against a staged ``S01E04``.

    Args:
        tmp_path: Where the trees are made.
        library_name: The library episode's name.

    Returns:
        Whether the library file went to the merge backup.
    """
    source = _tree(tmp_path / "staging" / "Show (2024)", {"Saison 01/S01E04 - Invented New.mkv": b"new"})
    dest = _tree(tmp_path / "disk" / "Show (2024)", {f"Saison 01/{library_name}": b"old"})
    backup = tmp_path / "backup"

    _tv.purge_episode_conflicts(source, dest, backup)

    return (backup / "Saison 01" / library_name).is_file() and not (dest / "Saison 01" / library_name).exists()


def test_the_merge_purge_reads_a_resolution_as_no_marker(tmp_path: Path) -> None:
    """``Show.S01E04.1920x1080`` in the library goes to the backup as ``Show.S01E04.720p`` does. Before: kept."""
    assert _purged(tmp_path / "plain", "Show.S01E04.720p.mkv") is True
    assert _purged(tmp_path / "frame", "Show.S01E04.1920x1080.mkv") is True


def _replaced(tmp_path: Path, root_name: str) -> bool:
    """Run the organised-episode replacement (R-3) of ``S01E04`` by one root copy.

    Args:
        tmp_path: Where the show is made.
        root_name: The root copy's name.

    Returns:
        Whether the organised episode was replaced.
    """
    show = _tree(tmp_path / "Show (2024)", {"Saison 01/S01E04 - Invented Title.mkv": b"OLD", root_name: b"NEW"})
    return _replace_organised_episode(
        show / "Saison 01" / "S01E04 - Invented Title.mkv", show / root_name, show, RecordingJournal(), dry_run=False
    )


def test_the_organised_replacement_reads_a_resolution_as_no_marker(tmp_path: Path) -> None:
    """A root ``Show.S01E04.1920x1080`` replaces the organised S01E04 as ``Show.S01E04.720p`` does. Before: kept."""
    assert _replaced(tmp_path / "plain", "Show.S01E04.720p.mkv") is True
    assert _replaced(tmp_path / "frame", "Show.S01E04.1920x1080.mkv") is True


def _older_removed(tmp_path: Path, older_name: str) -> bool:
    """Run the root duplicate removal (R-7) with a newer ``Show.S01E04.2160p`` and one older copy.

    Args:
        tmp_path: Where the show is made.
        older_name: The older copy's name.

    Returns:
        Whether the older copy was removed.
    """
    show = _tree(tmp_path / "Show (2024)", {"Show.S01E04.2160p.mkv": b"NEW", older_name: b"OLD"})
    os.utime(show / "Show.S01E04.2160p.mkv", (2_000_000, 2_000_000))
    os.utime(show / older_name, (1_000_000, 1_000_000))
    _dedup_and_move_root_episode(
        show,
        1,
        4,
        [show / older_name, show / "Show.S01E04.2160p.mkv"],
        {(1, 4): {"title": "Invented Title"}},
        NamingPatterns(),
        False,
        journal=RecordingJournal(),
    )
    return not (show / older_name).exists()


def test_the_root_duplicate_removal_reads_a_resolution_as_no_marker(tmp_path: Path) -> None:
    """An older ``Show.S01E04.1920x1080`` goes as an older ``Show.S01E04.720p`` does. Before: kept."""
    assert _older_removed(tmp_path / "plain", "Show.S01E04.720p.mkv") is True
    assert _older_removed(tmp_path / "frame", "Show.S01E04.1920x1080.mkv") is True
