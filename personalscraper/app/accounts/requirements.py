"""The right every v1 operation asks for: one table, every contract operation, served or not.

The table lives in the application layer, so the HTTP perimeter and the services read
one source. Its keys are the contract's ``operationId`` names: plain strings, which
give ``app/`` no dependency on HTTP.

A lot never decides a right: it copies it from here. The source is the ``x-rights``
the contract ``contract/openapi.json`` stamps on each operation;
``tests/http_v1/test_rights_table.py`` compares the two. Two ruled corrections to the
contract's session acts: the sign-in operations are :class:`Public`, and the account's
own writes are ``SignedIn(write=True)``.

A list is « any of »: a read opened by several rights. A write names exactly one
right, so an instance ceiling subtracts it by name; piloting (own or any) is the
one exception, the target deciding which of the two applies (``OWN_SCOPED``).
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Final

from personalscraper.app.accounts.rights import AnyOf, Public, Requirement, Right, SignedIn, holds

# The acquisition section's own door: requesting, or seeing everyone's.
_ACQUISITION: Final[AnyOf] = AnyOf(frozenset({Right.ACQUISITION_REQUEST, Right.ACQUISITION_SEE_OTHERS}))
# Piloting a tunnel: one's own, or any.
_PILOT: Final[AnyOf] = AnyOf(frozenset({Right.ACQUISITION_PILOT_OWN, Right.ACQUISITION_PILOT_ANY}))

#: The operations v1 serves before the contract names them: none since gap G-4 closed.
PENDING_OPERATIONS: Final[frozenset[str]] = frozenset()

#: Every contract ``operationId`` and every pending one → what it asks for.
OPERATION_RIGHTS: Final[Mapping[str, Requirement]] = MappingProxyType(
    {
        # The session's own acts: every identity, under any ceiling; the sign-in doors ask no session.
        "readAccount": SignedIn(),
        "signIn": Public(),
        "signOut": SignedIn(),
        "signInWithPlex": Public(),
        # The server-run PIN's first step: before any session, like the two sign-ins.
        "startPlexSignIn": Public(),
        "readVersion": SignedIn(),
        # The deploy's own read: it checks the served commit with no session to hold (K9-G1).
        "readHealth": Public(),
        # One's own password, on one's own account: a session act, no right to name; a write,
        # refused on a read-only instance (the account's own writes, ruling of 2026-10-03).
        "changeOwnPassword": SignedIn(write=True),
        # One's own language, chosen in Profil: the same session act, the same refusal on a
        # read-only instance (FG-1 B, ruling of 2026-10-03).
        "setOwnLanguage": SignedIn(write=True),
        # The account's own notification choices and devices: a session act, no right; the
        # writes are refused on a read-only instance (ruling of 2026-10-03).
        # The account's own sessions, read and ended in Profil (ruling Q4 A): a session act, no
        # right; the revocation is a write, refused on a read-only instance.
        "readOwnSessions": SignedIn(),
        "revokeOwnSession": SignedIn(write=True),
        # The account's own in-app notices (a new sign-in): a session act, no right.
        "readNotices": SignedIn(),
        # Marking them read is the same session act, a write: refused on a read-only instance.
        "markNoticesRead": SignedIn(write=True),
        "readNotificationPreferences": SignedIn(),
        "updateNotificationPreference": SignedIn(write=True),
        "registerPushDevice": SignedIn(write=True),
        # Forgetting one of its devices is the same session act, a write; the public Web push
        # configuration a device reads before it registers is a plain signed-in read.
        "unregisterPushDevice": SignedIn(write=True),
        "readPushConfiguration": SignedIn(),
        # The roster: Comptes manages it; the reassign chooser reads it narrowly.
        "readAccounts": AnyOf(frozenset({Right.ACCOUNTS_MANAGE, Right.ACQUISITION_REASSIGN})),
        "createAccount": holds(Right.ACCOUNTS_MANAGE),
        "updateAccount": holds(Right.ACCOUNTS_MANAGE),
        "resetAccountPassword": holds(Right.ACCOUNTS_MANAGE),
        "setAccountAccess": holds(Right.ACCOUNTS_MANAGE),
        "deleteAccount": holds(Right.ACCOUNTS_MANAGE),
        "createRole": holds(Right.ACCOUNTS_MANAGE),
        "updateRole": holds(Right.ACCOUNTS_MANAGE),
        "deleteRole": holds(Right.ACCOUNTS_MANAGE),
        "readLibraryItems": holds(Right.LIBRARY_READ),
        "readLibraryIndex": holds(Right.LIBRARY_READ),
        "readLibraryCategories": holds(Right.LIBRARY_READ),
        "readLibraryRecent": holds(Right.LIBRARY_READ),
        "readLibraryIncomplete": holds(Right.LIBRARY_READ),
        "readLibraryMembership": holds(Right.LIBRARY_READ),
        # The exploration pages: a person's and a studio's titles; what is served further is the handler's.
        "readPerson": holds(Right.LIBRARY_READ),
        "readPersonTitles": holds(Right.LIBRARY_READ),
        "readStudio": holds(Right.LIBRARY_READ),
        "readStudioTitles": holds(Right.LIBRARY_READ),
        "readMediaSheet": holds(Right.LIBRARY_READ),
        "readMediaSeasons": holds(Right.LIBRARY_READ),
        "readMediaFiles": holds(Right.LIBRARY_READ),
        "readMediaPoster": holds(Right.LIBRARY_READ),
        "deleteLibraryItems": holds(Right.LIBRARY_DELETE),
        "previewLibraryDeletion": holds(Right.LIBRARY_DELETE),
        "rescrapeMedia": holds(Right.LIBRARY_RESCRAPE),
        # The acts asked by hand that wait their turn: a scope, never a door. An account reads and takes back its own;
        # ``system.view`` reads them all and ``pipeline.control`` takes any back (the service filters).
        "readQueuedActs": SignedIn(),
        "cancelQueuedAct": SignedIn(write=True),
        # An id several folders hold: who may delete one of them sees them. Saying one is another medium opens a
        # decision, so it asks the right that settles decisions; the service asks for the two other rights the
        # act needs (``SameIdFolders.reidentify``).
        "readLibraryDuplicates": holds(Right.LIBRARY_DELETE),
        "keepLibraryFolder": holds(Right.LIBRARY_DELETE),
        "reidentifyLibraryFolder": holds(Right.PIPELINE_CONTROL),
        # What a filed medium, or a folder no id names, is said to be: it settles its identity, as a decision does.
        "readFolderIdentity": holds(Right.PIPELINE_CONTROL),
        "correctFolderIdentity": holds(Right.PIPELINE_CONTROL),
        # The episodes the provider's catalogue does not know. A correction renames a file of the library and never
        # deletes one: it is what a rescrape does, so it asks the same right.
        "readOffCatalogue": holds(Right.LIBRARY_RESCRAPE),
        "acceptOffCatalogue": holds(Right.LIBRARY_RESCRAPE),
        "previewEpisodeCorrection": holds(Right.LIBRARY_RESCRAPE),
        "correctEpisode": holds(Right.LIBRARY_RESCRAPE),
        "undoEpisodeCorrection": holds(Right.LIBRARY_RESCRAPE),
        "dismissEpisodeCorrection": holds(Right.LIBRARY_RESCRAPE),
        # The acquisition reads are scopes, never doors: the service filters by right.
        "readFollows": SignedIn(),
        "readFollowCompleteness": SignedIn(),
        "readAcquisitionQueue": SignedIn(),
        "readAcquisitionStatus": SignedIn(),
        "readJourney": SignedIn(),
        "readDecisions": _ACQUISITION,
        "readStaging": _ACQUISITION,
        "readStagedMediaCopies": _ACQUISITION,
        "readStagingDestinations": _ACQUISITION,
        "readSuggestions": holds(Right.ACQUISITION_REQUEST),
        # Découvrir, Système and Réglages each say a source refuses our key: any of their readers reads it (row 916).
        "readRecommendationSources": AnyOf(
            frozenset({Right.ACQUISITION_REQUEST, Right.SYSTEM_VIEW, Right.CONFIGURATION_VIEW})
        ),
        "rejectSuggestion": holds(Right.ACQUISITION_REQUEST),
        "undoSuggestionRejection": holds(Right.ACQUISITION_REQUEST),
        # The follow rules are their account's own. Stating one is following ahead of time: the follow's right. Asking
        # for a proposal makes the follow « Suivre » makes: its right, and the reads' and the refusal's too.
        "readFollowRules": holds(Right.ACQUISITION_REQUEST),
        "readFollowRuleMatches": holds(Right.ACQUISITION_REQUEST),
        "searchRuleSubjects": holds(Right.ACQUISITION_REQUEST),
        "previewFollowRule": holds(Right.ACQUISITION_REQUEST),
        "createFollowRule": holds(Right.ACQUISITION_FOLLOW),
        "updateFollowRule": holds(Right.ACQUISITION_FOLLOW),
        "deleteFollowRule": holds(Right.ACQUISITION_FOLLOW),
        "requestRuleMatches": holds(Right.ACQUISITION_REQUEST),
        "refuseRuleMatch": holds(Right.ACQUISITION_REQUEST),
        "undoRuleMatchRefusal": holds(Right.ACQUISITION_REQUEST),
        "searchProviders": holds(Right.ACQUISITION_REQUEST),
        "searchProviderById": holds(Right.ACQUISITION_REQUEST),
        "readReleases": _PILOT,
        "createFollow": holds(Right.ACQUISITION_REQUEST),
        "estimateFollows": holds(Right.ACQUISITION_REQUEST),
        # Replacing a held film by any copy of one's choice is what deletes from the library; asking it again in a
        # quality strictly above the copy in place is choosing one's own quality (ruling of 2026-12-31). The service
        # tells the two apart (``FollowService.ask_replacement``).
        "askReplacement": AnyOf(frozenset({Right.LIBRARY_DELETE, Right.ACQUISITION_QUALITY_OWN})),
        "updateFollow": holds(Right.ACQUISITION_FOLLOW),
        "deleteFollow": holds(Right.ACQUISITION_FOLLOW),
        "restoreFollow": holds(Right.ACQUISITION_FOLLOW),
        "searchForFollow": _PILOT,
        "grabForFollow": _PILOT,
        "grabSeasonForFollow": _PILOT,
        "takeSeasonEpisodes": _PILOT,
        # An episode set aside by hand, and its « Reprendre »: acts on ONE acquisition, own or any.
        "setEpisodeAside": _PILOT,
        "resumeSeason": _PILOT,
        "requeueJourney": _PILOT,
        "setJourneyYear": _PILOT,
        "answerJourneyAudio": _PILOT,
        # The account's own seen mark on a closed tunnel: a session act, as the contract states;
        # a write, refused on a read-only instance (the account's own writes, ruling of 2026-10-03).
        "dismissClosure": SignedIn(write=True),
        "rescrapeJourney": _PILOT,
        "readJoinedProfile": holds(Right.ACQUISITION_REQUEST),
        "setAcquisitionProfile": holds(Right.ACQUISITION_QUALITY_OWN),
        "setAcquisitionPause": holds(Right.ACQUISITION_PAUSE_OWN),
        "reassignRequester": holds(Right.ACQUISITION_REASSIGN),
        "runDetection": holds(Right.PIPELINE_CONTROL),
        "deleteStagedMedia": holds(Right.PIPELINE_CONTROL),
        "deleteQuarantined": holds(Right.PIPELINE_CONTROL),
        "returnQuarantined": holds(Right.PIPELINE_CONTROL),
        "continueStagedMedia": holds(Right.PIPELINE_CONTROL),
        "discardStagedMedia": holds(Right.PIPELINE_CONTROL),
        "reclassifyStagedMedia": holds(Right.PIPELINE_CONTROL),
        "restoreReclassifiedMedia": holds(Right.PIPELINE_CONTROL),
        "resolvePlexMatch": holds(Right.PIPELINE_CONTROL),
        "abandonJourney": holds(Right.PIPELINE_CONTROL),
        "resolveDecision": holds(Right.PIPELINE_CONTROL),
        "reopenDecision": holds(Right.PIPELINE_CONTROL),
        "unresolveDecision": holds(Right.PIPELINE_CONTROL),
        "enqueueForResolution": holds(Right.PIPELINE_CONTROL),
        "dismissDecision": holds(Right.PIPELINE_CONTROL),
        "searchForDecision": holds(Right.PIPELINE_CONTROL),
        "runPipeline": holds(Right.PIPELINE_CONTROL),
        "pausePipeline": holds(Right.PIPELINE_CONTROL),
        "resumePipeline": holds(Right.PIPELINE_CONTROL),
        "killPipeline": holds(Right.PIPELINE_CONTROL),
        "setWatcher": holds(Right.PIPELINE_CONTROL),
        "runMaintenanceAction": holds(Right.PIPELINE_CONTROL),
        "readPipeline": holds(Right.SYSTEM_VIEW),
        "readPipelineHistory": holds(Right.SYSTEM_VIEW),
        "readRun": holds(Right.SYSTEM_VIEW),
        "readServices": holds(Right.SYSTEM_VIEW),
        "readDependencies": holds(Right.SYSTEM_VIEW),
        "readErrors": holds(Right.SYSTEM_VIEW),
        "readSchedulers": holds(Right.SYSTEM_VIEW),
        "readDisks": holds(Right.SYSTEM_VIEW),
        "readIndexHealth": holds(Right.SYSTEM_VIEW),
        "readMaintenanceActions": holds(Right.SYSTEM_VIEW),
        "readQuarantine": holds(Right.SYSTEM_VIEW),
        "readOwedMedia": holds(Right.SYSTEM_VIEW),
        "readDeletionJournal": holds(Right.SYSTEM_VIEW),
        "readLocks": holds(Right.SYSTEM_VIEW),
        "readTrackers": holds(Right.TRACKERS_VIEW),
        "readTrackerLedger": holds(Right.TRACKERS_VIEW),
        "readRatioCosts": holds(Right.TRACKERS_VIEW),
        "readTorrentYields": holds(Right.TRACKERS_VIEW),
        "readRatioKeeper": holds(Right.TRACKERS_VIEW),
        "readRatioPass": holds(Right.TRACKERS_VIEW),
        "runRatioPass": holds(Right.TRACKERS_CONTROL),
        "takeRatioCandidate": holds(Right.TRACKERS_CONTROL),
        "readDownloads": holds(Right.TRACKERS_VIEW),
        "readObligations": holds(Right.TRACKERS_VIEW),
        # The media sheet's block summarises the Trackers page: the same right.
        "readMediaCrossSeed": holds(Right.TRACKERS_VIEW),
        "removeDownload": holds(Right.TRACKERS_CONTROL),
        "markBrokenObligationSeen": holds(Right.TRACKERS_CONTROL),
        "cutCrossSeed": holds(Right.TRACKERS_CONTROL),
        "searchCrossSeed": holds(Right.TRACKERS_CONTROL),
        # Publishing at a third party is its own right, never implied by trackers.control.
        "readCrossSeedUpload": holds(Right.TRACKERS_UPLOAD),
        "uploadCrossSeed": holds(Right.TRACKERS_UPLOAD),
        "settleCrossSeedUpload": holds(Right.TRACKERS_UPLOAD),
        "discardCrossSeedDraft": holds(Right.TRACKERS_UPLOAD),
        "writeCrossSeedExclusion": holds(Right.TRACKERS_CONTROL),
        "undoCrossSeedExclusion": holds(Right.TRACKERS_CONTROL),
        "readSettings": AnyOf(frozenset({Right.CONFIGURATION_VIEW, Right.TRACKERS_VIEW, Right.SYSTEM_VIEW})),
        "readConfigurationStatus": AnyOf(frozenset({Right.CONFIGURATION_VIEW, Right.SYSTEM_VIEW})),
        "readSecrets": holds(Right.CONFIGURATION_VIEW),
        "readConfigurationFiles": holds(Right.CONFIGURATION_VIEW),
        "readConfigurationFile": holds(Right.CONFIGURATION_VIEW),
        "updateSecrets": holds(Right.CONFIGURATION_WRITE),
        "updateConfigurationFile": holds(Right.CONFIGURATION_WRITE),
        "restartWeb": holds(Right.CONFIGURATION_WRITE),
        "readRestartEffects": holds(Right.CONFIGURATION_WRITE),
        "previewRanking": holds(Right.CONFIGURATION_WRITE),
        # PlexRemote's reads: one right opens the module; what each reader sees of others is cut by the
        # service (``playback.see.home``, ``playback.see.all``).
        "readPlaybacks": holds(Right.PLAYBACK_VIEW),
        "readViewings": holds(Right.PLAYBACK_VIEW),
        "readViewingChoices": holds(Right.PLAYBACK_VIEW),
        "readViewingPoster": holds(Right.PLAYBACK_VIEW),
        "readMediumViewings": holds(Right.PLAYBACK_VIEW),
        # The remote, « Lire sur » and the queue; ending anybody's playback is its own right.
        "readRemoteDevices": holds(Right.PLAYBACK_COMMAND),
        "readRemote": holds(Right.PLAYBACK_COMMAND),
        "readRemoteResume": holds(Right.PLAYBACK_COMMAND),
        # An episode's picture: drawn by the history and by the remote alike.
        "readEpisodeStill": AnyOf(frozenset({Right.PLAYBACK_VIEW, Right.PLAYBACK_COMMAND})),
        "commandRemote": holds(Right.PLAYBACK_COMMAND),
        "playOnDevice": holds(Right.PLAYBACK_COMMAND),
        "changeRemoteQueue": holds(Right.PLAYBACK_COMMAND),
        "stopPlayback": holds(Right.PLAYBACK_STOP),
    }
)

#: The operations acting on ONE acquisition whose target decides « own or any »: the
#: perimeter checks ``acquisition.pilot.own`` or ``.any``, the service checks
#: ``actor.is_requester(...)`` (DESIGN C.6, ownership).
OWN_SCOPED: Final[frozenset[str]] = frozenset(
    {
        "searchForFollow",
        "grabForFollow",
        "grabSeasonForFollow",
        "takeSeasonEpisodes",
        "setEpisodeAside",
        "resumeSeason",
        "requeueJourney",
        "setJourneyYear",
        "answerJourneyAudio",
        "rescrapeJourney",
        "updateFollow",
        "deleteFollow",
    }
)
