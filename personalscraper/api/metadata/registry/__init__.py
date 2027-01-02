"""Provider registry for capability-keyed, circuit-aware metadata provider dispatch.

The registry owns provider instantiation and exposes ordered, capability-keyed
access to providers. It replaces the hardcoded ``self._tmdb`` / ``self._tvdb``
pattern across all consumers (DESIGN §1.1, §5.2).
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import (
    TYPE_CHECKING,
    Any,
    Generic,
    Literal,
    TypeVar,
    cast,
    overload,
)

from personalscraper.api._contracts import Named
from personalscraper.api.metadata._contracts import (
    ArtworkProvider,
    EpisodeFetcher,
    KeywordProvider,
    MovieDetailsProvider,
    RatingProvider,
    Searchable,
    TvDetailsProvider,
    VideoProvider,
)
from personalscraper.api.metadata._contracts import (
    RecommendationProvider as RecommendationProvider,
)
from personalscraper.api.metadata.registry._errors import (
    RegistryConfigError as RegistryConfigError,
)
from personalscraper.api.metadata.registry._errors import (
    UnknownProviderError as UnknownProviderError,
)
from personalscraper.api.metadata.registry._errors import (
    WrongSemanticBug,
)
from personalscraper.api.metadata.registry._events import (
    LockedCapabilityUnresolved,
    ProviderFallbackTriggered,
    RegistryBootValidated,
    RegistryFanOutCompleted,
)
from personalscraper.api.metadata.registry._events import (
    ProviderExhaustedEvent as ProviderExhaustedEvent,
)
from personalscraper.api.metadata.registry._semantics import (
    CAPABILITY_KEYS,
    CHAIN_CAPABILITIES,
    FAN_OUT_CAPABILITIES,
    LOCKED_CAPABILITIES,
    mode_for,
)

# ``AttemptOutcome`` / ``ProviderMatch`` / ``RegistryProviderName`` are defined
# canonically in the leaf module
# :mod:`personalscraper.api.metadata.registry._types` so that ``_events`` can
# import them at runtime without an import cycle (this ``__init__`` imports
# ``_events``; defining them here would make ``_events`` → ``__init__`` →
# ``_events`` cyclic). They are re-exported with explicit ``X as X`` aliases
# (mypy strict ``no_implicit_reexport``) so the public import path
# ``from personalscraper.api.metadata.registry import AttemptOutcome, ProviderMatch``
# (and ``RegistryProviderName``) keeps resolving for all existing callers.
# See ``_types.py`` for the ``RegistryProviderName`` dual-surface rationale
# (DESIGN §5.3). Moved out of this module in arch-cleanup-2 Phase 5 to make
# registry events round-trippable.
from personalscraper.api.metadata.registry._types import (
    AttemptOutcome as AttemptOutcome,
)
from personalscraper.api.metadata.registry._types import (
    ProviderMatch as ProviderMatch,
)
from personalscraper.api.metadata.registry._types import (
    RegistryProviderName as RegistryProviderName,
)
from personalscraper.core.circuit import CircuitState
from personalscraper.core.health_window import HealthWindow
from personalscraper.logger import get_logger

log = get_logger("registry")

if TYPE_CHECKING:
    from personalscraper.api.transport._policy import CircuitPolicy, RetryPolicy
    from personalscraper.conf.models.providers import ProvidersConfig
    from personalscraper.config import Settings
    from personalscraper.core.event_bus import Event, EventBus

# ---------------------------------------------------------------------------
# Module-private sentinel — never exported
# ---------------------------------------------------------------------------

_INTERNAL_TOKEN = object()

# The provider whose id names a medium, per chain: it is never moved behind another for its health, so a show
# is asked of TVDB first and a film of TMDB first, and no other provider's id is written in theirs.
_NAMING_PROVIDER: dict[type, str] = {
    MovieDetailsProvider: "tmdb",
    TvDetailsProvider: "tvdb",
    EpisodeFetcher: "tvdb",
}

# ---------------------------------------------------------------------------
# Named Protocol — re-exported from ``api._contracts``
# ---------------------------------------------------------------------------
#
# ``Named`` lives in :mod:`personalscraper.api._contracts` and is re-exported above
# (via the ``from ... import Named`` at the top of this module) so that
# registry callers keep their existing import path; type narrowing in
# ``get()`` / ``providers_for()`` still uses ``cast(Named, ...)`` because
# ``self._providers`` is typed as ``dict[str, object]`` and the runtime
# structural check is unnecessary — boot validation guarantees every
# registered provider declares ``provider_name``.


# ---------------------------------------------------------------------------
# Mode enum
# ---------------------------------------------------------------------------


class Mode(StrEnum):
    """Capability dispatch mode. Source of truth: ``_semantics.py``."""

    CHAIN = "chain"
    FAN_OUT = "fan_out"
    LOCKED = "locked"
    DIRECT = "direct"


# ---------------------------------------------------------------------------
# Frozen dataclasses (DESIGN §5.3)
# ---------------------------------------------------------------------------

C = TypeVar("C")
_A = TypeVar("_A", bound=ArtworkProvider)
_K = TypeVar("_K", bound=KeywordProvider)
_V = TypeVar("_V", bound=VideoProvider)
_R = TypeVar("_R", bound=RecommendationProvider)


@dataclass(frozen=True)
class ProviderStatus:
    """Per-provider runtime status snapshot.

    The ``provider_name`` field carries the same identifier that the
    concrete provider classes declare under ``provider_name: ClassVar[str]``
    (cf. ``MetadataClient`` family). It is intentionally named to mirror
    the Protocol attribute introduced by ``Named``.
    """

    provider_name: RegistryProviderName
    circuit_state: CircuitState
    failure_count_recent: int
    last_success_at: datetime | None
    last_failure_at: datetime | None
    last_latency_ms: float | None
    health_score: float | None = None

    def __post_init__(self) -> None:
        """Validate failure_count_recent >= 0 after frozen dataclass init."""
        if self.failure_count_recent < 0:
            raise ValueError("ProviderStatus.failure_count_recent must be ≥ 0")


@dataclass(frozen=True)
class ConfigIssue:
    """One structured row inside ``RegistryConfigError`` (see §7.1).

    Carries a stable ``code`` so tests can assert on a closed set of issue codes
    rather than substring-matching the human message.
    """

    code: Literal[
        "missing_credentials",
        "protocol_mismatch",
        "unknown_provider",
        "empty_chain_section",
        "locked_capability_orphan",
    ]
    section: str
    provider: RegistryProviderName | None
    message: str


@dataclass(frozen=True)
class LockedProvider(Generic[C]):
    """Provider bound to a specific id with full provenance.

    Construction is package-private: only ``_make_locked()`` builds instances.
    Calling ``LockedProvider(...)`` directly raises ``TypeError``.

    Note:
        The ``_token`` field is a runtime sentinel — it should never be
        referenced by external code. The underscore prefix is the only
        convention enforcement; a stricter ``__new__``-based hide would
        clutter the dataclass without materially improving safety.
        Trade-off accepted at design time (cycle 1 review, 2026-05-27).
    """

    provider: C
    bound_id: str
    source_match: ProviderMatch
    translated_via: str | None
    _token: object = field(default=None, repr=False)

    def __post_init__(self) -> None:
        """Validate sentinel token to block direct construction."""
        if self._token is not _INTERNAL_TOKEN:
            raise TypeError("LockedProvider can only be constructed via the registry's internal _make_locked() helper.")


@dataclass(frozen=True)
class FanOutResult(Generic[C]):
    """Result of a ``fan_out`` call — values + per-provider provenance.

    Empty ``values`` is not an error; caller may inspect ``attempted`` to
    distinguish "0 providers eligible" from "N tried, none returned data".

    The fields are :class:`tuple` (not ``list``) so the frozen-dataclass
    invariant is honoured: a ``list`` on a frozen dataclass is mutable
    in place, which contradicts the immutability contract the registry
    relies on for event-bus payloads and cross-thread provenance
    (PR review cycle 4, finding I5).
    """

    values: tuple[C, ...]
    attempted: tuple[AttemptOutcome, ...]


# ---------------------------------------------------------------------------
# Package-private LockedProvider constructor
# ---------------------------------------------------------------------------


def _make_locked(
    *,
    provider: C,
    bound_id: str,
    source_match: ProviderMatch,
    translated_via: str | None,
) -> LockedProvider[C]:
    """Package-private constructor for ``LockedProvider``.

    Only called by ``ProviderRegistry.locked()``.
    """
    return LockedProvider(
        provider=provider,
        bound_id=bound_id,
        source_match=source_match,
        translated_via=translated_via,
        _token=_INTERNAL_TOKEN,
    )


# ---------------------------------------------------------------------------
# ProviderRegistry public shell
# ---------------------------------------------------------------------------


def _index_of(providers_config: ProvidersConfig) -> dict[type, tuple[str, ...]]:
    """Order each capability's providers as configured.

    Args:
        providers_config: The providers section.

    Returns:
        Capability → provider names, the lowest priority value first.
    """
    return {
        capability: tuple(
            name for name, _ in sorted(getattr(providers_config, section, {}).items(), key=lambda kv: kv[1])
        )
        for section, capability in CAPABILITY_KEYS.items()
    }


def _close_all(providers: Mapping[str, object]) -> None:
    """Close each client that can be, one failure stopping none.

    Args:
        providers: ``name → client``.
    """
    for name, provider in list(providers.items()):
        try:
            close = getattr(provider, "close", None)
            if callable(close):
                close()
        except Exception as e:
            log.debug("registry_provider_close_failed", provider=name, exc_type=type(e).__name__)


class ProviderRegistry:
    """Registry of metadata providers, capability-keyed and circuit-aware.

    Instantiated once at pipeline boot from settings + providers_config.
    Validates config at construction; refuses to construct on any
    inconsistency. A client once built is kept until :meth:`close`; which providers
    serve each capability, and in what order, is only ever replaced whole
    (:meth:`reorder`, :meth:`reload`).
    """

    def __init__(
        self,
        *,
        settings: Settings,
        event_bus: EventBus,
        cb_policy: CircuitPolicy,
        providers_config: ProvidersConfig,
        language: str,
        retry: RetryPolicy | None = None,
    ) -> None:
        """Initialize the registry by instantiating providers and validating config.

        Args:
            settings: Project settings (for credentials).
            event_bus: EventBus for transport instrumentation (required per
                project architectural contract — event-bus 0.14.0).
            cb_policy: CircuitPolicy applied to all provider transports.
            providers_config: Parsed ProvidersConfig from config/providers.json5.
            language: The metadata language the TMDB and TVDB clients ask in
                (``scraper.language``).
            retry: Optional RetryPolicy override forwarded to the metadata
                clients that accept one (TMDB / TVDB). ``None`` (the default,
                and every pipeline path) keeps each provider's own policy. A
                registry built inside a web request passes ``max_attempts=1``
                so a dead provider cannot hold the request through the full
                backed-off retry loop (D1).

        Raises:
            RegistryConfigError: Aggregated config issues from validation.
        """
        from personalscraper.api.metadata.registry._factory import build_providers
        from personalscraper.api.metadata.registry._validation import validate_config

        self._language = language
        # The shared backends (OMDb), so a façade built later by :meth:`reload` spends the same budget.
        self._backends: dict[str, object] = {}
        # Built once, no longer listed by any capability: not served, kept for the calls under way.
        self._off: frozenset[str] = frozenset()
        self._source: Callable[[], ProvidersConfig] | None = None
        self._followed: ProvidersConfig | None = None
        self._follow_lock = threading.Lock()
        self._event_bus = event_bus
        self._settings = settings
        self._cb_policy = cb_policy
        self._retry = retry
        self._providers_config = providers_config

        # Collect all unique provider names from any section
        provider_names_set: set[str] = set()
        for section_name in CAPABILITY_KEYS:
            section = getattr(providers_config, section_name, {})
            provider_names_set.update(section.keys())
        provider_names = sorted(provider_names_set)

        # Instantiate providers with cleanup on failure
        instantiated: list[object] = []
        try:
            self._providers: dict[str, object] = build_providers(
                provider_names, settings, cb_policy, event_bus, retry, language=language, backends=self._backends
            )
            instantiated.extend(self._providers.values())

            # Validate config — aggregated, never fail-fast
            issues = validate_config(providers_config, self._providers, settings)
            if issues:
                raise RegistryConfigError(issues)
        except BaseException:
            # Cleanup on failure (DESIGN §6.1.f)
            for p in instantiated:
                try:
                    close = getattr(p, "close", None)
                    if callable(close):
                        close()
                except Exception as e:
                    log.debug(
                        "registry_boot_cleanup_failed",
                        provider=getattr(p, "provider_name", "?"),
                        exc_type=type(e).__name__,
                    )
            raise

        # Build raw ordered index: capability → provider names (sorted by priority). Neither the mapping nor an
        # order is ever changed in place: :meth:`reorder` binds a new mapping, so a reader holds a whole one.
        self._index: dict[type, tuple[str, ...]] = {}
        self._reorder_lock = threading.Lock()
        self._index = _index_of(providers_config)

        # Emit boot-validated event
        self._event_bus_safe_emit(
            RegistryBootValidated(
                providers=tuple(self._providers),
                capabilities={cap.__name__: tuple(names) for cap, names in self._index.items()},
            )
        )

        log.info(
            "registry_boot_loaded",
            providers_count=len(self._providers),
            capabilities_count=len(self._index),
        )

    # --- The order of a capability ---

    def reorder(self, capability: type, names: Sequence[str]) -> None:
        """Replace the configured order of one capability's providers, whole.

        Safe while other threads read: a reader gets the former order or the new one, never a mix.

        Args:
            capability: The capability.
            names: The same providers as configured, each once, in their new order.

        Raises:
            ValueError: ``names`` is not a reordering of the capability's providers.
        """
        with self._reorder_lock:
            current = self._index.get(capability, ())
            if sorted(names) != sorted(current):
                raise ValueError(f"{capability.__name__}: {list(names)} is no reordering of {list(current)}")
            self._index = {**self._index, capability: tuple(names)}

    # --- The settings saved while the process runs ---

    def follow(self, source: Callable[[], ProvidersConfig]) -> None:
        """Take the providers section from ``source`` before each use, :meth:`reload`ing when it changes.

        Args:
            source: Answers the section as it is now: the same object while nothing changed.
        """
        self._source = source
        self._followed = None

    def reload(self, providers_config: ProvidersConfig) -> None:
        """Replace which providers serve each capability, and in what order, whole.

        A provider newly listed is built; one no longer listed is not served any more, and keeps its client so
        that the calls under way finish. Nothing moves when the section is refused.

        Args:
            providers_config: The new providers section.

        Raises:
            RegistryConfigError: The section is inconsistent, or a provider's credential is missing.
        """
        from personalscraper.api.metadata.registry._factory import _BUILDERS, build_providers
        from personalscraper.api.metadata.registry._validation import validate_config

        index = _index_of(providers_config)
        listed = {name for names in index.values() for name in names}
        with self._reorder_lock:
            backends = dict(self._backends)
            # An unknown name is left to the validation, which says it.
            added = build_providers(
                sorted(name for name in listed if name in _BUILDERS and name not in self._providers),
                self._settings,
                self._cb_policy,
                self._event_bus,
                self._retry,
                language=self._language,
                backends=backends,
            )
            providers = {**self._providers, **added}
            issues = validate_config(
                providers_config, {name: providers[name] for name in listed if name in providers}, self._settings
            )
            if issues:
                _close_all(added)
                raise RegistryConfigError(issues)
            # The clients first: a reader of the new index finds each of its names.
            self._providers = providers
            self._backends = backends
            self._off = frozenset(providers) - listed
            self._providers_config = providers_config
            self._index = index

    def _refresh(self) -> None:
        """Take the followed section, if it changed; a refused one leaves the former providers and is logged."""
        if self._source is None:
            return
        with self._follow_lock:
            wanted = self._source()
            if wanted is self._followed:
                return
            # Kept before the reload: a refused section is logged once, not at every use.
            self._followed = wanted
            try:
                self.reload(wanted)
            except Exception as exc:  # noqa: BLE001 — whatever refuses it, the former providers stand
                issues = sorted({issue.code for issue in exc.issues}) if isinstance(exc, RegistryConfigError) else []
                log.warning("registry_reload_refused", error=type(exc).__name__, issues=issues)

    def _ordered(self, capability: type) -> list[str]:
        """Name a capability's providers in the order they are tried now.

        The configured order, save that a provider answering badly (:class:`HealthWindow`) goes after the
        others. The provider that names a medium of this chain is never moved.

        Args:
            capability: The capability.

        Returns:
            The names of the registered ones.
        """
        names = [name for name in self._index.get(capability, ()) if name in self._providers]
        naming = _NAMING_PROVIDER.get(capability)

        def _behind(name: str) -> bool:
            """Say whether the provider goes after the others.

            Args:
                name: A registered provider.

            Returns:
                Whether it answers badly and names no medium of this chain.
            """
            health = self._health(name)
            return name != naming and health is not None and health.poor()

        return sorted(names, key=_behind)

    def _health(self, name: str) -> HealthWindow | None:
        """Find the health window of a provider, without any call.

        Args:
            name: A registered provider.

        Returns:
            Its breaker's window, or its own ``health`` for a client that exposes no breaker; ``None``
            before its transport exists, or for a facade that has none.
        """
        provider = self._providers[name]
        circuit = getattr(provider, "circuit", None)
        health = getattr(provider if circuit is None else circuit, "health", None)
        return health if isinstance(health, HealthWindow) else None

    # --- The three semantic operations ---

    @overload
    def chain(self, capability: type[Searchable]) -> list[Searchable]: ...
    @overload
    def chain(self, capability: type[MovieDetailsProvider]) -> list[MovieDetailsProvider]: ...
    @overload
    def chain(self, capability: type[TvDetailsProvider]) -> list[TvDetailsProvider]: ...
    @overload
    def chain(self, capability: type[EpisodeFetcher]) -> list[EpisodeFetcher]: ...
    def chain(self, capability):  # type: ignore[no-untyped-def]
        """Ordered list of eligible providers for chain capabilities.

        Eligible = circuit CLOSED or HALF_OPEN (HALF_OPEN is probe — see DESIGN §7.6). A provider answering
        badly comes after the others (:meth:`_ordered`).

        Raises:
            WrongSemanticBug: if capability is not a chain capability.
        """
        from personalscraper.api.metadata.registry._factory import _eligible

        if capability not in CHAIN_CAPABILITIES:
            raise WrongSemanticBug(
                f"{capability.__name__} is not a chain capability — use the correct registry operation."
            )
        self._refresh()
        result: list[Any] = []
        for n in self._ordered(capability):
            provider = self._providers[n]
            if not _eligible(provider):
                log.debug(
                    "registry_provider_skip",
                    provider=n,
                    capability=capability.__name__,
                    reason="circuit_open",
                )
                continue
            result.append(provider)
        return result

    def held_off(self, capability: type) -> list[str]:
        """Name the providers :meth:`chain` leaves out because their circuit is open.

        THEY WERE NOT ASKED: what the others answer never says that nobody holds the medium.

        Args:
            capability: The chain capability.

        Returns:
            Their names, in the chain's order.
        """
        from personalscraper.api.metadata.registry._factory import _eligible

        self._refresh()
        return [name for name in self._ordered(capability) if not _eligible(self._providers[name])]

    def fan_out(self, capability: type[RatingProvider]) -> FanOutResult[RatingProvider]:
        """All eligible providers for fan-out capabilities, with provenance.

        Returns a :class:`FanOutResult` carrying:

        * ``values`` — the eligible providers (circuit CLOSED or HALF_OPEN),
          in config order. May be empty — ``[]`` is not an error.
        * ``attempted`` — one :class:`AttemptOutcome` per provider that was
          configured but filtered out (currently only ``reason="circuit_open"``).

        Emits ``RegistryFanOutCompleted`` after every call (DESIGN §7.4, §7.5).
        The bus event continues to fire identically — the dataclass return is
        for synchronous callers wanting provenance without subscribing.

        Raises:
            WrongSemanticBug: if capability is not a fan_out capability.
        """
        from personalscraper.api.metadata.registry._factory import _eligible

        if capability not in FAN_OUT_CAPABILITIES:
            raise WrongSemanticBug(
                f"{capability.__name__} is not a fan_out capability — use the correct registry operation."
            )
        self._refresh()
        names = self._index.get(capability, ())
        eligible: list[Any] = []
        attempted: list[AttemptOutcome] = []
        for n in names:
            if n not in self._providers:
                continue
            provider_name = RegistryProviderName(n)
            provider = self._providers[n]
            if not _eligible(provider):
                log.debug(
                    "registry_provider_skip",
                    provider=n,
                    capability=capability.__name__,
                    reason="circuit_open",
                )
                attempted.append(AttemptOutcome(provider=provider_name, reason="circuit_open"))
                continue
            eligible.append(provider)

        log.info(
            "registry_fan_out_partial",
            capability=capability.__name__,
            providers_tried=len(names),
            providers_eligible=len(eligible),
        )
        self._event_bus_safe_emit(
            RegistryFanOutCompleted(
                capability=capability.__name__,
                attempted=tuple(attempted),
                eligible=len(eligible),
            )
        )
        return FanOutResult(values=tuple(eligible), attempted=tuple(attempted))

    @overload
    def locked(
        self,
        capability: type[_A],
        match: ProviderMatch,
    ) -> LockedProvider[_A] | None: ...
    @overload
    def locked(
        self,
        capability: type[_K],
        match: ProviderMatch,
    ) -> LockedProvider[_K] | None: ...
    @overload
    def locked(
        self,
        capability: type[_V],
        match: ProviderMatch,
    ) -> LockedProvider[_V] | None: ...
    @overload
    def locked(
        self,
        capability: type[_R],
        match: ProviderMatch,
    ) -> LockedProvider[_R] | None: ...
    def locked(self, capability, match):  # type: ignore[no-untyped-def]
        """Provider bound to match's id — match's own provider only.

        Algorithm (DESIGN §6.4):
            1. Try match's own provider (must implement the capability and
               be circuit-eligible).
            2. Return None + emit LockedCapabilityUnresolved otherwise.

        Cross-provider ID translation was removed (API-TRANSPORT-03): its
        only implementation returned an empty mapping, so the translation
        branch could never bind a provider. Cross-provider ID resolution
        now lives in the external-ids flow, upstream of this call.

        Raises:
            WrongSemanticBug: if capability is not a locked capability.
        """
        from personalscraper.api.metadata.registry._factory import _eligible

        if capability not in LOCKED_CAPABILITIES:
            raise WrongSemanticBug(
                f"{capability.__name__} is not a locked capability — use the correct registry operation."
            )

        # 1. Match's own provider
        self._refresh()
        own = None if match.provider in self._off else self._providers.get(match.provider)
        if own is not None and isinstance(own, capability) and _eligible(own):
            return _make_locked(
                provider=own,
                bound_id=match.id,
                source_match=match,
                translated_via=None,
            )

        # 2. Nothing found — no cross-provider translation path exists
        self._event_bus_safe_emit(
            LockedCapabilityUnresolved(
                capability=capability.__name__,
                match=match,
                chain_tried=self._index.get(capability, ()),
            )
        )
        log.warning(
            "registry_locked_unresolved",
            capability=capability.__name__,
            match=str(match),
        )
        return None

    # --- Direct dispatch ---

    def get(self, provider_name: str) -> Named:
        """Return a provider by name.

        Raises:
            UnknownProviderError: if name is not registered.
        """
        self._refresh()
        if provider_name not in self._providers or provider_name in self._off:
            raise UnknownProviderError(provider_name)
        return cast(Named, self._providers[provider_name])

    # --- Introspection ---

    def operations(self) -> dict[type, Mode]:
        """Capability → Mode map. Includes Mode.DIRECT for IDValidator."""
        return {capability: mode_for(capability) for capability in CAPABILITY_KEYS.values()}

    def status(self) -> dict[str, ProviderStatus]:
        """Per-provider circuit state and health score snapshot."""
        result: dict[str, ProviderStatus] = {}
        self._refresh()
        for name, provider in self._providers.items():
            if name in self._off:
                continue
            circuit = getattr(provider, "circuit", None)
            # ``circuit.state`` is a :class:`CircuitState` enum; tests compare
            # `status[name].circuit_state == CircuitState.HALF_OPEN` directly,
            # so we keep the enum identity end-to-end instead of stringifying
            # (the Phase 23 stringify attempt broke the propagation tests).
            state_obj = getattr(circuit, "state", None) if circuit else None
            if isinstance(state_obj, CircuitState):
                state_value = state_obj
            else:
                state_value = CircuitState.CLOSED  # defensive normalization
            health = self._health(name)
            result[name] = ProviderStatus(
                provider_name=RegistryProviderName(name),
                circuit_state=state_value,
                failure_count_recent=(getattr(circuit, "failure_count_recent", 0) if circuit else 0),
                last_success_at=(getattr(circuit, "last_success_at", None) if circuit else None),
                last_failure_at=(getattr(circuit, "last_failure_at", None) if circuit else None),
                last_latency_ms=(getattr(circuit, "_last_latency_ms", None) if circuit else None),
                health_score=None if health is None else health.score(),
            )
        return result

    def providers_for(self, capability: type) -> list[Named]:
        """Every provider of a capability, open circuits included, in the order they are tried now.

        Args:
            capability: The capability.

        Returns:
            The providers; one answering badly comes after the others (:meth:`_ordered`).
        """
        self._refresh()
        return [cast(Named, self._providers[n]) for n in self._ordered(capability)]

    def close(self) -> None:
        """Release per-provider resources. Safe to call multiple times."""
        _close_all(self._providers)

    def _event_bus_safe_emit(self, event: Event) -> None:
        """Emit event safely; catch and log any bus failure (never propagates).

        The bus is always a real EventBus per project architectural contract
        (event-bus 0.14.0): no None permitted. Tests pass a MockEventBus.
        """
        try:
            self._event_bus.emit(event)
        except Exception as exc:
            log.warning(
                "registry_event_emit_failed",
                event_class=type(event).__name__,
                exc_type=type(exc).__name__,
            )

    # --- Chain iteration emit helpers (DESIGN §6.2 / §7.4) ---
    #
    # These two helpers centralise event construction for chain-iteration
    # call sites (movie_service, tv_service, existing_validator, indexer
    # backfill_ids). Callers iterate ``self._registry.chain(Capability)``
    # themselves; on each per-provider skip they call
    # ``emit_provider_fallback`` with the appropriate reason, and on full
    # exhaustion they call ``emit_provider_exhausted`` before raising
    # :class:`ProviderExhausted`.
    #
    # Originally scheduled for sub-phase 7.3 of the registry plan, but
    # absorbed into 7.1 because the first chain-iteration site
    # (``MovieServiceMixin._match_movie_candidates``) depends on these
    # helpers. See commit body for the plan-ordering correction.
    #
    # Promoted from leading-underscore to public names in Phase 22
    # (DESIGN §7.4): 11+ external call sites consume these — they are
    # de-facto public API.

    def emit_provider_fallback(
        self,
        *,
        capability: str,
        from_provider: str,
        reason: Literal["circuit_open", "network", "empty_result", "other"],
        item: dict[str, Any],
        to_provider: str | None = None,
        exc_type: str | None = None,
    ) -> None:
        """Emit :class:`ProviderFallbackTriggered` from a chain iteration site.

        Args:
            capability: Capability Protocol name (e.g. ``"MovieDetailsProvider"``).
            from_provider: The provider being skipped.
            reason: Closed enum — must match ``ProviderFallbackTriggered.reason``.
                ``"other"`` covers unclassified Exception (Phase 21, DESIGN §6.2
                fallback-on-unknown-failure semantics).
            item: Item context for diagnostics (title/year/media_type).
            to_provider: Next provider in the chain, if known at emit time.
                The chain iterator typically does not know ``to_provider`` ahead
                of the next iteration; leave empty when unknown.
            exc_type: Exception class name when ``reason`` is ``"network"`` or
                ``"other"``.
        """
        self._event_bus_safe_emit(
            ProviderFallbackTriggered(
                capability=capability,
                from_provider=from_provider,
                to_provider=to_provider or "",
                reason=reason,
                exc_type=exc_type,
                item=item,
            )
        )

    def emit_provider_exhausted(
        self,
        *,
        capability: str,
        attempted: Sequence[AttemptOutcome],
        item: dict[str, Any],
    ) -> None:
        """Emit :class:`ProviderExhaustedEvent` after all chain providers failed.

        Caller is responsible for raising
        :class:`personalscraper.api.metadata.registry._errors.ProviderExhausted`
        after this emission — the event is for observers, the exception is
        for control flow.

        Args:
            capability: Capability Protocol name.
            attempted: Per-provider outcomes for the exhausted chain. Accepts
                any :class:`Sequence` so chain iterators can pass the mutable
                ``list`` they accumulated; the emit boundary freezes it into
                a ``tuple`` (PR review cycle 4, finding I5).
            item: Item context (title/year/media_type) for diagnostics.
        """
        self._event_bus_safe_emit(
            ProviderExhaustedEvent(
                capability=capability,
                attempted=tuple(attempted),
                item=item,
            )
        )
