"""Tracker query construction for the acquire lobe (Follow D3 seam).

Extracted from ``orchestrator.py`` verbatim (module-size ceiling): the query
builder is consumed by the orchestrator's search chain, the ``grab --dry-run``
preview and the search-pass boundary, and it carries no orchestrator state.
``orchestrator`` re-exports it, so callers keep their historical import path.

Import direction: ``acquire/`` imports ``core/`` + stdlib only here.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from personalscraper.acquire.domain import WantedItem

#: Apostrophe forms dropped from a tracker query: straight, typographic (left and
#: right), modifier letter, grave and acute. C411 splits a query word on an
#: apostrophe, so « Soixante 80's 2026 » looks for « 80 » + « s » and finds
#: nothing, while « Soixante 80s 2026 » finds the release; an elided word
#: (« L'empire » → « Lempire ») still matches (measured on C411, 2026-12-12).
_QUERY_APOSTROPHES = re.compile("['\u2018\u2019\u02bc`\u00b4]")

#: A run of whitespace, collapsed to one space once an apostrophe became a space.
_WHITESPACE_RUN = re.compile(r"\s+")


def build_search_query(item: "WantedItem", title: str | None, year: int | None = None) -> str:
    """Build a tracker search query from a wanted item + resolved series title.

    This is the Follow D3 title-resolution seam. When the series ``title`` is
    known (resolved from the followed-series row), an episode query becomes
    ``"{title} SxxEyy"`` and a movie query becomes ``"{title} {year}"`` when the
    year is known (« Wicker 2026 » — narrows an ambiguous title so the trackers
    do not return every « Wicker* » film, #28) or ``"{title}"`` otherwise — the
    form the title-based trackers (c411, tr4ker) actually match. When ``title``
    is ``None`` (standalone item with no followed row, or a resolver miss), it
    falls back to the primary provider ID string — the legacy behavior, which
    finds nothing on title-based trackers but keeps the query non-empty.

    The search chain calls it TWICE for a cross-language follow (#435): once
    with the display title, once — on a fruitless first attempt — with the
    original-language title.

    Apostrophes are dropped from the title (:data:`_QUERY_APOSTROPHES`): a
    tracker splits a word on them, so the query would never match a release
    name, which carries none.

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
        return _compose_query(item, _QUERY_APOSTROPHES.sub("", title), year)
    media_ref = item.media_ref
    if media_ref.tvdb_id is not None:
        return str(media_ref.tvdb_id)
    if media_ref.tmdb_id is not None:
        return str(media_ref.tmdb_id)
    return str(media_ref.imdb_id)


def _compose_query(item: "WantedItem", title: str, year: int | None) -> str:
    """Append the episode / season marker or the movie year to an already cleaned title.

    Args:
        item: The claimed wanted item (kind, season, episode).
        title: The title, apostrophes already handled by the caller.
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


def build_spaced_search_query(item: "WantedItem", title: str | None, year: int | None = None) -> str | None:
    """Build the second-chance query of a title that holds an apostrophe: the apostrophe as a space.

    :func:`build_search_query` drops the apostrophe, which suits ``L'empire`` →
    ``Lempire`` and ``80's`` → ``80s`` but not an elision a release spells
    ``D.un``: C411 answered « Au nom dun autre 2026 » with 1 hit (a ``Dun``
    spelling the identity guard leaves nothing to take from) and
    « Au nom d un autre 2026 » with 25, the ``Au.Nom.D.un.Autre.2026`` releases
    among them (measured 2026-12-16; ``Lempire`` and ``L empire`` both found
    25 and reached ``L.Empire.*``). The search chain therefore tries this form
    too, once everything before it left nothing to take.

    Args:
        item: The claimed wanted item.
        title: The resolved title, or ``None``.
        year: The movie's release year, or ``None``.

    Returns:
        The query, or ``None`` when the title holds no apostrophe (the query would
        repeat :func:`build_search_query`'s, a wasted tracker call).
    """
    if not title or not _QUERY_APOSTROPHES.search(title):
        return None
    spaced = _WHITESPACE_RUN.sub(" ", _QUERY_APOSTROPHES.sub(" ", title)).strip()
    query = _compose_query(item, spaced, year)
    first = _WHITESPACE_RUN.sub(" ", build_search_query(item, title, year)).strip()
    return None if query == first else query


__all__ = ["build_search_query", "build_spaced_search_query"]
