"""``AppServices``: every application service one process uses.

The CLI and the web build the same one (Q11), through
:func:`personalscraper.app.composition.build_app_services`. Each lot adds one
field and its builder line.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from personalscraper.app.accounts import (
    events as _accounts_events,  # noqa: F401 — registers E8 (AccountRightsChanged) and PlexSessionOpened
)
from personalscraper.app.accounts.assistant_access import AssistantAccessService
from personalscraper.app.accounts.credentials import CredentialService
from personalscraper.app.accounts.notices import NoticeService
from personalscraper.app.accounts.own_sessions import OwnSessionService
from personalscraper.app.accounts.plex_sign_in import PlexSignInService
from personalscraper.app.accounts.roles import RoleService
from personalscraper.app.accounts.roster import RosterService
from personalscraper.app.accounts.sessions import SessionService
from personalscraper.app.accounts.sign_in_notice import SignInNotifier
from personalscraper.app.build_info import BuildInfo
from personalscraper.app.configuration import (
    events as _configuration_events,  # noqa: F401 — registers ConfigurationChanged
)
from personalscraper.app.idempotency.service import IdempotencyService
from personalscraper.app.owed import (
    events as _owed_events,  # noqa: F401 — registers OwedTried
)
from personalscraper.app.playback import (
    events as _playback_events,  # noqa: F401 — registers PlaybackChanged, ViewingRecorded and RemoteMoved
)
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor import (
    events as _supervisor_events,  # noqa: F401 — registers RunQueued, RunAdmitted, RunProgressed, RunSettled
)
from personalscraper.app.supervisor.service import RunService
from personalscraper.app.system import (
    events as _system_events,  # noqa: F401 — registers E3 (ServiceStateChanged)
)
from personalscraper.core.event_bus import EventBus

if TYPE_CHECKING:
    from personalscraper.app.accounts.actor import Actor
    from personalscraper.app.acquisition.completeness import FollowCompleteness
    from personalscraper.app.acquisition.follows import FollowService
    from personalscraper.app.acquisition.ranking import RankingPreview
    from personalscraper.app.acquisition.recommendation_sources import RecommendationSources
    from personalscraper.app.acquisition.releases import ReleaseOffers
    from personalscraper.app.acquisition.search import ProviderSearch
    from personalscraper.app.acquisition.seasons import SeasonAsk
    from personalscraper.app.acquisition.suggestions import Suggestions
    from personalscraper.app.acquisition.triggers import AcquisitionRuns
    from personalscraper.app.acts.service import HandActs
    from personalscraper.app.composition import LazyProviders
    from personalscraper.app.configuration.catalogue import SettingsCatalogue
    from personalscraper.app.configuration.files import ConfigurationFiles
    from personalscraper.app.configuration.restart import ConfigurationRestart
    from personalscraper.app.configuration.save import ConfigurationSave
    from personalscraper.app.configuration.secrets import ConfigurationSecrets
    from personalscraper.app.decisions.staged_medium import DecisionMedia
    from personalscraper.app.history.reads import RunHistory
    from personalscraper.app.library.completeness import CatalogueView
    from personalscraper.app.library.deleting import LibraryDeletion
    from personalscraper.app.library.episode_correction import EpisodeCorrections
    from personalscraper.app.library.explore import Exploration
    from personalscraper.app.library.folder_identity import FolderIdentities
    from personalscraper.app.library.off_catalogue import OffCatalogue
    from personalscraper.app.library.reads import LibraryReads
    from personalscraper.app.library.rescrape import LibraryRescrape
    from personalscraper.app.library.same_id import SameIdFolders
    from personalscraper.app.library.sheets import MediaSheets
    from personalscraper.app.maintenance.runs import MaintenanceRuns
    from personalscraper.app.notifications.devices import PushDevices
    from personalscraper.app.notifications.push_events import PushRelay
    from personalscraper.app.owed.reads import OwedReads
    from personalscraper.app.playback.service import PlaybackService
    from personalscraper.app.remote.service import RemoteService
    from personalscraper.app.system.service import SystemService
    from personalscraper.app.trackers.cross_seed import CrossSeedService
    from personalscraper.app.trackers.publication import UploadService
    from personalscraper.app.trackers.ratio_control import RatioControlService
    from personalscraper.app.trackers.ratio_keeper import RatioKeeperService
    from personalscraper.app.trackers.ratio_measures import RatioMeasureService
    from personalscraper.app.trackers.service import DownloadService, TrackerService
    from personalscraper.app.tunnels.decisions import DecisionService
    from personalscraper.app.tunnels.levers import PipelineLevers
    from personalscraper.app.tunnels.quarantine import Quarantine
    from personalscraper.app.tunnels.read_model import CardReads, Queue
    from personalscraper.app.tunnels.service import TunnelService
    from personalscraper.app.tunnels.staging import StagedMedia


@dataclass(frozen=True)
class AcquisitionServices:
    """The acquisition's services (K3 DESIGN § 2.1), one bundle so ``AppServices`` gains one field.

    Attributes:
        follows: The follows, their requesters, quality, pause, removal, restore and reassign.
        seasons: A season asked by medium, of a follow or as a one-off request.
        completeness: A follow's aired catalogue against the library, season by season.
        releases: The release candidates of a wanted item, each named by a handle.
        ranking: The ranking editor's preview, its samples scored with each tracker's ratio standing.
        search: The metadata providers' search and lookup by identifier.
        suggestions: The deck of titles worth following.
        sources: How the last suggestions refresh's ask of each recommendation source ended.
        triggers: The detect, search and grab passes asked of the supervisor, and the schedule.
    """

    follows: FollowService
    seasons: SeasonAsk
    completeness: FollowCompleteness
    releases: ReleaseOffers
    ranking: RankingPreview
    search: ProviderSearch
    suggestions: Suggestions
    sources: RecommendationSources
    triggers: AcquisitionRuns


@dataclass(frozen=True)
class TunnelServices:
    """The tunnels' services (K4b DESIGN § 2.1), one bundle so ``AppServices`` gains one field.

    Attributes:
        tunnels: Start, resume, requeue, rescrape and abandon a tunnel.
        staged: The staged medium's verbs.
        quarantine: What the staging's quarantine holds, and its deletion.
        cards: Builds the card reads for one call (the owner is named, and the stores read, then).
        queue: Reads the acquisition queue for an account, identical readings asked together sharing one.
        levers: The pipeline's state and its global levers over every lane: pause, resume, kill and the
            automatic trigger.
        decisions: The decisions on the tunnel path: read, resolve, unresolve, reopen, dismiss and search.
        decision_media: Builds the read of the staged medium each decision's folder is, as its staging card
            names it, for one call (the store is opened by the read, never at the build).
    """

    tunnels: TunnelService
    staged: StagedMedia
    quarantine: Quarantine
    cards: Callable[[], CardReads]
    queue: Callable[[Actor], Queue]
    levers: PipelineLevers
    decisions: DecisionService
    decision_media: Callable[[], DecisionMedia]


@dataclass(frozen=True)
class TrackerServices:
    """The trackers' services (K5 DESIGN § 2.1), one bundle so ``AppServices`` gains one field.

    Attributes:
        roster: The configured trackers, and a broken obligation marked seen.
        downloads: The download client's entries, the seed obligations, a medium's cross-seed, and
            « Retirer de qBittorrent ».
        cross_seed: The cross-seed's gestures: cut, exclude, undo, search.
        uploads: The upload's gestures: the sheet, the publication or draft, its settlement and deletion.
        measures: What this environment's grabs cost in ratio, and what its torrents gave back.
        keeper: The room the ratio torrents take (RWK).
        ratio: RWK's pass: read, « look now », « take ».
    """

    roster: TrackerService
    downloads: DownloadService
    cross_seed: CrossSeedService
    uploads: UploadService
    measures: RatioMeasureService
    keeper: RatioKeeperService
    ratio: RatioControlService


@dataclass(frozen=True)
class NotificationServices:
    """The push notifications' services (K5 DESIGN § 2.1), one bundle so ``AppServices`` gains one field.

    Attributes:
        devices: The signed-in account's push devices and switches, and the public web push config.
    """

    devices: PushDevices


@dataclass(frozen=True)
class SystemServices:
    """The system's and maintenance's services (K8 DESIGN § 2.1), one bundle so ``AppServices`` gains one field.

    Attributes:
        reads: The reads of the system and maintenance screens.
        maintenance: The maintenance actions, listed and asked of the supervisor.
        history: The runs' history, a page or one run.
    """

    reads: SystemService
    maintenance: MaintenanceRuns
    history: RunHistory


@dataclass(frozen=True)
class ConfigurationServices:
    """Settings' services (K8 DESIGN § 2.7), one bundle so ``AppServices`` gains one field.

    Attributes:
        settings: The settings by topic.
        files: The configuration files, read.
        save: The save of one file.
        secrets: The secrets' names, and their write.
        restart: The restart owed, and the asking of one; one per process, which remembers it.
    """

    settings: SettingsCatalogue
    files: ConfigurationFiles
    save: ConfigurationSave
    secrets: ConfigurationSecrets
    restart: ConfigurationRestart


@dataclass(frozen=True)
class AppServices:
    """The application services of one process.

    Attributes:
        event_bus: The process's bus; a service publishes its domain events on it
            after its write commits. No publisher is attached yet.
        build_info: The build this process serves (``readVersion``).
        library: The library's listing and membership reads over the index and the aired catalogue.
        sheets: A medium's sheet and poster, over the index, the catalogue and the providers.
        exploration: A person's titles and a studio's, crossed with the library and the follows.
        rescrape: A medium's rescrape, launched through the maintenance path.
        deletion: A medium's deletion: its folders, its index rows and its Plex entry.
        same_id: A provider id several library folders hold, settled by the operator.
        identities: What a library folder is said to be, whatever was recorded for it.
        off_catalogue: The episode files the catalogue does not know, and what is said right of them.
        owed: What the filed media still miss, and when each thing is tried again.
        corrections: The episode files renamed as the episode they are, and their undo.
        catalogue_view: The aired catalogue and the ownership checker the reads and the sheets
            share; it owns them and closes them.
        app_store: The environment's ``app.db``, opened on first use.
        sessions: v1's sessions.
        accounts: The own account and the roster of accounts.
        roles: The roles of the accounts screen.
        credentials: The sign-in doors' shared end, the passwords and the owner's machine acts.
        plex_sign_in: The Plex door.
        own_sessions: The signed-in account's own sessions, listed and revoked.
        assistant_accesses: The named accesses the accounts give their assistants.
        notices: The signed-in account's in-app notices.
        runs: The in-process enqueue of a run or an item rescrape.
        sign_in_notifier: The Plex sign-in notifier, whose pending pushes ``close`` drains.
        push_relay: The relay of the trackers' events, whose pending pushes ``close`` drains.
        idempotency: The v1 writes' idempotency keys and their first answers.
        acquisition: The acquisition's services (K3).
        tunnels: The tunnels' services (K4b).
        trackers: The trackers' services (K5).
        notifications: The push notifications' services (K5).
        system: The system's and maintenance's services (K8).
        configuration: Settings' services (K8).
        acts: The acts asked by hand, done at once or once nothing holds what they touch.
        playback: What plays on the Plex server and what was watched, cut by what the reader may see.
        remote: Commands the server's players, within the reader's rights and the environment's guard.
        owned_providers: The provider registry these services built for themselves, closed
            with them; ``None`` when the process handed its own over, which its owner closes.
    """

    event_bus: EventBus
    build_info: BuildInfo
    library: LibraryReads
    sheets: MediaSheets
    exploration: Exploration
    rescrape: LibraryRescrape
    deletion: LibraryDeletion
    same_id: SameIdFolders
    identities: FolderIdentities
    off_catalogue: OffCatalogue
    owed: OwedReads
    corrections: EpisodeCorrections
    catalogue_view: CatalogueView
    app_store: AppStore
    sessions: SessionService
    accounts: RosterService
    roles: RoleService
    credentials: CredentialService
    plex_sign_in: PlexSignInService
    own_sessions: OwnSessionService
    assistant_accesses: AssistantAccessService
    notices: NoticeService
    runs: RunService
    idempotency: IdempotencyService
    acquisition: AcquisitionServices
    tunnels: TunnelServices
    trackers: TrackerServices
    notifications: NotificationServices
    system: SystemServices
    configuration: ConfigurationServices
    acts: HandActs
    playback: PlaybackService
    remote: RemoteService
    owned_providers: LazyProviders | None = None
    sign_in_notifier: SignInNotifier | None = None
    push_relay: PushRelay | None = None

    def close(self) -> None:
        """Release what the services hold: the catalogue view, ``app.db`` and their own registry, if opened.

        Called once, from the web parent's lifespan (Starlette never runs a mounted
        sub-application's lifespan); a lot adding a store or a publisher closes it here.
        """
        # First: a push still pending is sent before the store goes, not lost on restart.
        if self.sign_in_notifier is not None:
            self.sign_in_notifier.close()
        if self.push_relay is not None:
            self.push_relay.close()
        self.acquisition.follows.close()
        self.catalogue_view.close()
        self.app_store.close()
        if self.owned_providers is not None:
            self.owned_providers.close()
