"""``ProviderSearch``: the metadata providers' search and lookup, in v1's layer (K3 P11a).

A copy of v0's ``run_media_search`` and ``run_media_lookup`` (``web/acquisition/service.py``),
kept apart on purpose: v1 never imports ``web/``, and v0 stays untouched until the switchover
removes it. The answers are v0's: the same candidates, the same ranking, the same page and
total, the same ownership flag, the same 404 on an id the provider does not know. Two things
are not: the ownership flag is named ``owned``, and every result also says whether it is
``followed`` (K3 P11b). The cache is the one v0 already fills (:mod:`personalscraper.app.acquisition.search_cache`).

What the layer changes is the seam, not the behaviour:

* the provider clients, the ownership probe and the cache are injected (a test builds the
  service over fakes; :func:`scoped_provider_clients` is the real clients' seam);
* each method is authorised by ``@requires`` before it asks a provider anything;
* v0's ``HTTPException`` 404 / 502 are the layer's ``media.not_found`` / ``provider.unavailable``.

Ranking is the RETRIEVAL engine (:mod:`personalscraper.scraper.search_ranking`), not the scrape
matcher: the latter answers « is this folder that media? » and its anti-false-positive guards
scored the wanted title at exactly 0.000 for a short keyword query.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator, Sequence
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from functools import partial
from itertools import islice
from pathlib import Path
from typing import TYPE_CHECKING, Final, Literal, Protocol, cast

from personalscraper.acquire.metadata_enrich import PosterChoice, first_poster_url
from personalscraper.api.metadata.title_mode import TitleMode, title_mode
from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.authorise import requires
from personalscraper.app.acquisition.completeness import is_held
from personalscraper.app.acquisition.search_cache import SEARCH_CACHE, SearchResultCache
from personalscraper.app.errors import AppBadRequest, AppUnavailable, RefusalCode, provider_refusal
from personalscraper.app.library.facts import refuse_not_found
from personalscraper.core import ApiError, refuses_key
from personalscraper.core.identity import MediaRef
from personalscraper.indexer.ownership import HeldShow, IndexerOwnershipChecker
from personalscraper.logger import get_logger
from personalscraper.scraper.search_ranking import (
    RankedResult,
    TvProvidersFailed,
    gather_tv_candidates,
    identify_shows,
    is_answered,
    is_known_by_name,
    is_named,
    is_near,
    other_writing,
    plain_names,
    rank_search_results,
    shorter_texts,
    show_to_name_again,
    shows_by_name,
)

if TYPE_CHECKING:
    from personalscraper.acquire.catalogue import ProviderLookup
    from personalscraper.acquire.domain import FollowedSeries, FollowKind
    from personalscraper.api.metadata._base import SearchResult
    from personalscraper.api.metadata.tmdb import TMDBClient
    from personalscraper.api.metadata.tvdb import TVDBClient
    from personalscraper.app.acquisition.owned_copy import OwnedCopy
    from personalscraper.app.library.one_title import OneTitle

__all__ = [
    "DEFAULT_LIMIT",
    "MAX_LIMIT",
    "ProviderSearch",
    "SearchKind",
    "SearchPage",
    "SearchedMedium",
    "ref_of",
    "scoped_provider_clients",
]

logger = get_logger(__name__)

#: A kind restriction on a search: films, shows, or (``None``) both.
type SearchKind = Literal["movie", "tv"]

#: Rows a search page carries when the caller names no limit (v0's default).
DEFAULT_LIMIT: Final[int] = 20

#: The most rows one search page may carry: the bound the contract declares on ``limit``.
MAX_LIMIT: Final[int] = 100

#: The provider the movie chain asks, named in the refusal when it fails.
_MOVIE_PROVIDER: Final[str] = "tmdb"

#: The provider the television chain is named after when both of its providers fail.
_TV_PROVIDER: Final[str] = "tvdb"

#: A provider's answer for an id it does not hold.
_NOT_FOUND: Final[int] = 404

#: The kinds a lookup by identifier asks, the shows first.
_LOOKUP_KINDS: Final[tuple[SearchKind, ...]] = ("tv", "movie")

#: A search typed as a title followed by a year, in brackets or not.
_YEAR_TYPED: Final[re.Pattern[str]] = re.compile(r"(?P<title>.*\S)\s+[(\[]?(?P<year>(?:18[89]|19\d|20\d)\d)[)\]]?")

#: The field a malformed identifier is refused on.
_ID_FIELD: Final[str] = "id"

#: The shortest IMDb id, « tt » and seven digits: shorter, it may be a title.
_IMDB_ID_FROM: Final[int] = 9

#: How many films of one name and one year a search reads, to tell whether the provider lists one of them twice.
_MAX_FILMS_READ: Final[int] = 4

#: How each source writes an identifier: digits for TMDB and TVDB, « tt » and digits for IMDb.
_ID_FORMAT: Final[dict[str, re.Pattern[str]]] = {
    "tmdb": re.compile(r"[0-9]{1,18}"),
    "tvdb": re.compile(r"[0-9]{1,18}"),
    "imdb": re.compile(r"tt[0-9]{1,18}"),
}


class _OwnershipProbe(Protocol):
    """The part of the indexer's ownership checker the search reads."""

    def owns(self, media_ref: MediaRef, *, kind: Literal["movie", "episode"]) -> bool:
        """Whether a live file holds the film."""
        ...

    def holds_show(self, media_ref: MediaRef) -> bool:
        """Whether the library holds the show: its folder is enough, as its sheet says."""
        ...

    def shows_of(self, year: int) -> list[HeldShow]:
        """The shows held that began in one year, as the library names them."""
        ...

    def close(self) -> None:
        """Release the probe's connection."""
        ...


