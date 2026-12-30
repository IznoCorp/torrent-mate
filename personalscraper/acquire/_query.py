"""Tracker query construction for the acquire lobe (Follow D3 seam).

The query builder is consumed by the orchestrator's search chain, the
``grab --dry-run`` preview and the search-pass boundary, and it carries no
orchestrator state. ``orchestrator`` re-exports it, so callers keep their
historical import path.

HOW THE TRACKERS READ A TITLE, measured on 2026-12-28 with twenty read-only
searches on the four enabled trackers (hits per spelling):

===================================  =========  ===  ====  ===========
a French film named « d'Amelie »     draupnirr  v3x  c411  digitalcore
===================================  =========  ===  ====  ===========
apostrophe dropped (``dAmelie``)     0          1    9     12
apostrophe as a space (``d Amelie``) 1          16   10    13
as written (accents, ``d'``)        1          16   10    1
===================================  =========  ===  ====  ===========

(digitalcore, which holds no French, was asked « Ocean's Eleven ».) And
a French title holding « & », « : » and accents: as written 0 / 32 / 25, its
punctuation as spaces and its accents folded 7 / 34 / 25; « Fast & Furious » on
digitalcore 3 and 10. The spelling every tracker answers best is therefore the
one a release name is made of: plain letters, one space between words. The
glued apostrophe stays the second chance: C411 splits « 80's » into « 80 » and
« s » and finds nothing, where « 80s » finds the release (measured 2026-12-12).

Import direction: ``acquire/`` imports ``core/`` + stdlib only here.
"""

from __future__ import annotations

import re
import unicodedata
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from personalscraper.acquire.domain import WantedItem

#: The apostrophe forms: straight, typographic (left and right), modifier letter, grave and acute.
_QUERY_APOSTROPHES = re.compile("['\u2018\u2019\u02bc`\u00b4]")

#: A dollar standing for an « s » in a word (« pa$ », « Ke$ha »), never beside an amount (« $5 », « US$100 »).
DOLLAR_AS_S = re.compile(r"(?<=[^\W\d_])\$(?!\d)|\$(?=[^\W\d_])")

#: What is neither a letter, a digit nor a space: a release name writes a separator there.
_PUNCTUATION = re.compile(r"[^\w\s]|_")

#: The same, a hyphen between two words kept: the second spelling writes it as the title does.
_PUNCTUATION_BUT_HYPHENS = re.compile(r"(?!(?<=\w)-(?=\w))(?:[^\w\s]|_)")

#: The letters no decomposition opens, as a release name writes them.
_LIGATURES = str.maketrans(
    {"œ": "oe", "Œ": "OE", "æ": "ae", "Æ": "AE", "ß": "ss", "ø": "o", "Ø": "O"}
)  # french-ok: the characters folded, no text

#: A letter of the Latin script, accented or not: a release name is written in it.
_LATIN = re.compile(r"[A-Za-z\u00c0-\u024f]")

#: A run of whitespace, collapsed to one space once a sign became a space.
_WHITESPACE_RUN = re.compile(r"\s+")


#: The year a provider adds to a show's title that other shows bear: « Doctor Who (2005) ».
_SHOW_YEAR = re.compile(r"(?<=\S)\s*\(((?:19|20)\d{2})\)\s*$")


def show_year_of(titles: Sequence[str | None]) -> int | None:
    """Read the year a show's title carries to tell it from the other shows of that title.

    Args:
        titles: The show's known titles, empty entries ignored.

    Returns:
        The first one's; ``None`` for most shows, a year that is the title or part of it (« 1923 ») included.
    """
    found = (_SHOW_YEAR.search(one) for one in titles if one)
    return next((int(one[1]) for one in found if one is not None), None)


def undated_title(title: str) -> str:
    """Write a show's title without the year it carries (:func:`show_year_of`).

    Args:
        title: « Doctor Who (2005) ».

    Returns:
        « Doctor Who »; the title itself when it carries none.
    """
    return _SHOW_YEAR.sub("", title)


def _plain_letters(title: str) -> str:
    """Write a title's Latin letters without accent nor ligature; any other script is left as it is.

    A ``$`` inside a word is its « s », as the identity filter reads it: « pa$ » is released as ``Pas``.

    Args:
        title: The title.

    Returns:
        « Le Cœur a ses raisons d'été » → ``Le Coeur a ses raisons d'ete``.
    """
    letters: list[str] = []
    for letter in unicodedata.normalize("NFC", DOLLAR_AS_S.sub("s", title).translate(_LIGATURES)):
        base = unicodedata.normalize("NFD", letter)[0]
        letters.append(base if base.isascii() and base.isalpha() else letter)
    return "".join(letters)


def _spelled(title: str, punctuation: re.Pattern[str]) -> str:
    """Write a title as a release name does: plain letters, the punctuation given as spaces.

    Args:
        title: The title.
        punctuation: The signs to read as a space.

    Returns:
        The spelling; the title itself when nothing but signs is in it.
    """
    spelled = _WHITESPACE_RUN.sub(" ", punctuation.sub(" ", _QUERY_APOSTROPHES.sub(" ", _plain_letters(title)))).strip()
    return spelled or title


