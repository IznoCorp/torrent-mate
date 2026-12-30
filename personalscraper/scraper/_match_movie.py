"""Movie title matching against TMDB.

The movie side of the scraper's identification step: the language/year fallback
chain, the year-window merge that rescues films excluded by TMDB's region-aware
``year=`` filter, and the ranking that produces the best
:class:`~personalscraper.scraper._match_score.MatchResult` plus the top-N
:class:`~personalscraper.scraper.decision_candidate.DecisionCandidate` list for
the scrape-arbiter decision queue.

Scoring primitives live in :mod:`personalscraper.scraper._match_score`; TV
matching lives in :mod:`personalscraper.scraper._match_tv`.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from personalscraper.api.metadata._base import SearchResult
from personalscraper.logger import get_logger
from personalscraper.scraper._match_score import (
    AMBIGUITY_DELTA,
    HIGH_CONFIDENCE,
    LOW_CONFIDENCE,
    UNSURE_CEILING,
    MatchResult,
    _best_scored_match,
    _filter_by_year_window,
    _merge_results,
    _results_to_candidates,
    _score_results,
    alone_or_unsure,
)
from personalscraper.scraper._other_titles import by_each_title, holds_title, with_every_title
from personalscraper.scraper.decision_candidate import DecisionCandidate

if TYPE_CHECKING:
    from personalscraper.api.metadata.tmdb import TMDBClient

log = get_logger("confidence")


def _search_with_language(
    tmdb_client: TMDBClient,
    title: str,
    year: int | None,
    language: str,
) -> list[SearchResult]:
    """Search TMDB with an explicit language override.

    Args:
        tmdb_client: TMDBClient instance.
        title: Movie title.
        year: Optional release year.
        language: Language code (e.g. "fr-FR", "en-US").

    Returns:
        List of SearchResult items.
    """
    return tmdb_client.search_movie(title, year, language=language)


def _known_by_another_title(title: str, year: int | None, results: list[SearchResult]) -> SearchResult | None:
    """Choose the one film whose every title is worth a read, a search showing two of them only.

    TMDB finds a film by any of its titles (« Spirited Away », « The Intouchables ») and answers it under its French
    and its original one. A read is worth it in two cases: no film found bears the title, or the one that does came
    out a year off while a better known film of the exact year was found for no visible reason (« Beating Hearts » of
    2024 is « L'Amour ouf », not the short film of 2023). Without a year, nothing says which film is meant.

    Args:
        title: The local title.
        year: The local year.
        results: What TMDB answered.

    Returns:
        The best known film of the stated year, else of the year beside it; ``None`` when no read is worth it.
    """
    if year is None:
        return None
    scored = _score_results(((title, r) for r in results), year)
    bearing = [r for score, r in scored if score >= HIGH_CONFIDENCE]
    if any(r.year == year for r in bearing):
        return None
    known = max((r.vote_count or 0 for r in bearing), default=-1)
    near = [
        r
        for score, r in scored
        if score < HIGH_CONFIDENCE
        and r.year is not None
        and abs(r.year - year) <= (0 if bearing else 1)
        and (r.vote_count or 0) > known
        and not (bearing and holds_title(title, r))
    ]
    return max(near, key=lambda r: (r.year == year, r.vote_count or 0), default=None)


def match_movie_detailed(
    tmdb_client: TMDBClient,
    title: str,
    year: int | None,
) -> tuple[MatchResult | None, list[DecisionCandidate]]:
    """Match a film by its title; by each side of « X AKA Y » when the whole is no film's title.

    Args:
        tmdb_client: TMDBClient instance.
        title: Movie title from the local folder.
        year: Release year (None if not detected).

    Returns:
        ``(best match, candidates)``, as :func:`_match_one_title` gives them.
    """
    return by_each_title(title, lambda one: _match_one_title(tmdb_client, one, year))


def _match_one_title(
    tmdb_client: TMDBClient,
    title: str,
    year: int | None,
) -> tuple[MatchResult | None, list[DecisionCandidate]]:
    """Match a film by one title, returning the scored candidates.

    Same search chain and scoring as :func:`match_movie`, but additionally
    returns the top-5 scored candidates as :class:`DecisionCandidate`
    instances for the scrape-arbiter decision queue. One film at most is read
    again, for its other titles (:func:`_known_by_another_title`).

    Applies a chain of fallbacks when the initial search returns no results:
    1. fr-FR with year
    2. fr-FR without year (year window filter)
    3. en-US with year
    4. en-US without year (year window filter)

    Languages are read from the TMDB client configuration.

    Args:
        tmdb_client: TMDBClient instance.
        title: Movie title from the local folder.
        year: Release year (None if not detected).

    Returns:
        Tuple of (best :class:`MatchResult` or None, top-5
        :class:`DecisionCandidate` list).
    """
    # Read languages from the TMDB client config
    fr = getattr(tmdb_client, "_language", "fr-FR")
    en = getattr(tmdb_client, "_fallback_language", "en-US")

    results: list[SearchResult] = []
    fallback_event: str | None = None
    fallback_meta: dict[str, int | str] = {}

    # 1. Initial search: configured language + year (TMDB hard year filter)
    results = _search_with_language(tmdb_client, title, year, fr)

    # 1b. Year-window merge: TMDB's `year=` param matches ANY region's release
    #     date, so a film whose only release is off by a year from a
    #     similarly-titled film's *regional* release is silently excluded from
    #     the year-filtered results (e.g. "La Cité des Anges" with year=1997
    #     returned only "The Crow: City of Angels" 1996 — which has a 1997
    #     regional release — and excluded "City of Angels" 1998). When a year
    #     is present, always fetch the no-year candidates within the fallback
    #     window and merge them so the correct film survives to ranking, even
    #     when the year-filtered search already returned a (possibly wrong)
    #     result.
    if year is not None:
        windowed = _filter_by_year_window(_search_with_language(tmdb_client, title, None, fr), year)
        if windowed:
            before = len(results)
            results = _merge_results(results, windowed)
            if before == 0:
                # Year-filtered search found nothing; the window rescued it.
                fallback_event = "movie_match_year_fallback"
                fallback_meta = {"original_year": year}
            elif len(results) > before:
                # Year-filtered search returned results, but the window added
                # candidates that TMDB's year= filter had excluded.
                fallback_event = "movie_match_year_window_merged"
                fallback_meta = {
                    "original_year": year,
                    "added": len(results) - before,
                }

    # 3. Language fallback: fallback language + year
    if not results and en != fr:
        results = _search_with_language(tmdb_client, title, year, en)
        if results:
            fallback_event = "movie_match_language_fallback"
            fallback_meta = {"language": en}

    # 4. Year + language fallback: fallback language, no year filter
    if not results and year is not None and en != fr:
        no_year_candidates = _search_with_language(tmdb_client, title, None, en)
        results = _filter_by_year_window(no_year_candidates, year)
        if results:
            fallback_event = "movie_match_year_language_fallback"
            fallback_meta = {"original_year": year, "language": en}

    if not results:
        log.info("movie_no_tmdb_results", title=title, year=year)
        return None, []

    asked = _known_by_another_title(title, year, results)
    if asked is not None:
        read = with_every_title(tmdb_client, "movie", asked)
        results = [read if r is asked else r for r in results]

    best_match = _best_scored_match(((title, r) for r in results), year, "tmdb")

    if best_match:
        if fallback_event:
            log.info(
                fallback_event,
                title=title,
                confidence=round(best_match.confidence, 2),
                candidates_count=len(results),
                **fallback_meta,
            )
        log.info(
            "movie_tmdb_match",
            title=title,
            api_title=best_match.api_title,
            api_year=best_match.api_year,
            confidence=round(best_match.confidence, 2),
        )
        if best_match.confidence < LOW_CONFIDENCE:
            log.warning(
                "scraper.match.below_threshold",
                title=title,
                year=year,
                candidates_count=len(results),
                top_score=round(best_match.confidence, 2),
                source="tmdb",
            )
        elif len(results) > 1:
            # Ambiguity guard (observability only — no acceptance change).
            ranked = sorted((s for s, _ in _score_results(((title, r) for r in results), year)), reverse=True)
            if ranked[1] >= LOW_CONFIDENCE and ranked[0] - ranked[1] < AMBIGUITY_DELTA:
                log.warning(
                    "movie_match_ambiguous",
                    title=title,
                    top_score=round(ranked[0], 2),
                    runner_up=round(ranked[1], 2),
                    candidates_count=len(results),
                )

    candidates = _results_to_candidates(results, title, year)
    if asked is not None and best_match is not None and best_match.confidence >= HIGH_CONFIDENCE:
        if best_match.api_id != int(asked.provider_id):
            # The film of the exact year does not bear the title, or could not be read: which one is meant is asked.
            best_match = replace(best_match, confidence=UNSURE_CEILING)
            candidates = [c.model_copy(update={"score": min(c.score, UNSURE_CEILING)}) for c in candidates]
    return best_match, candidates


def match_movie(
    tmdb_client: TMDBClient,
    title: str,
    year: int | None,
) -> MatchResult | None:
    """Match a local movie against TMDB search results.

    Applies a chain of fallbacks when the initial search returns no results:
    1. fr-FR with year
    2. fr-FR without year (year window filter)
    3. en-US with year
    4. en-US without year (year window filter)

    Languages are read from the TMDB client configuration.

    Args:
        tmdb_client: TMDBClient instance.
        title: Movie title from the local folder.
        year: Release year (None if not detected).

    Returns:
        Best MatchResult, or None if no results found.
        Confidence threshold evaluation is left to the caller.
    """
    return alone_or_unsure(*match_movie_detailed(tmdb_client, title, year))
