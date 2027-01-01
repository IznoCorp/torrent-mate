"""Which addresses the finder names for a medium's trailer, and in which order.

The registry and the YouTube search are doubles; the cache is real, in a temporary folder.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
import requests
import yt_dlp

from personalscraper.api._contracts import ApiError, CircuitOpenError
from personalscraper.api.metadata._base import Video
from personalscraper.trailers.discovery.trailer_finder import TrailerFinder
from personalscraper.trailers.discovery.trailers_cache import TrailersCache
from personalscraper.trailers.discovery.upload_judge import Upload

_YT = "https://www.youtube.com/watch?v="


def _video(key: str, kind: Any = "trailer", *, official: bool = True, site: Any = "youtube") -> Video:
    """A video as TMDB holds it."""
    return Video(id=key, site=site, key=key, type=kind, official=official, size=1080, iso_639_1="xx")


class _Sources:
    """TMDB and YouTube as doubles, and the finder over them."""

    def __init__(self, folder: Path) -> None:
        """Make both empty: TMDB holds no video, the search answers nothing.

        Args:
            folder: Where the cache is kept.
        """
        self.videos: dict[str, list[Video] | Exception] = {}
        self.search = MagicMock()
        self.search.search.return_value = []
        self.tmdb = MagicMock()
        self.tmdb.get_videos.side_effect = self._videos
        self.tmdb._fetch_videos_strict.side_effect = self._videos
        self.tmdb.get_movie.return_value = SimpleNamespace(original_language="fr", original_title="Fight Club")
        self.tmdb.get_tv.return_value = SimpleNamespace(original_language="en", original_title="Show")
        self.tmdb.titles_of.return_value = ("Fight Club",)
        self.registry = MagicMock()
        self.registry.get.return_value = self.tmdb
        self.registry.locked.return_value = SimpleNamespace(provider=self.tmdb, bound_id="550")
        self.finder = TrailerFinder(
            registry=self.registry,
            youtube_search=self.search,
            cache=TrailersCache(folder / "cache.json"),
            languages=["fr-FR", "en-US"],
        )

    def _videos(self, *args: Any) -> list[Video]:
        """TMDB's videos of the language asked, or its failure."""
        held = self.videos.get(args[-1], [])
        if isinstance(held, Exception):
            raise held
        return held

    def candidates(self, tmdb_id: int | None = 550, kind: str = "movie", **asked: Any) -> list[str]:
        """Every address of « Fight Club », or of what is asked."""
        return list(self.finder.candidates(tmdb_id, kind, **{"title": "Fight Club", "year": 1999, **asked}))


@pytest.fixture()
def sources(tmp_path: Path) -> _Sources:
    """TMDB and YouTube, both empty."""
    return _Sources(tmp_path)


class TestTmdbFirst:
    """TMDB's own videos, language by language."""

    def test_trailers_before_teasers_french_first(self, sources: _Sources) -> None:
        """In each language: the trailers, the official ones first, then the teasers; the search last."""
        sources.videos = {
            "fr-FR": [_video("fr-teaser", "teaser"), _video("fr-fan", official=False), _video("fr")],
            "en-US": [_video("en"), _video("fr")],
        }
        sources.search.search.return_value = [Upload("yt", "Fight Club 1999 trailer", 100)]
        assert sources.candidates() == [_YT + key for key in ("fr", "fr-fan", "fr-teaser", "en", "yt")]

    def test_a_french_upload_goes_before_tmdb_s_english_trailer(self, sources: _Sources) -> None:
        """A French trailer, else a subtitled one, and English only then (the operator's order, 2027-01-01)."""
        sources.videos = {"en-US": [_video("en")]}
        sources.search.search.return_value = [
            Upload("plain", "Fight Club 1999 trailer", 100),
            Upload("sub", "Fight Club 1999 bande annonce VOSTFR", 100),
            Upload("dub", "Fight Club 1999 bande annonce VF", 100),
        ]
        assert sources.candidates() == [_YT + key for key in ("dub", "sub", "en", "plain")]
        assert sources.search.search.call_count == 1

    @pytest.mark.parametrize("failure", [CircuitOpenError("youtube", 60), OSError("down")])
    def test_the_english_one_is_named_when_the_search_is_out(self, sources: _Sources, failure: Exception) -> None:
        """No outage of the search keeps back what TMDB lists."""
        sources.videos = {"en-US": [_video("en")]}
        sources.search.search.side_effect = failure
        named = sources.finder.candidates(550, "movie", title="Fight Club", year=1999)
        assert next(named) == _YT + "en"

    def test_a_clip_or_a_making_of_is_no_trailer(self, sources: _Sources) -> None:
        """Taken for the trailer before, whichever came first."""
        sources.videos = {"fr-FR": [_video("making", "other"), _video("clip", "clip")]}
        assert sources.candidates() == []

    def test_one_read_when_the_first_address_does(self, sources: _Sources) -> None:
        """Nothing more is asked than what is needed."""
        sources.videos = {"fr-FR": [_video("fr")]}
        assert next(sources.finder.candidates(550, "movie", title="Fight Club", year=1999)) == _YT + "fr"
        assert sources.tmdb.get_videos.call_count == 1
        sources.search.search.assert_not_called()

    def test_the_original_language_is_read_too(self, sources: _Sources) -> None:
        """A Korean film has its trailer in Korean: neither French nor English names it."""
        sources.tmdb.get_movie.return_value = SimpleNamespace(original_language="ko", original_title="기생충")
        sources.videos = {"ko": [_video("ko")]}
        assert sources.candidates(title="Parasite", year=2019) == [_YT + "ko"]

    def test_a_vimeo_video_has_its_address(self, sources: _Sources) -> None:
        """TMDB names a few on Vimeo."""
        sources.videos = {"fr-FR": [_video("123", site="vimeo")]}
        assert sources.candidates()[0] == "https://vimeo.com/123"

    def test_a_season_has_its_own_list(self, sources: _Sources) -> None:
        """The season's videos, and its number in the search."""
        sources.videos = {"fr-FR": [_video("s2")]}
        assert sources.candidates(1399, "tv", title="Show", season_number=2) == [_YT + "s2"]
        assert sources.tmdb._fetch_videos_strict.call_args_list[0].args == ("/tv/1399/season/2/videos", "fr-FR")
        assert "2" in sources.search.search.call_args.args[0]


