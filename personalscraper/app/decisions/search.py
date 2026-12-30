"""Shared provider-candidate search for scrape decisions.

Factored out of the ``POST /api/decisions/{id}/search`` route so that BOTH the
interactive search endpoint AND the staging enqueue path seed candidates through
the *same* provider matchers — never a hand-rolled second search mechanism
(product-intent.md §3: a non-matched item must enter the resolution selector WITH
proposals).

The helpers raise :class:`ProviderSearchError` on any client-build or provider
failure. Each caller decides what that means:

* interactive search (``search_decision``) maps it to an HTTP 502;
* staging enqueue (``enqueue_staging_decision``) treats it fail-soft — the decision
  is still created, but with ``candidates_seeded=False`` so the UI shows an explicit
  "no automatic proposal" state instead of a silently empty grid.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from functools import partial
from typing import TYPE_CHECKING, cast

from personalscraper.logger import get_logger
from personalscraper.scraper._match_score import without_qualifier
from personalscraper.scraper.decision_candidate import DecisionCandidate
from personalscraper.scraper.search_ranking import TvProvidersFailed, gather_tv_candidates, rank_search_results
from personalscraper.text_utils import media_processor

if TYPE_CHECKING:
    from personalscraper.acquire.catalogue import ProviderLookup
    from personalscraper.api.metadata._base import SearchResult
    from personalscraper.api.metadata.tmdb import TMDBClient
    from personalscraper.api.metadata.tvdb import TVDBClient
    from personalscraper.conf.models.config import Config
    from personalscraper.config import Settings
    from personalscraper.scraper.search_ranking import RankedResult

logger = get_logger(__name__)

#: How many proposals the resolution deck shows. The deck is a pick-one selector,
#: not a browsable list — more rows would be noise, and unlike the acquisition
#: search it has no pagination to fall back on.
_DECK_CANDIDATE_LIMIT = 5
#: How many it shows at most when others, ranked below, are called exactly as asked.
_DECK_NAMESAKE_LIMIT = 10


def _to_candidate(ranked: RankedResult) -> DecisionCandidate:
    """Map a ranked search result to the deck's candidate shape.

    Args:
        ranked: The ranked provider result.

    Returns:
        The deck candidate.
    """
    result = ranked.result
    try:
        provider_id = int(result.provider_id)
    except (TypeError, ValueError):
        provider_id = 0
    return DecisionCandidate(
        provider=result.provider,  # type: ignore[arg-type]  # "tmdb"|"tvdb" in practice
        provider_id=provider_id,
        title=result.display_title or result.title,
        year=result.year,
        score=ranked.score,
        poster_url=result.poster_url or None,
        overview=result.overview or None,
    )


class ProviderSearchError(Exception):
    """Raised when provider-backed candidate search cannot complete.

    Wraps both provider-registry build failures (missing API keys / disabled
    providers) and per-provider search failures so callers handle a single
    exception type.
    """


def build_provider_clients(config: Config, settings: Settings) -> tuple[TMDBClient, TVDBClient]:
    """Create request-scoped TMDB and TVDB clients for a candidate search of v0's routes.

    v1 asks the process's registry instead (:func:`v1_candidate_search`).

    Builds a fresh :class:`AppContext` with a :class:`ProviderRegistry` for this
    single request — never stored on ``app.state`` (composition-boundary rule).
    The AppContext build is expensive relative to a pure-db route, but live
    provider search is an infrequent operator action, not a hot polling endpoint.

    Args:
        config: The typed JSON5 configuration.
        settings: The Pydantic env-var settings (API keys).

    Returns:
        A ``(tmdb_client, tvdb_client)`` tuple of provider clients.

    Raises:
        ProviderSearchError: When the provider registry cannot be built (missing
            API keys or a misconfigured/disabled provider).
    """
    from personalscraper.app.composition import build_app_context  # noqa: PLC0415 — tests patch it at its source module

    app_context = None
    try:
        app_context = build_app_context(config, settings)
        # provider_registry.get raises UnknownProviderError when a provider is not
        # registered (disabled in the registry overlay) — keep it inside the try so
        # it maps to ProviderSearchError, not an untyped 500.
        tmdb_client = cast("TMDBClient", app_context.provider_registry.get("tmdb"))
        tvdb_client = cast("TVDBClient", app_context.provider_registry.get("tvdb"))
    except Exception as exc:
        logger.error("decisions_search_registry_failed", error=str(exc))
        raise ProviderSearchError("Provider registry unavailable") from exc
    finally:
        # Only the provider clients leave, and they hold the provider registry's sessions: the registry stays open.
        # The acquisition handle (its ``acquire.db`` connection, opened by the tracker health read at build) is
        # no use here and would be left to the garbage collector on every request.
        if app_context is not None and app_context.acquire is not None:
            app_context.acquire.close()

    return tmdb_client, tvdb_client


def _process_clients(providers: ProviderLookup) -> tuple[TMDBClient, TVDBClient]:
    """Return the process's TMDB and TVDB clients, whose circuits count the search's failures.

    Args:
        providers: Where the process's TMDB and TVDB clients are found.

    Returns:
        A ``(tmdb_client, tvdb_client)`` tuple of provider client objects.

    Raises:
        ProviderSearchError: When either client is unavailable.
    """
    tmdb_client = providers.get("tmdb")
    tvdb_client = providers.get("tvdb")
    if tmdb_client is None or tvdb_client is None:
        logger.error("decisions_search_registry_failed", error="a provider client is unavailable")
        raise ProviderSearchError("Provider registry unavailable")
    return cast("TMDBClient", tmdb_client), cast("TVDBClient", tvdb_client)


def _shown(title: str, ranked: list[RankedResult]) -> list[RankedResult]:
    """Choose the results the deck shows: the best ones, and every one called exactly as asked, up to a limit.

    A FILM CALLED SO OF ANOTHER YEAR RANKS LOW: « Primer » of 2019 came thirteenth for « Primer (2004) », after films
    of 2004 whose title only holds the word, and was cut though it may be the one.

    Args:
        title: The title asked.
        ranked: The results, best first.

    Returns:
        Those shown, best first.
    """
    asked = media_processor(without_qualifier(title))

    def named(row: SearchResult) -> bool:
        """Whether a result is called as asked, by one of its titles, less TVDB's own « (2022) » or « (US) »."""
        names = (row.title, row.original_title, *row.aliases)
        return any(media_processor(without_qualifier(name)) == asked for name in names if name)

    best, rest = ranked[:_DECK_CANDIDATE_LIMIT], ranked[_DECK_CANDIDATE_LIMIT:]
    return [*best, *(item for item in rest if named(item.result))][:_DECK_NAMESAKE_LIMIT]


