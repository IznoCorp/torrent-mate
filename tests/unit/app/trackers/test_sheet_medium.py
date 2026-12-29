"""K7 P9 — what names the medium of a publication's origin torrent (DESIGN § 2.3).

The ids are those of the acquisition that grabbed the hash and of its follow, else of its tunnel; the
title, the year, the synopsis and the category are the library's rows of those ids.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

import personalscraper.app.store as app_store_package
from personalscraper.acquire._ports import AcquireStore
from personalscraper.acquire.publication_sheet import SheetMedium
from personalscraper.api.metadata._base import ArtworkItem, MediaDetails
from personalscraper.app.composition import _build_tracker_services
from personalscraper.app.supervisor.cross_seed_execution import publications_of
from personalscraper.app.trackers.corrected import CorrectedMediaRead
from personalscraper.app.trackers.sheet_medium import LibrarySheetMedium, TmdbPosters, library_medium_factory
from personalscraper.app.tunnels.model import Rung, Tunnel, TunnelId, TunnelKind
from personalscraper.app.tunnels.plex import held_key
from personalscraper.app.tunnels.repository import TunnelRepository
from personalscraper.conf.models.config import Config
from personalscraper.core.app_store import ensure_app_schema
from personalscraper.core.identity import MediaRef
from personalscraper.core.sqlite import apply_migrations, open_db
from personalscraper.indexer.library_view import IndexUnavailable, LibraryIndex
from tests.unit.app.library.world import FixtureIndex
from tests.unit.app.trackers.read_fixtures import HASH_A, NOW, Stores

#: The library folder the first hash's film was filed in.
_FOLDER = "/films/Heat (1995)"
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
    return LibrarySheetMedium(stores.seeding, tunnels, LibraryIndex(library.path), corrected=_corrected(tunnels))


def _corrected(tunnels: TunnelRepository) -> CorrectedMediaRead:
    """What the application reads the corrected folders with.

    Args:
        tunnels: The tunnels.

    Returns:
        The read.
    """
    return CorrectedMediaRead(tunnels, held_key)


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


def _correct(stores: Stores, tunnels: TunnelRepository, *, finished: bool) -> None:
    """Correct the folder the first hash's film was filed in, from ``tmdb:603`` into ``tmdb:949``.

    Args:
        stores: The acquisition stores, which record the folder.
        tunnels: The tunnels.
        finished: Whether its scrape passed.
    """
    stores.obligation(HASH_A, dispatched_path=_FOLDER)
    tunnels.save(
        Tunnel(
            id=TunnelId("correction"),
            media_key="tmdb:949" if finished else "tmdb:603",
            kind=TunnelKind.MOVIE,
            staging_path=_FOLDER,
            filed_path=_FOLDER,
            rung=Rung.PLEX if finished else Rung.SCRAPE,
            created_at=NOW + 1,
            updated_at=NOW + 1,
        )
    )


@pytest.mark.parametrize("acquired", [False, True], ids=["added by hand", "grabbed for the former film"])
def test_a_corrected_film_is_the_one_the_library_holds(
    stores: Stores, tunnels: TunnelRepository, library: FixtureIndex, reader: LibrarySheetMedium, acquired: bool
) -> None:
    """Every fact of the sheet described the former film, which the library no longer has."""
    if acquired:
        former = stores.follow("Former Film", ref=MediaRef(tmdb_id=603), kind="movie")
        stores.grabbed(HASH_A, former, kind="movie", season=None, episode=None, ref=MediaRef(tmdb_id=603))
    _tunnel(tunnels)
    library.item(
        "Heat",
        year=1995,
        category="movies_documentary",
        tmdb="949",
        imdb="tt0113277",
        overview="A heist.",
        poster_url="https://image.tmdb.org/t/p/w500/heat.jpg",
    )
    _correct(stores, tunnels, finished=True)

    assert reader.medium_of(HASH_A) == SheetMedium(
        media_ref=MediaRef(tmdb_id=949, imdb_id="tt0113277"),
        title="Heat",
        category="movies_documentary",
        year=1995,
        synopsis="A heist.",
        poster_url="https://image.tmdb.org/t/p/w500/heat.jpg",
        film=True,
        other_titles=(None, "Heat"),
        former_titles=("Former Film",) if acquired else (),
    )


@pytest.mark.parametrize("listed", [True, False], ids=["still listed", "listed nowhere"])
def test_a_film_whose_correction_is_not_finished_is_said_to_be_corrected(
    stores: Stores, tunnels: TunnelRepository, library: FixtureIndex, reader: LibrarySheetMedium, listed: bool
) -> None:
    """Its folder may hold either film: the sheet refuses it whatever the library lists."""
    _tunnel(tunnels)
    if listed:
        library.item("Former Film", tmdb="603")
    _correct(stores, tunnels, finished=False)

    medium = reader.medium_of(HASH_A)

    assert medium is not None and medium.correcting


def test_the_former_titles_are_the_follow_s_and_the_staged_folder_s(
    stores: Stores, tunnels: TunnelRepository, library: FixtureIndex, reader: LibrarySheetMedium
) -> None:
    """What a release is compared with, to tell that it names the former film."""
    _tunnel(tunnels, followed_id=stores.follow("Film suivi", ref=MediaRef(tmdb_id=603), kind="movie"))
    filing = tunnels.by_hash(HASH_A)
    assert filing is not None
    filing.staging_path = "/staging/001-MOVIES/Former Film (1999)"
    tunnels.save(filing)
    library.item("Heat", tmdb="949")
    _correct(stores, tunnels, finished=True)

    medium = reader.medium_of(HASH_A)

    assert medium is not None and medium.former_titles == ("Film suivi", "Former Film")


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
        other_titles=(None, "Library Show"),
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
        media_ref=MediaRef(tmdb_id=603),
        title="The Film",
        category="movies",
        year=1999,
        synopsis=None,
        film=True,
        other_titles=(None, "The Film"),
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


_TVDB_POSTER = "https://artworks.thetvdb.com/banners/v4/series/375921/posters/64f30bf7d09a8.jpg"
_NFO_TMDB_POSTER = "https://image.tmdb.org/t/p/original/fromnfo.jpg"


class FakeTmdb:
    """A TMDB client that answers what the test planted and records what it was asked."""

    def __init__(
        self, poster: str | None = "https://image.tmdb.org/t/p/w780/fromtmdb.jpg", *, fails: bool = False
    ) -> None:
        """Keep the poster the details name, or make every call fail."""
        self.poster = poster
        self.fails = fails
        self.asked: list[tuple[str, int | str]] = []

    def _details(self, kind: str, provider_id: int | str) -> MediaDetails:
        self.asked.append((kind, provider_id))
        if self.fails:
            raise OSError("TMDB is down")
        images = [] if self.poster is None else [ArtworkItem(type="poster", url=self.poster)]
        return MediaDetails(provider="tmdb", provider_id=str(provider_id), images=images)

    def get_tv(self, provider_id: int | str) -> MediaDetails:
        """Return a show's details."""
        return self._details("tv", provider_id)

    def get_movie(self, provider_id: int | str) -> MediaDetails:
        """Return a film's details."""
        return self._details("movie", provider_id)


