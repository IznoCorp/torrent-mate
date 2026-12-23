"""The clean step merges two staged folders only on a proven identity (v0 hotfix wave 2, row 660 N-1).

A fuzzy title (dedup) or a cleaned name (reclean) matched two different media and merged one into the other,
the source's files overwriting the target's. A merge now needs both folders' provider ids read and equal.
"""

from __future__ import annotations

from pathlib import Path

from personalscraper.process.dedup import dedup_folders
from personalscraper.process.reclean import reclean_folders


def _nfo(folder: Path, tmdb: str) -> None:
    """Write a movie NFO carrying *tmdb* into *folder*."""
    (folder / "identity.nfo").write_text(f'<movie><uniqueid type="tmdb">{tmdb}</uniqueid></movie>')


def test_dedup_leaves_an_unproven_pair_apart(tmp_path: Path) -> None:
    """Two folders a fuzzy title matches, with no identity read, are never merged."""
    first = tmp_path / "Shrinking"
    second = tmp_path / "Shrinking (2023)"
    first.mkdir()
    second.mkdir()
    (first / "movie.mkv").write_bytes(b"first medium")
    (second / "movie.mkv").write_bytes(b"second medium")

    merged, failed = dedup_folders(tmp_path)

    assert (merged, failed) == (0, 0)
    assert (first / "movie.mkv").read_bytes() == b"first medium"
    assert (second / "movie.mkv").read_bytes() == b"second medium"


def test_dedup_leaves_two_different_ids_apart(tmp_path: Path) -> None:
    """Two folders whose ids differ are two media: never merged."""
    first = tmp_path / "Shrinking"
    second = tmp_path / "Shrinking (2023)"
    first.mkdir()
    second.mkdir()
    _nfo(first, "1")
    _nfo(second, "2")

    assert dedup_folders(tmp_path) == (0, 0)
    assert first.is_dir() and second.is_dir()


def test_reclean_never_merges_into_an_unproven_folder(tmp_path: Path) -> None:
    """A polluted folder whose cleaned name is taken by an unproven folder stays apart, both whole."""
    existing = tmp_path / "Movie Title (2024)"
    existing.mkdir()
    (existing / "movie.mkv").write_bytes(b"the staged medium")
    polluted = tmp_path / "Movie.Title.2024.1080p.BluRay.x264-GROUP"
    polluted.mkdir()
    (polluted / "movie.mkv").write_bytes(b"another medium")

    reclean_folders(tmp_path)

    assert (existing / "movie.mkv").read_bytes() == b"the staged medium"
    assert (polluted / "movie.mkv").read_bytes() == b"another medium"