class _FollowLookup(Protocol):
    """The part of the acquire store's follow sub-store the search reads."""

    def find_all_by_refs(self, lookups: Sequence[tuple[MediaRef, FollowKind | None]]) -> list[list[FollowedSeries]]:
        """Every follow row holding any id of each lookup's ref, within its kind, one list per lookup."""
        ...


@dataclass(frozen=True)
class SearchedMedium:
    """One medium a provider knows, as the search and the lookup answer it.

    Attributes:
        provider: ``"tmdb"`` or ``"tvdb"``.
        provider_id: The provider's numeric id (``0`` when it ever returns a non-numeric one).
        title: The provider's title in the client's language when it holds one (``display_title``), else its title.
        year: The release or first-air year, or ``None``.
        kind: ``"movie"`` or ``"tv"``, read off the candidate's own media type.
        poster_url: The poster URL, or ``None``.
        overview: The synopsis, or ``None``.
        score: The ranking score (``1.0`` for a lookup, which ranks nothing).
        owned: Whether the library holds it by provider id; a show counts as soon as
            its folder holds any live file (presence, not completeness). ``False`` when no
            indexer is configured: the flag degrades, the search does not fail. (P11a named it
            ``already_owned``, v0's wire name; the plan's name is ``owned``.)
        followed: Whether a standing follow holds its provider id: a ``followed_series`` row of
            scope ``follow`` that is not removed (paused counts, a request row and a removed
            follow do not). By id, never by title. ``False`` when no follow store is wired.
        owned_copy: The copy the library holds of an owned film, as the replacement dialog reads it (row 1012);
            ``None`` for a show, a film not owned, or when no reader is wired.
        external_ids: The ids the other providers know it by (``{"tmdb": "720"}``, for a show): the library or a
            follow may hold it under one of them alone. For a film, its IMDb id where a search read it.
    """

    provider: str
    provider_id: int
    title: str
    year: int | None
    kind: SearchKind
    poster_url: str | None
    overview: str | None
    score: float
    owned: bool = False
    followed: bool = False
    owned_copy: OwnedCopy | None = None
    external_ids: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class DegradedProvider:
    """One provider a served lot is missing, and why.

    Attributes:
        provider: ``"tvdb"`` or ``"tmdb"``.
        cause: ``"key_refused"`` when it refused the key it was given (401 or 403), ``"unavailable"``
            for any other failure.
    """

    provider: str
    cause: Literal["key_refused", "unavailable"]


@dataclass(frozen=True)
class SearchPage:
    """One page of a search.

    Attributes:
        results: The requested page, best first.
        total: How many ranked candidates the search holds, not how many the page carries.
        offset: The zero-based index of the page's first row.
        limit: The most rows the page may carry.
        degraded: The providers one of whose searches failed while the lot was served without it:
            the page is then partial, and says of whom.
    """

    results: tuple[SearchedMedium, ...]
    total: int
    offset: int
    limit: int
    degraded: tuple[DegradedProvider, ...] = ()


@contextmanager
def scoped_provider_clients(providers: ProviderLookup) -> Iterator[tuple[TMDBClient, TVDBClient]]:
    """Yield the process's TMDB and TVDB clients for one call.

    They are the process registry's: a failing provider is counted on the circuits every other
    caller reads, and its events go out on the process's bus. That registry makes ONE attempt
    per call (``ONE_ATTEMPT``), so a dead provider cannot hold a user's request, and it outlives
    the call: its owner closes it.

    Args:
        providers: Where the process's TMDB and TVDB clients are found.

    Yields:
        A ``(tmdb_client, tvdb_client)`` tuple of provider client objects.

    Raises:
        AppUnavailable: ``provider.unavailable`` when either client is unavailable.
    """
    tmdb_client = providers.get("tmdb")
    tvdb_client = providers.get("tvdb")
    if tmdb_client is None or tvdb_client is None:
        logger.error("acquisition_search_registry_failed", error="a provider client is unavailable")
        raise AppUnavailable("A metadata provider did not answer.", code=RefusalCode.PROVIDER_UNAVAILABLE)
    yield cast("TMDBClient", tmdb_client), cast("TVDBClient", tvdb_client)


