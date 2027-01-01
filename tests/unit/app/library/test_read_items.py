"""The library's listing: paging, the French order, the « missing » order, search, categories, counts."""

from __future__ import annotations

import unicodedata
from dataclasses import replace
from datetime import date

from personalscraper.acquire.store import build_acquire_store
from personalscraper.app.accounts.actor import RoleId, RoleKind
from personalscraper.app.accounts.rights import Right
from personalscraper.app.composition import build_app_services
from personalscraper.app.library.reads import LIBRARY_PAGE_SIZE, LibrarySort
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus
from tests.unit.app.library.world import TODAY, World, catalogued

# Two French titles, the collation's own test data: an accented initial sorts with its letter.
ELITE = "\u00c9lite"
SCREEN = "\u00c9cran"


def _titles(world: World, **kwargs: object) -> list[str]:
    """Read one page and return its titles.

    Args:
        world: The test world.
        **kwargs: ``read_items`` arguments replacing the defaults.

    Returns:
        The page's titles, in order.
    """
    asked: dict[str, object] = {
        "category": None,
        "sort": LibrarySort.RECENT,
        "reversed_": False,
        "query": None,
        "page": 0,
    }
    asked.update(kwargs)
    page = world.library.read_items(world.actor, **asked)  # type: ignore[arg-type]
    return [entry.title for entry in page.items]


def _movie(world: World, title: str, tmdb: str, **kwargs: object) -> int:
    """Insert a live movie.

    Args:
        world: The test world.
        title: Its title.
        tmdb: Its TMDB id.
        **kwargs: More ``FixtureIndex.item`` arguments.

    Returns:
        Its row id.
    """
    item = world.index.item(title, tmdb=tmdb, **kwargs)  # type: ignore[arg-type]
    world.index.movie_file(item, f"films/{title}")
    return item


def test_page_size_and_a_page_past_the_end(world: World) -> None:
    """A page holds 24 rows; a page past the end is empty and ``matching`` does not change."""
    for n in range(30):
        _movie(world, f"Film {n:02d}", str(100 + n))

    first = world.library.read_items(
        world.actor, category=None, sort=LibrarySort.RECENT, reversed_=False, query=None, page=0
    )
    second = world.library.read_items(
        world.actor, category=None, sort=LibrarySort.RECENT, reversed_=False, query=None, page=1
    )
    past = world.library.read_items(
        world.actor, category=None, sort=LibrarySort.RECENT, reversed_=False, query=None, page=5
    )

    assert LIBRARY_PAGE_SIZE == 24
    assert len(first.items) == 24
    assert len(second.items) == 6
    assert past.items == ()
    assert (past.matching, past.total, past.loaded) == (30, 30, 30)


def test_recent_is_the_default_order(world: World) -> None:
    """With no sort, the most recently added comes first; ``reversed`` turns it round."""
    _movie(world, "Old", "1", created=1_000)
    _movie(world, "New", "2", created=3_000)
    _movie(world, "Middle", "3", created=2_000)

    assert _titles(world) == ["New", "Middle", "Old"]
    assert _titles(world, reversed_=True) == ["Old", "Middle", "New"]


def test_az_is_the_french_collation(world: World) -> None:
    """« Élite » sorts between « Eagle » and « Eternals », whatever its normal form."""
    _movie(world, "Eternals", "1")
    _movie(world, unicodedata.normalize("NFD", ELITE), "2")
    _movie(world, "Zorro", "3")
    _movie(world, "Eagle", "4")
    _movie(world, SCREEN, "5")
    _movie(world, "Emma", "6")

    titles = _titles(world, sort=LibrarySort.AZ)

    assert [unicodedata.normalize("NFC", t) for t in titles] == ["Eagle", SCREEN, ELITE, "Emma", "Eternals", "Zorro"]
    assert [unicodedata.normalize("NFC", t) for t in _titles(world, sort=LibrarySort.AZ, reversed_=True)] == [
        "Zorro",
        "Eternals",
        "Emma",
        ELITE,
        SCREEN,
        "Eagle",
    ]


def test_az_reads_the_sort_title(world: World) -> None:
    """The alphabetical order reads ``title_sort`` (the article stripped), not the title."""
    _movie(world, "Le Parrain", "1", title_sort="Parrain")
    _movie(world, "Avatar", "2")
    _movie(world, "Mulan", "3")

    assert _titles(world, sort=LibrarySort.AZ) == ["Avatar", "Mulan", "Le Parrain"]


