"""The media sheet's facts: a held movie, a held show, a medium the library does not hold, a provider down."""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path

import pytest

from personalscraper.acquire.catalogue import ProviderClients
from personalscraper.api.metadata._base import ArtworkItem, CastMember, MediaDetails, SeasonInfo
from personalscraper.app.composition import LazyProviders, build_app_services
from personalscraper.app.errors import AppNotFound, AppUnavailable, RefusalCode
from personalscraper.app.library.facts import CastFact, GenreId, MediaStatus
from personalscraper.app.library.folder_look import FolderLook
from personalscraper.app.library.reread import SheetReread
from personalscraper.app.library.sheets import MediaSheets
from personalscraper.app.owed.model import Cause
from personalscraper.app.owed.reads import OwedThing
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.core.image_file import ImageState
from personalscraper.indexer.library_view import IndexItem, LibraryIndex
from personalscraper.owed import OwedKindId
from personalscraper.reports.reasons import StepReasonCode
from tests._images import SAMPLES, jpeg, stand_in
from tests.unit.app.library.world import World, catalogued


def _movie_details() -> MediaDetails:
    """TMDB's answer for « Heat »."""
    return MediaDetails(
        provider="tmdb",
        provider_id="949",
        title="Heat",
        year=1995,
        overview="Provider synopsis.",
        genres=["Action", "Crime", "Drame"],
        genre_ids=[28, 80, 18],
        runtime_minutes=170,
        rating=7.9,
        images=[
            ArtworkItem(type="poster", url="https://image.tmdb.org/poster.jpg"),
            ArtworkItem(type="backdrop", url="https://image.tmdb.org/backdrop.jpg"),
        ],
        external_ids={"imdb": "tt0113277"},
        directors=["Michael Mann"],
        trailer_url="https://www.youtube.com/watch?v=0xbBLJ1WGwQ",
        trailer_name="Heat - Bande-annonce VF",
        trailer_language="fr",
        cast=[
            CastMember(name="Al Pacino", role="Vincent Hanna", portrait_url="https://image.tmdb.org/t/p/w185/al.jpg"),
            CastMember(
                name="Robert De Niro", role="Neil McCauley", portrait_url="https://image.tmdb.org/t/p/w185/bob.jpg"
            ),
            CastMember(name="Val Kilmer", role="Chris Shiherlis"),
        ],
    )


def _show_details() -> MediaDetails:
    """TVDB's answer for « Outer Range »."""
    return MediaDetails(
        provider="tvdb",
        provider_id="391101",
        title="Outer Range",
        year=2022,
        overview="Provider synopsis.",
        genres=["Drama", "Science Fiction", "Western", "Soap"],
        seasons=[SeasonInfo(season_number=1, episode_count=8), SeasonInfo(season_number=2, episode_count=0)],
        external_ids={"tmdb": "113985", "imdb": "tt11685912"},
        series_status="Ended",
        creators=["Brian Watkins"],
    )


def test_a_held_movie(world: World) -> None:
    """The film variant: no seasons, no episodes, no TMDB television id; the NFO's synopsis wins."""
    movie = world.index.item("Heat", tmdb="949", year=1995, overview="Library synopsis.", provider_read=1_700_000_000.0)
    world.index.movie_file(movie, "films/Heat")
    world.tmdb.movies["949"] = _movie_details()

    sheet = world.sheets.read_sheet(world.actor, MediaRef(tmdb_id=949))

    assert sheet.title == "Heat"
    assert sheet.kind == "movie"
    assert sheet.year == 1995
    assert sheet.rating == 7.9
    assert sheet.genres == (GenreId.ACTION, GenreId.CRIME, GenreId.DRAMA)
    assert sheet.runtime == 170
    assert sheet.overview == "Library synopsis."
    assert sheet.directors == ("Michael Mann",)
    assert sheet.trailer_key == "0xbBLJ1WGwQ"
    assert dict(sheet.ids) == {"tmdb": 949, "imdb": "tt0113277"}
    assert sheet.owned is True
    assert (sheet.seasons, sheet.episodes, sheet.tmdb_television_id) == (None, None, None)
    assert sheet.poster_url == "https://image.tmdb.org/poster.jpg"
    assert sheet.hero_url == "https://image.tmdb.org/backdrop.jpg"
    assert sheet.local_poster is False
    assert sheet.trailer_name == "Heat - Bande-annonce VF"
    assert sheet.trailer_language == "fr"
    assert sheet.cast == (
        CastFact(name="Al Pacino", role="Vincent Hanna"),
        CastFact(name="Robert De Niro", role="Neil McCauley"),
        CastFact(name="Val Kilmer", role="Chris Shiherlis"),
    )
    assert dict(sheet.cast_portraits) == {
        "Al Pacino": "https://image.tmdb.org/t/p/w185/al.jpg",
        "Robert De Niro": "https://image.tmdb.org/t/p/w185/bob.jpg",
    }
    assert world.tmdb.calls == [("movie", "949")]


def test_the_configured_languages_synopsis_speaks_before_an_english_nfo(world: World) -> None:
    """The provider holds the translation, the NFO the English text of an older scrape: the sheet says the former."""
    movie = world.index.item("Heat", tmdb="949", year=1995, overview="An English synopsis.")
    world.index.movie_file(movie, "films/Heat")
    world.tmdb.movies["949"] = replace(_movie_details(), overview="Un synopsis.", overview_localized=True)

    assert world.sheets.read_sheet(world.actor, MediaRef(tmdb_id=949)).overview == "Un synopsis."


