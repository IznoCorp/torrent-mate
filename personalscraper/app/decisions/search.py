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
from typing import TYPE_CHECKING

from personalscraper.logger import get_logger
from personalscraper.scraper.decision_candidate import DecisionCandidate
from personalscraper.scraper.search_ranking import TvProvidersFailed, gather_tv_candidates, rank_search_results

if TYPE_CHECKING:
    from personalscraper.acquire.catalogue import ProviderLookup
    from personalscraper.conf.models.config import Config
    from personalscraper.config import Settings
    from personalscraper.scraper.search_ranking import RankedResult

logger = get_logger(__name__)

#: How many proposals the resolution deck shows. The deck is a pick-one selector,
#: not a browsable list — more rows would be noise, and unlike the acquisition
#: search it has no pagination to fall back on.
_DECK_CANDIDATE_LIMIT = 5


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
        title=result.title,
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


def build_provider_clients(config: Config, settings: Settings) -> tuple[object, object]:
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
        A ``(tmdb_client, tvdb_client)`` tuple of raw provider client objects; the
        caller casts them to the specific types it needs.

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
        tmdb_client = app_context.provider_registry.get("tmdb")
        tvdb_client = app_context.provider_registry.get("tvdb")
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


def _process_clients(providers: ProviderLookup) -> tuple[object, object]:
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
    return tmdb_client, tvdb_client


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
        year: Optional release/first-air year to disambiguate.
        raise_when_all_fail: When ``True``, a show search both TV providers fail is a
            :class:`ProviderSearchError` instead of an empty list (v1's binding,
            :func:`v1_candidate_search`); ``False`` keeps v0's degrade-to-empty.
        providers: The process's providers (v1's binding); ``None``, v0's routes, builds
            request-scoped clients (:func:`build_provider_clients`).

    Returns:
        A list of scored :class:`DecisionCandidate` objects (possibly empty when
        the providers genuinely return no match).

    Raises:
        ProviderSearchError: On client-build failure or a provider search error,
            or both TV providers failing under ``raise_when_all_fail``.
    """
    tmdb_client, tvdb_client = (
        build_provider_clients(config, settings) if providers is None else _process_clients(providers)
    )
    now_year = datetime.now(tz=UTC).year

    if media_kind == "movie":
        try:
            # build_provider_clients is typed as returning bare objects (it avoids a
            # circular import on the concrete client classes); the capability is
            # guaranteed by the registry, not by the annotation.
            rows = list(tmdb_client.search_movie(title, year))  # type: ignore[attr-defined]
        except Exception as exc:
            logger.error("decisions_search_movie_failed", error=str(exc))
            raise ProviderSearchError(f"TMDB search failed: {exc}") from exc
        ranked = rank_search_results(title, rows, kind="movie", now_year=now_year, query_year=year)
    else:
        try:
            rows = gather_tv_candidates(
                tvdb_client, tmdb_client, title, year=year, raise_when_all_fail=raise_when_all_fail
            )
        except TvProvidersFailed as exc:
            logger.error("decisions_search_tvshow_unreachable", title=title)
            raise ProviderSearchError("No TV provider answered") from exc
        except Exception as exc:
            logger.error("decisions_search_tvshow_failed", error=str(exc))
            raise ProviderSearchError(f"Provider search failed: {exc}") from exc
        ranked = rank_search_results(title, rows, kind="tv", now_year=now_year, query_year=year)

    return [_to_candidate(item) for item in ranked[:_DECK_CANDIDATE_LIMIT]]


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
