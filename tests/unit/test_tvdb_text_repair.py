"""The TVDB client repairs the provider's double-encoded texts, once, where every text leaves it.

``TVDBClient._get`` runs ``repair_mojibake_tree`` over each unwrapped answer and logs one line per answer
that repaired something; a show's or an episode's TITLE that still holds the marks afterwards is never
filed (a translated one is set aside, a default one makes ``get_series`` / ``get_movie`` refuse); an
overview that still holds them is kept as served and counted. Each test names the mutant that makes it fall.
The fixture is a season shaped like a recorded answer: every name and every overview is invented, and only the
faulty byte sequences of the record are kept, inside invented words, at the same places.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from personalscraper.api.metadata.tvdb import ProviderTitleUnreadableError, TVDBClient
from personalscraper.core._contracts import ApiError
from personalscraper.text_utils import has_mojibake_marks
from tests.conftest import LoggedEvents

_FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "tvdb_season_fr_double_encoded.json"
_SAMPLES = Path("docs/reference/_samples/tvdb")

# What the fixture's names come to once repaired (the eight that were corrupted), by episode number.
_REPAIRED_NAMES = {
    8: "Le phare au bout des gr\u00e8ves",
    10: "Le sable au bord des rivi\u00e8res",
    14: "Cap \u00e0 l'ouest",
    15: "R\u00e9cifs \u00e0 franchir",
    17: "M\u00e9ditation",
    18: "Hu\u00eetres",
    21: "La for\u00eat des fr\u00e8res",
    22: "Rendez-vous au quai d\u00e9sir\u00e9",
}


def _twice(text: str) -> str:
    """The fault itself: the UTF-8 bytes of *text* read as cp1252."""
    return text.encode("utf-8").decode("cp1252")


# A name that holds the marks AND clean accents: the whole string cannot round-trip, so it stays marked.
_MARKED = _twice("R\u00e9cifs") + " \u00e0 abattre"


def _client(transport: MagicMock) -> TVDBClient:
    """A TVDBClient asking French, its transport mocked, no bootstrap."""
    client = TVDBClient.__new__(TVDBClient)
    client._api_key = "fake"  # type: ignore[attr-defined]
    client._tvdb_lang = "fra"  # type: ignore[attr-defined]
    client._language = "fr-FR"  # type: ignore[attr-defined]
    client._transport = transport  # type: ignore[attr-defined]
    return client


def _answer(data: Any) -> dict[str, Any]:
    """A TVDB envelope around *data*."""
    return {"status": "success", "data": data}


def _fixture_page() -> dict[str, Any]:
    """The fixture's season, as the translated list answers it."""
    return json.loads(_FIXTURE.read_text(encoding="utf-8"))


def _default_page(fixture: dict[str, Any]) -> dict[str, Any]:
    """The same season in the default language: every episode named by its number, no overview."""
    episodes = [
        {"id": e["id"], "number": e["number"], "seasonNumber": 4, "name": f"Default {e['number']}"}
        for e in fixture["data"]["episodes"]
    ]
    return _answer({"episodes": episodes, "links": {"next": None}})


def _events(events: list[dict[str, Any]], name: str) -> list[dict[str, Any]]:
    """The logged events called *name*."""
    return [event for event in events if event["event"] == name]


