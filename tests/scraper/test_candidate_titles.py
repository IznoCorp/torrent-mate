"""The candidates of a decision read in French, else in English, else in the show's own language."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from personalscraper.api.metadata._tvdb_parsers import parse_search_result
from personalscraper.app.decisions.search import _to_candidate
from personalscraper.scraper._match_score import _results_to_candidates
from personalscraper.scraper._match_tv import match_tvshow_tvdb_detailed
from personalscraper.scraper.search_ranking import rank_search_results

_ORIGINAL = "デスノート"


@pytest.mark.parametrize(
    ("translations", "shown"),
    [
        ({"fra": "Le Cahier", "eng": "Death Note", "jpn": _ORIGINAL}, "Le Cahier"),
        ({"eng": "Death Note", "jpn": _ORIGINAL}, "Death Note"),
        ({"jpn": _ORIGINAL}, _ORIGINAL),
    ],
    ids=["french", "english", "original"],
)
def test_a_candidate_is_offered_under_a_title_a_person_reads(translations: dict[str, str], shown: str) -> None:
    """The scrape's own candidates and those of a search on the card name the show alike."""
    raw = {
        "tvdb_id": "79481",
        "type": "series",
        "name": _ORIGINAL,
        "year": "2006",
        "translations": translations,
        "aliases": ["Death Note"],
    }
    found = parse_search_result(raw, "tvdb", language="fra")
    tvdb = MagicMock()
    tvdb.search_series.return_value = [found]

    match, candidates = match_tvshow_tvdb_detailed(tvdb, "Death Note", 2006)

    assert match is not None and match.confidence == pytest.approx(1.0)
    assert [one.title for one in candidates] == [shown]
    assert [one.title for one in _results_to_candidates([found], "Death Note", 2006)] == [shown]
    assert [
        _to_candidate(one).title for one in rank_search_results("Death Note", [found], kind="tv", now_year=2026)
    ] == [shown]
