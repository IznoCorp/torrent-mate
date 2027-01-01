"""The search's judgement of a release, case by family: the title it bears, its audio, what it holds.

The real names are in ``test_release_corpus.py``; these tests hold the parts the corpus takes as given: the
providers' answers, the queries sent, the reads of the queue, the choice said when a tracker was down.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.acquire._catalogue_titles import CACHE_SECONDS, FAILURE_SECONDS
from personalscraper.acquire._dedup import SearchOutcome
from personalscraper.acquire._factory import build_orchestrator_resolvers
from personalscraper.acquire._filters import (
    _parse_release_identity,
    _read_as_a_film,
    audio_tier_of,
    filter_to_movie,
    filter_to_season,
    without_shows,
)
from personalscraper.acquire._query import search_spellings
from personalscraper.acquire.desired import QualityProfile, Resolution
from personalscraper.acquire.detect import DetectService
from personalscraper.acquire.domain import FollowedSeries, WantedItem
from personalscraper.acquire.known_titles import ProviderKnownTitles
from personalscraper.acquire.orchestrator import GrabOrchestrator
from personalscraper.acquire.other_film import ProviderOtherFilm
from personalscraper.acquire.store import build_acquire_store
from personalscraper.api.metadata._tmdb_parsers import parse_titles
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.api.tracker._ranking import RankingConfig
from personalscraper.conf.models.acquire import AcquireConfig, BandwidthConfig
from personalscraper.core._contracts import ApiError
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.core.units import ByteSize
from tests.conftest import LoggedEvents

FRIEREN = MediaRef(tvdb_id=424536)
ENGLISH = "Frieren: Beyond Journey's End"


def _release(title: str, label: str | None = None) -> TrackerResult:
    """A release of a French tracker, 1080p."""
    return TrackerResult(
        provider="c411",
        tracker_id=title,
        title=title,
        size=ByteSize(2_000_000_000),
        seeders=12,
        leechers=0,
        resolution="1080p",
        info_hash=f"{abs(hash(title)):040x}"[:40],
        download_url="https://tracker.test/1",
        language="MULTI",
        tracker_language=label,
    )


def _registry(**clients: object) -> MagicMock:
    """A metadata registry over the named clients."""
    registry = MagicMock()
    registry.get.side_effect = lambda name: clients[name]
    return registry


# --- The other titles a medium is known by ---------------------------------------------------------------------


def test_a_shows_titles_are_the_ones_of_its_own_entry() -> None:
    """TVDB's search answers several shows: only the follow's own entry names it."""
    tvdb = MagicMock()
    tvdb.search_series.return_value = [
        SimpleNamespace(provider_id="1", original_title="Another", title="Another", display_title="", aliases=()),
        SimpleNamespace(
            provider_id="424536",
            original_title=ENGLISH,
            title="Frieren",
            display_title="",
            aliases=("Sousou no Frieren",),
        ),
    ]
    known = ProviderKnownTitles(_registry(tvdb=tvdb))

    assert known(FRIEREN, "show", "Frieren") == (ENGLISH, "Frieren", "Sousou no Frieren")
    known(FRIEREN, "show", "Frieren")
    assert tvdb.search_series.call_count == 1, "kept for the day"


def test_a_provider_that_fails_names_nothing_and_is_asked_again_later() -> None:
    """A failed read says so, refuses nothing by itself, and is remembered for minutes, not for the day."""
    now = [0.0]
    tmdb = MagicMock()
    tmdb.titles_of.side_effect = ApiError(provider="tmdb", http_status=503, message="down")
    known = ProviderKnownTitles(_registry(tmdb=tmdb), clock=lambda: now[0])

    assert known(MediaRef(tmdb_id=1), "movie", "Film") == ()
    assert known(MediaRef(tmdb_id=1), "movie", "Film") == ()
    assert tmdb.titles_of.call_count == 1
    tmdb.titles_of.side_effect = None
    tmdb.titles_of.return_value = ("The Film",)
    now[0] = FAILURE_SECONDS + 1
    assert known(MediaRef(tmdb_id=1), "movie", "Film") == ("The Film",)
    now[0] += CACHE_SECONDS - 1
    known(MediaRef(tmdb_id=1), "movie", "Film")
    assert tmdb.titles_of.call_count == 2


def test_tmdb_titles_put_the_english_one_first_and_drop_the_empty() -> None:
    """A translation with no title of its own names nothing."""
    raw = {
        "title": "L'Amour ouf",
        "original_title": "L'Amour ouf",
        "translations": {
            "translations": [
                {"iso_639_1": "de", "data": {"title": ""}},
                {"iso_639_1": "it", "data": {"title": "L'amore che non muore"}},
                {"iso_639_1": "en", "data": {"title": "Beating Hearts"}},
            ]
        },
        "alternative_titles": {"titles": [{"title": "Amor Louco"}]},
    }
    assert parse_titles(raw) == ("Beating Hearts", "L'Amour ouf", "L'amore che non muore", "Amor Louco")


def test_the_provider_is_not_asked_when_every_release_bears_a_known_title() -> None:
    """Most searches cost nothing more."""
    asked = MagicMock(return_value=())
    kept = filter_to_season(
        [_release("Frieren.S01.MULTi.VFF.1080p.WEB.x264-GRP")], 1, titles=["Frieren"], other_titles=asked
    )
    assert len(kept) == 1
    asked.assert_not_called()


def test_an_alias_is_the_shows_title_only_word_for_word() -> None:
    """A provider's alias is loose: a release that adds a word to it, or leaves one out, is not the show's."""
    names = ["Frieren.Beyond.Journeys.End.S01.MULTi.1080p.WEB-A", "Beyond.Journeys.End.S01.MULTi.1080p.WEB-B"]
    kept = filter_to_season(
        [_release(one) for one in names], 1, titles=["葬送のフリーレン"], other_titles=lambda: [ENGLISH]
    )
    assert [one.title for one in kept] == names[:1]


# --- The queries -------------------------------------------------------------------------------------------------


def _season(title_ref: MediaRef = FRIEREN) -> WantedItem:
    """A season one wanted."""
    return WantedItem(media_ref=title_ref, kind="season", status="pending", enqueued_at=1, season=1, followed_id=1)


def test_a_title_in_another_script_is_searched_by_its_english_one() -> None:
    """No release is named « 葬送のフリーレン »: four trackers were asked for nothing."""
    queries = [
        q
        for _k, q in search_spellings(_season(), "Frieren", "葬送のフリーレン", other_titles=lambda: ["葬送", ENGLISH])
    ]
    assert any("Beyond" in query for query in queries)
    assert not any("葬送" in query for query in queries)


def test_a_title_of_digits_is_no_other_script() -> None:
    """« 1917 » has no letter at all: it is searched as it is, and nothing else is asked for it."""
    film = WantedItem(media_ref=MediaRef(tmdb_id=1), kind="movie", status="pending", enqueued_at=1, followed_id=1)
    asked = MagicMock(return_value=["Taistelulähetit 1917"])
    queries = [q for _k, q in search_spellings(film, "1917", "1917", 2019, other_titles=asked)]
    assert queries == ["1917 2019"]
    asked.assert_not_called()


# --- Another film's own title ------------------------------------------------------------------------------------


def _films(*found: tuple[str, str]) -> ProviderOtherFilm:
    """The catalogue answering these ``(id, title)`` films to any title."""
    tmdb = MagicMock()
    tmdb.search_movie.return_value = [
        SimpleNamespace(provider_id=one, title=title, original_title="", year=2026) for one, title in found
    ]
    return ProviderOtherFilm(_registry(tmdb=tmdb))


def test_a_longer_title_another_film_bears_is_that_films() -> None:
    """« L'Odyssée de Céleste », of the same year, was taken for « L'Odyssée »; « Première Partie » is Dune's."""
    ref = MediaRef(tmdb_id=1368337)
    films = _films(("1368337", "L'Odyssée"), ("9", "L'Odyssée de Céleste"))
    names = ["L.Odyssee.de.Celeste.2026.VFF.1080p.WEB.H264-A", "L.Odyssee.IMAX.2026.MULTI.VFF.1080p.BluRay.x264-B"]
    kept = filter_to_movie(
        [_release(one) for one in names],
        ["L'Odyssée", "The Odyssey"],
        2026,
        other_film=lambda title: films.names_another(ref, title),
    )
    assert [one.title for one in kept] == names[1:]


