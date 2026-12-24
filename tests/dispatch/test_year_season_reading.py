"""Dispatch reads the episode of a year-numbered season (``S1946E14``), as verify accepts it (row 649).

Verify lets a show whose provider numbers its seasons by year be filed; dispatch must then read its
episodes, or the merge would file them blind: no conflict purge, and an episode a later choice holds
never set aside, so the older copy would overwrite the newer one in the library. The names keep the
production shapes with invented titles. Every tree is real, under ``tmp_path``.
"""

# ruff: noqa: F811 — an imported fixture is a test's parameter of the same name

from __future__ import annotations

from pathlib import Path

import pytest

from personalscraper.app.tunnels.model import FilingUnit
from personalscraper.conf import ids as CID
from personalscraper.conf.models.config import Config
from personalscraper.dispatch._item import _covered_episodes
from personalscraper.dispatch._tv import purge_episode_conflicts
from personalscraper.scraper.episode_manager import _extract_season_episode
from tests.dispatch.test_filing_precedence import (  # noqa: F401 — fixtures
    _SHOW,
    _dispatch,
    _folder,
    _in_place,
    _on_disk,
    _precedence,
    _rsync_available,
    config,
    disk,
)

_YEAR_SEASON = "Saison 1946"
_EPISODE = "S1946E14 - Invented Title"


@pytest.mark.parametrize(
    ("name", "covered"),
    [
        (f"{_EPISODE}.mkv", ((1946, 14),)),
        ("S1946E14E15 - Invented Title.mkv", ((1946, 14), (1946, 15))),
        ("S1946E14-E16 - Invented Title.mkv", ((1946, 14), (1946, 15), (1946, 16))),
        ("S01E148 - Invented Title.mkv", ((1, 148),)),
        ("S01E101-102 - Invented Title.avi", ((1, 101), (1, 102))),
        ("S01E024.mkv", ((1, 24),)),
    ],
)
def test_dispatch_reads_the_episodes_verify_accepts(name: str, covered: tuple[tuple[int, int], ...]) -> None:
    """Before: a year season read no episode at all, ``()``; the three-digit shapes are the control."""
    assert _covered_episodes(name) == covered


def test_the_scrapers_reading_takes_a_year_season() -> None:
    """``_extract_season_episode`` (the merge purge's key) reads ``S1946E14``; before: ``(None, None)``."""
    assert _extract_season_episode(f"{_EPISODE}.mkv") == (1946, 14)
    assert _extract_season_episode("S01E05 - Invented Title.mkv") == (1, 5)


def test_the_merge_purge_reads_a_year_season_episode(tmp_path: Path) -> None:
    """A library ``S1946E14 - Old`` and a staged ``S1946E14 - New``: the old copy goes to the merge backup.

    Before: neither name read an episode, so both stayed side by side in the library.
    """
    staged = _folder(tmp_path / "staging", "Show (1929)", {f"{_YEAR_SEASON}/S1946E14 - New Title.mkv": b"NEW"})
    library = _folder(tmp_path / "disk", "Show (1929)", {f"{_YEAR_SEASON}/S1946E14 - Old Title.mkv": b"OLD"})
    backup = tmp_path / "backup"

    purge_episode_conflicts(staged, library, backup)

    assert not (library / _YEAR_SEASON / "S1946E14 - Old Title.mkv").exists()
    assert (backup / _YEAR_SEASON / "S1946E14 - Old Title.mkv").read_bytes() == b"OLD"


def test_a_held_year_season_episode_is_set_aside_not_overwritten(config: Config, disk: Path, tmp_path: Path) -> None:
    """A later choice holds S1946E14 in the library; the older staged copy of the same name never overwrites it.

    Before: the staged file read no episode, was never set aside, and the merge overwrote the newer copy.
    """
    in_place = _on_disk(
        config,
        disk,
        CID.TV_SHOWS,
        "Silo (2023)",
        {"tvshow.nfo": b"<tvshow/>", f"{_YEAR_SEASON}/{_EPISODE}.mkv": b"newer"},
    )
    source = _folder(
        tmp_path / "staging",
        "Silo (2023)",
        {
            "tvshow.nfo": b"<tvshow/>",
            f"{_YEAR_SEASON}/{_EPISODE}.mkv": b"older",
            f"{_YEAR_SEASON}/S1946E15 - Invented Title.mkv": b"e15",
        },
    )
    newer = _in_place(FilingUnit(_SHOW, 1946, 14), "Silo.S1946E14.2160p", chosen_at=200)

    result = _dispatch(config, source, CID.TV_SHOWS, _precedence(_SHOW, 100, newer))

    assert result.action == "merged"
    assert result.kept_newer == ((1946, 14),)
    assert result.episodes_filed == ((1946, 15),)
    assert (in_place / _YEAR_SEASON / f"{_EPISODE}.mkv").read_bytes() == b"newer"
    assert (in_place / _YEAR_SEASON / "S1946E15 - Invented Title.mkv").read_bytes() == b"e15"
