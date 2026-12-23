"""Structure validation never unlinks on a name or a failed read, never renames over a file (v0 hotfix wave 2).

Rows 682 (E-1 an unreadable extra NFO, E-2 artwork grouped by a suffix anywhere in the name for any extension,
E-3 a ``seasonNN`` file of any extension and seasons compared by the French folder name) and 646 (R6 an orphan
episode renamed over the same name in its season folder). Each case runs on a real ``tmp_path`` tree.
"""

from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from personalscraper.core.event_bus import EventBus
from personalscraper.enforce.structure_validator import validate_structure
from tests.fixtures.config import CANONICAL_STAGING_DIRS


@pytest.fixture
def settings() -> MagicMock:
    """Minimal settings mock (staging resolved from config.paths)."""
    return MagicMock()


@pytest.fixture
def config(tmp_path: Path) -> MagicMock:
    """Minimal config mock with canonical staging_dirs and staging path."""
    c = MagicMock()
    c.staging_dirs = CANONICAL_STAGING_DIRS
    c.paths.staging_dir = tmp_path
    return c


def _movie(tmp_path: Path) -> Path:
    """A staged film folder with its canonical NFO and video."""
    movie = tmp_path / "001-MOVIES" / "Film (2025)"
    movie.mkdir(parents=True)
    (movie / "Film.nfo").write_text('<movie><uniqueid type="tmdb">1</uniqueid></movie>')
    (movie / "Film.mkv").write_bytes(b"\x00")
    return movie


def _show(tmp_path: Path) -> Path:
    """A staged show folder with its tvshow.nfo."""
    show = tmp_path / "002-TVSHOWS" / "Show (2025)"
    show.mkdir(parents=True)
    (show / "tvshow.nfo").write_text('<tvshow><uniqueid type="tmdb">1</uniqueid></tvshow>')
    return show


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a file whatever its mode")
def test_unreadable_extra_nfo_is_kept(tmp_path: Path, settings: MagicMock, config: MagicMock) -> None:
    """E-1: an extra NFO that cannot be read says nothing about what it holds, so it stays."""
    movie = _movie(tmp_path)
    extra = movie / "Film.2025.MULTI.nfo"
    extra.write_text('<movie><uniqueid type="tmdb">1</uniqueid></movie>')
    extra.chmod(0)
    try:
        results = validate_structure(settings, config, dry_run=False, bus=EventBus())
    finally:
        extra.chmod(0o644)

    assert extra.exists()
    assert any("could not be read" in w for r in results for w in r.warnings)


def test_video_holding_an_artwork_marker_is_not_a_duplicate(
    tmp_path: Path, settings: MagicMock, config: MagicMock
) -> None:
    """E-2: a video whose name holds « -poster » is no artwork and is never unlinked as a duplicate."""
    movie = _movie(tmp_path)
    (movie / "Film-poster.jpg").write_bytes(b"art")
    video = movie / "Film-poster-cut.mkv"
    video.write_bytes(b"video")

    validate_structure(settings, config, dry_run=False, bus=EventBus())

    assert video.exists()
    assert (movie / "Film-poster.jpg").exists()


def test_season_named_video_is_not_an_orphan_poster(tmp_path: Path, settings: MagicMock, config: MagicMock) -> None:
    """E-3: a ``seasonNN-`` file that is not an image is never unlinked as an orphan season poster."""
    show = _show(tmp_path)
    video = show / "season02-finale.mkv"
    video.write_bytes(b"video")

    validate_structure(settings, config, dry_run=False, bus=EventBus())

    assert video.exists()


def test_season_poster_of_an_english_season_folder_is_kept(
    tmp_path: Path, settings: MagicMock, config: MagicMock
) -> None:
    """E-3: a season present as « Season 1 » keeps its poster: the season is read by its number."""
    show = _show(tmp_path)
    (show / "Season 1").mkdir()
    (show / "Season 1" / "S01E01 - Pilot.mkv").write_bytes(b"\x00")
    poster = show / "season01-poster.jpg"
    poster.write_bytes(b"art")

    validate_structure(settings, config, dry_run=False, bus=EventBus())

    assert poster.exists()


def test_orphan_episode_never_renamed_over_a_taken_name(tmp_path: Path, settings: MagicMock, config: MagicMock) -> None:
    """R6: an orphan episode whose name is taken in its season folder stays, both files kept, the collision told."""
    show = _show(tmp_path)
    season = show / "Saison 01"
    season.mkdir()
    (season / "Show.S01E01.mkv").write_bytes(b"first release")
    orphan = show / "Show.S01E01.mkv"
    orphan.write_bytes(b"second release")

    results = validate_structure(settings, config, dry_run=False, bus=EventBus())

    assert (season / "Show.S01E01.mkv").read_bytes() == b"first release"
    assert orphan.read_bytes() == b"second release"
    assert any("is taken" in w for r in results for w in r.warnings)
