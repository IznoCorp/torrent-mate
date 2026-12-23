"""Tests for the enforce step orchestrator.

Verifies that run_enforce() correctly chains sanitize → structure → coherence
and produces a valid StepReport.
"""

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from personalscraper.core.event_bus import EventBus
from personalscraper.enforce.run import run_enforce
from tests.fixtures.config import CANONICAL_STAGING_DIRS


@pytest.fixture
def settings():
    """Minimal settings mock (staging resolved from config.paths)."""
    return MagicMock()


@pytest.fixture
def enforce_config(tmp_path, test_config):
    """Config mock with staging_dirs and staging path set to tmp_path.

    Forwards classifier-relevant attributes from test_config so that
    coherence checks (classify_from_nfo) function correctly.

    Args:
        tmp_path: Pytest temporary directory used as staging root.
        test_config: Full Config fixture from tests/fixtures/config.py.

    Returns:
        MagicMock with staging_dirs, paths.staging_dir, and classifier
        attributes forwarded from test_config.
    """
    c = MagicMock()
    c.staging_dirs = CANONICAL_STAGING_DIRS
    c.paths.staging_dir = tmp_path
    c.category_rules = test_config.category_rules
    c.genre_mapping = test_config.genre_mapping
    c.anime_rule = test_config.anime_rule
    c.categories = test_config.categories
    return c


def test_empty_staging_returns_empty_report(tmp_path, settings, enforce_config):
    """No media dirs → StepReport with 0 counts."""
    report = run_enforce(settings, enforce_config, dry_run=False, event_bus=EventBus())
    assert report.name == "enforce"
    assert report.success_count == 0
    assert report.error_count == 0


def test_clean_items_produces_skip_report(tmp_path, settings, enforce_config):
    """Clean items → success_count=0, skip_count>0."""
    movie = tmp_path / "001-MOVIES" / "Film (2025)"
    movie.mkdir(parents=True)
    (movie / "Film.nfo").write_text(
        '<movie><uniqueid type="tmdb">1</uniqueid><uniqueid type="imdb">tt1</uniqueid></movie>'
    )
    (movie / "Film.mkv").write_bytes(b"\x00")
    (movie / "Film-poster.jpg").write_bytes(b"\x00")

    report = run_enforce(settings, enforce_config, dry_run=False, event_bus=EventBus())
    assert report.name == "enforce"
    assert report.error_count == 0


def test_items_with_issues_produces_success(tmp_path, settings, enforce_config):
    """Items needing fixes → success_count > 0."""
    movie = tmp_path / "001-MOVIES" / "Film (2025)"
    movie.mkdir(parents=True)
    (movie / "Film.nfo").write_text('<movie><uniqueid type="tmdb">1</uniqueid></movie>')
    (movie / "Film.mkv").write_bytes(b"\x00")
    (movie / ".DS_Store").write_bytes(b"\x00")  # Will be cleaned by sanitizer
    (movie / "Film.MULTI.nfo").write_text("<movie/>")  # Will be cleaned by structure

    report = run_enforce(settings, enforce_config, dry_run=False, event_bus=EventBus())
    assert report.name == "enforce"
    assert report.success_count > 0
    assert not (movie / ".DS_Store").exists()
    assert not (movie / "Film.MULTI.nfo").exists()


def test_warnings_collected_from_coherence(tmp_path, settings, enforce_config):
    """Coherence warnings appear in report."""
    movie = tmp_path / "001-MOVIES" / "Bad (2025)"
    movie.mkdir(parents=True)
    (movie / "Bad.nfo").write_text("<movie><title>Bad</title></movie>")  # No IDs

    report = run_enforce(settings, enforce_config, dry_run=False, event_bus=EventBus())
    assert len(report.warnings) > 0
    assert any("missing" in w.lower() for w in report.warnings)


def test_name_collision_is_warned_and_counted_skipped(
    tmp_path: Path, settings: MagicMock, enforce_config: MagicMock
) -> None:
    """A ``:``-named file next to its sanitized name: both kept, one collision warning, counted skipped (row 646)."""
    movie = tmp_path / "001-MOVIES" / "Film (2025)"
    movie.mkdir(parents=True)
    (movie / "Film De feu.fr.srt").write_bytes(b"good")
    baseline = run_enforce(settings, enforce_config, dry_run=False, event_bus=EventBus())
    (movie / "Film : De feu.fr.srt").write_bytes(b"legacy")

    report = run_enforce(settings, enforce_config, dry_run=False, event_bus=EventBus())

    collisions = [w for w in report.warnings if w.startswith("[sanitize:name_collision] ")]
    assert collisions == ["[sanitize:name_collision] Film : De feu.fr.srt → Film De feu.fr.srt is taken, both kept"]
    assert report.skip_count == baseline.skip_count + 1
    assert (movie / "Film : De feu.fr.srt").read_bytes() == b"legacy"
    assert (movie / "Film De feu.fr.srt").read_bytes() == b"good"