@pytest.mark.parametrize(
    ("others", "taken"),
    [
        ([], []),
        (["L.Odyssee.2026.VFF.1080p.WEB.H264-B"], ["L.Odyssee.2026.VFF.1080p.WEB.H264-B"]),
        (["L.Odyssee.VFF.1080p.WEB.H264-B"], ["L.Odyssee.VFF.1080p.WEB.H264-B"]),
    ],
)
def test_a_longer_title_is_not_sure_while_the_catalogue_is_silent(
    tmp_path: Path, others: list[str], taken: list[str]
) -> None:
    """« L'Odyssée de Céleste » stood as a sure « L'Odyssée » when TMDB did not answer: it waits, or goes last."""
    longer = "L.Odyssee.de.Celeste.2026.VFF.1080p.WEB.H264-A"
    ref = MediaRef(tmdb_id=1368337)
    store = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    followed = store.follow.add(
        FollowedSeries(
            media_ref=ref, title="L'Odyssée", original_title="The Odyssey", added_at=1, kind="movie", year=2026
        )
    )
    item = WantedItem(media_ref=ref, kind="movie", status="searching", enqueued_at=1, followed_id=followed)
    trackers = MagicMock()
    trackers.search_candidates.return_value = SearchOutcome(
        results=[replace(_release(longer), seeders=900), *(replace(_release(one), seeders=5) for one in others)],
        trackers_queried=1,
        trackers_errored=0,
    )
    trackers.transports.return_value = {"c411": MagicMock()}
    orchestrator = GrabOrchestrator(
        torrent_client=MagicMock(),
        tracker_registry=trackers,
        event_bus=EventBus(),
        ranking=RankingConfig(min_seeders=0),
        bandwidth=BandwidthConfig(),
        **build_orchestrator_resolvers(
            store, {}, other_film=lambda *_: False, other_film_named=lambda _ref, _title: None
        ),
    )
    try:
        result = orchestrator._search_chain(item, QualityProfile())
    finally:
        store.close()

    assert result.exit_path == ("available" if taken else "search_api_error")
    assert [one.title for one, _ in result.ranked[: result.sure]] == taken
    assert [one.title for one, _ in result.ranked[result.sure :]] == ([longer] if taken else [])


