"""The identity guard reads a title's FORM as the same title, and still refuses another film (row 962).

The rescrape and the restore refused real folders whose title differs from the provider's, or the
NFO's, only by how it is written: « & » against « et » or « and », a qualifier in brackets after the
title. A film that is another film (a sequel, another year, another name) stays refused.
"""

from __future__ import annotations

import pytest

from personalscraper.scraper._film_identity import identity_mismatch


def _mismatch(held: str, found: str, *, held_year: int | None = 2000, year: int | None = 2000) -> object:
    """Compare a held title with one read elsewhere, on equal years unless told otherwise.

    Args:
        held: The title of the folder or the row.
        found: The title read elsewhere.
        held_year: The held year.
        year: The year read elsewhere.

    Returns:
        What :func:`identity_mismatch` answers.
    """
    return identity_mismatch(held, held_year, [found], year, year_tolerance=0, year_required=True)


@pytest.mark.parametrize(
    ("held", "found"),
    [
        ("Tom et Jerry", "Tom & Jerry"),
        ("Tom & Jerry", "Tom and Jerry"),
        ("Tom and Jerry", "Tom et Jerry"),
        ("Friends [UNCUT]", "Friends"),
        ("The Office", "The Office (US)"),
        ("Dune (Director's Cut)", "Dune"),
    ],
)
def test_a_title_differing_only_in_form_names_the_held_film(held: str, found: str) -> None:
    """A conjunction written another way, or a bracketed qualifier, does not make another film."""
    assert _mismatch(held, found) is None


@pytest.mark.parametrize(
    ("held", "found"),
    [
        ("Tom et Jerry", "Tom et Jerry 2"),
        ("Friends [UNCUT]", "Friends Reunion"),
        ("Blade Runner", "Blade Runner (2049)"),
        ("Rocky", "Rocky (II)"),
        ("Tom et Jerry", "Tom Jerry et Spike"),
        ("Dune", "(Arrakis) Dune"),
    ],
)
def test_another_film_is_still_refused(held: str, found: str) -> None:
    """A number in the brackets, another word, or brackets before the title stay distinct."""
    mismatch = _mismatch(held, found)
    assert mismatch is not None
    assert mismatch.field == "title"  # type: ignore[attr-defined]


def test_another_year_is_still_refused() -> None:
    """The loosened title never reaches a film of another year."""
    mismatch = _mismatch("The Office", "The Office (US)", held_year=2001, year=2005)
    assert mismatch is not None
    assert mismatch.field == "year"  # type: ignore[attr-defined]
