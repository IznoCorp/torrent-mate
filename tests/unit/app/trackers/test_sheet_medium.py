"""K7 P9 — what names the medium of a publication's origin torrent (DESIGN § 2.3).

The ids are those of the acquisition that grabbed the hash and of its follow, else of its tunnel; the
title, the year, the synopsis and the category are the library's rows of those ids.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

import personalscraper.app.store as app_store_package
from personalscraper.acquire.publication_sheet import SheetMedium
from personalscraper.app.trackers.sheet_medium import LibrarySheetMedium
from personalscraper.app.tunnels.model import Tunnel, TunnelId, TunnelKind
from personalscraper.app.tunnels.repository import TunnelRepository
from personalscraper.core.identity import MediaRef
from personalscraper.core.sqlite import apply_migrations, open_db
from personalscraper.indexer.library_view import IndexUnavailable, LibraryIndex
from tests.unit.app.library.world import FixtureIndex
from tests.unit.app.trackers.read_fixtures import HASH_A, NOW, Stores

_MIGRATIONS = Path(app_store_package.__file__).parent / "migrations"


@pytest.fixture
def stores(tmp_path: Path) -> Iterator[Stores]:
    """``acquire.db`` on the test's directory.

    Args:
        tmp_path: The test's directory.

    Yields:
        The stores.
    """
    built = Stores(tmp_path)
    try:
        yield built
    finally:
        built.close()


@pytest.fixture
def tunnels(tmp_path: Path) -> Iterator[TunnelRepository]:
    """The tunnels of a migrated ``app.db``.

    Args:
        tmp_path: The test's directory.

    Yields:
        The repository.
    """
    conn: sqlite3.Connection = open_db(tmp_path / "app.db")
    apply_migrations(conn, _MIGRATIONS)
    try:
        yield TunnelRepository(conn)
    finally:
        conn.close()


@pytest.fixture
def library(tmp_path: Path) -> Iterator[FixtureIndex]:
    """An empty, migrated ``library.db``.

    Args:
        tmp_path: The test's directory.

    Yields:
        The index.
    """
    built = FixtureIndex(tmp_path / "library.db")
    try:
        yield built
    finally:
        built.conn.close()


@pytest.fixture
def reader(stores: Stores, tunnels: TunnelRepository, library: FixtureIndex) -> LibrarySheetMedium:
    """The reader over the three stores.

    Args:
        stores: The acquisition stores.
        tunnels: The tunnels.
        library: The library index.

    Returns:
        The reader.
    """
    return LibrarySheetMedium(stores.seeding, tunnels, LibraryIndex(library.path))


def _tunnel(
    tunnels: TunnelRepository,
    *,
    media_key: str | None = "tmdb:603",
    kind: TunnelKind | None = TunnelKind.MOVIE,
    followed_id: int | None = None,
) -> None:
    """Open a tunnel on the first hash.

    Args:
        tunnels: The tunnels.
        media_key: What it identified.
        kind: What the release carries.
        followed_id: Its follow.
    """
    tunnels.save(
        Tunnel(
            id=TunnelId("tunnel-1"),
            info_hash=HASH_A,
            kind=kind,
            media_key=media_key,
            followed_id=followed_id,
            created_at=NOW,
            updated_at=NOW,
        )
    )


def test_an_acquisition_s_medium_is_the_library_s(
    stores: Stores, library: FixtureIndex, reader: LibrarySheetMedium
) -> None:
    """Title, year, synopsis and category are the library's; the ids are the acquisition's and the follow's."""
    followed_id = stores.follow("Followed Show", ref=MediaRef(tvdb_id=81189, tmdb_id=1396))
    stores.grabbed(HASH_A, followed_id, ref=MediaRef(tvdb_id=81189))
    library.item(
        "Library Show", kind="show", year=2008, category="tv_shows_animation", tvdb="81189", overview="A synopsis."
    )

    assert reader.medium_of(HASH_A.upper()) == SheetMedium(
        media_ref=MediaRef(tvdb_id=81189, tmdb_id=1396),
        title="Library Show",
        category="tv_shows_animation",
        year=2008,
        synopsis="A synopsis.",
    )