def test_missing_most_first_unknown_last(world: World) -> None:
    """« missing » puts the show missing most first, a complete one after, unknown (never catalogued, a movie) last."""
    aired = date(2026, 1, 1)
    two_missing = world.index.item("Two Missing", kind="show", tvdb="10", created=10)
    world.index.episodes(two_missing, 1, [1])
    catalogued(world.store, "tvdb", "10", {1: [aired, aired, aired]})
    complete = world.index.item("Complete", kind="show", tvdb="11", created=20)
    world.index.episodes(complete, 1, [1, 2])
    catalogued(world.store, "tvdb", "11", {1: [aired, aired]})
    one_missing = world.index.item("One Missing", kind="show", tvdb="12", created=30)
    world.index.episodes(one_missing, 1, [1])
    catalogued(world.store, "tvdb", "12", {1: [aired, aired]})
    unknown = world.index.item("Never Catalogued", kind="show", tvdb="13", created=40)
    world.index.episodes(unknown, 1, [1])
    _movie(world, "A Movie", "14", created=50)

    assert _titles(world, sort=LibrarySort.MISSING) == [
        "Two Missing",
        "One Missing",
        "Complete",
        "A Movie",
        "Never Catalogued",
    ]
    assert _titles(world, sort=LibrarySort.MISSING, reversed_=True) == [
        "Never Catalogued",
        "A Movie",
        "Complete",
        "One Missing",
        "Two Missing",
    ]


def test_missing_counts_aired_episodes_not_announced_ones(world: World) -> None:
    """An announced, not yet aired episode is not missing; one held beyond the catalogue offsets nothing."""
    show = world.index.item("Airing", kind="show", tvdb="20", created=10)
    world.index.episodes(show, 1, [1, 9])
    catalogued(world.store, "tvdb", "20", {1: [date(2026, 1, 1), date(2026, 10, 4), date(2027, 1, 1)]})
    other = world.index.item("Other", kind="show", tvdb="21", created=20)
    world.index.episodes(other, 1, [1])
    catalogued(world.store, "tvdb", "21", {1: [date(2026, 1, 1)]})

    # « Rival » is older than « Airing » and misses two aired episodes: it leads only while the
    # announced e3 of « Airing » is not counted (counted, both miss two and the newer row leads).
    rival = world.index.item("Rival", kind="show", tvdb="22", created=5)
    world.index.episodes(rival, 1, [9])
    catalogued(world.store, "tvdb", "22", {1: [date(2026, 1, 1), date(2026, 1, 8)]})

    # « Airing »: e1 and e2 aired (e2 airs today), e3 is announced; e1 held, e9 off the catalogue → 1 missing.
    assert _titles(world, sort=LibrarySort.MISSING) == ["Rival", "Airing", "Other"]


def test_query_is_case_and_accent_insensitive(world: World) -> None:
    """« elite », « ÉLITE » and an NFD « Élite » all find the same row; the original title is searched too."""
    _movie(world, unicodedata.normalize("NFD", ELITE), "1")
    _movie(world, "La Casa de papel", "2", original_title="Money Heist")
    _movie(world, "Avatar", "3")

    held = [unicodedata.normalize("NFD", ELITE)]
    assert _titles(world, query="elite") == held
    assert _titles(world, query=ELITE.upper()) == held
    assert _titles(world, query=unicodedata.normalize("NFD", ELITE.lower())) == held
    assert _titles(world, query="heist") == ["La Casa de papel"]


def test_category_keeps_the_asked_leaves(world: World) -> None:
    """The lens sends its engine leaves; rows of other leaves are left out."""
    _movie(world, "Toy Story", "1", category="movies_animation")
    _movie(world, "Heat", "2", category="movies")
    show = world.index.item("Bluey", kind="show", tvdb="3", category="tv_shows_animation")
    world.index.episodes(show, 1, [1])

    assert sorted(_titles(world, category=["movies_animation", "tv_shows_animation"])) == ["Bluey", "Toy Story"]
    assert _titles(world, category=["movies"]) == ["Heat"]


