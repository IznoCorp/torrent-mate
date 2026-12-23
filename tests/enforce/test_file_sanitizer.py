"""Tests for file_sanitizer module."""

import pytest

from personalscraper.core.event_bus import EventBus
from personalscraper.enforce.file_sanitizer import sanitize_files
from tests.fixtures.config import CANONICAL_STAGING_DIRS


@pytest.fixture
def settings():
    """Minimal settings mock (staging resolved from config.paths)."""
    from unittest.mock import MagicMock

    return MagicMock()


@pytest.fixture
def config(tmp_path):
    """Minimal config mock with canonical staging_dirs and staging path."""
    from unittest.mock import MagicMock

    c = MagicMock()
    c.staging_dirs = CANONICAL_STAGING_DIRS
    c.paths.staging_dir = tmp_path
    return c


def test_renames_colon_file(tmp_path, settings, config):
    """File with : in name → renamed to sanitized version."""
    movies = tmp_path / "001-MOVIES" / "Avatar (2025)"
    movies.mkdir(parents=True)
    colon_file = movies / "Avatar : De feu-poster.jpg"
    colon_file.write_bytes(b"\x00")

    results = sanitize_files(settings, config, dry_run=False, bus=EventBus())
    renamed = [r for r in results if r.action == "renamed"]
    assert len(renamed) == 1
    assert renamed[0].old_name == "Avatar : De feu-poster.jpg"
    assert not colon_file.exists()
    assert (movies / "Avatar De feu-poster.jpg").exists()


def test_keeps_both_files_when_sanitized_name_exists(tmp_path, settings, config):
    """Legacy file with : next to its sanitized name: nothing is deleted, the collision is reported."""
    movies = tmp_path / "001-MOVIES" / "Avatar (2025)"
    movies.mkdir(parents=True)
    (movies / "Avatar De feu-poster.jpg").write_bytes(b"good")
    (movies / "Avatar : De feu-poster.jpg").write_bytes(b"legacy")

    results = sanitize_files(settings, config, dry_run=False, bus=EventBus())
    collisions = [r for r in results if r.action == "name_collision"]
    assert len(collisions) == 1
    assert collisions[0].old_name == "Avatar : De feu-poster.jpg"
    assert collisions[0].new_name == "Avatar De feu-poster.jpg"
    assert (movies / "Avatar : De feu-poster.jpg").read_bytes() == b"legacy"
    assert (movies / "Avatar De feu-poster.jpg").read_bytes() == b"good"


def test_renames_directory_with_colon(tmp_path, settings, config):
    """Directory with : in name → renamed."""
    movies = tmp_path / "001-MOVIES"
    movies.mkdir(parents=True)
    bad_dir = movies / "Spirale : L'Héritage de Saw (2021)"
    bad_dir.mkdir()
    (bad_dir / "movie.nfo").write_text("<movie/>")

    results = sanitize_files(settings, config, dry_run=False, bus=EventBus())
    renamed_dirs = [r for r in results if r.action == "renamed" and "Spirale" in (r.old_name or "")]
    assert len(renamed_dirs) == 1
    assert (movies / "Spirale L'Héritage de Saw (2021)").exists()


def test_deletes_ds_store(tmp_path, settings, config):
    """All .DS_Store files are removed recursively."""
    movies = tmp_path / "001-MOVIES" / "Film (2025)"
    movies.mkdir(parents=True)
    (movies / ".DS_Store").write_bytes(b"\x00")
    actors = movies / ".actors"
    actors.mkdir()
    (actors / ".DS_Store").write_bytes(b"\x00")

    results = sanitize_files(settings, config, dry_run=False, bus=EventBus())
    ds = [r for r in results if r.action == "deleted_ds_store"]
    assert len(ds) == 2


def test_deletes_resource_forks(tmp_path, settings, config):
    """._* resource fork files are removed."""
    movies = tmp_path / "001-MOVIES" / "Film (2025)"
    movies.mkdir(parents=True)
    (movies / "._Film.mkv").write_bytes(b"\x00")

    results = sanitize_files(settings, config, dry_run=False, bus=EventBus())
    deleted = [r for r in results if r.action == "deleted_resource_fork"]
    assert len(deleted) == 1


def test_dry_run_no_changes(tmp_path, settings, config):
    """Dry run: report actions but don't modify filesystem."""
    movies = tmp_path / "001-MOVIES" / "Film (2025)"
    movies.mkdir(parents=True)
    colon_file = movies / "Film : Title-poster.jpg"
    colon_file.write_bytes(b"\x00")

    results = sanitize_files(settings, config, dry_run=True, bus=EventBus())
    assert len(results) > 0
    assert colon_file.exists()


def test_idempotent_second_run(tmp_path, settings, config):
    """Second run after sanitization → 0 actions."""
    movies = tmp_path / "001-MOVIES" / "Film (2025)"
    movies.mkdir(parents=True)
    (movies / "Film : Title-poster.jpg").write_bytes(b"\x00")

    sanitize_files(settings, config, dry_run=False, bus=EventBus())
    results2 = sanitize_files(settings, config, dry_run=False, bus=EventBus())
    actions = [r for r in results2 if r.action != "skipped"]
    assert len(actions) == 0