class TestOneRepairWhereTheTextsLeave:
    """``_get`` repairs every answer's texts and says so once."""

    def test_the_recorded_season_comes_out_clean(self, logged_events: LoggedEvents) -> None:
        """Eight names repaired whole, ten overviews by segment, two whole; none left; one info line.

        # mutant: no repair in ``_get``; the segment path unreachable; the line logged per text instead of per answer.
        """
        fixture = _fixture_page()
        transport = MagicMock()
        transport.get.side_effect = [fixture, _default_page(fixture)]

        with logged_events() as events:
            season = _client(transport).get_series_episodes(4242, 4)

        titles = {ep.episode_number: ep.title for ep in season.episodes}
        for number, clean in _REPAIRED_NAMES.items():
            assert titles[number] == clean
        assert all(not has_mojibake_marks(ep.title) for ep in season.episodes)
        assert all(not has_mojibake_marks(ep.overview) for ep in season.episodes)
        assert not any(ep.title_fallback for ep in season.episodes)
        repaired = _events(events, "tvdb_text_repaired")
        assert len(repaired) == 1
        assert repaired[0]["series_id"] == 4242
        assert repaired[0]["path"] == "/series/4242/episodes/default/fra"
        # 8 names + 2 overviews by the whole-string rule, 10 overviews by segment, none left.
        assert (repaired[0]["repaired_whole"], repaired[0]["repaired_segment"], repaired[0]["left_marked"]) == (
            10,
            10,
            0,
        )
        assert repaired[0]["log_level"] == "info"
        assert not _events(events, "tvdb_text_marks_left")

    def test_a_clean_answer_logs_nothing(self, logged_events: LoggedEvents) -> None:
        """No repair, no line. # mutant: the line logged on every answer."""
        transport = MagicMock()
        transport.get.return_value = _answer({"episodes": [], "links": {"next": None}})
        with logged_events() as events:
            _client(transport)._get("/series/1/episodes/default", params={"season": 1})
        assert not _events(events, "tvdb_text_repaired") and not _events(events, "tvdb_text_marks_left")

    def test_an_answer_that_repairs_nothing_but_keeps_marks_warns(self, logged_events: LoggedEvents) -> None:
        """Marks left and nothing repaired: a warning with the figures, not the info line.

        # mutant: the warning dropped, or the info line logged for it.
        """
        transport = MagicMock()
        transport.get.return_value = _answer({"name": _MARKED})
        with logged_events() as events:
            data = _client(transport)._get("/series/77/extended")
        assert data["name"] == _MARKED
        warned = _events(events, "tvdb_text_marks_left")
        assert len(warned) == 1 and warned[0]["log_level"] == "warning"
        assert (warned[0]["repaired_whole"], warned[0]["repaired_segment"], warned[0]["left_marked"]) == (0, 0, 1)
        assert warned[0]["series_id"] == 77
        assert not _events(events, "tvdb_text_repaired")

    def test_the_info_line_also_counts_what_was_left(self, logged_events: LoggedEvents) -> None:
        """One text repaired, one left: both figures are on the one line. # mutant: ``left_marked`` not reported."""
        transport = MagicMock()
        transport.get.return_value = _answer({"name": _MARKED, "aliases": [{"name": _twice("M\u00e9ditation")}]})
        with logged_events() as events:
            _client(transport)._get("/series/77/extended")
        line = _events(events, "tvdb_text_repaired")[0]
        assert (line["repaired_whole"], line["repaired_segment"], line["left_marked"]) == (1, 0, 1)

    def test_a_movie_names_its_id_and_a_search_names_none(self, logged_events: LoggedEvents) -> None:
        """``movie_id`` for a film, no id for a search. # mutant: the record id read from any path as a series."""
        transport = MagicMock()
        transport.get.return_value = _answer({"name": _twice("M\u00e9ditation")})
        client = _client(transport)
        with logged_events() as events:
            client._get("/movies/9/extended")
            client._get("/search", params={"query": "x"})
        first, second = _events(events, "tvdb_text_repaired")
        assert first["movie_id"] == 9 and "series_id" not in first
        assert "series_id" not in second and "movie_id" not in second

    def test_every_text_of_a_series_answer_is_repaired(self) -> None:
        """Titles, overviews, aliases and translations of a show leave the client clean. # mutant: names only."""
        extended = json.loads((_SAMPLES / "series_extended.json").read_text(encoding="utf-8"))
        extended["data"]["name"] = _twice("M\u00e9ditation")
        extended["data"]["overview"] = _twice("L'\u00e9quipe")
        extended["data"]["aliases"] = [{"language": "fra", "name": _twice("Hu\u00eetres")}]
        transport = MagicMock()
        transport.get.side_effect = [
            extended,
            _answer({"name": _twice("R\u00e9cifs"), "overview": _twice("La r\u00e9colte"), "language": "fra"}),
        ]
        details = _client(transport).get_series(5)
        assert details.title == "R\u00e9cifs"
        assert details.default_title == "M\u00e9ditation"
        assert details.overview == "La r\u00e9colte"


def _series(name: str) -> dict[str, Any]:
    """The sample series answer, its default name replaced."""
    extended = json.loads((_SAMPLES / "series_extended.json").read_text(encoding="utf-8"))
    extended["data"]["name"] = name
    return extended


def _movie(name: str) -> dict[str, Any]:
    """The sample movie answer, its default name replaced."""
    extended = json.loads((_SAMPLES / "movie_extended.json").read_text(encoding="utf-8"))
    extended["data"]["name"] = name
    return extended