class FakeProviders:
    """The application's provider lookup: TMDB only, or nothing."""

    def __init__(self, tmdb: FakeTmdb | None) -> None:
        """Keep the client."""
        self.tmdb = tmdb

    def get(self, provider: str) -> FakeTmdb | None:
        """Return the TMDB client, nothing for another provider."""
        return self.tmdb if provider == "tmdb" else None


def _posters_reader(
    stores: Stores, tunnels: TunnelRepository, library: FixtureIndex, tmdb: FakeTmdb | None
) -> LibrarySheetMedium:
    return LibrarySheetMedium(
        stores.seeding, tunnels, LibraryIndex(library.path), posters=TmdbPosters(FakeProviders(tmdb))
    )


def test_a_show_whose_nfo_poster_is_tvdb_artwork_gets_its_tmdb_poster(
    stores: Stores, tunnels: TunnelRepository, library: FixtureIndex
) -> None:
    """C411 shows TMDB's host: the show's TMDB poster, at the size a presentation shows."""
    _tunnel(tunnels, media_key="tmdb:1396", kind=TunnelKind.SEASON)
    library.item("Library Show", kind="show", tmdb="1396", poster_url=_TVDB_POSTER)
    tmdb = FakeTmdb()

    medium = _posters_reader(stores, tunnels, library, tmdb).medium_of(HASH_A)

    assert medium is not None
    assert medium.poster_url == "https://image.tmdb.org/t/p/w500/fromtmdb.jpg"
    assert tmdb.asked == [("tv", 1396)]


def test_a_film_whose_nfo_poster_is_tvdb_artwork_asks_tmdb_for_a_film(
    stores: Stores, tunnels: TunnelRepository, library: FixtureIndex
) -> None:
    """A film's number and a show's are two spaces."""
    _tunnel(tunnels)
    library.item("The Film", tmdb="603", poster_url=_TVDB_POSTER)
    tmdb = FakeTmdb()

    medium = _posters_reader(stores, tunnels, library, tmdb).medium_of(HASH_A)

    assert medium is not None
    assert medium.poster_url == "https://image.tmdb.org/t/p/w500/fromtmdb.jpg"
    assert tmdb.asked == [("movie", 603)]