def test_a_show_that_bears_the_films_title_is_no_film() -> None:
    """« Fargo » is a film and a show: a season of it names the film word for word, and states no year."""
    names = ["Fargo.S01.MULTi.1080p.WEB.x264-A", "Fargo.S02E03.VFF.1080p.WEB.x264-B", "Fargo.1996.MULTi.1080p.x264-C"]
    found = [_release(one) for one in names]
    assert [one.title for one in without_shows(found, ["Fargo"])] == names[2:]
    assert without_shows(found, ["Fargo S01 : the film"]) == found


@pytest.mark.parametrize(
    ("ref", "found", "answer"),
    [
        (MediaRef(tmdb_id=1), (("1", "Dune Part One"), ("2", "Dune Part One")), False),
        (MediaRef(tmdb_id=1), (("2", "Dune Part One"),), True),
        (MediaRef(tmdb_id=1), (("2", "Dune"),), False),
        (MediaRef(imdb_id="tt1"), (("2", "Dune Part One"),), None),
    ],
)
def test_the_wanted_films_own_alias_is_never_another_films(
    ref: MediaRef, found: tuple[tuple[str, str], ...], answer: bool | None
) -> None:
    """The follow known by that very title, or a follow no id tells, refuses nothing."""
    assert _films(*found).names_another(ref, "Dune Part One") is answer


def test_films_and_seasons_are_read_alike_in_any_order() -> None:
    """The two readings give the parser different options in one long-lived process: neither may keep the other's."""
    names = ["Dune.2021.MULTi.1080p.WEB-A", "The.Office.US.S03.MULTi.1080p.WEB-B", "Scrubs.2026.S01.MULTI.1080p.WEB"]

    def read(order: list[tuple[str, bool]]) -> dict[tuple[str, bool], tuple[str, int | None]]:
        """Parse the names in this order, nothing kept from before."""
        _read_as_a_film.cache_clear()
        return {(name, film): _parse_release_identity(name, film=film) for name, film in order}

    asked = [(name, film) for name in names for film in (True, False)]
    assert read(asked) == read(asked[::-1])
    assert read(asked)[(names[1], False)] == ("The Office US", None)


