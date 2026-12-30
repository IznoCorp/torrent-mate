"""The one rule of every search by title, held to the table of cases the interface's lists are held to as well."""

from __future__ import annotations

import json
import unicodedata
from pathlib import Path

import pytest

from personalscraper.core.title_search import best_rank, rank, says_something

_CASES = json.loads(
    (Path(__file__).resolve().parents[2] / "contract" / "title-search-cases.json").read_text(encoding="utf-8")
)["cases"]


@pytest.mark.parametrize("form", ["NFC", "NFD"])
@pytest.mark.parametrize("case", _CASES, ids=[case["typed"] for case in _CASES])
def test_what_is_typed_finds_the_titles_meant_the_best_first(case: dict[str, list[str]], form: str) -> None:
    """Each case, the titles composed or not, as a Mac's disk spells them."""
    typed, titles = str(case["typed"]), case["titles"]
    ranked = {title: rank(unicodedata.normalize(form, title), typed) for title in titles}  # type: ignore[arg-type]
    found = [title for title in titles if ranked[title] is not None or not says_something(typed)]
    assert sorted(found, key=lambda title: ranked[title] or 0) == case["finds"]


def test_a_medium_is_found_by_any_of_its_titles_the_shown_one_first() -> None:
    """« The Wire » is on a card that says « Sur écoute »; the medium shown under the words typed comes before it."""
    assert best_rank(("Sur écoute", None, "The Wire"), "wire") is not None
    shown = best_rank(("The Wire", None), "the wire")
    other = best_rank(("Sur écoute", "The Wire"), "the wire")
    assert shown is not None and other is not None and shown < other
    assert best_rank(("Sur écoute", None, ""), "wire") is None
    assert best_rank(("Sur écoute", "The Wire"), "ecoute wire") is None, "the words of two titles are no title"
