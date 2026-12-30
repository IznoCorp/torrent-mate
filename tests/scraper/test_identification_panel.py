"""What the pipeline makes of forty-eight public release names, from the raw name to the medium or the question.

``tests/fixtures/scraper/identification_panel.json`` holds, for each name, whether it must be taken alone or asked,
and the medium that stands first, with what TMDB and TVDB answered on 2026-12-30 (their first results, trimmed). A
change that takes a wrong medium without asking, or asks for an obvious one, turns that name red.

To add a name met in production: record the providers' answers, append the case with the outcome it MUST have, and
see it red first.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest

from personalscraper.api.metadata._base import SearchResult
from personalscraper.conf.models.config import Config
from personalscraper.core.media_types import FileType
from personalscraper.naming_patterns import series_title
from personalscraper.scraper import _match_tv
from personalscraper.scraper._match_score import is_same_title
from personalscraper.scraper._shared import ScrapeResult
from personalscraper.scraper.classifier import _parse_folder_name
from personalscraper.scraper.confidence import (
    match_movie,
    match_movie_detailed,
    match_tvshow,
    match_tvshow_detailed,
)
from personalscraper.scraper.decision_candidate import DecisionCandidate
from personalscraper.scraper.decision_triage import classify_decision_trigger, settle_tie_by_followed_id
from personalscraper.scraper.movie_service import MovieServiceMixin
from personalscraper.sorter.cleaner import NameCleaner
from personalscraper.sorter.file_type import detect_file_type
from personalscraper.sorter.sorter import _get_strategy
from tests.scraper.test_tv_service_extra import _make_mixin

_PANEL: dict[str, Any] = json.loads(
    (Path(__file__).parent.parent / "fixtures/scraper/identification_panel.json").read_text(encoding="utf-8")
)


def _same_medium(provider_id: str) -> set[str]:
    """Give the ids of one medium at both providers, as TVDB states them; « I Am Groot » states none."""
    rows = (row for answer in _PANEL["answers"]["search_series"].values() for row in answer)
    twins = {row.get("external_ids", {}).get("tmdb") for row in rows if row["provider_id"] == provider_id}
    return {provider_id, {"393201": "232125"}.get(provider_id, provider_id)} | (twins - {None})


class _Recorded:
    """A provider's client that gives back what was recorded, and refuses any other question.

    Attributes:
        left_out: The ids of the medium the providers are to know nothing of.
    """

    def __init__(self, left_out: str | None = None) -> None:
        """Take the id of the medium left out of every answer.

        Args:
            left_out: Its provider id, ``None`` to give every answer whole.
        """
        self.left_out = None if left_out is None else _same_medium(left_out)
        self.language, self.fallback_language = "fr-FR", "en-US"

    def _read(self, method: str, *args: Any, **kwargs: Any) -> Any:
        """Give the recorded answer to one call; an empty one when a medium is left out and it was never asked."""
        key = "|".join([*(str(a) for a in args), *(f"{k}={v}" for k, v in sorted(kwargs.items()))])
        answers = _PANEL["answers"][method]
        if self.left_out is not None:
            return answers.get(key, [])
        return answers[key]

    def _results(self, method: str, *args: Any, **kwargs: Any) -> list[SearchResult]:
        """Build the recorded search results, without the medium left out."""
        rows = [SearchResult(**{"title": "", **row}) for row in self._read(method, *args, **kwargs)]
        return [r for r in rows if r.provider_id not in (self.left_out or ())]

    def search_movie(self, *args: Any, **kwargs: Any) -> list[SearchResult]:
        """Search TMDB's films."""
        return self._results("search_movie", *args, **kwargs)

    def search_tv(self, *args: Any, **kwargs: Any) -> list[SearchResult]:
        """Search TMDB's shows."""
        return self._results("search_tv", *args, **kwargs)

    def search_series(self, *args: Any, **kwargs: Any) -> list[SearchResult]:
        """Search TVDB's shows."""
        return self._results("search_series", *args, **kwargs)

    def get_external_ids(self, *args: Any) -> dict[str, str]:
        """Give the ids TMDB holds of a show elsewhere."""
        return dict(self._read("get_external_ids", *args))

    def get_series(self, *args: Any, **kwargs: Any) -> SimpleNamespace:
        """Give a show's seasons at TVDB."""
        return SimpleNamespace(
            seasons=[SimpleNamespace(season_number=n) for n in self._read("get_series", *args, **kwargs)]
        )


