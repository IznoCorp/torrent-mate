"""What a track's title says of its language: every form below was read on a real file (2026-12-30)."""

from __future__ import annotations

import pytest

from personalscraper.core.track_titles import NOT_SAID, ORIGINAL, SaidLanguage, said_by_title

_ENGLISH = SaidLanguage("en")
_FRENCH = SaidLanguage("fr")


@pytest.mark.parametrize(
    ("title", "said"),
    [
        *dict.fromkeys(
            (
                "Anglais VO",
                "anglais [CC]",
                "English AC3",
                "English_AC3_384Kbps",
                "VO : English",
                "ENG VO : AC3 5.1",
                "EN-AC3-192Kbps",
                "EN (VO) : HE-AAC 5.1 @192kbps",
                "en-gb",
                "en--forced--",
                "British (SDH)",
            ),
            _ENGLISH,
        ).items(),
        *dict.fromkeys(
            (
                "Français (Doublage d'origine)",
                "Français",
                "French VFF AAC 2.0",
                "French (VFQ)",
                "FR VOF : AC3 5.1",
                "TrueFrench AC3 5.1",
                "sup fr forced",
                "Français Québécois",
                "Version Française",
            ),
            _FRENCH,
        ).items(),
        ("Danish", SaidLanguage("da")),
        ("German (VO)", SaidLanguage("de")),
        ("italien [VO]", SaidLanguage("it")),
        *dict.fromkeys(
            ("VO", "VO @ AC3 5.1", "AC3-5.1-VO", "VO - SDH", "Version Originale", "Original"), ORIGINAL
        ).items(),
        # Nothing of the language, a code that is another word, two things, a release's or a film's name.
        *dict.fromkeys(
            (
                None,
                "",
                "SDH",
                "Complets",
                "Mono",
                "Descriptive",
                "DTS-ES 5.1",
                "Commentaire en direct",
                "En stéréo",
                "French / English",
                "VF / VO",
                "Mix Dolby Stereo Original du LaserDisc",
                "The.English.Patient.1996.FRENCH.1080p.WEB",
                "French.Show.S01E01.MULTi.WEB",
            ),
            NOT_SAID,
        ).items(),
    ],
)
def test_a_title_says_a_language_or_nothing(title: str | None, said: SaidLanguage) -> None:
    """Killed by: any default. A title that names none, or two, leaves the track unnamed."""
    assert said_by_title(title) == said
