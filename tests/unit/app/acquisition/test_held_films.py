"""``IndexedFilms``: the film the library holds, as a replacement reads it (row 1012).

Held by provider id in ``library.db``, never by the disk: a copy on a disk not mounted is still held (the ask is
accepted, ``diskReadable`` false). Its folders are spelled under their disk's root, as the filing recorded them.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from personalscraper.app.acquisition.held_films import IndexedFilms
from personalscraper.core.identity import MediaRef
from personalscraper.indexer.library_view import LibraryIndex
from tests.unit.app.library.world import FixtureIndex

FILM = MediaRef(tmdb_id=603)


@pytest.fixture
def index(tmp_path: Path) -> FixtureIndex:
    """A migrated ``library.db`` with two disks.

    Args:
        tmp_path: The test's temporary directory.

    Returns:
        The fixture index.
    """
    return FixtureIndex(tmp_path / "library.db")


def _films(index: FixtureIndex) -> IndexedFilms:
    """The reader over the fixture index.

    Args:
        index: The fixture index.

    Returns:
        The reader.
    """
    return IndexedFilms(LibraryIndex(index.path))


def test_a_held_film_names_its_folder_under_its_disk_root(index: FixtureIndex, tmp_path: Path) -> None:
    """One live file on a mounted disk whose folder answers: its folder, readable."""
    root = tmp_path / "disk1"
    (root / "films" / "Film (1999)").mkdir(parents=True)
    index.mount(1, root)
    index.movie_file(index.item("Film", tmdb="603"), "films/Film (1999)")

    held = _films(index).held(FILM)

    assert held is not None
    assert held.folders == (root / "films" / "Film (1999)",)
    assert held.disk_readable is True


def test_a_copy_on_a_disk_not_mounted_is_still_held_unreadable(index: FixtureIndex) -> None:
    """The disk is not mounted: the film is held (by the index), its disk does not answer."""
    index.mount(1, None)
    index.movie_file(index.item("Film", tmdb="603"), "films/Film (1999)")

    held = _films(index).held(FILM)

    assert held is not None and held.disk_readable is False


def test_a_film_with_only_deleted_files_is_not_held(index: FixtureIndex) -> None:
    """A tombstoned file holds nothing: no replacement over it."""
    index.movie_file(index.item("Film", tmdb="603"), "films/Film (1999)", deleted=True)

    assert _films(index).held(FILM) is None


def test_a_show_under_the_same_number_is_no_film(index: FixtureIndex) -> None:
    """TMDB numbers films and shows apart: a show 603 holds no film 603."""
    index.item("Show", kind="show", tmdb="603")

    assert _films(index).held(FILM) is None


def test_a_folder_the_disk_refuses_to_read_is_unreadable(index: FixtureIndex, tmp_path: Path) -> None:
    """The folder's read raises an OS error: the film is held, its disk does not answer."""
    root = tmp_path / "disk1"
    (root / "films" / "Film (1999)").mkdir(parents=True)
    index.mount(1, root)
    index.movie_file(index.item("Film", tmdb="603"), "films/Film (1999)")

    with patch.object(Path, "is_dir", side_effect=PermissionError("denied")):
        held = _films(index).held(FILM)

    assert held is not None and held.disk_readable is False


def test_a_held_film_says_its_folder_and_the_frame_size_of_its_largest_file(index: FixtureIndex) -> None:
    """What a confirmation shows: the folder as the library names it, the quality read from the file's streams."""
    index.mount(1, None)
    index.movie_file(index.item("Film", tmdb="603"), "films/Film (1999)")
    (file_id,) = index.conn.execute("SELECT id FROM media_file").fetchone()
    index.conn.execute(
        "INSERT INTO media_stream (file_id, idx, kind, codec, width, height) VALUES (?, 0, 'video', 'hevc', 1920, 800)",
        (file_id,),
    )
    index.conn.commit()

    held = _films(index).held(FILM)

    assert held is not None
    assert (held.names, held.quality) == (("films/Film (1999)",), "1080p")


def test_a_held_film_whose_streams_were_never_read_names_no_quality(index: FixtureIndex) -> None:
    """Unknown is not a quality: no stream row, no frame size."""
    index.movie_file(index.item("Film", tmdb="603"), "films/Film (1999)")

    held = _films(index).held(FILM)

    assert held is not None and held.quality is None


def test_a_held_film_says_the_source_its_file_names_and_its_size(index: FixtureIndex) -> None:
    """What a replacement is compared with: the source the largest video's name tells, and its size."""
    index.movie_file(index.item("Film", tmdb="603"), "films/Film (1999)")
    index.conn.execute("UPDATE media_file SET filename = 'Film.1999.1080p.BluRay.x264.mkv', size_bytes = 9000000000")
    index.conn.commit()

    held = _films(index).held(FILM)

    assert held is not None
    assert (held.source, held.size_bytes) == ("BluRay", 9_000_000_000)


def test_a_file_whose_name_tells_no_source_names_none(index: FixtureIndex) -> None:
    """Unknown is not a source: a renamed file says nothing of where its release came from."""
    index.movie_file(index.item("Film", tmdb="603"), "films/Film (1999)")
    index.conn.execute("UPDATE media_file SET filename = 'Film (1999).mkv'")
    index.conn.commit()

    held = _films(index).held(FILM)

    assert held is not None and held.source is None
