"""Two spellings of one title are one title, to every comparison of titles."""

from __future__ import annotations

import pytest

from personalscraper.acquire._query import _plain_letters
from personalscraper.core.letters import title_letters
from personalscraper.core.title_search import folded
from personalscraper.scraper._match_score import _title_key
from personalscraper.text_utils import media_processor, names_one_title


@pytest.mark.parametrize(
    ("title", "typed"),
    [
        ("Le C\u0153ur des hommes", "Le Coeur des hommes"),
        ("Dies ir\u00e6", "Dies irae"),
        ("Bj\u00f8rn", "Bjorn"),
        ("\u0141ukasz", "Lukasz"),
        ("Stra\u00dfe", "Strasse"),
        ("Am\u00e9lie", "Ame\u0301lie"),
    ],
)
def test_two_spellings_are_one_title_to_every_comparison(title: str, typed: str) -> None:
    """A folder named « Coeur » is the film « C\u0153ur »: some comparisons told them apart before."""
    assert media_processor(title) == media_processor(typed)
    assert names_one_title(typed, title)
    assert title_letters(title) == title_letters(typed)
    assert _title_key(title) == _title_key(typed)
    assert folded(title) == folded(typed)
    assert _plain_letters(title) == _plain_letters(typed)


@pytest.mark.parametrize(("one", "other"), [("Rocky II", "Rocky III"), ("Malcolm X", "Malcolm"), ("\u4eba", "\u72ac")])
def test_two_titles_stay_two(one: str, other: str) -> None:
    """What tells two titles apart is kept, a sequel's number and another script's letters among it."""
    assert media_processor(one) != media_processor(other)
    assert title_letters(one) != title_letters(other)
    assert _title_key(one) != _title_key(other)
