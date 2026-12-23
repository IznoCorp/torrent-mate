"""Enforce never renames over, nor deletes, a staged file on a name collision (row 646, R6).

Every tree is real, under ``tmp_path``.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from personalscraper.core.event_bus import EventBus
from personalscraper.enforce import file_sanitizer as sanitizer_module
from personalscraper.enforce.file_sanitizer import SanitizeResult, sanitize_files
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
    """``Show S01E01.mkv`` at the root and in ``Saison 01/``: neither is replaced, the collision is reported.

    Ruling (a) of the auditor: the collision is told as the sanitizer tells one, ``name_collision`` naming
    both paths, not as a failed move.
    """
    show = tmp_path / "002-TVSHOWS" / "Show (2025)"
    (show / "Saison 01").mkdir(parents=True)
    (show / "Show S01E01.mkv").write_bytes(b"ROOT")
    (show / "Saison 01" / "Show S01E01.mkv").write_bytes(b"SEASON")

    results = validate_structure(MagicMock(), config, dry_run=dry_run, bus=EventBus())

    assert (show / "Show S01E01.mkv").read_bytes() == b"ROOT"
    assert (show / "Saison 01" / "Show S01E01.mkv").read_bytes() == b"SEASON"
    result = next(r for r in results if r.path == show)
    assert result.action != "repaired"
    _assert_told_as_a_collision(result.reasons)


def _assert_told_as_a_collision(reasons: list[StepReason]) -> None:
    """Check that a root episode whose place in ``Saison 01/`` is taken is told as a name collision, not a failed move.

    Args:
        reasons: The show's structure reasons.
    """
    collision = StepReason(
        StepReasonCode.ENFORCE_NAME_COLLISION, {"name": "Show S01E01.mkv", "newName": "Saison 01/Show S01E01.mkv"}
    )
    assert collision in reasons
    assert StepReasonCode.ENFORCE_EPISODE_MOVE_FAILED not in {reason.code for reason in reasons}


def test_a_dangling_link_in_the_season_folder_is_a_taken_place(tmp_path: Path, config: MagicMock) -> None:
    """``exists()`` follows the link and answers False: the move would replace the link. The place is taken."""
    show = tmp_path / "002-TVSHOWS" / "Show (2025)"
    (show / "Saison 01").mkdir(parents=True)
    (show / "Show S01E01.mkv").write_bytes(b"ROOT")
    (show / "Saison 01" / "Show S01E01.mkv").symlink_to(show / "gone.mkv")

    results = validate_structure(MagicMock(), config, dry_run=False, bus=EventBus())

    assert (show / "Show S01E01.mkv").read_bytes() == b"ROOT"
    assert (show / "Saison 01" / "Show S01E01.mkv").is_symlink()
    _assert_told_as_a_collision(next(r for r in results if r.path == show).reasons)


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads every directory")
def test_a_season_folder_that_cannot_be_read_is_a_taken_place(tmp_path: Path, config: MagicMock) -> None:
    """``Saison 01/`` answers EACCES: its entry cannot be told free, so the root episode stays and is reported."""
    show = tmp_path / "002-TVSHOWS" / "Show (2025)"
    season = show / "Saison 01"
    season.mkdir(parents=True)
    (show / "Show S01E01.mkv").write_bytes(b"ROOT")
    (season / "Show S01E01.mkv").write_bytes(b"SEASON")
    season.chmod(0)
    try:
        results = validate_structure(MagicMock(), config, dry_run=False, bus=EventBus())
    finally:
        season.chmod(0o700)

    assert (show / "Show S01E01.mkv").read_bytes() == b"ROOT"
    assert (season / "Show S01E01.mkv").read_bytes() == b"SEASON"
    _assert_told_as_a_collision(next(r for r in results if r.path == show).reasons)


def test_a_root_episode_with_a_free_place_is_still_moved(tmp_path: Path, config: MagicMock) -> None:
    """No collision: the orphan episode goes into its season folder, as before."""
    show = tmp_path / "002-TVSHOWS" / "Show (2025)"
    show.mkdir(parents=True)
    (show / "Show S01E01.mkv").write_bytes(b"ROOT")

    validate_structure(MagicMock(), config, dry_run=False, bus=EventBus())

    assert (show / "Saison 01" / "Show S01E01.mkv").read_bytes() == b"ROOT"
    assert not (show / "Show S01E01.mkv").exists()


def _sanitize(config: MagicMock, *, dry_run: bool = False) -> list[SanitizeResult]:
    """Run the sanitizer over the staging tree."""
    return sanitize_files(MagicMock(), config, dry_run=dry_run, bus=EventBus())


def _movie(tmp_path: Path) -> Path:
    """Create an empty staged movie folder."""
    movie = tmp_path / "001-MOVIES" / "Avatar (2025)"
    movie.mkdir(parents=True)
    return movie


@pytest.mark.parametrize("dry_run", [False, True])
def test_a_legacy_file_name_collision_deletes_and_renames_nothing(
    tmp_path: Path, config: MagicMock, dry_run: bool
) -> None:
    """``Avatar : x.jpg`` next to ``Avatar x.jpg`` with other bytes: both stay, one collision result, dry-run too."""
    movie = _movie(tmp_path)
    (movie / "Avatar De feu-poster.jpg").write_bytes(b"good")
    (movie / "Avatar : De feu-poster.jpg").write_bytes(b"legacy")

    results = _sanitize(config, dry_run=dry_run)

    assert (movie / "Avatar De feu-poster.jpg").read_bytes() == b"good"
    assert (movie / "Avatar : De feu-poster.jpg").read_bytes() == b"legacy"
    assert [(r.action, r.old_name, r.new_name) for r in results] == [
        ("name_collision", "Avatar : De feu-poster.jpg", "Avatar De feu-poster.jpg")
    ]


def test_a_dangling_link_on_the_sanitized_name_is_a_collision(tmp_path: Path, config: MagicMock) -> None:
    """``exists()`` follows the link and answers False: the rename would replace it. The place is taken."""
    movie = _movie(tmp_path)
    (movie / "Avatar De feu-poster.jpg").symlink_to(movie / "gone.jpg")
    (movie / "Avatar : De feu-poster.jpg").write_bytes(b"legacy")

    results = _sanitize(config)

    assert (movie / "Avatar De feu-poster.jpg").is_symlink()
    assert (movie / "Avatar : De feu-poster.jpg").read_bytes() == b"legacy"
    assert [r.action for r in results] == ["name_collision"]


def test_a_place_that_cannot_be_read_is_never_renamed_over(
    tmp_path: Path, config: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The sanitized name's stat answers EACCES: it cannot be told free, so the legacy file is not renamed."""
    movie = _movie(tmp_path)
    (movie / "Avatar De feu-poster.jpg").write_bytes(b"good")
    (movie / "Avatar : De feu-poster.jpg").write_bytes(b"legacy")
    real_lstat, real_stat = Path.lstat, Path.stat
    real_sanitize = sanitizer_module.sanitize_filename
    armed: list[bool] = []

    def failing(real: Callable[..., os.stat_result]) -> Callable[..., os.stat_result]:
        """Wrap a stat so that it fails on the sanitized name, once the sanitizer has computed it."""

        def wrapped(self: Path, *args: object, **kwargs: object) -> os.stat_result:
            if armed and self.name == "Avatar De feu-poster.jpg":
                raise PermissionError(13, "Permission denied")
            return real(self, *args, **kwargs)

        return wrapped

    def sanitize(name: str) -> str:
        """Arm the failure: the listing is over, the next look at the target is the sanitizer's own."""
        armed.append(True)
        return real_sanitize(name)

    monkeypatch.setattr(Path, "lstat", failing(real_lstat))
    monkeypatch.setattr(Path, "stat", failing(real_stat))
    monkeypatch.setattr(sanitizer_module, "sanitize_filename", sanitize)

    results = _sanitize(config)

    assert (movie / "Avatar : De feu-poster.jpg").read_bytes() == b"legacy"
    assert (movie / "Avatar De feu-poster.jpg").read_bytes() == b"good"
    assert [r.action for r in results] == ["name_collision"]


