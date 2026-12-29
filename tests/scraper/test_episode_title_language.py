"""Episode titles are asked in the client's language; a filed episode never takes a fallback title.

TVDB's ``/series/{id}/episodes/default`` answers in the default language (usually English). The
season is now asked in the client's language, the untranslated names are filled from the default
list and marked ``title_fallback``, and an episode already filed under its own key keeps its name
(and its NFO title) rather than take such a title.
"""

from __future__ import annotations

import os
import tempfile
import unicodedata
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
import requests

from personalscraper.api._contracts import ApiError, CircuitOpenError
from personalscraper.api.metadata._base import EpisodeInfo
from personalscraper.api.metadata.tvdb import TVDBClient
from personalscraper.naming_patterns import NamingPatterns
from personalscraper.scraper.episode_manager import match_episode_files, rename_episodes

_FRENCH = "La Tour penchée"  # french-ok: an accented episode title the tests file and assert
_SECOND_FRENCH = "Second en français"  # french-ok: a translated episode title the test asserts
_PLOT_FRENCH = "Résumé"  # french-ok: a translated plot the test asserts
_PLACEHOLDER_FRENCH = "Épisode 5"  # french-ok: the provider's placeholder title the test asserts
_ACCENTED_PROBE = "é-probe"  # french-ok: an accented file name probing the filesystem's normalization
_ENGLISH = "The Leaning Tower"


@pytest.fixture()
def patterns() -> NamingPatterns:
    """Create a NamingPatterns instance."""
    return NamingPatterns()


def _tvdb_client(transport: MagicMock) -> TVDBClient:
    """A TVDBClient asking French (``fra``), its transport mocked, no bootstrap."""
    client = TVDBClient.__new__(TVDBClient)
    client._api_key = "fake"  # type: ignore[attr-defined]
    client._tvdb_lang = "fra"  # type: ignore[attr-defined]
    client._language = "fr-FR"  # type: ignore[attr-defined]
    client._transport = transport  # type: ignore[attr-defined]
    return client


def _page(*episodes: dict[str, Any]) -> dict[str, Any]:
    """One single page of a season's episode list."""
    return {"status": "success", "data": {"series": {}, "episodes": list(episodes)}, "links": {"next": None}}


def _episode(episode_id: int, number: int, name: str | None, season: int | None = 1) -> dict[str, Any]:
    """One TVDB episode, of season 1 unless told; ``season=None`` leaves ``seasonNumber`` out."""
    episode: dict[str, Any] = {"id": episode_id, "number": number, "name": name}
    if season is not None:
        episode["seasonNumber"] = season
    return episode


class TestTvdbWholeShow:
    """``get_every_episode`` reads every season in two lists, titled as one season is."""

    def test_every_season_comes_from_two_calls_and_carries_its_number(self) -> None:
        """No ``season`` parameter is sent; an episode placed in no season is given to none."""
        transport = MagicMock()
        placed = [_episode(11, 1, _FRENCH, season=1), _episode(21, 1, None, season=2)]
        transport.get.side_effect = [
            _page(*placed),
            _page(_episode(11, 1, _ENGLISH, season=1), _episode(21, 1, "Opener", season=2), {"id": 99, "number": 1}),
        ]

        episodes = _tvdb_client(transport).get_every_episode("81189", [1, 2])

        assert [call.kwargs["params"] for call in transport.get.call_args_list] == [{"page": 0}, {"page": 0}]
        assert [(one.season_number, one.episode_number, one.title) for one in episodes] == [
            (1, 1, _FRENCH),
            (2, 1, "Opener"),
        ]

    def test_a_list_too_long_to_read_at_once_is_refused_never_cut_short(self) -> None:
        """A list cut at the last page read would say a season whole that is not."""
        transport = MagicMock()
        page = _page(_episode(1, 1, "One", season=1))
        page["links"] = {"next": "page=1", "total_items": 30_001, "page_size": 500}
        transport.get.side_effect = lambda path, params: page

        with pytest.raises(ApiError):
            _tvdb_client(transport).get_every_episode(81189, [1])
        # Its first page says its length: no other is asked, of either list.
        assert [call.kwargs["params"] for call in transport.get.call_args_list] == [{"page": 0}, {"page": 0}]

    def test_every_page_of_a_long_show_is_read(self) -> None:
        """« One Piece » is three pages: the seasons past the first 500 episodes are listed too."""
        links = [{"next": "page=1", "total_items": 1242, "page_size": 500}] * 2 + [{"next": None}]
        transport = MagicMock()
        transport.get.side_effect = lambda path, params: {
            **_page(_episode(params["page"] + 1, 1, "Opener", season=params["page"] + 1)),
            "links": links[params["page"]],
        }

        episodes = _tvdb_client(transport).get_every_episode(81797, [1])

        assert [one.season_number for one in episodes] == [1, 2, 3]

    def test_a_daily_of_more_than_three_thousand_episodes_is_read_too(self) -> None:
        """Its list is long, not endless: refused, every season of it read « airing unknown »."""
        transport = MagicMock()
        transport.get.side_effect = lambda path, params: {
            **_page(_episode(params["page"] + 1, 1, "Opener", season=params["page"] + 1)),
            "links": {"next": "more" if params["page"] < 11 else None, "total_items": 5588, "page_size": 500},
        }

        episodes = _tvdb_client(transport).get_every_episode(71753, [1])

        assert [one.season_number for one in episodes] == list(range(1, 13))


