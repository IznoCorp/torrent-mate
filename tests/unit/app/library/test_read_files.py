"""``LibraryReads.read_files``: the files a deletion of one medium would remove, measured on the disk.

The deletion confirmation and the sheet's « Fichier » row used to state figures nobody had read
(``files * 0.41``, a name built from the title). The read measures the medium's media folder as it
stands: its videos by name and size, and every other file it holds, counted and summed.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from personalscraper.app.errors import AppNotFound, RefusalCode
from personalscraper.core.identity import MediaRef
from tests.unit.app.library.world import World


def _write(path: Path, size: int) -> None:
    """Create a file of an exact size, its folders included.

    Args:
        path: The file.
        size: Its byte size.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)


def _disk(world: World, tmp_path: Path) -> Path:
    """Point the first disk at a real directory.

    Args:
        world: The service world.
        tmp_path: Pytest's temporary directory.

    Returns:
        The disk's mount point.
    """
    root = tmp_path / "d1"
    root.mkdir()
    world.index.mount(1, root)
    return root


def test_a_film_reads_its_video_by_name_and_the_files_beside_it(world: World, tmp_path: Path) -> None:
    """One video named as it is filed, and the four others it sits with counted and summed, a trailer among them."""
    root = _disk(world, tmp_path)
    film = world.index.item("Nosferatu", tmdb="653")
    world.index.movie_file(film, "movies/Nosferatu")
    folder = root / "movies" / "Nosferatu"
    _write(folder / "Nosferatu.mkv", 9000)
    _write(folder / "Nosferatu.nfo", 10)
    _write(folder / "poster.jpg", 20)
    _write(folder / "Nosferatu-trailer.mkv", 300)
    _write(folder / ".plexmatch", 5)

    files = world.library.read_files(world.actor, MediaRef(tmdb_id=653))

    assert [(video.name, video.size_bytes) for video in files.videos] == [("Nosferatu.mkv", 9000)]
    assert (files.side_files, files.side_bytes) == (4, 335)
    assert files.unread == 0


def test_a_show_reads_every_episode_under_its_seasons(world: World, tmp_path: Path) -> None:
    """The episodes of every season are videos; the trailers folder and the show's own files are not."""
    root = _disk(world, tmp_path)
    show = world.index.item("Silo", kind="show", tvdb="403245")
    world.index.episodes(show, 1, [1, 2], folder="series/Silo/Saison 01")
    folder = root / "series" / "Silo"
    _write(folder / "Saison 01" / "Silo.S01E01.mkv", 100)
    _write(folder / "Saison 01" / "Silo.S01E02.mkv", 200)
    _write(folder / "Saison 01" / "Trailers" / "teaser.mkv", 40)
    _write(folder / "tvshow.nfo", 7)

    files = world.library.read_files(world.actor, MediaRef(tvdb_id=403245))

    assert [(video.name, video.size_bytes) for video in files.videos] == [
        ("Silo.S01E01.mkv", 100),
        ("Silo.S01E02.mkv", 200),
    ]
    assert (files.side_files, files.side_bytes) == (2, 47)


def test_a_folder_on_an_unmounted_disk_is_unread_not_empty(world: World) -> None:
    """Nothing is measured on a disk that is not there, and the read says so rather than answering « no file »."""
    film = world.index.item("Nosferatu", tmdb="653")
    world.index.movie_file(film, "movies/Nosferatu")
    world.index.mount(1, None)

    files = world.library.read_files(world.actor, MediaRef(tmdb_id=653))

    assert (files.videos, files.side_files, files.side_bytes, files.unread) == ((), 0, 0, 1)


def test_a_medium_no_row_holds_is_not_found(world: World) -> None:
    """``media.not_found``, as the deletion of the same id would answer."""
    with pytest.raises(AppNotFound) as refused:
        world.library.read_files(world.actor, MediaRef(tmdb_id=1))

    assert refused.value.code is RefusalCode.MEDIA_NOT_FOUND