def _missing_translation() -> ApiError:
    """What the provider answers for a language it holds no translation of."""
    return ApiError(provider="tvdb", http_status=404, message="not found")


class TestAShowOrFilmTitleIsNeverFiledCorrupted:
    """A title that names a folder: set the marked translation aside, refuse when nothing clean is left."""

    def test_a_marked_translated_title_is_set_aside_for_the_default_one(self, logged_events: LoggedEvents) -> None:
        """The default-language name stays, a warning says why. # mutant: the translation set although marked."""
        transport = MagicMock()
        transport.get.side_effect = [_series("Default Title"), _answer({"name": _MARKED, "language": "fra"})]
        with logged_events() as events:
            details = _client(transport).get_series(5)
        assert details.title == "Default Title"
        assert details.default_title == "Default Title"
        assert len(_events(events, "tvdb_translated_title_marked")) == 1

    def test_a_marked_default_title_with_no_clean_translation_is_refused(self) -> None:
        """No clean title at all: ``get_series`` refuses, the cause is its own class.

        # mutant: the refusal removed (the show would be filed under the marked name).
        """
        transport = MagicMock()
        transport.get.side_effect = [_series(_MARKED), _missing_translation()]
        with pytest.raises(ProviderTitleUnreadableError) as raised:
            _client(transport).get_series(5)
        assert isinstance(raised.value, ApiError)
        assert type(raised.value).__name__ == "ProviderTitleUnreadableError"

    def test_both_titles_marked_is_refused(self) -> None:
        """A marked translation set aside and a marked default one: refused. # mutant: only the default checked."""
        transport = MagicMock()
        transport.get.side_effect = [_series(_MARKED), _answer({"name": _MARKED, "language": "fra"})]
        with pytest.raises(ProviderTitleUnreadableError):
            _client(transport).get_series(5)

    def test_a_marked_default_title_is_harmless_when_the_translation_is_clean(self) -> None:
        """The title filed is the clean translation; the marked default is not kept as ``default_title``.

        # mutant: ``default_title`` taken without the marks check (the marked name travels on).
        """
        transport = MagicMock()
        transport.get.side_effect = [_series(_MARKED), _answer({"name": "Clean Title", "language": "fra"})]
        details = _client(transport).get_series(5)
        assert details.title == "Clean Title"
        assert details.default_title == ""

    def test_a_clean_title_is_not_refused(self) -> None:
        """Nothing is refused that holds no mark. # mutant: refusal on any non-ASCII title."""
        transport = MagicMock()
        transport.get.side_effect = [_series("Une journ\u00e9e"), _missing_translation()]
        assert _client(transport).get_series(5).title == "Une journ\u00e9e"

    def test_the_film_path_sets_aside_a_marked_translation(self) -> None:
        """The film path as the show path. # mutant: the film's translation not checked."""
        transport = MagicMock()
        transport.get.side_effect = [_movie("Default Film"), _answer({"name": _MARKED, "language": "fra"})]
        assert _client(transport).get_movie(9).title == "Default Film"

    def test_the_film_path_refuses_when_no_clean_title_is_left(self) -> None:
        """The film path as the show path. # mutant: the refusal missing from ``get_movie``."""
        transport = MagicMock()
        transport.get.side_effect = [_movie(_MARKED), _missing_translation()]
        with pytest.raises(ProviderTitleUnreadableError):
            _client(transport).get_movie(9)

    def test_the_search_still_returns_what_it_is_served(self) -> None:
        """A search result is matched on, never filed from here: the refusal is on the details only."""
        transport = MagicMock()
        transport.get.return_value = _answer([{"name": _twice("M\u00e9ditation"), "tvdb_id": "1", "type": "series"}])
        results = _client(transport).search_series("x")
        assert [r.title for r in results] == ["M\u00e9ditation"]


def _episode(episode_id: int, number: int, name: str | None, overview: str | None = None) -> dict[str, Any]:
    """One episode of season 1."""
    return {"id": episode_id, "number": number, "seasonNumber": 1, "name": name, "overview": overview}


def _page(*episodes: dict[str, Any]) -> dict[str, Any]:
    """One page of a season's episodes."""
    return _answer({"episodes": list(episodes), "links": {"next": None}})