def test_the_librarys_http_poster_is_served_over_https(world: World) -> None:
    """With no poster from the provider, the sheet shows the NFO's, an ``http://`` one upgraded (no mixed content)."""
    movie = world.index.item("Heat", tmdb="949", poster_url="http://image.tmdb.org/t/p/w342/heat.jpg")
    world.index.movie_file(movie, "films/Heat")
    world.tmdb.movies["949"] = replace(_movie_details(), images=[])

    sheet = world.sheets.read_sheet(world.actor, MediaRef(tmdb_id=949))

    assert sheet.poster_url == "https://image.tmdb.org/t/p/w342/heat.jpg"


def test_metadata_refreshed_at_is_the_provider_read_date(world: World) -> None:
    """« Metadata refreshed » is the local date the provider data was read (the NFO), never the scan's clock."""
    movie = world.index.item("Heat", tmdb="949", provider_read=1_700_000_000.0)
    world.index.movie_file(movie, "films/Heat")
    world.tmdb.movies["949"] = _movie_details()

    sheet = world.sheets.read_sheet(world.actor, MediaRef(tmdb_id=949))

    assert sheet.metadata_refreshed_at == datetime.fromtimestamp(1_700_000_000.0).date()


def test_a_held_show(world: World) -> None:
    """A show: status and genres as tokens, seasons from the provider, episodes from the catalogue."""
    show = world.index.item("Outer Range", kind="show", tvdb="391101", tmdb="113985", poster_url=None, poster_file=True)
    world.index.episodes(show, 1, [1, 2])
    catalogued(world.store, "tvdb", "391101", {1: [date(2022, 4, 15), date(2022, 4, 22)]})
    world.tvdb.shows["391101"] = _show_details()

    sheet = world.sheets.read_sheet(world.actor, MediaRef(tvdb_id=391101))

    assert sheet.kind == "show"
    assert sheet.status is MediaStatus.ENDED
    assert sheet.genres == (GenreId.DRAMA, GenreId.SCIENCE_FICTION, GenreId.WESTERN)
    assert sheet.creators == ("Brian Watkins",)
    assert sheet.owned is True
    assert sheet.tmdb_television_id == "113985"
    assert dict(sheet.ids) == {"tvdb": 391101, "tmdb": 113985, "imdb": "tt11685912"}
    assert [(s.number, s.episodes, s.air_date) for s in sheet.seasons or ()] == [
        (1, 8, date(2022, 4, 15)),
        (2, None, None),
    ]
    assert sheet.episodes is not None
    assert [(e.number, e.title, e.air_date) for e in sheet.episodes[1]] == [
        (1, "S1E1", date(2022, 4, 15)),
        (2, "S1E2", date(2022, 4, 22)),
    ]
    assert (sheet.poster_url, sheet.local_poster) == (None, True)
    assert sheet.metadata_refreshed_at is None
    assert (sheet.cast, dict(sheet.cast_portraits)) == ((), {})
    assert (sheet.trailer_key, sheet.trailer_name, sheet.trailer_language) == (None, None, None)


def test_a_held_show_with_a_folder_poster_and_a_provider_poster_serves_its_folder(world: World) -> None:
    """The folder's poster wins over the provider's poster, as the library's tile has it: one source for one image.

    The sheet also names the ids of the row holding the medium, the ones the tile asks the folder's poster at.
    """
    show = world.index.item("Outer Range", kind="show", tmdb="113985", poster_url=None, poster_file=True)
    world.index.episodes(show, 1, [1])
    world.tmdb.shows["113985"] = replace(
        _show_details(),
        provider="tmdb",
        provider_id="113985",
        images=[ArtworkItem(type="poster", url="https://image.tmdb.org/poster.jpg")],
    )

    sheet = world.sheets.read_sheet(world.actor, MediaRef(tmdb_id=113985))

    assert sheet.poster_url == "https://image.tmdb.org/poster.jpg"
    assert sheet.local_poster is True
    assert dict(sheet.held_ids) == {"tmdb": 113985}


def test_a_person_listed_twice_keeps_both_roles_and_the_first_portrait(world: World) -> None:
    """One actor in two roles is two cast entries; the portraits map keeps the first one listed."""
    details = MediaDetails(
        provider="tmdb",
        provider_id="77",
        title="Twins",
        cast=[
            CastMember(name="Jane Doe", role="Anna", portrait_url="https://image.tmdb.org/t/p/w185/a.jpg"),
            CastMember(name="Jane Doe", role="Bella", portrait_url="https://image.tmdb.org/t/p/w185/b.jpg"),
        ],
    )
    world.tmdb.movies["77"] = details

    sheet = world.sheets.read_sheet(world.actor, MediaRef(tmdb_id=77))

    assert [(member.name, member.role) for member in sheet.cast] == [("Jane Doe", "Anna"), ("Jane Doe", "Bella")]
    assert dict(sheet.cast_portraits) == {"Jane Doe": "https://image.tmdb.org/t/p/w185/a.jpg"}


def test_a_medium_the_library_does_not_hold(world: World) -> None:
    """Opened from the discovery screen: still answered, not owned; the show is asked first, the movie on its 404."""
    world.tmdb.movies["949"] = _movie_details()

    sheet = world.sheets.read_sheet(world.actor, MediaRef(tmdb_id=949))

    assert sheet.owned is False
    assert sheet.kind == "movie"
    assert sheet.title == "Heat"
    assert sheet.overview == "Provider synopsis."
    assert world.tmdb.calls == [("tv", "949"), ("movie", "949")]


def test_a_medium_followed_and_not_held_draws_its_follow_s_poster(world: World) -> None:
    """The sheet drew the provider's first poster, its follow's card another; the provider's stays for no follow."""
    world.tmdb.movies["949"] = _movie_details()
    kept = {("movie", "tmdb", "949"): "https://image.tmdb.org/own.jpg"}
    sheets = MediaSheets(
        index=LibraryIndex(world.index.path),
        view=world.sheets._view,
        providers=world.sheets._providers,
        language_posters=lambda: kept,
    )

    followed = sheets.read_sheet(world.actor, MediaRef(tmdb_id=949), "movie")

    assert (followed.owned, followed.language_poster_url) == (False, "https://image.tmdb.org/own.jpg")
    assert world.sheets.read_sheet(world.actor, MediaRef(tmdb_id=949), "movie").language_poster_url is None


