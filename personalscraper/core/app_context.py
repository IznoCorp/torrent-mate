"""Process-scoped service bundle.

``AppContext`` is the long-lived service container constructed once per
process at the system boundary (CLI entry, launchd scan entry, future Web UI
or Watcher boot). It carries the services that EVERY pipeline run,
indexer scan, or trailer-CLI invocation needs: ``config`` (the typed JSON5
configuration), ``settings`` (Pydantic env-var settings), ``event_bus``
(the in-process :class:`EventBus`), and ``acquire`` (the acquisition lobe's
injection handle introduced in RP5c).

**Boundary-only rule** (DESIGN.md §Architecture, codified by the AST test
at ``tests/architecture/test_app_context_boundary.py``): internal
components MUST NOT receive AppContext "for convenience". Inject the
specific services they need (a ``Config``, a single ``MetadataClient``,
etc.) — never the whole bundle. The allowlist of authorized boundary
modules lives in the same test.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    # Imported under TYPE_CHECKING to avoid a circular import: ``Config``
    # and ``Settings`` may transitively import modules that reach back here.
    # The frozen dataclass stores them by reference; the runtime never
    # inspects their types.
    from personalscraper.acquire.context import AcquireContext
    from personalscraper.api.metadata.registry import ProviderRegistry
    from personalscraper.api.torrent.qbittorrent import QBitClient
    from personalscraper.api.torrent.transmission import TransmissionClient
    from personalscraper.app.trackers.health import TrackerHealth
    from personalscraper.conf.models.config import Config
    from personalscraper.config import Settings
    from personalscraper.core.decision_port import DecisionPort
    from personalscraper.core.destruction_port import DestructionPort
    from personalscraper.core.event_bus import EventBus
    from personalscraper.core.run_history_port import RunHistoryPort


@dataclass(frozen=True)
class AppContext:
    """Long-lived process-scoped service bundle.

    Constructed exactly once per process at the system boundary. Frozen
    because the bundle's identity is part of every event's correlation
    context — swapping a service mid-process would break invariants that
    later phases (subscribers, AST boundary test) rely on.

    Attributes:
        config: The typed JSON5 configuration loaded at boundary.
        settings: The Pydantic env-var settings (API keys, paths).
        event_bus: The in-process ``EventBus`` for cross-component events.
        provider_registry: The configured :class:`ProviderRegistry`
            instantiated at boot (DESIGN §5.2 / feat/registry §6.1). Bundles
            every metadata provider (TMDB, TVDB, OMDB, …) with circuit
            policy + event-bus instrumentation. Boundary modules read it to
            hand the registry (or specific capabilities) down to the
            components that need them — see the boundary allowlist in
            ``tests/architecture/test_app_context_boundary.py``.
        torrent_client: Active torrent client, or ``None`` when no torrent
            client is configured (DESIGN D3/D9). Boundary modules read this
            field to pass the client to pipeline steps without re-building it.
            Shared with the acquisition lobe (borrowed by ``AcquireContext``).
        acquire: Acquisition lobe injection handle (RP5c). Owns the
            :class:`~personalscraper.api.tracker._registry.TrackerRegistry`
            (migrated from RP5a) and the optional ``AcquireStore`` slot
            (filled by RP3). Built unconditionally at boot by the composition
            root; ``None`` only in legacy test fixtures that construct
            ``AppContext`` directly without the boundary.
        tracker_health: The record of every tracker's health (K5), built over ``acquire.db`` and wired into the
            tracker registry (the factory skips a tracker it holds disabled; the registry reports each
            search's outcome to it). A process that hears of calls on its bus subscribes it with
            :func:`~personalscraper.app.composition.attach_tracker_health`. ``None`` only in legacy test fixtures
            that construct ``AppContext`` directly.
        run_history: The writes of a run's ``pipeline_run`` row, over the environment's ``app.db`` (k9 P17a, DESIGN
            § 2.6): the engine's run journal and reaper receive it from here, never a path. ``None`` only in
            legacy test fixtures that construct ``AppContext`` directly.
        decisions: The scraper's writes to the decision queue, over the same ``app.db``. ``None`` as above.
        destruction: The destructive journal's append and its reachability probe, over the same ``app.db``:
            the dispatch, the disk cleaner, the verifier and the maintenance actions record through it.
            ``None`` as above.
    """

    config: Config
    settings: Settings
    event_bus: EventBus
    provider_registry: ProviderRegistry
    torrent_client: QBitClient | TransmissionClient | None = None
    acquire: AcquireContext | None = None  # RP5c — acquisition lobe handle
    tracker_health: TrackerHealth | None = None  # K5 — tracker health record
    run_history: RunHistoryPort | None = None  # k9 P17a — the run history's writer
    decisions: DecisionPort | None = None  # k9 P17a — the decision queue's writer
    destruction: DestructionPort | None = None  # k9 P17a — the destructive journal


__all__ = ["AppContext"]