class TestAShowKnownElsewhere:
    """A show known by TVDB alone: TMDB was asked for the show « None »."""

    def test_its_tmdb_id_is_asked(self, sources: _Sources) -> None:
        """Its TVDB id finds the TMDB one."""
        sources.tmdb.find_ids_by_tvdb.return_value = {"tv": 1399}
        sources.videos = {"fr-FR": [_video("fr")]}
        assert sources.candidates(None, "tv", title="Show", tvdb_id="121361") == [_YT + "fr"]
        assert sources.registry.locked.call_args.args[1].id == "1399"

    @pytest.mark.parametrize("answer", [{}, ApiError(provider="tmdb", http_status=503)])
    def test_unknown_to_tmdb_it_goes_to_the_search(self, sources: _Sources, answer: Any) -> None:
        """TMDB is never asked for « None »."""
        sources.tmdb.find_ids_by_tvdb.side_effect = [answer]
        sources.search.search.return_value = [Upload("yt", "Fight Club 1999 trailer", 100)]
        assert sources.candidates(None, "tv", tvdb_id="121361") == [_YT + "yt"]
        sources.registry.locked.assert_not_called()


class TestSearch:
    """The YouTube search, behind TMDB."""

    def test_only_the_medium_s_uploads_are_kept(self, sources: _Sources) -> None:
        """The first answer was taken unread before."""
        sources.search.search.return_value = [
            Upload("other", "Fight Club 2: The Return - Trailer", 100),
            Upload("good", "FIGHT CLUB (1999) Bande annonce", 100),
        ]
        assert sources.candidates() == [_YT + "good"]

    def test_the_original_title_is_searched_when_the_first_gives_none(self, sources: _Sources) -> None:
        """« Un homme qui dort » is « The Man Who Sleeps » elsewhere."""
        sources.tmdb.get_movie.return_value = SimpleNamespace(original_language="fr", original_title="L'Original")
        found = [Upload("yt", "L'Original (1999) trailer", 100)]
        sources.search.search.side_effect = [[], found]
        assert sources.candidates() == [_YT + "yt"]
        assert [call.args[0] for call in sources.search.search.call_args_list] == ["Fight Club", "L'Original"]

    def test_it_stays_behind_when_the_settings_say_so(self, sources: _Sources) -> None:
        """``fallback_youtube_search`` off: it runs only when TMDB holds nothing."""
        sources.videos = {"fr-FR": [_video("fr")]}
        assert sources.candidates(search_after_providers=False) == [_YT + "fr"]
        sources.search.search.assert_not_called()
        sources.videos = {}
        sources.candidates(551, search_after_providers=False)
        sources.search.search.assert_called()

    def test_an_answer_is_kept(self, sources: _Sources) -> None:
        """Nothing is asked twice in a week, « nothing found » included."""
        assert sources.candidates() == sources.candidates() == []
        assert sources.tmdb.get_videos.call_count == 2  # one a language
        assert sources.search.search.call_count == 1