def test_a_tmdb_poster_the_nfo_names_is_kept_and_tmdb_is_not_asked(
    stores: Stores, tunnels: TunnelRepository, library: FixtureIndex
) -> None:
    """Nothing to resolve."""
    _tunnel(tunnels)
    library.item("The Film", tmdb="603", poster_url=_NFO_TMDB_POSTER)
    tmdb = FakeTmdb()

    medium = _posters_reader(stores, tunnels, library, tmdb).medium_of(HASH_A)

    assert medium is not None
    assert medium.poster_url == _NFO_TMDB_POSTER
    assert tmdb.asked == []


@pytest.mark.parametrize(
    "tmdb", [FakeTmdb(poster=None), FakeTmdb(fails=True), None], ids=["no-poster", "down", "no-client"]
)
def test_a_tmdb_that_gives_no_poster_leaves_the_nfo_s(
    stores: Stores, tunnels: TunnelRepository, library: FixtureIndex, tmdb: FakeTmdb | None
) -> None:
    """The sheet then shows none (the NFO's TVDB link is not one it shows), and is still read."""
    _tunnel(tunnels)
    library.item("The Film", tmdb="603", poster_url=_TVDB_POSTER)

    medium = _posters_reader(stores, tunnels, library, tmdb).medium_of(HASH_A)

    assert medium is not None
    assert medium.poster_url == _TVDB_POSTER


def test_a_medium_with_no_tmdb_id_does_not_ask_tmdb(
    stores: Stores, tunnels: TunnelRepository, library: FixtureIndex
) -> None:
    """A TVDB-only show has no TMDB number to ask by."""
    followed_id = stores.follow("Followed Show", ref=MediaRef(tvdb_id=81189))
    stores.grabbed(HASH_A, followed_id, ref=MediaRef(tvdb_id=81189))
    library.item("Library Show", kind="show", tvdb="81189", poster_url=_TVDB_POSTER)
    tmdb = FakeTmdb()

    medium = _posters_reader(stores, tunnels, library, tmdb).medium_of(HASH_A)

    assert medium is not None
    assert medium.poster_url == _TVDB_POSTER
    assert tmdb.asked == []


def test_two_renders_of_the_same_show_ask_tmdb_once(
    stores: Stores, tunnels: TunnelRepository, library: FixtureIndex
) -> None:
    """The poster a render found is kept for the process: a second render of the same show asks nobody."""
    _tunnel(tunnels, media_key="tmdb:1396", kind=TunnelKind.SEASON)
    library.item("Library Show", kind="show", tmdb="1396", poster_url=_TVDB_POSTER)
    tmdb = FakeTmdb()
    reader = _posters_reader(stores, tunnels, library, tmdb)

    first = reader.medium_of(HASH_A)
    second = reader.medium_of(HASH_A)

    assert first is not None and second is not None
    assert second.poster_url == first.poster_url == "https://image.tmdb.org/t/p/w500/fromtmdb.jpg"
    assert tmdb.asked == [("tv", 1396)]


def test_two_sheet_builds_through_the_factory_ask_tmdb_once(
    stores: Stores, tunnels: TunnelRepository, library: FixtureIndex
) -> None:
    """The factory a publication service names the medium with shares one poster reader across its builds."""
    _tunnel(tunnels, media_key="tmdb:1396", kind=TunnelKind.SEASON)
    library.item("Library Show", kind="show", tmdb="1396", poster_url=_TVDB_POSTER)
    tmdb = FakeTmdb()
    medium_for = library_medium_factory(
        tunnels, lambda: LibraryIndex(library.path), TmdbPosters(FakeProviders(tmdb)), _corrected(tunnels)
    )

    first = medium_for(stores.seeding).medium_of(HASH_A)
    second = medium_for(stores.seeding).medium_of(HASH_A)

    assert first is not None and second is not None
    assert second.poster_url == first.poster_url == "https://image.tmdb.org/t/p/w500/fromtmdb.jpg"
    assert tmdb.asked == [("tv", 1396)]


@pytest.mark.parametrize("miss", [{"poster": None}, {"fails": True}], ids=["no-poster", "down"])
def test_a_tmdb_miss_is_asked_again_at_the_next_render(
    stores: Stores, tunnels: TunnelRepository, library: FixtureIndex, miss: dict[str, object]
) -> None:
    """Only a link found is kept: a failed call or a poster-less answer is asked again, and a later hit is read."""
    _tunnel(tunnels, media_key="tmdb:1396", kind=TunnelKind.SEASON)
    library.item("Library Show", kind="show", tmdb="1396", poster_url=_TVDB_POSTER)
    tmdb = FakeTmdb(**miss)  # type: ignore[arg-type]
    reader = _posters_reader(stores, tunnels, library, tmdb)

    first = reader.medium_of(HASH_A)
    tmdb.fails = False
    tmdb.poster = "https://image.tmdb.org/t/p/w780/fromtmdb.jpg"
    second = reader.medium_of(HASH_A)

    assert first is not None and second is not None
    assert first.poster_url == _TVDB_POSTER
    assert second.poster_url == "https://image.tmdb.org/t/p/w500/fromtmdb.jpg"
    assert tmdb.asked == [("tv", 1396), ("tv", 1396)]