def _identify(name: str, client: Any, staging: Path, config: Config) -> tuple[str | None, Any, list[DecisionCandidate]]:
    """Take one raw name through the sorter's folder and the scraper's match.

    Args:
        name: The release's file name.
        client: The recorded providers.
        staging: An empty folder.
        config: The configuration the sorter reads.

    Returns:
        ``(what a person is asked for, or None, the match, the candidates)``.
    """
    cleaner = NameCleaner()
    kind = detect_file_type(staging / name)
    folder = _get_strategy(kind).get_destination(name, staging, cleaner, config).name
    title, year = _parse_folder_name(folder)
    if kind == FileType.MOVIE:
        match, candidates = match_movie_detailed(client, title, year)
    else:
        assert kind == FileType.TVSHOW
        season, _ = cleaner.extract_season_episode(name)
        year = year or cleaner.extract_year(name)
        seasons = {season} if season is not None else None
        match, candidates = match_tvshow_detailed(client, client, series_title(title), year, local_seasons=seasons)
    return classify_decision_trigger(match, candidates), match, candidates


@pytest.fixture(autouse=True)
def _in_2026(monkeypatch: pytest.MonkeyPatch) -> None:
    """Read the panel in the year its answers were recorded."""
    monkeypatch.setattr(_match_tv, "_this_year", lambda: 2026)


@pytest.mark.parametrize(("name", "outcome", "medium"), _PANEL["cases"], ids=[c[0] for c in _PANEL["cases"]])
def test_name_gives_its_medium_or_a_question(
    name: str, outcome: str, medium: list[Any], tmp_path: Path, test_config: Config
) -> None:
    """The medium expected stands first, taken alone or asked as expected.

    Design: docs/reference/scraping.md#what-a-match-must-be-to-need-no-question
    Contract: Only the same title needs no question; whatever a candidate shares otherwise, a person is asked.
    """
    trigger, match, _ = _identify(name, _Recorded(), tmp_path, test_config)

    assert [match.source, str(match.api_id)] == medium[:2]
    assert ("asked" if trigger else "taken") == outcome


#: The names another medium of the very same title still answers to once theirs is left out (the 1990 « House of
#: Cards », the Spanish « Metástasis », listed as « Breaking Bad » too): the title cannot tell them apart. No other
#: name may join them.
_NAMESAKES = {
    "The.Flash.2023",
    "Verity.2026",
    "Le.Grinch",
    "Archer.S10E01",
    "Stranger.Things.S01E01",
    "Black.Mirror.S03E01",
    "Breaking.Bad.S01E01",
    "House.of.Cards.S04E01",
    "Looney.Tunes.S01E01",
    "Bluey.S03E50",
    "Brothers.S01E03",
    "Brothers.2026.S01E03",
    "Demain.a.la.Une.S01E01",
    "Un.gars.une.fille.1999.S01E01",
    "Inspector.Gadget.S01E01",
    "Doctor.Who.2010.S05E01",
    "Camera.Cafe.2001.S01E01",
    "Shameless.S03E01",
}


