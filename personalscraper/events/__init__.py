"""Event catalog package.

Eagerly imports every producer module so ``Event.__init_subclass__`` populates
``personalscraper.core.event_bus._EVENT_CLASS_REGISTRY`` at import time. This
guarantees the registry holds any production event class even if its declaring
module has not been touched by the caller's import graph
(DESIGN §Event catalog).

The catalog sits below the application layer and imports nothing from ``personalscraper.app``:
``AccountRightsChanged`` (E8) is registered by ``personalscraper.app.accounts.events``, which
``personalscraper.app.services`` imports in every process that can emit it.

The public re-export surface mirrors the canonical catalog in
``docs/features/event-bus/DESIGN.md`` (§Event catalog). Importers should
prefer the producer module (e.g. ``from personalscraper.pipeline_events
import StepCompleted``) but the package re-exports are stable.
"""

from __future__ import annotations

# Eager-import every producer module so each event class is auto-registered
# by ``Event.__init_subclass__`` before any consumer reads
# the registry.
from personalscraper import pipeline_events as _pipeline_events  # noqa: F401
from personalscraper.acquire import events as _acquire_events  # noqa: F401
from personalscraper.acquire.events import (
    AcquisitionChanged,
    BrokenObligationSeen,
    CrossSeedDraftChanged,
    CrossSeedExclusionChanged,
    CrossSeedInjected,
    CrossSeedRejected,
    CrossSeedSearched,
    GrabFailed,
    GrabSucceeded,
    LostSeedMoved,
    PreprodPurgeCompleted,
    RatioAlertRaised,
    RatioMeasured,
    SeedObligationBreached,
    SeedObligationRecorded,
    SeedObligationReleased,
    SeedObligationSatisfied,
    SeriesFollowed,
    SeriesUnfollowed,
    SuggestionsChanged,
    TrackerAuthFailed,
    TrackerDisabled,
    TrackerReenabled,
    WantedAbandoned,
    WantedEnqueued,
    WatcherRunTriggered,
)
from personalscraper.api.metadata.registry import _events as _registry_events  # noqa: F401
from personalscraper.api.metadata.registry._events import (
    LockedCapabilityUnresolved,
    ProviderExhaustedEvent,
    ProviderFallbackTriggered,
    RegistryBootValidated,
    RegistryFanOutCompleted,
)
from personalscraper.core import circuit as _circuit_events  # noqa: F401
from personalscraper.core.circuit import (
    CircuitBreakerClosed,
    CircuitBreakerHalfOpened,
    CircuitBreakerOpened,
)
from personalscraper.dispatch import events as _dispatch_events  # noqa: F401
from personalscraper.dispatch.events import FilingProgressed, ItemDispatched
from personalscraper.indexer import events as _indexer_events  # noqa: F401
from personalscraper.indexer.events import (
    BackfillCompleted,
    BackfillItemCompleted,
    BackfillSkipped,
    BackfillStarted,
    DiskFullWarning,
    LibraryEpisodesCorrected,
    LibraryItemsDeleted,
    LibraryScanCompleted,
    LibraryScanSkipped,
    OffCatalogueAnswered,
)
from personalscraper.pipeline_events import (
    ItemProgressed,
    PipelineEnded,
    PipelinePaused,
    PipelineResumed,
    PipelineStarted,
    StepCompleted,
    StepErrored,
    StepStarted,
)
from personalscraper.trailers import events as _trailers_events  # noqa: F401
from personalscraper.trailers.events import TrailerDownloaded
from personalscraper.verify import events as _verify_events  # noqa: F401
from personalscraper.verify.events import VerifyItemDone

__all__ = [
    "AcquisitionChanged",
    "BackfillCompleted",
    "BackfillItemCompleted",
    "BackfillSkipped",
    "BackfillStarted",
    "BrokenObligationSeen",
    "CircuitBreakerClosed",
    "CircuitBreakerHalfOpened",
    "CircuitBreakerOpened",
    "CrossSeedDraftChanged",
    "CrossSeedExclusionChanged",
    "CrossSeedInjected",
    "CrossSeedRejected",
    "CrossSeedSearched",
    "DiskFullWarning",
    "GrabFailed",
    "GrabSucceeded",
    "FilingProgressed",
    "ItemDispatched",
    "ItemProgressed",
    "OffCatalogueAnswered",
    "LibraryEpisodesCorrected",
    "LibraryItemsDeleted",
    "LibraryScanCompleted",
    "LibraryScanSkipped",
    "LockedCapabilityUnresolved",
    "LostSeedMoved",
    "PipelineEnded",
    "PipelinePaused",
    "PipelineResumed",
    "PipelineStarted",
    "PreprodPurgeCompleted",
    "ProviderExhaustedEvent",
    "ProviderFallbackTriggered",
    "RatioAlertRaised",
    "RatioMeasured",
    "RegistryBootValidated",
    "RegistryFanOutCompleted",
    "SeedObligationBreached",
    "SeedObligationRecorded",
    "SeedObligationReleased",
    "SeedObligationSatisfied",
    "SeriesFollowed",
    "SeriesUnfollowed",
    "StepCompleted",
    "StepErrored",
    "StepStarted",
    "SuggestionsChanged",
    "TrackerAuthFailed",
    "TrackerDisabled",
    "TrackerReenabled",
    "TrailerDownloaded",
    "VerifyItemDone",
    "WantedAbandoned",
    "WantedEnqueued",
    "WatcherRunTriggered",
]
