"""TVDB v4 metadata provider.

Bootstrap login is **deferred**: `__init__` only records credentials; the
one-shot ``HttpTransport(NoAuth) → POST /login → JWT`` exchange runs on first
real HTTP call via the lazy ``_transport`` property. The main client then uses
``BearerAuth(jwt)``. All responses unwrapped via ``_tvdb_parsers.unwrap()``.
Returns typed models from ``_base.py``. Zero untyped dicts in public signatures.

Rationale (Phase 14, ``feat/registry``): the original synchronous bootstrap
forced every ``TVDBClient(...)`` construction — including registry boot,
test-suite collection, and CLI smoke paths — to hit the live TVDB API. By
moving the call to first use, the registry can be constructed (and exercised
in unit tests) without network access; only callers that actually invoke an
API method incur the bootstrap.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import replace
from functools import cached_property
from typing import TYPE_CHECKING, Any, ClassVar, Final, Literal

import requests
from rapidfuzz import fuzz

from personalscraper.api._contracts import TVDB_BOOTSTRAP, ApiError, CircuitOpenError, MediaType, ProviderName
from personalscraper.api.metadata._base import (
    ArtworkItem,
    EpisodeInfo,
    MediaDetails,
    MetadataClient,
    SearchResult,
    SeasonDetails,
    Video,
)
from personalscraper.api.metadata._contracts import (
    ArtworkProvider,
    EpisodeFetcher,
    MovieDetailsProvider,
    Searchable,
    TvDetailsProvider,
    VideoProvider,
)
from personalscraper.api.metadata._tvdb_parsers import (
    aired_seasons,
    map_language,
    parse_artworks,
    parse_media_details,
    parse_search_result,
    parse_season_details,
    parse_videos,
    unwrap,
)
from personalscraper.api.metadata._tvdb_texts import EpisodeText, ProviderText
from personalscraper.api.metadata._tvdb_translated import TranslatedLists
from personalscraper.api.metadata.title_mode import TitleMode, current_title_mode
from personalscraper.api.transport._auth import BearerAuth, NoAuth
from personalscraper.api.transport._http import HttpTransport
from personalscraper.api.transport._policy import (
    CircuitPolicy,
    RateLimitPolicy,
    RetryPolicy,
    TransportPolicy,
)
from personalscraper.logger import get_logger
from personalscraper.text_utils import holds_double_encoding, media_processor, repair_mojibake_tree

if TYPE_CHECKING:
    from personalscraper.core.circuit import CircuitBreaker
    from personalscraper.core.event_bus import EventBus

log = get_logger("api.tvdb")

_DEFAULT_CIRCUIT = CircuitPolicy(failure_threshold=5, cooldown_seconds=300.0)
_DEFAULT_RATE = RateLimitPolicy(requests_per_second=20.0)
_DEFAULT_RETRY = RetryPolicy(max_attempts=4)

#: How many pages (500 episodes each) are read of a whole show's list: a longer one is refused at its first page.
#: The longest dailies run to about 16,000 episodes: no show meets it, only a list that would never end.
_WHOLE_SHOW_PAGES = 60

# Minimum rapidfuzz WRatio (0-100) between the expected title and a title TVDB holds for the series
# for ``TVDBClient.validate_id`` to confirm a cross-referenced id: the scraper's auto-accept bar
# (``HIGH_CONFIDENCE`` 0.8 in ``scraper/_match_score.py``, not imported: the API layer never imports the scraper).
_TITLE_CONFIRM_SCORE = 80.0

#: How TVDB names the providers whose ids a film is looked for by, the surest first.
_REMOTE_SOURCES: Final = {"imdb": "IMDB", "tmdb": "TheMovieDB.com"}

# The provider's own id of the record an endpoint reads, for the log line of a repaired answer.
_RECORD_IN_PATH = re.compile(r"^/(series|movies)/(\d+)")


def _pages_of(links: dict[str, Any], page: int) -> int:
    """Return how many pages a list holds, from the links served with one of them.

    Args:
        links: The page's links; ``total_items`` and ``page_size`` say the whole list's length.
        page: The page's number, from 0.

    Returns:
        The number of pages; at least one more than those read while a next one is named.
    """
    named = page + (2 if links.get("next") else 1)
    total, size = links.get("total_items"), links.get("page_size")
    if isinstance(total, int) and isinstance(size, int) and size > 0:
        return max(named, -(-total // size))
    return named


class ProviderTitleUnreadableError(ApiError):
    """The provider's title of a show or a film still holds the marks of a double encoding.

    Raised by :meth:`TVDBClient.get_series` and :meth:`TVDBClient.get_movie` when no title the
    provider served is clean (the translated one was set aside, the default one is marked): the
    title would name the item's folder and its sheet, so the item is not scraped rather than filed
    under a corrupted name. The scrape reports it as ``details_failed`` with this class as its cause
    (``errorClass``), which the catalogues word. It is the default
    (:attr:`~personalscraper.api.metadata.title_mode.TitleMode.STRICT`); a reader whose answer names
    nothing opts out with :attr:`~personalscraper.api.metadata.title_mode.TitleMode.AS_SERVED`.
    """


class TVDBClient(
    MetadataClient,
    Searchable,
    MovieDetailsProvider,
    TvDetailsProvider,
    EpisodeFetcher,
    ArtworkProvider,
    VideoProvider,
):
    """TVDB v4 API metadata provider.

    Authentication: POST /login with API key → JWT Bearer token (TTL = 30 days).
    Bootstrap done once at __init__ via a one-shot HttpTransport(NoAuth).
    Main transport uses BearerAuth(jwt).

    Composes the atomic capability protocols from
    :mod:`personalscraper.api.metadata._contracts`: :class:`Searchable`,
    :class:`MovieDetailsProvider`, :class:`TvDetailsProvider`,
    :class:`EpisodeFetcher`, :class:`ArtworkProvider`,
    :class:`VideoProvider`. Does *not* compose :class:`KeywordProvider`
    (TVDB has no equivalent endpoint — :meth:`get_keywords` raises
    NotImplementedError) nor :class:`IDValidator` (cross-provider ID
    validation flows through :mod:`personalscraper.scraper._xref`, which
    calls :meth:`validate_id` — provided structurally, not inherited — to
    confirm a TVDB id another provider supplied).
    """

    REQUIRED_CREDS: ClassVar[list[str]] = ["TVDB_API_KEY"]
    provider_name: ClassVar[str] = "tvdb"
    # Phase 22 (DESIGN §7.6): TVDB defers JWT bootstrap to first HTTP call,
    # so the CircuitBreaker (which lives on the main HttpTransport) does
    # not exist before bootstrap. Mark the class so the registry
    # eligibility gate treats a pre-bootstrap ``circuit is None`` as
    # eligible rather than warning + rejecting.
    _registry_lazy_circuit: ClassVar[bool] = True

    def __init__(
        self,
        api_key: str,
        *,
        language: str = "fr-FR",
        circuit: CircuitPolicy | None = None,
        retry: RetryPolicy | None = None,
        event_bus: EventBus,
    ) -> None:
        """Initialize TVDB client *without* contacting the API.

        The bootstrap ``POST /login`` exchange is **deferred** to the first
        real HTTP call; see :meth:`_ensure_transport`. Construction is pure
        Python: it stores credentials, language, circuit policy and the
        event bus, then leaves ``self._transport`` unset until first access
        on the lazy property.

        Args:
            api_key: TVDB API key (Negotiated Contract type, no PIN needed).
            language: Default language for API queries (2-char pipeline code, e.g. "fr").
            circuit: Optional custom CircuitPolicy override for bootstrap + main transport.
            retry: Optional custom RetryPolicy override for BOTH the bootstrap
                login and the main transport. A caller with a deadline (a web
                request) passes ``max_attempts=1`` here so a dead TVDB cannot
                hold the worker thread through four backed-off attempts (D1);
                it is stored, never read back off the built transport, so the
                lazy bootstrap is not triggered.
            event_bus: Required :class:`EventBus` propagated to the bootstrap
                and main HTTP transports so their circuit breakers emit
                :class:`CircuitBreakerOpened` / ``Closed`` / ``HalfOpened``
                on transitions.
        """
        self._api_key = api_key
        self._tvdb_lang = map_language(language)
        self._language = language
        self._circuit_policy = circuit or _DEFAULT_CIRCUIT
        self._retry_policy = retry or _DEFAULT_RETRY
        self._event_bus = event_bus
        # Lazy: built on first access via the _transport property.
        self.__transport: HttpTransport | None = None
        # The sign-in's own transport, kept from one try to the next: its circuit counts the failures from one call to
        # the next, where a new one each time never opened and every call waited out a silent TVDB.
        self.__sign_in: HttpTransport | None = None
        # Cached reference to the main transport's CircuitBreaker. ``None``
        # until ``_ensure_transport`` runs the JWT bootstrap and constructs
        # the main transport (Phase 22 / DESIGN §7.6). Reading
        # :attr:`circuit` pre-bootstrap returns ``None``, which the
        # registry eligibility gate treats as eligible via the
        # ``_registry_lazy_circuit`` marker — eligibility checks never
        # trigger HTTP.
        self._circuit_breaker: CircuitBreaker | None = None

    def _ensure_transport(self) -> HttpTransport:
        """Run the bootstrap login and build the main transport (idempotent).

        On first invocation, opens a bootstrap ``HttpTransport``
        with ``NoAuth``, exchanges the API key for a JWT via ``POST /login``,
        then builds and caches the main ``HttpTransport`` configured with
        ``BearerAuth(jwt)``. Subsequent calls return the cached instance.
        The sign-in keeps its transport, so that its circuit opens when TVDB
        stays silent.

        Returns:
            The fully wired main transport.

        Raises:
            TypeError: If the ``/login`` response is not a dict (provider
                contract violation).
            ApiError: Propagated from the underlying transport when the
                bootstrap HTTP call fails (e.g. invalid credentials → 401).
            CircuitOpenError: The sign-in failed too often to be tried now.
        """
        if self.__transport is not None:
            return self.__transport

        resp = self._sign_in_transport().post("/login", data={"apikey": self._api_key})
        if not isinstance(resp, dict):
            raise TypeError(f"Expected dict response from TVDB login, got {type(resp).__name__}")
        jwt = resp["data"]["token"]

        # Main transport with JWT.
        main_policy = TVDBClient.policy(jwt, circuit=self._circuit_policy, retry=self._retry_policy)
        self.__transport = HttpTransport(main_policy, event_bus=self._event_bus)
        # Cache the CircuitBreaker reference so :attr:`circuit` reads it
        # directly without re-triggering :meth:`_ensure_transport` — see
        # the ``circuit`` property and DESIGN §7.6 (Phase 22).
        self._circuit_breaker = self.__transport._circuit
        # Its connections alone are given back: a request signing in beside this one may still be using it.
        self._sign_in_transport().close()
        return self.__transport

    def _sign_in_transport(self) -> HttpTransport:
        """Return the transport the sign-in is made through, the same one at every try.

        Returns:
            It, without authentication.
        """
        if self.__sign_in is None:
            self.__sign_in = HttpTransport(
                TransportPolicy(
                    provider_name=TVDB_BOOTSTRAP,
                    base_url="https://api4.thetvdb.com/v4",
                    auth=NoAuth(),
                    timeout_seconds=15.0,
                    retry=self._retry_policy,
                    circuit=self._circuit_policy,
                    rate_limit=_DEFAULT_RATE,
                ),
                event_bus=self._event_bus,
            )
            self._circuit_breaker = self.__sign_in._circuit
        return self.__sign_in

    @property
    def _transport(self) -> HttpTransport:
        """Lazy accessor for the main HTTP transport.

        Triggers :meth:`_ensure_transport` on first access; subsequent reads
        return the cached transport. Defined as a property (rather than an
        attribute set in ``__init__``) so that construction stays
        network-free — see module docstring for the registry-boot
        rationale.
        """
        return self._ensure_transport()

    @_transport.setter
    def _transport(self, value: HttpTransport) -> None:
        """Setter preserved for test fixtures that inject a mock transport.

        Several unit tests bypass the bootstrap entirely by constructing
        the client via ``__new__`` and assigning ``client._transport =
        mock``. The setter writes to the cached backing field so those
        assignments still short-circuit :meth:`_ensure_transport`. It also
        mirrors the cached :attr:`_circuit_breaker` from the new
        transport (when the mock exposes ``_circuit``) so that
        :attr:`circuit` reads the injected breaker instead of ``None``.

        Args:
            value: The transport (real or mock) to use directly.
        """
        self.__transport = value
        # Mirror the breaker cache when the injected transport carries one.
        # Plain MagicMocks return another MagicMock for any attribute, which
        # is fine — production code paths only assert eligibility on the
        # CircuitBreaker.state, and tests can override as needed.
        circuit_ref = getattr(value, "_circuit", None)
        if circuit_ref is not None:
            self._circuit_breaker = circuit_ref

    @property
    def circuit(self) -> CircuitBreaker | None:
        """Expose the underlying circuit breaker for external consumers.

        Returns ``None`` before the JWT bootstrap was tried, and the
        sign-in's own breaker while the sign-in fails — each
        CircuitBreaker is constructed lazily by :meth:`_ensure_transport`
        on first HTTP access. Reading this property is **HTTP-free**: it
        only consults the cached reference set by
        :meth:`_ensure_transport` and never triggers a bootstrap (Phase
        22, DESIGN §7.6).

        Registry eligibility checks (:func:`_eligible` in
        ``api.metadata.registry._factory``) treat a ``None`` return from
        a class marked ``_registry_lazy_circuit = True`` as eligible.
        """
        return self._circuit_breaker

    @classmethod
    def policy(
        cls,
        jwt_token: str,
        *,
        circuit: CircuitPolicy | None = None,
        retry: RetryPolicy | None = None,
    ) -> TransportPolicy:
        """Build the TransportPolicy for TVDB.

        Args:
            jwt_token: JWT Bearer token from POST /login.
            circuit: Optional custom CircuitPolicy override.
            retry: Optional custom RetryPolicy override — how a caller with a
                deadline (a web request) bounds the transport instead of
                mutating private policy state after construction (D1).

        Returns:
            A TransportPolicy configured for TVDB v4.
        """
        return TransportPolicy(
            provider_name=ProviderName.TVDB,
            base_url="https://api4.thetvdb.com/v4",
            auth=BearerAuth(jwt_token),
            timeout_seconds=15.0,
            retry=retry if retry is not None else _DEFAULT_RETRY,
            circuit=circuit if circuit is not None else _DEFAULT_CIRCUIT,
            rate_limit=_DEFAULT_RATE,
            visible_text=True,
        )

    # -- Helpers ------------------------------------------------------------

    def _get(self, path: str, params: dict[str, object] | None = None) -> Any:
        """GET request with envelope unwrapping.

        Args:
            path: API path appended to base URL.
            params: Optional query parameters.

        Returns:
            Unwrapped data payload (dict or list).
        """
        return self._get_with_links(path, params)[0]

    def _get_with_links(self, path: str, params: dict[str, object] | None = None) -> tuple[Any, dict[str, Any]]:
        """GET request with envelope unwrapping, keeping the envelope's page links.

        TVDB serves ``links`` BESIDE ``data``, not in it: once the envelope is off, nothing says that a list goes on.

        Args:
            path: API path appended to base URL.
            params: Optional query parameters.

        Returns:
            ``(unwrapped data payload, the page links)``; the links are empty for an answer of one page.
        """
        raw = self._transport.get(path, params=params)
        if not isinstance(raw, dict):
            raise TypeError(f"Expected dict response from TVDB, got {type(raw).__name__}")
        # Some of the provider's texts are served double-encoded (UTF-8 read as cp1252, encoded
        # again): every text leaves the client through here, so one repair covers titles, overviews,
        # aliases and translations of shows and episodes alike.
        data, tally = repair_mojibake_tree(unwrap(raw))
        if tally.whole or tally.segment or tally.left:
            record = _RECORD_IN_PATH.match(path)
            fields: dict[str, object] = {
                "path": path,
                "repaired_whole": tally.whole,
                "repaired_segment": tally.segment,
                "left_marked": tally.left,
            }
            if record is not None:
                fields["series_id" if record.group(1) == "series" else "movie_id"] = int(record.group(2))
            if tally.whole or tally.segment:
                log.info("tvdb_text_repaired", **fields)
            else:
                log.warning("tvdb_text_marks_left", **fields)
        links = raw.get("links")
        return data, links if isinstance(links, dict) else {}

    def _get_dict(self, path: str, params: dict[str, object] | None = None) -> Any:
        """GET request returning unwrapped dict.

        Args:
            path: API path.
            params: Optional query parameters.

        Returns:
            Unwrapped data payload as dict.

        Raises:
            TypeError: If the unwrapped data is a list.
        """
        result = self._get(path, params=params)
        if isinstance(result, list):
            raise TypeError(f"Expected dict from {path}, got list")
        return result

    def map_language(self, pipeline_code: str) -> str:
        """Map a 2-char pipeline language code to 3-char TVDB code.

        Args:
            pipeline_code: 2-char ISO code (e.g. "fr").

        Returns:
            3-char TVDB code (e.g. "fra").
        """
        return map_language(pipeline_code)

    # -- Protocol: search ---------------------------------------------------

    def search(
        self,
        title: str,
        year: int | None = None,
        media_type: MediaType = MediaType.MOVIE,
    ) -> list[SearchResult]:
        """Search TVDB for series or movies.

        Args:
            title: Search query.
            year: Optional year filter.
            media_type: "movie" or "tv" (→ "series" for TVDB).

        Returns:
            List of SearchResult.
        """
        tvdb_type = "series" if media_type == "tv" else "movie"
        params: dict[str, object] = {"query": title, "type": tvdb_type}
        if year is not None:
            params["year"] = str(year)
        return self.search_series(title, year=year) if media_type == "tv" else self.search_movie(title, year=year)

    def search_series(
        self,
        title: str,
        year: int | None = None,
    ) -> list[SearchResult]:
        """Search TVDB for TV series.

        Args:
            title: Series title.
            year: Optional first-air year filter.

        Returns:
            List of SearchResult.
        """
        # NFC-normalize: NFD folder names (macOS/NTFS) don't match TVDB's
        # NFC-indexed titles (see TMDBClient._search_paginated). Idempotent.
        params: dict[str, object] = {"query": unicodedata.normalize("NFC", title), "type": "series"}
        if year is not None:
            params["year"] = str(year)
        data = self._get("/search", params=params)
        if not isinstance(data, list):
            return []
        return [parse_search_result(item, "tvdb", language=self._tvdb_lang) for item in data]

    def search_movie(
        self,
        title: str,
        year: int | None = None,
    ) -> list[SearchResult]:
        """Search TVDB for movies.

        Args:
            title: Movie title.
            year: Optional release year filter.

        Returns:
            List of SearchResult.
        """
        # NFC-normalize: NFD folder names (macOS/NTFS) don't match TVDB's
        # NFC-indexed titles (see TMDBClient._search_paginated). Idempotent.
        params: dict[str, object] = {"query": unicodedata.normalize("NFC", title), "type": "movie"}
        if year is not None:
            params["year"] = str(year)
        data = self._get("/search", params=params)
        if not isinstance(data, list):
            return []
        return [parse_search_result(item, "tvdb", language=self._tvdb_lang) for item in data]

    def _apply_translation(self, raw: dict[str, Any], translations_path: str) -> dict[str, Any]:
        """Overlay the configured-language name/overview onto an extended payload.

        TVDB ``/extended`` responses carry the DEFAULT-language ``name`` /
        ``overview`` (usually English). The client is configured with a
        language (``fr-FR`` → ``fra``) that details calls must honour, so
        this fetches ``/translations/{lang}`` and, when a non-empty
        translated field exists, replaces the payload's field in place.

        Fail-soft: a missing translation (TVDB 404) or any API error keeps
        the default-language payload — never blocks a scrape.

        Args:
            raw: Unwrapped ``data`` dict from an ``/extended`` call.
            translations_path: Translation endpoint path for the same entity
                (e.g. ``/series/123/translations/fra``).

        Returns:
            The same ``raw`` dict, with ``name``/``overview`` translated when
            available, and ``overviewLocalized`` set when the synopsis was.
        """
        try:
            translated = self._get_dict(translations_path)
        except ApiError:
            return raw
        name = translated.get("name")
        if isinstance(name, str) and name.strip():
            if holds_double_encoding(name):
                # A title that names a folder is never filed corrupted: the default-language name stays.
                log.warning("tvdb_translated_title_marked", path=translations_path)
            else:
                raw["name"] = name
        overview = translated.get("overview")
        if isinstance(overview, str) and overview.strip():
            raw["overview"] = overview
            raw["overviewLocalized"] = True
        return raw

    def get_synopsis(self, provider_id: str, media_type: MediaType) -> str | None:
        """Read a title's synopsis in the client's language, in one call: its translation alone.

        NOT fail-soft, unlike :meth:`_apply_translation`: the library's fill tells « no translation » (a 404)
        from an outage by what this raises.

        Args:
            provider_id: The title's TVDB id.
            media_type: "movie" or "tv".

        Returns:
            The synopsis, or ``None`` when the translation holds none.

        Raises:
            ApiError: The call failed (404 included), or TVDB answered something else than a JSON object.
        """
        kind = "movies" if media_type == MediaType.MOVIE else "series"
        translated = self._get(f"/{kind}/{provider_id}/translations/{self._tvdb_lang}")
        if not isinstance(translated, dict):
            raise ApiError(
                provider="tvdb", http_status=0, message=f"Expected JSON object, got {type(translated).__name__}"
            )
        overview = translated.get("overview")
        return overview.strip() or None if isinstance(overview, str) else None

    def series_text(self, series_id: int, language: str | None) -> ProviderText:
        """Read a series' title and synopsis as TVDB holds them in one language, nothing overlaid.

        NOT fail-soft: « this language has none » (a 404) is an empty answer, anything else raises.

        Args:
            series_id: TVDB series ID.
            language: 3-letter TVDB code; ``None`` for the record's default language.

        Returns:
            The two texts, empty where the language holds none.

        Raises:
            ApiError: The call failed, or TVDB answered something else than a JSON object.
        """
        path = f"/series/{series_id}/extended" if language is None else f"/series/{series_id}/translations/{language}"
        try:
            raw = self._get(path)
        except ApiError as exc:
            if language is not None and exc.http_status == 404:
                return ProviderText()
            raise
        if not isinstance(raw, dict):
            raise ApiError(provider="tvdb", http_status=0, message=f"Expected JSON object, got {type(raw).__name__}")
        return ProviderText.of(raw)

    def episode_texts(self, series_id: int, language: str | None) -> list[EpisodeText]:
        """Read every episode's title and synopsis as TVDB holds them in one language.

        NOT fail-soft: a language with no list (a 404) is an empty answer, anything else raises.

        Args:
            series_id: TVDB series ID.
            language: 3-letter TVDB code; ``None`` for the default list.

        Returns:
            The episodes placed in a season, each with its id and number.

        Raises:
            ApiError: The call failed, or the list runs past the pages read of one show.
        """
        path = f"/series/{series_id}/episodes/default" + (f"/{language}" if language else "")
        try:
            _, episodes = self._season_episode_pages(path, None)
        except ApiError as exc:
            if language is not None and exc.http_status == 404:
                return []
            raise
        return [EpisodeText.of(episode) for episode in episodes]

    def get_series(self, series_id: int, *, include_episodes: bool = False) -> MediaDetails:
        """Fetch extended series details (configured-language title/overview).

        Args:
            series_id: TVDB series ID.
            include_episodes: When ``True``, passes ``?meta=episodes`` so the
                response includes the full ``episodes`` array (otherwise the
                key is ``null``).  Only enable this on paths that actually
                consume the episode counts (e.g. the media-sheet); the
                payload is significantly larger.

        Returns:
            Populated MediaDetails.
        """
        params: dict[str, object] | None = None
        if include_episodes:
            params = {"meta": "episodes"}
        raw = self._get_dict(f"/series/{series_id}/extended", params=params)
        # The default-language name, before the translation overlays ``name`` in place.
        default_name = raw.get("name")
        raw = self._apply_translation(raw, f"/series/{series_id}/translations/{self._tvdb_lang}")
        details = parse_media_details(raw, "tvdb")
        self._refuse_unreadable_title(details, "series", series_id)
        if isinstance(default_name, str) and default_name.strip() and not holds_double_encoding(default_name):
            details = replace(details, default_title=default_name)
        return details

    @staticmethod
    def _refuse_unreadable_title(details: MediaDetails, kind: str, record_id: int) -> None:
        """Refuse a show or a film whose title, once translated, still holds the marks of a double encoding.

        The title names the item's folder and its sheet: it is never filed corrupted. A translated
        title that kept the marks was set aside by :meth:`_apply_translation`, so what remains here
        is the default-language title. A reader that named the mode
        :attr:`~personalscraper.api.metadata.title_mode.TitleMode.AS_SERVED` gets it as served,
        with a warning: its answer names no folder, no file and no NFO title.

        Args:
            details: The parsed details, with the translation overlaid when it was clean.
            kind: ``"series"`` or ``"movies"``, for the message.
            record_id: The provider's id of the record.

        Raises:
            ProviderTitleUnreadableError: When ``details.title`` holds the marks, in the strict mode.
        """
        if holds_double_encoding(details.title):
            mode = current_title_mode()
            log.warning("tvdb_title_unreadable", kind=kind, record_id=record_id, mode=mode.value)
            if mode is TitleMode.AS_SERVED:
                return
            raise ProviderTitleUnreadableError(
                provider="tvdb",
                http_status=0,
                message=f"The title of {kind}/{record_id} is corrupted at the provider, and no clean one is served",
            )

    def get_tv(self, provider_id: str | int) -> MediaDetails:
        """TvDetailsProvider Protocol alias for :meth:`get_series`.

        Args:
            provider_id: TVDB series identifier (``str`` or ``int``).
                Non-numeric strings are converted to a uniform
                :class:`ApiError` rather than the bare ``ValueError``
                that ``int(...)`` would raise — keeps the Protocol
                contract clean for callers dispatching by capability.

        Returns:
            Populated MediaDetails.

        Raises:
            ApiError: Non-numeric ``provider_id`` (``http_status=0``).
        """
        try:
            numeric_id = int(provider_id)
        except (TypeError, ValueError) as exc:
            raise ApiError(
                provider="tvdb",
                http_status=0,
                message=f"Non-numeric TVDB id rejected: {provider_id!r}",
            ) from exc
        return self.get_series(numeric_id, include_episodes=True)

    def titles_of(self, media_type: Literal["movie", "tv"], provider_id: int) -> tuple[str, ...]:
        """Read every title TVDB knows a medium by, in one call, as :meth:`TMDBClient.titles_of` does.

        Args:
            media_type: ``"movie"`` or ``"tv"``.
            provider_id: Its TVDB id.

        Returns:
            Its default name, its translations' and its aliases, each once.

        Raises:
            ApiError: TVDB failed or does not know the id.
        """
        record = "series" if media_type == "tv" else "movies"
        raw = self._get_dict(f"/{record}/{provider_id}/extended", params={"meta": "translations"})
        translations = raw.get("translations")
        rows = [*(raw.get("aliases") or [])]
        if isinstance(translations, dict):
            rows = [*(translations.get("nameTranslations") or []), *rows]
        names = [raw.get("name"), *(row.get("name") for row in rows if isinstance(row, dict))]
        return tuple(dict.fromkeys(name.strip() for name in names if isinstance(name, str) and name.strip()))

    def validate_id(
        self,
        provider_id: str,
        expected_title: str,
        expected_year: int | None,
    ) -> bool:
        """Confirm that TVDB serves ``provider_id`` as the series the scraper expects (Q5=B).

        Called by the external-ids pass (:func:`personalscraper.scraper._xref.resolve_external_ids`)
        for a TVDB id that another provider supplied (TMDB's ``external_ids``), so a retired or
        wrong id never reaches the NFO. The id is confirmed only when all of these hold:

        - TVDB answers the series (a 404 means « this id does not exist »: ``False``);
        - the series TVDB returns carries the requested id (a redirect to another record is not
          the requested series);
        - one title of the series (its name in the client's language, its default name, its
          aliases) matches ``expected_title`` with a rapidfuzz WRatio of at least
          ``_TITLE_CONFIRM_SCORE`` (the scraper's auto-accept bar, 0.8), accents and case ignored;
        - when TVDB and the caller both know a year, they are at most one year apart. An unknown
          year on either side does not refuse the id: the title decides.

        A non-numeric id is ``False``. Any other failure (outage, open breaker, bad key, 5xx) is
        NOT an answer about the id: the exception propagates, so the caller logs its
        ``xref_validate_id_failed`` warning and keeps its previous behaviour for that case.

        The class does not inherit :class:`IDValidator` (see the class docstring): the method is
        the structural contract the pass relies on, nothing else dispatches by that capability.

        Args:
            provider_id: TVDB series id as supplied by the other provider.
            expected_title: Title the scraper believes the id points at.
            expected_year: Release year to compare within one year, or ``None`` to skip.

        Returns:
            ``True`` iff TVDB serves that very series under a matching title (and year when known).

        Raises:
            ApiError: TVDB failed for a reason other than 404 (the id is neither confirmed nor refused).
        """
        try:
            series_id = int(provider_id)
        except (TypeError, ValueError):
            return False
        try:
            raw = self._get_dict(f"/series/{series_id}/extended")
        except ApiError as exc:
            if exc.http_status != 404:
                raise
            log.info("tvdb_id_not_served", series_id=series_id)
            return False
        served_id = raw.get("id")
        if served_id is not None and str(served_id) != str(series_id):
            log.info("tvdb_id_served_other_record", series_id=series_id, served_id=served_id)
            return False
        # Default-language name and aliases first: ``_apply_translation`` overwrites ``name`` in place.
        titles = [raw.get("name")]
        titles.extend(a.get("name") for a in raw.get("aliases") or [] if isinstance(a, dict))
        raw = self._apply_translation(raw, f"/series/{series_id}/translations/{self._tvdb_lang}")
        titles.append(raw.get("name"))
        year = parse_media_details(raw, "tvdb").year
        if expected_year is not None and year is not None and abs(year - expected_year) > 1:
            log.info("tvdb_id_year_mismatch", series_id=series_id, tvdb_year=year, expected_year=expected_year)
            return False
        best = max(
            (
                fuzz.WRatio(expected_title, title, processor=media_processor)
                for title in titles
                if isinstance(title, str) and title.strip()
            ),
            default=0.0,
        )
        if best < _TITLE_CONFIRM_SCORE:
            log.info(
                "tvdb_id_title_mismatch",
                series_id=series_id,
                expected_title=expected_title,
                best_score=round(best, 1),
            )
            return False
        return True

    def get_movie(self, movie_id: str | int) -> MediaDetails:
        """Fetch extended movie details.

        Args:
            movie_id: TVDB movie ID (``int`` for direct TVDB calls,
                ``str`` to satisfy the :class:`MovieDetailsProvider`
                Protocol signature). Non-numeric strings are converted
                to a uniform :class:`ApiError`.

        Returns:
            Populated MediaDetails.

        Raises:
            ApiError: Non-numeric ``movie_id`` (``http_status=0``).
        """
        try:
            numeric_id = int(movie_id)
        except (TypeError, ValueError) as exc:
            raise ApiError(
                provider="tvdb",
                http_status=0,
                message=f"Non-numeric TVDB movie id rejected: {movie_id!r}",
            ) from exc
        raw = self._get_dict(f"/movies/{numeric_id}/extended")
        raw = self._apply_translation(raw, f"/movies/{numeric_id}/translations/{self._tvdb_lang}")
        details = parse_media_details(raw, "tvdb")
        self._refuse_unreadable_title(details, "movies", numeric_id)
        return details

    # -- Protocol: get_artwork_urls -----------------------------------------

    def get_artwork_urls(self, media_id: str, media_type: MediaType = MediaType.MOVIE) -> list[ArtworkItem]:
        """Fetch artwork for a series or movie.

        Args:
            media_id: TVDB ID.
            media_type: "movie" or "tv".

        Returns:
            List of ArtworkItem: the medium's own, then each season's as ``season_poster``, by the aired order.
        """
        # TVDB v4 endpoints: /movies/{id}/extended and /series/{id}/extended.
        # "tv" → "series" — naive pluralization (/tvs/) returns 400.
        endpoint = "series" if media_type == "tv" else "movies"
        raw = self._get_dict(f"/{endpoint}/{media_id}/extended")
        # A season's own images are listed among the show's: none of them is the show's, and its posters alone serve.
        listed = raw.get("artworks") or []
        items = parse_artworks([one for one in listed if not one.get("seasonId")])
        for number, record in aired_seasons(raw).items():
            of_season = [one for one in listed if one.get("seasonId") and one["seasonId"] == record.get("id")]
            items += [one for one in parse_artworks(of_season, season=number) if one.type == "season_poster"]
        return items

    def find_movie_id(self, remote_ids: Mapping[str, str]) -> str | None:
        """Find the film TVDB lists under another provider's id.

        A remote id is a number several sources share (a film, a show and a person may bear the same), so the film
        found must itself name that id for that very source.

        Args:
            remote_ids: The film's ids elsewhere, by provider (``imdb``, ``tmdb``).

        Returns:
            Its TVDB id; ``None`` when TVDB lists it under none of them.

        Raises:
            ApiError: TVDB did not answer.
        """
        for provider, source in _REMOTE_SOURCES.items():
            remote = remote_ids.get(provider)
            if not remote:
                continue
            try:
                found = self._get(f"/search/remoteid/{remote}")
            except ApiError as exc:
                if exc.http_status != 404:
                    raise
                continue
            for movie_id in [str(one["movie"]["id"]) for one in found or [] if (one.get("movie") or {}).get("id")]:
                named = self._get_dict(f"/movies/{movie_id}/extended").get("remoteIds") or []
                if any(one.get("sourceName") == source and str(one.get("id")) == remote for one in named):
                    return movie_id
        return None

    # -- Protocol: get_episodes ---------------------------------------------

    def get_episodes(self, series_id: str | int, season: int) -> list[EpisodeInfo]:
        """Fetch the episode list for a season — satisfies :class:`EpisodeFetcher`.

        Delegates to :meth:`get_series_episodes` and unwraps the
        episodes array.

        Args:
            series_id: TVDB series identifier (``str`` or ``int``).
            season: Season number.

        Returns:
            ``list[EpisodeInfo]`` for the requested season.
        """
        return self.get_series_episodes(int(series_id), season).episodes

    def get_series_episodes(self, series_id: int, season: int) -> SeasonDetails:
        """Fetch episodes for a specific season, titled in the client's language.

        The default-language list (``/episodes/default``) is the reference of which episodes the
        season holds and how they are numbered. The client's language (``/episodes/default/{lang}``)
        only names them, matched by TVDB episode id (both lists carry the same ids); an episode it
        does not name (``null``, or absent from it) keeps its default name, marked
        ``title_fallback``. When the client's language fails (any transport failure) or answers no
        episode of the season, every title is marked ``title_fallback``; a failure, the transport's own retries
        spent, marks them ``title_unread`` too: the language is not known to have no name, it was not read.

        Args:
            series_id: TVDB series ID.
            season: Season number.

        Returns:
            SeasonDetails.

        Raises:
            ApiError: When the default-language list does not answer: the season fails, as before
                this method asked the client's language, and no title is made up for it.
        """
        raw, episodes, fallback_ids, unread = self._titled_episodes(series_id, season)
        raw["episodes"] = episodes
        return parse_season_details(
            raw, "tvdb", str(series_id), season, fallback_ids=fallback_ids, titles_unread=unread
        )

    def get_every_episode(self, series_id: str | int, seasons: Sequence[int]) -> list[EpisodeInfo]:
        """Fetch every episode of a show at once, titled as :meth:`get_series_episodes` titles one season.

        TVDB lists a whole show in pages of 500: a show is read in two calls a page, whatever its number of seasons.

        Args:
            series_id: TVDB series identifier.
            seasons: The seasons the caller knows of; every season TVDB lists is answered.

        Returns:
            The episodes, each carrying its season, ordered by season.

        Raises:
            ApiError: When the default-language list does not answer, or runs past the pages read of one show.
        """
        raw, episodes, fallback_ids, _ = self._titled_episodes(int(series_id), None)
        by_season: dict[int, list[dict[str, Any]]] = {}
        for episode in episodes:
            by_season.setdefault(int(episode["seasonNumber"]), []).append(episode)
        return [
            info
            for season in sorted(by_season)
            for info in parse_season_details(
                {**raw, "episodes": by_season[season]}, "tvdb", str(series_id), season, fallback_ids=fallback_ids
            ).episodes
        ]

    @cached_property
    def _translated_lists(self) -> TranslatedLists:
        """The shows' lists in the client's language read lately."""
        return TranslatedLists()

    def _translated_episodes(self, series_id: int) -> list[dict[str, Any]]:
        """Read every episode of a show in the client's language, once per pass whatever its number of seasons.

        Args:
            series_id: TVDB series ID.

        Returns:
            The episodes placed in a season, not to be changed.

        Raises:
            ApiError: When the list does not answer; nothing is kept of it.
        """
        kept = self._translated_lists.get(series_id)
        if kept is None:
            _, kept = self._season_episode_pages(f"/series/{series_id}/episodes/default/{self._tvdb_lang}", None)
            if kept:
                self._translated_lists.put(series_id, kept)
        return kept

    def _titled_episodes(
        self, series_id: int, season: int | None
    ) -> tuple[dict[str, Any], list[dict[str, Any]], set[object], bool]:
        """Read a show's default-language episodes and name them in the client's language.

        Args:
            series_id: TVDB series ID.
            season: The season, or ``None`` for every one of them.

        Returns:
            ``(last page's data, the episodes, the ids of those not named in the client's language, whether that
            language's list did not answer)``.

        Raises:
            ApiError: When the default-language list does not answer.
        """
        translated: list[dict[str, Any]] = []
        unavailable: str | None = None
        unread = False
        try:
            translated = [
                ep for ep in self._translated_episodes(series_id) if season is None or ep["seasonNumber"] == season
            ]
        except (ApiError, CircuitOpenError, requests.RequestException) as exc:
            unavailable = str(exc) or type(exc).__name__
            # « Not found » is an answer: this language has no list. Any other failure read nothing.
            unread = not (isinstance(exc, ApiError) and exc.http_status == 404)
        else:
            if not translated:
                # An answer holding no episode of this season (none at all, or none placed in a
                # season) is read as the language unavailable, not as an empty season.
                unavailable = "empty"
        if unavailable is not None:
            log.warning(
                "tvdb_episodes_language_unavailable",
                series_id=series_id,
                season=season,
                language=self._tvdb_lang,
                error=unavailable,
            )

        raw, episodes = self._season_episode_pages(f"/series/{series_id}/episodes/default", season)
        # An episode with no id cannot be matched: it keeps its default name, never another's.
        translations = {ep["id"]: ep for ep in translated if ep.get("id") is not None}
        fallback_ids: set[object] = set()
        for ep in episodes:
            translation = translations.get(ep.get("id"))
            # A translated title that still holds the marks of a double encoding is « no translation »: an
            # episode's title names its file, so the default-list title is the one filed, marked fallback.
            if (
                translation is None
                or not str(translation.get("name") or "").strip()
                or holds_double_encoding(str(translation["name"]))
            ):
                fallback_ids.add(ep.get("id"))
                if holds_double_encoding(str(ep.get("name") or "")):
                    # No clean title is served at all: none is filed (the episode is named by its number).
                    ep["name"] = ""
                # A translation that is NAMED but whose name was set aside brought its overview with it, and an
                # overview names no file: it is kept beside the default title. An unnamed translation brings none.
                if (
                    translation is not None
                    and str(translation.get("name") or "").strip()
                    and translation.get("overview")
                ):
                    ep["overview"] = translation["overview"]
                continue
            ep["originalName"] = ep.get("name")
            ep["name"] = translation["name"]
            if translation.get("overview"):
                ep["overview"] = translation["overview"]
        return raw, episodes, fallback_ids, unread

    def _season_episode_pages(self, path: str, season: int | None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """Read every page of one season's episode list, keeping that season's episodes only — or of the whole show.

        The ``season`` query parameter is documented for the default-language endpoint alone:
        a list that answers other seasons too (or the specials) must not hand their episodes,
        whose numbers collide, to the asked season. An episode carrying no ``seasonNumber``
        cannot be placed and is dropped: it is given to no season, so no file is named after it.
        A translated list ignores ``season``: it is read whole (:meth:`_translated_episodes`).

        Args:
            path: The episodes endpoint (default language or a translated one).
            season: Season number, or ``None`` for every season.

        Returns:
            ``(last page's data, every page's episodes of the asked season)``.

        Raises:
            ApiError: Propagated from the transport; or a whole show longer than :data:`_WHOLE_SHOW_PAGES`.
        """
        all_episodes: list[dict[str, Any]] = []
        page = 0
        while True:
            params: dict[str, object] = {"page": page} if season is None else {"season": season, "page": page}
            raw, links = self._get_with_links(path, params=params)
            if not isinstance(raw, dict):
                raise TypeError(f"Expected dict from {path}, got {type(raw).__name__}")
            if season is None and _pages_of(links, page) > _WHOLE_SHOW_PAGES:
                # A list cut short would say a season whole that is not: the whole show stays unread.
                raise ApiError(
                    provider="tvdb", http_status=0, message="the show's episode list is too long to read at once"
                )
            all_episodes.extend(
                ep
                for ep in raw.get("episodes", []) or []
                if isinstance(ep, dict)
                and (isinstance(ep.get("seasonNumber"), int) if season is None else ep.get("seasonNumber") == season)
            )
            if not links.get("next"):
                return raw, all_episodes
            page += 1

    # -- Protocol: get_videos -----------------------------------------------

    def get_videos(self, media_id: str, media_type: MediaType, language: str) -> list[Video]:
        """Fetch videos/trailers for a series or movie.

        Videos are extracted from the extended response's ``trailers`` array.

        Args:
            media_id: TVDB ID.
            media_type: "movie" or "tv".
            language: ISO 639-1 language code.

        Returns:
            List of Video objects.
        """
        # TVDB v4 endpoints: /movies/{id}/extended and /series/{id}/extended.
        # "tv" → "series" — naive pluralization (/tvs/) returns 400.
        endpoint = "series" if media_type == "tv" else "movies"
        raw = self._get_dict(f"/{endpoint}/{media_id}/extended")
        return parse_videos(raw.get("trailers", []) or [])

    # -- Protocol: get_keywords / get_notations (not supported by TVDB) -----

    def get_keywords(self, media_id: str, media_type: MediaType) -> list[str]:
        """TVDB has no keywords endpoint. Falls back to TMDB."""
        raise NotImplementedError("tvdb does not support keywords")

    def get_notations(self, media_id: str, media_type: MediaType) -> None:
        """TVDB score is a popularity rank, not a rating."""
        raise NotImplementedError("tvdb does not support notations")