# --- What the audio is ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "label", "original", "french"),
    [
        ("Film.2025.LATiN.SPANiSH.MULTi.2160p.WEB.h265-A", None, "en", False),
        ("Film.2025.MULTi.1080p.WEB.h265-A", "english,spanish", "en", False),
        ("Film.2025.MULTi.1080p.WEB.h265-A", "english", "en", True),
        ("Film.2025.MULTi.1080p.WEB.h265-A", "english,french,spanish", "en", True),
        ("Film.2025.ITALIAN.MULTi.VFF.1080p.WEB.h265-A", None, "en", True),
        ("Film.2025.CZECH.HDTV.x264-A", None, "fr", False),
        ("Film.2025.1080p.WEB.x264-A", None, "fr", True),
        ("The.Italian.Job.2003.MULTi.1080p.BluRay.x264-A", None, "en", True),
    ],
)
def test_a_name_that_names_other_languages_is_not_french(
    name: str, label: str | None, original: str, french: bool
) -> None:
    """A MULTI says several languages; the ones it names decide. A word of the title names none."""
    tier = audio_tier_of(_release(name, label), original)
    assert (tier is not None and tier.value == "VF") is french


@pytest.mark.parametrize("token", ["480i", "540p", "576p", "576i"])
def test_a_standard_definition_is_under_a_720p_floor(token: str) -> None:
    """A 576p DVD passed every floor as « unknown »."""
    assert Resolution.from_token(token) == Resolution.R480P


# --- The queue ------------------------------------------------------------------------------------------------------


def test_the_detection_reads_one_episodes_rows_not_the_shows(tmp_path: Path) -> None:
    """A daily show of 1600 episodes had all its rows read for each of them: four million a pass."""
    store = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        ref = MediaRef(tvdb_id=383988)
        follow = store.follow.add(FollowedSeries(media_ref=ref, title="Ici tout commence", added_at=1))
        ids = {
            episode: store.wanted.add(
                WantedItem(
                    media_ref=ref,
                    kind="episode",
                    status="pending",
                    enqueued_at=1,
                    season=7,
                    episode=episode,
                    followed_id=follow,
                )
            )
            for episode in (1, 2, 3)
        }
        assert [row.id for row in store.wanted.list_for_episode(follow, season=7, episode=2)] == [ids[2]]
        service = SimpleNamespace(_store=store)
        with patch.object(
            type(store.wanted), "list_for_followed", side_effect=AssertionError("the whole show was read")
        ):
            standing = DetectService._standing_episode_row(service, follow, 7, 2)  # type: ignore[arg-type]
        assert standing is not None and standing.id == ids[2]
    finally:
        store.close()


# --- A tracker down beside the choice -----------------------------------------------------------------------------


@pytest.mark.parametrize("down", [True, False])
def test_a_choice_made_without_every_tracker_is_said(down: bool, logged_events: LoggedEvents) -> None:
    """The release taken is the best of what was read, and the journal says a tracker did not answer."""
    registry = MagicMock()
    registry.search_candidates.return_value = SearchOutcome(
        results=[_release("Film.2025.MULTi.VFF.1080p.WEB.H265-A")],
        trackers_queried=2,
        trackers_errored=int(down),
        errored_names=["v3x"] if down else [],
        queried_names=["c411", "v3x"],
    )
    orchestrator = GrabOrchestrator(
        tracker_registry=registry,
        torrent_client=None,
        event_bus=EventBus(),
        ranking=RankingConfig(),
        bandwidth=BandwidthConfig(),
        title_resolver=lambda _item: "Film",
        year_resolver=lambda _item: 2025,
    )
    film = WantedItem(media_ref=MediaRef(tmdb_id=1), kind="movie", status="pending", enqueued_at=1, followed_id=1)

    with logged_events() as events:
        verdict = orchestrator.search(film, QualityProfile())

    assert verdict.outcome == "available"
    assert any(one["event"] == "acquire.search.chosen_without_every_tracker" for one in events) is down
    assert verdict.unanswered_on == (("v3x",) if down else ())


@pytest.mark.parametrize(
    "name,film,expected",
    [
        ("Breaking.Bad.2008-2013.S01-S05.1080p.BluRay-GRP", False, ("Breaking Bad", 2008)),
        ("Doctor.Who.2005-2014.S01-S08.COMPLETE", False, ("Doctor Who", 2005)),
        ("Matrix.1999-2003.Trilogy.1080p.BluRay-GRP", True, ("Matrix", 2003)),
    ],
)
def test_a_run_of_years_is_still_a_stated_year(name: str, film: bool, expected: tuple[str, int]) -> None:
    """A run of years is never read as no year: a show's is its first (as the sorter reads it), a film's its last."""
    assert _parse_release_identity(name, film=film) == expected
