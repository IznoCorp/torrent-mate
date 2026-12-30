"""Tests for the filesystem probe behind trailer-orphan classification.

``read_videos`` says whether a media directory absent from the
index still holds its media. Its answer routes the directory: holding media it
becomes an index gap to heal and keeps its trailers; holding none, its trailers
are true orphans. Its docstring promises a video "not inside a ``Trailers/``
subfolder", and the storage mounts are case-sensitive, so a trailer folder
written under the older lowercase name was descended into like an episode dir.

The legacy files are named ``{show} - Saison 1 - trailer.mp4``, whose stem ends
with "- trailer" and not "-trailer", so :func:`is_trailer_filename` does not
recognise them either — a trailer alone therefore answered for the media.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from personalscraper.core.clips import read_videos
from personalscraper.trailers.cli import _trailers_in_media_dir


def _holds_media(media_dir: Path) -> bool:
    """Whether a folder holds a film or an episode, as the purge reads it."""
    return bool(read_videos(media_dir).medium)


def _make_file(path: Path, size: int = 4096) -> None:
    """Create *path* and its parents, holding *size* bytes."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\0" * size)


class TestMediaDirHasContent:
    """Tests for what the purge reads of a folder — media present, or trailers only."""

    def test_a_legacy_trailer_folder_is_not_media(self, tmp_path: Path) -> None:
        """The defect: a show holding only its legacy trailer read as holding media."""
        show_dir = tmp_path / "Ahsoka (2023)"
        _make_file(show_dir / "trailers" / "Ahsoka - Saison 1 - trailer.mp4")
        assert _holds_media(show_dir) is False

    def test_a_canonical_trailer_folder_is_not_media(self, tmp_path: Path) -> None:
        """The spelling the probe already skipped keeps behaving as it did."""
        show_dir = tmp_path / "Ahsoka (2023)"
        _make_file(show_dir / "Trailers" / "Ahsoka (2023).mp4")
        assert _holds_media(show_dir) is False

    def test_an_episode_one_level_down_is_media(self, tmp_path: Path) -> None:
        """The TV layout the probe exists for still answers True."""
        show_dir = tmp_path / "Ahsoka (2023)"
        _make_file(show_dir / "Saison 01" / "Ahsoka - S01E01.mkv")
        assert _holds_media(show_dir) is True

    def test_a_flat_movie_video_is_media(self, tmp_path: Path) -> None:
        """The movie layout still answers True."""
        movie_dir = tmp_path / "Fight Club (1999)"
        _make_file(movie_dir / "Fight Club (1999).mkv")
        assert _holds_media(movie_dir) is True

    def test_a_show_with_both_a_trailer_folder_and_episodes_is_media(self, tmp_path: Path) -> None:
        """A characterization hold, green before and after — NOT a proof of the fix.

        The episode is found through the season directory whatever the trailer
        folder is called, so the skip plays no part. It is kept because it pins
        that the change subtracts nothing from a show that does hold its media,
        which is the direction a reader will worry about.
        """
        show_dir = tmp_path / "Ahsoka (2023)"
        _make_file(show_dir / "trailers" / "Ahsoka - Saison 1 - trailer.mp4")
        _make_file(show_dir / "Saison 01" / "Ahsoka - S01E01.mkv")
        assert _holds_media(show_dir) is True

    def test_a_directory_that_cannot_be_read_is_never_said_empty(self, tmp_path: Path) -> None:
        """An unmounted or moved folder raises: what it holds is unknown."""
        with pytest.raises(OSError):
            read_videos(tmp_path / "nothing here")


def test_the_film_is_never_listed_among_its_own_trailers(tmp_path: Path) -> None:
    """A film titled « …-trailer » the index does not know: the purge takes its trailers, under any name, never it."""
    film = tmp_path / "The Long-trailer (1954)"
    _make_file(film / "The Long-trailer.mkv")
    trailers = {
        film / "The Long-trailer (1954) - trailer #1 -trailer.mp4",
        film / "The Long-trailer (1954)-trailer.mp4",
    }
    for one in trailers:
        _make_file(one)

    assert set(_trailers_in_media_dir(film)) == trailers