def _show_sharing_the_number() -> MediaDetails:
    """TMDB's TV answer for the number « Heat » (movie 949) shares: another medium altogether."""
    return MediaDetails(
        provider="tmdb", provider_id="949", title="Chiec non ky dieu", year=1984, creators=["Merv Griffin"]
    )


def test_a_film_the_library_does_not_hold_is_the_film_when_the_kind_says_so(world: World) -> None:
    """D14: a TMDB film and a TMDB show share numbers; the kind the caller names is the only one asked."""
    world.tmdb.movies["949"] = _movie_details()
    world.tmdb.shows["949"] = _show_sharing_the_number()

    sheet = world.sheets.read_sheet(world.actor, MediaRef(tmdb_id=949), "movie")

    assert (sheet.kind, sheet.title, sheet.owned) == ("movie", "Heat", False)
    assert world.tmdb.calls == [("movie", "949")]


def test_a_show_the_library_does_not_hold_is_the_show_when_the_kind_says_so(world: World) -> None:
    """The same number asked as a show answers the show, never the film, and asks the film nothing."""
    world.tmdb.movies["949"] = _movie_details()
    world.tmdb.shows["949"] = _show_sharing_the_number()

    sheet = world.sheets.read_sheet(world.actor, MediaRef(tmdb_id=949), "show")

    assert (sheet.kind, sheet.title) == ("show", "Chiec non ky dieu")
    assert world.tmdb.calls == [("tv", "949")]


def test_a_kind_the_provider_does_not_know_is_not_found_without_asking_the_other(world: World) -> None:
    """Only a show carries the number: asked as a film it is not found, and the show is not tried."""
    world.tmdb.shows["949"] = _show_sharing_the_number()

    with pytest.raises(AppNotFound) as refused:
        world.sheets.read_sheet(world.actor, MediaRef(tmdb_id=949), "movie")

    assert refused.value.code is RefusalCode.MEDIA_NOT_FOUND
    assert world.tmdb.calls == [("movie", "949")]


def test_the_provider_cache_keeps_a_film_and_a_show_of_one_number_apart(world: World) -> None:
    """Read as a film then as a show within the five minutes: each answers its own, neither the other's."""
    world.tmdb.movies["949"] = _movie_details()
    world.tmdb.shows["949"] = _show_sharing_the_number()

    film = world.sheets.read_sheet(world.actor, MediaRef(tmdb_id=949), "movie")
    show = world.sheets.read_sheet(world.actor, MediaRef(tmdb_id=949), "show")
    again = world.sheets.read_sheet(world.actor, MediaRef(tmdb_id=949), "movie")

    assert (film.title, show.title, again.title) == ("Heat", "Chiec non ky dieu", "Heat")
    assert world.tmdb.calls == [("movie", "949"), ("tv", "949")]


def test_a_show_asked_where_a_film_is_held_is_the_providers_show(world: World) -> None:
    """The library holds the film: the same number asked as a show names ANOTHER medium, read from the provider."""
    movie = world.index.item("Heat", tmdb="949", year=1995)
    world.index.movie_file(movie, "films/Heat")
    world.tmdb.movies["949"] = _movie_details()
    world.tmdb.shows["949"] = _show_sharing_the_number()

    sheet = world.sheets.read_sheet(world.actor, MediaRef(tmdb_id=949), "show")

    assert (sheet.kind, sheet.title, sheet.owned) == ("show", "Chiec non ky dieu", False)
    assert world.tmdb.calls == [("tv", "949")]


def test_a_film_asked_where_a_show_is_held_is_the_providers_film(world: World) -> None:
    """The library holds the show: the same number asked as a film is the film, not owned, never a refusal."""
    show = world.index.item("Chiec non ky dieu", kind="show", tmdb="949", tvdb="12")
    world.index.episodes(show, 1, [1])
    world.tmdb.movies["949"] = _movie_details()
    world.tmdb.shows["949"] = _show_sharing_the_number()

    sheet = world.sheets.read_sheet(world.actor, MediaRef(tmdb_id=949), "movie")

    assert (sheet.kind, sheet.title, sheet.owned) == ("movie", "Heat", False)
    assert world.tmdb.calls == [("movie", "949")]


def _film_and_show_held_under_one_number(world: World) -> None:
    """Hold the film « Heat » and the show « Outer Range » under TMDB 949, each with its files."""
    film = world.index.item("Heat", tmdb="949", year=1995)
    world.index.movie_file(film, "films/Heat")
    show = world.index.item("Outer Range", kind="show", tvdb="391101", tmdb="949", year=2022)
    world.index.episodes(show, 1, [1, 2], folder="series/Outer Range (2022)/Saison 01")
    world.tmdb.movies["949"] = _movie_details()
    world.tmdb.shows["949"] = _show_sharing_the_number()


def test_both_media_held_under_one_number_the_show_kind_reads_the_held_show(world: World) -> None:
    """D14: a film AND a show held at one number: ``kind=show`` is the held show, owned, never the film's rows."""
    _film_and_show_held_under_one_number(world)

    sheet = world.sheets.read_sheet(world.actor, MediaRef(tmdb_id=949), "show")

    assert (sheet.kind, sheet.title, sheet.owned) == ("show", "Outer Range", True)


def test_both_media_held_under_one_number_the_movie_kind_reads_the_held_film(world: World) -> None:
    """The same library asked as a film: the held film, owned."""
    _film_and_show_held_under_one_number(world)

    sheet = world.sheets.read_sheet(world.actor, MediaRef(tmdb_id=949), "movie")

    assert (sheet.kind, sheet.title, sheet.owned) == ("movie", "Heat", True)