class TestTvdbAsksTheClientLanguage:
    """``get_series_episodes`` asks the client's language and fills only what it lacks."""

    def test_titles_come_in_the_client_language_and_only_missing_ones_are_filled(self) -> None:
        """E1 translated is kept as is; E2 untranslated takes its default name, marked fallback."""
        transport = MagicMock()
        transport.get.side_effect = [
            _page(_episode(11, 1, _FRENCH), _episode(12, 2, None)),
            _page(_episode(11, 1, _ENGLISH), _episode(12, 2, "Second Wind")),
        ]

        season = _tvdb_client(transport).get_series_episodes(81189, 1)

        paths = [call.args[0] for call in transport.get.call_args_list]
        assert paths == ["/series/81189/episodes/default/fra", "/series/81189/episodes/default"]
        first, second = season.episodes
        assert (first.title, first.title_fallback) == (_FRENCH, False)
        assert (second.title, second.title_fallback) == ("Second Wind", True)

    def test_default_list_is_read_even_when_every_title_is_translated(self) -> None:
        """The default list is the reference of which episodes exist: it is read for a fully translated season too."""
        transport = MagicMock()
        transport.get.side_effect = [_page(_episode(11, 1, _FRENCH)), _page(_episode(11, 1, _ENGLISH))]

        season = _tvdb_client(transport).get_series_episodes(81189, 1)

        assert transport.get.call_count == 2
        assert [(ep.title, ep.title_fallback) for ep in season.episodes] == [(_FRENCH, False)]

    def test_language_that_does_not_answer_falls_back_to_the_default_list_all_marked(self) -> None:
        """The client's language failing, the default list is used, every title a fallback."""
        transport = MagicMock()
        transport.get.side_effect = [ApiError("tvdb", 404, message="not found"), _page(_episode(11, 1, _ENGLISH))]

        season = _tvdb_client(transport).get_series_episodes(81189, 1)

        assert [(ep.title, ep.title_fallback) for ep in season.episodes] == [(_ENGLISH, True)]


class TestTvdbKeepsOnlyTheAskedSeason:
    """A list answering more than the asked season hands that season only its own episodes."""

    def test_mixed_page_gives_season_two_its_own_titles_only(self) -> None:
        """Seasons 1, 2, the specials and an unplaced episode answered for season 2: only season 2 is kept.

        The fill and ``title_fallback`` count season 2 alone, on the translated list and on the
        default list used for the fill.
        """
        transport = MagicMock()
        translated = _page(
            _episode(11, 1, "Pilot in French", season=1),
            _episode(12, 2, None, season=1),
            _episode(21, 1, _FRENCH, season=2),
            _episode(22, 2, None, season=2),
            _episode(1, 1, None, season=0),
            _episode(99, 1, "Unplaced", season=None),
        )
        default = _page(
            _episode(11, 1, "First", season=1),
            _episode(12, 2, "Second", season=1),
            _episode(21, 1, _ENGLISH, season=2),
            _episode(22, 2, "Season Two Second", season=2),
            _episode(1, 1, "Special", season=0),
        )
        transport.get.side_effect = [translated, default]

        season = _tvdb_client(transport).get_series_episodes(81189, 2)

        assert [(ep.episode_number, ep.title, ep.title_fallback) for ep in season.episodes] == [
            (1, _FRENCH, False),
            (2, "Season Two Second", True),
        ]

    def test_whole_fallback_keeps_only_the_asked_season(self) -> None:
        """The language list failing, the default list used whole is filtered to the asked season too."""
        transport = MagicMock()
        transport.get.side_effect = [
            ApiError("tvdb", 404, message="not found"),
            _page(_episode(11, 1, "First", season=1), _episode(21, 1, _ENGLISH, season=2)),
        ]

        season = _tvdb_client(transport).get_series_episodes(81189, 2)

        assert [(ep.episode_number, ep.title, ep.title_fallback) for ep in season.episodes] == [(1, _ENGLISH, True)]

    def test_translated_list_with_no_episode_of_the_season_falls_back_to_the_default_list(self) -> None:
        """A translated list left empty by the season filter is a language unavailable, not an empty season.

        Unplaced episodes only (no ``seasonNumber``): the default list is read whole and every
        title is marked a fallback, exactly as when the translated list fails.
        """
        transport = MagicMock()
        transport.get.side_effect = [
            _page(_episode(21, 1, _FRENCH, season=None), _episode(22, 2, None, season=None)),
            _page(_episode(21, 1, _ENGLISH, season=2), _episode(22, 2, "Season Two Second", season=2)),
        ]

        season = _tvdb_client(transport).get_series_episodes(81189, 2)

        assert [(ep.episode_number, ep.title, ep.title_fallback) for ep in season.episodes] == [
            (1, _ENGLISH, True),
            (2, "Season Two Second", True),
        ]