@pytest.mark.parametrize("name", [c[0] for c in _PANEL["cases"]])
def test_a_medium_the_provider_does_not_hold_is_asked_never_replaced_by_one_near_it(
    name: str, tmp_path: Path, test_config: Config
) -> None:
    """With the right medium out of the answers, a person is asked, unless another bears the very same title.

    Design: docs/reference/scraping.md#what-a-match-must-be-to-need-no-question
    Contract: A medium the provider does not hold is asked, never replaced by one near it.
    """
    medium = next(c[2] for c in _PANEL["cases"] if c[0] == name)

    trigger, _, _ = _identify(name, _Recorded(left_out=medium[1]), tmp_path, test_config)

    assert trigger is not None or any(name.startswith(f"{one}.") for one in _NAMESAKES)


@pytest.mark.parametrize(
    ("name", "asked", "provider_id"),
    [
        ("Demain.a.la.Une.S01E01.FRENCH.DVDRip.x264-GRP.mkv", False, 74295),
        ("Stranger.Things.S01E01.MULTi.1080p.WEB.x264-GRP.mkv", False, 305288),
        ("Brothers.S01E03.MULTi.1080p.WEB.x265-GRP.mkv", True, 71477),
        ("Fleming.The.Man.Who.Would.Be.Bond.S01E01.FRENCH.720p.BluRay.x264-GRP.mkv", True, 60602),
    ],
)
def test_the_scrape_step_reaches_the_same_answer(name: str, asked: bool, provider_id: int, tmp_path: Path) -> None:
    """The scrape asks TVDB, then TMDB, then TVDB again by TMDB's title, through the provider registry."""
    cleaner = NameCleaner()
    title = series_title(cleaner.clean(name))
    season, _ = cleaner.extract_season_episode(name)
    assert season is not None
    mixin = _make_mixin(tvdb=_Recorded(), tmdb=_Recorded())
    result = ScrapeResult(media_path=tmp_path, media_type="tvshow")

    with patch("personalscraper.scraper.tv_service.fetch_show_data", return_value=(None, None)):
        mixin._lookup_series(title, None, {season}, result)

    # A match queued for a person is written on the result too: only the action tells the two apart.
    assert (result.action == "queued_for_decision") is asked
    assert result.match is not None
    assert result.match.api_id == provider_id
    if asked:
        assert (result.decision_candidates or [])[0].provider_id == provider_id


@pytest.mark.parametrize(
    ("folder", "expected"),
    [
        ("Les 4400", ("Les 4400", None)),
        ("The 100", ("The 100", None)),
        ("Blade Runner 2099", ("Blade Runner 2099", None)),
        ("Shrinking.S03.MULTi.1080p.WEB-GRP", ("Shrinking S03", None)),
        ("Soul (2020)", ("Soul", 2020)),
    ],
)
def test_the_folder_the_sorter_named_is_not_read_again(folder: str, expected: tuple[str, int | None]) -> None:
    """« Les 4400 », read a second time as a release name, became the season 44 of « Les »."""
    assert _parse_folder_name(folder) == expected


def test_a_namesake_whose_catalogue_could_not_be_read_is_not_set_aside(monkeypatch: pytest.MonkeyPatch) -> None:
    """« Bluey » S03 is the one of 2018, unless TVDB does not say what seasons the one of 1976 has."""
    client = _Recorded()
    read_series = client.get_series

    def _broken(series_id: int) -> SimpleNamespace:
        if series_id == 303603:
            raise ConnectionError("no answer")
        return read_series(series_id)

    assert [c.provider_id for c in _certain(client)] == [353546]
    monkeypatch.setattr(client, "get_series", _broken)
    assert {c.provider_id for c in _certain(client)} == {303603, 353546}


_SHOWS = [(name, medium) for name, _, medium in _PANEL["cases"] if ".S0" in name or ".S1" in name]