def test_a_kind_that_agrees_with_the_held_row_reads_it(world: World) -> None:
    """The kind the row holds is accepted: the held sheet, owned."""
    movie = world.index.item("Heat", tmdb="949", year=1995)
    world.index.movie_file(movie, "films/Heat")
    world.tmdb.movies["949"] = _movie_details()

    sheet = world.sheets.read_sheet(world.actor, MediaRef(tmdb_id=949), "movie")

    assert (sheet.kind, sheet.owned) == ("movie", True)


def test_an_id_no_provider_knows(world: World) -> None:
    """An id the provider answers 404 for, as a show and as a movie: ``media.not_found``."""
    with pytest.raises(AppNotFound) as refused:
        world.sheets.read_sheet(world.actor, MediaRef(tmdb_id=1))

    assert refused.value.code is RefusalCode.MEDIA_NOT_FOUND


def test_an_imdb_id_the_library_does_not_hold(world: World) -> None:
    """No client reads a sheet by IMDb id: an IMDb id the library does not hold is not found."""
    with pytest.raises(AppNotFound) as refused:
        world.sheets.read_sheet(world.actor, MediaRef(imdb_id="tt0113277"))

    assert refused.value.code is RefusalCode.MEDIA_NOT_FOUND


def test_an_imdb_id_the_library_holds(world: World) -> None:
    """An IMDb id the library holds is read at the row's TMDB id."""
    movie = world.index.item("Heat", tmdb="949", imdb="tt0113277")
    world.index.movie_file(movie, "films/Heat")
    world.tmdb.movies["949"] = _movie_details()

    assert world.sheets.read_sheet(world.actor, MediaRef(imdb_id="tt0113277")).title == "Heat"


def test_a_film_held_under_an_imdb_id_alone_is_shown(world: World) -> None:
    """No provider reads it, and the library holds it: its sheet is the library's facts, never « not found »."""
    movie = world.index.item("Heat", imdb="tt0113277", year=1995, overview="Library synopsis.")
    world.index.movie_file(movie, "films/Heat")

    sheet = world.sheets.read_sheet(world.actor, MediaRef(imdb_id="tt0113277"))

    assert (sheet.title, sheet.year, sheet.overview, sheet.owned) == ("Heat", 1995, "Library synopsis.", True)
    assert dict(sheet.ids) == {"imdb": "tt0113277"}
    assert sheet.provider_refusal is RefusalCode.MEDIA_NOT_FOUND


def test_a_held_medium_is_dated_as_its_folder_is(world: World) -> None:
    """The list, the folder and Plex say one year; the sheet said the provider's. With none held, the provider's."""
    dated = world.index.item("Heat", tmdb="949", year=1996)
    world.index.movie_file(dated, "films/Heat")
    undated = world.index.item("Heat", tmdb="950", year=None)
    world.index.movie_file(undated, "films/Heat again")
    world.tmdb.movies["949"] = _movie_details()
    world.tmdb.movies["950"] = replace(_movie_details(), provider_id="950")
    world.tmdb.movies["951"] = replace(_movie_details(), provider_id="951")

    years = [world.sheets.read_sheet(world.actor, MediaRef(tmdb_id=one)).year for one in (949, 950, 951)]

    assert years == [1996, 1995, 1995]


def test_a_provider_down_for_a_medium_the_library_does_not_hold(world: World) -> None:
    """A provider that does not answer, and nothing held to show: ``provider.unavailable``, never a 500."""
    world.tmdb.down = True

    with pytest.raises(AppUnavailable) as refused:
        world.sheets.read_sheet(world.actor, MediaRef(tmdb_id=949))

    assert refused.value.code is RefusalCode.PROVIDER_UNAVAILABLE
    assert refused.value.params == {"provider": "tmdb"}


def test_a_held_film_is_shown_when_its_provider_does_not_answer(world: World) -> None:
    """What the library holds is served with the provider's refusal beside it, never lost to it."""
    movie = world.index.item(
        "Heat", tmdb="949", imdb="tt0113277", year=1995, overview="Library synopsis.", provider_read=1_700_000_000.0
    )
    world.index.movie_file(movie, "films/Heat")
    world.tmdb.down = True

    sheet = world.sheets.read_sheet(world.actor, MediaRef(tmdb_id=949))

    assert (sheet.title, sheet.kind, sheet.year, sheet.owned) == ("Heat", "movie", 1995, True)
    assert sheet.overview == "Library synopsis."
    assert dict(sheet.ids) == {"tmdb": 949, "imdb": "tt0113277"}
    assert sheet.metadata_refreshed_at == datetime.fromtimestamp(1_700_000_000.0).date()
    assert sheet.provider_refusal is RefusalCode.PROVIDER_UNAVAILABLE
    assert (sheet.rating, sheet.cast, sheet.genres) == (None, (), ())


def test_a_held_show_is_shown_when_its_provider_does_not_answer(world: World) -> None:
    """A held show keeps its kind, its title and its ids."""
    show = world.index.item("Outer Range", kind="show", tvdb="391101", tmdb="113985")
    world.index.episodes(show, 1, [1])
    world.tvdb.down = True

    sheet = world.sheets.read_sheet(world.actor, MediaRef(tvdb_id=391101))

    assert (sheet.title, sheet.kind, sheet.owned) == ("Outer Range", "show", True)
    assert dict(sheet.ids) == {"tvdb": 391101, "tmdb": 113985}
    assert sheet.provider_refusal is RefusalCode.PROVIDER_UNAVAILABLE


