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

Two differences of FORM name the same title (row 962): a conjunction written « & », « et » or
« and », and a qualifier in brackets after the title (« Friends [UNCUT] », « The Office (US) »).
A bracket holding a number is never a qualifier: « Rocky (II) » is not « Rocky ».
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass

#: The restore compares two things WE wrote (the filed NFO and its row): v1 refuses what v0
#: refuses, so the years must be equal.
RESTORE_YEAR_TOLERANCE = 0

#: The rescrape compares our folder with an outside source whose release date moves (a festival
#: year, a late-December release): one year either way, as the matcher's fuzzy guard allows.
RESCRAPE_YEAR_TOLERANCE = 1


#: A bracketed group ending a title, after at least one character of title.
_TRAILING_QUALIFIER = re.compile(r"^(?P<title>.*\S)\s*[\[(](?P<inside>[^\[\]()]*)[\])]\s*$")

#: The conjunctions read as one word.
_CONJUNCTIONS = frozenset({"et", "and"})
_CONJUNCTION = "and"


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
    from personalscraper.acquire._filters import _covers_distinct  # noqa: PLC0415 — the sequel rule

    if held_year is None:
        if year_required:
            return IdentityMismatch("year", _text(year), "none")
    elif year is None or abs(year - held_year) > year_tolerance:
        return IdentityMismatch("year", _text(year), str(held_year))
    readable = [title.strip() for title in titles if title and title.strip()]
    # The two years compared above may be left out of a title (« Title (2019) » with year 2019);
    # any other year-like word stays distinct (row 861: « Title 2049 » is never « Title »).
    compared = frozenset(str(known) for known in (held_year, year) if known is not None)
    held_forms = _forms(held_title)
    for title in readable:
        for words in _forms(title):
            for held_words in held_forms:
                if _covers_distinct(held_words, words, compared) and _covers_distinct(words, held_words, compared):
                    return None
    return IdentityMismatch("title", readable[0] if readable else "none", held_title)


def same_under_another_title(
    mismatch: IdentityMismatch,
    held_title: str,
    held_year: int | None,
    known_titles: Callable[[], Sequence[str]],
) -> bool:
    """Tell whether a title that differs is another title of the very medium held (a translation).

    A provider answers one title, in the reader's language: « Planète Terre II » for the folder
    « Planet Earth II » the application filed itself. The provider is then asked every title it knows under that id,
    and one of them must name the held medium by the same rule: a sequel, or another film's id, still names nothing.
    A year that differs is never forgiven.

    Args:
        mismatch: The refusal of :func:`identity_mismatch`.
        held_title: The title of the medium we hold.
        held_year: Its year, already compared.
        known_titles: Reads every title the provider knows under the id; asked for a refused title only.

    Returns:
        ``True`` when one of those titles names the held medium.

    Raises:
        Exception: Whatever *known_titles* raises.
    """
    if mismatch.field != "title":
        return False
    titles = [str(title) for title in known_titles()]
    # The years were compared by the caller, whose tolerance is its own: only the titles are left to judge.
    return identity_mismatch(held_title, held_year, titles, held_year, year_tolerance=0, year_required=False) is None


def _words(text: str) -> list[str]:
    """Split a title into comparable words, « & », « et » and « and » read as one word.

    Args:
        text: A title, or a part of one.

    Returns:
        Its words (:func:`personalscraper.acquire._filters._title_words`), each conjunction as one.
    """
    from personalscraper.acquire._filters import _title_words  # noqa: PLC0415 — the sequel rule

    spelled = _title_words(text.replace("&", f" {_CONJUNCTION} "))
    return [_CONJUNCTION if word in _CONJUNCTIONS else word for word in spelled]


def _forms(title: str) -> list[list[str]]:
    """Give the word lists a title may be compared by: as written, and without its trailing qualifier.

    Args:
        title: A title.

    Returns:
        The title's comparable words, then the same without a bracketed group that ends it when
        that group holds words and no number. Empty lists are left out.
    """
    forms = [_words(title)]
    qualified = _TRAILING_QUALIFIER.match(title)
    if qualified is not None:
        inside = _words(qualified.group("inside"))
        if inside and not any(word.isdigit() for word in inside):
            forms.append(_words(qualified.group("title")))
    return [form for form in forms if form]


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