class ProviderSearch:
    """Search the metadata providers, or resolve one medium by its provider id."""

    def __init__(
        self,
        *,
        clients: Callable[[], AbstractContextManager[tuple[TMDBClient, TVDBClient]]],
        indexer_db: Path | None,
        ownership: Callable[[Path], _OwnershipProbe] | None = None,
        cache: SearchResultCache = SEARCH_CACHE,
        follows: _FollowLookup | None = None,
        owned_copy: Callable[[Actor, MediaRef], OwnedCopy | None] | None = None,
        titles: OneTitle | None = None,
        asks: Callable[[Actor, FollowedSeries], bool] | None = None,
        poster_of: PosterChoice | None = None,
    ) -> None:
        """Hold the seams; no provider is asked and no database opened yet.

        Args:
            clients: Opens the ``(tmdb, tvdb)`` clients for one call;
                :func:`scoped_provider_clients` over the process's providers in production.
            indexer_db: ``library.db``'s path, or ``None`` when no indexer is configured (no
                result is then flagged owned).
            ownership: Builds the ownership probe over ``library.db``; the indexer's own
                checker when ``None``.
            cache: The ranked-lot cache; the process-wide one v0 already fills by default.
            follows: The acquire store's follow sub-store, read for ``followed``; ``None`` when
                no acquire store is configured (no result is then flagged followed). The
                composer owns its lifecycle.
            owned_copy: Reads the held copy of an owned film (``ownedCopy``, row 1012); ``None`` reads none.
            titles: The titles the library says (row 811): a result the library holds is said with its title.
            asks: Whether a reader is one of a follow's own requesters; ``None`` tells every follow.
            poster_of: Chooses the poster of a medium resolved by its id as the scrape files it; ``None`` takes the
                first one its provider names.
        """
        self._poster_of: PosterChoice = poster_of or (lambda _client, details, _kind: first_poster_url(details))
        self._asks = asks
        self._titles = titles
        self._clients = clients
        self._indexer_db = indexer_db
        self._ownership: Callable[[Path], _OwnershipProbe] = ownership or IndexerOwnershipChecker
        self._cache = cache
        self._follows = follows
        self._owned_copy = owned_copy

    @requires("searchProviders")
    def search(
        self,
        actor: Actor,
        query: str,
        kind: SearchKind | None,
        *,
        offset: int = 0,
        limit: int = DEFAULT_LIMIT,
    ) -> SearchPage:
        """Run the movie and TV search chains and answer one page of the ranked lot.

        Paging does not replay the provider sweep: the ranked lot of an exact ``(query, kind)``
        is cached, so page 2 and beyond cost nothing at the providers. ``owned`` and
        ``followed`` are deliberately NOT cached: they are recomputed on every call (the
        indexer, the follow store), because the library and the follows change while a search
        sits on screen and a stale badge would drive a wrong choice.

        The provider clients are opened only on a cache miss. v0's route opened them before
        looking at the cache, so a page served from the cache still built and tore down a
        registry (and answered 502 if it could not be built); the answers are the same, the
        wasted registry and that one failure mode are not carried over.

        Args:
            actor: Who searches; authorised by ``@requires`` (``acquisition.request``).
            query: The title to search for.
            kind: ``"movie"`` or ``"tv"`` to restrict the search, ``None`` for both.
            offset: Zero-based index of the first row to return.
            limit: Most rows to return.

        Returns:
            The requested page and the TOTAL number of ranked candidates.

        Raises:
            AppUnavailable: ``provider.unavailable`` when the provider registry cannot be built
                or the movie chain fails.
        """
        if _ID_FORMAT["imdb"].fullmatch(query.strip()) and len(query.strip()) >= _IMDB_ID_FROM:
            return self._by_identifier(actor, query.strip(), kind, offset, limit)
        cached = self._cache.get(query, kind)
        degraded: tuple[DegradedProvider, ...] = ()
        if cached is not None:
            ranked = cached
        else:
            ranked, degraded = self._ranked(query, kind)
            # A LOT A PROVIDER DID NOT CONTRIBUTE TO IS NEVER KEPT ([947]): kept, its later pages would
            # serve it as whole, and the provider's return would not show until the cache let go.
            if not degraded:
                self._cache.put(query, kind, ranked)
        shown = ranked[offset : offset + limit]
        page = [
            _medium_of(one) for item in shown for one in (item, *(replace(item, result=twin) for twin in item.twins))
        ]
        flagged = iter(self._flag_facts(actor, page, [item.result for item in ranked]))
        return SearchPage(
            results=tuple(_held_under(next(flagged), list(islice(flagged, len(item.twins)))) for item in shown),
            total=len(ranked),
            offset=offset,
            limit=limit,
            degraded=degraded,
        )

    def _by_identifier(
        self, actor: Actor, imdb_id: str, kind: SearchKind | None, offset: int, limit: int
    ) -> SearchPage:
        """Answer an IMDb id typed in place of a title: no title is written so, and searched it found nothing.

        Args:
            actor: Who searches.
            imdb_id: The identifier.
            kind: The kind restriction, or ``None`` for both.
            offset: Zero-based index of the first row to return.
            limit: Most rows to return.

        Returns:
            The media under that id, as a page.

        Raises:
            AppUnavailable: ``provider.unavailable`` when TMDB cannot resolve it.
        """
        with self._clients() as (tmdb_client, _tvdb_client):
            found = [one for one in self._by_imdb(tmdb_client, imdb_id) if one is not None and kind in (None, one.kind)]
        page = self._flag_facts(actor, found[offset : offset + limit])
        return SearchPage(results=tuple(page), total=len(found), offset=offset, limit=limit)

    @requires("searchProviderById")
    def by_id(self, actor: Actor, provider: str, id: int, kind: SearchKind) -> SearchedMedium:
        """Resolve ONE medium by provider id into a search result.

        It RESOLVES and returns, it never follows. The same ownership pass as the search, so
        ``owned`` and ``followed`` are as true here as there.

        Args:
            actor: Who looks up; authorised by ``@requires`` (``acquisition.request``).
            provider: ``"tvdb"`` or ``"tmdb"``.
            id: The provider's numeric identifier.
            kind: ``"movie"`` or ``"tv"``.

        Returns:
            The resolved medium.

        Raises:
            AppNotFound: ``media.not_found`` when the provider knows no such id, or answers one
                without a title.
            AppUnavailable: ``provider.unavailable`` when the provider registry cannot be built, the
                provider is not configured, or the call failed: a failure is never taken for an id
                the provider does not know.
        """
        with self._clients() as (tmdb_client, tvdb_client):
            medium = self._fetch(tvdb_client if provider == "tvdb" else tmdb_client, provider, id, kind)
        if medium is None:
            raise refuse_not_found(provider)
        return self._flag_facts(actor, [medium])[0]

    @requires("searchProviderById")
    def lookup(self, actor: Actor, provider: str, provider_id: str) -> tuple[SearchedMedium, ...]:
        """Resolve the medium or media a source knows under one identifier, kind unknown.

        The wire names no kind, and a TMDB or TVDB number is held by a film and by a show alike
        (the two are numbered apart), so both kinds are asked and each that answers is returned.
        An IMDb id is never handed to TMDB as if it were a TMDB id: TMDB's find endpoint
        resolves it to the TMDB ids it numbers, and those are fetched. It RESOLVES and returns,
        it never follows; ``owned`` and ``followed`` are flagged as in the search.

        Args:
            actor: Who looks up; authorised by ``@requires`` (``acquisition.request``).
            provider: ``"tmdb"``, ``"tvdb"`` or ``"imdb"``.
            provider_id: The identifier, in that source's format.

        Returns:
            The media found, empty when the source knows none under the identifier.

        Raises:
            AppBadRequest: ``request.invalid`` naming ``id`` when the identifier is not in the
                source's format; nothing is asked of a provider.
            AppUnavailable: ``provider.unavailable`` when the provider is not configured, cannot
                be reached or fails: a failure is never answered as « no result ».
        """
        _check_identifier(provider, provider_id)
        found: list[SearchedMedium | None] = []
        with self._clients() as (tmdb_client, tvdb_client):
            if provider == "imdb":
                found.extend(self._by_imdb(tmdb_client, provider_id))
            else:
                client = tvdb_client if provider == "tvdb" else tmdb_client
                found.extend(self._fetch(client, provider, int(provider_id), kind) for kind in _LOOKUP_KINDS)
        return tuple(self._flag_facts(actor, [medium for medium in found if medium is not None]))

    def _by_imdb(self, tmdb_client: object, imdb_id: str) -> list[SearchedMedium | None]:
        """Resolve an IMDb id at TMDB's find endpoint and fetch what it numbers.

        Args:
            tmdb_client: The TMDB client.
            imdb_id: A well-formed IMDb id.

        Returns:
            The media TMDB holds under the TMDB ids the IMDb id resolves to.

        Raises:
            AppUnavailable: ``provider.unavailable`` naming ``tmdb`` when it cannot resolve the id.
        """
        find = getattr(tmdb_client, "find_ids_by_imdb", None)
        if find is None:
            raise _unavailable("tmdb", LookupError("no client able to resolve an IMDb id"))
        try:
            tmdb_ids: dict[str, int] = find(imdb_id)
        except ApiError as exc:
            if exc.http_status == _NOT_FOUND:
                return []
            raise _unavailable("tmdb", exc) from exc
        except Exception as exc:  # a provider down is a failure, whatever it raised
            raise _unavailable("tmdb", exc) from exc
        return [self._fetch(tmdb_client, "tmdb", tmdb_ids[kind], kind) for kind in _LOOKUP_KINDS if kind in tmdb_ids]

    def _fetch(self, client: object | None, provider: str, provider_id: int, kind: SearchKind) -> SearchedMedium | None:
        """Ask one provider for one medium of one kind.

        Args:
            client: The provider's client, or ``None`` when it is not configured.
            provider: ``"tvdb"`` or ``"tmdb"``.
            provider_id: The provider's numeric identifier.
            kind: ``"movie"`` or ``"tv"``.

        Returns:
            The medium; ``None`` when the provider holds no such id (a 404, an answer its own
            parser refuses, or one without a title).

        Raises:
            AppUnavailable: ``provider.unavailable`` when the client is missing or the call
                failed in any other way.
        """
        method = "get_movie" if kind == "movie" else ("get_series" if provider == "tvdb" else "get_tv")
        call = getattr(client, method, None)
        if call is None:
            raise _unavailable(provider, LookupError(f"no client able to {method}"))
        try:
            # A search result is shown, never filed: a title the provider serves corrupted is shown as
            # served rather than answered as the provider being down.
            with title_mode(TitleMode.AS_SERVED):
                details = call(provider_id)
        except ApiError as exc:
            if exc.http_status == _NOT_FOUND:
                return None
            raise _unavailable(provider, exc) from exc
        except ValueError:
            # The provider's own parser refused its answer: nothing usable sits under the id (v0's
            # reading of an id it cannot resolve, kept for the cases that pin it).
            logger.warning("acquisition_lookup_unparsable", provider=provider, provider_id=provider_id, exc_info=True)
            return None
        except Exception as exc:  # a provider down is a failure, never a missing id
            raise _unavailable(provider, exc) from exc
        title = str(getattr(details, "title", "") or "")
        if title == "":
            return None
        year = getattr(details, "year", None)
        overview = getattr(details, "overview", None)
        return SearchedMedium(
            provider=provider,
            provider_id=provider_id,
            title=title,
            year=year if isinstance(year, int) else None,
            kind=kind,
            poster_url=self._poster_of(client, details, "movie" if kind == "movie" else "show"),
            overview=overview if isinstance(overview, str) and overview.strip() else None,
            score=1.0,
            external_ids=dict(getattr(details, "external_ids", None) or {}) if kind == "tv" else {},
        )

    def _ranked(self, query: str, kind: SearchKind | None) -> tuple[list[RankedResult], tuple[DegradedProvider, ...]]:
        """Gather the candidates of the asked kinds and rank them in ONE pass.

        Args:
            query: The title to search for.
            kind: The kind restriction, or ``None`` for both.

        Returns:
            The ranked candidates, best first, and the providers one of whose searches failed while the
            lot was served without it.

        Raises:
            AppUnavailable: ``provider.unavailable`` when the registry cannot be built or the
                movie chain fails; ``provider.key_refused`` when the provider refused its key.
        """
        dated = _YEAR_TYPED.fullmatch(query.strip())
        # A YEAR TYPED AFTER A TITLE (« nosferatu 1922 ») is on no provider's title: searched as typed it finds
        # nothing, or a documentary. The title alone is searched too, the year told apart. Both are asked: a number
        # may be the title's own (« blade runner 2049 »).
        stem, year = (dated["title"], int(dated["year"])) if dated is not None else (None, None)
        candidates: list[SearchResult] = []
        failed: list[tuple[str, BaseException]] = []
        with self._clients() as (tmdb_client, tvdb_client):
            if kind in (None, "movie"):
                try:
                    candidates.extend(tmdb_client.search_movie(query, None))
                    if stem is not None:
                        candidates.extend(tmdb_client.search_movie(stem, year))
                except Exception as exc:
                    logger.error("acquisition_search_movie_failed", error=str(exc))
                    raise provider_refusal(_MOVIE_PROVIDER, exc) from exc
            if kind in (None, "tv"):
                # Both TV providers, merged: TVDB alone cannot rank (it publishes no popularity),
                # and the scrape rule « TMDB only when TVDB is silent » hid the right answer
                # whenever TVDB returned any row at all.
                try:
                    candidates.extend(
                        gather_tv_candidates(tvdb_client, tmdb_client, query, raise_when_all_fail=True, failed=failed)
                    )
                    if stem is not None:
                        later: list[tuple[str, BaseException]] = []
                        candidates.extend(gather_tv_candidates(tvdb_client, tmdb_client, stem, year=year, failed=later))
                        said = {provider for provider, _failure in failed}
                        failed.extend(one for one in later if one[0] not in said)
                except TvProvidersFailed as exc:
                    # Nobody answered for shows. A lot that is films only is partial, served (and
                    # cached, v0's rule); a lot with nothing at all is a failure, never an empty answer.
                    if not candidates:
                        raise provider_refusal(_TV_PROVIDER, *exc.failures) from exc
                    logger.warning("acquisition_search_tv_failed_partial_lot", query=query)
            ranked = _films_once(
                tmdb_client, _completed(tmdb_client, tvdb_client, _Asked(query, stem, year, kind), candidates, failed)
            )
        degraded = tuple(
            DegradedProvider(provider, "key_refused" if refuses_key(failure) else "unavailable")
            for provider, failure in failed
        )
        return ranked, degraded

    def _flag_facts(
        self, actor: Actor, media: list[SearchedMedium], lot: list[SearchResult] | None = None
    ) -> list[SearchedMedium]:
        """Flag what the library and the follows already hold, by provider id.

        ``owned``: the pipeline REPLACES an existing version, so the interface asks before
        following one. A film is owned when a live file holds it; a show as soon as its folder holds
        any live file, as its sheet says. ``followed``: a standing follow of the reader's holds the
        id. Neither probe runs when it is not wired (no indexer, no follow store) or there is nothing to flag. A probe
        that is wired but cannot be read raises: a degraded read never affirms a value, and
        ``followed=False`` on a title the reader follows would be a false one. ``owned_copy``: an owned
        film's held copy, as the replacement dialog reads it (row 1012), read once per owned film.

        Args:
            actor: The reader: a follow that is not its own is not flagged.
            media: The media to flag.
            lot: Every candidate of the search the media are a page of, for a show no id tells
                (:func:`_owned_by_name`); ``None`` for a lookup, which asks by id.

        Returns:
            The same media, in the same order, with ``owned``, ``followed`` and ``owned_copy`` set.
        """
        if not media:
            return media
        flagged = media
        if self._indexer_db is not None:
            checker = self._ownership(Path(self._indexer_db))
            try:
                flagged = [replace(medium, owned=is_held(checker, ref_of(medium), medium.kind)) for medium in flagged]
                if lot is not None:
                    flagged = _owned_by_name(checker, flagged, lot)
            finally:
                checker.close()
        follows, asks = self._follows, self._asks
        if follows is not None:
            flagged = _flag_followed(follows, flagged, lambda row: asks is None or asks(actor, row))
        reader = self._owned_copy
        if reader is not None:
            flagged = [
                replace(medium, owned_copy=reader(actor, ref_of(medium)))
                if medium.owned and medium.kind == "movie"
                else medium
                for medium in flagged
            ]
        if self._titles is not None:
            # ONE TITLE AND ONE YEAR PER MEDIUM (row 811): a result the library holds is said as the library says it.
            book = self._titles.book()
            flagged = [
                replace(
                    medium,
                    title=book.of(ref_of(medium), "movie" if medium.kind == "movie" else "show", medium.title),
                    year=book.year(ref_of(medium), "movie" if medium.kind == "movie" else "show", medium.year),
                )
                if medium.owned
                else medium
                for medium in flagged
            ]
        return flagged