def test_a_held_film_its_provider_no_longer_knows_is_shown(world: World) -> None:
    """An id its provider withdrew is said apart: the sheet still offers what corrects it."""
    movie = world.index.item("Heat", tmdb="949")
    world.index.movie_file(movie, "films/Heat")

    sheet = world.sheets.read_sheet(world.actor, MediaRef(tmdb_id=949))

    assert (sheet.title, sheet.owned) == ("Heat", True)
    assert sheet.provider_refusal is RefusalCode.MEDIA_NOT_FOUND


def test_a_provider_that_answers_again_leaves_no_refusal(world: World) -> None:
    """The refusal is never kept: the next read is the provider's answer."""
    movie = world.index.item("Heat", tmdb="949")
    world.index.movie_file(movie, "films/Heat")
    world.tmdb.movies["949"] = _movie_details()
    world.tmdb.down = True
    world.sheets.read_sheet(world.actor, MediaRef(tmdb_id=949))
    world.tmdb.down = False

    sheet = world.sheets.read_sheet(world.actor, MediaRef(tmdb_id=949))

    assert (sheet.provider_refusal, sheet.rating) == (None, 7.9)


def test_no_tmdb_key_builds_the_services_and_answers_provider_unavailable(
    world: World, test_config: Config, caplog: pytest.LogCaptureFixture
) -> None:
    """No ``TMDB_API_KEY``: the services still build, and a sheet answers ``provider.unavailable``, said once."""
    config = test_config.model_copy(
        update={
            "indexer": test_config.indexer.model_copy(update={"db_path": world.index.path}),
            "acquire": test_config.acquire.model_copy(update={"db_path": world.data_dir / "acquire.db"}),
        }
    )
    services = build_app_services(config, Settings(_env_file=None, tmdb_api_key=""), event_bus=EventBus())  # type: ignore[call-arg]
    caplog.set_level(logging.DEBUG)
    try:
        assert isinstance(services.sheets._providers, LazyProviders)
        for _ in range(2):
            with pytest.raises(AppUnavailable) as refused:
                services.sheets.read_sheet(world.actor, MediaRef(tmdb_id=949))
            assert refused.value.code is RefusalCode.PROVIDER_UNAVAILABLE
            assert refused.value.params == {"provider": "tmdb"}
    finally:
        services.close()
    said = [
        record.msg
        for record in caplog.records
        if record.name == "app.composition"
        and isinstance(record.msg, dict)
        and record.msg["event"] == "app.providers.unavailable"
    ]
    assert len(said) == 1
    assert said[0]["issues"] == ["missing_credentials"]


def test_the_provider_answer_is_cached_five_minutes(world: World) -> None:
    """A second read within 300 s asks the provider nothing; past it, the provider is asked again."""
    movie = world.index.item("Heat", tmdb="949")
    world.index.movie_file(movie, "films/Heat")
    world.tmdb.movies["949"] = _movie_details()

    world.sheets.read_sheet(world.actor, MediaRef(tmdb_id=949))
    world.clock[0] += 299
    world.sheets.read_sheet(world.actor, MediaRef(tmdb_id=949))
    world.clock[0] += 2
    world.sheets.read_sheet(world.actor, MediaRef(tmdb_id=949))

    assert world.tmdb.calls == [("movie", "949"), ("movie", "949")]


def _tmdb_show_details() -> MediaDetails:
    """TMDB's answer for « Outer Range »: the trailer and the rating TVDB does not give."""
    return MediaDetails(
        provider="tmdb",
        provider_id="113985",
        title="Outer Range",
        rating=7.2,
        trailer_url="https://www.youtube.com/watch?v=4G1gEQsc0Cc",
        trailer_name="Outer Range - Official Trailer",
        trailer_language="en",
        creators=["Someone Else"],
    )


def test_a_show_read_at_tvdb_takes_its_trailer_and_rating_from_tmdb(world: World) -> None:
    """TVDB gives no trailer nor rating: both are read at TMDB through the show's TMDB id."""
    show = world.index.item("Outer Range", kind="show", tvdb="391101", tmdb="113985")
    world.index.episodes(show, 1, [1])
    world.tvdb.shows["391101"] = _show_details()
    world.tmdb.shows["113985"] = _tmdb_show_details()

    sheet = world.sheets.read_sheet(world.actor, MediaRef(tvdb_id=391101))

    assert (sheet.trailer_key, sheet.trailer_name, sheet.trailer_language) == (
        "4G1gEQsc0Cc",
        "Outer Range - Official Trailer",
        "en",
    )
    assert sheet.rating == 7.2
    assert sheet.creators == ("Brian Watkins",)
    assert world.tmdb.calls == [("tv", "113985")]


def test_a_show_read_at_tvdb_answers_without_trailer_and_rating_when_tmdb_fails(world: World) -> None:
    """TMDB down: the sheet still answers from TVDB, its trailer and rating unknown."""
    show = world.index.item("Outer Range", kind="show", tvdb="391101", tmdb="113985")
    world.index.episodes(show, 1, [1])
    world.tvdb.shows["391101"] = _show_details()
    world.tmdb.down = True

    sheet = world.sheets.read_sheet(world.actor, MediaRef(tvdb_id=391101))

    assert sheet.title == "Outer Range"
    assert (sheet.trailer_key, sheet.trailer_name, sheet.trailer_language, sheet.rating) == (None, None, None, None)
    assert world.tmdb.calls == [("tv", "113985")]


def test_a_sheet_tmdb_did_not_complete_is_whole_as_soon_as_tmdb_is_back(world: World) -> None:
    """Kept five minutes, the sheet said no trailer and no rating though TMDB answered again."""
    show = world.index.item("Outer Range", kind="show", tvdb="391101", tmdb="113985")
    world.index.episodes(show, 1, [1])
    world.tvdb.shows["391101"] = _show_details()
    world.tmdb.shows["113985"] = _tmdb_show_details()
    world.tmdb.down = True
    world.sheets.read_sheet(world.actor, MediaRef(tvdb_id=391101))
    world.tmdb.down = False

    sheet = world.sheets.read_sheet(world.actor, MediaRef(tvdb_id=391101))

    assert (sheet.trailer_key, sheet.rating) == ("4G1gEQsc0Cc", 7.2)