@pytest.mark.parametrize("dry_run", [False, True])
def test_a_directory_name_collision_is_one_reported_result(tmp_path: Path, config: MagicMock, dry_run: bool) -> None:
    """``Extras: cut`` next to ``Extras cut``: neither is merged nor renamed, and the collision is a result."""
    movie = _movie(tmp_path)
    (movie / "Extras cut").mkdir()
    (movie / "Extras cut" / "a.mkv").write_bytes(b"A")
    (movie / "Extras: cut").mkdir()
    (movie / "Extras: cut" / "b.mkv").write_bytes(b"B")

    results = _sanitize(config, dry_run=dry_run)

    assert (movie / "Extras cut" / "a.mkv").read_bytes() == b"A"
    assert (movie / "Extras: cut" / "b.mkv").read_bytes() == b"B"
    assert [(r.action, r.old_name, r.new_name) for r in results] == [("name_collision", "Extras: cut", "Extras cut")]


@pytest.mark.skipif(os.geteuid() == 0, reason="root renames in any directory")
def test_a_directory_rename_that_fails_is_reported_as_failed(tmp_path: Path, config: MagicMock) -> None:
    """The movie folder is read-only: ``d.rename`` raises, and the result must not say ``renamed``."""
    movie = _movie(tmp_path)
    (movie / "Extras: cut").mkdir()
    movie.chmod(0o500)
    try:
        results = _sanitize(config)
    finally:
        movie.chmod(0o700)

    assert (movie / "Extras: cut").is_dir()
    assert [(r.action, r.old_name) for r in results] == [("error", "Extras: cut")]


@pytest.mark.parametrize("dry_run", [False, True], ids=["real", "dry-run"])
def test_two_files_sanitized_alike_give_one_rename_and_one_collision(
    tmp_path: Path, config: MagicMock, dry_run: bool
) -> None:
    """``a*.srt`` and ``a?.srt`` both sanitize to ``a.srt``: the preview reports what the real run does."""
    movie = _movie(tmp_path)
    (movie / "a*.srt").write_bytes(b"STAR")
    (movie / "a?.srt").write_bytes(b"QUESTION")

    results = _sanitize(config, dry_run=dry_run)

    assert sorted((r.action, r.new_name) for r in results) == [("name_collision", "a.srt"), ("renamed", "a.srt")]
    kept = {path.read_bytes() for path in movie.iterdir()}
    assert kept == {b"STAR", b"QUESTION"}


@pytest.mark.parametrize("dry_run", [False, True], ids=["real", "dry-run"])
def test_two_directories_sanitized_alike_give_one_rename_and_one_collision(
    tmp_path: Path, config: MagicMock, dry_run: bool
) -> None:
    """``Extras*`` and ``Extras?`` both sanitize to ``Extras``: the preview reports what the real run does."""
    movie = _movie(tmp_path)
    for name, data in (("Extras*", b"STAR"), ("Extras?", b"QUESTION")):
        (movie / name).mkdir()
        (movie / name / "cut.mkv").write_bytes(data)

    results = _sanitize(config, dry_run=dry_run)

    assert sorted((r.action, r.new_name) for r in results) == [("name_collision", "Extras"), ("renamed", "Extras")]
    kept = {path.read_bytes() for path in movie.glob("*/cut.mkv")}
    assert kept == {b"STAR", b"QUESTION"}