def test_total_matching_and_loaded(world: World) -> None:
    """Unfiltered, the counts agree; filtered, ``total`` and ``matching`` are the answer, ``loaded`` the library."""
    _movie(world, "Avatar", "1")
    _movie(world, "Avatar 2", "2")
    _movie(world, "Heat", "3")

    unfiltered = world.library.read_items(
        world.actor, category=None, sort=LibrarySort.RECENT, reversed_=False, query=None, page=0
    )
    filtered = world.library.read_items(
        world.actor, category=None, sort=LibrarySort.RECENT, reversed_=False, query="avatar", page=0
    )

    assert (unfiltered.total, unfiltered.matching, unfiltered.loaded) == (3, 3, 3)
    assert (filtered.total, filtered.matching, filtered.loaded) == (2, 2, 3)


def test_only_live_identified_rows_are_served(world: World) -> None:
    """A row with no live file, or with no provider id, is not a library entry."""
    _movie(world, "Live", "1")
    gone = world.index.item("Gone", tmdb="2")
    world.index.movie_file(gone, "films/Gone", deleted=True)
    world.index.item("Phantom", tmdb="3")
    unidentified = world.index.item("No Id")
    world.index.movie_file(unidentified, "films/No Id")

    page = world.library.read_items(
        world.actor, category=None, sort=LibrarySort.RECENT, reversed_=False, query=None, page=0
    )

    assert [entry.title for entry in page.items] == ["Live"]
    assert page.loaded == 1


def test_a_poster_the_nfo_wrote_over_http_is_served_over_https(world: World) -> None:
    """The NFO may name a poster by ``http://``: an HTTPS app serves it by ``https://`` (no mixed content)."""
    item = world.index.item("Heat", tmdb="949", poster_url="http://image.tmdb.org/t/p/w342/heat.jpg")
    world.index.movie_file(item, "films/Heat")

    (entry,) = world.library.read_items(
        world.actor, category=None, sort=LibrarySort.RECENT, reversed_=False, query=None, page=0
    ).items

    assert entry.poster_url == "https://image.tmdb.org/t/p/w342/heat.jpg"


def test_an_entry_carries_its_facts(world: World) -> None:
    """An entry carries its year, kind, leaf, synopsis, every id and its poster URL."""
    item = world.index.item(
        "Outer Range",
        kind="show",
        year=2022,
        tvdb="391101",
        tmdb="113985",
        imdb="tt11685912",
        overview="A rancher finds a void.",
        poster_url="https://artworks.thetvdb.com/poster.jpg",
    )
    world.index.episodes(item, 1, [1])

    (entry,) = world.library.read_items(
        world.actor, category=None, sort=LibrarySort.RECENT, reversed_=False, query=None, page=0
    ).items

    assert entry.year == 2022
    assert entry.kind == "show"
    assert entry.category_id == "tv_shows"
    assert entry.overview == "A rancher finds a void."
    assert dict(entry.ids) == {"tvdb": 391101, "tmdb": 113985, "imdb": "tt11685912"}
    assert entry.poster_url == "https://artworks.thetvdb.com/poster.jpg"
    assert entry.local_poster is False


def test_a_show_with_no_nfo_poster_points_at_its_folder_poster(world: World) -> None:
    """No ``<thumb aspect="poster">`` in the NFO but a poster file in the folder: the entry says « local poster »."""
    item = world.index.item("Outer Range", kind="show", tvdb="391101", poster_url=None, poster_file=True)
    world.index.episodes(item, 1, [1])
    bare = world.index.item("Bare", kind="show", tvdb="391102", poster_url=None, poster_file=False)
    world.index.episodes(bare, 1, [1])

    entries = {
        entry.title: entry
        for entry in world.library.read_items(
            world.actor, category=None, sort=LibrarySort.RECENT, reversed_=False, query=None, page=0
        ).items
    }

    assert (entries["Outer Range"].poster_url, entries["Outer Range"].local_poster) == (None, True)
    assert (entries["Bare"].poster_url, entries["Bare"].local_poster) == (None, False)


def test_a_held_show_with_a_provider_url_and_a_folder_poster_points_at_its_folder(world: World) -> None:
    """A poster file in the folder wins over the NFO's provider URL: one library, one image, served by the library."""
    item = world.index.item(
        "Outer Range",
        kind="show",
        tvdb="391101",
        poster_url="https://www.thetvdb.com/banners/posters/391101-1.jpg",
        poster_file=True,
    )
    world.index.episodes(item, 1, [1])

    (entry,) = world.library.read_items(
        world.actor, category=None, sort=LibrarySort.RECENT, reversed_=False, query=None, page=0
    ).items

    assert entry.local_poster is True