class TestNamesakes:
    """An upload without a year, for a title of two words."""

    def _bearers(self, sources: _Sources, *ids: str) -> None:
        """TMDB's films titled « Fight Club », by id; the search answers one trailer without a year."""
        sources.tmdb.search_movie.return_value = [
            SimpleNamespace(media_type="movie", provider_id=held, title="Fight club", original_title=None)
            for held in ids
        ] + [SimpleNamespace(media_type="movie", provider_id="9", title="Fight Club 2", original_title=None)]
        sources.tmdb.search_tv.return_value = []
        sources.search.search.return_value = [Upload("yt", "Bande annonce - Fight Club", 109)]

    def test_it_is_taken_when_the_medium_alone_bears_the_title(self, sources: _Sources) -> None:
        """TMDB holds no other: the title names it."""
        self._bearers(sources, "550")
        assert sources.candidates() == [_YT + "yt"]

    @pytest.mark.parametrize("ids", [("550", "551"), ("551",), ()])
    def test_it_is_left_when_another_bears_it(self, sources: _Sources, ids: tuple[str, ...]) -> None:
        """« Swan Song » is a dozen films."""
        self._bearers(sources, *ids)
        assert sources.candidates() == []

    def test_it_is_left_when_tmdb_cannot_say(self, sources: _Sources) -> None:
        """Unknown is not alone."""
        self._bearers(sources, "550")
        sources.tmdb.search_tv.side_effect = RuntimeError("down")
        assert sources.candidates() == []

    def test_tmdb_is_not_asked_when_the_upload_names_the_year(self, sources: _Sources) -> None:
        """The ordinary case costs no request."""
        sources.search.search.return_value = [Upload("yt", "Fight Club (1999) trailer", 109)]
        assert sources.candidates() == [_YT + "yt"]
        sources.tmdb.search_movie.assert_not_called()


class TestAnOutageIsNotNoTrailer:
    """What could not be read is said, never kept as « no trailer »."""

    @pytest.mark.parametrize("outage", [ApiError(provider="tmdb", http_status=503), requests.ConnectionError("down")])
    def test_tmdb_down_is_raised_after_the_rest(self, sources: _Sources, outage: Exception) -> None:
        """The other language and the search are still tried; then the outage is said, and asked again."""
        sources.videos = {"fr-FR": outage, "en-US": [_video("en")]}
        addresses = sources.finder.candidates(550, "movie", title="Fight Club", year=1999)
        assert next(addresses) == _YT + "en"
        with pytest.raises(type(outage)):
            next(addresses)
        sources.videos = {"fr-FR": [_video("fr")]}
        assert sources.candidates()[0] == _YT + "fr"

    def test_tmdb_not_asked_for_now_is_an_outage(self, sources: _Sources) -> None:
        """Its circuit open, the registry gives no provider: that was kept a week as « no video »."""
        sources.registry.locked.return_value = None
        with pytest.raises(ApiError):
            sources.candidates()

    @pytest.mark.parametrize(
        "failure", [requests.ConnectionError("down"), yt_dlp.utils.DownloadError("not a bot"), TypeError("drift")]
    )
    def test_a_failed_search_is_raised_and_asked_again(self, sources: _Sources, failure: Exception) -> None:
        """Whatever the search raises."""
        sources.search.search.side_effect = [failure, [Upload("yt", "Fight Club 1999 trailer", 100)]]
        with pytest.raises(type(failure)):
            sources.candidates()
        assert sources.candidates() == [_YT + "yt"]

    def test_an_open_breaker_is_raised(self, sources: _Sources) -> None:
        """YouTube's search not asked for now: the medium waits."""
        sources.search.guard.side_effect = CircuitOpenError("youtube", 30.0)
        with pytest.raises(CircuitOpenError):
            sources.candidates()

    def test_a_season_tmdb_does_not_know_goes_to_the_search(self, sources: _Sources) -> None:
        """A 404 is an answer."""
        sources.videos = dict.fromkeys(("fr-FR", "en-US"), ApiError(provider="tmdb", http_status=404))
        assert sources.candidates(1399, "tv", title="Show", season_number=2) == []

    def test_details_unread_lose_only_the_original(self, sources: _Sources) -> None:
        """The original language is a widening, not a need."""
        sources.tmdb.get_movie.side_effect = ApiError(provider="tmdb", http_status=503)
        sources.videos = {"fr-FR": [_video("fr")]}
        assert sources.candidates() == [_YT + "fr"]


