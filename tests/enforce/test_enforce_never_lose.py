"""Enforce never renames over, nor deletes, a staged file on a name collision (row 646, R6).

Every tree is real, under ``tmp_path``.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from personalscraper.core.event_bus import EventBus
from personalscraper.enforce.structure_validator import validate_structure
from personalscraper.reports.reasons import StepReason, StepReasonCode
from tests.fixtures.config import CANONICAL_STAGING_DIRS


@pytest.fixture
def config(tmp_path: Path) -> MagicMock:
    """Minimal config mock with canonical staging_dirs and staging path."""
    c = MagicMock()
    c.staging_dirs = CANONICAL_STAGING_DIRS
    c.paths.staging_dir = tmp_path
    return c


@pytest.mark.parametrize("dry_run", [False, True])
def test_a_root_episode_never_replaces_the_one_of_its_season_folder(
    tmp_path: Path, config: MagicMock, dry_run: bool
) -> None:
    """``Show S01E01.mkv`` at the root and in ``Saison 01/``: neither is replaced, the collision is reported."""
    show = tmp_path / "002-TVSHOWS" / "Show (2025)"
    (show / "Saison 01").mkdir(parents=True)
    (show / "Show S01E01.mkv").write_bytes(b"ROOT")
    (show / "Saison 01" / "Show S01E01.mkv").write_bytes(b"SEASON")

    results = validate_structure(MagicMock(), config, dry_run=dry_run, bus=EventBus())

    assert (show / "Show S01E01.mkv").read_bytes() == b"ROOT"
    assert (show / "Saison 01" / "Show S01E01.mkv").read_bytes() == b"SEASON"
    result = next(r for r in results if r.path == show)
    assert result.action != "repaired"
    assert (
        StepReason(
            StepReasonCode.ENFORCE_EPISODE_MOVE_FAILED,
            {"name": show.name, "file": "Show S01E01.mkv", "errorClass": "FileExistsError"},
        )
        in result.reasons
    )


def test_a_root_episode_with_a_free_place_is_still_moved(tmp_path: Path, config: MagicMock) -> None:
    """No collision: the orphan episode goes into its season folder, as before."""
    show = tmp_path / "002-TVSHOWS" / "Show (2025)"
    show.mkdir(parents=True)
    (show / "Show S01E01.mkv").write_bytes(b"ROOT")

    validate_structure(MagicMock(), config, dry_run=False, bus=EventBus())

    assert (show / "Saison 01" / "Show S01E01.mkv").read_bytes() == b"ROOT"
    assert not (show / "Show S01E01.mkv").exists()


def test_a_legacy_name_never_deletes_the_file_of_the_sanitized_name(tmp_path: Path, config: MagicMock) -> None:
    """``Avatar : x.jpg`` next to ``Avatar x.jpg`` with other bytes: neither is deleted, the collision is an error."""
    from personalscraper.enforce.file_sanitizer import sanitize_files

    movie = tmp_path / "001-MOVIES" / "Avatar (2025)"
    movie.mkdir(parents=True)
    (movie / "Avatar De feu-poster.jpg").write_bytes(b"good")
    (movie / "Avatar : De feu-poster.jpg").write_bytes(b"legacy")

    results = sanitize_files(MagicMock(), config, dry_run=False, bus=EventBus())

    assert (movie / "Avatar De feu-poster.jpg").read_bytes() == b"good"
    assert (movie / "Avatar : De feu-poster.jpg").read_bytes() == b"legacy"
    collision = [r for r in results if r.old_name == "Avatar : De feu-poster.jpg"]
    assert [r.action for r in collision] == ["error"]
    assert collision[0].new_name == "Avatar De feu-poster.jpg"