def test_no_later_step_removes_a_file_a_name_collision_kept(
    tmp_path: Path, settings: MagicMock, enforce_config: MagicMock
) -> None:
    """Two posters a sanitized-name collision kept both stay through the structure step of the same pass.

    On origin/prod the collision kept both files and told it, then the duplicate-artwork removal of the same
    pass unlinked the non-canonical one: a file the pass had just promised to keep (wave 3).
    """
    movie = tmp_path / "001-MOVIES" / "Film (2025)"
    movie.mkdir(parents=True)
    (movie / "Film-poster.jpg").write_bytes(b"canonical")
    (movie / "Film?-poster.jpg").write_bytes(b"the other release's poster")

    report = run_enforce(settings, enforce_config, dry_run=False, event_bus=EventBus())

    assert (movie / "Film-poster.jpg").read_bytes() == b"canonical"
    assert (movie / "Film?-poster.jpg").read_bytes() == b"the other release's poster"
    assert any(w.startswith("[sanitize:name_collision] Film?-poster.jpg") for w in report.warnings)


def test_a_poster_a_collision_kept_stays_when_its_folder_is_renamed_in_the_same_pass(
    tmp_path: Path, settings: MagicMock, enforce_config: MagicMock
) -> None:
    """The kept poster of a folder the sanitizer renames in the same pass stays (correction 1, finding 1).

    The collision is recorded under ``Film? (2025)``, the folder is then renamed ``Film (2025)``: on the round-1
    head ``kept`` held the old folder's paths and the structure step removed ``Film?-poster.jpg``.
    """
    movie = tmp_path / "001-MOVIES" / "Film? (2025)"
    movie.mkdir(parents=True)
    (movie / "Film-poster.jpg").write_bytes(b"canonical")
    (movie / "Film?-poster.jpg").write_bytes(b"the other release's poster")

    run_enforce(settings, enforce_config, dry_run=False, event_bus=EventBus())

    renamed = tmp_path / "001-MOVIES" / "Film (2025)"
    assert sorted(p.name for p in renamed.iterdir()) == ["Film-poster.jpg", "Film?-poster.jpg"]
    assert (renamed / "Film?-poster.jpg").read_bytes() == b"the other release's poster"


def test_the_collision_target_a_collision_kept_stays_when_it_is_not_the_canonical_poster(
    tmp_path: Path, settings: MagicMock, enforce_config: MagicMock
) -> None:
    """The sanitized-name side of a collision (``Film-poster.jpg``) stays beside the canonical poster.

    Pins the second half of ``kept``: the collision's target name, which the duplicate-artwork removal would
    otherwise take for a duplicate of ``Movie-poster.jpg``.
    """
    movie = tmp_path / "001-MOVIES" / "Movie (2025)"
    movie.mkdir(parents=True)
    (movie / "Movie-poster.jpg").write_bytes(b"canonical")
    (movie / "Film-poster.jpg").write_bytes(b"target")
    (movie / "Film?-poster.jpg").write_bytes(b"source")

    run_enforce(settings, enforce_config, dry_run=False, event_bus=EventBus())

    assert (movie / "Film-poster.jpg").read_bytes() == b"target"
    assert (movie / "Film?-poster.jpg").read_bytes() == b"source"


def test_an_extra_nfo_a_collision_kept_stays(tmp_path: Path, settings: MagicMock, enforce_config: MagicMock) -> None:
    """An extra NFO a sanitized-name collision of the same pass kept is never removed (correction 1, finding 4).

    On the round-1 head the extra-NFO removal unlinked ``Film?.nfo``, a sheet with no id the collision kept.
    """
    movie = tmp_path / "001-MOVIES" / "Film (2025)"
    movie.mkdir(parents=True)
    (movie / "Film.nfo").write_text("<movie><title>Film</title></movie>")
    (movie / "Film?.nfo").write_text("<movie><title>Other</title></movie>")

    report = run_enforce(settings, enforce_config, dry_run=False, event_bus=EventBus())

    assert (movie / "Film?.nfo").read_text() == "<movie><title>Other</title></movie>"
    assert any("Extra NFO Film?.nfo kept: a name collision of this pass kept it" in w for w in report.warnings)


def test_a_season_poster_a_collision_kept_stays_without_its_season(
    tmp_path: Path, settings: MagicMock, enforce_config: MagicMock
) -> None:
    """An orphan season poster a sanitized-name collision of the same pass kept is never removed (correction 1).

    On the round-1 head the orphan-season-poster removal unlinked ``season03-poster.jpg``, the collision's target.
    """
    show = tmp_path / "002-TVSHOWS" / "Show (2024)"
    (show / "Saison 01").mkdir(parents=True)
    (show / "season03-poster.jpg").write_bytes(b"target")
    (show / "season03?-poster.jpg").write_bytes(b"source")

    report = run_enforce(settings, enforce_config, dry_run=False, event_bus=EventBus())

    assert (show / "season03-poster.jpg").read_bytes() == b"target"
    assert (show / "season03?-poster.jpg").read_bytes() == b"source"
    assert any("Season poster season03-poster.jpg kept" in w for w in report.warnings)


def test_a_duplicate_artwork_removal_says_what_it_removes_and_keeps(
    tmp_path: Path, settings: MagicMock, enforce_config: MagicMock
) -> None:
    """A duplicate poster no collision kept is still removed, and the fix names both the removed and the kept."""
    movie = tmp_path / "001-MOVIES" / "Film (2025)"
    movie.mkdir(parents=True)
    (movie / "Film-poster.jpg").write_bytes(b"canonical")
    (movie / "Film-poster (1).jpg").write_bytes(b"copy")

    report = run_enforce(settings, enforce_config, dry_run=False, event_bus=EventBus())

    assert not (movie / "Film-poster (1).jpg").exists()
    assert any("Removed duplicate artwork: Film-poster (1).jpg (kept Film-poster.jpg)" in d for d in report.details)