class TestAnEpisodeTitleIsNeverFiledCorrupted:
    """A still-marked episode title is "no translation" (the torrent-mate#1496 path), else none is filed."""

    def test_a_marked_translated_title_takes_the_default_list_title_marked_fallback(self) -> None:
        """The path of an episode with no translation. # mutant: the marks not checked on the translated name."""
        transport = MagicMock()
        transport.get.side_effect = [_page(_episode(1, 1, _MARKED)), _page(_episode(1, 1, "Default One"))]
        episode = _client(transport).get_series_episodes(5, 1).episodes[0]
        assert (episode.title, episode.title_fallback) == ("Default One", True)

    def test_a_marked_title_in_both_lists_is_filed_by_no_name(self) -> None:
        """Nothing clean is served: the title is empty and a fallback. # mutant: the default name kept as served."""
        transport = MagicMock()
        transport.get.side_effect = [_page(_episode(1, 1, _MARKED)), _page(_episode(1, 1, _MARKED))]
        episode = _client(transport).get_series_episodes(5, 1).episodes[0]
        assert (episode.title, episode.title_fallback) == ("", True)

    def test_a_missing_translation_with_a_marked_default_title_is_filed_by_no_name(self) -> None:
        """No translation and a marked default list: same.

        # mutant: the empty-title rule only in the translated branch.
        """
        transport = MagicMock()
        transport.get.side_effect = [_page(_episode(1, 1, None)), _page(_episode(1, 1, _MARKED))]
        episode = _client(transport).get_series_episodes(5, 1).episodes[0]
        assert (episode.title, episode.title_fallback) == ("", True)

    def test_a_clean_translated_title_is_kept_even_if_the_default_one_is_marked(self) -> None:
        """The translation wins. # mutant: the default list's marks refusing the clean translation."""
        transport = MagicMock()
        transport.get.side_effect = [_page(_episode(1, 1, "Clean")), _page(_episode(1, 1, _MARKED))]
        episode = _client(transport).get_series_episodes(5, 1).episodes[0]
        assert (episode.title, episode.title_fallback) == ("Clean", False)

    def test_an_overview_that_keeps_the_marks_is_kept_as_served_and_counted(self, logged_events: LoggedEvents) -> None:
        """An overview names no file: it stays, and the line counts it. # mutant: an overview set aside like a title."""
        transport = MagicMock()
        overview = "Caf\u00e9 " + _twice(_twice("\u00e9"))
        transport.get.side_effect = [_page(_episode(1, 1, "Clean", overview)), _page(_episode(1, 1, "Default"))]
        with logged_events() as events:
            episode = _client(transport).get_series_episodes(5, 1).episodes[0]
        # The segment pass repairs one level, the text encoded twice still holds a segment: kept, counted left.
        assert episode.overview == "Caf\u00e9 " + _twice("\u00e9")
        assert _events(events, "tvdb_text_marks_left")[0]["left_marked"] == 1


# Clean French the pre-filter's marks match (an accented lower-case letter, then an ellipsis or a no-break space).
_CLEAN_ELLIPSIS = "Condamn\u00e9\u2026"
_CLEAN_NBSP = "Qui l\u2019a tu\u00e9\u00a0?"
# A clean accent beside a double-encoded one: the whole trip fails, the text stays marked (a real corrupted name).
_MIXED_NAME = "Caf\u00e9 " + _twice("gr\u00e8ves")