def test_what_tmdb_lists_is_judged_and_what_the_search_answered_is_not_again(sources: _Sources) -> None:
    """TMDB lists a meme as the French teaser: refused once its title is read; the search has its own judge."""
    sources.videos = {"fr-FR": [_video("meme", "teaser")], "en-US": [_video("good")]}
    sources.search.search.return_value = [Upload("searched", "Fight Club (1999) - Trailer", 100)]
    assert sources.candidates() == [_YT + "meme", _YT + "good", _YT + "searched"]

    assert sources.finder.refusal(_YT + "meme", "Ha ha ha", 27) is not None
    assert sources.finder.refusal(_YT + "good", "Fight Club - Trailer", 150) is None
    assert sources.finder.refusal(_YT + "searched", "Ha ha ha", 27) is None


@pytest.mark.parametrize("title", ["War Witch (2012)", "Kapringen, a scene of war"])
def test_any_title_the_medium_is_known_by_is_enough(sources: _Sources, title: str) -> None:
    """The library's title is French; the video bears another. They are asked once, and only in doubt."""
    sources.videos = {"fr-FR": [_video("one")]}
    sources.tmdb.titles_of.return_value = ("War Witch", "Kapringen, a scene of war")
    sources.candidates(title="Rebelle")

    assert sources.finder.refusal(_YT + "one", "Rebelle - bande-annonce", 106) is None
    sources.tmdb.titles_of.assert_not_called()
    assert sources.finder.refusal(_YT + "one", title, 106) is None
    assert sources.finder.refusal(_YT + "one", "Ha ha ha", 106) is not None
    sources.tmdb.titles_of.assert_called_once_with("movie", 550)


def test_titles_unread_refuse_nothing(sources: _Sources) -> None:
    """TMDB does not answer: no refusal comes of it. It does not know the medium: that is an answer."""
    sources.videos = {"fr-FR": [_video("one")]}
    sources.candidates(title="Rebelle")
    sources.tmdb.titles_of.side_effect = ApiError(provider="tmdb", http_status=503)
    with pytest.raises(ApiError):
        sources.finder.refusal(_YT + "one", "War Witch (2012)", 106)
    sources.tmdb.titles_of.side_effect = ApiError(provider="tmdb", http_status=404)
    assert sources.finder.refusal(_YT + "one", "War Witch (2012)", 106) is not None


def _planet_earth(sources: _Sources, *known: tuple[str, str]) -> None:
    """« Planet Earth II », whose TMDB list holds a video; ``known`` are the shows TMDB's search answers."""
    sources.videos["fr-FR"] = [_video("one")]
    sources.tmdb.titles_of.return_value = ("Planet Earth II", "Planet Earth 2")
    sources.tmdb.search_movie.return_value = []
    sources.tmdb.search_tv.return_value = [
        SimpleNamespace(provider_id=number, title=title, original_title=title) for number, title in known
    ]
    sources.candidates(68595, "tv", title="Planète Terre II", year=2016)  # french-ok: the show's French title


def test_a_trailer_that_names_another_show_is_refused(sources: _Sources) -> None:
    """« Blue Planet II », listed by TMDB under « Planet Earth II », is the trailer of the other one."""
    _planet_earth(sources, ("74313", "Blue Planet II"))
    assert sources.finder.refusal(_YT + "one", "Blue Planet II Official Trailer 2 | BBC Earth", 177) is not None
    sources.tmdb.search_tv.assert_called_once_with("blue planet ii", max_pages=1)


@pytest.mark.parametrize(
    ("title", "known"),
    [
        ("Planet Earth II: Official Extended Trailer | BBC Earth", ()),
        ("Official Trailer | 2016", ()),
        ("Planete Earth II Trailer", ()),
        ("Plante Earth II Trailer", (("1", "Plants of the Earth"),)),
    ],
    ids=["in English", "names nothing", "misspelt", "near another"],
)
def test_a_trailer_that_names_no_other_show_passes(
    sources: _Sources, title: str, known: tuple[tuple[str, str], ...]
) -> None:
    """Another language's title, no title, or a misspelt one refuses nothing."""
    _planet_earth(sources, *known)
    assert sources.finder.refusal(_YT + "one", title, 177) is None


def test_a_show_that_could_not_be_looked_up_is_no_refusal(sources: _Sources) -> None:
    """An outage of TMDB is not an answer about the video."""
    _planet_earth(sources)
    sources.tmdb.search_tv.side_effect = ApiError(provider="tmdb", http_status=503)
    with pytest.raises(ApiError):
        sources.finder.refusal(_YT + "one", "Blue Planet II Official Trailer", 177)
