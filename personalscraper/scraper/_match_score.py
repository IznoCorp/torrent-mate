"""Shared scoring kernel for media title identification.

Confidence thresholds, the :class:`MatchResult` container, the rapidfuzz-based
scorers, and the candidate-building/best-of helpers shared by movie matching
(:mod:`personalscraper.scraper._match_movie`) and TV matching
(:mod:`personalscraper.scraper._match_tv`).

Combines rapidfuzz WRatio (title similarity) with year validation to score API
results against local media files. The media_processor from text_utils handles
French accent stripping via NFD decomposition — critical because rapidfuzz
default_process does NOT strip accents.

See docs/rapidfuzz-reference.md for scorer details.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace

from rapidfuzz import fuzz

from personalscraper.api._contracts import MediaType
from personalscraper.api.metadata._base import SearchResult
from personalscraper.scraper.decision_candidate import DecisionCandidate
from personalscraper.text_utils import media_processor

# Confidence thresholds
HIGH_CONFIDENCE = 0.8  # Auto-accept in automatic mode
LOW_CONFIDENCE = 0.5  # Skip in automatic mode (no match)
# Between LOW and HIGH: caller decides (skip in auto, prompt in interactive)

# When the runner-up candidate scores within this delta of the winner (and is
# itself >= LOW_CONFIDENCE), the auto-accepted match is ambiguous. Surfaced as a
# warning for operator visibility; does NOT change acceptance behaviour.
AMBIGUITY_DELTA = 0.05

# Maximum year difference for fallback matching when the initial search
# with year filter returns zero results. Remakes are typically 10-20+
# years apart, so a 5-year window is safe against false positives.
YEAR_FALLBACK_WINDOW = 5

#: The most a candidate scores when none of its titles IS the local one: under :data:`HIGH_CONFIDENCE`, so a
#: person is always asked. WRatio gives 0.855 to two titles that share one short word (« Demain a la Une » and
#: « Formula 1: Drive to Survive »), and an exact year added 0.10 more.
UNSURE_CEILING = 0.79

#: What the same title scores when the local year speaks against it: a remake, another programme's namesake.
_WRONG_YEAR_SCORE = 0.75

#: From how many votes, and how many times its namesake's, a title is the one meant.
_RENOWN_VOTES = 40
_RENOWN_TIMES = 20

#: What a film a year off scores beside its namesake of the exact year: under it by more than the ambiguity delta.
SET_ASIDE = 0.06

#: What a series that began before the stated year scores: set aside, it is still one that bears the title.
_BEGAN_BEFORE_SCORE = 0.87

#: What a better known film whose title holds the local one scores: level with it, and after it.
_LONGER_TITLE_SCORE = 0.97


#: From how many letters a title is told from a word or a number beside another one.
_TITLE_OF_ITS_OWN = 5


@dataclass
class MatchResult:
    """Result of matching a local media item to an API result.

    Attributes:
        api_id: Provider-specific media ID (TMDB or TVDB).
        api_title: Title from the API result.
        api_year: Release year from the API result.
        confidence: Match confidence score (0.0 to 1.0).
        source: Provider name ("tmdb" or "tvdb").
    """

    api_id: int
    api_title: str
    api_year: int | None
    confidence: float
    source: str


def score_match(
    local_title: str,
    local_year: int | None,
    api_title: str,
    api_year: int | None,
) -> float:
    """Score a match between local media and an API result.

    Combines title similarity (rapidfuzz WRatio, 0-100 scaled to 0.0-1.0)
    with year validation (bonus for exact match, penalty for mismatch).

    WRatio auto-selects the best strategy among ratio, token_sort,
    token_set, and partial ratios — weighted by string length ratio.

    Args:
        local_title: Title extracted from the local filename/folder.
        local_year: Year extracted from the local filename (None if absent).
        api_title: Title from the API result.
        api_year: Year from the API result (None if absent).

    Returns:
        Confidence score between 0.0 and 1.0.
    """
    # Title similarity via WRatio with accent-stripping processor
    title_score = (
        fuzz.WRatio(
            local_title,
            api_title,
            processor=media_processor,
        )
        / 100.0
    )

    # Year adjustment
    year_bonus = 0.0
    if local_year is not None and api_year is not None:
        year_diff = abs(local_year - api_year)
        if year_diff == 0:
            year_bonus = 0.1  # Exact year match
        elif year_diff == 1:
            year_bonus = 0.0  # Off by one — neutral (common for late-year releases)
        else:
            year_bonus = -0.15  # Different year — significant penalty

    # Clamp to [0.0, 1.0]
    return max(0.0, min(1.0, title_score + year_bonus))


# Tokens that carry no disambiguating weight when deciding whether one title is
# a strict content-expansion of another (articles / prepositions / conjunctions,
# EN + FR). Without dropping these, "The Matrix" vs "Matrix" would wrongly count
# as a superstring expansion.
_TITLE_NOISE_TOKENS = frozenset(
    {
        "the",
        "a",
        "an",
        "le",
        "la",
        "les",
        "l",
        "un",
        "une",
        "de",
        "des",
        "du",
        "of",
        "and",
        "et",
    }
)


def _significant_tokens(text: str) -> frozenset[str]:
    """Return the disambiguating tokens of a title.

    Normalises via media_processor (lowercase + accent strip) and drops
    articles/prepositions, leaving only content words.

    Args:
        text: Title to tokenise.

    Returns:
        Frozenset of significant (content) tokens.
    """
    return frozenset(tok for tok in media_processor(text).split() if tok and tok not in _TITLE_NOISE_TOKENS)


def _superstring_penalty(query: str, candidate: str) -> float:
    """Penalty (<= 0) when ``candidate`` is a strict content-expansion of ``query``.

    A candidate whose content words are a PROPER SUPERSET of the query's — a
    making-of ("The Making of X"), a sequel ("X 2"), an "X: Subtitle", or a
    prefixed work ("The Crow: <query>") — matches the query only by containment
    and should not outrank the exact title. The penalty scales with the number
    of extra content words and is capped, so a single-word subtitle is nudged
    while a far-expanded title is pushed down. It stays modest so a lone correct
    candidate is never dropped below the acceptance threshold by this alone.

    Returns 0.0 when the candidate is not a strict expansion (equal content, or
    disjoint/partial), so exact and clean localized matches are never penalised.

    Args:
        query: Local title being matched.
        candidate: Candidate API title.

    Returns:
        A penalty in [-0.20, 0.0].
    """
    q = _significant_tokens(query)
    c = _significant_tokens(candidate)
    if not q or q == c or not (q < c):
        return 0.0
    extra = len(c - q)
    return max(-0.20, -0.08 * extra)


_DEFAULT_MIN_LENGTH_RATIO: float = 0.40  # directional guard: query-too-short direction only;
# lower than FuzzyMatchConfig.min_length_ratio (0.67, bidirectional) because subject-query
# variants like "Prince Andrew" vs "Andrew: The Problem Prince" (ratio 0.50) are legit matches.


def _length_ratio_guard(query: str, api_title: str, min_ratio: float = _DEFAULT_MIN_LENGTH_RATIO) -> bool:
    """Return True when the query is too short relative to ``api_title``.

    Implements a DIRECTIONAL guard: only fires when the query title is much
    shorter than the API candidate title (the query-too-short direction).
    It must NOT fire when the local title is longer than the API title —
    that direction covers legit subtitle expansions like
    ``"The Hack sur ecoute"`` → ``"The Hack"`` or
    ``"Top Chef France"`` → ``"Top Chef"``.

    Uses ``media_processor`` (accent-stripping + lowercase) to normalise
    both strings before length comparison, matching the pre-processing done
    inside ``score_match``.

    Args:
        query: Local title extracted from the folder name.
        api_title: Candidate title from the API result (title, original_title, or alias).
        min_ratio: Minimum ``len(query) / len(api_title)`` ratio below which
            the candidate is rejected. Default 0.40 (lower than FuzzyMatchConfig's
            bidirectional 0.67 because subject-query variants like "Prince Andrew"
            vs "Andrew: The Problem Prince" sit at 0.50 and are legit matches).

    Returns:
        True if the guard fires (candidate should be rejected), False otherwise.
    """
    norm_query = media_processor(query)
    norm_api = media_processor(api_title)
    if not norm_query or not norm_api:
        # Empty after processing — cannot judge; don't reject
        return False
    # Directional: only reject when query is shorter than api_title
    if len(norm_query) >= len(norm_api):
        return False
    ratio = len(norm_query) / len(norm_api)
    return ratio < min_ratio


#: A country or a year in brackets closing a provider's title: it tells namesakes apart, it is no title word.
_QUALIFIER = re.compile(r"\s*\((?P<said>\d{4}|[A-Z]{2})\)\s*$")

#: The words two spellings of a title write or leave out (« Lilo & Stitch », « Lilo et Stitch »).
_LINK_TOKENS = frozenset({"and", "et"})


#: The Roman numerals no word is spelt as (« Men in Black II » is « Men in Black 2 »).
_ROMAN = {"ii": "2", "iii": "3", "iv": "4", "vi": "6", "vii": "7", "viii": "8", "ix": "9"}


def _title_key(title: str) -> str:
    """Reduce a title to what every spelling of it shares.

    Args:
        title: A title, local or a provider's.

    Returns:
        Its letters and digits: no accent, case, punctuation, space nor « and »; « Alien³ » is « Alien 3 », and
        « cœur » is « coeur ».
    """
    spelled = title.replace("$", "s").replace("œ", "oe").replace("Œ", "OE").replace("æ", "ae").replace("Æ", "AE")
    plain = "".join(
        f" {unicodedata.digit(c)}" if unicodedata.category(c) == "No" and c.isdigit() else c for c in spelled
    )
    words = (token for token in media_processor(plain).split() if token not in _LINK_TOKENS)
    return "".join(_ROMAN.get(word, word) for word in words)


def without_qualifier(title: str) -> str:
    """Return a title without the country or the year it closes with in brackets, as a search wants it.

    Args:
        title: A title.

    Returns:
        The bare title; the title itself when it closes with none.
    """
    return _QUALIFIER.sub("", title)


def _country_of(title: str) -> str | None:
    """Return the country a title closes with in brackets.

    Args:
        title: A title, local or a provider's.

    Returns:
        Its two letters, or ``None``.
    """
    found = _QUALIFIER.search(title)
    return found["said"] if found is not None and not found["said"].isdigit() else None


def is_same_title(local_title: str, api_title: str) -> bool:
    """Tell whether two titles are one, whatever the spelling: the only proof that needs no person.

    A release name loses accents, apostrophes and punctuation, never a word: « Breaking Band » is not
    « Breaking Bad », « The Making of Men in Black » is not « Men in Black ». The country or the year a provider
    adds in brackets is left out, unless the local title states a country: only a title stating it too is the same
    (« The Office (US) » is neither the British one nor a bare « The Office »).

    Args:
        local_title: The title read from the folder.
        api_title: One title, original title or alias of the candidate.

    Returns:
        ``True`` when they are the same.
    """
    country = _country_of(local_title)
    if country is not None and country != _country_of(api_title):
        return False
    wanted = _title_key(without_qualifier(local_title))
    return bool(wanted) and wanted in {_title_key(api_title), _title_key(without_qualifier(api_title))}


def _is_two_titles(local_title: str, titles: Sequence[str]) -> bool:
    """Tell whether the local title is two titles of one medium, one after the other, and nothing else.

    « Frieren Beyond Journeys End Sousou no Frieren » says the show twice.

    Args:
        local_title: The title read from the folder.
        titles: The candidate's titles.

    Returns:
        Whether it is. A title of a letter or two proves nothing beside another.
    """
    wanted = _title_key(local_title)
    keys = {key for key in map(_title_key, titles) if len(key) >= _TITLE_OF_ITS_OWN}
    return any(wanted.startswith(key) and wanted != key + key and wanted[len(key) :] in keys for key in keys)


def _same_title_score(local_year: int | None, result: SearchResult) -> float:
    """Score a candidate that bears the local title, by its year.

    Args:
        local_year: The year the folder states, ``None`` when it states none.
        result: The candidate.

    Returns:
        1.0 when the years agree within one or the folder states none; 0.87 for a series that began before the
        stated year, which is then the season's; under :data:`HIGH_CONFIDENCE` otherwise: a candidate with no
        year (an empty sheet at the provider), a film of another year, a series not yet begun.
    """
    if result.year is None:
        return _WRONG_YEAR_SCORE
    if local_year is None or abs(local_year - result.year) <= 1:
        return 1.0
    if result.media_type == MediaType.TV and result.year < local_year:
        return _BEGAN_BEFORE_SCORE
    return _WRONG_YEAR_SCORE


def outvotes(votes: int | None, other: int | None) -> bool:
    """Tell whether a title's namesake is so little known beside it that nobody means it.

    Args:
        votes: The votes TMDB holds for the first one.
        other: The namesake's, ``None`` when unknown.

    Returns:
        ``True`` from :data:`_RENOWN_VOTES` votes, and :data:`_RENOWN_TIMES` times the namesake's.
    """
    return (votes or 0) >= _RENOWN_VOTES and (votes or 0) >= _RENOWN_TIMES * (other or 0)


def _score_results(
    pairs: Iterable[tuple[str, SearchResult]], year: int | None, local_title: str | None = None
) -> list[tuple[float, SearchResult]]:
    """Score every candidate, then set the namesakes against one another.

    « The Flash » of 2023 and the one of 2022 both bear the title, and one year apart is no contradiction (a film
    comes out a year later elsewhere). The exact year decides when that film has at least as many votes; otherwise
    both stand level and a person is asked. Two films of that very year stand level too, unless one is unknown
    beside the other (:func:`outvotes`). TVDB gives no votes: there, the exact year decides over the namesake TVDB
    itself tells apart in its title (« Caméra Café » of 2001 over « Caméra café (CA) » of 2002). A show begun the
    year after stands level with an older namesake: « Family Business 2021 » may be a season of the one of 2019.

    Without a year, no film is taken on its title when a better known one's holds it: « Le Temple du Soleil »
    may be « Tintin et le Temple du Soleil » as well as the lesser known film that bears it alone. The two are
    level, and a follow of either names it. Several films of one title stay level: the one just released has few
    votes yet.

    Args:
        pairs: ``(query title, candidate)``.
        year: The local year, ``None`` when the folder states none.
        local_title: The folder's own title, when some were searched by a part of it (« Rome » for « Les Secrets de
            Rome »): bearing that part is not bearing the title, and a person is asked.

    Returns:
        ``(score, candidate)`` in the order given.
    """
    pairs = list(pairs)

    def judged(title: str, result: SearchResult) -> float:
        """Score one candidate by the local title; by the part it was searched by, under the ceiling."""
        score = _score_result(title, year, result)
        if local_title is None or local_title == title:
            return score
        return max(_score_result(local_title, year, result), min(score, UNSURE_CEILING))

    scored = [(judged(title, result), result) for title, result in pairs]
    keys = {_title_key(without_qualifier(title)) for title, _ in pairs}
    if year is None:
        bearing = [r.vote_count or 0 for score, r in scored if score >= HIGH_CONFIDENCE]
        if not bearing:
            return scored
        return [
            (_LONGER_TITLE_SCORE, r)
            if score < HIGH_CONFIDENCE
            and (r.vote_count or 0) > max(bearing)
            and any(key in _title_key(r.title) for key in keys)
            else (score, r)
            for score, r in scored
        ]
    exact = [r for score, r in scored if score == 1.0 and r.year == year]
    if not exact and any(score == 1.0 and r.year == year + 1 and r.media_type == MediaType.TV for score, r in scored):
        # A show begun the year after was not released in the stated one; its older namesake may have been.
        scored = [(1.0 if score == _BEGAN_BEFORE_SCORE else score, r) for score, r in scored]
    votes = max((r.vote_count or 0 for r in exact), default=0)

    def borne(r: SearchResult) -> list[str]:
        """Give the names of ``r`` that are the local title, with the year or country each states."""
        return [
            name
            for name in (r.title, r.original_title, *r.aliases)
            if name and _title_key(without_qualifier(name)) in keys
        ]

    def gives_way(r: SearchResult) -> bool:
        """Tell whether the film or show of the exact year is the one meant, not ``r``."""
        if r.vote_count is None:
            return bool(exact) and r.year != year and all(without_qualifier(name) != name for name in borne(r))
        return votes > 0 and (r.vote_count <= votes if r.year != year else outvotes(votes, r.vote_count))

    return [(1.0 - SET_ASIDE, r) if score == 1.0 and gives_way(r) else (score, r) for score, r in scored]


def _score_result(
    local_title: str,
    local_year: int | None,
    result: SearchResult,
) -> float:  # french-ok: the docstring quotes a French title as its example
    """Score a SearchResult against a local title/year (matching-grade score).

    A candidate one of whose titles IS the local one (:func:`is_same_title`) is scored by its year alone; any
    other stays under :data:`HIGH_CONFIDENCE`, whatever it shares with it, and a person is asked.

    Refines the base WRatio+year :func:`score_match` with two signals, taking
    the best (score + superstring penalty) across the localized title and the
    original-language title:

    - **original_title**: an English-named folder ("The Frighteners") matches a
      localized TMDB/TVDB title ("Fantômes contre fantômes") poorly but the
      original_title exactly — so a localized result is not unfairly beaten.
    - **aliases**: a folder named with a translated/alternate title ("Murder
      Mindfully") matches a foreign-primary candidate ("Achtsam Morden") via one
      of its alias/translation titles (DEV #2). An alias equal to the local title counts as
      the title: two shows bearing it stand level, and a person is asked unless
      TMDB's votes leave no doubt.
    - **superstring penalty**: a content-expansion candidate (sequel, making-of,
      "X: Subtitle") is demoted so it does not outrank the exact title.

    Shared by movie and TV ranking so behaviour is uniform across providers.

    Args:
        local_title: Title extracted from the local folder.
        local_year: Year extracted from the local folder (None if absent).
        result: Candidate API search result.

    Returns:
        Confidence score in [0.0, 1.0].
    """
    titles = [result.title]
    if result.original_title and result.original_title != result.title:
        titles.append(result.original_title)
    titles.extend(alias for alias in result.aliases if alias and alias not in titles)
    if any(is_same_title(local_title, api_title) for api_title in titles) or _is_two_titles(local_title, titles):
        return _same_title_score(local_year, result)
    best = 0.0
    for api_title in titles:
        # Directional length-ratio guard: skip this candidate title when the
        # query is much shorter than api_title (e.g. "S03" vs "Glina. Nowy
        # rozdział", ratio 0.150).  The guard is NOT applied when the local
        # title is longer — that direction is legit (subtitle expansions).
        if _length_ratio_guard(local_title, api_title):
            continue
        scored = score_match(local_title, local_year, api_title, result.year) + _superstring_penalty(
            local_title, api_title
        )
        best = max(best, scored)
    # Brought under the ceiling in proportion, not cut at it: the likeliest stays the first a person is offered.
    if best <= LOW_CONFIDENCE:
        return best
    return LOW_CONFIDENCE + (best - LOW_CONFIDENCE) * (UNSURE_CEILING - LOW_CONFIDENCE) / (1.0 - LOW_CONFIDENCE)


def _filter_by_year_window(
    results: list[SearchResult],
    year: int,
    window: int = YEAR_FALLBACK_WINDOW,
) -> list[SearchResult]:
    """Filter search results to those within a year window of the expected year.

    Args:
        results: Raw TMDB search results.
        year: Expected release year.
        window: Maximum allowed year difference.

    Returns:
        Filtered results where abs(result.year - year) <= window.
    """
    return [r for r in results if r.year is not None and abs(r.year - year) <= window]


def _merge_results(
    primary: list[SearchResult],
    extra: list[SearchResult],
) -> list[SearchResult]:
    """Union two TMDB result lists, de-duplicating by provider_id.

    Primary results keep their order and precedence; extra results not already
    present (matched by provider_id) are appended. Used to merge year-filtered
    results with no-year window candidates, so a film excluded by TMDB's
    region-aware ``year=`` filter is still considered during ranking.

    Args:
        primary: First-priority results (e.g. year-filtered search).
        extra: Additional candidates to merge in (e.g. no-year window).

    Returns:
        Merged list with duplicates removed and primary order preserved.
    """
    seen = {r.provider_id for r in primary}
    return primary + [r for r in extra if r.provider_id not in seen]


def _results_to_candidates(
    results: Sequence[SearchResult | tuple[str, SearchResult]],
    local_title: str,
    local_year: int | None,
    *,
    limit: int = 5,
) -> list[DecisionCandidate]:
    """Score search results and return top-N candidates sorted by score desc.

    Deduplicates by ``provider_id`` (first occurrence wins), scores each
    result via :func:`_score_result`, and returns the top ``limit``
    candidates sorted by score descending, more when more bear the title (:func:`shown`).  Used by the detailed match
    variants to build the candidate list for the scrape-arbiter decision
    queue without additional API calls.

    Args:
        results: Search results from the provider, or each with the title it was searched by.
        local_title: Title extracted from the local folder.
        local_year: Year extracted from the local folder (None if absent).
        limit: Maximum number of candidates to return (default 5).

    Returns:
        Top-N candidates sorted by score descending.
    """
    scored: list[tuple[float, DecisionCandidate]] = []
    seen_ids: set[int] = set()

    pairs = ((local_title, one) if isinstance(one, SearchResult) else one for one in results)
    for score, r in _score_results(pairs, local_year, local_title):
        pid = int(r.provider_id) if r.provider_id.isdigit() else 0
        if pid in seen_ids or pid == 0:
            continue
        seen_ids.add(pid)

        candidate = DecisionCandidate(
            provider=r.provider,  # type: ignore[arg-type]  # "tmdb"|"tvdb" in practice
            provider_id=pid,
            title=r.display_title or r.title,
            year=r.year,
            score=score,
            poster_url=r.poster_url or None,
            overview=r.overview or None,
        )
        scored.append((score, candidate))

    scored.sort(key=lambda x: x[0], reverse=True)
    return [c for _, c in scored[: shown(scored, limit)]]


def shown(scored: Sequence[tuple[float, object]], limit: int = 5) -> int:
    """Tell how many of the ranked candidates a person is offered.

    Args:
        scored: ``(score, candidate)``, best first.
        limit: How many at least, when there are.

    Returns:
        ``limit``, or as many as bear the title: the one meant is never cut out of them.
    """
    return max(limit, sum(score >= HIGH_CONFIDENCE for score, _ in scored))


def alone_or_unsure(match: MatchResult | None, candidates: list[DecisionCandidate]) -> MatchResult | None:
    """Give a match to a caller that reads no candidate, under the threshold when another stands level with it.

    Args:
        match: The best match.
        candidates: The candidates, best first.

    Returns:
        The match; its confidence at :data:`UNSURE_CEILING` at most when a person would be asked which one is meant.
    """
    if match is None or len(candidates) < 2 or candidates[0].score - candidates[1].score >= AMBIGUITY_DELTA:
        return match
    return replace(match, confidence=min(match.confidence, UNSURE_CEILING))


def _result_to_match(result: SearchResult, score: float, source: str) -> MatchResult:
    """Build a :class:`MatchResult` from a scored :class:`SearchResult`.

    Collapses the per-candidate field extraction (``api_id``/``api_title``/
    ``api_year``) + ``MatchResult`` construction that the four best-of ranking
    loops (movie search, TVDB search, TMDB-TV single, TMDB-TV fallback) each
    repeated verbatim. The ``provider_id`` → ``api_id`` coercion mirrors the
    historical ``int(...) if ...isdigit() else 0`` guard for non-numeric ids.

    Args:
        result: Candidate API search result to wrap.
        score: Confidence score already computed for ``result``.
        source: Provider label recorded on the match ("tmdb" or "tvdb").

    Returns:
        A :class:`MatchResult` carrying ``result``'s identity and ``score``.
    """
    api_id = int(result.provider_id) if result.provider_id.isdigit() else 0
    return MatchResult(
        api_id=api_id,
        api_title=result.title,
        api_year=result.year,
        confidence=score,
        source=source,
    )


def _best_scored_match(
    pairs: Iterable[tuple[str, SearchResult]],
    year: int | None,
    source: str,
    local_title: str | None = None,
) -> MatchResult | None:
    """Return the highest-scoring :class:`MatchResult` over query/result pairs.

    Shared by the movie search (fixed query title) and the TMDB-for-TV path, which gives the per-variant
    ``(query_title, result)`` pairs of :func:`personalscraper.scraper._match_tv._tv_tmdb_candidates`. A candidate
    found by a part of the local title is ranked by that part, and never certain by it.

    Args:
        pairs: ``(query_title, result)`` candidates to rank. For a
            single-query search, pass ``((title, r) for r in results)``.
        year: Local year forwarded to :func:`_score_result` (None if absent).
        source: Provider label recorded on the winning match.
        local_title: The folder's own title (:func:`_score_results`).

    Returns:
        The best-scoring :class:`MatchResult`, or ``None`` when ``pairs`` is
        empty.
    """
    best_match: MatchResult | None = None
    best_score = -1.0
    for score, result in _score_results(pairs, year, local_title):
        if score > best_score:
            best_score = score
            best_match = _result_to_match(result, score, source)
    return best_match