def test_the_follow_s_ids_reach_the_library_when_the_acquisition_s_do_not(
    stores: Stores, library: FixtureIndex, reader: LibrarySheetMedium
) -> None:
    """The row bears the TMDB id only, which the follow knows."""
    followed_id = stores.follow("Followed Show", ref=MediaRef(tvdb_id=81189, tmdb_id=1396))
    stores.grabbed(HASH_A, followed_id, ref=MediaRef(tvdb_id=81189))
    library.item("Library Show", kind="show", tmdb="1396")

    medium = reader.medium_of(HASH_A)

    assert medium is not None
    assert (medium.title, medium.category) == ("Library Show", "tv_shows")


def test_a_torrent_only_its_tunnel_identified_is_named(
    tunnels: TunnelRepository, library: FixtureIndex, reader: LibrarySheetMedium
) -> None:
    """A torrent added by hand has no acquisition."""
    _tunnel(tunnels)
    library.item("The Film", year=1999, tmdb="603")

    assert reader.medium_of(HASH_A) == SheetMedium(
        media_ref=MediaRef(tmdb_id=603), title="The Film", category="movies", year=1999, synopsis=None
    )


def test_the_poster_is_the_one_the_library_s_nfo_names(
    tunnels: TunnelRepository, library: FixtureIndex, reader: LibrarySheetMedium
) -> None:
    """The sheet's description shows it."""
    _tunnel(tunnels)
    library.item("The Film", tmdb="603", poster_url="https://image.tmdb.org/t/p/original/abc123.jpg")

    medium = reader.medium_of(HASH_A)

    assert medium is not None
    assert medium.poster_url == "https://image.tmdb.org/t/p/original/abc123.jpg"


def test_the_acquisition_names_it_before_the_tunnel(
    stores: Stores, tunnels: TunnelRepository, library: FixtureIndex, reader: LibrarySheetMedium
) -> None:
    """As the downloads read names it."""
    followed = stores.follow("Grabbed", ref=MediaRef(tmdb_id=1), kind="movie")
    stores.grabbed(HASH_A, followed, kind="movie", season=None, episode=None, ref=MediaRef(tmdb_id=1))
    _tunnel(tunnels)
    library.item("Grabbed", tmdb="1")
    library.item("Tunnelled", tmdb="603")

    medium = reader.medium_of(HASH_A)

    assert medium is not None
    assert (medium.title, medium.media_ref) == ("Grabbed", MediaRef(tmdb_id=1))


def test_a_medium_the_library_does_not_hold_has_no_category(stores: Stores, reader: LibrarySheetMedium) -> None:
    """The follow names it; nothing says its category, which the sheet reports."""
    followed_id = stores.follow("Followed Show")
    stores.grabbed(HASH_A, followed_id)

    assert reader.medium_of(HASH_A) == SheetMedium(
        media_ref=MediaRef(tvdb_id=81189), title="Followed Show", category=None
    )


def test_the_tunnel_s_follow_names_it_too(
    stores: Stores, tunnels: TunnelRepository, reader: LibrarySheetMedium
) -> None:
    """A tunnel of a followed medium not filed yet."""
    followed_id = stores.follow("Followed Film", ref=MediaRef(tmdb_id=603), kind="movie")
    _tunnel(tunnels, followed_id=followed_id)

    medium = reader.medium_of(HASH_A)

    assert medium is not None
    assert (medium.title, medium.category) == ("Followed Film", None)


@pytest.mark.parametrize(("media_key", "kind"), [(None, TunnelKind.MOVIE), ("tmdb:603", None)])
def test_a_tunnel_that_does_not_say_which_medium_identifies_nothing(
    tunnels: TunnelRepository,
    library: FixtureIndex,
    reader: LibrarySheetMedium,
    media_key: str | None,
    kind: TunnelKind | None,
) -> None:
    """With no id, or no kind to tell a film's number from a show's."""
    _tunnel(tunnels, media_key=media_key, kind=kind)
    library.item("The Film", tmdb="603")

    assert reader.medium_of(HASH_A) is None


