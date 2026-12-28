"""Enforce's structure validation never unlinks on a name or on a failed read (row 682, E-1 to E-3).

Every tree is real, under ``tmp_path``.
"""

from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from personalscraper.core.event_bus import EventBus
from personalscraper.enforce.structure_validator import StructureResult, validate_structure
from personalscraper.reports.reasons import StepReasonCode
from tests._destruction_journal import RecordingJournal
from tests.fixtures.config import CANONICAL_STAGING_DIRS

_NFO_WITH_ID = '<movie><uniqueid type="tmdb">603</uniqueid></movie>'


@pytest.fixture
def config(tmp_path: Path) -> MagicMock:
    """Minimal config mock with canonical staging_dirs and staging path."""
    c = MagicMock()
    c.staging_dirs = CANONICAL_STAGING_DIRS
    c.paths.staging_dir = tmp_path
    return c


def _validate(config: MagicMock, folder: Path) -> StructureResult:
    """Run the structure validation and return the result of *folder*.

    Args:
        config: The config mock.
        folder: The medium folder to find in the results.

    Returns:
        Its :class:`StructureResult`.
    """
    results = validate_structure(MagicMock(), config, dry_run=False, bus=EventBus(), destruction=RecordingJournal())
    return next(r for r in results if r.path == folder)


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a file whatever its mode")
@pytest.mark.usefixtures("all_ours")
def test_an_extra_nfo_that_cannot_be_read_is_kept_and_reported(tmp_path: Path, config: MagicMock) -> None:
    """E-1: ``Film (2025).nfo`` fails to be read: it stays, a reason says so, and ``Film.nfo`` is untouched."""
    movie = tmp_path / "001-MOVIES" / "Film (2025)"
    movie.mkdir(parents=True)
    (movie / "Film.nfo").write_text(_NFO_WITH_ID)
    extra = movie / "Film (2025).nfo"
    extra.write_text(_NFO_WITH_ID)
    extra.chmod(0)
    try:
        result = _validate(config, movie)
    finally:
        if extra.exists():
            extra.chmod(0o644)

    assert extra.exists()
    assert not any(r.code is StepReasonCode.ENFORCE_EXTRA_NFO_REMOVED for r in result.fix_reasons)
    assert [r.code for r in result.reasons] == [StepReasonCode.ENFORCE_NFO_UNREADABLE]
    assert result.reasons[0].params["file"] == extra.name


@pytest.mark.usefixtures("all_ours")
@pytest.mark.parametrize(
    ("kept", "dropped"),
    [
        # A video whose stem merely contains a marker is not artwork, whatever it is named.
        (["Film-thumbs.mkv", "Film-thumb.jpg"], []),
        (["Film-thumb.mkv", "Film-thumb.jpg"], []),
        # A marker in the middle of the stem is not the marker of the stem.
        (["Film-poster.jpg", "Film-poster-alt.jpg"], []),
    ],
)
def test_duplicate_artwork_is_an_image_with_the_marker_at_the_end(
    tmp_path: Path, config: MagicMock, kept: list[str], dropped: list[str]
) -> None:
    """E-2: only an image whose stem ENDS with an artwork marker is grouped, so no video is lost."""
    movie = tmp_path / "001-MOVIES" / "Film (2025)"
    movie.mkdir(parents=True)
    for name in kept + dropped:
        (movie / name).write_bytes(b"X")

    _validate(config, movie)

    assert [(movie / n).exists() for n in kept] == [True] * len(kept)
    assert [(movie / n).exists() for n in dropped] == [False] * len(dropped)


@pytest.mark.usefixtures("all_ours")
def test_a_true_duplicate_image_is_still_reduced_to_one(tmp_path: Path, config: MagicMock) -> None:
    """E-2 narrows the grouping, not the repair: two images with the marker at the end leave one."""
    movie = tmp_path / "001-MOVIES" / "Film (2025)"
    movie.mkdir(parents=True)
    for name in ("Film-poster.jpg", "Film-poster.png"):
        (movie / name).write_bytes(b"X")

    _validate(config, movie)

    assert len(list(movie.iterdir())) == 1


@pytest.mark.usefixtures("all_ours")
def test_a_season_file_is_removed_only_for_an_image_and_a_season_number_that_is_absent(
    tmp_path: Path, config: MagicMock
) -> None:
    """E-3: the season is read by the number of ``Saison 1``/``Season 2``; a non-image ``seasonNN-`` file stays."""
    show = tmp_path / "002-TVSHOWS" / "Show (2025)"
    for folder in ("Saison 1", "Season 2"):
        (show / folder).mkdir(parents=True)
    for name in (
        "season01-poster.jpg",  # its folder is « Saison 1 »: the number is present
        "season02-poster.jpg",  # its folder is « Season 2 »
        "season05-extras.mkv",  # not an image: never unlinked on a name
        "season05-notes.nfo",
    ):
        (show / name).write_bytes(b"X")
    (show / "season09-poster.jpg").write_bytes(b"X")  # no season 9: the one orphan poster

    result = _validate(config, show)

    assert sorted(p.name for p in show.iterdir() if p.is_file()) == [
        "season01-poster.jpg",
        "season02-poster.jpg",
        "season05-extras.mkv",
        "season05-notes.nfo",
    ]
    assert [r.params["file"] for r in result.fix_reasons if r.code is StepReasonCode.ENFORCE_ORPHAN_POSTER_REMOVED] == [
        "season09-poster.jpg"
    ]