@dataclass(frozen=True)
class _Asked:
    """What a search asks.

    Attributes:
        query: What was typed.
        stem: The title without the year typed after it; ``None`` when no year was typed.
        year: That year.
        kind: The kind restriction, or ``None`` for both.
    """

    query: str
    stem: str | None
    year: int | None
    kind: SearchKind | None

    @property
    def title(self) -> str:
        """The title typed, without its year."""
        return self.stem or self.query


def _completed(
    tmdb_client: TMDBClient,
    tvdb_client: TVDBClient,
    asked: _Asked,
    candidates: list[SearchResult],
    failed: list[tuple[str, BaseException]],
) -> list[RankedResult]:
    """Rank what the providers answered, once asked again for what a mistake or an accent hid.

    A search a known medium of that name answers asks nothing more. Otherwise: one call for a title that may be written
    another way (:func:`_searched_otherwise`), or two at most for one typed with a mistake that nothing answered
    (:func:`_searched_shorter`), and one of TVDB for a show it did not know under the text typed.

    Args:
        tmdb_client: The TMDB client.
        tvdb_client: The TVDB client.
        asked: What is searched.
        candidates: What the providers answered.
        failed: The providers that failed; one that fails now is added.

    Returns:
        The candidates, best first.
    """
    shorter: list[SearchResult] = []
    otherwise: list[SearchResult] = []
    texts = (asked.query, asked.title)
    if not any(is_answered(text, candidates) for text in texts):
        shorter = _searched_shorter(tmdb_client, asked.title, asked.kind, failed)
    elif not any(is_known_by_name(text, candidates) for text in texts):
        otherwise = _searched_otherwise(tmdb_client, asked, candidates, failed)
    # A show TVDB joined is not brought back by the other text as another one.
    joined = {one.external_ids.get("tmdb") for one in candidates if one.popularity is not None}
    more = [one for one in (*shorter, *otherwise) if str(one.media_type) != "tv" or one.provider_id not in joined]
    lot = {(one.provider, one.media_type, one.provider_id): one for one in [*candidates, *more]}
    joined_lot = identify_shows(list(lot.values()), [])
    ranked = _in_order(asked, joined_lot, mistyped=bool(shorter))
    unnamed = show_to_name_again(asked.title, ranked)
    if unnamed is None or any(provider == _TV_PROVIDER for provider, _failure in failed):
        return ranked
    try:
        named = identify_shows(joined_lot, tvdb_client.search_series(unnamed.title))
    except Exception as exc:  # noqa: BLE001 — the lot stands, a show of it under its TMDB id
        # Said partial, so it is not kept and the next search asks again.
        logger.warning("acquisition_search_show_not_named", query=asked.query, error=str(exc))
        failed.append((_TV_PROVIDER, exc))
        return ranked
    return _in_order(asked, named, mistyped=bool(shorter))