def test_a_sheet_whose_tmdb_id_tmdb_does_not_know_is_kept(world: World) -> None:
    """TMDB answered that it knows none: asked again at each read, it would say the same."""
    show = world.index.item("Outer Range", kind="show", tvdb="391101", tmdb="113985")
    world.index.episodes(show, 1, [1])
    world.tvdb.shows["391101"] = _show_details()

    for _ in range(2):
        world.sheets.read_sheet(world.actor, MediaRef(tvdb_id=391101))

    assert world.tmdb.calls == [("tv", "113985")]


def test_a_show_read_at_tvdb_without_a_tmdb_id_asks_tmdb_nothing(world: World) -> None:
    """No TMDB id known: the sheet is TVDB's alone, as before."""
    details = _show_details()
    show = world.index.item("Outer Range", kind="show", tvdb="391101")
    world.index.episodes(show, 1, [1])
    world.tvdb.shows["391101"] = MediaDetails(**{**details.__dict__, "external_ids": {"imdb": "tt11685912"}})

    sheet = world.sheets.read_sheet(world.actor, MediaRef(tvdb_id=391101))

    assert (sheet.trailer_key, sheet.rating) == (None, None)
    assert world.tmdb.calls == []


def test_a_held_show_says_the_trailer_its_folder_holds(world: World, tmp_path: Path) -> None:
    """Row 409, D17: no provider trailer, but the engine filed one in ``Trailers/``: the sheet says it is filed.

    The engine finds a show's trailer at TMDB in a fallback language the sheet's own read
    does not ask, and files it; the sheet then said « no trailer from the provider » over
    a folder holding it.
    """
    world.index.mount(1, tmp_path / "disk1")
    show = world.index.item("Outer Range", kind="show", tvdb="391101")
    world.index.episodes(show, 1, [1], folder="series/Outer Range (2022)/Saison 01")
    trailers = tmp_path / "disk1" / "series" / "Outer Range (2022)" / "Trailers"
    trailers.mkdir(parents=True)
    (trailers / "Outer Range (2022).mp4").write_bytes(b"trailer")
    details = _show_details()
    world.tvdb.shows["391101"] = MediaDetails(**{**details.__dict__, "external_ids": {}})

    sheet = world.sheets.read_sheet(world.actor, MediaRef(tvdb_id=391101))

    assert (sheet.trailer_key, sheet.trailer_filed) == (None, True)

    (trailers.parent / "tvshow.nfo").write_text(
        "<tvshow><trailer>https://www.youtube.com/watch?v=abcDEF12345</trailer></tvshow>", encoding="utf-8"
    )
    sheet = world.sheets.read_sheet(world.actor, MediaRef(tvdb_id=391101))

    # WATCHED WHERE IT CAME FROM, its address being written beside it: a held show keeps its link.
    assert (sheet.trailer_key, sheet.trailer_name, sheet.trailer_filed) == ("abcDEF12345", "Outer Range", False)


def test_a_sheet_says_what_the_medium_misses_until_its_trailer_is_there(world: World, tmp_path: Path) -> None:
    """The retry's row outlives by up to an hour a trailer that came by another way: the disk is right."""
    world.index.mount(1, tmp_path / "disk1")
    film = world.index.item("Solaris", tmdb="593")
    world.index.movie_file(film, "films/Solaris")
    folder = tmp_path / "disk1" / "films" / "Solaris"
    folder.mkdir(parents=True)
    trailer = OwedThing(OwedKindId.TRAILER, Cause.FAILED, 1_798_974_000.0)
    poster = OwedThing(OwedKindId.POSTER, Cause.FAILED, 1_798_974_000.0)
    (folder / "poster.jpg").write_bytes(jpeg())
    landscape = OwedThing(OwedKindId.LANDSCAPE, Cause.FAILED, 1_798_974_000.0)
    asked: list[tuple[str, set[str] | None]] = []

    def owed(held: IndexItem, lacking: set[str] | None) -> tuple[OwedThing, ...]:
        asked.append((held.title, lacking))
        return tuple(one for one in (landscape, poster, trailer) if lacking is None or one.kind.value in lacking)

    world.tmdb.movies["593"] = MediaDetails(**{**_show_details().__dict__, "external_ids": {}})
    sheets = MediaSheets(
        index=LibraryIndex(world.index.path),
        view=world.view,
        providers=ProviderClients(tvdb=world.tvdb, tmdb=world.tmdb),  # type: ignore[arg-type]
        owed=owed,
    )

    assert sheets.read_sheet(world.actor, MediaRef(tmdb_id=593)).owed == (landscape, trailer)
    assert asked == [("Solaris", {"landscape", "trailer"})]
    (folder / "Solaris-trailer.mp4").write_bytes(b"trailer")
    assert sheets.read_sheet(world.actor, MediaRef(tmdb_id=593)).owed == (landscape,)


