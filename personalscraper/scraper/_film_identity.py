"""Tell whether a title and a year read elsewhere name the film (or show) we already hold.

One comparison for every path that hands a folder the identity of a film it read somewhere
else: the film restore (the filed NFO against its ``media_item`` row) and the library rescrape
(the provider's answer for a stored id against the folder). Both then write that identity into
a folder the dispatch or the library trusts, so a film that is not the one we hold must be
refused before anything is written.

The title is compared by the sequel rule of the acquisition's movie guard
(:func:`personalscraper.acquire._filters._names_title_word_for_word`, torrent-mate#1448): every
distinct word, numbers included, must be on both sides, so « Title » never passes for
« Title 2 ». The year tolerance is the caller's: it depends on what is compared.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

#: The restore compares two things WE wrote (the filed NFO and its row): v1 refuses what v0
#: refuses, so the years must be equal.
RESTORE_YEAR_TOLERANCE = 0

#: The rescrape compares our folder with an outside source whose release date moves (a festival
#: year, a late-December release): one year either way, as the matcher's fuzzy guard allows.
RESCRAPE_YEAR_TOLERANCE = 1


@dataclass(frozen=True)
class IdentityMismatch:
    """Why the title and year read elsewhere do not name the held film.

    Attributes:
        field: ``"year"`` or ``"title"``.
        found: What was read elsewhere (``"none"`` when absent).
        expected: What the held film carries (``"none"`` when absent).
    """

    field: str
    found: str
    expected: str


def identity_mismatch(
    held_title: str,
    held_year: int | None,
    titles: Sequence[str | None],
    year: int | None,
    *,
    year_tolerance: int,
    year_required: bool,
) -> IdentityMismatch | None:
    """Compare a title and a year read elsewhere with the held film's, the year first.

    Args:
        held_title: The title of the film we hold (its row, its folder).
        held_year: Its year, ``None`` when unknown.
        titles: The titles read elsewhere (title, original title); blank ones are ignored.
        year: The year read elsewhere, ``None`` when absent or unreadable.
        year_tolerance: The largest year difference that still names the film.
        year_required: ``True`` when an unknown held year proves nothing (refused); ``False``
            when it leaves the title alone to decide (a folder named with no year).

    Returns:
        ``None`` when the title and the year name the held film, else the first mismatch.
    """
    from personalscraper.acquire._filters import _covers_distinct, _title_words  # noqa: PLC0415 — the sequel rule

    if held_year is None:
        if year_required:
            return IdentityMismatch("year", _text(year), "none")
    elif year is None or abs(year - held_year) > year_tolerance:
        return IdentityMismatch("year", _text(year), str(held_year))
    readable = [title.strip() for title in titles if title and title.strip()]
    held_words = _title_words(held_title)
    # The two years compared above may be left out of a title (« Title (2019) » with year 2019);
    # any other year-like word stays distinct (row 861: « Title 2049 » is never « Title »).
    compared = frozenset(str(known) for known in (held_year, year) if known is not None)
    for title in readable:
        words = _title_words(title)
        if words and _covers_distinct(held_words, words, compared) and _covers_distinct(words, held_words, compared):
            return None
    return IdentityMismatch("title", readable[0] if readable else "none", held_title)


def parse_year(text: str | None) -> int | None:
    """Read a year from an NFO ``<year>`` or the head of a ``YYYY-MM-DD`` date.

    Args:
        text: The raw text, possibly blank or ``None``.

    Returns:
        The four-digit year, ``None`` when the text does not start with one.
    """
    head = (text or "").strip()[:4]
    return int(head) if len(head) == 4 and head.isdigit() else None


def _text(year: int | None) -> str:
    """Spell a year for a mismatch reason.

    Args:
        year: The year, possibly ``None``.

    Returns:
        The year's digits, or ``"none"``.
    """
    return "none" if year is None else str(year)
