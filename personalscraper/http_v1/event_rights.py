"""What the v1 relay delivers: to whom, and which of an event's fields (X6 on the stream).

**Deny by default** (O-K1-5 = A): a type absent from :data:`EVENT_RIGHTS` is not relayed. A lot
that has the interface read a new event maps it here, under the reads the interface refreshes
on it (:data:`EVENT_OPERATIONS`): the event asks what one of those reads asks, taken from
``OPERATION_RIGHTS``. A lot never decides a right: it copies it.

A read open to every signed-in account (the acquisition reads) answers a **subset** by right,
which a stream cannot cut. So an event carries no payload out but the fields a live rule's
predicate or a listener reads (:data:`EVENT_FIELDS`): no medium, path, hash or account leaves the server on
the stream, and the interface reads what changed through the operations, which scope it.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Final

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.authorise import authorise
from personalscraper.app.accounts.requirements import OPERATION_RIGHTS
from personalscraper.app.accounts.rights import AnyOf, Requirement, Right, SignedIn
from personalscraper.app.errors import AppForbidden
from personalscraper.app.relay import GAP_TYPE


@dataclass(frozen=True)
class Addressed:
    """An event delivered only to the accounts it lists.

    Attributes:
        field: The payload field listing the account ids.
    """

    field: str


type EventRequirement = Requirement | Addressed

#: The reads the interface refreshes on each relayed type (``webui/design/src/features/*/live.ts``);
#: ``tests/http_v1/test_event_rights.py`` holds the two equal.
EVENT_OPERATIONS: Final[Mapping[str, tuple[str, ...]]] = MappingProxyType(
    {
        # A trailer that came: the retry of a filed medium, or a filing.
        "TrailerDownloaded": (
            "readMediaSheet",
            "readMediaFiles",
            "readOwedMedia",
        ),
        # A try of that retry, whatever it gave: the sheet says when the next one is.
        "OwedTried": (
            "readMediaSheet",
            "readMediaFiles",
            "readOwedMedia",
        ),
        # PlexRemote: they say that something moved, and each reader reads again what they may see.
        "PlaybackChanged": ("readPlaybacks",),
        "RemoteMoved": ("readRemoteDevices", "readRemote"),
        "ViewingRecorded": ("readViewings", "readViewingChoices", "readMediumViewings"),
        # The accounts, to whoever reads them; E8 below reaches the accounts it concerns.
        "RosterChanged": ("readAccounts",),
        # The pipeline.
        "PipelineStarted": ("readPipeline", "readSchedulers", "readPipelineHistory", "readLocks"),
        "PipelineEnded": (
            "readStaging",
            "readDecisions",
            "readPipeline",
            "readSchedulers",
            "readPipelineHistory",
            "readLocks",
        ),
        "PipelinePaused": ("readPipeline",),
        "PipelineResumed": ("readPipeline",),
        # A pause moves no tunnel, and the cards of those it holds say it.
        "PipelineStateChanged": (
            "readPipeline",
            "readLocks",
            "readAcquisitionQueue",
            "readStaging",
            "readJourney",
        ),
        "StepStarted": ("readPipeline",),
        "StepCompleted": ("readPipeline",),
        "StepErrored": ("readPipeline", "readErrors"),
        "ItemProgressed": ("readJourney", "readStaging", "readDecisions"),
        "ItemDispatched": (
            "readJourney",
            "readStaging",
            "readOffCatalogue",
            "readMediaSheet",
            "readMediaFiles",
            "readDeletionJournal",
            "readDisks",
            "readPerson",
            "readPersonTitles",
            "readStudio",
            "readStudioTitles",
            "readSagaTitles",
        ),
        # A copy onto a disk: the card and the journey for a tunnel's, the runs for both it and a run's.
        "FilingProgressed": ("readAcquisitionQueue", "readStaging", "readJourney", "readPipelineHistory"),
        # The tunnels.
        "TunnelQueued": (
            "readAcquisitionQueue",
            "readStaging",
            "readJourney",
            "readFollows",
            "readLibraryIncomplete",
            "readMediaSeasons",
        ),
        "TunnelAdmitted": ("readAcquisitionQueue", "readStaging", "readJourney"),
        "TunnelProgressed": (
            "readAcquisitionQueue",
            "readStaging",
            "readJourney",
            "readDecisions",
            "readPipelineHistory",
            "readFollows",
            "readLibraryIncomplete",
            "readMediaSeasons",
        ),
        "TunnelBlocked": ("readAcquisitionQueue", "readStaging", "readJourney", "readDecisions"),
        "TunnelResumed": (
            "readAcquisitionQueue",
            "readStaging",
            "readJourney",
            "readDecisions",
            "readDependencies",
            "readTrackers",
        ),
        "TunnelClosed": (
            "readAcquisitionQueue",
            "readStaging",
            "readJourney",
            "readDecisions",
            "readFollows",
            "readLibraryIncomplete",
            "readMediaSeasons",
        ),
        "TunnelClosureSeen": ("readAcquisitionQueue", "readStaging", "readJourney"),
        "TunnelDone": (
            "readAcquisitionQueue",
            "readStaging",
            "readJourney",
            "readDecisions",
            "readFollows",
            "readLibraryIncomplete",
            "readMediaSeasons",
        ),
        # The engine's queue, its jobs and the system.
        # A pass asked for a follow waits, then starts: its card's « in the queue » follows both ([551]).
        "RunQueued": (
            "readRatioPass",
            # An episode asked is counted so while a search waits or runs for it.
            "readLibraryIncomplete",
            "readMediaSeasons",
            "readMaintenanceActions",
            "readMaintenanceChecks",
            "readMaintenanceCheck",
            "readLocks",
            "readSchedulers",
            "readPipelineHistory",
            "readAcquisitionQueue",
            "readQueuedActs",
            "readFollows",
            "readJourney",
            "readQuarantine",
            "readPipeline",
        ),
        "RunAdmitted": (
            # An episode asked is counted so while a search waits or runs for it.
            "readLibraryIncomplete",
            "readMediaSeasons",
            "readQueuedActs",
            "readAcquisitionQueue",
            "readMaintenanceActions",
            "readMaintenanceChecks",
            "readMaintenanceCheck",
            "readLocks",
            "readSchedulers",
            "readPipelineHistory",
            "readPipeline",
            "readFollows",
            "readJourney",
            "readQuarantine",
        ),
        # A check that runs says what it detected, found and took as it goes; an act, that it ended.
        "RunProgressed": (
            "readPipelineHistory",
            "readQueuedActs",
            "readQuarantine",
        ),
        "RunSettled": (
            "readRatioPass",
            "readQueuedActs",
            "readMaintenanceActions",
            "readMaintenanceChecks",
            "readMaintenanceCheck",
            "readLocks",
            "readSchedulers",
            "readPipelineHistory",
            "readErrors",
            # A suggestions refresh that ended asked the sources, or had nothing to ask them.
            "readRecommendationSources",
            "readDeletionJournal",
            "readPipeline",
            # The retry of what the filed media miss ended.
            "readOwedMedia",
            "readMediaSheet",
            "readMediaSeasons",
            "readMediaFiles",
            # A rescrape or a maintenance command that ended wrote the library.
            "readLibraryItems",
            "readLibraryIndex",
            "readLibraryCategories",
            "readLibraryIncomplete",
            "readLibraryMembership",
            "readLibraryDuplicates",
            # An acquisition run that ended (a detection, a search, a grab) moves what a follow reads
            # and what waits in the queue, and a run that found nothing emits no other event.
            "readFollows",
            "readAcquisitionQueue",
            "readAcquisitionStatus",
            "readJourney",
            "readReleases",
            "readQuarantine",
            "readIndexHealth",
            "readDisks",
            "readTorrentYields",
        ),
        "WatcherRunTriggered": ("readSchedulers", "readPipelineHistory", "readLocks"),
        "BackfillStarted": ("readSchedulers", "readPipelineHistory", "readLocks"),
        "BackfillCompleted": (
            "readLibraryItems",
            "readLibraryIndex",
            "readLibraryCategories",
            "readLibraryIncomplete",
            "readLibraryMembership",
            "readLibraryDuplicates",
            "readMediaSheet",
            "readMediaSeasons",
            "readMediaFiles",
            "readIndexHealth",
            "readServices",
            "readFollows",
            "readPerson",
            "readPersonTitles",
            "readStudio",
            "readStudioTitles",
            "readSagaTitles",
        ),
        "RegistryBootValidated": ("readIndexHealth", "readServices"),
        "LibraryScanCompleted": (
            "readFollows",
            "readLibraryItems",
            "readLibraryIndex",
            "readLibraryCategories",
            "readLibraryIncomplete",
            "readLibraryMembership",
            "readLibraryDuplicates",
            "readMediaSheet",
            "readMediaSeasons",
            "readMediaFiles",
            "readOffCatalogue",
            "readIndexHealth",
            "readSuggestions",
            "readPerson",
            "readPersonTitles",
            "readStudio",
            "readStudioTitles",
            "readSagaTitles",
        ),
        "DiskFullWarning": ("readDisks",),
        "ServiceStateChanged": ("readServices", "readDependencies", "readSchedulers"),
        "CircuitBreakerOpened": ("readDependencies",),
        "CircuitBreakerClosed": ("readDependencies",),
        "CircuitBreakerHalfOpened": ("readDependencies",),
        "ProviderCallCompleted": ("readDependencies",),
        "ProviderExhaustedEvent": ("readDependencies",),
        "LockedCapabilityUnresolved": ("readErrors",),
        "ConfigurationChanged": (
            "readSettings",
            "readConfigurationStatus",
            "readConfigurationFile",
            "readSchedulers",
            # « Suivis » says when the next search runs, to every account, and each follow and each card says its own.
            "readAcquisitionStatus",
            "readFollows",
            "readAcquisitionQueue",
            "readSecrets",
            "readTrackers",
            "readRatioKeeper",
        ),
        # The writes made by hand that no engine event names.
        "DecisionsChanged": ("readDecisions",),
        "StagingChanged": (
            "readStaging",
            "readAcquisitionQueue",
            "readJourney",
            "readDeletionJournal",
            "readQuarantine",
            "readDisks",
        ),
        "LibraryItemsDeleted": (
            "readLibraryItems",
            "readLibraryIndex",
            "readLibraryCategories",
            "readLibraryIncomplete",
            "readLibraryMembership",
            "readLibraryDuplicates",
            "readOffCatalogue",
            "readOwedMedia",
            "readMediaSheet",
            "readMediaSeasons",
            "readMediaFiles",
            "readDisks",
            "readDeletionJournal",
            "readFollows",
            "readIndexHealth",
            "readSuggestions",
            "readPerson",
            "readPersonTitles",
            "readStudio",
            "readStudioTitles",
            "readSagaTitles",
        ),
        "OffCatalogueAnswered": ("readOffCatalogue",),
        "LibraryEpisodesCorrected": (
            "readFollows",
            "readOffCatalogue",
            "readLibraryItems",
            "readLibraryIndex",
            "readLibraryCategories",
            "readLibraryIncomplete",
            "readLibraryMembership",
            "readLibraryDuplicates",
            "readMediaSheet",
            "readMediaSeasons",
            "readMediaFiles",
            "readDeletionJournal",
            "readIndexHealth",
        ),
        # Acquisition.
        "AcquisitionChanged": (
            "readFollows",
            "readAcquisitionQueue",
            "readJourney",
            "readLibraryIncomplete",
            "readMediaSeasons",
            "readSuggestions",
            "readPerson",
            "readPersonTitles",
            "readStudio",
            "readStudioTitles",
            "readSagaTitles",
        ),
        "SeriesFollowed": (
            "readFollows",
            "readSuggestions",
            "readAcquisitionQueue",
            "readJourney",
            "readLibraryIncomplete",
            "readMediaSeasons",
            "readPerson",
            "readPersonTitles",
            "readStudio",
            "readStudioTitles",
            "readSagaTitles",
        ),
        "SeriesUnfollowed": (
            "readFollows",
            "readSuggestions",
            "readAcquisitionQueue",
            "readJourney",
            "readLibraryIncomplete",
            "readMediaSeasons",
            "readPerson",
            "readPersonTitles",
            "readStudio",
            "readStudioTitles",
            "readSagaTitles",
        ),
        "FilmAcquired": (
            "readFollows",
            "readAcquisitionQueue",
            "readLibraryIncomplete",
            "readLibraryMembership",
            "readMediaSheet",
            "readMediaSeasons",
            "readMediaFiles",
            "readJourney",
            "readSuggestions",
            "readPerson",
            "readPersonTitles",
            "readStudio",
            "readStudioTitles",
            "readSagaTitles",
        ),
        "WantedEnqueued": (
            "readAcquisitionQueue",
            "readFollows",
            "readJourney",
            "readLibraryIncomplete",
            "readMediaSeasons",
            "readSuggestions",
        ),
        "WantedAbandoned": (
            "readAcquisitionQueue",
            "readFollows",
            "readJourney",
            "readReleases",
            "readLibraryIncomplete",
            "readMediaSeasons",
            "readSuggestions",
        ),
        "SeasonAbsorbedEpisodes": (
            "readAcquisitionQueue",
            "readFollows",
            "readJourney",
            "readLibraryIncomplete",
            "readMediaSeasons",
        ),
        "SeasonEscalatedAfterEpisodeFailures": (
            "readAcquisitionQueue",
            "readFollows",
            "readJourney",
            "readLibraryIncomplete",
            "readMediaSeasons",
        ),
        "SeasonFellBackToEpisodes": (
            "readAcquisitionQueue",
            "readFollows",
            "readJourney",
            "readLibraryIncomplete",
            "readMediaSeasons",
        ),
        "DownloadsMoved": (
            "readDownloads",
            "readAcquisitionQueue",
            "readJourney",
            "readFollows",
            "readLibraryIncomplete",
            "readMediaSeasons",
        ),
        "GrabSucceeded": (
            "readJourney",
            "readAcquisitionQueue",
            "readRatioCosts",
            "readFollows",
            "readLibraryIncomplete",
            "readMediaSeasons",
            "readReleases",
        ),
        "GrabFailed": (
            "readAcquisitionQueue",
            "readFollows",
            "readLibraryIncomplete",
            "readMediaSeasons",
            "readJourney",
            "readReleases",
        ),
        "GrabReswitched": (
            "readAcquisitionQueue",
            "readFollows",
            "readLibraryIncomplete",
            "readMediaSeasons",
            "readJourney",
            "readReleases",
        ),
        "DownloadStarted": (
            "readAcquisitionQueue",
            "readDownloads",
            "readRatioKeeper",
            "readJourney",
            "readDisks",
        ),
        "DownloadProgressed": (
            "readAcquisitionQueue",
            "readDownloads",
            "readJourney",
            "readDisks",
        ),
        "DownloadCompleted": (
            "readJourney",
            "readAcquisitionQueue",
            "readDownloads",
            "readRatioKeeper",
            "readDisks",
        ),
        # Trackers.
        "DownloadRates": ("readDownloads",),
        "TorrentRemoved": (
            "readDownloads",
            "readRatioKeeper",
            "readObligations",
            "readTrackers",
            "readMediaCrossSeed",
            "readFollows",
            "readLibraryIncomplete",
            "readMediaSeasons",
            "readReleases",
            "readDisks",
        ),
        "TrackerAuthFailed": ("readErrors",),
        "TrackerDisabled": ("readTrackers",),
        "TrackerReenabled": ("readTrackers",),
        "RatioMeasured": ("readTrackers", "readTrackerLedger"),
        "BrokenObligationSeen": ("readTrackers",),
        "RatioPassChanged": ("readRatioPass", "readRatioKeeper", "readDownloads"),
        "LostSeedMoved": (
            "readObligations",
            "readTrackers",
            "readAcquisitionQueue",
            "readJourney",
        ),
        "SeedObligationRecorded": ("readObligations",),
        "SeedObligationSatisfied": ("readObligations",),
        "SeedObligationReleased": (
            "readObligations",
            "readAcquisitionQueue",
            "readJourney",
        ),
        "SeedObligationBreached": (
            "readObligations",
            "readTrackers",
            "readAcquisitionQueue",
            "readJourney",
        ),
        "CrossSeedInjected": ("readTrackers", "readDownloads", "readObligations", "readMediaCrossSeed"),
        "CrossSeedRejected": ("readTrackers", "readDownloads", "readMediaCrossSeed"),
        "CrossSeedSearched": ("readTrackers", "readDownloads", "readMediaCrossSeed"),
        "CrossSeedExclusionChanged": ("readTrackers", "readDownloads", "readMediaCrossSeed"),
        "CrossSeedDraftChanged": ("readTrackers", "readDownloads", "readMediaCrossSeed"),
    }
)

#: The types a live rule names and the relay leaves unmapped, each with why. A reason that
#: stops holding fails ``tests/http_v1/test_event_rights.py``.
UNRELAYED_LIVE_TYPES: Final[Mapping[str, str]] = MappingProxyType({})

#: The payload fields relayed, per type: what a live rule's predicate or a listener reads. Every other
#: field of every event stays on the server.
EVENT_FIELDS: Final[Mapping[str, tuple[str, ...]]] = MappingProxyType(
    {
        "DownloadsMoved": ("coming",),
        "ItemDispatched": ("action",),
        "ItemProgressed": ("status",),
        "RunQueued": ("kind",),
        "RunAdmitted": ("kind",),
        "RunSettled": ("kind",),
        "RunProgressed": ("kind",),
    }
)


def _asked_by(operations: tuple[str, ...]) -> Requirement:
    """What an event asks: what one of the reads it refreshes asks.

    Args:
        operations: The contract operations of those reads.

    Returns:
        ``SignedIn`` when one of them is open to every signed-in account, else any one of
        their rights.
    """
    rights: set[Right] = set()
    for operation in operations:
        requirement = OPERATION_RIGHTS[operation]
        if not isinstance(requirement, AnyOf):
            return SignedIn()
        rights |= requirement.rights
    return AnyOf(frozenset(rights))


#: Every relayed type → who receives it. Keyed by the stream message's ``type``.
EVENT_RIGHTS: Final[Mapping[str, EventRequirement]] = MappingProxyType(
    {
        **{name: _asked_by(operations) for name, operations in EVENT_OPERATIONS.items()},
        # E8: no account learns another's rights moved. No read follows it: it is the
        # accounts' own.
        "AccountRightsChanged": Addressed("account_ids"),
        # Where an account is signed in and what it was told: its own, like the reads.
        "OwnAccountMoved": Addressed("account_ids"),
        # A deck is its account's own (O-9 A): no other account learns what it rejected.
        "SuggestionsChanged": Addressed("account_ids"),
    }
)


def requirement_of(event_type: object) -> EventRequirement | None:
    """Who receives a type, or ``None`` when it is not relayed.

    Args:
        event_type: A stream message's ``type``; anything but a name (a hand-written entry)
            is unmapped, and never an error that would stop the read loop.

    Returns:
        The requirement.
    """
    if event_type == GAP_TYPE:
        # The stream's own word, no bus event: « some were dropped, read again » names nothing.
        return SignedIn()
    return EVENT_RIGHTS.get(event_type) if isinstance(event_type, str) else None


def admit(message: Mapping[str, Any], actor: Actor) -> dict[str, Any] | None:
    """The message one actor receives for one stream entry, if any: the live and the replay rule.

    Args:
        message: The stream entry as ``app.relay`` reads it (``id``, ``type``, ``data``).
        actor: The socket's actor, read now.

    Returns:
        ``id``, ``type`` and the relayed fields of ``data``; ``None`` when the type is
        unmapped, the actor does not hold what it asks, or the event is not addressed to it.
    """
    event_type = message["type"]
    requirement = requirement_of(event_type)
    if requirement is None:
        return None
    data = message["data"] if isinstance(message["data"], Mapping) else {}
    if isinstance(requirement, Addressed):
        listed = data.get(requirement.field)
        if not isinstance(listed, list) or actor.account_id not in listed:
            return None
    else:
        try:
            authorise(actor, requirement)
        except AppForbidden:
            return None
    return {
        "id": message["id"],
        "type": event_type,
        "data": {name: data[name] for name in EVENT_FIELDS.get(event_type, ()) if name in data},
    }