def _note_failure(failed: list[tuple[str, BaseException]], provider: str, failure: BaseException) -> None:
    """Say a provider failed, once: the lot is then said partial and is not kept, so the next search asks again.

    Args:
        failed: The providers that failed.
        provider: The one that fails now.
        failure: What it raised.
    """
    if all(one != provider for one, _failure in failed):
        failed.append((provider, failure))


def _searched_otherwise(
    tmdb_client: TMDBClient,
    asked: _Asked,
    candidates: list[SearchResult],
    failed: list[tuple[str, BaseException]],
) -> list[SearchResult]:
    """Search again a title only a namesake answered, written another way: one call, one page.

    Args:
        tmdb_client: The TMDB client.
        asked: What is searched.
        candidates: What the providers answered.
        failed: The providers that failed; TMDB is added when it fails now.

    Returns:
        The media found that are called what was typed, or almost; empty when there is no other way to write it. A
        failure leaves the lot as it was, said partial.
    """
    text = other_writing(asked.title, candidates)
    if text is None:
        return []
    try:
        rows = _one_page(tmdb_client, text, asked.kind)
    except Exception as exc:  # noqa: BLE001 — provider adapters raise a mixed bag
        logger.warning("acquisition_search_otherwise_failed", query=asked.title, error=str(exc))
        _note_failure(failed, _MOVIE_PROVIDER, exc)
        return []
    return [row for row in rows if is_named(asked.title, row)]