def test_a_torrent_nothing_knows_is_unidentified(library: FixtureIndex, reader: LibrarySheetMedium) -> None:
    """Neither acquired nor in a tunnel."""
    library.item("The Film", tmdb="603")

    assert reader.medium_of(HASH_A) is None


def test_ids_that_nothing_names_identify_no_medium(stores: Stores, reader: LibrarySheetMedium) -> None:
    """A lone grab not filed, its follow holding no title: no title to describe it by."""
    followed = stores.follow("", ref=MediaRef(tmdb_id=603), kind="movie")
    stores.grabbed(HASH_A, followed, kind="movie", season=None, episode=None, ref=MediaRef(tmdb_id=603))

    assert reader.medium_of(HASH_A) is None


def test_a_film_that_shares_a_show_s_number_does_not_give_its_category(
    stores: Stores, library: FixtureIndex, reader: LibrarySheetMedium
) -> None:
    """TMDB's film and show numbers are two spaces."""
    followed_id = stores.follow("Followed Show", ref=MediaRef(tmdb_id=1396))
    stores.grabbed(HASH_A, followed_id, ref=MediaRef(tmdb_id=1396))
    library.item("A Film", tmdb="1396", category="movies_documentary")

    medium = reader.medium_of(HASH_A)

    assert medium is not None
    assert (medium.title, medium.category) == ("Followed Show", None)


def test_a_show_is_found_beside_a_film_that_bears_its_number(
    stores: Stores, library: FixtureIndex, reader: LibrarySheetMedium
) -> None:
    """The film hides nothing: the show's own row names it."""
    followed_id = stores.follow("Followed Show", ref=MediaRef(tmdb_id=1396))
    stores.grabbed(HASH_A, followed_id, ref=MediaRef(tmdb_id=1396))
    library.item("Library Show", kind="show", tmdb="1396")
    library.item("A Film", tmdb="1396", category="movies_documentary")

    medium = reader.medium_of(HASH_A)

    assert medium is not None
    assert (medium.title, medium.category) == ("Library Show", "tv_shows")


@pytest.mark.parametrize("kind", [TunnelKind.SEASON, TunnelKind.EPISODE])
def test_a_season_s_or_an_episode_s_tunnel_names_its_show(
    tunnels: TunnelRepository, library: FixtureIndex, reader: LibrarySheetMedium, kind: TunnelKind
) -> None:
    """Not the film that bears the same number."""
    _tunnel(tunnels, media_key="tmdb:1396", kind=kind)
    library.item("Library Show", kind="show", tmdb="1396")
    library.item("A Film", tmdb="1396")

    medium = reader.medium_of(HASH_A)

    assert medium is not None
    assert (medium.title, medium.category) == ("Library Show", "tv_shows")


def test_rows_that_disagree_on_the_category_give_none(
    tunnels: TunnelRepository, library: FixtureIndex, reader: LibrarySheetMedium
) -> None:
    """A doubt is said, never settled."""
    _tunnel(tunnels)
    library.item("The Film", tmdb="603", category="movies")
    library.item("The Same Film", tmdb="603", category="movies_animation")

    medium = reader.medium_of(HASH_A)

    assert medium is not None
    assert (medium.title, medium.category) == ("The Film", None)


def test_with_no_index_configured_nothing_gives_a_category(stores: Stores, tunnels: TunnelRepository) -> None:
    """The follow still names the medium."""
    followed_id = stores.follow("Followed Show")
    stores.grabbed(HASH_A, followed_id)

    medium = LibrarySheetMedium(stores.seeding, tunnels, None).medium_of(HASH_A)

    assert medium is not None
    assert (medium.title, medium.category) == ("Followed Show", None)


def test_an_index_that_cannot_be_read_is_not_an_empty_one(
    stores: Stores, tunnels: TunnelRepository, tmp_path: Path
) -> None:
    """It would draw another sheet than the one the person read."""
    stores.grabbed(HASH_A, stores.follow("Followed Show"))

    with pytest.raises(IndexUnavailable):
        LibrarySheetMedium(stores.seeding, tunnels, LibraryIndex(tmp_path / "absent.db")).medium_of(HASH_A)
