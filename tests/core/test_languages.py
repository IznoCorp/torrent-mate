"""What a container's language tag is read as, by all that decides on a file."""

from __future__ import annotations

import pytest

from personalscraper.core.languages import language_code


@pytest.mark.parametrize(
    ("tag", "code"),
    [
        *dict.fromkeys(("Français", "FRANCAIS", "Franc\u0327ais", " french ", "fr-CA", "fre"), "fr").items(),
        *dict.fromkeys(("English", "anglais", "ENG", "en-US"), "en").items(),
        ("Néerlandais", "nl"),
        ("Coréen", "ko"),
        *dict.fromkeys(
            ("non défini", "Non de\u0301fini", "NON DEFINI", "non-défini", "Undefined", "unknown", "Inconnu", "und"),
            None,
        ).items(),
        # A word nobody knows stays itself: never French, never « nothing ».
        ("swe", "swe"),
        ("klingon", "klingon"),
        ("not french", "not french"),
        ("français anglais", "français anglais"),
        ("French-English", "french"),
        # What a title alone is read for.
        ("VFF", "vff"),
        ("vo", "vo"),
        ("Québécois", "québécois"),
    ],
)
def test_a_tag_is_a_language_nothing_or_itself(tag: str, code: str | None) -> None:
    """A language's whole name is its code; words for « nothing » are none; any other stays as it is written."""
    assert language_code(tag) == code