def _one_page(tmdb_client: TMDBClient, text: str, kind: SearchKind | None) -> list[SearchResult]:
    """Ask TMDB one text in one call.

    Args:
        tmdb_client: The TMDB client.
        text: The text.
        kind: The kind restriction, or ``None`` for both.

    Returns:
        The first page it answers.
    """
    if kind is None:
        return tmdb_client.search_multi(text)
    if kind == "movie":
        return tmdb_client.search_movie(text, max_pages=1)
    return tmdb_client.search_tv(text, max_pages=1)


def _searched_shorter(
    tmdb_client: TMDBClient, query: str, kind: SearchKind | None, failed: list[tuple[str, BaseException]]
) -> list[SearchResult]:
    """Search again with a shorter text, for a title typed with a mistake that nothing answered.

    Two calls at most, one page each: fewer than the search itself made. A failure leaves the lot as it was, said
    partial: what was typed may be a title this text would have found.

    Args:
        tmdb_client: The TMDB client.
        query: The title typed.
        kind: The kind restriction, or ``None`` for both.
        failed: The providers that failed; TMDB is added when it fails now.

    Returns:
        The media found whose title is almost the one typed; empty when there is none.
    """
    near: list[SearchResult] = []
    for text in shorter_texts(query):
        try:
            rows = _one_page(tmdb_client, text, kind)
        except Exception as exc:  # noqa: BLE001 — provider adapters raise a mixed bag
            logger.warning("acquisition_search_shorter_failed", query=query, error=str(exc))
            _note_failure(failed, _MOVIE_PROVIDER, exc)
            return near
        near.extend(row for row in rows if is_near(query, row))
        if is_answered(query, near):
            break
    return near


