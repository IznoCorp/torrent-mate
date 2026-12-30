"""Confidence scoring and matching for media title identification (public facade).

This module is the stable import surface for scraper matching. The
implementation is split across three cohesive modules:

- :mod:`personalscraper.scraper._match_score` — shared scoring kernel
  (thresholds, :class:`MatchResult`, ``score_match``/``_score_result``, the
  candidate-building + best-of ranking helpers).
- :mod:`personalscraper.scraper._match_movie` — movie matching against TMDB.
- :mod:`personalscraper.scraper._match_tv` — TV matching (TVDB primary, TMDB
  fallback) + episode-title retrieval.

Everything those modules expose is re-exported here so existing callers and
test suites keep importing (and monkeypatching) ``personalscraper.scraper.
confidence.<name>`` unchanged.

The media_processor from text_utils handles French accent stripping via NFD
decomposition — critical because rapidfuzz default_process does NOT strip
accents. See docs/rapidfuzz-reference.md for scorer details.
"""

from __future__ import annotations

from personalscraper.logger import get_logger
from personalscraper.scraper._match_movie import (
    _search_with_language,
    match_movie,
    match_movie_detailed,
)
from personalscraper.scraper._match_score import (
    AMBIGUITY_DELTA,
    HIGH_CONFIDENCE,
    LOW_CONFIDENCE,
    SET_ASIDE,
    YEAR_FALLBACK_WINDOW,
    MatchResult,
    _best_scored_match,
    _filter_by_year_window,
    _length_ratio_guard,
    _merge_results,
    _result_to_match,
    _results_to_candidates,
    _score_result,
    _significant_tokens,
    _superstring_penalty,
    score_match,
    without_qualifier,
)
from personalscraper.scraper._match_tv import (
    SEASON_VETO_BYPASS,
    _candidate_has_any_season,
    _match_tvshow_tmdb_detailed,
    _tv_fallback_title_variants,
    _tv_tmdb_candidates,
    match_tvshow,
    match_tvshow_detailed,
    match_tvshow_single,
    match_tvshow_through_tmdb,
    match_tvshow_tvdb,
    match_tvshow_tvdb_detailed,
)

log = get_logger("confidence")

__all__ = [
    # Thresholds / tuning constants
    "AMBIGUITY_DELTA",
    "HIGH_CONFIDENCE",
    "LOW_CONFIDENCE",
    "SET_ASIDE",
    "SEASON_VETO_BYPASS",
    "YEAR_FALLBACK_WINDOW",
    # Result container
    "MatchResult",
    # Shared scoring primitives
    "score_match",
    "without_qualifier",
    "_score_result",
    "_superstring_penalty",
    "_significant_tokens",
    "_length_ratio_guard",
    "_filter_by_year_window",
    "_merge_results",
    "_results_to_candidates",
    "_result_to_match",
    "_best_scored_match",
    # Movie matching
    "match_movie",
    "match_movie_detailed",
    "_search_with_language",
    # TV matching
    "match_tvshow",
    "match_tvshow_detailed",
    "match_tvshow_tvdb",
    "match_tvshow_tvdb_detailed",
    "match_tvshow_single",
    "match_tvshow_through_tmdb",
    "_match_tvshow_tmdb_detailed",
    "_tv_tmdb_candidates",
    "_tv_fallback_title_variants",
    "_candidate_has_any_season",
]
