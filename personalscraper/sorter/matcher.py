"""Fuzzy directory matching for existing media folders.

Replaces FileMate's bidirectional token matcher with rapidfuzz WRatio,
which handles token reordering, partial matches, and varying string
lengths automatically. Uses media_processor for accent-insensitive
French title matching.

Used during the sorting step (matching against staging subdirs).
Scraping and dispatch steps use rapidfuzz directly for API title
and disk index matching.
"""

from __future__ import annotations

import re
from pathlib import Path

from personalscraper.conf.models.fuzzy import FuzzyMatchConfig

# The year a folder's name ends with: the work's own, whatever number its title holds (« 2012 (2009) »).
_YEAR_SUFFIX: re.Pattern[str] = re.compile(r"\(((?:19|20)\d{2})\)\s*$")
# Year pattern: 4-digit year in parentheses or standalone
_YEAR_PATTERN: re.Pattern[str] = re.compile(r"\b((?:19|20)\d{2})\b")


def _extract_year(name: str) -> int | None:
    """Extract a year (19xx/20xx) from a directory name.

    Args:
        name: Directory name, possibly containing a year.

    Returns:
        The year in brackets that ends the name, else the first it holds, or None if not found.
    """
    match = _YEAR_SUFFIX.search(name) or _YEAR_PATTERN.search(name)
    return int(match.group(1)) if match else None


def find_matching_directory(
    name: str,
    candidates: list[Path],
    respect_year: bool = True,
    threshold: float = 85.0,
    fuzzy_config: FuzzyMatchConfig | None = None,
) -> Path | None:
    """Find the best matching existing directory with anti-false-positive guards.

    Uses fuzzy_match_score() for accent-insensitive French title matching
    with three guards: year constraint (±1), length ratio, and adaptive
    threshold (all tunable via ``Config.fuzzy_match``).

    The threshold parameter is kept for backward compatibility but is
    overridden by fuzzy_match_score's adaptive threshold internally.

    Args:
        name: The cleaned media name to match (e.g. "The Matrix").
        candidates: List of existing directory paths to match against.
        respect_year: If True, year guard is active in fuzzy_match_score.
            If False, years are not passed to the guard function.
        threshold: Legacy parameter — overridden by adaptive threshold.
        fuzzy_config: Optional thresholds from ``Config.fuzzy_match``.
            Defaults applied when None.

    Returns:
        The Path of the best matching directory, or None if no match
        passes the guards.
    """
    from personalscraper.text_utils import fuzzy_match_score

    if not candidates:
        return None

    name_year = _extract_year(name) if respect_year else None

    best_score = 0.0
    best_candidate: Path | None = None

    for cand in candidates:
        cand_year = _extract_year(cand.name) if respect_year else None
        score = fuzzy_match_score(
            name,
            cand.name,
            query_year=name_year,
            candidate_year=cand_year,
            config=fuzzy_config,
        )
        if score is not None and score > best_score:
            best_score = score
            best_candidate = cand

    return best_candidate
