"""What the pipeline makes of thirty-five public release names, from the raw name to the medium or the question.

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
from personalscraper.scraper._shared import ScrapeResult
from personalscraper.scraper.classifier import _parse_folder_name
from personalscraper.scraper.confidence import match_movie_detailed, match_tvshow_detailed
from personalscraper.scraper.decision_candidate import DecisionCandidate
from personalscraper.scraper.decision_triage import classify_decision_trigger
from personalscraper.sorter.cleaner import NameCleaner
from personalscraper.sorter.file_type import detect_file_type
from personalscraper.sorter.sorter import _get_strategy
from tests.scraper.test_tv_service_extra import _make_mixin

_PANEL: dict[str, Any] = json.loads(
    (Path(__file__).parent.parent / "fixtures/scraper/identification_panel.json").read_text(encoding="utf-8")
)


class _Recorded:
    """A provider's client that gives back what was recorded, and refuses any other question.

    Attributes:
        left_out: The ids of the medium the provider is to know nothing of.
    """

    def __init__(self, left_out: str | None = None) -> None:
        """Take the id of the medium left out of every answer.

        Args:
            left_out: Its provider id, ``None`` to give every answer whole.
        """
        self.left_out = left_out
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
        return [r for r in rows if r.provider_id != self.left_out]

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

    if asked:
        assert result.action == "queued_for_decision"
        assert (result.decision_candidates or [])[0].provider_id == provider_id
    else:
        assert result.match is not None
        assert result.match.api_id == provider_id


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


def _certain(client: Any) -> list[DecisionCandidate]:
    """Give the shows TVDB leaves level for « Bluey » S03."""
    _, candidates = _match_tv.match_tvshow_tvdb_detailed(client, "Bluey", None, local_seasons={3})
    return [c for c in candidates if c.score >= 0.95]