def test_a_held_show_says_what_its_folder_lacks(world: World, tmp_path: Path) -> None:
    """Read on the disk: the poster of the video, no landscape, the season's poster, one episode's image and sheet."""
    world.index.mount(1, tmp_path / "disk1")
    show = world.index.item("Outer Range", kind="show", tvdb="391101")
    world.index.episodes(show, 1, [1], folder="series/Outer Range (2022)/Saison 01")
    folder = tmp_path / "disk1" / "series" / "Outer Range (2022)"
    season = folder / "Saison 01"
    season.mkdir(parents=True)
    (folder / "poster.jpg").write_bytes(stand_in())
    for name in ("S01E01 - A.mkv", "S01E01 - A.nfo", "S01E02 - B.mkv"):
        (season / name).write_bytes(b"x")
    (season / "S01E01 - A-thumb.jpg").write_bytes(jpeg())
    details = _show_details()
    world.tvdb.shows["391101"] = MediaDetails(**{**details.__dict__, "external_ids": {}})

    lacks = world.sheets.read_sheet(world.actor, MediaRef(tvdb_id=391101)).lacks

    assert [(one.code.value.rpartition(".")[2], one.params["part"], one.params.get("episode")) for one in lacks] == [
        ("image_stand_in", "poster", None),
        ("image_missing", "landscape", None),
        ("image_missing", "season_poster", None),
        ("image_missing", "episode_image", 2),
        ("image_missing", "episode_nfo", 2),
    ]


def test_a_sheet_judges_an_episode_s_image_by_its_content(world: World, tmp_path: Path) -> None:
    """One of the video, a cut one, one under the episode's former title: found and judged as the repair does.

    Contract: an episode's image is lacking by what it holds, never by its exact name.
    """
    season = _held_show(world, tmp_path) / "Saison 01"
    season.mkdir(parents=True)
    images = {"S01E01 - A": stand_in(), "S01E02 - B": b"<html>", "S01E03 - Former": jpeg(), "S01E04 - D": jpeg()}
    for name, content in images.items():
        (season / f"{name}-thumb.jpg").write_bytes(content)
    for name in ("S01E01 - A", "S01E02 - B", "S01E03 - C", "S01E04 - D"):
        (season / f"{name}.mkv").write_bytes(b"x")

    lacks = world.sheets.read_sheet(world.actor, MediaRef(tvdb_id=391101)).lacks

    said = [one for one in lacks if one.params["part"] == "episode_image"]
    assert [(one.code.value.rpartition(".")[2], one.params["episode"]) for one in said] == [
        ("image_stand_in", 1),
        ("image_missing", 2),
    ]


def test_a_sheet_asks_its_images_to_the_judge_it_is_given(world: World, tmp_path: Path) -> None:
    """A show has one an episode: the application's remembers what it judged, and opens none unchanged."""
    season = _held_show(world, tmp_path) / "Saison 01"
    season.mkdir(parents=True)
    (season / "S01E01 - A.mkv").write_bytes(b"x")
    (season / "S01E01 - A-thumb.jpg").write_bytes(b"not read")
    asked: list[str] = []

    class Judge:
        """The application's, which remembers it real."""

        def state(self, path: Path) -> ImageState:
            """Say it."""
            asked.append(path.name)
            return ImageState.REAL

        def keep(self) -> None:
            """Nothing is judged anew."""

    sheets = MediaSheets(
        index=LibraryIndex(world.index.path),
        view=world.view,
        providers=ProviderClients(tvdb=world.tvdb, tmdb=world.tmdb),  # type: ignore[arg-type]
        judging=Judge,
    )

    lacks = sheets.read_sheet(world.actor, MediaRef(tvdb_id=391101)).lacks

    assert (asked, [one for one in lacks if one.params["part"] == "episode_image"]) == (["S01E01 - A-thumb.jpg"], [])


def test_a_sheet_does_not_wait_for_a_long_folder(world: World, tmp_path: Path) -> None:
    """« Les Simpson » opened after forty-four seconds of images: the sheet comes at once, what lacks follows.

    One judge whoever asks; its judgements are kept, and one reading more tells what lacks.
    """
    season = _held_show(world, tmp_path) / "Saison 01"
    season.mkdir(parents=True)
    (season / "S01E01 - A.mkv").write_bytes(b"x")
    (season / "S01E01 - A-thumb.jpg").write_bytes(b"not read")
    free, kept = threading.Event(), threading.Event()
    judges: list[int] = []

    class Slow:
        """A disk that gives an image when it pleases."""

        def __init__(self) -> None:
            """Count the judges."""
            judges.append(1)

        def state(self, path: Path) -> ImageState:
            """Wait for the disk."""
            free.wait(10)
            return ImageState.BROKEN

        def keep(self) -> None:
            """Say it was asked."""
            kept.set()

    recorded: list[object] = []
    sheets = MediaSheets(
        index=LibraryIndex(world.index.path),
        view=world.view,
        providers=ProviderClients(tvdb=world.tvdb, tmdb=world.tmdb),  # type: ignore[arg-type]
        judging=Slow,
        look_wait_s=0.05,
        owed=lambda _held, lacking: (recorded.append(lacking), ())[1],
    )

    first, second = (sheets.read_sheet(world.actor, MediaRef(tvdb_id=391101)) for _ in range(2))
    assert [(one.folder_being_read, one.lacks) for one in (first, second)] == [(True, ())] * 2
    assert (judges, recorded) == ([1], [None, None]), "one judge, and nothing said of what the folder lacks"

    free.set()
    assert kept.wait(10)
    deadline = time.monotonic() + 10
    while (told := sheets.read_sheet(world.actor, MediaRef(tvdb_id=391101))).folder_being_read:
        assert time.monotonic() < deadline
    assert "episode_image" in {one.params["part"] for one in told.lacks}
    assert judges == [1]