def test_a_folder_with_no_identity_is_listed_apart_with_its_path(world: World) -> None:
    """A library row holding no provider id is on no listing: it is served apart, with its folder, read-only.

    The System page counted it (« non identifiés ») and no screen showed which folder it was.
    """
    _movie(world, "Known", "100")
    nameless = world.index.item("Home Video", year=None)
    world.index.movie_file(nameless, "films/Home Video")
    world.index.attribute(nameless, "dispatch_path", "/disk1/films/Home Video")
    show = world.index.item("Nameless Show", kind="show")
    world.index.movie_file(show, "series/Nameless Show")

    found = world.library.read_unidentified(world.actor)

    assert [(one.title, one.kind, one.folder) for one in found] == [
        ("Home Video", "movie", "/disk1/films/Home Video"),
        ("Nameless Show", "show", None),
    ]
    assert _titles(world) == ["Known"]


def test_the_lists_give_the_synopsis_of_the_metadata_language(world: World, test_config: Config) -> None:
    """Every list says the text the daily refresh stored, the NFO's where none is held.

    The services are built as the application builds them: the store is ``acquire.db``, the language the
    configuration's, and no provider is asked while a list is read.
    """
    config = test_config.model_copy(deep=True)
    config.indexer.db_path = world.index.path
    config.acquire.db_path = world.data_dir / "acquire.db"
    show = world.index.item("Harbour", kind="show", tvdb="1", tmdb="11", overview="An English synopsis.")
    world.index.episodes(show, 1, [1])
    catalogued(world.store, "tvdb", "1", {1: [TODAY, TODAY]})
    film = world.index.item("Heat", tmdb="1", overview="A film in English.")
    world.index.movie_file(film)
    store = build_acquire_store(config.acquire)
    store.synopses.record("show", "tvdb", "1", config.scraper.language, "Localized synopsis.", 1)
    store.synopses.record("movie", "tmdb", "1", "xx-XX", "Another language.", 1)
    store.close()
    services = build_app_services(config, Settings(_env_file=None), event_bus=EventBus())  # type: ignore[call-arg]
    library, said = services.library, {"Harbour": "Localized synopsis.", "Heat": "A film in English."}

    for sort in LibrarySort:
        page = library.read_items(world.actor, category=None, sort=sort, reversed_=False, query=None, page=0)
        assert {entry.title: entry.overview for entry in page.items} == said, sort
    assert {entry.title: entry.overview for entry in library.read_recent(world.actor)} == said
    assert [one.entry.overview for one in library.read_incomplete(world.actor)] == ["Localized synopsis."]
    services.close()


def test_the_index_marks_the_listing_asked_and_nothing_for_an_order_without_landmarks(world: World) -> None:
    """The letters of the listing; a search has none, and « missing » counts episodes, no landmark of a title."""
    for number, title in enumerate(("Le Kid", "Alien", "Zodiac"), start=1):
        _movie(world, title, str(number))

    def read(sort: LibrarySort, query: str | None = None) -> object:
        """Read the marks as pairs, or ``None``."""
        got = world.library.read_index(world.actor, category=None, sort=sort, reversed_=False, query=query)
        return got and [(mark.value, mark.position) for mark in got.marks]

    assert read(LibrarySort.AZ) == [("A", 0), ("K", 1), ("Z", 2)]
    assert read(LibrarySort.AZ, " - ") == [("A", 0), ("K", 1), ("Z", 2)]
    assert read(LibrarySort.AZ, "zod") is None, "the best answers come first: no letter runs through them"
    for unmarked in (LibrarySort.MISSING, LibrarySort.YEAR, LibrarySort.KIND):
        assert read(unmarked) is None, unmarked


def test_an_account_that_cannot_identify_a_folder_is_served_no_path_of_the_machine(world: World) -> None:
    """Without ``pipeline.control`` the folder is still listed, by its title; where it stands is not said."""
    nameless = world.index.item("Home Video", year=None)
    world.index.movie_file(nameless, "films/Home Video")
    world.index.attribute(nameless, "dispatch_path", "/disk1/films/Home Video")
    member = replace(
        world.actor, role_kind=RoleKind.ORDINARY, role_rights=frozenset({Right.LIBRARY_READ}), role_id=RoleId("member")
    )

    found = world.library.read_unidentified(member)

    assert [(one.title, one.folder) for one in found] == [("Home Video", None)]