def _films_once(tmdb_client: TMDBClient, ranked: list[RankedResult]) -> list[RankedResult]:
    """Keep once a film TMDB lists under two numbers, when its IMDb id proves the two are one.

    A same name and a same year only ask the question, they never answer it: each such film is read for its id, and two
    stay two where either names none, or cannot be read.

    Args:
        tmdb_client: The TMDB client.
        ranked: The candidates, best first.

    Returns:
        The candidates, in the same order; a film kept for two carries the IMDb id they share, and its other numbers.
    """
    alike: dict[tuple[str, int], list[int]] = {}
    for at, one in enumerate(ranked):
        if str(one.result.media_type) != "tv" and one.result.year is not None:
            name = (one.result.display_title or one.result.title).casefold()
            alike.setdefault((name, one.result.year), []).append(at)
    doubtful = [places for places in alike.values() if len(places) > 1]
    first: dict[str, int] = {}
    dropped: set[int] = set()
    for at in [place for places in doubtful for place in places][:_MAX_FILMS_READ]:
        try:
            imdb = tmdb_client.get_movie(ranked[at].result.provider_id).external_ids.get("imdb")
        except Exception as exc:  # noqa: BLE001 — nothing proves the two are one: both stay
            logger.warning("acquisition_search_film_not_read", tmdb_id=ranked[at].result.provider_id, error=str(exc))
            continue
        if imdb and first.setdefault(imdb, at) != at:
            dropped.add(at)
            kept = ranked[first[imdb]]
            ranked[first[imdb]] = replace(
                kept,
                result=replace(kept.result, external_ids={"imdb": imdb}),
                twins=(*kept.twins, ranked[at].result),
            )
    return [one for at, one in enumerate(ranked) if at not in dropped]


def _in_order(asked: _Asked, candidates: list[SearchResult], *, mistyped: bool) -> list[RankedResult]:
    """Rank the candidates of a search, films and shows in ONE pass.

    Each kind ranked apart gave two incomparable scales: measured in production 2026-08-05, 'monarch' put « Monarch
    City » (popularity 2.19, merely the best of a weak film lot) ahead of « Monarch: Legacy of Monsters » (34.45).

    Args:
        asked: What is searched.
        candidates: The candidates, each once.
        mistyped: Whether a shorter text brought some of them.

    Returns:
        The candidates, best first.
    """
    order = partial(
        rank_search_results,
        results=candidates,
        kind=asked.kind or "all",
        now_year=datetime.now(tz=UTC).year,
        mistyped=mistyped,
    )
    ranked = order(asked.query)
    if asked.stem is None:
        return ranked
    by_title = order(asked.stem, query_year=asked.year)
    # Each at the better of its two readings, so « blade runner 2049 » keeps the film of that name first.
    best = {id(one.result): one for one in sorted([*ranked, *by_title], key=lambda one: one.score)}
    return sorted((best[id(one)] for one in candidates), key=lambda one: one.score, reverse=True)


def ref_of(medium: SearchedMedium) -> MediaRef:
    """Return the provider ids the medium is known by, as the stores key it and the search answers it.

    Args:
        medium: The medium.

    Returns:
        A :class:`MediaRef` holding the medium's own id, the one the other provider knows a show by, and the IMDb
        id where one was read.
    """
    other = "tvdb" if medium.provider == "tmdb" else "tmdb"
    known = medium.external_ids.get(other, "")
    ids = {medium.provider: medium.provider_id, other: int(known) if known.isdigit() else None}
    return MediaRef(tmdb_id=ids["tmdb"], tvdb_id=ids["tvdb"], imdb_id=medium.external_ids.get("imdb"))


