"""TrackerRegistry — query trackers in priority order and rank merged results.

Implements DESIGN §6.4: a multi-tracker orchestrator that calls each
configured TorrentSearchable in priority order, collects all TrackerResult
instances, and returns them ranked via ``rank()``. Failures of individual
trackers are logged and do not abort the search.
"""

from __future__ import annotations

import xml.parsers.expat
from collections.abc import Callable, Collection
from typing import TYPE_CHECKING, Final

import requests

from personalscraper.api._contracts import ApiError, CircuitOpenError, MediaType
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.api.tracker._contracts import TorrentSearchable
from personalscraper.api.tracker._errors import TrackerAuthError
from personalscraper.api.tracker._ranking import RankingConfig, rank
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire._dedup import SearchOutcome
    from personalscraper.api.transport._http import HttpTransport

log = get_logger("api.tracker.registry")

#: What the registry tells its outcome callback about one tracker's search: ``None`` when the tracker answered,
#: else the kind of the failure (see :func:`failure_kind`).
OutcomeCallback = Callable[[str, str | None], None]

#: ``failure_kind`` of a refused identifier (HTTP 401/403, Torznab 100-102).
KIND_AUTH: Final = "auth"
#: ``failure_kind`` of a call the breaker refused because its circuit is open.
KIND_CIRCUIT: Final = "circuit"
#: ``failure_kind`` of a call that went unanswered: a timeout, a connection error or an HTTP status ≥ 500.
KIND_TIMEOUT: Final = "timeout"
#: ``failure_kind`` of a call the tracker answered, with an error body or an unreadable payload.
KIND_API: Final = "api"


def failure_kind(exc: BaseException) -> str:
    """Name what a failed call into a tracker says about the tracker (what ``TrackerHealth`` records).

    Four kinds: ``auth`` (the identifier was refused), ``circuit`` (the breaker is open), ``timeout`` (no answer:
    a timeout, a connection error, an HTTP status ≥ 500) and ``api`` (the tracker answered, with an error body
    or a payload that does not parse: it is up).

    Args:
        exc: The exception the call raised.

    Returns:
        One of :data:`KIND_AUTH`, :data:`KIND_CIRCUIT`, :data:`KIND_TIMEOUT`, :data:`KIND_API`.
    """
    if isinstance(exc, TrackerAuthError):
        return KIND_AUTH
    if isinstance(exc, CircuitOpenError):
        return KIND_CIRCUIT
    if isinstance(exc, ApiError):
        return KIND_TIMEOUT if exc.http_status >= 500 else KIND_API
    if isinstance(exc, requests.RequestException):
        return KIND_TIMEOUT
    return KIND_API