class TestACleanFrenchTitleIsNeverJudgedCorrupted:
    """Every judge of the client asks the exact predicate: a clean title is applied, kept, never refused."""

    def test_a_clean_translated_show_title_is_applied(self, logged_events: LoggedEvents) -> None:
        """# mutant: the translated name judged by the pre-filter (the clean translation is set aside)."""
        transport = MagicMock()
        transport.get.side_effect = [_series("Default Title"), _answer({"name": _CLEAN_NBSP, "language": "fra"})]
        with logged_events() as events:
            details = _client(transport).get_series(5)
        assert details.title == _CLEAN_NBSP
        assert not _events(events, "tvdb_translated_title_marked")

    def test_a_clean_default_title_is_not_refused(self) -> None:
        """# mutant: the refusal judged by the pre-filter (a clean title is refused, the item not scraped)."""
        transport = MagicMock()
        transport.get.side_effect = [_series(_CLEAN_ELLIPSIS), _missing_translation()]
        details = _client(transport).get_series(5)
        assert details.title == _CLEAN_ELLIPSIS
        assert details.default_title == _CLEAN_ELLIPSIS

    def test_a_clean_default_film_title_is_not_refused(self) -> None:
        """# mutant: the film's refusal judged by the pre-filter."""
        transport = MagicMock()
        transport.get.side_effect = [_movie(_CLEAN_NBSP), _missing_translation()]
        assert _client(transport).get_movie(9).title == _CLEAN_NBSP

    @pytest.mark.parametrize("title", [_CLEAN_ELLIPSIS, _CLEAN_NBSP])
    def test_a_clean_french_episode_title_is_kept_and_no_fallback(self, title: str) -> None:
        """# mutant: the translated title judged by the pre-filter (the clean title becomes a fallback)."""
        transport = MagicMock()
        transport.get.side_effect = [_page(_episode(1, 1, title)), _page(_episode(1, 1, "Default"))]
        episode = _client(transport).get_series_episodes(5, 1).episodes[0]
        assert (episode.title, episode.title_fallback) == (title, False)

    def test_a_french_default_list_is_not_blanked(self) -> None:
        """No translation and a clean French default title: it stays (a fallback, but named).

        # mutant: the default-list title judged by the pre-filter (the clean title is blanked).
        """
        transport = MagicMock()
        transport.get.side_effect = [_page(_episode(1, 1, None)), _page(_episode(1, 1, _CLEAN_ELLIPSIS))]
        episode = _client(transport).get_series_episodes(5, 1).episodes[0]
        assert (episode.title, episode.title_fallback) == (_CLEAN_ELLIPSIS, True)

    def test_a_clean_answer_logs_no_line(self, logged_events: LoggedEvents) -> None:
        """Clean French that holds the pre-filter's marks: no info line, no warning.

        # mutant: ``left`` counted from the pre-filter (the warning fires on clean texts).
        """
        transport = MagicMock()
        transport.get.return_value = _answer({"name": _CLEAN_ELLIPSIS, "overview": _CLEAN_NBSP + " " + _CLEAN_ELLIPSIS})
        with logged_events() as events:
            data = _client(transport)._get("/series/1/extended")
        assert data["name"] == _CLEAN_ELLIPSIS
        assert not _events(events, "tvdb_text_repaired") and not _events(events, "tvdb_text_marks_left")

    def test_a_mixed_name_is_still_set_aside_refused_and_a_fallback(self) -> None:
        """The real cases hold: a clean accent beside a double-encoded one, as a NAME, is judged corrupted.

        # mutant: the predicate always False (the corrupted name is filed).
        """
        transport = MagicMock()
        transport.get.side_effect = [_series("Default Title"), _answer({"name": _MIXED_NAME, "language": "fra"})]
        assert _client(transport).get_series(5).title == "Default Title"
        transport = MagicMock()
        transport.get.side_effect = [_series(_MIXED_NAME), _missing_translation()]
        with pytest.raises(ProviderTitleUnreadableError):
            _client(transport).get_series(5)
        transport = MagicMock()
        transport.get.side_effect = [_page(_episode(1, 1, _MIXED_NAME)), _page(_episode(1, 1, "Default"))]
        episode = _client(transport).get_series_episodes(5, 1).episodes[0]
        assert (episode.title, episode.title_fallback) == ("Default", True)

    def test_the_same_text_as_an_overview_is_repaired(self) -> None:
        """# mutant: the segment path closed to overviews."""
        transport = MagicMock()
        transport.get.side_effect = [_page(_episode(1, 1, "Clean", _MIXED_NAME)), _page(_episode(1, 1, "Default"))]
        episode = _client(transport).get_series_episodes(5, 1).episodes[0]
        assert episode.overview == "Caf\u00e9 gr\u00e8ves"

    def test_a_set_aside_title_keeps_the_translations_clean_overview(self) -> None:
        """An overview names no file: the clean translated one stays beside the set-aside title.

        # mutant: the ``continue`` drops the translation's overview with its title.
        """
        transport = MagicMock()
        transport.get.side_effect = [
            _page(_episode(1, 1, _MIXED_NAME, "A clean overview.")),
            _page(_episode(1, 1, "Default", "Default overview.")),
        ]
        episode = _client(transport).get_series_episodes(5, 1).episodes[0]
        assert (episode.title, episode.title_fallback) == ("Default", True)
        assert episode.overview == "A clean overview."