@pytest.mark.parametrize("failing", ["search_series", "get_series", "search_tv", "get_external_ids"])
@pytest.mark.parametrize(("name", "medium"), _SHOWS, ids=[c[0] for c in _SHOWS])
def test_a_provider_that_does_not_answer_never_makes_a_wrong_show_certain(
    name: str,
    medium: list[Any],
    failing: str,
    tmp_path: Path,
    test_config: Config,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With one kind of question unanswered, the show is the right one, or a person is asked.

    Design: docs/reference/scraping.md#what-a-match-must-be-to-need-no-question
    Contract: An answer that did not come proves nothing, for a show nor against its namesakes.
    """
    client = _Recorded()

    def _down(*_args: Any, **_kwargs: Any) -> Any:
        raise ConnectionError("no answer")

    monkeypatch.setattr(client, failing, _down)
    # Asked in the panel; TMDB alone knows one « Doctor Who » begun before 2010, the right one.
    right = {"57243"} if name.startswith("Doctor.Who") else _same_medium(medium[1])

    try:
        trigger, match, _ = _identify(name, client, tmp_path, test_config)
    except ConnectionError:
        return
    if trigger is None:
        assert str(match.api_id) in right


def test_one_unread_catalogue_among_namesakes_is_a_question(monkeypatch: pytest.MonkeyPatch) -> None:
    """Season 5 of « Bluey » is not listed yet, and the show of 1976 cannot be read: it is not the one for that."""
    client = _Recorded()

    def _seasons(series_id: int) -> SimpleNamespace:
        if series_id == 303603:
            raise ConnectionError("no answer")
        return SimpleNamespace(seasons=[SimpleNamespace(season_number=n) for n in range(5)])

    monkeypatch.setattr(client, "get_series", _seasons)
    # TMDB's votes would name the show of 2018: right here, and by luck.
    monkeypatch.setattr(
        client,
        "search_tv",
        lambda *_a, **_k: [
            SearchResult(provider="tmdb", provider_id="82728", title="Bluey", year=2018, vote_count=900),
            SearchResult(provider="tmdb", provider_id="1", title="Bluey", year=1976, vote_count=1),
        ],
    )
    monkeypatch.setattr(client, "get_external_ids", lambda *_a: {"tvdb": "353546"})

    match, candidates = match_tvshow_detailed(client, client, "Bluey", None, local_seasons={5})

    assert classify_decision_trigger(match, candidates) == "ambiguous"
    assert {c.provider_id for c in candidates[:2]} == {303603, 353546}


def _namesakes(count: int, **extra: Any) -> list[SearchResult]:
    """Build shows of one title, as TVDB lists them: one a year from 2001."""
    return [
        SearchResult(provider="tvdb", provider_id=str(n), title="Harbour", year=2000 + n, media_type="tv", **extra)
        for n in range(1, count + 1)
    ]


class _Shows:
    """TVDB and TMDB holding invented shows.

    Attributes:
        shows: What TVDB answers to any title.
        seasons: The seasons of each show, by id; an id without any is not answered.
        known: What TMDB answers to any title.
        ids: The TVDB id of each of TMDB's shows.
    """

    def __init__(
        self,
        shows: list[SearchResult],
        seasons: dict[int, list[int]],
        known: list[SearchResult] | None = None,
        ids: dict[str, str] | None = None,
    ) -> None:
        """Take what each provider holds."""
        self.shows, self.seasons, self.known, self.ids = shows, seasons, known or [], ids or {}

    def search_series(self, _title: str, _year: int | None = None) -> list[SearchResult]:
        """Give TVDB's shows."""
        return self.shows

    def search_tv(self, _title: str, _year: int | None = None) -> list[SearchResult]:
        """Give TMDB's shows."""
        return self.known

    def get_external_ids(self, provider_id: str) -> dict[str, str]:
        """Give the TVDB id of one of TMDB's shows."""
        return {"tvdb": self.ids[provider_id]}

    def get_series(self, series_id: int) -> SimpleNamespace:
        """Give a show's seasons."""
        return SimpleNamespace(seasons=[SimpleNamespace(season_number=n) for n in self.seasons[series_id]])


def test_the_one_show_that_has_the_season_is_found_past_the_fifth() -> None:
    """« The Office » has fifteen namesakes: the seventh is looked at as the first is."""
    client = _Shows(_namesakes(7), {**{n: [1] for n in range(1, 7)}, 7: [1, 2, 3]})

    match, candidates = match_tvshow_detailed(client, client, "Harbour", None, local_seasons={3})  # type: ignore[arg-type]

    assert classify_decision_trigger(match, candidates) is None
    assert match is not None and match.api_id == 7
    # The six others are still offered, for a follow may name one.
    assert len(candidates) == 7


def test_the_year_a_release_states_is_never_outvoted() -> None:
    """A show of 2026 is not the one of 2025, however better known the latter is."""
    shows = _namesakes(26)[-2:]
    known = [
        SearchResult(provider="tmdb", provider_id="a", title="Harbour", year=2025, media_type="tv", vote_count=5000),
        SearchResult(provider="tmdb", provider_id="b", title="Harbour", year=2026, media_type="tv", vote_count=2),
    ]
    client = _Shows(shows, {25: [1], 26: [1]}, known, {"a": "25", "b": "26"})

    match, candidates = match_tvshow_detailed(client, client, "Harbour", 2026, local_seasons={1})  # type: ignore[arg-type]

    assert match is not None
    assert classify_decision_trigger(match, candidates) == "ambiguous" or match.api_id == 26


@pytest.mark.parametrize(
    ("local", "held"),
    [("Les Secrets de Rome", "Rome"), ("MasterChef (AU)", "MasterChef")],
    ids=["a part", "no country"],
)
def test_a_show_is_judged_by_the_folder_s_title_not_by_what_was_searched(local: str, held: str) -> None:
    """TMDB is asked for « Rome » in « Les Secrets de Rome »: the only show it answers with is not certain for that."""
    show = SearchResult(provider="tmdb", provider_id="9", title=held, year=2010, media_type="tv", vote_count=900)
    client = _Shows([], {}, [show])

    match, candidates = match_tvshow_detailed(client, client, local, None, local_seasons={1})  # type: ignore[arg-type]

    assert match is not None
    assert classify_decision_trigger(match, candidates) == "mid_band"
    assert candidates[0].score == match.confidence


def test_the_year_of_a_season_does_not_vouch_for_a_namesake_while_a_catalogue_is_unread() -> None:
    """« Vikings 2015 S03 »: the third season of the show of 2013, not the unknown show begun in 2015."""
    older, newer = _namesakes(15)[12], _namesakes(15)[14]
    client = _Shows([newer, older], {15: [1]})  # The show of 2013 is not answered.

    def _seasons(series_id: int) -> SimpleNamespace:
        if series_id == 13:
            raise ConnectionError("no answer")
        return SimpleNamespace(seasons=[SimpleNamespace(season_number=1)])

    client.get_series = _seasons  # type: ignore[method-assign]

    match, candidates = match_tvshow_detailed(client, client, "Harbour", 2015, local_seasons={3})  # type: ignore[arg-type]

    assert classify_decision_trigger(match, candidates) == "ambiguous"
    assert {c.provider_id for c in candidates} == {13, 15}


def test_a_show_begun_after_the_stated_year_does_not_beat_an_older_namesake() -> None:
    """« Family Business 2021 S03 », TVDB down: a show of 2022 was not released in 2021, the one of 2019 was."""
    known = [
        SearchResult(provider="tmdb", provider_id=pid, title="Harbour", year=began, media_type="tv", vote_count=50)
        for pid, began in (("1", 2022), ("2", 2019))
    ]
    client = _Shows([], {}, known)

    match, candidates = match_tvshow_detailed(client, client, "Harbour", 2021, local_seasons={3})  # type: ignore[arg-type]

    assert classify_decision_trigger(match, candidates) == "ambiguous"


def test_the_year_and_the_seasons_that_disagree_are_a_question() -> None:
    """The show of the stated year has one season, an older one has the season: neither is certain."""
    shows = [_namesakes(4)[3], _namesakes(20)[-1]]
    client = _Shows(shows, {4: [1, 2, 3], 20: [1]})

    match, candidates = match_tvshow_detailed(client, client, "Harbour", 2020, local_seasons={3})  # type: ignore[arg-type]

    assert classify_decision_trigger(match, candidates) == "ambiguous"


@pytest.mark.parametrize(
    ("followed", "asked"), [(None, False), (353546, False), (303603, True)], ids=["none", "the match", "the other"]
)
def test_a_followed_show_is_never_passed_over_for_its_seasons(
    followed: int | None, asked: bool, tmp_path: Path
) -> None:
    """TVDB lists no season 3 of the « Bluey » of 1976: followed, it is offered beside the one of 2018."""
    mixin = _make_mixin(tvdb=_Recorded(), tmdb=_Recorded())
    mixin._followed_ids = {"tvshow": frozenset({("tvdb", followed)} if followed else ())}
    result = ScrapeResult(media_path=tmp_path, media_type="tvshow")

    with patch("personalscraper.scraper.tv_service.fetch_show_data", return_value=(None, None)):
        mixin._lookup_series("Bluey", None, {3}, result)

    assert (result.action == "queued_for_decision") is asked
    if asked:
        assert {c.provider_id for c in (result.decision_candidates or [])[:2]} == {303603, 353546}
    else:
        assert result.match is not None and result.match.api_id == 353546


@pytest.mark.parametrize(
    ("held", "followed", "asked"),
    [
        ((), (), False),
        ((("tvdb", 78846),), (), True),
        ((("tmdb", 1906),), (), True),
        ((), (("tvdb", 78846), ("tvdb", 161511)), True),
        ((("tvdb", 161511),), (), False),
        ((("tvdb", 78846), ("tvdb", 161511)), (), True),
        (None, (), True),
    ],
    ids=["neither", "held", "held by its TMDB id", "both followed", "the match held", "both held", "library unread"],
)
def test_the_votes_never_settle_against_a_show_held_or_followed(
    held: tuple[tuple[str, int], ...] | None, followed: tuple[tuple[str, int], ...], asked: bool, tmp_path: Path
) -> None:
    """« Shameless » S03: the American show has twenty times the votes, and the British one may be on the disk."""
    mixin = _make_mixin(tvdb=_Recorded(), tmdb=_Recorded())
    mixin._held_ids = {"tvshow": None if held is None else frozenset(held)}
    mixin._followed_ids = {"tvshow": frozenset(followed)}
    result = ScrapeResult(media_path=tmp_path, media_type="tvshow")

    with patch("personalscraper.scraper.tv_service.fetch_show_data", return_value=(None, None)):
        mixin._lookup_series("Shameless", None, {3}, result)

    assert (result.action == "queued_for_decision") is asked
    if asked:
        offered = {c.provider_id: c.held for c in (result.decision_candidates or [])[:2]}
        assert offered == {one: ("tvdb", one) in (held or ()) for one in (78846, 161511)}
    else:
        assert result.match is not None and result.match.api_id == 161511


@pytest.mark.parametrize(("held", "asked"), [((), False), ((2,), True), ((1,), False), ((1, 2), False)])
def test_the_votes_never_settle_against_a_film_held(held: tuple[int, ...], asked: bool, tmp_path: Path) -> None:
    """Of two films of one title and one year, the unknown one gives way: not when the library holds it alone."""
    films = [
        SearchResult(provider="tmdb", provider_id=pid, title="Harbour", year=2020, media_type="movie", vote_count=votes)
        for pid, votes in (("1", 5000), ("2", 3))
    ]
    client = SimpleNamespace(search_movie=lambda *_a, **_k: films)
    match, candidates = match_movie_detailed(client, "Harbour", 2020)  # type: ignore[arg-type]
    service = MovieServiceMixin.__new__(MovieServiceMixin)
    service._held_ids = {"movie": frozenset(("tmdb", one) for one in held)}
    result = ScrapeResult(media_path=tmp_path, media_type="movie")

    assert service._select_best_candidate(match, "Harbour", 2020, result, candidates) is not asked

    if asked:
        assert {c.provider_id: c.held for c in result.decision_candidates or []} == {1: False, 2: True}
    else:
        assert result.match is not None and result.match.api_id == 1


def test_a_followed_film_one_year_off_is_still_the_one_asked_for() -> None:
    """« The Flash » of 2022, followed: the namesake of the very year the release states does not take its place."""
    match, candidates = match_movie_detailed(_Recorded(), "The Flash", 2023)  # type: ignore[arg-type]

    assert match is not None and match.api_id == 298618
    settled = settle_tie_by_followed_id(match, candidates, {("tmdb", 1401184)})
    assert settled is not None and settled.api_id == 1401184


def test_tvdb_failing_the_second_question_is_told_as_the_first(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """« Demain a la Une » is known to TMDB; TVDB, asked again by TMDB's title, does not answer: it is said."""
    client = _Recorded()
    search = client.search_series

    def _once(title: str, *args: Any) -> list[SearchResult]:
        if title != "Demain a la Une":
            raise ConnectionError("no answer")
        return search(title, *args)

    monkeypatch.setattr(client, "search_series", _once)
    told: list[bool] = []

    match, _ = match_tvshow_detailed(
        client, client, "Demain a la Une", None, local_seasons={1}, on_tvdb_error=lambda: told.append(True)
    )

    assert match is not None and match.source == "tmdb"
    assert told == [True]

    mixin = _make_mixin(tvdb=client, tmdb=_Recorded())
    with patch("personalscraper.scraper.tv_service.fetch_show_data", return_value=(None, None)):
        mixin._lookup_series("Demain a la Une", None, {1}, ScrapeResult(media_path=tmp_path, media_type="tvshow"))
    told_by = [c.kwargs for c in mixin._registry.emit_provider_fallback.call_args_list]
    assert ("tvdb", "network") in {(one["from_provider"], one["reason"]) for one in told_by}


def test_a_caller_that_reads_no_candidate_is_given_no_certain_match_between_namesakes() -> None:
    """The library's rescrape reads the confidence alone: « Brothers » S01 is four shows, none of them certain."""
    match = match_tvshow(_Recorded(), _Recorded(), "Brothers", None, local_seasons={1})  # type: ignore[arg-type]
    film = match_movie(_Recorded(), "Le Grinch", None)  # type: ignore[arg-type]

    assert match is not None and match.confidence < 0.8
    assert film is not None and film.confidence < 0.8


@pytest.mark.parametrize(
    ("local", "title", "same"),
    [
        ("Un coeur en hiver", "Un cœur en hiver", True),
        ("Alien 3", "Alien³", True),
        ("Cube 2 Hypercube", "Cube² : Hypercube", True),
        ("Alien", "Alien³", False),
        ("Cube", "Cube² : Hypercube", False),
        ("MasterChef (AU)", "MasterChef", False),
        ("MasterChef Australia", "MasterChef", False),
    ],
)
def test_a_ligature_and_a_raised_figure_are_read_as_they_are_typed(local: str, title: str, same: bool) -> None:
    """« œ » is « oe » and « ³ » is « 3 »: erased, « Alien³ » was « Alien »."""
    assert is_same_title(local, title) is same


def _certain(client: Any) -> list[DecisionCandidate]:
    """Give the shows TVDB leaves level for « Bluey » S03."""
    _, candidates = _match_tv.match_tvshow_tvdb_detailed(client, "Bluey", None, local_seasons={3})
    return [c for c in candidates if c.score >= 0.95]