class TrackerRegistry:
    """Coordinates searches across multiple TorrentSearchable providers.

    Trackers are queried in the order given by ``priority``. Trackers not
    present in ``trackers`` are silently skipped. Exceptions raised by a
    tracker's ``search()`` are logged at warning level and do not
    propagate — partial results from healthy trackers are still ranked
    and returned.

    Attributes:
        _trackers: Map of tracker name → TorrentSearchable instance.
        _priority: Ordered list of tracker names (highest priority first).
        _ranking: RankingConfig applied to merged results.
    """

    def __init__(
        self,
        trackers: dict[str, TorrentSearchable],
        priority: list[str],
        ranking: RankingConfig,
        priority_by_media_type: dict[str, list[str]] | None = None,
        on_outcome: OutcomeCallback | None = None,
        health: Callable[[str], bool] | None = None,
        unbuilt_for_failure: Collection[str] = (),
    ) -> None:
        """Initialize the registry.

        Args:
            trackers: Map of tracker name → TorrentSearchable instance.
            priority: Ordered list of tracker names (highest priority first)
                used as the fallback when no per-media-type override
                applies.
            ranking: Ranking configuration applied to merged results.
            priority_by_media_type: Optional ``{media_type: [tracker, …]}``
                overrides keyed by the value passed to
                :meth:`search_all`. Provider-ids feature, sub-phase 12.1
                — DESIGN §6.7. ``None`` or ``{}`` falls back to
                ``priority`` for every call.
            on_outcome: Called by :meth:`search_candidates` once per tracker queried, with the tracker's name
                and ``None`` when it answered or the failure kind when it did not (K5 health recording; the
                seam ``TrackerHealth.on_search_outcome`` plugs into). ``None`` (the default) is today's
                behaviour. A callback that raises is logged and never breaks the search.
            health: Answers ``True`` for a tracker the engine switched off for a failure
                (``TrackerHealth.disabled``); asked at every search, so a process that built the registry once
                sees a later switch-off and a lift without a restart. Such a tracker is not queried, not counted
                as queried and reports no outcome. ``None`` (the default) skips nothing.
            unbuilt_for_failure: Names of the enabled trackers the factory built no client for because the
                engine had switched them off for a failure when this process started. A search cannot ask
                them, and names them held off like a tracker switched off since: what they hold is not known,
                so the search is read in part and concludes no miss.
        """
        self._unbuilt_for_failure = frozenset(unbuilt_for_failure)
        self._health = health
        self._on_outcome = on_outcome
        self._trackers = trackers
        self._priority = priority
        self._priority_by_media_type: dict[str, list[str]] = priority_by_media_type or {}
        self._ranking = ranking

    @property
    def ranking(self) -> RankingConfig:
        """Return the :class:`RankingConfig` applied to merged results.

        Read-only accessor over the private ``_ranking`` field. Exposed so the
        ``grab --dry-run`` preview can run the SAME hard-filter → dedup → rank
        tail the real grab runs (F4): the preview reaches the registry (the
        ``GrabOrchestrator`` is ``None`` when no torrent client is configured,
        so its ``_ranking`` is out of reach) and needs the identical ranking
        source. This is the very object the composition root passes to both this
        registry and the orchestrator (``config.ranking``), so preview and run
        can never diverge on ranking.

        Returns:
            The ranking configuration for this registry.
        """
        return self._ranking

    def _report(self, tracker: str, kind: str | None) -> None:
        """Tell the outcome callback one tracker's outcome; a fault in it never reaches the search.

        Args:
            tracker: The tracker's name.
            kind: ``None`` when the tracker answered, else the failure kind.
        """
        if self._on_outcome is None:
            return
        try:
            self._on_outcome(tracker, kind)
        except Exception:  # recording health is a side effect: the search must not fail for it
            log.warning("tracker_outcome_callback_failed", tracker=tracker, exc_info=True)

    def _held_off(self, tracker: str) -> bool:
        """Say whether the engine holds the tracker off for a failure right now.

        Args:
            tracker: The tracker's name.

        Returns:
            ``True`` when ``health`` is set and answers so; the tracker is then left out of the search.
        """
        if self._health is not None and self._health(tracker):
            log.info("tracker_skipped_disabled_by_failure", tracker=tracker)
            return True
        return False

    def _priority_for(self, media_type: str | None) -> list[str]:
        """Return the tracker order to use for the given ``media_type``.

        Falls back to ``self._priority`` whenever the override map has
        no matching key — DESIGN §6.7 explicitly allows unlisted media
        types to use the global default.
        """
        if media_type is None:
            return self._priority
        return self._priority_by_media_type.get(media_type, self._priority)

    def clients(self) -> dict[str, TorrentSearchable]:
        """Return the enabled trackers' clients the engine does not hold off for a failure right now.

        For a caller that reads a capability other than search (the account-statistics poll): the same
        clients, so the same rate limits and circuits, as a search uses.

        Returns:
            Tracker name → its client.
        """
        return {name: client for name, client in self._trackers.items() if not self._held_off(name)}

    def queryable_for(self, media_type: str) -> set[str]:
        """Return the set of tracker names queryable for *media_type*.

        Intersects ``_priority_for(media_type)`` with the trackers actually
        present in ``self._trackers`` whose client is not ``None``.  This is
        the same set :meth:`search_candidates` would iterate without ``only`` — every name
        in the returned set is guaranteed to produce a non-``None`` client
        and be counted in ``queried_names``.

        Args:
            media_type: ``"movie"`` or ``"tv"`` — the string form of
                :class:`~personalscraper.api._contracts.MediaType`.

        Returns:
            Set of tracker names that would be queried for the given
            media type.
        """
        priority = self._priority_for(media_type)
        return {name for name in priority if self._trackers.get(name) is not None and not self._held_off(name)}

    def search_all(
        self,
        query: str,
        media_type: MediaType = MediaType.MOVIE,
        year: int | None = None,
    ) -> list[tuple[TrackerResult, int]]:
        """Search all configured trackers and return ranked merged results.

        Args:
            query: Search query string.
            media_type: Either "movie" or "tv" (provider-specific dialects honored downstream).
                Also used as the lookup key for the optional
                ``priority_by_media_type`` override map — when present
                with a matching key, that order replaces the global
                ``priority`` for this call.
            year: Optional release year to scope the search.

        Returns:
            Ranked list of ``(result, score)`` pairs, highest score first.
        """
        results: list[TrackerResult] = []
        for name in self._priority_for(str(media_type)):
            client = self._trackers.get(name)
            if client is None or self._held_off(name):
                continue
            try:
                results.extend(client.search(query, media_type, year))
            except (
                ApiError,
                CircuitOpenError,  # OPEN breaker on ONE tracker — see below
                requests.RequestException,
                ValueError,  # JSON decode, payload validation
                TypeError,  # response-shape drift (wrong type returned)
                xml.parsers.expat.ExpatError,  # malformed XML from c411 / Torznab
            ):
                # Operational failures (network, malformed payload, schema drift)
                # are logged and the surviving trackers' results are still ranked.
                # ``CircuitOpenError`` is NOT an ``ApiError`` (it is a plain
                # ``Exception``), so it has to be named explicitly: without it an
                # open breaker on a LOW-priority tracker escaped this loop and
                # discarded the results already collected from the healthy
                # HIGH-priority ones — the exact opposite of this method's
                # fail-soft contract, and the reason a since-removed tracker
                # once had to be disabled outright ("disabled to stop
                # CircuitOpenError crashing grab" in tracker.json5).
                # Programming errors (KeyError, AttributeError, …) are *not*
                # caught here — they indicate a code bug that must surface.
                # See ``TorrentSearchable`` Protocol docstring for the parse-drift
                # wrapping contract that tracker authors must satisfy.
                log.warning("tracker_search_failed", tracker=name, exc_info=True)
        return rank(results, self._ranking)

    def search_candidates(
        self,
        query: str,
        media_type: MediaType = MediaType.MOVIE,
        year: int | None = None,
        *,
        only: Collection[str] | None = None,
    ) -> SearchOutcome:
        """Search every tracker, or the named ones, and return a raw, un-ranked :class:`SearchOutcome`.

        Unlike :meth:`search_all`, this method:

        - returns the merged result list **un-ranked** (no ``rank()`` call) —
          the grab orchestrator applies hard-filters + dedup + ranking itself;
        - counts how many trackers were queried vs how many errored, so the
          caller can tell a transient outage (``all_errored`` → retryable) from
          a clean zero-hit search (→ terminal ``no_candidates``). See DESIGN §6.2.

        The per-tracker loop mirrors :meth:`search_all` — same priority order,
        same narrowed set of swallowed exceptions (operational failures logged;
        programming errors propagate). It splits them into ordered clauses that
        ``search_all`` does not need, because only this method reports the
        failure TAXON per tracker.

        Args:
            query: Search query string.
            media_type: ``MediaType.MOVIE`` or ``MediaType.TV``. Also the lookup
                key for the optional ``priority_by_media_type`` override map.
            year: Optional release year to scope the search.
            only: Names of the only trackers that may be queried: any other is not called, not counted as
                queried and reports no outcome. It restricts the priority order without changing it, and adds
                no tracker to it; an empty collection queries none. ``None`` (the default) queries them all.

        Returns:
            A :class:`~personalscraper.acquire._dedup.SearchOutcome` carrying the
            raw result list, ``trackers_queried`` / ``trackers_errored``, and
            ``errors`` — the per-tracker failure taxon (``auth`` / ``circuit`` /
            ``api``) the grab chain turns into an honest verdict (D4).
        """
        from personalscraper.acquire._dedup import (
            SearchOutcome,  # lazy: avoids api→acquire import cycle
        )

        all_results: list[TrackerResult] = []
        queried = 0
        errored_names: list[str] = []
        queried_names: list[str] = []
        held_off_names: list[str] = []
        errors: dict[str, str] = {}

        def _record_failure(tracker: str, taxon: str) -> None:
            """Log + book one swallowed per-tracker failure under its taxon.

            Same fail-soft contract as ``search_all``: operational failures are
            logged and counted; the surviving trackers' results stand. The taxon
            is what lets the caller tell a permanent breakage (``auth``) from an
            outage (``circuit`` / ``api``) instead of reading every all-errored
            search as ``trackers_unavailable`` (D4).
            """
            log.warning("tracker_search_failed", tracker=tracker, taxon=taxon, exc_info=True)
            errored_names.append(tracker)
            errors[tracker] = taxon

        for name in self._priority_for(str(media_type)):
            if only is not None and name not in only:
                continue
            client = self._trackers.get(name)
            if client is None:
                log.warning("tracker_unavailable", tracker=name)
                if name in self._unbuilt_for_failure:
                    # Switched off before this process started: the factory built no client, so it cannot
                    # be asked, lifted since or not. It is an enabled tracker left unread, never a miss.
                    held_off_names.append(name)
                continue
            if self._held_off(name):
                held_off_names.append(name)
                continue
            queried += 1
            queried_names.append(name)
            # Catch order is LOAD-BEARING (mirrors the chain's):
            #   * CircuitOpenError is NOT an ApiError (core/_contracts.py) — it
            #     needs its own clause or it escapes the loop entirely;
            #   * TrackerAuthError IS an ApiError subclass — it must precede its
            #     base, else a broken key is booked as a generic ``api`` failure
            #     and the terminal ``tracker_auth`` verdict can never fire.
            try:
                all_results.extend(client.search(query, media_type, year))
            except CircuitOpenError as exc:
                # An OPEN breaker degrades the outcome instead of erasing it: the
                # healthy trackers' results stand. When EVERY tracker is
                # circuit-open the caller now reads ``circuit_open`` rather than a
                # vague outage.
                _record_failure(name, "circuit")
                self._report(name, failure_kind(exc))
            except TrackerAuthError as exc:
                # Broken passkey / API key: permanent until an operator fixes it.
                _record_failure(name, "auth")
                self._report(name, failure_kind(exc))
            except (
                ApiError,
                requests.RequestException,
                ValueError,  # JSON decode, payload validation
                TypeError,  # response-shape drift (wrong type returned)
                xml.parsers.expat.ExpatError,  # malformed XML from a Torznab indexer
            ) as exc:
                _record_failure(name, "api")
                self._report(name, failure_kind(exc))
            else:
                self._report(name, None)
        return SearchOutcome(
            results=all_results,
            trackers_queried=queried,
            trackers_errored=len(errored_names),
            errored_names=errored_names,
            queried_names=queried_names,
            errors=errors,
            held_off_names=held_off_names,
        )

    def transports(self) -> dict[str, HttpTransport]:
        """Return a ``{tracker name → HttpTransport}`` map for the grab seam.

        The grab orchestrator passes these transports to ``resolve_source`` /
        ``fetch_torrent_source`` (DESIGN §6.1). Only clients exposing a non-None
        ``_open_transport`` are included — a non-triggering PEEK at the
        already-materialized transport. No new public surface is added.

        Crucially, this peeks ``_open_transport`` (NOT a login-triggering lazy
        ``_transport`` property). Every tracker wired today builds its transport
        eagerly at construction, so the peek always yields it; the indirection is
        the contract that keeps a login-style tracker safe: such a client would
        appear here ONLY once it logged in during a prior search — exactly when
        ``resolve_source`` needs its transport — and no spurious bootstrap login
        is ever fired by building this map.

        Returns:
            Dict mapping each tracker's lowercase wire name to its (materialized)
            transport.
        """
        result: dict[str, HttpTransport] = {}
        for name, client in self._trackers.items():
            transport = getattr(client, "_open_transport", None)
            if transport is not None:
                result[name] = transport
        return result

    def close(self) -> None:
        """Release the HttpTransport owned by each tracker client.

        Iterates ``self._trackers`` and calls ``close()`` on each client's
        already-materialized transport (peeked via ``_open_transport``) when
        present. Unlike ``ProviderRegistry.close()`` — which delegates to each
        provider's own ``close()`` — tracker clients expose no ``close()`` of
        their own, so the transport is closed directly. The parity with
        ``ProviderRegistry.close()`` is the fail-soft *shape*: iterate a
        copied list, swallow per-client exceptions at DEBUG level, and close
        as a no-op when the registry is empty — not the close target.

        Per-client exceptions are caught, logged at DEBUG level, and do not
        propagate — a failing close on one tracker must not prevent the others
        from releasing their sessions.

        Peeks ``_open_transport`` (NOT a login-triggering lazy ``_transport``
        property): a read-only command may tear the registry down before a
        login-style tracker ever materialized its transport. The peek returns
        None in that case, so close() closes ONLY materialized transports and
        never fires a spurious bootstrap login at teardown — which would
        otherwise hit the network and break the network-free-until-first-use
        guarantee. No lazy tracker is wired today; the peek is what keeps the
        guarantee free for the next one.
        """
        for name, client in list(self._trackers.items()):
            transport = getattr(client, "_open_transport", None)
            if transport is None:
                continue
            close_fn = getattr(transport, "close", None)
            if not callable(close_fn):
                continue
            try:
                close_fn()
            except Exception as exc:  # noqa: BLE001
                log.debug(
                    "tracker_transport_close_failed",
                    tracker=name,
                    exc_type=type(exc).__name__,
                )
