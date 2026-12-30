"""Relevance ranking for the interactive media search.

This module answers a different question from the scrape matcher
(:mod:`personalscraper.scraper._match_score` and friends), and the distinction is
the whole reason it exists.

The scrape matcher decides **identity**: "is this release folder the same media as
this API result?". A folder name is a complete title, so a candidate whose title is
far longer than the query is evidence of a WRONG match — hence the length-ratio
guard and the superstring penalty, which are correct there, and the rule that only
the same title is certain.

This module decides **relevance**: "which media does this keyword mean?". An operator
types a short prefix precisely because they want the longer title back. Applying the
scrape guards here produced the defect diagnosed on 2026-08-05: 'monarch' scored
*Monarch: Legacy of Monsters* at exactly 0.000 (the guard skipped the title outright)
and 'spiderman' did the same to *Spider-Man: Brand New Day*, while 63 of 81
candidates tied at zero and the truncation to five discarded the right answer.

So the guards are absent here by design, replaced by positive prefix/subset bonuses,
and the ranking additionally consults popularity and recency — the signals that
separate four identically-titled unknown films from the one the operator meant.

Nothing in this module is imported by the scrape path.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from personalscraper.api.metadata._base import SearchResult
from personalscraper.logger import get_logger
from personalscraper.scraper._match_tv import _exact_title_hits, _restore_french_elisions
from personalscraper.text_utils import media_processor

if TYPE_CHECKING:
    from personalscraper.api.metadata.tmdb import TMDBClient
    from personalscraper.api.metadata.tvdb import TVDBClient

log = get_logger("search_ranking")

# ── Scoring weights ───────────────────────────────────────────────────────────
# Calibrated against the golden set in tests/scraper/test_search_ranking.py — every
# change here must keep that set green. They sum to 1.0 so a score stays in [0, 1].
WEIGHT_TITLE = 0.55
WEIGHT_POPULARITY = 0.30
WEIGHT_RECENCY = 0.10
WEIGHT_EXACT = 0.05

# Positive signals replacing the scrape guards. A query that prefixes the candidate,
# or whose tokens are all present in it, is what a keyword search LOOKS like — the
# scrape path reads the same shape as evidence of a wrong match.
BONUS_PREFIX = 0.15
BONUS_TOKEN_SUBSET = 0.12

# AN EXACT TITLE COMES FIRST. « La Jetée » listed the Spanish show « El embarcadero », an alias of which is the title
# asked, before the film of that name; « dune » listed the third part before the film called « Dune ». The top quarter
# of the scale is theirs alone, the best known first; every other candidate is scored below it.
EXACT_LEAD = 0.25
#: An exact title leads when it is known: by its share of the lot's highest popularity, which measures the week, or by
#: the votes it gathered, which stay. The share alone left « Heat » (1995) under « Heated Rivalry », the series of the
#: month. Below both, the short title is an obscure namesake and the operator means the known one (« monarch »): the
#: captured namesakes hold 88 votes at most, the media meant above a thousand.
EXACT_KNOWN_SHARE = 0.3
EXACT_KNOWN_VOTES = 300
#: What a provider adds after a title to tell namesakes apart: « The Office (US) », « Shogun (2024) ».
_DISAMBIGUATOR = re.compile(r"\s*\([^()]*\)\s*$")

#: Age past which the recency component contributes nothing. Wide on purpose: a
#: 40-year-old classic should still be findable, just not boosted.
RECENCY_HORIZON_YEARS = 40


@dataclass(frozen=True)
class RankedResult:
    """A search result with its relevance score.

    Attributes:
        result: The provider search result, unmodified.
        score: Relevance score in [0.0, 1.0], higher is better.
    """

    result: SearchResult
    score: float


def _candidate_titles(result: SearchResult) -> list[str]:
    """Collect every title a query could legitimately match against.

    The localised title is not always the one the operator typed: a Hangul query
    matches '기생충' through ``original_title`` while the display title reads
    'Parasite'.

    Args:
        result: The provider search result.

    Returns:
        Non-empty titles: display, original, then aliases, de-duplicated.
    """
    titles = [result.title]
    if result.original_title and result.original_title not in titles:
        titles.append(result.original_title)
    titles.extend(alias for alias in result.aliases if alias and alias not in titles)
    return [t for t in titles if t]


def _title_similarity(query: str, result: SearchResult) -> float:
    """Best title similarity across the candidate's titles, with prefix bonuses.

    Deliberately has NO length-ratio guard and NO superstring penalty: both are
    correct for scrape identity and wrong for keyword retrieval (see module
    docstring).

    Args:
        query: The raw operator query.
        result: The candidate.

    Returns:
        Similarity in [0.0, 1.0].
    """
    # Imported here rather than at module scope so this module stays independent of
    # rapidfuzz's import cost for callers that only need the dataclass.
    from rapidfuzz import fuzz

    normalised_query = media_processor(query)
    if not normalised_query:
        return 0.0
    query_tokens = set(normalised_query.split())
    query_squashed = normalised_query.replace(" ", "")

    best = 0.0
    for title in _candidate_titles(result):
        normalised_title = media_processor(title)
        if not normalised_title:
            continue
        score = fuzz.WRatio(normalised_query, normalised_title) / 100.0

        bonus = 0.0
        if normalised_title.startswith(normalised_query):
            bonus = BONUS_PREFIX
        elif normalised_title.replace(" ", "").startswith(query_squashed):
            # 'spiderman' vs 'spider man': the same words, typed without the space.
            bonus = BONUS_PREFIX
        elif query_tokens and query_tokens <= set(normalised_title.split()):
            bonus = BONUS_TOKEN_SUBSET

        best = max(best, min(1.0, score + bonus))
    return best


def _popularity_component(result: SearchResult, log_max: float) -> float:
    """Normalise a provider popularity onto [0.0, 1.0].

    Logarithmic on purpose: TMDB popularities span three orders of magnitude
    (1990.6 for a current blockbuster against 0.31 for an obscure entry in the same
    result set), so a linear normalisation would flatten every non-blockbuster to
    approximately zero and hand the ranking entirely to one candidate.

    Args:
        result: The candidate.
        log_max: ``log1p`` of the highest popularity in the lot, or 0.0 when the
            whole lot lacks the signal (TVDB search carries none).

    Returns:
        Normalised popularity, or a neutral 0.0 when unknown.
    """
    if log_max <= 0.0 or result.popularity is None or result.popularity <= 0.0:
        return 0.0
    return min(1.0, math.log1p(result.popularity) / log_max)


def _recency_component(result: SearchResult, now_year: int) -> float:
    """Score how recent a candidate is, on [0.0, 1.0].

    Args:
        result: The candidate.
        now_year: The reference year (injected — never read from the clock, so the
            golden set cannot rot as the wall clock moves).

    Returns:
        1.0 for the current year, decaying to 0.0 at RECENCY_HORIZON_YEARS.
    """
    if result.year is None:
        return 0.0
    age = now_year - result.year
    if age < 0:
        # An announced-but-unreleased title is as current as it gets.
        return 1.0
    return max(0.0, 1.0 - age / RECENCY_HORIZON_YEARS)


def _exact_title_component(query: str, result: SearchResult) -> float:
    """1.0 when the query IS one of the candidate's titles, else 0.0.

    Args:
        query: The raw operator query.
        result: The candidate.

    Returns:
        1.0 on an exact normalised title match, otherwise 0.0.
    """
    normalised_query = media_processor(query)
    if not normalised_query:
        return 0.0
    return 1.0 if any(media_processor(t) == normalised_query for t in _candidate_titles(result)) else 0.0


def _bare(title: str) -> str:
    """A title without accents, punctuation, spaces nor case: « Mission: Impossible » is « mission impossible ».

    « spiderman », « spider man » and « Spider-Man » are one: the answer does not depend on how the title was typed.

    Args:
        title: The title.

    Returns:
        Its letters and digits.
    """
    return "".join(media_processor(title).split())


def _leads(query: str, result: SearchResult, popularity_max: float) -> bool:
    """Tell whether a candidate is called exactly what was typed, and is known enough to be the one meant.

    Its own titles only: an alias is how it is called elsewhere, and the screen does not show it.

    Args:
        query: The raw operator query.
        result: The candidate.
        popularity_max: The highest popularity in the lot, 0.0 when the lot lacks the signal.

    Returns:
        ``True`` when it goes before every candidate that is not.
    """
    asked = _bare(query)
    popular = popularity_max > 0.0 and (result.popularity or 0.0) >= EXACT_KNOWN_SHARE * popularity_max
    if not asked or not (popular or (result.vote_count or 0) >= EXACT_KNOWN_VOTES):
        return False
    named = [title for title in (result.title, result.original_title) if title]
    return any(asked in (_bare(title), _bare(_DISAMBIGUATOR.sub("", title))) for title in named)


def _clamp(value: float) -> float:
    """Bound a composite score to [0.0, 1.0].

    Needed because the year-agreement term is signed: without clamping, a
    disagreeing year could push a weak candidate below zero and re-create the
    zero-score tie block this module exists to eliminate.

    Args:
        value: The raw composite score.

    Returns:
        The value bounded to [0.0, 1.0].
    """
    return max(0.0, min(1.0, value))


def _year_agreement(result: SearchResult, query_year: int | None) -> float:
    """Adjustment in [-0.15, +0.15] for how well the candidate's year matches.

    Only the resolution deck supplies a year (it reads one off the release folder);
    the acquisition search passes None and this term vanishes. Unlike the scrape
    matcher's year handling, a mismatch DEMOTES rather than rejects — a keyword
    search must still be able to surface a remake the operator did not expect.

    Args:
        result: The candidate.
        query_year: The year the caller is looking for, or None.

    Returns:
        A signed adjustment; 0.0 when either year is unknown.
    """
    if query_year is None or result.year is None:
        return 0.0
    delta = abs(result.year - query_year)
    if delta == 0:
        return 0.15
    if delta <= 1:
        # Late-year releases routinely straddle a year boundary between regions.
        return 0.0
    return -0.15


def rank_search_results(
    query: str,
    results: list[SearchResult],
    *,
    kind: str,
    now_year: int,
    query_year: int | None = None,
) -> list[RankedResult]:
    """Rank provider search results by relevance to an operator query.

    Reorders; never drops. Truncation to a page is the caller's decision, so the
    caller can report an honest total (a search that silently discards candidates
    tells the operator they have seen everything when they have not).

    Args:
        query: The raw operator query.
        results: Provider search results, in provider order.
        kind: ``"movie"`` or ``"tv"`` — carried for the caller's tagging; the score
            itself is kind-agnostic.
        now_year: Reference year for the recency component.
        query_year: Year the caller is looking for, when known (the resolution deck
            reads one off the release folder). Agreement boosts, disagreement
            demotes — it never rejects.

    Returns:
        Every input result, wrapped with its score, best first. Ties keep provider
        order (the sort is stable), which is the least surprising fallback.
    """
    del kind  # Scoring is kind-agnostic; the parameter documents the caller's intent.
    if not results:
        return []

    popularities = [r.popularity for r in results if r.popularity is not None and r.popularity > 0.0]
    popularity_max = max(popularities, default=0.0)
    log_max = math.log1p(popularity_max)

    scored = [
        RankedResult(
            result=result,
            score=_clamp(
                WEIGHT_TITLE * _title_similarity(query, result)
                + WEIGHT_POPULARITY * _popularity_component(result, log_max)
                + WEIGHT_RECENCY * _recency_component(result, now_year)
                + WEIGHT_EXACT * _exact_title_component(query, result)
                + _year_agreement(result, query_year)
            ),
        )
        for result in results
    ]
    # A year asked already tells the namesakes apart, and its caller shows the plain score.
    leading = [query_year is None and _leads(query, item.result, popularity_max) for item in scored]
    if any(leading):
        scored = [
            replace(
                item,
                score=1.0 - EXACT_LEAD * (1.0 - _popularity_component(item.result, log_max))
                if leads
                else (1.0 - EXACT_LEAD) * item.score,
            )
            for item, leads in zip(scored, leading, strict=True)
        ]
    order = sorted(zip(scored, leading, strict=True), key=lambda one: (one[0].score, one[1]), reverse=True)
    return [item for item, _leads_it in order]


def _correlation_keys(result: SearchResult) -> list[str]:
    """Build the keys under which a TV result can be recognised across providers.

    Two keys, in decreasing order of trust:

    - the TMDB id the row names via ``external_ids`` (TVDB search publishes it
      inline, so correlating costs no extra API call);
    - normalised title + year, the fallback for the ~20% of live TVDB rows that
      carry no ``remote_ids``.

    Args:
        result: The candidate.

    Returns:
        Correlation keys, most trustworthy first.
    """
    keys: list[str] = []
    tmdb_id = result.external_ids.get("tmdb") if result.external_ids else None
    if result.provider == "tmdb":
        tmdb_id = result.provider_id
    if tmdb_id:
        keys.append(f"tmdb:{tmdb_id}")
    title = media_processor(result.title)
    if title and result.year is not None:
        keys.append(f"title:{title}:{result.year}")
    return keys


def merge_tv_results(
    tvdb_results: list[SearchResult],
    tmdb_results: list[SearchResult],
) -> list[SearchResult]:
    """Merge TVDB and TMDB TV search results into one candidate set.

    The scrape path consults TMDB for a show only when TVDB is entirely silent, and
    TVDB counts as "speaking" as soon as it returns any row at all — even one
    scoring zero. For identification that rule is right (TVDB is canonical). For a
    SEARCH it is what hid the answer: on 'monarch', one junk TVDB row was enough to
    suppress TMDB, which ranked the wanted show first.

    So the search merges both. TVDB keeps the identity, because the follow id must
    remain the TVDB id (§5 — the media is scraped by the id chosen at add time),
    while TMDB contributes the popularity TVDB does not publish.

    A row that correlates with nothing is KEPT rather than dropped: an operator can
    arbitrate between two candidates on screen, but not between one and one that
    silently vanished.

    Args:
        tvdb_results: TVDB search results (may be empty).
        tmdb_results: TMDB TV search results (may be empty).

    Returns:
        Merged candidates: correlated pairs collapsed onto the TVDB row enriched
        with TMDB's popularity, then the TMDB rows TVDB did not know.
    """
    merged: list[SearchResult] = []
    tmdb_by_key: dict[str, SearchResult] = {}
    for candidate in tmdb_results:
        for key in _correlation_keys(candidate):
            tmdb_by_key.setdefault(key, candidate)

    consumed: set[str] = set()
    for tvdb_row in tvdb_results:
        match: SearchResult | None = None
        for key in _correlation_keys(tvdb_row):
            found = tmdb_by_key.get(key)
            if found is not None:
                match = found
                break
        if match is None:
            merged.append(tvdb_row)
            continue
        consumed.add(match.provider_id)
        # Graft ONLY the signals TVDB lacks. Identity, title and artwork stay TVDB's.
        merged.append(
            replace(
                tvdb_row,
                popularity=match.popularity,
                vote_count=match.vote_count,
                overview=tvdb_row.overview or match.overview,
                external_ids={**match.external_ids, **tvdb_row.external_ids, "tmdb": match.provider_id},
            )
        )

    merged.extend(row for row in tmdb_results if row.provider_id not in consumed)
    return merged


#: The television providers :func:`gather_tv_candidates` asks.
_TV_PROVIDERS = 2


class TvProvidersFailed(Exception):
    """Both television providers raised: nobody could answer, which is not « nothing found ».

    Attributes:
        failures: What each provider raised, for a caller that tells a refused key from an outage.
    """

    def __init__(self, query: str, failures: tuple[BaseException, ...] = ()) -> None:
        """Keep the query and what each provider raised.

        Args:
            query: The query nobody answered.
            failures: What each provider raised.
        """
        super().__init__(query)
        self.failures = failures


def gather_tv_candidates(
    tvdb_client: TVDBClient,
    tmdb_client: TMDBClient,
    query: str,
    *,
    year: int | None = None,
    raise_when_all_fail: bool = False,
    failed: list[tuple[str, BaseException]] | None = None,
) -> list[SearchResult]:
    """Query both TV providers and merge, degrading when one of them fails.

    A search must not die because a provider coughs: whichever side answers is
    served. But the failure is LOGGED rather than swallowed (§8, nothing in
    silence) — a search quietly running on half its sources looks identical to a
    healthy one, and that is precisely how a degraded result set gets mistaken for
    the truth.

    Args:
        tvdb_client: Client exposing ``search_series(query, year)``.
        tmdb_client: Client exposing ``search_tv(query, year)``.
        query: The operator query.
        year: Optional year hint forwarded to both providers.
        raise_when_all_fail: When ``True``, both providers raising is a :class:`TvProvidersFailed`
            instead of an empty list, for a caller that must tell « unreachable » from « no
            match » (v1's search). ``False`` keeps the degrade-to-empty every other caller relies on.
        failed: Where each provider that raised is noted with what it raised, for a caller that
            says which side a degraded lot is missing; nothing is noted when ``None``.

    Returns:
        Merged candidates; empty only when BOTH providers yielded nothing.

    Raises:
        TvProvidersFailed: Both providers raised, and ``raise_when_all_fail`` is set.
    """
    tvdb_rows: list[SearchResult] = []
    tmdb_rows: list[SearchResult] = []
    failures: list[BaseException] = []
    try:
        tvdb_rows = list(tvdb_client.search_series(query, year))
        if not tvdb_rows:
            # TVDB finds nothing for ``L Institut`` yet the show for ``L'Institut``: retry once with
            # the French elisions restored, keeping only the rows that carry the typed title (the
            # same rule as the scrape matcher, ``match_tvshow_tvdb_detailed``).
            restored = _restore_french_elisions(query)
            if restored is not None:
                tvdb_rows = _exact_title_hits(list(tvdb_client.search_series(restored, year)), query)
    except Exception as exc:  # noqa: BLE001 — provider adapters raise a mixed bag
        failures.append(exc)
        if failed is not None:
            failed.append(("tvdb", exc))
        log.warning("search_tv_provider_degraded", provider="tvdb", query=query, error=str(exc))
    try:
        tmdb_rows = list(tmdb_client.search_tv(query, year))
    except Exception as exc:  # noqa: BLE001 — same contract
        failures.append(exc)
        if failed is not None:
            failed.append(("tmdb", exc))
        log.warning("search_tv_provider_degraded", provider="tmdb", query=query, error=str(exc))
    if raise_when_all_fail and len(failures) == _TV_PROVIDERS:
        raise TvProvidersFailed(query, tuple(failures))
    return merge_tv_results(tvdb_rows, tmdb_rows)