def _with_other_years(
    title: str, year: int | None, ask: Callable[[int | None], list[SearchResult]]
) -> list[SearchResult]:
    """Search a title of a year, and of any year too.

    THE YEAR COMES FROM A FOLDER'S NAME, which may be wrong, and the providers keep to it: « City Hunter (1985) », a
    show of 1987, was offered nothing. A medium called as asked, of that very year, says no more: a folder filed as the
    wrong « Aftersun » bears the year of the wrong one, and that of 2024 was not offered. Its year is shown on each
    candidate, the others' ranked below, and a person chooses.

    Args:
        title: The title.
        year: The year asked, or ``None``.
        ask: Asks the providers, keeping to a year or to none.

    Returns:
        The results, those of the year asked and the others.

    Raises:
        ProviderSearchError: The providers did not answer, and nothing was found before.
    """
    rows = ask(year)
    if year is None:
        return rows
    try:
        every = ask(None)
    except ProviderSearchError:
        if not rows:
            raise
        return rows
    known = {(row.provider, str(row.provider_id)) for row in every}
    known |= {("tmdb", str(row.external_ids["tmdb"])) for row in every if row.external_ids.get("tmdb")}
    return [*every, *(row for row in rows if (row.provider, str(row.provider_id)) not in known)]


def search_candidates(
    config: Config,
    settings: Settings,
    media_kind: str,
    title: str,
    year: int | None,
    *,
    raise_when_all_fail: bool = False,
    providers: ProviderLookup | None = None,
) -> list[DecisionCandidate]:
    """Return scored provider candidates for a title/year, by media kind.

    Delegates to the detailed confidence matchers
    (:func:`~personalscraper.scraper.confidence.match_movie_detailed` for movies,
    :func:`~personalscraper.scraper.confidence.match_tvshow_detailed` for shows).
    This is the single provider-search entry point shared by the interactive
    search route and the enqueue-seeding path.

    Args:
        config: The typed JSON5 configuration (used to build provider clients).
        settings: The Pydantic env-var settings (used to build provider clients).
        media_kind: ``'movie'`` or ``'tvshow'``.
        title: Search title (the operator-editable guess, not necessarily the
            folder-derived one).
        year: Optional release/first-air year to disambiguate: the other years' are offered too, ranked below.
        raise_when_all_fail: When ``True``, a show search that finds nothing while a TV provider did
            not answer is a :class:`ProviderSearchError` instead of an empty list (v1's binding,
            :func:`v1_candidate_search`); ``False`` keeps v0's degrade-to-empty.
        providers: The process's providers (v1's binding); ``None``, v0's routes, builds
            request-scoped clients (:func:`build_provider_clients`).

    Returns:
        A list of scored :class:`DecisionCandidate` objects (possibly empty when
        the providers genuinely return no match).

    Raises:
        ProviderSearchError: On client-build failure or a provider search error,
            or a show found nowhere while a provider failed under ``raise_when_all_fail``.
    """
    tmdb_client, tvdb_client = (
        build_provider_clients(config, settings) if providers is None else _process_clients(providers)
    )
    now_year = datetime.now(tz=UTC).year

    failed: list[tuple[str, BaseException]] = []

    def ask(asked: int | None) -> list[SearchResult]:
        """Ask the providers of that kind of medium for the title.

        Args:
            asked: The year they keep to, or ``None``.

        Returns:
            What they answer.

        Raises:
            ProviderSearchError: None answered.
        """
        try:
            if media_kind == "movie":
                return list(tmdb_client.search_movie(title, asked))
            return gather_tv_candidates(
                tvdb_client, tmdb_client, title, year=asked, raise_when_all_fail=raise_when_all_fail, failed=failed
            )
        except TvProvidersFailed as exc:
            logger.error("decisions_search_tvshow_unreachable", title=title)
            raise ProviderSearchError("No TV provider answered") from exc
        except Exception as exc:
            logger.error("decisions_search_failed", media_kind=media_kind, error=str(exc))
            raise ProviderSearchError(f"Provider search failed: {exc}") from exc

    rows = _with_other_years(title, year, ask)
    if not rows and failed and raise_when_all_fail:
        # The one that answered has nothing, and the other was not heard: nobody knows that there is nothing.
        raise ProviderSearchError(f"No candidate, and {failed[0][0]} did not answer")
    ranked = rank_search_results(
        title, rows, kind="movie" if media_kind == "movie" else "tv", now_year=now_year, query_year=year
    )

    return [_to_candidate(item) for item in _shown(title, ranked)]


#: A candidate search bound to its configuration: ``(media_kind, title, year)`` → the scored candidates.
type BoundSearch = Callable[[str, str, int | None], list[DecisionCandidate]]


def v1_candidate_search(config: Config, settings: Settings, providers: ProviderLookup) -> BoundSearch:
    """Bind the candidate search for v1's ``enqueueForResolution``: an unreachable provider is never « no match ».

    Both TV providers failing raises, as v1's acquisition search does
    (``app/acquisition/search.py``), so the enqueue files its decision with
    ``candidatesSeeded`` false instead of a seeded decision with no candidate.

    Args:
        config: The typed JSON5 configuration.
        settings: The Pydantic env-var settings.
        providers: The process's providers, whose circuits count a failing search.

    Returns:
        ``(media_kind, title, year)`` → the scored candidates; raises :class:`ProviderSearchError`.
    """
    return partial(search_candidates, config, settings, raise_when_all_fail=True, providers=providers)