class _UploadServiceSpy:
    """Stands in for ``UploadService`` and keeps the keyword arguments the composition wired it with."""

    wired: dict[str, object]

    def __init__(self, **wired: object) -> None:
        """Keep what the composition passed."""
        type(self).wired = wired


def _renders_through(medium_for: Callable[[AcquireStore], LibrarySheetMedium], stores: Stores) -> None:
    """Build two sheets' mediums with one factory, as two renders of the same show do."""
    for _ in range(2):
        assert medium_for(stores.seeding).medium_of(HASH_A) is not None


def test_the_web_composition_shares_one_poster_reader_across_its_sheet_builds(
    stores: Stores,
    tunnels: TunnelRepository,
    library: FixtureIndex,
    test_config: Config,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``_build_tracker_services`` builds one ``TmdbPosters`` for the process, not one per render."""
    _tunnel(tunnels, media_key="tmdb:1396", kind=TunnelKind.SEASON)
    library.item("Library Show", kind="show", tmdb="1396", poster_url=_TVDB_POSTER)
    tmdb = FakeTmdb()
    monkeypatch.setattr("personalscraper.app.trackers.publication.UploadService", _UploadServiceSpy)
    monkeypatch.setattr("personalscraper.app.composition._AppTunnels", lambda _store: tunnels)
    test_config.indexer.db_path = library.path
    ensure_app_schema(test_config.app_db_path)

    _build_tracker_services(test_config, MagicMock(), MagicMock(), MagicMock(), FakeProviders(tmdb))

    medium_for = _UploadServiceSpy.wired["medium"]
    _renders_through(medium_for, stores)  # type: ignore[arg-type]
    assert tmdb.asked == [("tv", 1396)]


def test_the_web_composition_reads_the_corrected_folders(
    stores: Stores,
    tunnels: TunnelRepository,
    library: FixtureIndex,
    test_config: Config,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The sheet and the exclusions of the gestures name the film held, as the worker's do."""
    _tunnel(tunnels)
    library.item("Heat", tmdb="949")
    _correct(stores, tunnels, finished=True)
    monkeypatch.setattr("personalscraper.app.trackers.publication.UploadService", _UploadServiceSpy)
    monkeypatch.setattr("personalscraper.app.composition._AppTunnels", lambda _store: tunnels)
    test_config.indexer.db_path = library.path
    ensure_app_schema(test_config.app_db_path)

    services = _build_tracker_services(test_config, MagicMock(), MagicMock(), MagicMock(), FakeProviders(FakeTmdb()))

    reads = (services.downloads._downloads, services.downloads._obligations, services.roster._roster)
    assert all(isinstance(read._corrected, CorrectedMediaRead) for read in reads)
    wired: dict[str, Any] = _UploadServiceSpy.wired
    assert wired["medium"](stores.seeding).medium_of(HASH_A).title == "Heat"
    assert wired["title_ids"](stores.seeding).keys_of(HASH_A) == (f"hash:{HASH_A}", "movie:tmdb:949")


class _EngineSpy:
    """Stands in for the opened engine and keeps the keyword arguments its publication service is built with."""

    def __init__(self) -> None:
        """Keep nothing yet."""
        self.wired: dict[str, object] = {}

    def publication_service(self, **wired: object) -> None:
        """Keep what the worker's composition passed."""
        self.wired = wired


def test_the_worker_composition_shares_one_poster_reader_across_its_sheet_builds(
    stores: Stores,
    tunnels: TunnelRepository,
    library: FixtureIndex,
    test_config: Config,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``publications_of`` builds one ``TmdbPosters`` for the worker, not one per render."""
    _tunnel(tunnels, media_key="tmdb:1396", kind=TunnelKind.SEASON)
    library.item("Library Show", kind="show", tmdb="1396", poster_url=_TVDB_POSTER)
    tmdb = FakeTmdb()
    registry = FakeProviders(tmdb)
    monkeypatch.setattr("personalscraper.app.composition._build_library_registry", lambda *_a, **_k: registry)
    test_config.indexer.db_path = library.path
    engine = _EngineSpy()

    publications_of(test_config, MagicMock(tunnels=tunnels), engine)  # type: ignore[arg-type]

    medium_for = engine.wired["medium"]
    _renders_through(medium_for, stores)  # type: ignore[arg-type]
    assert tmdb.asked == [("tv", 1396)]