def _owned_by_name(
    checker: _OwnershipProbe, media: list[SearchedMedium], lot: list[SearchResult]
) -> list[SearchedMedium]:
    """Flag the shows the library holds under an id they do not name, said only when it is certain.

    « La Bande à Picsou » (2017) is held under its TVDB id; the row only TMDB answered was offered as not owned.
    Certain is: the same name, the same year, one show of the library and one of the search, and no id of the
    provider that answered on the library's, which would have told.

    Args:
        checker: The ownership probe.
        media: The media of the page, flagged by their ids.
        lot: Every candidate of the search.

    Returns:
        The same media, in the same order.
    """
    asked = {one.year for one in media if one.kind == "tv" and one.provider == "tmdb" and not one.owned and one.year}
    held = {year: checker.shows_of(year) for year in asked}
    if not any(held.values()):
        return media
    named = shows_by_name(lot)
    certain: set[int] = set()
    for year, shows in held.items():
        names = [plain_names(show.names) for show in shows]
        for place, show in enumerate(shows):
            alike = {(one.provider, one.provider_id) for name in names[place] for one in named.get((name, year), [])}
            alone = not any(names[place] & other for at, other in enumerate(names) if at != place)
            if alone and len(alike) == 1 and "tmdb" not in show.providers:
                provider, provider_id = alike.pop()
                if provider == "tmdb" and provider_id.isdigit():
                    certain.add(int(provider_id))
    return [
        replace(one, owned=True) if one.kind == "tv" and one.provider == "tmdb" and one.provider_id in certain else one
        for one in media
    ]


def _flag_followed(
    follows: _FollowLookup, media: list[SearchedMedium], asks: Callable[[FollowedSeries], bool]
) -> list[SearchedMedium]:
    """Flag which media a standing follow holds, in ONE lookup for the whole page.

    The lookup is P1's, within each medium's kind (TMDB numbers films and shows apart). A row
    stands when its scope is ``follow`` (a one-off request is not a follow) and it is not
    removed; a paused follow stands. A follow that is not the reader's own is not flagged: it
    named another account's ask, and closed the add to an account that could then never join it.

    Args:
        follows: The follow lookup.
        media: The media of the page.
        asks: Whether a follow is the reader's own; asked of the rows that stand only.

    Returns:
        The same media, in the same order, with ``followed`` set.
    """
    kinds: list[FollowKind] = ["movie" if medium.kind == "movie" else "show" for medium in media]
    answers = follows.find_all_by_refs([(ref_of(medium), kind) for medium, kind in zip(media, kinds, strict=True)])
    return [
        replace(medium, followed=any(row.scope == "follow" and row.removed_at is None and asks(row) for row in rows))
        for medium, rows in zip(media, answers, strict=True)
    ]


def _check_identifier(provider: str, provider_id: str) -> None:
    """Refuse an identifier that is not in its source's format, before any provider is asked.

    Args:
        provider: ``"tmdb"``, ``"tvdb"`` or ``"imdb"``.
        provider_id: The identifier as typed.

    Raises:
        AppBadRequest: ``request.invalid`` naming ``id``.
    """
    pattern = _ID_FORMAT.get(provider)
    if pattern is None or not pattern.fullmatch(provider_id):
        raise AppBadRequest(
            "The identifier is not in its source's format.",
            code=RefusalCode.REQUEST_INVALID,
            params={"fields": [_ID_FIELD]},
        )


def _unavailable(provider: str, exc: BaseException) -> AppUnavailable:
    """Build the refusal for a provider that did not answer, and log why.

    Args:
        provider: The provider asked.
        exc: What the call raised.

    Returns:
        ``provider.key_refused`` when the provider refused the key, ``provider.unavailable``
        otherwise, naming the provider.
    """
    logger.warning("acquisition_lookup_failed", provider=provider, error=str(exc))
    return provider_refusal(provider, exc)


def _held_under(medium: SearchedMedium, twins: list[SearchedMedium]) -> SearchedMedium:
    """Choose the number a medium its provider lists several times is shown under.

    A follow and a library item each keep the one number they were made with: shown under another, a film already
    followed or held offered to be followed again.

    Args:
        medium: The medium under its first number, flagged.
        twins: The same under its other numbers, flagged.

    Returns:
        It under the number it is followed by, else held by, else its first; with what any of them holds.
    """
    if not twins:
        return medium
    known = (medium, *twins)
    followed, owned = any(one.followed for one in known), any(one.owned for one in known)
    return replace(
        max(known, key=lambda one: (one.followed, one.owned)),
        followed=followed,
        owned=owned,
        owned_copy=next((one.owned_copy for one in known if one.owned_copy is not None), None),
        external_ids=medium.external_ids,
    )


def _medium_of(candidate: RankedResult) -> SearchedMedium:
    """Map a scored candidate to a search result.

    The ``kind`` tag is read off the candidate's own ``media_type`` rather than from the chain
    that produced it: films and shows are ranked in a single pass over the union, so there is no
    per-chain context left to inherit, and the provider's own classification is the more honest
    source anyway.

    Args:
        candidate: The ranked provider candidate.

    Returns:
        The tagged result.
    """
    result = candidate.result
    # provider_id is a str on SearchResult but an int on the wire; a provider that ever returns a
    # non-numeric id must not fail the whole search.
    try:
        provider_id = int(result.provider_id)
    except (TypeError, ValueError):
        provider_id = 0
    return SearchedMedium(
        provider=result.provider,
        provider_id=provider_id,
        title=result.display_title or result.title,
        year=result.year,
        kind="tv" if str(result.media_type) == "tv" else "movie",
        poster_url=result.poster_url or None,
        overview=result.overview or None,
        score=candidate.score,
        external_ids=result.external_ids,
    )
