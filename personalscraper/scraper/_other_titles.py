"""The other titles a release may name a film or a show by.

A search shows a medium's French and original titles. A release may bear any other (« Spirited Away »), two at once
(« Frieren Beyond Journeys End Sousou no Frieren »), or two said apart (« Your Name AKA Kimi no Na wa »).
"""

from __future__ import annotations

import re
from dataclasses import replace
from typing import TYPE_CHECKING, Literal

from personalscraper.logger import get_logger
from personalscraper.scraper._match_score import HIGH_CONFIDENCE, MatchResult, _title_key

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from personalscraper.api.metadata._base import SearchResult
    from personalscraper.api.metadata.tmdb import TMDBClient
    from personalscraper.scraper.decision_candidate import DecisionCandidate

    Answer = tuple[MatchResult | None, list[DecisionCandidate]]

log = get_logger("confidence")

#: What says a second title follows.
_AKA = re.compile(r"\s+a\.?k\.?a\.?\s+", re.IGNORECASE)


def sides_of(title: str) -> list[str]:
    """Split « X AKA Y » into its titles.

    Args:
        title: The local title.

    Returns:
        Each side; empty for a title of one side.
    """
    sides = [side.strip(" -.") for side in _AKA.split(title)]
    return sides if len(sides) > 1 and all(map(_title_key, sides)) else []


def holds_title(title: str, result: SearchResult) -> bool:
    """Tell whether a title the search shows of a medium holds the local one, which is then why it was found.

    Args:
        title: The local title.
        result: The candidate.

    Returns:
        Whether one does.
    """
    key = _title_key(title)
    return any(key in _title_key(name) for name in (result.title, result.original_title, *result.aliases) if name)


def with_every_title(client: TMDBClient, kind: Literal["movie", "tv"], result: SearchResult) -> SearchResult:
    """Read every title TMDB knows a candidate by, in one call.

    Args:
        client: TMDB.
        kind: Whether it is a film or a show.
        result: The candidate.

    Returns:
        The candidate with them; itself when TMDB fails: the read only spares a question, which is then asked.
    """
    try:
        titles = tuple(client.titles_of(kind, int(result.provider_id)))
    except Exception as exc:  # noqa: BLE001 — without its other titles, a person is asked
        log.warning("match_other_titles_unread", tmdb_id=result.provider_id, error=str(exc), exc_info=True)
        return result
    return replace(result, aliases=tuple(dict.fromkeys((*result.aliases, *titles))))


def by_each_title(title: str, match_one: Callable[[str], Answer]) -> Answer:
    """Match a local title; each side of « X AKA Y » when the whole names nothing.

    Args:
        title: The local title.
        match_one: Matches one title.

    Returns:
        ``(best match, candidates)``.
    """
    whole = match_one(title)
    sides = sides_of(title)
    if not sides or (whole[0] is not None and whole[0].confidence >= HIGH_CONFIDENCE):
        return whole
    return agreed([match_one(side) for side in sides])


def agreed(answers: Sequence[Answer]) -> Answer:
    """Settle what the titles of one release name, each matched alone.

    Args:
        answers: One ``(best match, candidates)`` for each title.

    Returns:
        The one medium every title that is known names. Otherwise every candidate, best first, and the best match:
        two titles that name two media stand level, and a person is asked.
    """
    sure = [
        (match, candidates, {(c.provider, c.provider_id) for c in candidates if c.score >= HIGH_CONFIDENCE})
        for match, candidates in answers
        if match is not None and match.confidence >= HIGH_CONFIDENCE
    ]
    if len(sure) == 1:
        return sure[0][0], sure[0][1]
    both = set.intersection(*(ids for _, _, ids in sure)) if sure else set()
    if len(both) == 1:
        candidate = max((c for _, found, _ in sure for c in found if (c.provider, c.provider_id) in both), key=_score)
        return (
            MatchResult(candidate.provider_id, candidate.title, candidate.year, candidate.score, candidate.provider),
            [candidate],
        )
    best: dict[tuple[str, int], DecisionCandidate] = {}
    for one in sorted((c for _, found in answers for c in found), key=_score, reverse=True):
        best.setdefault((one.provider, one.provider_id), one)
    matches = [match for match, _ in answers if match is not None]
    return max(matches, key=lambda match: match.confidence, default=None), list(best.values())


def _score(candidate: DecisionCandidate) -> float:
    """Give a candidate's score, to rank by."""
    return candidate.score