def test_a_sheet_read_ahead_opens_no_folder(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """A list read ahead asks for dozens of sheets: none looks at a disk, and each says its folder is still unread."""
    looked: list[object] = []
    monkeypatch.setattr(FolderLook, "look", lambda _self, mounted, _kind: looked.append(mounted))
    movie = world.index.item("Heat", tmdb="949", year=1995)
    world.index.movie_file(movie, "films/Heat")
    world.tmdb.movies["949"] = _movie_details()

    ahead = world.sheets.read_sheet(world.actor, MediaRef(tmdb_id=949), ahead=True)

    assert (looked, ahead.owned, ahead.folder_being_read, ahead.lacks) == ([], True, True, ())
    world.sheets.read_sheet(world.actor, MediaRef(tmdb_id=949))
    assert len(looked) == 1


def _held_show(world: World, tmp_path: Path) -> Path:
    """Hold a show on a mounted disk.

    Args:
        world: The world.
        tmp_path: Pytest's temporary directory.

    Returns:
        Its folder, to make.
    """
    world.index.mount(1, tmp_path / "disk1")
    show = world.index.item("Outer Range", kind="show", tvdb="391101")
    world.index.episodes(show, 1, [1], folder="series/Outer Range (2022)/Saison 01")
    world.tvdb.shows["391101"] = MediaDetails(**{**_show_details().__dict__, "external_ids": {}})
    return tmp_path / "disk1" / "series" / "Outer Range (2022)"


@pytest.mark.parametrize(
    ("poster", "lacking"),
    [(None, [0]), ("season00-poster.jpg", []), ("season-specials-poster.jpg", [])],
    ids=["none", "numbered", "specials"],
)
def test_the_specials_poster_is_looked_for_under_both_its_names(
    world: World, tmp_path: Path, poster: str | None, lacking: list[int]
) -> None:
    """Season 0 lacks its poster as any season does, and it never passes for the show's own."""
    folder = _held_show(world, tmp_path)
    (folder / "Saison 00").mkdir(parents=True)
    if poster is not None:
        (folder / poster).write_bytes(jpeg())

    lacks = world.sheets.read_sheet(world.actor, MediaRef(tvdb_id=391101)).lacks

    assert [one.params["season"] for one in lacks if one.params["part"] == "season_poster"] == lacking
    assert "poster" in [one.params["part"] for one in lacks], "the show's own is still missing"


def test_an_image_nothing_could_judge_does_not_pass_for_a_good_one(world: World, tmp_path: Path) -> None:
    """It is there, and could not be checked: the sheet says so."""
    folder = _held_show(world, tmp_path)
    folder.mkdir(parents=True)
    (folder / "poster.jpg").write_bytes(SAMPLES["other.gif"])
    (folder / "landscape.jpg").write_bytes(jpeg(size=(160, 90)))

    lacks = world.sheets.read_sheet(world.actor, MediaRef(tvdb_id=391101)).lacks

    assert [(one.code.value, one.params["part"]) for one in lacks] == [("step.scrape.image_unread", "poster")]


def test_a_folder_that_cannot_be_read_does_not_pass_for_a_complete_one(world: World, tmp_path: Path) -> None:
    """The index knows the show, its folder is not there: nothing is known of what it lacks."""
    _held_show(world, tmp_path)

    lacks = world.sheets.read_sheet(world.actor, MediaRef(tvdb_id=391101)).lacks

    assert [one.code for one in lacks] == [StepReasonCode.SCRAPE_FOLDER_UNREADABLE]


def test_a_real_poster_beside_the_video_s_is_the_one_that_counts(world: World, tmp_path: Path) -> None:
    """A person's ``poster.jpg`` beside an image of the video: nothing lacks."""
    folder = _held_show(world, tmp_path)
    folder.mkdir(parents=True)
    (folder / "Outer Range-poster.jpg").write_bytes(stand_in())
    (folder / "poster.jpg").write_bytes(jpeg())
    (folder / "landscape.jpg").write_bytes(jpeg(size=(160, 90)))

    assert world.sheets.read_sheet(world.actor, MediaRef(tvdb_id=391101)).lacks == ()


def test_a_sheet_whose_provider_holds_no_translation_says_the_stored_one(world: World) -> None:
    """TVDB has no text in the language, TMDB's is stored: the sheet says what the library's list says."""
    show = world.index.item("Outer Range", kind="show", tvdb="391101", tmdb="113985", overview="An English synopsis.")
    world.index.episodes(show, 1, [1])
    world.tvdb.shows["391101"] = _show_details()
    sheets = MediaSheets(
        index=LibraryIndex(world.index.path),
        view=world.view,
        providers=ProviderClients(tvdb=world.tvdb, tmdb=world.tmdb),  # type: ignore[arg-type]
        language_synopses=lambda media: {(kind, "tvdb", str(ids["tvdb"])): "Un synopsis." for kind, ids in media},
    )

    assert sheets.read_sheet(world.actor, MediaRef(tvdb_id=391101)).overview == "Un synopsis."
    assert world.sheets.read_sheet(world.actor, MediaRef(tvdb_id=391101)).overview == "An English synopsis."


@pytest.mark.parametrize(("age_days", "reread"), [(31, True), (29, False)])
def test_opening_a_sheet_reads_an_old_catalogue_again_without_waiting(
    world: World, age_days: int, reread: bool
) -> None:
    """A reading older than a month is asked again behind the sheet, which answers from what is held."""
    catalogued(world.store, "tvdb", "391101", {1: [date(2022, 4, 15)]})
    world.tvdb.shows["391101"] = _show_details()
    read_at = world.view.read_at(("tvdb", "391101"))
    assert read_at is not None
    asked: list[tuple[str, str]] = []
    reread_of = SheetReread(
        db_path=world.data_dir / "acquire.db",
        providers=world.sheets._providers,
        clock=lambda: read_at + age_days * 86400,
        spawn=lambda work: asked.append(("tvdb", "391101")),
    )
    sheets = MediaSheets(
        index=LibraryIndex(world.index.path), view=world.view, providers=world.sheets._providers, reread=reread_of.ask
    )

    sheet = sheets.read_sheet(world.actor, MediaRef(tvdb_id=391101))

    assert sheet.episodes is not None
    assert asked == ([("tvdb", "391101")] if reread else [])