class TestTvdbTranslatedCallFailure:
    """Ruling (2): any transport failure of the translated call is the language unavailable."""

    @pytest.mark.parametrize(
        "failure",
        [
            pytest.param(ApiError("tvdb", 503, message="server error"), id="api-error"),
            pytest.param(requests.Timeout("read timed out"), id="timeout"),
            pytest.param(requests.ConnectionError("connection reset"), id="connection-error"),
            pytest.param(CircuitOpenError("tvdb", 30.0), id="circuit-open"),
        ],
    )
    def test_translated_call_failure_takes_the_language_unavailable_path(self, failure: Exception) -> None:
        """The translated call failing, the default list is the season, every title marked a fallback."""
        transport = MagicMock()
        transport.get.side_effect = [failure, _page(_episode(11, 1, _ENGLISH), _episode(12, 2, "Second Wind"))]

        season = _tvdb_client(transport).get_series_episodes(81189, 1)

        assert [(ep.title, ep.title_fallback) for ep in season.episodes] == [(_ENGLISH, True), ("Second Wind", True)]

    @pytest.mark.parametrize(
        "translated",
        [
            pytest.param(_page(_episode(11, 1, None)), id="an-untranslated-title"),
            pytest.param(_page(_episode(11, 1, _FRENCH)), id="every-title-translated"),
        ],
    )
    def test_default_call_failure_fails_the_season(self, translated: dict[str, Any]) -> None:
        """The default list failing fails the season: no synthetic title is ever filed because a call failed."""
        transport = MagicMock()
        transport.get.side_effect = [translated, ApiError("tvdb", 503, message="server error")]

        with pytest.raises(ApiError):
            _tvdb_client(transport).get_series_episodes(81189, 1)


class TestTvdbLanguageUnavailableIsLogged:
    """The client's language unavailable is told once, whether it failed or answered nothing."""

    @pytest.mark.parametrize(
        ("answer", "unread"),
        [
            pytest.param(ApiError("tvdb", 503, message="server error"), True, id="server-error"),
            pytest.param(requests.Timeout("read timed out"), True, id="timeout"),
            pytest.param(CircuitOpenError("tvdb", 30.0), True, id="circuit-open"),
            pytest.param(ApiError("tvdb", 404, message="not found"), False, id="no-such-list"),
            pytest.param(_page(), False, id="empty"),
        ],
    )
    def test_a_failure_is_not_an_empty_answer(self, answer: object, unread: bool) -> None:
        """A list that did not answer leaves its titles owed; one that has none leaves nothing to ask again."""
        transport = MagicMock()
        transport.get.side_effect = [answer, _page(_episode(11, 1, _ENGLISH))]

        [episode] = _tvdb_client(transport).get_series_episodes(81189, 1).episodes

        assert (episode.title, episode.title_fallback, episode.title_unread) == (_ENGLISH, True, unread)

    @pytest.mark.parametrize(
        ("translated", "error"),
        [
            pytest.param(requests.Timeout("read timed out"), "read timed out", id="failed"),
            pytest.param(_page(_episode(21, 1, _FRENCH, season=None)), "empty", id="answered-nothing"),
        ],
    )
    def test_language_unavailable_is_logged(self, logged_events: Any, translated: object, error: str) -> None:
        """``tvdb_episodes_language_unavailable`` names the language and why."""
        transport = MagicMock()
        transport.get.side_effect = [translated, _page(_episode(11, 1, _ENGLISH))]

        with logged_events() as events:
            _tvdb_client(transport).get_series_episodes(81189, 1)

        told = [e for e in events if e["event"] == "tvdb_episodes_language_unavailable"]
        assert [(e["language"], e["error"]) for e in told] == [("fra", error)]

    def test_translated_season_is_not_logged(self, logged_events: Any) -> None:
        """A translated list that answers the season tells nothing."""
        transport = MagicMock()
        transport.get.side_effect = [_page(_episode(11, 1, _FRENCH)), _page(_episode(11, 1, _ENGLISH))]

        with logged_events() as events:
            _tvdb_client(transport).get_series_episodes(81189, 1)

        assert [e for e in events if e["event"] == "tvdb_episodes_language_unavailable"] == []