def build_search_query(item: WantedItem, title: str | None, year: int | None = None) -> str:
    """Build a tracker search query from a wanted item + resolved series title.

    This is the Follow D3 title-resolution seam. When the series ``title`` is
    known (resolved from the followed-series row), an episode query becomes
    ``"{title} SxxEyy"`` and a movie query becomes ``"{title} {year}"`` when the
    year is known (« Wicker 2026 » — narrows an ambiguous title so the trackers
    do not return every « Wicker* » film, #28) or ``"{title}"`` otherwise — the
    form the title-based trackers (c411, draupnirr) actually match. When ``title``
    is ``None`` (standalone item with no followed row, or a resolver miss), it
    falls back to the primary provider ID string — the legacy behavior, which
    finds nothing on title-based trackers but keeps the query non-empty.

    The title is spelled as the four trackers answer it best (the module's
    measures): apostrophes, hyphens, colons and every other sign as a space,
    accents and ligatures as plain letters.

    Args:
        item: The claimed wanted item (carries ``kind`` + ``season`` +
            ``episode`` + ``media_ref``).
        title: The resolved series/movie title, or ``None``.
        year: The movie's release year, or ``None`` — appended to a movie query
            to disambiguate the title (#28). Ignored for episodes.

    Returns:
        A non-empty query string.
    """
    if title:
        return _compose_query(item, _spelled(title, _PUNCTUATION), year)
    media_ref = item.media_ref
    if media_ref.tvdb_id is not None:
        return str(media_ref.tvdb_id)
    if media_ref.tmdb_id is not None:
        return str(media_ref.tmdb_id)
    return str(media_ref.imdb_id)


def _compose_query(item: WantedItem, title: str, year: int | None) -> str:
    """Append the episode / season marker or the movie year to an already spelled title.

    Args:
        item: The claimed wanted item (kind, season, episode).
        title: The title, spelled by the caller.
        year: The movie's release year, or ``None``.

    Returns:
        The query text.
    """
    if item.kind == "episode" and item.season is not None and item.episode is not None:
        return f"{title} S{item.season:02d}E{item.episode:02d}"
    if item.kind == "season" and item.season is not None:
        return f"{title} S{item.season:02d}"
    if year is not None:
        return f"{title} {year}"
    return title


def build_glued_search_query(item: WantedItem, title: str | None, year: int | None = None) -> str | None:
    """Build the second spelling of a title holding an apostrophe or a hyphen: glued, and as written.

    ``80's`` → ``80s`` and ``L'empire`` → ``Lempire``, the release names a spaced query
    misses on a tracker that matches whole words; ``Spider-Man`` keeps its hyphen, for
    one that reads it as a single word.

    Args:
        item: The claimed wanted item.
        title: The resolved title, or ``None``.
        year: The movie's release year, or ``None``.

    Returns:
        The query, or ``None`` when it would repeat :func:`build_search_query`'s, a
        wasted tracker call.
    """
    if not title:
        return None
    glued = _spelled(_QUERY_APOSTROPHES.sub("", title), _PUNCTUATION_BUT_HYPHENS)
    query = _compose_query(item, glued, year)
    return None if query == build_search_query(item, title, year) else query


def _in_another_script(title: str) -> bool:
    """Tell whether a title has letters and none is Latin (« 1917 » has none at all, and is searched as it is).

    Args:
        title: The title.

    Returns:
        ``True`` when no release name can carry it as it is written.
    """
    return any(char.isalpha() for char in title) and not _LATIN.search(title)


def search_spellings(
    item: WantedItem,
    title: str | None,
    original_title: str | None,
    year: int | None = None,
    *,
    other_titles: Callable[[], Sequence[str]] | None = None,
) -> list[tuple[str, str]]:
    """List, in order, the queries a search may send a tracker: at most two spellings of two titles.

    A SHOW'S TITLE THAT CARRIES ITS YEAR (« Doctor Who (2005) ») is asked without it first: that query is answered by
    the releases that state the year and by those that leave it out, where the year asked for hides the latter. The
    titles as they are come after, for a tracker whose answer was cut short by the other shows of the title. Any other
    title costs no query more.

    A tracker is sent the next one only while it answered nothing to take. The original title
    comes second because some trackers only match what the release NAME carries (#435). One in another script
    than the Latin is on no release's name (« ワンピース S23E25 » was asked of four trackers for nothing): the
    provider's first Latin title, the English one when it has one, is asked in its place.

    Args:
        item: The claimed wanted item.
        title: The display title, or ``None``.
        original_title: The original-language title, or ``None``.
        year: The movie's release year, or ``None``.
        other_titles: Reads the other titles the provider knows the medium by, English first; asked only for an
            original title in another script. ``None`` to ask nothing.

    Returns:
        ``(kind, query)`` pairs without repeat, ``kind`` one of ``first``,
        ``original_title``, ``dated`` and ``glued``.
    """
    with_years = (title, original_title) if item.kind in ("episode", "season") else ()
    dated = [("dated", build_search_query(item, one, year)) for one in with_years if one and show_year_of([one])]
    if dated:
        title = undated_title(title) if title else title
        original_title = undated_title(original_title) if original_title else original_title
    spellings = [("first", build_search_query(item, title, year))]
    if original_title and title and _in_another_script(original_title):
        known = other_titles() if other_titles is not None else ()
        original_title = next((one for one in known if _LATIN.search(one)), None)
    if original_title:
        spellings.append(("original_title", build_search_query(item, original_title, year)))
    spellings += dated
    for one in (title, original_title):
        glued = build_glued_search_query(item, one, year)
        if glued is not None:
            spellings.append(("glued", glued))
    kept: list[tuple[str, str]] = []
    for kind, query in spellings:
        if all(query.casefold() != sent.casefold() for _kind, sent in kept):
            kept.append((kind, query))
    return kept


__all__ = [
    "DOLLAR_AS_S",
    "build_glued_search_query",
    "build_search_query",
    "search_spellings",
    "show_year_of",
    "undated_title",
]
