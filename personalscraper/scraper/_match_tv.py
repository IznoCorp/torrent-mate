"""TV show title matching against TVDB (primary) and TMDB (fallback).

The TV side of the scraper's identification step. Strict project rule: TVDB is
the canonical source for TV shows, and TMDB never overrides a show TVDB names.
When TVDB holds no show of that title, TMDB says which one it is and TVDB is
asked again for it (:func:`match_tvshow_through_tmdb`). Adds content-aware season
disambiguation (a same-keyword spin-off with a short catalog cannot win a file
tagged with a season beyond its range) and the subject-only query variant for
French documentary localisations.

Scoring primitives live in :mod:`personalscraper.scraper._match_score`; movie
matching lives in :mod:`personalscraper.scraper._match_movie`.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection
from dataclasses import replace
from datetime import datetime
from typing import TYPE_CHECKING, cast

from personalscraper.api.metadata._base import SearchResult
from personalscraper.logger import get_logger
from personalscraper.scraper._match_score import (
    AMBIGUITY_DELTA,
    HIGH_CONFIDENCE,
    LOW_CONFIDENCE,
    SET_ASIDE,
    MatchResult,
    _best_scored_match,
    _filter_by_year_window,
    _merge_results,
    _result_to_match,
    _results_to_candidates,
    _score_result,
    _score_results,
    alone_or_unsure,
    is_same_title,
    outvotes,
    shown,
    without_qualifier,
)
from personalscraper.scraper._other_titles import by_each_title, with_every_title
from personalscraper.scraper.decision_candidate import DecisionCandidate
from personalscraper.text_utils import media_processor

if TYPE_CHECKING:
    from personalscraper.api.metadata.tmdb import TMDBClient
    from personalscraper.api.metadata.tvdb import TVDBClient

log = get_logger("confidence")

#: What a show without the folder's season loses to its namesake that has it: more than one set aside by its year,
#: for a follow of it is then a question, not an answer.
_LACKS_THE_SEASON = SET_ASIDE + 0.01

# Above this fuzzy score, the content-aware season veto in
# match_tvshow_tvdb is bypassed: a 0.95+ title match is treated as
# unambiguous when no other show bears it, even if the candidate's catalog does not cover the
# observed seasons (common for spin-offs whose releases mirror the
# main show's season numbering — e.g. S17 labels on a show with
# its own S01..S04 catalog).
SEASON_VETO_BYPASS = 0.95

_FRENCH_DOCUMENTARY_SUBJECT_RE = re.compile(
    # french-ok: matches French release titles
    r"^les?\s+secrets?\s+(?:du|de la|de l'|des|de)\s+(.+)$",
    re.IGNORECASE,
)


def _tv_fallback_title_variants(title: str) -> list[str]:
    """Return conservative alternate TMDB queries for TV documentary titles."""
    variants = [title]
    match = _FRENCH_DOCUMENTARY_SUBJECT_RE.match(title.strip())
    if match:
        subject = match.group(1).strip()
        if subject and media_processor(subject) != media_processor(title):
            variants.append(subject)
    return variants


#: A French elided article or pronoun left behind by a release name: the elision letter(s) as a
#: whole word, then a vowel or ``h`` (the sounds an elision happens before). ``\b`` keeps it to a
#: word start, so ``Aujourd Hui`` is untouched. ``s`` and ``t`` are left out on purpose: an English
#: possessive (``Grey s Anatomy``) must not become ``Grey'Anatomy``.
_FRENCH_ELISION_RE = re.compile(
    r"\b(l|d|j|m|n|c|qu|jusqu|lorsqu|puisqu)\s+(?=[aeiouyhàâäéèêëîïôöùûüœ])",  # french-ok: vowel class
    re.IGNORECASE,
)


def _restore_french_elisions(title: str) -> str | None:
    """Put the apostrophe back into a French title that lost it.

    A release name cannot carry an apostrophe (``L.Institut.S02E01``), so the folder title reaches
    the matcher as ``L Institut``. TVDB's ``/search`` indexes ``L'Institut`` as one token and
    returns nothing for the spaced form, while the same show is found by the apostrophe form.

    Args:
        title: Cleaned show title from the local folder.

    Returns:
        The title with its elisions restored (``L'Institut``), or ``None`` when there is nothing to
        restore.
    """
    restored = _FRENCH_ELISION_RE.sub(lambda m: f"{m.group(1)}'", title)
    return restored if restored != title else None


#: An English possessive or negation a release name left without its apostrophe (« Rosemary s Baby »,
#: « This World Can t Tear Me Down »).
_ENGLISH_APOSTROPHE_RE = re.compile(
    r"\b(?:(\w{2,}) (s)|((?:ca|do|wo|is|did|does|ai|could|would|should|are|was|were)n) (t))\b", re.I
)


def _restore_apostrophes(title: str) -> str | None:
    """Put back the apostrophes a release name took out of a title, French or English.

    Args:
        title: Cleaned show title from the local folder.

    Returns:
        The title with its apostrophes, or ``None`` when there is nothing to restore.
    """
    restored = _ENGLISH_APOSTROPHE_RE.sub(
        lambda m: f"{m[1] or m[3]}'{m[2] or m[4]}", _restore_french_elisions(title) or title
    )
    return restored if restored != title else None


def _exact_title_hits(results: list[SearchResult], title: str) -> list[SearchResult]:
    """Keep the results one of whose titles or aliases IS ``title`` once normalised.

    TVDB answers the restored-apostrophe query with a fuzzy list (26 rows for ``L'Institut``):
    most rows are noise whose aliases merely resemble the title. Only a candidate that carries the
    local title itself (title, original title or alias, compared through ``media_processor``,
    which reads the apostrophe as a space) is evidence the restoration found the right show.

    Args:
        results: TVDB search results for the restored query.
        title: The local (apostrophe-less) show title.

    Returns:
        The results with an exact normalised title or alias, in provider order.
    """
    wanted = media_processor(title)
    return [r for r in results if wanted in {media_processor(t) for t in (r.title, r.original_title, *r.aliases) if t}]


def _search_tvdb(tvdb_client: TVDBClient, title: str, year: int | None) -> list[SearchResult]:
    """Search TVDB for ``title``, merging the no-year candidates within the year window.

    TVDB's year filter (like TMDB's) can exclude the correct show when its first-air year differs
    by a year or two from a similarly-titled show's. When a year is present, the no-year
    candidates within the fallback window are fetched and merged so the right show survives to
    scoring. Same bug class as the movie path (fixed there first).

    Args:
        tvdb_client: TVDBClient instance.
        title: Query title.
        year: First air date year (None if not detected).

    Returns:
        The merged search results (empty when TVDB has none).
    """
    results: list[SearchResult] = tvdb_client.search_series(title, year)
    if year is not None:
        windowed = _filter_by_year_window(
            tvdb_client.search_series(title, None),
            year,
        )
        results = _merge_results(results, windowed)
    return results


def _aired_then(
    tvdb_client: TVDBClient, title: str, year: int | None, seasons: set[int] | None, results: list[SearchResult]
) -> list[SearchResult]:
    """Find the shows of the title whose season aired the year the release states, however long ago each began.

    « Top.Chef.2025.S16E01 » states its season's year, and the show began in 2010, out of the years searched. Only the
    provider's dates say so, and tell it from its namesake whose sixteenth season aired in 2019. The first season's
    year is the show's own, and nothing is looked for beside a show of the stated year that has the season.

    Args:
        tvdb_client: TVDBClient instance.
        title: Query title.
        year: The year stated, ``None`` when none is.
        seasons: The seasons of the folder.
        results: What the search by that year found.

    Returns:
        Them, begun before that year; none when TVDB does not date the season.
    """
    numbered = (seasons or set()) - {0}
    if year is None or not numbered or min(numbered) <= 1:
        return []
    begun_then = [one for one in _bearing(results, title) if one.year is not None and abs(one.year - year) <= 1]
    if any(_candidate_has_any_season(tvdb_client, _tvdb_id(one), numbered) is not False for one in begun_then):
        return []
    found: list[SearchResult] = []
    for one in _bearing(tvdb_client.search_series(title, None), title):
        if one.year is None or one.year >= year - 1 or not _tvdb_id(one):
            continue
        if _candidate_has_any_season(tvdb_client, _tvdb_id(one), numbered) is not True:
            continue
        try:
            dates = [
                episode.air_date or ""
                for season in sorted(numbered)
                for episode in tvdb_client.get_series_episodes(_tvdb_id(one), season).episodes
            ]
        except Exception as exc:  # noqa: BLE001 — a show TVDB does not date is not proposed, and a person is asked
            log.warning("show_tvdb_season_dates_failed", tvdb_id=one.provider_id, error=str(exc))
            continue
        if any(date[:4].isdigit() and abs(int(date[:4]) - year) <= 1 for date in dates):
            found.append(one)
    return found


def _tvdb_id(show: SearchResult) -> int:
    """Give a result's TVDB id.

    Args:
        show: The result.

    Returns:
        It, ``0`` when it is no number.
    """
    return int(show.provider_id) if show.provider_id.isdigit() else 0


def _bearing(results: list[SearchResult], title: str) -> list[SearchResult]:
    """Keep the results that bear a title (:func:`~personalscraper.scraper._match_score.is_same_title`).

    Args:
        results: What a provider answered.
        title: The title.

    Returns:
        Them, in order.
    """
    return [
        one
        for one in results
        if any(is_same_title(title, t) for t in (one.title, one.original_title, *one.aliases) if t)
    ]


def _candidate_has_any_season(
    tvdb_client: TVDBClient,
    tvdb_id: int,
    wanted_seasons: set[int],
) -> bool | None:
    """Tell whether a TVDB candidate's catalog covers any wanted season.

    Content-aware disambiguation: when several shows share a common keyword
    (e.g. "Top Chef"), the one whose catalog actually contains the seasons
    present in the local folder is almost certainly the right show. A 2016
    one-season spin-off cannot be the match for a file tagged S17.

    Args:
        tvdb_client: TVDBClient instance.
        tvdb_id: Candidate's TVDB series id.
        wanted_seasons: Seasons observed in the local folder. The specials (season 0) tell no
            show from another and are not counted.

    Returns:
        Whether at least one wanted season exists in the candidate's TVDB
        seasons list; ``None`` when TVDB did not answer: a transient failure
        proves nothing, for the candidate nor against its namesakes.
    """
    numbered = wanted_seasons - {0}
    if not numbered or tvdb_id <= 0:
        return True
    try:
        series = tvdb_client.get_series(tvdb_id)
    except Exception:  # noqa: BLE001 — transient fetch failure; don't veto on infra
        log.warning("show_tvdb_candidate_seasons_fetch_failed", tvdb_id=tvdb_id)
        return None
    # api-unify: get_series returns a typed MediaDetails whose ``seasons``
    # field is list[SeasonInfo]. The phase-27 TVDB parser populates each
    # entry from the raw extended response.
    available = {s.season_number for s in series.seasons if s.season_number > 0}
    if available and min(available) > 1900:
        # Seasons numbered by year (« Looney Tunes », from 1929) contradict no release's « S01 ».
        return True
    return bool(available & numbered)


def _told_apart_by_seasons(
    tvdb_client: TVDBClient,
    scored: list[tuple[float, MatchResult]],
    local_seasons: set[int],
    year: int | None,
    aired_then: frozenset[int] = frozenset(),
) -> list[tuple[float, MatchResult]]:
    """Read the seasons of the likely shows, and set aside those that contradict the folder's.

    A show whose title is near is left out when its catalog has none of the seasons: a one-season spin-off is not
    the match of a file tagged S17. The only show that bears the title stands whatever its catalog says: « Top Chef:
    Le Concours Parallèle » has S01 to S04, and its releases bear the main show's S17.

    Of several shows of one title, those that have the season come first (« Bluey » S03 is the one of 2018, not the
    one-season one of 1976); the others stay in sight, for a follow may name one. A person is asked when the year
    points to one and the seasons to another, and when TVDB does not say the seasons of one of them, unless one
    began the very year the name states and the folder holds its first season. Nobody is asked of a show whose season
    aired that year when the one begun then has no such season: the year is the season's.

    Args:
        tvdb_client: TVDBClient instance.
        scored: ``(score, match)``, best first.
        local_seasons: The seasons of the folder.
        year: The local year, ``None`` when the folder states none.
        aired_then: The shows whose season aired that year (:func:`_aired_then`).

    Returns:
        The candidates left, best first; ``scored`` itself when there is nothing to choose between.
    """
    viable = [(s, m) for s, m in scored if s >= LOW_CONFIDENCE]
    if len(viable) < 2:
        return scored
    # Every namesake is looked at: one left out would be dropped without a word (« The Office » has fifteen).
    looked = [one for i, one in enumerate(viable) if i < 5 or one[0] >= HIGH_CONFIDENCE]
    namesakes = [cand.api_id for score, cand in looked if score >= HIGH_CONFIDENCE]
    lone = namesakes[0] if len(namesakes) == 1 and looked[0][0] >= SEASON_VETO_BYPASS else None
    has = {
        cand.api_id: True if cand.api_id == lone else _candidate_has_any_season(tvdb_client, cand.api_id, local_seasons)
        for _, cand in looked
    }
    unread = any(has[one] is None for one in namesakes)
    told_apart = not unread and any(has[one] for one in namesakes)
    top, first = looked[0]
    # A first season is of the year its show began; a later one's year says nothing of it (« Vikings 2015 S03 »).
    begun_then = first.api_year == year and max(local_seasons, default=0) <= 1
    agree = bool(aired_then) or any(score == top and has[cand.api_id] for score, cand in looked)
    left: list[tuple[float, MatchResult]] = []
    for score, cand in looked:
        kept = score
        if score < HIGH_CONFIDENCE or len(namesakes) == 1:
            if has[cand.api_id] is False:
                log.info(
                    "show_tvdb_candidate_rejected_by_seasons",
                    tvdb_id=cand.api_id,
                    api_title=cand.api_title,
                    wanted_seasons=sorted(local_seasons),
                )
                continue
        elif cand.api_id in aired_then:
            kept = top
        elif told_apart and agree and not has[cand.api_id]:
            kept = max(HIGH_CONFIDENCE, round(score - _LACKS_THE_SEASON, 2))
        elif (told_apart and not agree and has[cand.api_id]) or (unread and not begun_then):
            kept = top
        left.append((kept, replace(cand, confidence=kept)))
    left.sort(key=lambda one: one[0], reverse=True)
    return left or scored


def match_tvshow_tvdb_detailed(
    tvdb_client: TVDBClient,
    title: str,
    year: int | None,
    local_seasons: set[int] | None = None,
) -> tuple[MatchResult | None, list[DecisionCandidate]]:
    """Match a show at TVDB by its title; by each side of « X AKA Y » when the whole is no show's title.

    Args:
        tvdb_client: TVDBClient instance.
        title: Show title from the local folder.
        year: First air date year (None if not detected).
        local_seasons: Season numbers observed in the folder's video files.

    Returns:
        ``(best match, candidates)``, as :func:`_match_tvdb_title` gives them.
    """
    return by_each_title(title, lambda one: _match_tvdb_title(tvdb_client, one, year, local_seasons))


def _match_tvdb_title(
    tvdb_client: TVDBClient,
    title: str,
    year: int | None,
    local_seasons: set[int] | None = None,
) -> tuple[MatchResult | None, list[DecisionCandidate]]:
    """Detailed variant of :func:`match_tvshow_tvdb` returning scored candidates.

    Same search, scoring, and content-aware season disambiguation as
    :func:`match_tvshow_tvdb`, but additionally returns the top-5 scored
    candidates as :class:`DecisionCandidate` instances.  Also emits the
    ``tvshow_match_ambiguous`` warning when the top two candidates are
    within ``AMBIGUITY_DELTA`` — the same ambiguity detection movies have
    via ``movie_match_ambiguous``.

    Args:
        tvdb_client: TVDBClient instance.
        title: Show title from the local folder.
        year: First air date year (None if not detected).
        local_seasons: Season numbers observed in the folder's video files
            (e.g. {17} for a folder containing S17E08). When provided and
            more than one candidate survives the score filter, candidates
            whose TVDB seasons don't intersect this set are rejected.

    Returns:
        Tuple of (best :class:`MatchResult` with source="tvdb" or None,
        top-5 :class:`DecisionCandidate` list).
    """
    query = without_qualifier(title)
    results = _search_tvdb(tvdb_client, query, year)
    restored: str | None = None
    if not any(r.year is not None for r in _exact_title_hits(results, query)):
        # TVDB tokenises ``L'Institut`` as one word and finds nothing for ``L Institut``. Retry
        # once with the elision apostrophes restored before declaring TVDB silent: a silent TVDB
        # hands a TVDB-canonical show to the TMDB fallback and its episodes a tmdb-only NFO. The
        # restored query returns TVDB's fuzzy list (26 rows for ``L'Institut``), so only a candidate
        # whose own title or alias IS the local title is kept: a noise show must never be
        # auto-accepted where TVDB used to be silent and TMDB answered.
        # The same retry when TVDB answered, but with no dated show of that title: noise, or an empty sheet.
        restored = _restore_apostrophes(query)
        if restored is not None:
            retried = _exact_title_hits(_search_tvdb(tvdb_client, restored, year), query)
            if retried:
                results = _merge_results(retried, results)
                log.info("show_tvdb_elision_retry", title=title, query=restored, results=len(results))
    aired_then = _aired_then(tvdb_client, restored or query, year, local_seasons, results)
    results = _merge_results(results, aired_then)
    if not results:
        log.info("show_no_tvdb_results", title=title, year=year, elision_query=restored)
        return None, []

    # Build lookup for poster/overview enrichment (no extra API calls).
    _sr_by_id: dict[int, SearchResult] = {}
    for r in results:
        pid = int(r.provider_id) if r.provider_id.isdigit() else 0
        if pid and pid not in _sr_by_id:
            _sr_by_id[pid] = r

    scored = [
        (score, _result_to_match(result, score, "tvdb"))
        for score, result in _score_results(((title, r) for r in results), year)
    ]
    scored.sort(key=lambda x: x[0], reverse=True)
    if local_seasons:
        scored = _told_apart_by_seasons(
            tvdb_client, scored, local_seasons, year, frozenset(_tvdb_id(one) for one in aired_then)
        )

    # Build candidates from post-filter scored list.
    candidates: list[DecisionCandidate] = []
    for score, match in scored[: shown(scored)]:
        sr = _sr_by_id.get(match.api_id)
        candidates.append(
            DecisionCandidate(
                provider="tvdb",
                provider_id=match.api_id,
                title=(sr.display_title if sr else "") or match.api_title,
                year=match.api_year,
                score=score,
                poster_url=sr.poster_url or None if sr else None,
                overview=sr.overview or None if sr else None,
            )
        )

    # TV ambiguity delta — same detection movies have (movie_match_ambiguous).
    if len(candidates) > 1:
        if candidates[1].score >= LOW_CONFIDENCE and candidates[0].score - candidates[1].score < AMBIGUITY_DELTA:
            log.warning(
                "tvshow_match_ambiguous",
                title=title,
                top_score=round(candidates[0].score, 2),
                runner_up=round(candidates[1].score, 2),
                candidates_count=len(candidates),
            )

    _, best_match = scored[0]
    if best_match is not None:
        log.info(
            "show_tvdb_match",
            title=title,
            api_title=best_match.api_title,
            api_year=best_match.api_year,
            confidence=round(best_match.confidence, 2),
        )
        # Warn early when the best candidate is below the acceptance threshold —
        # the caller will ultimately skip the item, but logging here captures
        # the candidates_count that the caller cannot see.
        if best_match.confidence < LOW_CONFIDENCE:
            log.warning(
                "scraper.match.below_threshold",
                title=title,
                year=year,
                candidates_count=len(results),
                top_score=round(best_match.confidence, 2),
                source="tvdb",
            )

    return best_match, candidates


def match_tvshow_tvdb(
    tvdb_client: TVDBClient,
    title: str,
    year: int | None,
    local_seasons: set[int] | None = None,
) -> MatchResult | None:
    """Match a local TV show against TVDB search results.

    TVDB is the primary provider for TV shows. Search results use
    snake_case fields and tvdb_id (string) as the identifier.

    When ``local_seasons`` is provided and the search returns multiple
    candidates above LOW_CONFIDENCE, candidates whose TVDB catalog does
    not overlap the local seasons are filtered out before picking the
    best score. This prevents a same-keyword spin-off (short catalog)
    from winning over the main show for a file tagged Sxx where xx is
    beyond the spin-off's range.

    Args:
        tvdb_client: TVDBClient instance.
        title: Show title from the local folder.
        year: First air date year (None if not detected).
        local_seasons: Season numbers observed in the folder's video files
            (e.g. {17} for a folder containing S17E08). When provided and
            more than one candidate survives the score filter, candidates
            whose TVDB seasons don't intersect this set are rejected.

    Returns:
        Best MatchResult with source="tvdb", or None if no results.
    """
    return match_tvshow_tvdb_detailed(tvdb_client, title, year, local_seasons=local_seasons)[0]


def _tv_tmdb_candidates(
    search_tv: Callable[[str, int | None], list[SearchResult]],
    title: str,
    year: int | None,
) -> list[tuple[str, SearchResult]]:
    """Collect ``(query_title, SearchResult)`` TMDB-TV candidates over title variants.

    Searches each conservative title variant (see
    :func:`_tv_fallback_title_variants`) with the year filter, then — when a year
    is present — merges the no-year candidates within the fallback window,
    de-duplicated by ``provider_id``. The no-year merge closes the same
    year-filter exclusion gap fixed for movies: TMDB's ``first_air_date_year``
    filter can hide the correct show when its first-air year differs by a year
    or two from a similarly-titled show's.

    Args:
        search_tv: The provider's ``search_tv(title, year)`` bound method.
        title: Local show title; the country it states is not searched, and is what the results are judged by.
        year: First-air year (None if absent).

    Returns:
        ``(local title, or the subject searched instead of it, result)`` pairs, de-duplicated by ``provider_id``.
    """
    out: list[tuple[str, SearchResult]] = []
    seen: set[str] = set()
    bare = without_qualifier(title)

    def _add(query_title: str, items: list[SearchResult]) -> None:
        for r in items:
            if r.provider_id not in seen:
                seen.add(r.provider_id)
                out.append((query_title, r))

    for query in _tv_fallback_title_variants(bare):
        _add(title if query == bare else query, search_tv(query, year))
    if year is not None:
        for query in _tv_fallback_title_variants(bare):
            _add(title if query == bare else query, _filter_by_year_window(search_tv(query, None), year))
    return out


def is_certain(match: MatchResult | None) -> bool:
    """Tell whether a match needs no person: some title of it is the local one, and the year agrees.

    Args:
        match: A match, or ``None``.

    Returns:
        ``True`` at :data:`HIGH_CONFIDENCE` and above.
    """
    return match is not None and match.confidence >= HIGH_CONFIDENCE


def _at_tvdb(
    tvdb_client: TVDBClient, show: SearchResult, title: str, confidence: float
) -> tuple[MatchResult, list[DecisionCandidate]] | None:
    """Find at TVDB the show TMDB named, asked by TMDB's own titles, which carry their accents.

    TVDB answers nothing, or another show, to « Demain a la Une »; it finds TMDB's own spelling at once.

    Args:
        tvdb_client: TVDBClient instance.
        show: TMDB's result.
        title: The local title.
        confidence: What TMDB's result scored.

    Returns:
        The TVDB match, with itself as the one candidate; ``None`` when TVDB holds no such show.
    """
    for name in dict.fromkeys(one for one in (show.title, show.original_title) if one):
        found = tvdb_client.search_series(name, None)
        named = [r for r in found if r.external_ids.get("tmdb") == show.provider_id]
        dated = [r for r in found if r.year is not None and show.year is not None and abs(r.year - show.year) <= 1]
        same = named or [
            r for r in dated if is_same_title(name, r.title) or any(is_same_title(name, a) for a in r.aliases)
        ]
        if len(same) == 1:
            log.info("show_tvdb_found_by_tmdb_title", title=title, query=name, tvdb_id=same[0].provider_id)
            candidate = _results_to_candidates(same, name, show.year)
            return _result_to_match(same[0], confidence, "tvdb"), candidate
    return None


def match_tvshow_through_tmdb(
    tvdb_client: TVDBClient | None,
    tmdb_client: TMDBClient,
    title: str,
    year: int | None,
    on_tvdb_error: Callable[[Exception], None] | None = None,
) -> tuple[MatchResult | None, list[DecisionCandidate]]:
    """Match a show TVDB did not name with certainty: TMDB says which one it is, TVDB gives its sheet.

    TVDB stays the canonical source: TMDB's match stands alone only when TVDB does not hold the show.

    Args:
        tvdb_client: TVDBClient instance, ``None`` when TVDB cannot be asked.
        tmdb_client: TMDBClient instance.
        title: Show title from the local folder.
        year: First air date year (None if not detected).
        on_tvdb_error: Told the failure when TVDB does not answer this second question, TMDB's match then standing.

    Returns:
        ``(best match, candidates)``, from TVDB when it holds the show TMDB is certain of, else TMDB's own.
    """
    return by_each_title(
        title, lambda one: _match_title_through_tmdb(tvdb_client, tmdb_client, one, year, on_tvdb_error)
    )


def _match_title_through_tmdb(
    tvdb_client: TVDBClient | None,
    tmdb_client: TMDBClient,
    title: str,
    year: int | None,
    on_tvdb_error: Callable[[Exception], None] | None = None,
) -> tuple[MatchResult | None, list[DecisionCandidate]]:
    """Match one title as :func:`match_tvshow_through_tmdb` does.

    Args:
        tvdb_client: TVDBClient instance, ``None`` when TVDB cannot be asked.
        tmdb_client: TMDBClient instance.
        title: The title.
        year: First air date year (None if not detected).
        on_tvdb_error: Told the failure when TVDB does not answer.

    Returns:
        ``(best match, candidates)``.
    """
    results = _tv_tmdb_candidates(tmdb_client.search_tv, title, year)
    match, candidates = _match_tvshow_tmdb_detailed(tmdb_client, title, year, results)
    if match is not None and not is_certain(match):
        # A search shows two titles of a show: the likeliest one is asked for the others, once.
        results = [
            (query, with_every_title(tmdb_client, "tv", r) if r.provider_id == str(match.api_id) else r)
            for query, r in results
        ]
        match, candidates = _match_tvshow_tmdb_detailed(tmdb_client, title, year, results)
    alone = len([c for c in candidates if c.score >= HIGH_CONFIDENCE]) == 1
    if tvdb_client is None or match is None or not is_certain(match) or not alone:
        return match, candidates
    show = next(r for _, r in results if r.provider_id == str(match.api_id))
    try:
        found = _at_tvdb(tvdb_client, show, title, match.confidence)
    except Exception as exc:  # noqa: BLE001 — TVDB failing leaves TMDB's certain match, as before
        log.warning("show_tvdb_by_tmdb_title_failed", title=title, error=str(exc), exc_info=True)
        if on_tvdb_error is not None:
            on_tvdb_error(exc)
        found = None
    return found or (match, candidates)


def _this_year() -> int:
    """Give the current year."""
    return datetime.now().year


def settle_namesakes(
    tmdb_client: TMDBClient,
    title: str,
    year: int | None,
    match: MatchResult,
    candidates: list[DecisionCandidate],
    tvdb_client: TVDBClient | None = None,
    local_seasons: set[int] | None = None,
    kept: Collection[tuple[str, int]] | None = (),
) -> tuple[MatchResult, list[DecisionCandidate]]:
    """Choose between shows of one title when TMDB's votes leave no doubt (« Stranger Things » of 2016, not of 2007).

    A show's release rarely states a year, and TVDB says nothing of how known a show is. A namesake begun this
    year or the last has few votes yet, and is as likely to arrive: a person says. So it is when the votes point
    to a show of another year than the stated one, to one that lacks the folder's season, and when TVDB does not say
    the seasons of one of them. The votes never settle against a namesake the library holds or a person follows:
    that says more of what is meant than how many strangers voted (« Shameless »: the British one held, the American
    one twenty times better known).

    Args:
        tmdb_client: TMDBClient instance.
        title: Show title from the local folder.
        year: First air date year (None if not detected).
        match: TVDB's best match.
        candidates: TVDB's candidates, several of them level at the top.
        tvdb_client: TVDBClient instance, asked the seasons of the shows that stand level.
        local_seasons: The seasons of the folder.
        kept: ``(provider, provider_id)`` of the shows the library holds or a person follows; ``None`` when the
            library could not be read, and the votes then settle nothing.

    Returns:
        The show meant and no other candidate; ``match`` and ``candidates`` untouched when a person must say.
    """
    level = {c.provider_id: c for c in candidates if candidates[0].score - c.score < AMBIGUITY_DELTA}
    if match.source != "tvdb" or not is_certain(match) or not 2 <= len(level) < 5:
        # Five level: the list was cut there, and the namesakes left out of it cannot be judged.
        return match, candidates
    try:
        shows = [r for _, r in _tv_tmdb_candidates(tmdb_client.search_tv, title, year)]
        named = [r for r in shows if _score_result(title, year, r) >= HIGH_CONFIDENCE]
        named.sort(key=lambda r: r.vote_count or 0, reverse=True)
        if not named or not outvotes(named[0].vote_count, named[1].vote_count if len(named) > 1 else None):
            return match, candidates
        tvdb_id = tmdb_client.get_external_ids(named[0].provider_id).get("tvdb")
    except Exception as exc:  # noqa: BLE001 — the votes only spare a question: without them, it is asked
        log.warning("show_namesakes_not_settled", title=title, error=str(exc), exc_info=True)
        return match, candidates
    meant = level.get(int(tvdb_id)) if tvdb_id and str(tvdb_id).isdigit() else None
    others = [c for c in level.values() if c is not meant]
    if meant is None or (year is None and any(c.year is None or c.year >= _this_year() - 1 for c in others)):
        return match, candidates
    if year is not None and meant.year != year:
        return match, candidates
    rivals = {("tvdb", c.provider_id) for c in others} | {("tmdb", int(r.provider_id)) for r in named[1:]}
    if kept is None or not rivals.isdisjoint(kept):
        return match, candidates
    if local_seasons:
        has = {one: tvdb_client and _candidate_has_any_season(tvdb_client, one, local_seasons) for one in level}
        if None in has.values() or not has[meant.provider_id]:
            return match, candidates
    log.info("show_namesakes_settled_by_votes", title=title, tvdb_id=meant.provider_id, votes=named[0].vote_count)
    return MatchResult(meant.provider_id, meant.title, meant.year, meant.score, "tvdb"), [meant]


def match_tvshow_single(
    provider: TVDBClient | TMDBClient,
    title: str,
    year: int | None,
    local_seasons: set[int] | None = None,
) -> MatchResult | None:
    """Match a TV show against a SINGLE provider (chain-step helper).

    Per-provider counterpart to :func:`match_movie`. Dispatches by
    ``provider.provider_name`` to the appropriate search routine:

    - ``tvdb`` → :func:`match_tvshow_tvdb` (TVDB search + content-aware
      season disambiguation when ``local_seasons`` is supplied).
    - ``tmdb`` → TMDB ``search_tv`` over the conservative title variants
      returned by :func:`_tv_fallback_title_variants` (the historical
      "narrow subject-only query" path for French documentary
      localisations).

    Unknown provider names fall through to ``None`` rather than raising, so a
    chain that mixes future providers does not break the matching loop. The
    live TV scrape uses the candidate-returning
    :func:`personalscraper.scraper.tv_service_episodes.match_tvshow_single_detailed`
    (iterated via ``run_chain``); this match-only helper survives for the
    public facade + snapshot tests.

    Args:
        provider: A chain-eligible TV provider (currently TVDB or TMDB)
            with the legacy method names (``search_series`` for TVDB,
            ``search_tv`` for TMDB).
        title: Show title from the local folder.
        year: First air date year (None if not detected).
        local_seasons: Season numbers observed in the folder's video
            files; forwarded to :func:`match_tvshow_tvdb`.

    Returns:
        Best :class:`MatchResult` for that provider, or ``None`` when the
        provider returned no candidates.
    """
    name = getattr(provider, "provider_name", "")
    if name == "tvdb":
        return match_tvshow_tvdb(cast("TVDBClient", provider), title, year, local_seasons=local_seasons)
    if name == "tmdb":
        # TMDB search path lifted from the legacy ``match_tvshow`` TMDB
        # fallback branch — keeps the subject-only query variant for
        # French documentary localisations.
        tmdb_results = _tv_tmdb_candidates(cast("TMDBClient", provider).search_tv, title, year)
        if not tmdb_results:
            log.info("show_no_tmdb_results", title=title, year=year)
            return None
        best_match = _best_scored_match(tmdb_results, year, "tmdb", title)
        if best_match is not None:
            log.info(
                "show_tmdb_match",
                title=title,
                api_title=best_match.api_title,
                api_year=best_match.api_year,
                confidence=round(best_match.confidence, 2),
            )
        return best_match
    # Unknown provider — refuse to guess. Future TV providers must
    # extend this dispatch table explicitly.
    log.debug("tvshow_match_unknown_provider", provider=name)
    return None


def match_tvshow_detailed(
    tvdb_client: TVDBClient,
    tmdb_client: TMDBClient,
    title: str,
    year: int | None,
    local_seasons: set[int] | None = None,
    on_tvdb_error: Callable[[], None] | None = None,
) -> tuple[MatchResult | None, list[DecisionCandidate]]:
    """Detailed variant of :func:`match_tvshow` returning scored candidates.

    Same provider chain (TVDB first, TMDB fallback) as :func:`match_tvshow`,
    but additionally returns the top-5 scored candidates as
    :class:`DecisionCandidate` instances for the scrape-arbiter decision
    queue.

    TVDB is the canonical source for TV shows: a show whose title it holds
    (:func:`is_certain`) is never overridden. An answer that bears another
    title is not a match: TMDB is asked, and the likelier of the two is given.

    Args:
        tvdb_client: TVDBClient instance.
        tmdb_client: TMDBClient instance (asked when TVDB does not name the show, or names several).
        title: Show title from the local folder.
        year: First air date year (None if not detected).
        local_seasons: Seasons observed in the folder (content-aware
            disambiguation — see ``match_tvshow_tvdb``).
        on_tvdb_error: Called when TVDB fails to answer, before the TMDB fallback.

    Returns:
        Tuple of (best :class:`MatchResult` or None, top-5
        :class:`DecisionCandidate` list), the candidates of the provider
        whose match is returned; empty when neither answers.
    """
    # Query TVDB first. Any TVDB error (circuit open, 5xx, timeout) is
    # treated as « TVDB does not name the show » and lets TMDB answer.
    failed = False
    tvdb_match: MatchResult | None = None
    tvdb_candidates: list[DecisionCandidate] = []
    try:
        tvdb_match, tvdb_candidates = match_tvshow_tvdb_detailed(tvdb_client, title, year, local_seasons=local_seasons)
    # TVDB adapter raises a mix of ApiError, CircuitOpenError, and requests exceptions; narrowing requires lazy imports
    except Exception as e:
        failed = True
        log.warning("show_tvdb_fallback_tmdb", title=title, exc_info=True, error=str(e))
        if on_tvdb_error is not None:
            on_tvdb_error()

    if is_certain(tvdb_match):
        # TVDB named the show: TMDB never overrides it, it only tells which of several namesakes is meant.
        named = cast("MatchResult", tvdb_match)
        return settle_namesakes(tmdb_client, title, year, named, tvdb_candidates, tvdb_client, local_seasons)

    # TVDB does not know that title: TMDB says which show it is, and TVDB is asked again for that one.
    match, candidates = match_tvshow_through_tmdb(
        None if failed else tvdb_client,
        tmdb_client,
        title,
        year,
        None if on_tvdb_error is None else lambda _: on_tvdb_error(),
    )
    if tvdb_match is None or (match is not None and match.confidence > tvdb_match.confidence):
        return match, candidates
    return tvdb_match, tvdb_candidates


def _match_tvshow_tmdb_detailed(
    tmdb_client: TMDBClient,
    title: str,
    year: int | None,
    results: list[tuple[str, SearchResult]] | None = None,
) -> tuple[MatchResult | None, list[DecisionCandidate]]:
    """Match a TV show against TMDB, returning scored candidates.

    Shared TMDB-for-TV path: :func:`match_tvshow_detailed` uses it as the
    TVDB-silent fallback; :func:`personalscraper.scraper.tv_service_episodes.match_tvshow_single_detailed`
    uses it for the TMDB chain step. Also tries a narrow subject-only query
    (via :func:`_tv_tmdb_candidates`) for French documentary localisations.

    Args:
        tmdb_client: TMDBClient instance.
        title: Show title from the local folder.
        year: First air date year (None if not detected).
        results: What TMDB answered already (:func:`_tv_tmdb_candidates`); ``None`` asks it.

    Returns:
        Tuple of (best :class:`MatchResult` with source="tmdb" or None,
        top-5 :class:`DecisionCandidate` list).
    """
    tmdb_results = _tv_tmdb_candidates(tmdb_client.search_tv, title, year) if results is None else results
    tmdb_match = _best_scored_match(tmdb_results, year, "tmdb", title)
    tmdb_candidates: list[DecisionCandidate] = []

    if tmdb_match:
        log.info(
            "show_tmdb_fallback_match",
            title=title,
            api_title=tmdb_match.api_title,
            api_year=tmdb_match.api_year,
            confidence=round(tmdb_match.confidence, 2),
        )
        # Build candidates from TMDB fallback results.
        tmdb_candidates = _results_to_candidates(tmdb_results, title, year)

    return tmdb_match, tmdb_candidates


def match_tvshow(
    tvdb_client: TVDBClient,
    tmdb_client: TMDBClient,
    title: str,
    year: int | None,
    local_seasons: set[int] | None = None,
    on_tvdb_error: Callable[[], None] | None = None,
) -> MatchResult | None:
    """Match a TV show using TVDB, then TMDB when TVDB does not hold its title.

    TVDB is the canonical source for TV shows. Letting TMDB override a show
    TVDB names is what produced the historical year mismatches (South Park
    indexed as 1992 instead of 1997).

    Behaviour:
    1. Query TVDB. A show whose title is the local one is returned.
    2. When TVDB answers nothing, another title, or raises, ask TMDB which
       show it is, and TVDB again for that one; TMDB's own match stands when
       TVDB does not hold it. The likelier of the two answers is returned:
       the caller is responsible for the confidence threshold.

    Args:
        tvdb_client: TVDBClient instance.
        tmdb_client: TMDBClient instance (asked when TVDB does not name the show, or names several).
        title: Show title from the local folder.
        year: First air date year (None if not detected).
        local_seasons: Seasons observed in the folder (content-aware
            disambiguation — see ``match_tvshow_tvdb``).
        on_tvdb_error: Called when TVDB fails to answer, before the TMDB fallback.

    Returns:
        The show TVDB names; otherwise the likelier of TVDB's and TMDB's
        best matches; otherwise ``None``.
    """
    return alone_or_unsure(
        *match_tvshow_detailed(
            tvdb_client, tmdb_client, title, year, local_seasons=local_seasons, on_tvdb_error=on_tvdb_error
        )
    )