class TestTvdbDefaultListIsTheReference:
    """Ruling (3): the season holds exactly the default list's episodes; the translated list names them."""

    def test_episode_absent_from_the_translated_list_keeps_its_default_title(self) -> None:
        """E2, missing from the translated list, is kept with its default title, marked a fallback."""
        transport = MagicMock()
        transport.get.side_effect = [
            _page(_episode(11, 1, _FRENCH)),
            _page(_episode(11, 1, _ENGLISH), _episode(12, 2, "Second Wind")),
        ]

        season = _tvdb_client(transport).get_series_episodes(81189, 1)

        assert [(ep.episode_number, ep.title, ep.title_fallback) for ep in season.episodes] == [
            (1, _FRENCH, False),
            (2, "Second Wind", True),
        ]

    def test_episode_only_in_the_translated_list_is_not_added(self) -> None:
        """An episode the default list does not hold is no episode of the season."""
        transport = MagicMock()
        transport.get.side_effect = [
            _page(_episode(11, 1, _FRENCH), _episode(13, 3, "Hors liste")),
            _page(_episode(11, 1, _ENGLISH)),
        ]

        season = _tvdb_client(transport).get_series_episodes(81189, 1)

        assert [(ep.episode_number, ep.title) for ep in season.episodes] == [(1, _FRENCH)]

    def test_names_are_matched_by_episode_id(self) -> None:
        """The translated name goes to the default episode of the same id, whatever the order of the lists."""
        transport = MagicMock()
        transport.get.side_effect = [
            _page(_episode(12, 2, _SECOND_FRENCH), _episode(11, 1, _FRENCH)),
            _page(_episode(11, 1, _ENGLISH), _episode(12, 2, "Second Wind")),
        ]

        season = _tvdb_client(transport).get_series_episodes(81189, 1)

        assert [(ep.episode_number, ep.title) for ep in season.episodes] == [
            (1, _FRENCH),
            (2, _SECOND_FRENCH),
        ]

    def test_a_translated_episode_of_the_same_number_and_another_id_names_nothing(self) -> None:
        """The number is no key: a translated episode numbered 1 under another id leaves E1 its default title."""
        transport = MagicMock()
        transport.get.side_effect = [
            _page(_episode(99, 1, _FRENCH)),
            _page(_episode(11, 1, _ENGLISH)),
        ]

        season = _tvdb_client(transport).get_series_episodes(81189, 1)

        assert [(ep.episode_number, ep.title, ep.title_fallback) for ep in season.episodes] == [(1, _ENGLISH, True)]

    def test_a_renumbered_translated_list_names_each_episode_by_its_id(self) -> None:
        """The translated list numbers the two episodes the other way round: each name follows its id."""
        transport = MagicMock()
        transport.get.side_effect = [
            _page(_episode(11, 2, _FRENCH), _episode(12, 1, _SECOND_FRENCH)),
            _page(_episode(11, 1, _ENGLISH), _episode(12, 2, "Second Wind")),
        ]

        season = _tvdb_client(transport).get_series_episodes(81189, 1)

        assert [(ep.episode_number, ep.title) for ep in season.episodes] == [
            (1, _FRENCH),
            (2, _SECOND_FRENCH),
        ]

    def test_a_named_translation_brings_its_overview_and_only_then(self) -> None:
        """E1's translated plot replaces the default one; E2 has no translated name and keeps its default plot.

        E3 is named in the client's language with no translated plot: it keeps its default plot
        rather than none.
        """
        transport = MagicMock()
        transport.get.side_effect = [
            _page(
                {**_episode(11, 1, _FRENCH), "overview": _PLOT_FRENCH},
                {**_episode(12, 2, None), "overview": "Ignored"},
                {**_episode(13, 3, _SECOND_FRENCH), "overview": None},
            ),
            _page(
                {**_episode(11, 1, _ENGLISH), "overview": "Plot one"},
                {**_episode(12, 2, "Second Wind"), "overview": "Plot two"},
                {**_episode(13, 3, "Third"), "overview": "Plot three"},
            ),
        ]

        season = _tvdb_client(transport).get_series_episodes(81189, 1)

        assert [ep.overview for ep in season.episodes] == [_PLOT_FRENCH, "Plot two", "Plot three"]

    def test_episodes_with_no_id_are_never_named_from_the_translated_list(self) -> None:
        """With no id to match by, each episode keeps its own default name, marked a fallback."""
        transport = MagicMock()
        no_id = [{"number": n, "name": name, "seasonNumber": 1} for n, name in ((1, _FRENCH), (2, "Le second"))]
        transport.get.side_effect = [
            _page(*no_id),
            _page(
                {"number": 1, "name": _ENGLISH, "seasonNumber": 1},
                {"number": 2, "name": "Second Wind", "seasonNumber": 1},
            ),
        ]

        season = _tvdb_client(transport).get_series_episodes(81189, 1)

        assert [(ep.title, ep.title_fallback) for ep in season.episodes] == [(_ENGLISH, True), ("Second Wind", True)]

    def test_the_translated_list_is_read_once_for_every_season_of_a_pass(self) -> None:
        """It answers the whole show whatever the season asked: three seasons read its two pages once."""
        translated = [_episode(n * 10, 1, f"Titre {n}", season=n) for n in (1, 2, 3)]
        transport = MagicMock()

        def answer(path: str, params: dict[str, Any]) -> dict[str, Any]:
            if path.endswith("/fra"):
                page = _page(*(translated[:2] if params["page"] == 0 else translated[2:]))
                page["links"] = {"next": "page=1" if params["page"] == 0 else None}
                return page
            return _page(_episode(params["season"] * 10, 1, _ENGLISH, season=params["season"]))

        transport.get.side_effect = answer
        client = _tvdb_client(transport)

        titles = [client.get_series_episodes(81797, season).episodes[0].title for season in (1, 2, 3)]

        assert titles == ["Titre 1", "Titre 2", "Titre 3"]
        paths = [call.args[0] for call in transport.get.call_args_list]
        assert paths.count("/series/81797/episodes/default/fra") == 2

    def test_a_translated_list_is_read_again_once_its_pass_is_over(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A title corrected at the provider reaches the next pass."""
        now = [1000.0]
        monkeypatch.setattr("personalscraper.api.metadata._tvdb_translated.time.monotonic", lambda: now[0])
        transport = MagicMock()
        transport.get.side_effect = [
            _page(_episode(11, 1, _FRENCH)),
            _page(_episode(11, 1, _ENGLISH)),
            _page(_episode(11, 1, _SECOND_FRENCH)),
            _page(_episode(11, 1, _ENGLISH)),
        ]
        client = _tvdb_client(transport)

        first = client.get_series_episodes(81189, 1).episodes[0].title
        now[0] += 601.0
        second = client.get_series_episodes(81189, 1).episodes[0].title

        assert (first, second) == (_FRENCH, _SECOND_FRENCH)

    def test_every_page_of_both_lists_is_read_for_the_asked_season(self) -> None:
        """Two pages of each list: the default one is asked for the season, and every episode is named and kept."""
        transport = MagicMock()

        def two_pages(first: dict[str, Any], second: dict[str, Any]) -> list[dict[str, Any]]:
            """Chain two single pages into a two-page list."""
            first["links"] = {"next": "page=1"}
            return [first, second]

        transport.get.side_effect = [
            *two_pages(_page(_episode(11, 1, _FRENCH)), _page(_episode(12, 2, "Le second"))),
            *two_pages(_page(_episode(11, 1, _ENGLISH)), _page(_episode(12, 2, "Second Wind"))),
        ]

        season = _tvdb_client(transport).get_series_episodes(81189, 1)

        calls = [(call.args[0], call.kwargs.get("params")) for call in transport.get.call_args_list]
        assert calls == [
            ("/series/81189/episodes/default/fra", {"page": 0}),
            ("/series/81189/episodes/default/fra", {"page": 1}),
            ("/series/81189/episodes/default", {"season": 1, "page": 0}),
            ("/series/81189/episodes/default", {"season": 1, "page": 1}),
        ]
        assert [(ep.episode_number, ep.title, ep.title_fallback) for ep in season.episodes] == [
            (1, _FRENCH, False),
            (2, "Le second", False),
        ]


class TestTmdbPlaceholderIsAFallback:
    """TMDB's « Épisode N » placeholder is a title in no one's language."""

    @pytest.mark.parametrize(
        ("name", "number", "fallback"),
        [
            pytest.param(_PLACEHOLDER_FRENCH, 5, True, id="french-placeholder"),
            pytest.param("Episode 05", 5, True, id="english-placeholder"),
            pytest.param("", 5, True, id="empty"),
            pytest.param(_PLACEHOLDER_FRENCH, 6, False, id="another-episode-number-is-a-title"),
            pytest.param(_FRENCH, 5, False, id="real-title"),
        ],
    )
    def test_placeholder(self, name: str, number: int, fallback: bool) -> None:
        """Only an empty name or the placeholder of this very episode is a fallback."""
        from personalscraper.api.metadata._tmdb_parsers import parse_episode

        assert parse_episode({"episode_number": number, "name": name}).title_fallback is fallback


class TestTheFlagTravels:
    """The flag reaches the match dict through both payload builders."""

    @pytest.mark.parametrize("fallback", [True, False])
    def test_payloads_and_match_carry_the_flag(self, tmp_path: Path, fallback: bool) -> None:
        """Scrape payload, repair payload and ``match_episode_files`` all carry ``title_fallback``."""
        from personalscraper.scraper.existing_validator_repair import _repair_episode_payload
        from personalscraper.scraper.tv_service_episodes import _episode_payload

        episode = EpisodeInfo(episode_number=3, title=_ENGLISH, season_number=1, title_fallback=fallback)
        assert _episode_payload(episode, "Episode")["title_fallback"] is fallback
        assert _repair_episode_payload(episode)["title_fallback"] is fallback
        video = tmp_path / "Show.S01E03.mkv"
        matched = match_episode_files([video], {(1, 3): _episode_payload(episode, "Episode")})
        assert matched[video]["title_fallback"] is fallback


def _filed_episode(show: Path) -> tuple[Path, list[Path]]:
    """An episode filed in French under S01E03, with its NFO, thumb and subtitle."""
    season = show / "Saison 01"
    season.mkdir(parents=True)
    video = season / f"S01E03 - {_FRENCH}.mkv"
    video.write_bytes(b"\x00" * 100)
    siblings = [
        season / f"S01E03 - {_FRENCH}.nfo",
        season / f"S01E03 - {_FRENCH}-thumb.jpg",
        season / f"S01E03 - {_FRENCH}.fr.srt",
    ]
    for sibling in siblings:
        sibling.write_text(sibling.name)
    return video, siblings


def _state(folder: Path) -> dict[str, tuple[int, int]]:
    """Every file under *folder*: relative name → (size, mtime in ns)."""
    return {
        str(path.relative_to(folder)): (path.stat().st_size, path.stat().st_mtime_ns)
        for path in sorted(folder.rglob("*"))
        if path.is_file()
    }


class TestFiledEpisodeKeepsItsName:
    """Condition (1): a filed episode is renamed only to a client-language title."""

    @pytest.mark.parametrize("flag", ["title_fallback", "fallback"])
    def test_filed_episode_is_not_renamed_to_a_fallback_title(
        self, tmp_path: Path, patterns: NamingPatterns, flag: str
    ) -> None:
        """No rename, no sibling deleted or moved; the match now holds the filed title."""
        video, _ = _filed_episode(tmp_path)
        before = _state(tmp_path)
        info: dict[str, Any] = {"season": 1, "episode": 3, "api_title": _ENGLISH, flag: True}

        count = rename_episodes({video: info}, tmp_path, patterns)

        assert _state(tmp_path) == before
        assert count == 1
        assert info["api_title"] == _FRENCH

    def test_filed_episode_takes_a_client_language_title(self, tmp_path: Path, patterns: NamingPatterns) -> None:
        """A title in the client's language still renames a filed episode, as before."""
        video, _ = _filed_episode(tmp_path)
        info: dict[str, Any] = {"season": 1, "episode": 3, "api_title": "La Tour droite", "title_fallback": False}

        rename_episodes({video: info}, tmp_path, patterns)

        assert (tmp_path / "Saison 01" / "S01E03 - La Tour droite.mkv").exists()
        assert not video.exists()

    def test_loose_episode_takes_a_fallback_title(self, tmp_path: Path, patterns: NamingPatterns) -> None:
        """A file not yet filed (raw release name at the show root) is named, fallback title or not."""
        video = tmp_path / "Show.S01E03.1080p.mkv"
        video.write_bytes(b"\x00" * 100)
        info: dict[str, Any] = {"season": 1, "episode": 3, "api_title": _ENGLISH, "title_fallback": True}

        rename_episodes({video: info}, tmp_path, patterns)

        assert (tmp_path / "Saison 01" / f"S01E03 - {_ENGLISH}.mkv").exists()

    def test_episode_filed_under_another_key_is_not_protected(self, tmp_path: Path, patterns: NamingPatterns) -> None:
        """Only the exact key protects: a file named S01E04 matched to S01E03 is no filed S01E03."""
        season = tmp_path / "Saison 01"
        season.mkdir()
        video = season / f"S01E04 - {_FRENCH}.mkv"
        video.write_bytes(b"\x00" * 100)
        info: dict[str, Any] = {"season": 1, "episode": 3, "api_title": _ENGLISH, "title_fallback": True}

        rename_episodes({video: info}, tmp_path, patterns)

        assert (season / f"S01E03 - {_ENGLISH}.mkv").exists()


class TestFiledPlaceholderIsReplaced:
    """Ruling (1): a filed synthetic « Episode N » is no real title; any real title replaces it."""

    @pytest.mark.parametrize("placeholder", ["Episode 5", _PLACEHOLDER_FRENCH, "Episode 05"])
    def test_filed_placeholder_takes_a_fallback_language_title(
        self, tmp_path: Path, patterns: NamingPatterns, placeholder: str
    ) -> None:
        """S01E05 filed as « Episode 5 » takes TVDB's English title, though it is a fallback."""
        season = tmp_path / "Saison 01"
        season.mkdir()
        video = season / f"S01E05 - {placeholder}.mkv"
        video.write_bytes(b"\x00" * 100)
        info: dict[str, Any] = {"season": 1, "episode": 5, "api_title": "The Real Title", "title_fallback": True}

        rename_episodes({video: info}, tmp_path, patterns)

        assert sorted(os.listdir(season)) == ["S01E05 - The Real Title.mkv"]

    def test_filed_placeholder_of_another_number_is_a_real_title(
        self, tmp_path: Path, patterns: NamingPatterns
    ) -> None:
        """« Episode 6 » filed under S01E05 names no placeholder of that episode: it is kept."""
        season = tmp_path / "Saison 01"
        season.mkdir()
        video = season / "S01E05 - Episode 6.mkv"
        video.write_bytes(b"\x00" * 100)
        info: dict[str, Any] = {"season": 1, "episode": 5, "api_title": "The Real Title", "title_fallback": True}

        rename_episodes({video: info}, tmp_path, patterns)

        assert sorted(os.listdir(season)) == ["S01E05 - Episode 6.mkv"]


class TestFiledGuardExclusions:
    """The filed-episode guard protects one episode filed in its own season folder, nothing else."""

    def _filed(self, folder: Path) -> Path:
        """A file named ``S01E03 - <French title>`` in *folder*."""
        folder.mkdir(parents=True)
        video = folder / f"S01E03 - {_FRENCH}.mkv"
        video.write_bytes(b"\x00" * 100)
        return video

    def test_season_pack_is_not_protected(self, tmp_path: Path, patterns: NamingPatterns) -> None:
        """A season pack (here a season of one episode) is named by the provider, fallback title or not."""
        video = self._filed(tmp_path / "Saison 01")
        info: dict[str, Any] = {
            "season": 1,
            "episode": 3,
            "episode_end": 3,
            "is_season_pack": True,
            "api_title": _ENGLISH,
            "title_fallback": True,
        }

        rename_episodes({video: info}, tmp_path, patterns)

        assert sorted(os.listdir(tmp_path / "Saison 01")) == [f"S01E03 - {_ENGLISH}.mkv"]

    def test_multi_episode_file_is_not_protected(self, tmp_path: Path, patterns: NamingPatterns) -> None:
        """A file matched to S01E03-E04 is no filed S01E03: it takes its range name."""
        video = self._filed(tmp_path / "Saison 01")
        info: dict[str, Any] = {
            "season": 1,
            "episode": 3,
            "episode_end": 4,
            "api_title": _ENGLISH,
            "title_fallback": True,
        }

        rename_episodes({video: info}, tmp_path, patterns)

        assert sorted(os.listdir(tmp_path / "Saison 01")) == [f"S01E03-E04 - {_ENGLISH}.mkv"]

    def test_file_in_another_season_folder_is_not_protected(self, tmp_path: Path, patterns: NamingPatterns) -> None:
        """S01E03 lying in « Saison 02 » is not filed: it moves to « Saison 01 »."""
        video = self._filed(tmp_path / "Saison 02")
        info: dict[str, Any] = {"season": 1, "episode": 3, "api_title": _ENGLISH, "title_fallback": True}

        rename_episodes({video: info}, tmp_path, patterns)

        assert os.listdir(tmp_path / "Saison 02") == []
        assert os.listdir(tmp_path / "Saison 01") == [f"S01E03 - {_ENGLISH}.mkv"]


class TestSameNameIsNotRenamed:
    """Condition (2), as ruled (B): a name equal after NFC and casefold is no new title."""

    def test_case_only_difference_is_not_renamed(self, tmp_path: Path, patterns: NamingPatterns) -> None:
        """« la tour penchée » against « La Tour penchée »: nothing on disk moves."""
        season = tmp_path / "Saison 01"
        season.mkdir()
        video = season / f"S01E03 - {_FRENCH.lower()}.mkv"
        video.write_bytes(b"\x00" * 100)
        (season / f"S01E03 - {_FRENCH.lower()}.nfo").write_text("nfo")
        before = _state(tmp_path)
        names_before = sorted(os.listdir(season))

        count = rename_episodes({video: {"season": 1, "episode": 3, "api_title": _FRENCH}}, tmp_path, patterns)

        assert count == 1
        assert _state(tmp_path) == before
        assert sorted(os.listdir(season)) == names_before  # the spelling on disk too

    def test_nfd_name_whose_sidecars_share_its_stem_is_not_renamed(
        self, tmp_path: Path, patterns: NamingPatterns
    ) -> None:
        """An NFD video whose NFO carries the same NFD stem is already named: nothing moves."""
        season = tmp_path / "Saison 01"
        season.mkdir()
        video = season / unicodedata.normalize("NFD", f"S01E03 - {_FRENCH}.mkv")
        video.write_bytes(b"\x00" * 100)
        (season / unicodedata.normalize("NFD", f"S01E03 - {_FRENCH}.nfo")).write_text("nfo")
        names_before = sorted(os.listdir(season))
        before = _state(tmp_path)

        with patch.object(Path, "rename") as rename:
            count = rename_episodes({video: {"season": 1, "episode": 3, "api_title": _FRENCH}}, tmp_path, patterns)

        rename.assert_not_called()
        assert count == 1
        assert sorted(os.listdir(season)) == names_before
        assert _state(tmp_path) == before

    def test_nfd_name_whose_sidecar_is_nfc_is_renamed_onto_itself(
        self, tmp_path: Path, patterns: NamingPatterns
    ) -> None:
        """The existing repair stays: the NFD video is renamed to its NFC spelling.

        On a normalization-insensitive filesystem that is the same file; its NFC NFO is kept and
        nothing is deleted.
        """
        season = tmp_path / "Saison 01"
        season.mkdir()
        video = season / unicodedata.normalize("NFD", f"S01E03 - {_FRENCH}.mkv")
        video.write_bytes(b"\x00" * 100)
        nfo = season / unicodedata.normalize("NFC", f"S01E03 - {_FRENCH}.nfo")
        nfo.write_text("nfo")
        deleted: list[Path] = []

        with patch.object(Path, "rename", autospec=True) as rename:
            rename_episodes(
                {video: {"season": 1, "episode": 3, "api_title": _FRENCH}},
                tmp_path,
                patterns,
                remove_sibling=lambda sibling: deleted.append(sibling) is None,
            )

        assert [call.args for call in rename.call_args_list][0] == (
            video,
            season / unicodedata.normalize("NFC", f"S01E03 - {_FRENCH}.mkv"),
        )
        assert deleted == []
        assert nfo.read_text() == "nfo"

    def test_nfd_rename_onto_another_existing_file_is_refused(self, tmp_path: Path, patterns: NamingPatterns) -> None:
        """When the NFC destination exists and is NOT the same file, the rename is refused."""
        season = tmp_path / "Saison 01"
        season.mkdir()
        video = season / unicodedata.normalize("NFD", f"S01E03 - {_FRENCH}.mkv")
        video.write_bytes(b"\x00" * 100)
        (season / unicodedata.normalize("NFC", f"S01E03 - {_FRENCH}.nfo")).write_text("nfo")
        skipped: list[tuple[Path, Path]] = []

        with (
            patch("personalscraper.scraper.episode_manager._destination_taken", return_value=True),
            patch.object(Path, "rename") as rename,
        ):
            rename_episodes(
                {video: {"season": 1, "episode": 3, "api_title": _FRENCH}}, tmp_path, patterns, skipped=skipped
            )

        rename.assert_not_called()
        assert len(skipped) == 1


def _normalization_insensitive(directory: Path) -> bool:
    """Whether *directory*'s filesystem treats NFC and NFD spellings as one name (APFS does)."""
    with tempfile.TemporaryDirectory(dir=directory) as private:
        probe = Path(private) / unicodedata.normalize("NFD", _ACCENTED_PROBE)
        probe.write_text("probe")
        return (Path(private) / unicodedata.normalize("NFC", _ACCENTED_PROBE)).exists()


@pytest.mark.skipif(
    not _normalization_insensitive(Path(tempfile.gettempdir())),
    reason="needs a normalization-insensitive filesystem (APFS), where NFD and NFC name one file",
)
def test_nfd_rename_onto_itself_is_the_same_file(tmp_path: Path, patterns: NamingPatterns) -> None:
    """On APFS the NFD video and its NFC destination are one file (samefile): renamed onto itself."""
    season = tmp_path / "Saison 01"
    season.mkdir()
    video = season / unicodedata.normalize("NFD", f"S01E03 - {_FRENCH}.mkv")
    video.write_bytes(b"\x00" * 100)
    nfo = season / unicodedata.normalize("NFC", f"S01E03 - {_FRENCH}.nfo")
    nfo.write_text("nfo")
    dest = season / unicodedata.normalize("NFC", f"S01E03 - {_FRENCH}.mkv")
    assert dest.samefile(video)

    rename_episodes({video: {"season": 1, "episode": 3, "api_title": _FRENCH}}, tmp_path, patterns)

    assert dest.read_bytes() == b"\x00" * 100
    assert nfo.read_text() == "nfo"
    assert len(os.listdir(season)) == 2


class TestFiledTitleKeepsItsNfo:
    """Condition (3): the kept file's NFO title is not replaced by a fallback title."""

    def test_rescrape_episode_nfo_of_a_filed_episode_keeps_its_title(self, tmp_path: Path) -> None:
        """The rescrape's NFO repair names a filed episode by its filed title, not the fallback one."""
        from personalscraper.maintenance.rescraper import _rescrape_episode_nfos

        video, siblings = _filed_episode(tmp_path)
        siblings[0].unlink()  # the NFO is due
        nfo_gen = MagicMock()
        catalogue = {(1, 3): {"title": _ENGLISH, "still_path": "", "title_fallback": True}}

        with (
            patch("personalscraper.maintenance.rescraper._fetch_episodes", return_value=catalogue),
            patch("personalscraper.scraper.mediainfo.extract_stream_info", return_value=None),
        ):
            _rescrape_episode_nfos(
                [video],
                tmp_path,
                {"name": "Brask Harbor", "seasons": [{"season_number": 1}]},
                "tvdb",
                451177,
                MagicMock(),
                nfo_gen,
                dry_run=False,
                actions=[],
                errors=[],
            )

        episode_data = nfo_gen.generate_episode_nfo.call_args.args[0]
        assert episode_data["name"] == _FRENCH

    def test_scrape_nfo_after_the_guard_is_written_at_the_filed_name(
        self, tmp_path: Path, patterns: NamingPatterns
    ) -> None:
        """After the guard, the scrape's NFO step builds the filed stem and title, not the fallback."""
        from personalscraper.scraper.tv_service_nfo import TvServiceNfoMixin

        video, siblings = _filed_episode(tmp_path)
        siblings[0].unlink()  # the NFO is due
        info: dict[str, Any] = {"season": 1, "episode": 3, "api_title": _ENGLISH, "title_fallback": True}
        rename_episodes({video: info}, tmp_path, patterns)

        service = TvServiceNfoMixin.__new__(TvServiceNfoMixin)
        service.patterns = patterns  # type: ignore[attr-defined]
        service.dry_run = False  # type: ignore[attr-defined]
        service._nfo = MagicMock()  # type: ignore[attr-defined]
        service._nfo.generate_episode_nfo.return_value = "<episodedetails/>"
        service._artwork = MagicMock()  # type: ignore[attr-defined]
        with patch("personalscraper.scraper.scraper.extract_stream_info", return_value=None):
            service._generate_episode_nfos({video: info}, tmp_path, {"name": "Brask Harbor"})

        episode_data = service._nfo.generate_episode_nfo.call_args.args[0]
        assert episode_data["name"] == _FRENCH
        written = service._nfo.write_nfo.call_args.args[1]
        assert Path(written).name == f"S01E03 - {_FRENCH}.nfo"
