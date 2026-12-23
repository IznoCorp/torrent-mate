"""The sorter never replaces a staged film on a title match (v0 hotfix wave 2, row 646 R3).

A staged film may be the only copy of a download; the sorter replaced it whenever a new folder's cleaned name
matched, by fuzzy title. It is now replaced only when both folders' provider ids are read and equal.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from personalscraper.conf.models.config import Config
from personalscraper.conf.staging import folder_name
from personalscraper.sorter.cleaner import NameCleaner
from personalscraper.sorter.sorter import REPLACE_MERGE_LANDING, REPLACE_UNLISTED, REPLACE_UNPROVEN, Sorter
from tests.fixtures.config import CANONICAL_STAGING_DIRS


@pytest.fixture
def config(tmp_path: Path) -> Config:
    """A Config with the canonical staging layout under tmp_path."""
    return Config.model_validate(
        {
            "paths": {
                "torrent_complete_dir": str(tmp_path / "torrents"),
                "staging_dir": str(tmp_path / "staging"),
                "data_dir": str(tmp_path / ".data"),
            },
            "disks": [{"id": "disk_a", "path": str(tmp_path / "disk_a"), "categories": ["movies"]}],
            "staging_dirs": [s.model_dump() for s in CANONICAL_STAGING_DIRS],
        }
    )


def _staged_pair(config: Config, nfo_new: str | None, nfo_old: str | None) -> tuple[Path, Path]:
    """A new film folder and the staged film its cleaned name matches, each with an optional NFO."""
    staging = config.paths.staging_dir
    for entry in config.staging_dirs:
        (staging / folder_name(entry)).mkdir(parents=True, exist_ok=True)
    src = staging / "Movie.Title.2024.1080p"
    src.mkdir()
    (src / "movie.mkv").write_bytes(b"new release")
    dest = staging / "001-MOVIES" / NameCleaner().clean_for_folder(src.name)
    dest.mkdir()
    (dest / "Movie Title.mkv").write_bytes(b"staged film, the only copy")
    if nfo_new is not None:
        (src / "movie.nfo").write_text(nfo_new)
    if nfo_old is not None:
        (dest / "Movie Title.nfo").write_text(nfo_old)
    return src, dest


@pytest.mark.parametrize(
    ("nfo_new", "nfo_old"),
    [
        (None, None),
        ('<movie><uniqueid type="tmdb">1</uniqueid></movie>', None),
        ('<movie><uniqueid type="tmdb">1</uniqueid></movie>', '<movie><uniqueid type="imdb">tt2</uniqueid></movie>'),
        ('<movie><uniqueid type="tmdb">1</uniqueid></movie>', '<movie><uniqueid type="tmdb">2</uniqueid></movie>'),
    ],
    ids=["no-nfo", "one-side", "no-shared-provider", "different-ids"],
)
def test_unproven_replace_keeps_the_staged_film(config: Config, nfo_new: str | None, nfo_old: str | None) -> None:
    """A title match with no proven identity is skipped: the staged film and the new folder both stay."""
    src, dest = _staged_pair(config, nfo_new, nfo_old)

    result = Sorter(config=config).sort_item(src, config.paths.staging_dir)

    assert result.status == "skipped"
    assert result.message == REPLACE_UNPROVEN
    assert (dest / "Movie Title.mkv").read_bytes() == b"staged film, the only copy"
    assert (src / "movie.mkv").exists()


def test_dry_run_refuses_an_unproven_replace_like_the_real_run(config: Config) -> None:
    """A dry run reports the refusal the real run meets."""
    src, _dest = _staged_pair(config, None, None)

    result = Sorter(config=config, dry_run=True).sort_item(src, config.paths.staging_dir)

    assert result.status == "skipped"


def test_proven_replace_still_replaces(config: Config) -> None:
    """Both NFOs read and equal on a provider: the staged film is replaced, as before."""
    nfo = '<movie><uniqueid type="tmdb">7</uniqueid></movie>'
    src, dest = _staged_pair(config, nfo, nfo)

    result = Sorter(config=config).sort_item(src, config.paths.staging_dir)

    assert result.status == "moved"
    assert (dest / "movie.mkv").read_bytes() == b"new release"


def test_unreadable_nfo_keeps_the_staged_film(config: Config) -> None:
    """The staged film's NFO cannot be read: the identity is not proven, nothing is renamed or deleted."""
    nfo = '<movie><uniqueid type="tmdb">7</uniqueid></movie>'
    src, dest = _staged_pair(config, nfo, nfo)
    unreadable = dest / "Movie Title.nfo"
    unreadable.chmod(0)
    try:
        result = Sorter(config=config).sort_item(src, config.paths.staging_dir)
    finally:
        unreadable.chmod(0o644)

    assert result.status == "skipped"
    assert (dest / "Movie Title.mkv").read_bytes() == b"staged film, the only copy"
    assert (src / "movie.mkv").exists()


def test_a_proven_replace_keeps_a_staged_film_holding_a_merge_landing(config: Config) -> None:
    """A staged film holding a ``.merging-`` landing is never replaced whole, even on a proven identity.

    The landing an interrupted merge left may hold the only copy (wave 3, correction 1). On the round-1 head the
    replace removed the old folder with it.
    """
    nfo = '<movie><uniqueid type="tmdb">7</uniqueid></movie>'
    src, dest = _staged_pair(config, nfo, nfo)
    (dest / ".merging-Movie Title.mkv").write_bytes(b"landing")

    result = Sorter(config=config).sort_item(src, config.paths.staging_dir)

    assert result.status == "skipped"
    assert result.message == REPLACE_MERGE_LANDING
    assert (dest / ".merging-Movie Title.mkv").read_bytes() == b"landing"
    assert (src / "movie.mkv").exists()


def test_a_proven_replace_keeps_a_staged_film_with_a_folder_it_cannot_list(config: Config) -> None:
    """A staged film holding a subfolder at ``chmod 000`` is never replaced whole: what it hides is unknown.

    On c36a9d0 ``rglob`` skipped the locked subfolder and the replace went on (correction 2, finding A).
    """
    nfo = '<movie><uniqueid type="tmdb">7</uniqueid></movie>'
    src, dest = _staged_pair(config, nfo, nfo)
    locked = dest / "sub"
    locked.mkdir()
    (locked / ".merging-Movie Title.mkv").write_bytes(b"landing")
    locked.chmod(0)
    try:
        result = Sorter(config=config).sort_item(src, config.paths.staging_dir)
    finally:
        locked.chmod(0o755)

    assert result.status == "skipped"
    assert result.message == REPLACE_UNLISTED
    assert (locked / ".merging-Movie Title.mkv").read_bytes() == b"landing"
