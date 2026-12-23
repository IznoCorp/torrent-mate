"""A trailer is not the media's video (row 784): ``video_present`` fails on a folder holding only a trailer.

A staged remnant holding an NFO and a trailer passed verify and would replace the filed copy at dispatch.
Every tree is real, under ``tmp_path``.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from personalscraper.naming_patterns import PATTERNS
from personalscraper.verify.checks.base import CheckContext, CheckStage, Severity
from personalscraper.verify.checks.structure import VideoPresent


def _video_present(media_dir: Path, media_type: str) -> tuple[bool, Severity]:
    """Run ``video_present`` on *media_dir*.

    Args:
        media_dir: The medium's folder.
        media_type: ``movie`` or ``tvshow``.

    Returns:
        Whether it passed, and its severity.
    """
    ctx = CheckContext(
        media_dir=media_dir, media_type=media_type, stage=CheckStage.DISPATCH, config=MagicMock(), patterns=PATTERNS
    )
    [result] = VideoPresent().run(ctx)
    return result.passed, result.severity


def test_a_film_folder_holding_only_its_nfo_and_its_trailer_is_blocked(tmp_path: Path) -> None:
    """Row 784: the flat Plex trailer ``<name>-trailer.mkv`` is not the film; the folder is blocked."""
    film = tmp_path / "Dune (2021)"
    film.mkdir()
    (film / "Dune.nfo").write_text('<movie><uniqueid type="tmdb">438631</uniqueid></movie>', encoding="utf-8")
    (film / "Dune-trailer.mkv").write_bytes(b"trailer")

    assert _video_present(film, "movie") == (False, Severity.ERROR)


@pytest.mark.parametrize("trailer", ["Trailers/Dune.mkv", "Show-trailer.mkv"])
def test_a_show_folder_holding_only_a_trailer_is_blocked(tmp_path: Path, trailer: str) -> None:
    """Row 784, the show's side: a trailer, flat or in ``Trailers/``, is not an episode."""
    show = tmp_path / "Show (2020)"
    (show / trailer).parent.mkdir(parents=True, exist_ok=True)
    (show / "tvshow.nfo").write_text("<tvshow/>", encoding="utf-8")
    (show / trailer).write_bytes(b"trailer")

    assert _video_present(show, "tvshow") == (False, Severity.ERROR)


def test_a_film_with_its_video_beside_its_trailer_passes(tmp_path: Path) -> None:
    """The film's own video beside its trailer is present."""
    film = tmp_path / "Dune (2021)"
    film.mkdir()
    (film / "Dune.mkv").write_bytes(b"film")
    (film / "Dune-trailer.mkv").write_bytes(b"trailer")

    assert _video_present(film, "movie") == (True, Severity.ERROR)
