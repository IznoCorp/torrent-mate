"""The ONE card read-model (K4b, DESIGN § 2.9): the queue's buckets, the staging's, the ladder, the journey.

Every card the acquisition queue, the staging and a journey sheet show is derived HERE, from the
tunnels of ``app.db``, the acquisitions K3 holds (the wanted rows and their requesters) and the
download client — so the card and the journey cannot disagree (§ 13). The engine never decides a
card's section: it serves the ladder and the closure; the interface sections them.

**The ladder** is the contract's ``JourneyStage``: eight rungs, « rangé » (``shelved``) carrying the
steps ``sorted``, ``enriched``, ``shelved``, and « enrichi » carrying ``metadata``, ``posters``,
``trailer`` (L24 OPEN 5 = B). The rungs before « arrivé » are read from the acquisition and the
client, the rest from the tunnel's rungs. **A journey stands on the first rung not done** (the operator,
2026-12-30: the card tells the truth): the sort and the clean run before the identification, so a
journey that waits, runs or stops on either stands on « identifié », never on « rangé » past it.
Their outcome keeps its own line under « rangé »: ``sorted`` reads done as soon as the sort passed.

**The buckets** (``AcquisitionQueue``): ``arrivals`` holds a card per tunnel still on its way or
closed and not yet seen by the reader; ``takeable``, ``blocked`` and ``inFlight`` hold K3's
acquisitions before any tunnel carries them, bucketed as K3 derives their state. A tunnel at its end
has no card; its journey answers. The staging's buckets hold the open staged tunnels, every staged
folder no tunnel carries yet, and every staged folder a ``superseded`` tunnel still holds
(:func:`ended_holds`), carded from that closed tunnel until the reader saw its closure. A
folder listed at a name a reclassification moved a medium out of is not the held one: it has its own
card. A folder a medium was reclassified into (:func:`reclassified_places`) has no card.

**The outages** (ruling A, 2026-12-10): a tracker the health record holds unanswered is ONE card,
``outages``, counting the acquisitions it holds: the searches it left inconclusive, each staying in
``inFlight``, its « cherché » waiting on ``tracker_unreachable``, and the tunnels it blocked, each
staying in ``arrivals``; all lifted on their own once the tracker answers.

**Membership** as K3: a reader holding ``acquisition.see.others`` reads every card, any other the
cards it asked for; a card nobody asked for (a folder dropped by hand) is read as the owner's.

The staging's ``mediaId`` is v0's ``media_id_for`` (``web/staging/read_model.py:104-116``),
duplicated: v1 never imports ``web/``.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass, field, replace
from enum import StrEnum
from functools import lru_cache
from itertools import chain, islice
from os import PathLike
from pathlib import Path, PurePath, PurePosixPath
from types import MappingProxyType
from typing import TYPE_CHECKING, Final, Protocol

from personalscraper.acquire.cadence import (
    ALL_FILTERED,
    CONCLUDED_OUTCOMES,
    KEPT_OUTCOMES,
    KEY_REFUSED_OUTCOME,
    NOT_FOUND_OUTCOMES,
    OUTAGE_OUTCOMES,
    REFUSAL_OUTCOMES,
)
from personalscraper.acquire.domain import held_pick_of, was_searched
from personalscraper.acquire.download_readings import DownloadStanding
from personalscraper.acquire.refusals import SearchRefusals
from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.authorise import requires
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.accounts.rights import Right
from personalscraper.app.acquisition.model import may_read
from personalscraper.app.acquisition.states import derive_episode_state
from personalscraper.app.notifications.to_handle import WaitingItem
from personalscraper.app.tunnels.blocks import step_reason_kept
from personalscraper.app.tunnels.model import (
    ENDED_STATES,
    MOVING_STATES,
    OPEN_STATES,
    BlockDetails,
    BlockReason,
    ClosureReason,
    FiledRelease,
    FilingUnit,
    LiftedBlock,
    Reclassification,
    Resumes,
    Rung,
    RungState,
    TracksRead,
    Tunnel,
    TunnelId,
    TunnelKind,
    TunnelState,
)
from personalscraper.app.tunnels.plex_wait import PlexCheck, plex_check
from personalscraper.app.tunnels.repository import QueueWalk, TunnelRepository
from personalscraper.app.tunnels.staged_contents import journeys_on, on_its_folder, same_stop, units_of
from personalscraper.app.tunnels.typed_year import correctable_year
from personalscraper.reports.reasons import StepReason, StepReasonCode

if TYPE_CHECKING:
    from personalscraper.acquire._stall_watch import ReplacementWithheld
    from personalscraper.acquire.domain import SeasonReason
    from personalscraper.acquire.ratio_cost import RatioCost
    from personalscraper.app.acquisition.long_waits import LongWait
    from personalscraper.dispatch.filing_progress import FilingProgress

__all__ = [
    "Acquisition",
    "AcquisitionFacts",
    "Card",
    "CardReads",
    "CardRequester",
    "Closure",
    "Download",
    "DownloadFacts",
    "LadderRung",
    "PlexMatch",
    "Queue",
    "RequesterVia",
    "Stage",
    "StageState",
    "StageWait",
    "StagedFolder",
    "StagedFolderFacts",
    "StagingBuckets",
    "WholeSeason",
    "identified_otherwise",
    "kind_named_by",
    "media_id_for",
    "staged_card_journeys",
    "reclassified_places",
    "staging_media_id",
    "staged_owners",
    "ended_holds",
    "watch_refusal",
]


class LadderRung(StrEnum):
    """The contract's ladder tokens: the eight rungs, then the steps « rangé » and « enrichi » carry."""

    REQUESTED = "requested"
    SEARCHED = "searched"
    GRABBED = "grabbed"
    DOWNLOADING = "downloading"
    ARRIVED = "arrived"
    IDENTIFIED = "identified"
    SHELVED = "shelved"
    VERIFIED = "verified"
    SORTED = "sorted"
    ENRICHED = "enriched"
    METADATA = "metadata"
    POSTERS = "posters"
    TRAILER = "trailer"


class StageState(StrEnum):
    """How a rung stands, the contract's ``JourneyStage.state``."""

    DONE = "done"
    NOW = "now"
    WAITING = "waiting"
    BLOCKED = "blocked"
    ASIDE = "aside"
    SKIPPED = "skipped"
    PENDING = "pending"


class StageWait(StrEnum):
    """Why a rung waits its turn, never a block: nothing stopped it, nobody lifts it (the contract's ``BlockReason``).

    ``medium_held``: the tunnel was refused at its media folder's lock, which a sibling tunnel holds while
    it files the same medium (a season of the same show), or waits for the sheet of the staged folder it joins; it
    climbs again once that filing ends, or that sheet is written.

    ``pipeline_paused``: the pipeline is paused and the tunnel waits in the queue; it climbs on at the resume.

    ``kept_for_seeding`` and ``not_own`` are the triage's (``triage_skip_reason``), on « arrivé » of an
    acquisition no tunnel carries: its download is complete and the arrival watch will never take it, its
    torrent marked for seeding only (``seed_only``, ``seed_pure``) or not this instance's (``not_own``). A
    hand lifts them in the client (the mark removed, the torrent filed back under the instance): the arrival
    watch then takes it.

    ``already_taken`` and ``superseded`` are the arrival watch's two other refusals of a complete download
    (``ArrivalWatch._arrived``): the ingest record already lists its hash or its tunnel is done (it was taken
    once, and is never taken twice), or its tunnel closed ``superseded`` (a release chosen later holds its
    place). No tunnel opens on it again; the request is ended by a hand.
    """

    MEDIUM_HELD = "medium_held"
    PIPELINE_PAUSED = "pipeline_paused"
    KEPT_FOR_SEEDING = "kept_for_seeding"
    NOT_OWN = "not_own"
    ALREADY_TAKEN = "already_taken"
    SUPERSEDED = "superseded"


#: How a download that nothing brings on by itself stands: its rung waits, it does not run.
_HALTED: Final = frozenset({DownloadStanding.PAUSED, DownloadStanding.BROKEN, DownloadStanding.REMOVED})

#: Why the arrival watch passes a complete download by for another cause than the triage (``Download.kept``).
_ALREADY_TAKEN: Final = "already_taken"
_SUPERSEDED: Final = "superseded"

#: The triage's skip reasons (``triage_skip_reason``) and the arrival watch's two other refusals, by what
#: « arrivé » waits on while one stands.
_WAIT_OF_KEPT: Final = {
    "seed_only": StageWait.KEPT_FOR_SEEDING,
    "seed_pure": StageWait.KEPT_FOR_SEEDING,
    "ratio": StageWait.KEPT_FOR_SEEDING,
    "not_own": StageWait.NOT_OWN,
    _ALREADY_TAKEN: StageWait.ALREADY_TAKEN,
    _SUPERSEDED: StageWait.SUPERSEDED,
}


class RequesterVia(StrEnum):
    """Where an asking happened, the contract's ``Requester.via``."""

    FOLLOW = "follow"
    REQUEST = "request"
    QBITTORRENT = "qbittorrent"
    #: A follow removed, whoever still holds its row: never worded as followed (row 627).
    FOLLOW_REMOVED = "followRemoved"
    #: A one-off request removed, whoever still holds its row: never worded as asked now (row 627).
    REQUEST_REMOVED = "requestRemoved"


@dataclass(frozen=True, slots=True)
class CardRequester:
    """An account that asked for a card's medium, and where.

    Attributes:
        account_id: The account.
        name: Its display name; the one it had, once deleted.
        via: Where it asked.
        removed: The account was deleted.
        paused: Its own pause is the follow's to it, were it alone to ask (``Requester.alone``).
    """

    account_id: AccountId
    name: str
    via: RequesterVia
    removed: bool = False
    paused: bool = False


@dataclass(frozen=True, slots=True)
class FolderJourney:
    """One journey at rest on a staged folder, as its card names it.

    Attributes:
        journey_id: The tunnel.
        season: Its season; ``None`` for a film, or one not known.
        episode: Its episode, if it is of one alone.
    """

    journey_id: TunnelId
    season: int | None
    episode: int | None


@dataclass(frozen=True, slots=True)
class SheetMedium:
    """The medium a folder's own sheet (its NFO) names.

    Attributes:
        keys: Its key at each provider, ``"<provider>:<id>"``; empty for a folder with no readable sheet.
        title: Its title; ``None`` when the sheet gives none.
        poster: Its poster's address, the provider's; ``None`` when the sheet gives none.
    """

    keys: frozenset[str]
    title: str | None = None
    poster: str | None = None


@dataclass(frozen=True, slots=True)
class WholeSeason:
    """A season the engine asked whole because nothing gave some of its episodes alone.

    Attributes:
        reason: The episodes, and what the library held when it was asked.
        size_bytes: The pack's size; ``None`` before one is found, or when its tracker stated none.
    """

    reason: SeasonReason
    size_bytes: int | None = None


@dataclass(frozen=True, slots=True)
class Acquisition:
    """One wanted row as the card reads it, with K3's requesters (DESIGN § 2.2).

    Attributes:
        wanted_id: The wanted row.
        title: The medium's title.
        kind: Film, episode or season.
        status: The wanted row's status (``pending``, ``searching``, ``available``, ``grabbed``,
            ``absorbed``, ``done``…).
        enqueued_at: When it was asked for.
        requesters: Who asked for it (K3's, the owner for a follow with none).
        media_key: The medium's ``AcquisitionKey`` wire form.
        asked_keys: The medium's key at every provider its row and its follow name it by, ``media_key`` among them;
            empty when only that one is known.
        season: Its season, if any.
        episode: Its episode, if any.
        last_search_at: When it was last searched; ``None`` when never, or for a request the reprise carried and no
            pass took yet, whose outcome is kept.
        last_search_outcome: The last search's named outcome; ``None`` when never searched.
        last_search_found: The takeable candidates it counted; ``None`` when it did not conclude.
        next_search_at: The first search pass at or after the date the row's own cadence tier makes it due
            again, epoch seconds; ``None`` for a row not waiting on a search, never searched (the next pass
            takes it), whose follow is paused, or where no pass is scheduled.
        grabbed_hash: The hash of the release it is committed to, if any.
        grabbed_at: When that release was grabbed.
        release_name: That release's name, when known.
        taken_instead: What that release names when it is another film than the one asked for; ``None`` else.
        release_cost: What taking it added to the account's counted download; ``None`` when no grab recorded it.
        whole_season: Why the engine asked its season whole; ``None`` else.
        trigger: ``manual``, ``automatic``, or ``None`` when unknown.
        absorbed_by: The wanted row of the season that carries it, if any.
        poster: Its follow's poster, ``None`` when none is known.
        dispatched: Whether the provenance of its grabbed torrent says the release was filed (row 627).
        owned: Whether the library holds a live file of the film or episode it asks for, as « Suivis » reads it
            (row 891); ``False`` for a season, or when the library could not be read.
        replacement_withheld: Why the last reswitch pass held back the replacement of its grabbed download, and
            since when (row 954); ``None`` unless its row is ``grabbed`` and a pass held that hash back.
        replacing: Its film's follow carries a replacement asked and not yet ended (``replace_owned``, row 1012).
        subtitles_accepted: Its follow carries the VOSTFR exception a person asked for it alone.
        last_grab_reason: The reason its last grab attempt left on the row (``wanted.last_grab_reason``): the
            hold of a release a person picked among them; ``None`` when it left none.
        grab_failed: Why it still waits after a grab, while nothing searched it since
            (:func:`~personalscraper.acquire.domain.grab_failure_of`); ``None`` when no grab left a reason.
        criteria_unreadable: It waits, and its stored criteria or its follow's profile do not decode: no pass
            searches it until a search is asked again.
        search_queued: A pass asked for its follow (a prime, a search or a grab) waits in the supervisor's
            queue, not started, and the row is still ``pending``: its ask is in the queue.
        search_under_way: A search was asked of its follow and has not reached the row yet, or searches it now:
            its last verdict is an older search's.
        take_under_way: Its release is found, and the pass asked of its follow takes it, waiting or running.
        release_date: Its film's release date while that date is ahead, ISO-8601 (row 813): the pass does not
            search the film before it; ``None`` for an episode, a season, or a film that is out.
        release_undated: The provider announces its film and names no date for it.
        release_unread: With it: nobody read that date yet.
    """

    wanted_id: int
    title: str
    kind: TunnelKind
    status: str
    enqueued_at: int
    requesters: tuple[CardRequester, ...] = ()
    media_key: str | None = None
    season: int | None = None
    episode: int | None = None
    last_search_at: int | None = None
    last_search_outcome: str | None = None
    last_search_found: int | None = None
    next_search_at: int | None = None
    grabbed_hash: str | None = None
    grabbed_at: int | None = None
    release_name: str | None = None
    taken_instead: str | None = None
    release_cost: RatioCost | None = None
    whole_season: WholeSeason | None = None
    trigger: str | None = None
    absorbed_by: int | None = None
    poster: str | None = None
    dispatched: bool = False
    owned: bool = False
    replacement_withheld: ReplacementWithheld | None = None
    replacing: bool = False
    subtitles_accepted: bool = False
    last_grab_reason: str | None = None
    grab_failed: str | None = None
    #: What the row's last search found and which demand refused it (``wanted.last_search_refusals_json``).
    last_search_refusals: SearchRefusals | None = None
    search_queued: bool = False
    search_under_way: bool = False
    criteria_unreadable: bool = False
    take_under_way: bool = False
    release_date: str | None = None
    release_undated: bool = False
    release_unread: bool = False
    asked_keys: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class Download:
    """A torrent as the client holds it: never persisted by a tunnel.

    Attributes:
        progress: The fraction downloaded, ``0.0`` to ``1.0``.
        kept: Why the instance's own triage leaves it alone (``triage_skip_reason``: ``seed_only``,
            ``seed_pure``, ``not_own``), ``None`` when it takes it: a torrent kept is never filed. The card
            reads add the arrival watch's two other refusals of a complete download (``already_taken``,
            ``superseded``, :meth:`CardReads._held_download`).
        completed_at: When its download completed, as the client dates it; ``None`` while it downloads, or
            when the client gives no date.
        standing: How it stands in the client; ``REMOVED`` once two answers of the client in a row lacked it.
        since: Since when it stands still, is broken or was removed, as the watcher read it.
        known_at: While the client does not answer, when it last said this state; ``None`` while it answers.
    """

    progress: float
    kept: str | None = None
    completed_at: int | None = None
    standing: DownloadStanding = DownloadStanding.RUNNING
    since: int | None = None
    known_at: int | None = None

    @property
    def removed(self) -> bool:
        """Whether the client holds it no more, read twice in a row."""
        return self.standing is DownloadStanding.REMOVED

    @property
    def left_alone(self) -> StageWait | None:
        """Why a complete download will never arrive: the triage keeps its torrent, or the arrival watch refuses it.

        Returns:
            What « arrivé » waits on; ``None`` while it downloads, or when the arrival watch takes it.
        """
        if self.removed or self.progress < 1.0 or self.kept is None:
            return None
        return _WAIT_OF_KEPT.get(self.kept, StageWait.KEPT_FOR_SEEDING)


class AcquisitionFacts(Protocol):
    """Where the card reads K3's acquisitions (built over the acquire store by the route phase)."""

    def acquisition(self, wanted_id: int) -> Acquisition | None:
        """Read one acquisition by its wanted row, whatever its status.

        Args:
            wanted_id: The wanted row.

        Returns:
            The acquisition, or ``None`` when there is no such row.
        """
        ...

    def acquisitions(self, wanted_ids: Collection[int]) -> Mapping[int, Acquisition]:
        """Read several acquisitions by their wanted rows at once.

        Args:
            wanted_ids: The wanted rows.

        Returns:
            By wanted row, each one there is, whatever its status.
        """
        ...

    def open_acquisitions(self) -> Sequence[Acquisition]:
        """Read every acquisition still on its way.

        Returns:
            Them, whatever reader they are for.
        """
        ...

    def acquisitions_in(self, folder: str) -> Sequence[Acquisition]:
        """Read the acquisitions whose grabbed torrents the staging provenance places in a folder.

        Args:
            folder: The folder, absolute under the staging root.

        Returns:
            Them, whatever their status, by wanted row; none when no open provenance record is
            at or under the folder.
        """
        ...

    def grabbed_by(self, info_hash: str) -> Acquisition | None:
        """Read the acquisition that grabbed a torrent, whatever its status.

        Args:
            info_hash: The torrent's hash, in any letter case.

        Returns:
            The oldest wanted row holding that hash; ``None`` for a torrent no acquisition grabbed.
        """
        ...


class DownloadFacts(Protocol):
    """Where the card reads the client's torrents."""

    def download(self, info_hash: str) -> Download | None:
        """Read one torrent.

        Args:
            info_hash: Its hash.

        Returns:
            Its download, or ``None`` when the client does not hold it.
        """
        ...


@dataclass(frozen=True, slots=True)
class StagedFolder:
    """A folder of the staging, as the staging holds it.

    Attributes:
        path: The folder, absolute under the staging root.
        info_hash: The torrent it came from, when one matches.
        wanted_id: The acquisition that torrent belongs to, if any.
        kind: Film, episode or season, when its category says.
        series: It sits in a show's directory: a series, whether an episode or a season unknown.
    """

    path: str
    info_hash: str | None = None
    wanted_id: int | None = None
    kind: TunnelKind | None = None
    series: bool = False

    @property
    def is_medium(self) -> bool:
        """Whether its directory holds films or shows: any other folder is taken by nothing unasked."""
        return self.kind is not None or self.series


@dataclass(frozen=True, slots=True)
class ParkedFolder:
    """A film the sorter parked beside its place and that is still there (row 694).

    The sorter parks the staged film it replaces under a hidden name, moves the new one in, then removes
    the parked one. A removal that fails, or a move that left a partial folder at the place, leaves the
    parked film: the crash-recovery sweep never deletes it (it may be the only whole copy) and cannot
    put it back while its place is taken. Every staging reader skips hidden names, so no screen said it.

    Attributes:
        path: The parked folder, absolute under the staging root.
        name: The film folder's own name, the place it was parked from.
    """

    path: str
    name: str


class StagedFolderFacts(Protocol):
    """Where the card reads the staging's folders (built over the staging dirs by the route phase)."""

    def staged_folders(self) -> Sequence[StagedFolder]:
        """Read the staging's folders.

        Returns:
            Them, whatever reader they are for: :attr:`StagedFolder.is_medium` says which are media.
        """
        ...


@dataclass(frozen=True, slots=True)
class TrackerDown:
    """A tracker the engine's health record holds unanswered (``tracker_health``).

    Attributes:
        tracker: The tracker's name.
        since: When its run of unanswered calls began; ``None`` when unknown.
        last_ok_at: When it last answered a call; ``None`` when it never did.
    """

    tracker: str
    since: int | None
    last_ok_at: int | None = None


class TrackerFacts(Protocol):
    """Where the card reads which trackers do not answer (over ``tracker_health``)."""

    def unreachable_trackers(self) -> Sequence[TrackerDown]:
        """Read the configured trackers whose last call went unanswered.

        Returns:
            Them; none while every tracker answers.
        """
        ...


@dataclass(frozen=True, slots=True)
class TrackerOutage:
    """One tracker's outage: ONE card in « À traiter », whatever the searches it holds (ruling A, 2026-12-10).

    Attributes:
        tracker: The tracker that does not answer.
        since: When it stopped answering; ``None`` when unknown.
        waiting: The acquisitions it holds that the reader may see, searches and tunnels; each resumes on
            its own.
    """

    tracker: str
    since: int | None
    waiting: int


@dataclass(frozen=True, slots=True)
class LostSeed:
    """A torrent the client still holds whose files left the disk while its seeding was owed: ONE card.

    Attributes:
        info_hash: The torrent, lower-case.
        tracker: The tracker the seeding is owed to.
        title: What the engine names it.
        since: When its obligation was marked broken.
        files_back: Whether the files are on the disk again while the client seeds nothing yet.
    """

    info_hash: str
    tracker: str
    title: str
    since: int
    files_back: bool


class LongWaitFacts(Protocol):
    """Where the queue reads the shows proposed to leave the follows (over ``acquire.db``)."""

    def of(self, account_id: AccountId) -> Sequence[LongWait]:
        """Read the shows proposed to an account.

        Args:
            account_id: The account.

        Returns:
            Its own follows that nothing has come of for too long.
        """
        ...


class LostSeedFacts(Protocol):
    """Where the queue reads the lost seeds (over ``acquire.db``)."""

    def lost_seeds(self) -> Sequence[LostSeed]:
        """Read the torrents whose files are gone and whose obligation is broken for it.

        Returns:
            Them; none while every file is there.
        """
        ...


@dataclass(frozen=True, slots=True)
class Stage:
    """One rung of a ladder, or one step a rung carries (the contract's ``JourneyStage``).

    Attributes:
        rung: Which rung.
        state: How it stands.
        at: When it was passed, or since when it runs; ``None`` when unknown or not reached.
        reason: Why it is blocked, while it is; or why it waits its turn (:class:`StageWait`).
        resumes: Who lifts that block; ``None`` on a rung not stopped.
        blocked_since: When it stopped.
        details: What the block names beside its reason (tracker, threshold, provider, size).
        blocks: The blocks it went through and the engine lifted, oldest first.
        kept_newer: On « rangé », the units a pack's filing left to a later choice.
        steps: The steps it carries, in order (« rangé », « enrichi »).
        replacement_withheld: On « téléchargement » while it runs: why the reswitch holds back the replacement of
            this download judged dead, and since when (row 954); ``None`` on every other rung and download.
        filing: On « rangé » while the dispatch runs: where the copy stands; ``None`` otherwise.
        unanswered_trackers: On « cherché », or on « attrapé » once the release is taken, the trackers that did not
            answer the search that chose it (:func:`_choice_stages`).
        download: On « téléchargement » while it is not done: the torrent as the client holds it.
    """

    rung: LadderRung
    state: StageState
    at: int | None = None
    reason: BlockReason | StageWait | None = None
    resumes: Resumes | None = None
    blocked_since: int | None = None
    details: BlockDetails = field(default_factory=dict)
    blocks: tuple[LiftedBlock, ...] = ()
    kept_newer: tuple[FilingUnit, ...] = ()
    steps: tuple[Stage, ...] = ()
    replacement_withheld: ReplacementWithheld | None = None
    filing: FilingProgress | None = None
    unanswered_trackers: tuple[str, ...] = ()
    download: Download | None = None


@dataclass(frozen=True, slots=True)
class ClosureSeen:
    """Who marked a closure seen, for everybody.

    Attributes:
        account_id: The account; ``None`` for a reader who may not be told it.
        name: Its display name; the one it had, once deleted; empty beside no account.
        removed: The account was deleted.
        at: When.
    """

    account_id: AccountId | None
    name: str
    removed: bool
    at: int


@dataclass(frozen=True, slots=True)
class Closure:
    """A tunnel closed, said until somebody it concerns marks it seen (Q8, Q9).

    Attributes:
        reason: Why it closed.
        at: When.
        winner: For ``superseded``, the release line in place.
        folder_gone: ``files_absent`` because the medium's staging folder left the disk (a rung past the
            ingest found it gone), not because the torrent's content left the client's disk (the ingest's):
            the two read differently, and the second is the only one that names qBittorrent.
        library_folder: That folder was the library's, where the medium was filed, never the staging's.
        seen: Who marked it seen, and when; ``None`` while it is still to read.
    """

    reason: ClosureReason
    at: int
    winner: str | None
    folder_gone: bool = False
    library_folder: bool = False
    seen: ClosureSeen | None = None


@dataclass(frozen=True, slots=True)
class PlexMatch:
    """The medium Plex matched a filed folder to, while it waits for the operator.

    Attributes:
        title: The matched medium's title; when nothing was found or recognised, the title held, the one looked for.
        media_key: Its key, when the match names one.
        found: ``False`` when Plex showed no item for the filed folder: nothing was matched.
        title_suspect: ``True`` when Plex's item carries the identifier held and another title: the
            match is the right one, there is nothing a correction would change, only to confirm.
        recognised: ``False`` when Plex lists the item and matched it to nothing: there is nothing to confirm,
            only the held medium to match it to.
        no_section: ``True`` beside ``found`` ``False`` when no section of Plex covers the filed folder.
        year: The year Plex displays for the match, when known.
        held_year: The year of the medium held, when its sheet says one.
        held_key: The key of the medium held, at the provider the match was compared on.
    """

    title: str
    media_key: str | None = None
    found: bool = True
    title_suspect: bool = False
    recognised: bool = True
    no_section: bool = False
    year: int | None = None
    held_year: int | None = None
    held_key: str | None = None


@dataclass(frozen=True, slots=True)
class Card:
    """One acquisition's card: a tunnel's, or K3's before a tunnel carries it.

    Attributes:
        journey_id: The tunnel's opaque id (O-1 A); ``None`` before a tunnel carries it.
        title: The medium's title, else the release's name.
        kind: Film, episode or season, when known.
        media_key: The medium's key, once identified.
        info_hash: The torrent's hash, if any.
        ladder: The eight rungs.
        requesters: Who asked for it; empty for a folder dropped by hand.
        trigger: Who launched the acquisition, when known.
        season: Its season, if any.
        episode: Its episode, if any.
        absorbed_by: The season's journey that carries it, if any.
        release: The release it follows, once one is taken.
        asked_for: The title its request asked for, when its medium was identified as another: ``title``, ``poster``
            and ``media_key`` are then the medium identified's.
        asked_for_key: The film ``asked_for`` names, once the medium identified instead is filed: nothing seeks the
            one asked for any more, and the card offers to search it again.
        taken_instead: What that release names when it is another film than the one asked for: the card says what
            was downloaded, never that it is the film. ``None`` else.
        release_cost: What taking that release added to the account's counted download; ``None`` when no grab
            recorded it.
        whole_season: Why the engine asked its season whole; ``None`` else.
        plex_match: Plex's match, while it waits for the operator.
        failed_step: The step whose error stopped it.
        failed_reason: That step's own reason, where its refusal said one (row 949); ``None`` else.
        lacks: What its scrape could not put in place (an image, an episode's sheet), or put for want of
            better: no failure.
        typed_year: The year a person typed for its film, while it can still be corrected
            (:func:`~personalscraper.app.tunnels.typed_year.correctable_year`); ``None`` else.
        tracks_read: What its files really hold, once its verification read them; ``None`` before.
        dropped_by_hand: The folder was put in the staging by hand.
        closure: The tunnel's closure, until the reader saw it.
        media_id: Its staging id, while it has a staging folder.
        removal_media_id: The folder a removal of its own files names, once a later journey is the folder's.
        wanted_id: The acquisition it stands for (its wanted row); ``None`` for a direct add or a
            folder dropped by hand, and for a staged folder no tunnel links to its torrent yet.
        series: Its folder sits in a show's directory: a series even where ``kind`` is unknown.
        poster: Its acquisition's poster, ``None`` when none is known.
        found_nothing: Its last search concluded and nothing is being grabbed: no release is there yet
            (:data:`NOT_FOUND_OUTCOMES`), or releases exist and the profile rejects them all
            (:data:`ALL_FILTERED`). The ladder stands on « cherché » either way, never on the rung it has
            not reached.
        all_filtered: The second case alone: releases exist, none passes the profile. The card says so in words
            apart from a search that found nothing, and the row stays in « À traiter » (the auditor's ruling
            of 2026-12-22).
        next_search_at: The search pass that takes it again, epoch seconds (:attr:`Acquisition.next_search_at`).
        release_date: Its film's release date while it is ahead and the row waits on a search (row 813): the
            card says « sortie prévue le … », and that no search runs before it.
        release_undated: Its film is announced with no date, and the row waits on a search.
        release_unread: With it: nobody read that date yet.
        replacing: Its acquisition replaces a copy the library holds, from the ask until the replacement ends
            (row 1012): the card says the held version will be replaced at the filing.
        subtitles_accepted: Its acquisition also takes a release subtitled in French, asked for it alone.
        pick_held: Why the release a person picked for it was not taken, while its row is held for that pick
            (:func:`~personalscraper.acquire.domain.held_pick_of`): ``over_size``, ``not_freeleech``, ``gone``
            or ``failed``; ``None`` for a row no pick holds.
        grab_failed: Why it still waits after a grab that took nothing, or a download that ended before its time.
        search_queued: The pass asked for its follow waits in the supervisor's queue, not started: its ask is
            in the queue, said on the season's row as long as it waits.
        criteria_unreadable: Its request waits with stored criteria nothing can read: asking a search again repairs
            them.
        tracker_key_refused: Its last search was refused by every tracker for the identifier it gave
            (``tracker_auth``): the block waits on the trackers' settings, and the card says so.
    """

    journey_id: TunnelId | None
    title: str
    kind: TunnelKind | None
    media_key: str | None
    info_hash: str | None
    ladder: tuple[Stage, ...]
    requesters: tuple[CardRequester, ...]
    trigger: str | None
    season: int | None
    episode: int | None
    absorbed_by: TunnelId | None = None
    release: str | None = None
    asked_for: str | None = None
    asked_for_key: str | None = None
    taken_instead: str | None = None
    release_cost: RatioCost | None = None
    whole_season: WholeSeason | None = None
    plex_match: PlexMatch | None = None
    #: The Plex check under way: since when, and until when at the latest.
    plex_check: PlexCheck | None = None
    failed_step: Rung | None = None
    failed_reason: StepReason | None = None
    lacks: tuple[StepReason, ...] = ()
    typed_year: int | None = None
    tracks_read: TracksRead | None = None
    dropped_by_hand: bool = False
    closure: Closure | None = None
    media_id: str | None = None
    removal_media_id: str | None = None
    wanted_id: int | None = None
    series: bool = False
    poster: str | None = None
    found_nothing: bool = False
    release_date: str | None = None
    release_undated: bool = False
    release_unread: bool = False
    all_filtered: bool = False
    next_search_at: int | None = None
    replacing: bool = False
    subtitles_accepted: bool = False
    pick_held: str | None = None
    grab_failed: str | None = None
    #: What this row's own last search found and which demand refused it, while it waits on that search (row 886).
    search_refusals: SearchRefusals | None = None
    #: When that search ran, epoch seconds.
    searched_at: int | None = None
    search_queued: bool = False
    tracker_key_refused: bool = False
    criteria_unreadable: bool = False
    #: Every episode or video its folder holds, when the folder holds more than the card's release; empty else.
    folder_holds: tuple[str, ...] = ()
    #: Every journey at rest on its folder as it is, itself among them, the oldest first; empty for one alone there.
    folder_journeys: tuple[FolderJourney, ...] = ()
    #: What its scrape, though it passed, left for a person: a subtitle whose video cannot be told.
    remarks: tuple[StepReason, ...] = ()


@dataclass(frozen=True, slots=True)
class Queue:
    """The acquisition queue's four buckets (the contract's ``AcquisitionQueue``).

    Attributes:
        takeable: What a last search found and nothing grabbed yet.
        blocked: Searched, with a verdict that waits on an intervention (a broken key).
        in_flight: Searching, an outage-held search, downloading, or carried by a season; never a search that
            found nothing.
        arrivals: Every tunnel's card, on its ladder.
        outages: One card per tracker that does not answer, while it does not (ruling A, 2026-12-10).
        lost_seeds: One card per torrent whose files left the disk while it was owed; none for a reader who
            may not see the trackers.
        long_waits: One card per show the reader follows that nothing has come of for two years.
        closed: The closures somebody already marked seen, the latest closed first, at most
            :data:`_MOST_CLOSED`: nobody has anything to do about them, and their journey stays to be read.
    """

    takeable: tuple[Card, ...]
    blocked: tuple[Card, ...]
    in_flight: tuple[Card, ...]
    arrivals: tuple[Card, ...]
    outages: tuple[TrackerOutage, ...] = ()
    lost_seeds: tuple[LostSeed, ...] = ()
    long_waits: tuple[LongWait, ...] = ()
    closed: tuple[Card, ...] = ()


@dataclass(frozen=True, slots=True)
class StagingBuckets:
    """The staging's three buckets (``readStaging``).

    Attributes:
        stuck: Stopped before its filing.
        moving: On its way through the steps.
        settled: Filed, at its Plex check.
    """

    stuck: tuple[Card, ...]
    moving: tuple[Card, ...]
    settled: tuple[Card, ...]


#: The rungs before « arrivé »: the acquisition's and the client's, never the tunnel's.
_BEFORE_ARRIVAL: Final = (LadderRung.REQUESTED, LadderRung.SEARCHED, LadderRung.GRABBED, LadderRung.DOWNLOADING)

#: The tunnel's rungs, in the order the engine climbs them.
_ENGINE_ORDER: Final = tuple(Rung)

#: The tunnel's rungs each ladder element stands on, in the engine's order.
_ARRIVED: Final = frozenset({Rung.INGEST})
#: What runs before the medium is known stands on « identifié », which only the scrape passes.
_IDENTIFYING: Final = frozenset({Rung.SORT, Rung.CLEAN, Rung.SCRAPE})
_IDENTIFIED: Final = frozenset({Rung.SCRAPE})
#: « trié » stands on what tidies the folder once identified; the sort passes it from before.
_TIDYING: Final = frozenset({Rung.CLEANUP, Rung.ENFORCE})
_SORTED: Final = frozenset({Rung.SORT}) | _TIDYING
_TRAILER: Final = frozenset({Rung.TRAILERS})
_FILED: Final = frozenset({Rung.VERIFY, Rung.DISPATCH})
#: « rangé » › ``shelved`` is the filing: done only once the dispatch passed, never on verify alone.
_DISPATCHED: Final = frozenset({Rung.DISPATCH})
_VERIFIED: Final = frozenset({Rung.PLEX})
# The rungs a filing completes: a tunnel that filed its medium is past every one of them.
_FILING: Final = _SORTED | _TRAILER | _FILED

#: The states a stopped or moving step lends the rung that carries it.
_STANDING: Final = frozenset({StageState.NOW, StageState.WAITING, StageState.BLOCKED})

#: The states of a rung a tunnel stands on while it moves: running, or waiting its turn.
_MOVING: Final = frozenset({StageState.NOW, StageState.WAITING})

#: The rungs from which a staged medium is filed and waits its Plex check.
_SETTLED_RUNGS: Final = frozenset({Rung.PLEX})

#: The error the block of a tunnel stopped by hand holds (the worker's ``KILLED_ERROR``).
_KILLED_ERROR: Final = "killed"

#: How many closures already seen a queue lists: enough to find one again, never the whole past at every read.
_MOST_CLOSED: Final = 100

#: The block details a Plex match names (P14 writes them).
_MATCH_TITLE: Final = "match_title"
_MATCH_KEY: Final = "match_key"
_HELD_TITLE: Final = "held_title"
_CAUSE: Final = "cause"
_CAUSE_NOT_FOUND: Final = "not_found"
_CAUSE_UNRECOGNISED: Final = "unrecognised"
_CAUSE_NO_SECTION: Final = "no_section"
#: The cause of a ``plex_match`` block whose item holds the right identifier under another title (``plex.py``).
_CAUSE_TITLE_SUSPECT: Final = "title_suspect"

#: The wanted statuses with no card: the row is at its end, or its season's episodes carry it.
_ENDED_STATUSES: Final = frozenset({"done", "abandoned", "fallback_episodes"})
_FALLBACK: Final = "fallback_episodes"
_SEARCHING: Final = "searching"
_PENDING: Final = "pending"
_GRABBED: Final = "grabbed"
_ABSORBED: Final = "absorbed"

#: The length of a staging ``mediaId``: v0's ``media_id_for``.
_MEDIA_ID_LENGTH: Final = 16

#: A release name's episode marker (``S04E05``, ``S04E05E06``) and its season marker (``S04``, ``S01-S04``,
#: ``Saison 4``, ``Season.4``): a word of its own, so a film named ``S1m0ne`` is none.
_EPISODE_NAMED: Final = re.compile(r"(?<![A-Za-z0-9])S\d{1,3}E\d{1,4}(?![0-9])", re.IGNORECASE)
_SEASON_NAMED: Final = re.compile(
    r"(?<![A-Za-z0-9])(?:S\d{1,3}|(?:saison|season)[ ._-]*\d{1,3})(?![A-Za-z0-9])", re.IGNORECASE
)


def kind_named_by(name: str) -> TunnelKind | None:
    """Say what a release's own name says it is: an episode, a season, or nothing.

    A release dropped by hand, or a direct add the arrival read no grab of, has no kind of its own
    (nothing sets one before its sort), yet its name says ``S04`` (row 529).

    Args:
        name: The release's name, or its folder's.

    Returns:
        ``episode`` for an ``SxxExx`` marker, ``season`` for a season's marker alone, ``None`` when the
        name names neither (a film, or a name saying nothing).
    """
    if _EPISODE_NAMED.search(name):
        return TunnelKind.EPISODE
    if _SEASON_NAMED.search(name):
        return TunnelKind.SEASON
    return None


def media_id_for(relative_path: str) -> str:
    """The stable id of a staged medium: v0's ``media_id_for``, duplicated (v1 never imports ``web/``).

    Args:
        relative_path: ``category/folder`` relative to the staging root.

    Returns:
        The first 16 hex characters of the SHA-1 of the NFC-normalised path.
    """
    normalised = unicodedata.normalize("NFC", relative_path)
    return hashlib.sha1(normalised.encode("utf-8"), usedforsecurity=False).hexdigest()[:_MEDIA_ID_LENGTH]


@lru_cache(maxsize=16384)
def staging_media_id(staging_path: str, staging_root: PurePath) -> str:
    """The ``mediaId`` of a staging folder, whether its path is absolute or relative, NFC or NFD.

    Args:
        staging_path: The folder, absolute under the staging root or already relative to it.
        staging_root: The staging root.

    Returns:
        Its id: :func:`media_id_for` of its path relative to the root.
    """
    path = PurePosixPath(unicodedata.normalize("NFC", staging_path))
    root = PurePosixPath(unicodedata.normalize("NFC", str(staging_root)))
    relative = path.relative_to(root) if path.is_relative_to(root) else path
    return media_id_for(relative.as_posix())


def reclassified_places(records: Sequence[Reclassification], staging_root: PurePath) -> set[str]:
    """The staging folders a reclassified medium is in now, while its record stands (DESIGN § 2.12).

    Such a folder is the medium moved aside as no medium, which a restore puts back: the arrivals
    open no tunnel on it, and the staging read has no card for it. A medium moved on keeps the
    record of each move, so only where its latest one left it counts: a folder it only passed
    through is a place like any other, until that move is undone. Another medium leaving a folder
    frees nothing of the one the records put there.

    Args:
        records: Every standing reclassification, the oldest first.
        staging_root: The staging root a ``mediaId`` is relative to.

    Returns:
        Their ``mediaId``.
    """
    latest = {record.medium: record.to_path for record in records}
    return {staging_media_id(path, staging_root) for path in latest.values()}


def _latest_on(tunnels: Sequence[Tunnel], staging_root: PurePath) -> dict[str, Tunnel]:
    """The latest tunnel opened on each staging path, one that filed its episodes away giving way to one still there.

    A filing leaves in the staging the episodes that did not verify: their folder is then the one of the journeys
    that brought them, however late the journey that filed was opened. Only a journey that stopped there takes it: for
    one that runs, the path alone does not say the folder is its own.

    Args:
        tunnels: Every tunnel, the oldest opened first.
        staging_root: The staging root a ``mediaId`` is relative to.

    Returns:
        By ``mediaId``, the tunnel.
    """
    latest: dict[str, Tunnel] = {}
    for tunnel in tunnels:
        if tunnel.staging_path is None:
            continue
        media_id = staging_media_id(tunnel.staging_path, staging_root)
        before = latest.get(media_id)
        if (
            tunnel.filed
            and before is not None
            and before.state in (TunnelState.BLOCKED, TunnelState.CLOSED)
            and before.folder_left_at is None
            and on_its_folder(before)
        ):
            continue
        latest[media_id] = tunnel
    return latest


def staged_owners(tunnels: Sequence[Tunnel], staged: Collection[str | None], staging_root: PurePath) -> dict[str, str]:
    """The tunnel that can own each staged folder: the latest opened on its path.

    An id is a hash of the folder's relative path, so a folder listed at a tunnel's ``staging_path``
    may be a later one of the same name (the next episode of a show, filed in a folder named after
    it): only the latest tunnel opened on that path can own it; an older one names no staged medium.

    Args:
        tunnels: Every tunnel, the oldest opened first.
        staged: The ``mediaId`` of every folder the staging lists.
        staging_root: The staging root a ``mediaId`` is relative to.

    Returns:
        By ``mediaId`` of a listed folder, the id of the latest tunnel opened on its path.
    """
    latest = _latest_on(tunnels, staging_root)
    return {media_id: tunnel.id for media_id, tunnel in latest.items() if media_id in staged}


def ended_holds(tunnels: Sequence[Tunnel], staging_root: PurePath) -> dict[str, Tunnel]:
    """The staging folders an ended tunnel still holds: its latest closed ``superseded``, or a person left it as it is.

    The one rule the arrivals (no new tunnel on such a folder) and the staging read (its card is
    the ended tunnel's) share: « Laisser tel quel » stands, across passes and restarts, until the person
    takes the folder up again. A hold ends once the folder is recorded gone (``folder_left_at``): by
    the arrivals' tick that saw it missing, or by the app's verb that removed it, at that name or
    where a reclassification had put it.

    Args:
        tunnels: Every tunnel, the oldest opened first.
        staging_root: The staging root a ``mediaId`` is relative to.

    Returns:
        By ``mediaId``, the ended tunnel holding the folder.
    """
    latest = _latest_on(tunnels, staging_root)
    return {
        media_id: tunnel
        for media_id, tunnel in latest.items()
        if (tunnel.closure_reason is ClosureReason.SUPERSEDED or tunnel.set_aside) and tunnel.folder_left_at is None
    }


#: A library media folder's name, ``Title (Year)``: the title is what stands before the year.
_FILED_FOLDER: Final = re.compile(r"^(?P<title>.*\S)\s+\((?:19|20)\d{2}\)$")


def _stopped_alike(tunnel: Tunnel, other: Tunnel) -> bool:
    """Whether two journeys of one folder are stopped on one answer: the folder's identity, or the same stop.

    Args:
        tunnel: A journey.
        other: Another, whose staging path is the same.

    Returns:
        Whether they are.
    """
    return same_stop(tunnel, other) or all(
        one.carries_staged_folder
        and one.state is TunnelState.BLOCKED
        and one.block_reason is BlockReason.IDENTITY_PENDING
        for one in (tunnel, other)
    )


def _filed_title(filed_path: str | None) -> str | None:
    """The title of the medium a tunnel filed, read off its library folder's name.

    The dispatch names a media folder ``Title (Year)``; a folder with no year is its own title.

    Args:
        filed_path: The media folder the dispatch filed into, ``None`` while nothing is filed.

    Returns:
        The title, NFC; ``None`` while nothing is filed or when the path names no folder.
    """
    if filed_path is None:
        return None
    name = unicodedata.normalize("NFC", PurePosixPath(filed_path).name).strip()
    if not name:
        return None
    found = _FILED_FOLDER.match(name)
    return found.group("title") if found is not None else name


def staged_card_journeys(
    tunnels: Sequence[Tunnel],
    staged: Collection[str],
    reclassifications: Sequence[Reclassification],
    staging_root: PurePath,
) -> dict[str, str | None]:
    """The journey each staging card serves, by the ``mediaId`` it names (rows 126 and 141).

    The open tunnel
    carrying the folder, the ``superseded`` one still holding it, ``None`` for a folder's own card
    no tunnel carries. A decision on a staged folder names that journey, so a decision and its card
    agree — never a filed tunnel's at the name a new folder took.

    Args:
        tunnels: Every tunnel, the oldest opened first.
        staged: The ``mediaId`` of every folder the staging lists.
        reclassifications: Every standing reclassification, the oldest first.
        staging_root: The staging root a ``mediaId`` is relative to.

    Returns:
        By ``mediaId`` a staging card names, the id of the tunnel that card serves, or ``None``.
    """
    owners = staged_owners(tunnels, staged, staging_root)
    carried = {
        staging_media_id(tunnel.staging_path, staging_root)
        for tunnel in tunnels
        if tunnel.staging_path is not None and tunnel.carries_staged_folder
    }
    held = ended_holds(tunnels, staging_root)
    reclassified = reclassified_places(reclassifications, staging_root)
    by_id: dict[str, Tunnel] = {tunnel.id: tunnel for tunnel in tunnels}
    named: dict[str, str | None] = {}
    for media_id in staged:
        if media_id in reclassified:
            continue
        # The tunnel whose card names the folder, if any: the latest on its path, its medium not
        # filed and its folder never seen gone.
        owner = by_id.get(owners.get(media_id, ""))
        owning = owner if owner is not None and not owner.filed and owner.folder_left_at is None else None
        if media_id in carried:
            # Only an open tunnel's card is served.
            if owning is not None and owning.state in OPEN_STATES:
                named[media_id] = owning.id
            continue
        closed = held.get(media_id)
        if closed is None or closed.folder_taken_by is not None:
            # The folder's own card: no tunnel carries it yet.
            named[media_id] = None
        elif owning is not None and owning.id == closed.id:
            named[media_id] = closed.id
    return named


def _dated(token: LadderRung, at: int | None) -> Stage:
    """Lay a rung before « arrivé »: done only when something dates it, else never proven (skipped).

    Args:
        token: The rung.
        at: When it was passed, ``None`` when nothing recorded it (its wanted row gone, never searched).

    Returns:
        The rung, ``done`` at that date, or ``skipped`` with none.
    """
    return Stage(token, StageState.DONE if at is not None else StageState.SKIPPED, at=at)


def _left(tunnel: Tunnel, rungs: frozenset[Rung]) -> int | None:
    """When the tunnel last left one of these rungs done.

    Args:
        tunnel: The tunnel.
        rungs: The rungs.

    Returns:
        The latest ``left_at`` of a done stay on them, or ``None`` when none passed.
    """
    times = [
        entry.left_at
        for entry in tunnel.rungs
        if entry.rung in rungs and entry.state is RungState.DONE and entry.left_at is not None
    ]
    return max(times, default=None)


def _entered(tunnel: Tunnel) -> int | None:
    """When the tunnel entered the stay it is on.

    Args:
        tunnel: The tunnel.

    Returns:
        The last stay's ``entered_at`` while it is open, else ``None``.
    """
    if tunnel.rungs and tunnel.rungs[-1].left_at is None:
        return tunnel.rungs[-1].entered_at
    return None


def _stands_on(tunnel: Tunnel) -> Rung | None:
    """The rung a tunnel stands on: the first one not done.

    Args:
        tunnel: The tunnel.

    Returns:
        Its rung, or the next one when it left that rung done and has not entered the next yet (paused, or
        waiting its turn, between two rungs); ``None`` for a tunnel on none.
    """
    last = tunnel.rungs[-1] if tunnel.rungs else None
    if tunnel.rung is None or tunnel.state not in MOVING_STATES or last is None:
        return tunnel.rung
    if last.rung is not tunnel.rung or last.state is not RungState.DONE or last.left_at is None:
        return tunnel.rung
    return next(iter(_ENGINE_ORDER[_ENGINE_ORDER.index(tunnel.rung) + 1 :]), tunnel.rung)


def _behind_the_filing(tunnel: Tunnel, finished: frozenset[Rung]) -> bool:
    """Whether a ladder element is behind a tunnel's filed medium, passed whoever's execution ran it.

    Args:
        tunnel: The tunnel.
        finished: The rungs whose passing makes the element done.

    Returns:
        Whether it is: the filing's own rungs of any filed medium, and « identifié » too once the tunnel is at its Plex
        check, where a journey another's filing took may arrive without ever having scraped.
    """
    if tunnel.filed_path is None:
        return False
    return finished <= _FILING or (tunnel.rung is Rung.PLEX and finished <= _IDENTIFIED)


def _laid(
    token: LadderRung, tunnel: Tunnel, rungs: frozenset[Rung], *, done_on: frozenset[Rung] | None = None
) -> Stage:
    """Lay one ladder element from the tunnel's rungs it reads.

    The rung the tunnel stands on lends its state (running → ``now``, queued → ``waiting``, blocked
    → ``blocked`` with its block); the element reads ``done`` once a rung of ``done_on`` passed; any
    other ``pending``. A closed tunnel's rung stays ``blocked`` when a block was named on it,
    ``pending`` otherwise. A filed medium's correction reads the filing's rungs it never climbed ``done``,
    undated, whichever rung it stands on. A tunnel at its end reads ``done`` only the rungs it really left done (or
    the filing's, once its medium is filed); the rung it ended on without passing it reads ``aside``,
    dated when it ended, and the rungs it never reached stay ``pending``.

    Args:
        token: The element.
        tunnel: The tunnel.
        rungs: The tunnel's rungs it reads.
        done_on: The rungs whose passing makes it done; ``rungs`` when ``None``.

    Returns:
        The element.
    """
    finished = rungs if done_on is None else done_on
    lifted = tuple(block for block in tunnel.blocks if block.rung in rungs)
    if tunnel.state is TunnelState.DONE:
        left = _left(tunnel, finished)
        if _behind_the_filing(tunnel, finished):
            return Stage(token, StageState.DONE, at=left, blocks=lifted)
        # Ended standing on a rung of this element, its stay not left done: the element is not passed,
        # whichever of its other rungs passed before (« identifié » stands on sort, clean, scrape).
        if tunnel.rung in rungs and not (tunnel.rungs and tunnel.rungs[-1].state is RungState.DONE):
            return Stage(token, StageState.ASIDE, at=tunnel.updated_at, blocks=lifted)
        if left is not None:
            return Stage(token, StageState.DONE, at=left, blocks=lifted)
        return Stage(token, StageState.PENDING, blocks=lifted)
    if _stands_on(tunnel) in rungs:
        if tunnel.state is TunnelState.RUNNING:
            return Stage(token, StageState.NOW, at=_entered(tunnel), blocks=lifted)
        if tunnel.state is TunnelState.QUEUED:
            return Stage(token, StageState.WAITING, blocks=lifted)
        if tunnel.block_reason is not None:
            return Stage(
                token,
                StageState.BLOCKED,
                reason=tunnel.block_reason,
                resumes=tunnel.resumes,
                blocked_since=tunnel.blocked_since,
                details=dict(tunnel.block_details),
                blocks=lifted,
            )
        return Stage(token, StageState.PENDING, blocks=lifted)
    passed = _left(tunnel, finished)
    # A correction scrapes its medium where it is filed: from its first rung, the filing it never climbs is behind it.
    behind = _behind_the_filing(tunnel, finished)
    if passed is not None or behind:
        return Stage(token, StageState.DONE, at=passed, blocks=lifted)
    return Stage(token, StageState.PENDING, blocks=lifted)


def _carrying(token: LadderRung, steps: tuple[Stage, ...], kept_newer: tuple[FilingUnit, ...] = ()) -> Stage:
    """Lay a rung that carries steps: it stands where its standing step stands.

    Args:
        token: The rung.
        steps: Its steps, in order.
        kept_newer: The units a pack's filing left in place (« rangé »).

    Returns:
        The rung: its standing step's state and block; ``done`` once every step is; else ``pending``.
        Its ``blocks`` are its steps' lifted blocks, oldest first.
    """
    lifted = tuple(sorted((block for step in steps for block in step.blocks), key=lambda block: block.blocked_at))
    standing = next((step for step in steps if step.state in _STANDING), None)
    if standing is not None:
        return Stage(
            token,
            standing.state,
            at=standing.at,
            reason=standing.reason,
            resumes=standing.resumes,
            blocked_since=standing.blocked_since,
            details=dict(standing.details),
            blocks=lifted,
            kept_newer=kept_newer,
            steps=steps,
        )
    if all(step.state is StageState.DONE for step in steps):
        times = [step.at for step in steps if step.at is not None]
        return Stage(
            token, StageState.DONE, at=max(times, default=None), blocks=lifted, kept_newer=kept_newer, steps=steps
        )
    return Stage(token, StageState.PENDING, blocks=lifted, kept_newer=kept_newer, steps=steps)


def was_stopped(details: BlockDetails) -> bool:
    """Whether a block is a stop asked by hand, not a failure.

    Args:
        details: The block's details.

    Returns:
        Whether it is.
    """
    return details.get("error") == _KILLED_ERROR


def _correction_unfinished(tunnel: Tunnel) -> bool:
    """Say whether a tunnel corrects a filed medium in place and its scrape has not passed.

    Args:
        tunnel: The tunnel.

    Returns:
        Whether it does: only its folder's own sheet then says which medium the library holds.
    """
    return tunnel.corrected_in_place and tunnel.rung is Rung.SCRAPE


def _key_held_by(tunnel: Tunnel, held_key: Callable[[Path, str | None], str | None] | None) -> str | None:
    """The medium a tunnel's folder holds: what the library holds in it while its correction is unfinished.

    A CORRECTION MAY STOP PAST ITS NEW SHEET, the former film's files not removed: the library holds the medium
    chosen while the journey still carries the former one, whose sheet is of nothing the library has.

    Args:
        tunnel: The tunnel.
        held_key: Reads the key a library folder's own sheet names, given the journey's; ``None`` when none is wired.

    Returns:
        Its key; ``None`` for a medium not identified.
    """
    if held_key is None or tunnel.filed_path is None or not _correction_unfinished(tunnel):
        return tunnel.media_key
    return held_key(Path(tunnel.filed_path), tunnel.media_key)


def identified_otherwise(
    tunnel: Tunnel,
    asked: frozenset[str],
    *,
    staging_root: PurePath,
    sheet_medium: Callable[[Path], SheetMedium] | None,
    held_key: Callable[[Path, str | None], str | None] | None = None,
) -> SheetMedium | None:
    """The medium a tunnel's folder was identified as, when it is another than the one asked for.

    THE ONE READING of « identified otherwise »: En cours and Trackers name one torrent alike by it. Two media are told
    apart by a provider that names both, never by the lack of one: a film keyed by TVDB and asked for by TMDB is the
    same until its sheet gives a TMDB id that differs.

    Args:
        tunnel: The tunnel.
        asked: The keys of the medium asked for, ``"<provider>:<id>"``.
        staging_root: The staging root a tunnel's folder is relative to.
        sheet_medium: Reads the medium a folder's own sheet names; ``None`` when none is wired.
        held_key: Reads the key a library folder's own sheet names, given the journey's; ``None`` when none is wired.

    Returns:
        The medium identified, named by its sheet, else by its folder; ``None`` when it is the one asked for, when
        nothing tells them apart, or before it is identified.
    """
    key = _key_held_by(tunnel, held_key)
    if key is None or key in asked:
        return None
    folder = tunnel.filed_path or tunnel.staging_path
    medium = SheetMedium(frozenset({key}))
    if folder is not None and sheet_medium is not None:
        sheet = sheet_medium(Path(staging_root) / folder)
        # A sheet of another medium than the journey's says nothing of it: a later folder can bear the same name.
        medium = sheet if key in sheet.keys else medium
    compared = {one.partition(":")[0] for one in medium.keys} & {one.partition(":")[0] for one in asked}
    if not compared or medium.keys & asked:
        return None
    return medium if medium.title is not None else replace(medium, title=_filed_title(folder))


def _failed_reason(tunnel: Tunnel) -> StepReason | None:
    """The failing step's own reason, as the block of its step error kept it (row 949).

    Any rung's refusal may carry one (``RungRefused.step_reason``); the card words it with the reason's own sentence
    instead of the bare step.

    Args:
        tunnel: The tunnel.

    Returns:
        The reason, or ``None`` for a tunnel not stopped on a step error, or whose block kept none that reads (a
        record that is no JSON, a code the engine does not know): the step alone is then worded.
    """
    if tunnel.state is not TunnelState.BLOCKED or tunnel.block_reason is not BlockReason.STEP_ERROR:
        return None
    kept = step_reason_kept(tunnel.block_details)
    if kept is None and was_stopped(tunnel.block_details):
        # Stopped before the stop was kept as a reason: nothing failed, and nobody is named.
        return StepReason(StepReasonCode.STOPPED)
    return kept


def _pending_shelf() -> Stage:
    """« rangé » not reached, with its steps and « enrichi »'s, all pending.

    Returns:
        The rung.
    """
    enriched = Stage(
        LadderRung.ENRICHED,
        StageState.PENDING,
        steps=tuple(
            Stage(token, StageState.PENDING) for token in (LadderRung.METADATA, LadderRung.POSTERS, LadderRung.TRAILER)
        ),
    )
    steps = (Stage(LadderRung.SORTED, StageState.PENDING), enriched, Stage(LadderRung.SHELVED, StageState.PENDING))
    return Stage(LadderRung.SHELVED, StageState.PENDING, steps=steps)


#: The states of a rung a closed journey passed or never lived: its stop is the first rung in neither.
_PASSED_OR_NEVER: Final = frozenset({StageState.DONE, StageState.SKIPPED})


def _not_coming(stage: Stage) -> Stage:
    """Lay a rung of an ended journey: one it never reached will not come, ``skipped``, never « à venir ».

    A closed or done tunnel runs no rung again (a closure that reopens opens a NEW tunnel): its rungs and
    steps still ``pending`` are not applicable. What it passed, the rung its block was named on and the rung
    it was set aside on keep their state; so does a closed tunnel's stop (:meth:`CardReads._tunnel_ladder`).

    Args:
        stage: The rung, or a step it carries.

    Returns:
        It, ``skipped`` where it was ``pending``, its steps likewise.
    """
    state = StageState.SKIPPED if stage.state is StageState.PENDING else stage.state
    steps = tuple(_not_coming(step) for step in stage.steps)
    if state is stage.state and steps == stage.steps:
        return stage
    return replace(stage, state=state, steps=steps)


def _waiting_on(stage: Stage, reason: StageWait) -> Stage:
    """Lay a rung, and the step it stands on, waiting for what *reason* names.

    Args:
        stage: The rung the tunnel stands on.
        reason: What it waits on: the media folder a sibling tunnel holds, or the pipeline's pause.

    Returns:
        It waiting, its reason said; its steps done or not reached kept as they are.
    """
    steps = tuple(_waiting_on(step, reason) if step.state in _MOVING else step for step in stage.steps)
    return replace(stage, state=StageState.WAITING, reason=reason, steps=steps)


def _arrived(tunnel: Tunnel) -> Stage:
    """Lay « arrivé »: the tunnel's ingest, or its opening for a tunnel that has no ingest.

    A folder dropped by hand begins past the ingest: once the tunnel stands on a later rung,
    « arrivé » is done at its opening. A tunnel queued on no rung yet waits there.

    Args:
        tunnel: The tunnel.

    Returns:
        The rung.
    """
    if tunnel.rung is None and tunnel.state is TunnelState.QUEUED:
        return Stage(LadderRung.ARRIVED, StageState.WAITING)
    ingested = any(entry.rung is Rung.INGEST for entry in tunnel.rungs)
    if not ingested and tunnel.rung is not None and tunnel.rung is not Rung.INGEST:
        return Stage(LadderRung.ARRIVED, StageState.DONE, at=tunnel.created_at)
    return _laid(LadderRung.ARRIVED, tunnel, _ARRIVED)


def _release_of(tunnel: Tunnel, acquisition: Acquisition | None) -> str | None:
    """The release a journey's card names: the one its request took, as the card said it before the arrival.

    The torrent names itself otherwise than the tracker that offered it, and the card changed name on arriving.

    Args:
        tunnel: The journey.
        acquisition: Its request, if any.

    Returns:
        The name; the torrent's own for a journey no request took, or of a request that took another since.
    """
    if acquisition is None or (acquisition.grabbed_hash or "").lower() != (tunnel.info_hash or "").lower():
        return tunnel.release_name
    return acquisition.release_name or tunnel.release_name


def watch_refusal(tunnel: Tunnel | None, ingested: Callable[[], bool], grabbed_at: int | None = None) -> str | None:
    """Why the arrival watch never takes a complete torrent the triage does not keep.

    The watch's own two tests (``ArrivalWatch._arrived``): the ingest record lists the hash, or the
    torrent's tunnel is done or closed ``superseded``. A tunnel on its way carries the card itself, and one
    closed for a release that can come back reopens when it does: neither is a refusal.

    A done tunnel opened AFTER the row took the torrent is that row's own journey, ended filed: the watch
    refused nothing, the row only waits for the reconciliation to close it. Said « taken once already », a
    download filed normally invited dropping its request for as long as the library did not own its work
    yet (a pack one episode short, an index that lags). The refusal is the older journey: the torrent was
    filed once, and a row took it again since.

    Args:
        tunnel: The torrent's tunnel (``TunnelRepository.by_hash``: the one not closed first); ``None``
            when it has none.
        ingested: Whether the ingest record lists the torrent's hash; asked only when the tunnel says nothing.
        grabbed_at: When the row asking took the torrent, epoch seconds; ``None`` when the caller reads no
            row's own journey (a follow being removed: every done journey leaves its ask with no pass to
            take it).

    Returns:
        ``already_taken``, ``superseded``, or ``None`` when the watch will take it or took it for this row.
    """
    if tunnel is not None:
        if tunnel.state is TunnelState.DONE:
            own = grabbed_at is not None and tunnel.created_at >= grabbed_at
            return None if own else _ALREADY_TAKEN
        if tunnel.state is TunnelState.CLOSED and tunnel.closure_reason is ClosureReason.SUPERSEDED:
            return _SUPERSEDED
        if tunnel.state in OPEN_STATES:
            return None
    return _ALREADY_TAKEN if ingested() else None


class _Bucket(StrEnum):
    """The three K3 buckets an acquisition no tunnel carries goes to."""

    TAKEABLE = "takeable"
    BLOCKED = "blocked"
    IN_FLIGHT = "in_flight"


#: K3's episode state (``derive_episode_state``) → the bucket of a row no tunnel carries.
_BUCKET_OF_STATE: Final = {
    "to_grab": _Bucket.TAKEABLE,
    "pending": _Bucket.BLOCKED,
    "unverified": _Bucket.IN_FLIGHT,
    "acquiring": _Bucket.IN_FLIGHT,
    "absorbed": _Bucket.IN_FLIGHT,
}

#: How long a follow's own request waits before its refused releases are told: the French ones come days later.
_REFUSED_AFTER_S: Final = 2 * 24 * 3600

#: The block detail naming the tracker an outage is of (``BlockDetails``).
_TRACKER: Final = "tracker"
#: How the trackers of an outage are named together on a row more than one holds.
_TRACKERS_JOINED: Final = ", "


def _outage_of(tunnel: Tunnel) -> tuple[str, ...]:
    """The tracker whose outage blocks a tunnel, the ONE card that holds it (ruling A, 2026-12-10).

    Args:
        tunnel: The tunnel.

    Returns:
        That tracker, or nothing when no tracker's outage blocks it.
    """
    tracker = tunnel.block_details.get(_TRACKER)
    blocked = tunnel.state is TunnelState.BLOCKED and tunnel.block_reason is BlockReason.TRACKER_UNREACHABLE
    return (str(tracker),) if blocked and tracker is not None else ()


def _latest(instants: Iterable[int | None]) -> int | None:
    """The latest of the instants recorded.

    Args:
        instants: Epoch seconds, ``None`` where none was recorded.

    Returns:
        The latest, or ``None`` when none was recorded.
    """
    return max((one for one in instants if one is not None), default=None)


def _as_served(actor: Actor, cards: Iterable[Card]) -> tuple[Card, ...]:
    """The cards an actor reads: one without ``acquisition.see.others`` is named no other account.

    Args:
        actor: The reader.
        cards: Cards it may read.

    Returns:
        Them, in their order; for such a reader, its own ask alone on each, and a closure another marked seen with no
        name (the operator, 2026-12-31).
    """
    if actor.holds(Right.ACQUISITION_SEE_OTHERS):
        return tuple(cards)
    mine = actor.account_id
    served: list[Card] = []
    for card in cards:
        closure = card.closure
        if closure is not None and closure.seen is not None and closure.seen.account_id != mine:
            closure = replace(closure, seen=ClosureSeen(None, "", False, closure.seen.at))
        asked = tuple(one for one in card.requesters if one.account_id == mine)
        served.append(replace(card, requesters=asked, closure=closure))
    return tuple(served)


def left_aside(reader: Actor, askers: Iterable[CardRequester]) -> bool:
    """Whether an ask NO RELEASE IS TAKEN FOR is left out of what an account reads: it paused its own.

    An account without ``acquisition.see.others`` follows as if it were alone (the operator, 2026-12-31): paused, its
    follow waits for nothing, and the searches going on are another's. The queue, its count and every figure of the
    show ask it here. A download or a journey begun is on its way whoever paused, and is never asked of it.

    Args:
        reader: The account.
        askers: Who asked.

    Returns:
        Whether it is.
    """
    if reader.holds(Right.ACQUISITION_SEE_OTHERS):
        return False
    return any(one.paused and one.account_id == reader.account_id for one in askers)


def _waited_for(reader: Actor, acquisitions: Iterable[Acquisition]) -> list[Acquisition]:
    """The acquisitions an account's queue may place, the oldest ask first.

    Args:
        reader: The account.
        acquisitions: The open ones.

    Returns:
        Them, without those :func:`left_aside` that hold no release.
    """
    kept = (one for one in acquisitions if one.grabbed_hash is not None or not left_aside(reader, one.requesters))
    return sorted(kept, key=lambda one: (one.enqueued_at, one.wanted_id))


def _requesters_of(acquisitions: Sequence[Acquisition]) -> tuple[CardRequester, ...]:
    """Who asked for any of several acquisitions, each account once, in the order first met.

    Args:
        acquisitions: The acquisitions.

    Returns:
        Their requesters, an account asking for several named once, as it asked first.
    """
    named: dict[AccountId, CardRequester] = {}
    for acquisition in acquisitions:
        for requester in acquisition.requesters:
            named.setdefault(requester.account_id, requester)
    return tuple(named.values())


def _choice_stages(searched: Stage, grabbed: Stage, acquisitions: Sequence[Acquisition]) -> tuple[Stage, Stage]:
    """Name, on the rung of the choice, the trackers that did not answer the search that made it.

    The search pass's choice stands on « cherché »; the grab searches again, so its own choice stands on
    « attrapé ».

    Args:
        searched: The rung « cherché ».
        grabbed: The rung « attrapé ».
        acquisitions: What the ladder is of: one acquisition, or those one folder carries.

    Returns:
        Both rungs, the names on each; as given while every tracker answered.
    """
    names: dict[bool, set[str]] = {True: set(), False: set()}
    for one in acquisitions:
        if one.last_search_refusals is not None and one.last_search_outcome in KEPT_OUTCOMES:
            names[one.last_search_outcome == _GRABBED].update(one.last_search_refusals.unanswered_trackers)
    return (
        replace(searched, unanswered_trackers=tuple(sorted(names[False]))),
        replace(grabbed, unanswered_trackers=tuple(sorted(names[True]))),
    )


def _held_by(acquisition: Acquisition, down: Sequence[TrackerDown]) -> tuple[TrackerDown, ...]:
    """The trackers that do not answer and that left an acquisition's last search inconclusive.

    A verdict names no tracker. A tracker that answered after the search began did not leave it
    inconclusive (review 1215, 2): the verdict is an older outage's, another tracker's. The search's date
    is when it began, so the outage's start cannot be the bound: the search that met the tracker silent
    began before the first unanswered call it recorded.

    Args:
        acquisition: The acquisition.
        down: The trackers that do not answer.

    Returns:
        Those that hold it; none when its last verdict is none the search pass tries again as an outage.
    """
    if acquisition.last_search_outcome not in OUTAGE_OUTCOMES:
        return ()
    searched_at = acquisition.last_search_at
    return tuple(
        one for one in down if one.last_ok_at is None or (searched_at is not None and searched_at >= one.last_ok_at)
    )


def _waits_on_an_outage(ladder: Sequence[Stage]) -> bool:
    """Whether a ladder's « cherché » waits on a tracker that does not answer.

    Args:
        ladder: A card's ladder.

    Returns:
        True when it does.
    """
    return any(
        stage.rung is LadderRung.SEARCHED
        and stage.state is StageState.WAITING
        and stage.reason is BlockReason.TRACKER_UNREACHABLE
        for stage in ladder
    )


def _bucket_of(acquisition: Acquisition, down: Sequence[TrackerDown] = ()) -> _Bucket | None:
    """The K3 bucket of an acquisition no tunnel carries, read as « Suivis » reads its state (rows 891-893).

    Every open row takes K3's own derivation (:func:`derive_episode_state`, never a copy), fed the library's
    ownership as the follow reads it: a row ``searching`` reads its last verdict, as the follow does (row 891).
    ``to_grab`` is takeable; ``unverified`` (never searched), ``acquiring`` and ``absorbed`` are in flight; an
    owned film or episode (``in_library``) is in none: its follow says « À jour ». A ``pending`` row whose search
    found no release (:data:`NOT_FOUND_OUTCOMES`) is in none: nothing is in flight for it (« En vol » holds what
    moves, the auditor's ruling on row 611), and the next search lifts it, no intervention does. Nor is a row
    whose search did not conclude (``no_seeders``, ``search_api_error``, an outage over) while no search runs
    and no tracker that does not answer holds it (row 892); a current outage's row stays in flight, its reason
    on its card (ruling A). Any other ``pending`` row is blocked: its verdict waits on an intervention (a broken
    key waits on the tracker's settings), and « À traiter » carries every block that asks for one (the
    operator's amended ruling, operator-method.md « Environnements et back-end »).

    A ONE-OFF REQUEST keeps its card where a follow's row has none (row 1016): « Suivis » says what a follow's
    search found, and never lists a request, so a request on which nothing moves was on no screen at all and
    could be neither seen nor abandoned. Its waiting row is in flight, saying what its last search found and
    when the next one runs.

    A SEARCH ASKED OF ITS FOLLOW puts a row in flight until the pass has concluded it: what stood refused or
    unfound is being looked for again, and an older verdict says nothing of it. SO DOES A RELEASE FOUND that the same
    pass takes: it goes on searching the show's other seasons first, and the card left « En cours » meanwhile. AND A
    RELEASE BEING HANDED TO THE CLIENT: its hash is on the row, ``searching`` until the client answered.

    Args:
        acquisition: The acquisition.
        down: The trackers that do not answer.

    Returns:
        Its bucket; ``None`` for a row at its end, owned, or a follow's on which nothing moves.
    """
    if acquisition.status in _ENDED_STATUSES:
        return None
    handed = acquisition.status == _SEARCHING and acquisition.grabbed_hash is not None
    if (acquisition.search_under_way or acquisition.take_under_way or handed) and not acquisition.owned:
        return _Bucket.IN_FLIGHT
    # NOTHING CAN SEARCH IT: only a hand's ask lifts it.
    if acquisition.criteria_unreadable and not acquisition.owned:
        return _Bucket.BLOCKED
    unmoving = None if not _asked_once(acquisition) else _Bucket.IN_FLIGHT
    state = derive_episode_state(
        owned=acquisition.owned,
        wanted_status=acquisition.status,
        last_search_outcome=acquisition.last_search_outcome,
        last_search_found=acquisition.last_search_found,
    )
    if state == "pending" and acquisition.last_search_outcome in NOT_FOUND_OUTCOMES:
        return unmoving
    inconclusive = state == "unverified" and acquisition.last_search_outcome is not None
    if inconclusive and acquisition.status != _SEARCHING and not _held_by(acquisition, down):
        return unmoving
    return _BUCKET_OF_STATE.get(state)


def still_asked(acquisition: Acquisition, down: Sequence[TrackerDown] = ()) -> bool:
    """Whether the figures say an acquisition that holds no torrent asked, never missing: a season as an episode.

    WHAT A PERSON ASKED FOR stands for as long as its request does, whatever its searches found. WHAT A FOLLOW LOOKS
    FOR BY ITSELF is asked while the queue has a card for it with no search running; searched in vain it is missing,
    and stays so while it is searched again: read off a running search's card, an episode went from one word to the
    other at each pass (preprod, 2026-12-31).

    Args:
        acquisition: The acquisition.
        down: The trackers that do not answer.

    Returns:
        It.
    """
    if acquisition.status in _ENDED_STATUSES or acquisition.owned:
        return False
    if acquisition.trigger == "manual" or _asked_once(acquisition):
        return True
    at_rest = "pending" if acquisition.status == _SEARCHING else acquisition.status
    resting = replace(acquisition, status=at_rest, search_under_way=False, take_under_way=False)
    return _bucket_of(resting, down) is not None


def _asked_once(acquisition: Acquisition) -> bool:
    """Whether an acquisition is a standing one-off request's: every requester asked it once, none follows.

    A removed request reads ``requestRemoved`` and is none: its rows are closed by the removal. A row
    nobody asked for is the owner's, asking as its follow's scope does (``AcquireFacts._requesters``).

    Args:
        acquisition: The acquisition.

    Returns:
        True when it has requesters and each asked as a one-off request.
    """
    return bool(acquisition.requesters) and all(one.via is RequesterVia.REQUEST for one in acquisition.requesters)


def _said_aside(tunnels: Sequence[Tunnel], left_as_is: Collection[TunnelId]) -> set[tuple[int | None, str]]:
    """What the set-aside cards stand for: each its row, with the torrent its folder came from.

    Args:
        tunnels: Every tunnel.
        left_as_is: The tunnels at their end whose folder a person left as it is and whose card is served.

    Returns:
        The rows, each with that torrent's hash, lowercase; none for a folder that names no torrent.
    """
    return {
        (tunnel.wanted_id, tunnel.info_hash.lower())
        for tunnel in tunnels
        if tunnel.id in left_as_is and tunnel.info_hash is not None
    }


class CardReads:
    """The one card derivation for ``readAcquisitionQueue``, ``readJourney`` and ``readStaging``."""

    def __init__(
        self,
        tunnels: TunnelRepository,
        acquisitions: AcquisitionFacts,
        downloads: DownloadFacts,
        folders: StagedFolderFacts,
        *,
        owner: CardRequester,
        staging_root: str | PathLike[str],
        trackers: TrackerFacts | None = None,
        medium_waits: Callable[[TunnelId], bool] | None = None,
        paused: Callable[[], bool] | None = None,
        show_dirs: Collection[str] = (),
        film_dirs: Collection[str] = (),
        library_series: Mapping[str, bool] | None = None,
        ingested: Callable[[str], bool] | None = None,
        parked: Callable[[], Sequence[ParkedFolder]] | None = None,
        filings: Callable[[], Mapping[str, FilingProgress]] | None = None,
        lost: LostSeedFacts | None = None,
        long_waits: LongWaitFacts | None = None,
        videos: Callable[[Path], Sequence[str] | None] | None = None,
        held_title: Callable[[Path, str], str | None] | None = None,
        held_key: Callable[[Path, str | None], str | None] | None = None,
        sheet_medium: Callable[[Path], SheetMedium] | None = None,
        remarks: Callable[[TunnelId], tuple[StepReason, ...]] | None = None,
        name_of: Callable[[AccountId], tuple[str, bool]] | None = None,
        reading: Callable[[], AbstractContextManager[None]] = nullcontext,
    ) -> None:
        """Bind the reads to where they read.

        Args:
            tunnels: The tunnel rows.
            acquisitions: K3's acquisitions.
            downloads: The download client's torrents.
            folders: The staging's folders.
            owner: The Plex owner, as a direct add's requester (``via`` ``qbittorrent``); a card
                nobody asked for is read as the owner's.
            staging_root: The staging root a ``mediaId`` is relative to.
            trackers: The trackers that do not answer; ``None`` when no health record is wired, and no
                outage is then read.
            medium_waits: Whether a tunnel's last execution was refused at a media folder's lock still
                held (``tunnel_waits_on_held``); ``None`` when none is wired, and no such wait is read.
            paused: Whether the pipeline is paused (``hold.pipeline_paused``); ``None`` when no pause is wired.
            show_dirs: The staging's show directories, by name under the root: a tunnel whose folder left
                the staging is still read as a series by the directory it was opened in.
            film_dirs: The staging's film directories, likewise: a film.
            library_series: The library's category folders, by name: whether each files series or films. A filed
                medium's correction stands in one, and nothing else may say what it is.
            ingested: Whether the ingest record lists a torrent's hash (``IngestTracker.is_ingested``): the
                arrival watch passes such a torrent by; ``None`` when no record is wired, and none is read.
            parked: Reads the films the sorter parked and that are still beside their place
                (``StagingTree.parked_folders``); ``None`` when none is wired, and none is said.
            filings: Reads where the copy of each tunnel on its dispatch stands, by tunnel id; ``None`` when
                none is wired, and none is said.
            lost: The torrents whose files left the disk while they were owed; ``None`` when none is wired.
            long_waits: The shows proposed to leave the follows; ``None`` when none is wired.
            videos: Reads the videos of a staged folder, by their path below it, ``None`` when it cannot be read;
                ``None`` when none is wired, and no card says what its folder holds.
            held_title: Reads the title a library folder's own sheet gives a medium, by its key, ``None`` when the
                sheet names another; ``None`` when none is wired, and a failed correction is named by its folder.
            held_key: Reads the key of the medium a library folder's own sheet names now, given the one its journey
                carries; ``None`` when none is wired, and a failed correction leads to the medium it was filed as.
            sheet_medium: Reads the medium a folder's own sheet names; ``None`` when none is wired, and a medium
                identified otherwise than asked is named by its folder, with no poster.
            remarks: Reads what a journey's scrape left for a person; ``None`` when none is wired, and none is said.
            name_of: Names an account, and says whether it was deleted; ``None`` when none is wired, and the account
                that marked a closure seen is named by its key.
            reading: Holds what the reads of one queue share (:meth:`~.facts.ReadingStore.reading`).
        """
        self._reading = reading
        self._remarks = remarks
        self._name_of = name_of
        self._sheet_medium = sheet_medium
        self._lost = lost
        self._long_waits = long_waits
        self._videos = videos
        self._held_title = held_title
        self._held_key = held_key
        self._ingested = ingested
        self._parked = parked
        self._filings = filings
        self._show_dirs = frozenset(show_dirs)
        self._film_dirs = frozenset(film_dirs)
        self._library_series = dict(library_series or {})
        self._tunnels = tunnels
        self._trackers = trackers
        self._medium_waits = medium_waits
        self._paused = paused
        self._acquisitions = acquisitions
        self._downloads = downloads
        self._folders = folders
        self._owner = owner
        self._staging_root = PurePosixPath(staging_root)

    @requires("readAcquisitionQueue")
    def queue(self, actor: Actor) -> Queue:
        """Read the acquisition queue's four buckets, as the actor may see them.

        Args:
            actor: The reader.

        Returns:
            The buckets: each tunnel's card in ``arrivals`` (none for a tunnel at its end, save one whose
            folder a person left as it is, nor for a closure somebody marked seen, which ``closed`` keeps), the
            acquisitions no open tunnel carries in K3's three. A complete download the triage keeps is one
            card: none for the episodes its pack absorbed beside the season's, and none beside the closure card of
            the same torrent while that closure is to read.
        """
        with self._reading():
            return self._queue(actor)

    def _queue(self, actor: Actor) -> Queue:
        """Read the queue (:meth:`queue`).

        Args:
            actor: The reader.

        Returns:
            The buckets.
        """
        # A tunnel names its staged medium only while the staging still lists its own folder (row 106).
        staged = {self._media_id(folder.path) for folder in self._folders.staged_folders()}
        # WHAT IS LIVE, not the whole history: an ended journey is read only while its folder is in the staging.
        walk = self._tunnels.queue_walk(lambda path: self._media_id(path) in staged)
        tunnels = walk.tunnels
        owners = staged_owners(tunnels, staged, self._staging_root)
        arrivals = []
        stopped: Counter[str] = Counter()
        # The torrents a closure card of this reading already says (lowercase): one card for one download.
        closure_said: set[str] = set()
        # A folder a person left as it is keeps its card, set aside, while the staging lists it.
        left_as_is = {
            tunnel.id
            for media_id, tunnel in ended_holds(tunnels, self._staging_root).items()
            if tunnel.set_aside and tunnel.folder_taken_by is None and media_id in staged
        }
        # READ AT ONCE FOR EVERY CARD: a store opened per card checks the whole of its database each time.
        read = self._read_acquisitions(
            tunnel
            for tunnel in tunnels
            if tunnel.id not in walk.seen and (tunnel.state is not TunnelState.DONE or tunnel.id in left_as_is)
        )
        for tunnel in tunnels:
            if tunnel.state is TunnelState.DONE and tunnel.id not in left_as_is:
                continue
            if tunnel.id in walk.seen:
                continue
            card = self._tunnel_card(tunnel, owners=owners, reader=actor, read=read)
            if self._readable(actor, card):
                arrivals.append(card)
                stopped.update(_outage_of(tunnel))
                if tunnel.state is TunnelState.CLOSED and tunnel.info_hash is not None:
                    closure_said.add(tunnel.info_hash.lower())
        # A film the sorter parked is no tunnel's: it is said beside them, blocked, until a hand answers it.
        for parked in self._parked() if self._parked is not None else ():
            card = self._parked_card(parked)
            if self._readable(actor, card):
                arrivals.append(card)
        down = tuple(self._trackers.unreachable_trackers()) if self._trackers is not None else ()
        buckets, held = self._before_a_tunnel(actor, walk, left_as_is, closure_said, down)
        seen_all = actor.holds(Right.ACQUISITION_SEE_OTHERS)
        return Queue(
            takeable=_as_served(actor, buckets[_Bucket.TAKEABLE]),
            blocked=_as_served(actor, buckets[_Bucket.BLOCKED]),
            in_flight=_as_served(actor, buckets[_Bucket.IN_FLIGHT]),
            arrivals=_as_served(actor, arrivals),
            outages=tuple(
                TrackerOutage(one.tracker, one.since, held[one.tracker] + stopped[one.tracker])
                for one in down
                if held[one.tracker] or stopped[one.tracker] or seen_all
            ),
            lost_seeds=(
                tuple(self._lost.lost_seeds()) if self._lost is not None and actor.holds(Right.TRACKERS_VIEW) else ()
            ),
            long_waits=(
                tuple(self._long_waits.of(actor.account_id))
                if self._long_waits is not None and actor.holds(Right.ACQUISITION_FOLLOW)
                else ()
            ),
            closed=self._closed(actor, walk.past, owners),
        )

    def _closed(self, actor: Actor, past: Sequence[TunnelId], owners: Mapping[str, str]) -> tuple[Card, ...]:
        """Build the cards of the closures somebody marked seen, the latest closed first.

        Args:
            actor: The reader.
            past: Their tunnels' ids, the latest closed first.
            owners: By staged ``mediaId``, the tunnel that owns the folder (:func:`staged_owners`).

        Returns:
            Those the reader may see, at most :data:`_MOST_CLOSED`.
        """
        first = self._tunnels.several(past[:_MOST_CLOSED])
        read = self._read_acquisitions(first)
        # THE REST IS BUILT ONLY IF ASKED: when the reader may not see enough of the latest.
        latest = chain(
            first,
            chain.from_iterable(
                self._tunnels.several(past[start : start + _MOST_CLOSED])
                for start in range(_MOST_CLOSED, len(past), _MOST_CLOSED)
            ),
        )
        cards = (self._tunnel_card(one, owners=owners, reader=actor, settled=True, read=read) for one in latest)
        return _as_served(actor, islice((card for card in cards if self._readable(actor, card)), _MOST_CLOSED))

    def _read_acquisitions(self, tunnels: Iterable[Tunnel]) -> Mapping[int, Acquisition | None]:
        """Read the acquisitions of several tunnels at once.

        Args:
            tunnels: The tunnels.

        Returns:
            By wanted row each names, its acquisition; ``None`` when there is no such row.
        """
        wanted_ids = {tunnel.wanted_id for tunnel in tunnels if tunnel.wanted_id is not None}
        found = self._acquisitions.acquisitions(wanted_ids)
        return {wanted_id: found.get(wanted_id) for wanted_id in wanted_ids}

    def _sight_of(self, tunnel: Tunnel) -> ClosureSeen | None:
        """Who marked a closed tunnel seen.

        Args:
            tunnel: The tunnel.

        Returns:
            The account and when; ``None`` for a closure still to read.
        """
        sight = self._tunnels.closure_seen(tunnel.id)
        if sight is None:
            return None
        name, removed = (sight.account_id, False) if self._name_of is None else self._name_of(sight.account_id)
        return ClosureSeen(sight.account_id, name, removed, sight.at)

    def asked_by(self, journey_id: TunnelId) -> frozenset[AccountId]:
        """Who asked for a journey's medium, as its card says: the owner for one nobody asked.

        Args:
            journey_id: The tunnel's id.

        Returns:
            The accounts; none when no tunnel has that id.
        """
        tunnel = self._tunnels.get(journey_id)
        if tunnel is None:
            return frozenset()
        staged = {self._media_id(folder.path) for folder in self._folders.staged_folders()}
        card = self._tunnel_card(tunnel, owners=staged_owners(self._tunnels.listed(), staged, self._staging_root))
        return frozenset(one.account_id for one in card.requesters or (self._owner,))

    def _before_a_tunnel(
        self,
        actor: Actor,
        walk: QueueWalk,
        left_as_is: Collection[TunnelId],
        closure_said: set[str],
        down: Sequence[TrackerDown],
    ) -> tuple[dict[_Bucket, list[Card]], Counter[str]]:
        """Place the cards of the acquisitions no open tunnel carries, one card for one download.

        A complete download the triage keeps (:meth:`_placed`) is said once: the episodes a kept pack absorbed
        have no card beside their season's, and a row has none beside the closure card of its own torrent.

        A folder a person left as it is says its row only while its card is served, and only for the torrent it
        came from: a row searched again, or on a later release, is on its way and has its own card.

        Args:
            actor: The reader.
            walk: The tunnels of this reading.
            left_as_is: The tunnels at their end whose folder a person left as it is and whose card is served.
            closure_said: The torrents, lowercase, a closure card this reader is served already says.
            down: The trackers that do not answer now.

        Returns:
            The cards the reader may see, by bucket; and how many of them wait on each tracker down.
        """
        tunnels = walk.tunnels
        carried = {
            tunnel.wanted_id for tunnel in tunnels if tunnel.state in OPEN_STATES and tunnel.wanted_id is not None
        }
        aside = _said_aside(tunnels, left_as_is)
        # A torrent some tunnel holds, in any state, is that tunnel's: open, it draws its own card; done, it is
        # filed; closed, it is abandoned. None of them is a fallen-back season on its way (row 627).
        tunneled = walk.hashes
        placed: list[tuple[Acquisition, _Bucket, Card]] = []
        # The rows whose complete download the triage keeps and whose card this reader is served.
        left_alone: set[int] = set()
        for acquisition in _waited_for(actor, self._acquisitions.open_acquisitions()):
            torrent = (acquisition.grabbed_hash or "").lower()
            if acquisition.wanted_id in carried or (acquisition.wanted_id, torrent) in aside:
                continue
            bucket, download = self._placed(acquisition, tunneled, down)
            if bucket is None:
                continue
            kept = download is not None and download.left_alone is not None
            if kept and acquisition.grabbed_hash is not None and acquisition.grabbed_hash.lower() in closure_said:
                # The triage closed its journey and that closure is still to read: its card says it, alone.
                continue
            card = self._acquisition_card(acquisition, down, download)
            if self._readable(actor, card):
                placed.append((acquisition, bucket, card))
                if kept:
                    left_alone.add(acquisition.wanted_id)
        buckets: dict[_Bucket, list[Card]] = {bucket: [] for bucket in _Bucket}
        held: Counter[str] = Counter()
        for acquisition, bucket, card in placed:
            if acquisition.status == _ABSORBED and acquisition.absorbed_by in left_alone:
                # One pack kept is one card: the season's says it for the episodes it absorbed.
                continue
            buckets[bucket].append(card)
            # Counted only where its own card says it waits: a search running now, or an episode a
            # season absorbed, keeps its last verdict on a card that does not wait (review 1215, 1).
            if _waits_on_an_outage(card.ladder):
                held.update(one.tracker for one in _held_by(acquisition, down))
        return buckets, held

    def _placed(
        self, acquisition: Acquisition, tunneled: Collection[str], down: Sequence[TrackerDown] = ()
    ) -> tuple[_Bucket | None, Download | None]:
        """Place an acquisition no open tunnel carries in its bucket, its torrent read once.

        A row whose download is complete and whose torrent the triage keeps (kept for seeding, or not this
        instance's) is blocked: no tunnel will ever carry it, so nothing is in flight (row 866), yet its request
        stays open until a hand lifts the mark in the client. « À traiter » carries it, its reason on « arrivé »
        (:meth:`_acquisition_ladder`); on no screen, the film's sheet offered to ask for it again. A row the
        library already holds, or at its end with no torrent left, keeps no card.

        Args:
            acquisition: The acquisition.
            tunneled: The hashes, lowercase, some tunnel holds.
            down: The trackers that do not answer now, which keep a row they hold in flight (:func:`_bucket_of`).

        Returns:
            Its bucket, ``None`` for none; and its torrent as the client holds it (:meth:`_held_download`).
        """
        download = self._held_download(acquisition)
        bucket = _bucket_of(acquisition, down)
        if bucket is None and self._holds_a_live_fallback(acquisition, tunneled, download):
            bucket = _Bucket.IN_FLIGHT
        if bucket is not None and download is not None and download.left_alone is not None:
            bucket = _Bucket.BLOCKED
        return bucket, download

    def _held_download(self, acquisition: Acquisition) -> Download | None:
        """Read the torrent an acquisition holds, once per card: its grabbed one, while it holds one.

        Args:
            acquisition: The acquisition.

        Returns:
            Its download; ``None`` for a row that holds no torrent (not grabbed, nor a season fallen back on its
            pack), or one the client does not hold. A complete download the triage takes and the arrival watch
            still passes by says why (:meth:`_refused_by_the_watch`): no tunnel will open on it, and « arrivé »
            would wait for ever with no reason.
        """
        if acquisition.status not in (_GRABBED, _FALLBACK) or acquisition.grabbed_hash is None:
            return None
        download = self._downloads.download(acquisition.grabbed_hash)
        if download is None or download.removed or download.progress < 1.0 or download.kept is not None:
            return download
        refused = watch_refusal(
            self._tunnels.by_hash(acquisition.grabbed_hash),
            lambda: self._ingested is not None and self._ingested(acquisition.grabbed_hash or ""),
            grabbed_at=acquisition.grabbed_at,
        )
        return download if refused is None else replace(download, kept=refused)

    def _holds_a_live_fallback(
        self, acquisition: Acquisition, tunneled: Collection[str], download: Download | None
    ) -> bool:
        """Say whether a season fallen back to its episodes still holds a torrent the client has (row 588).

        The row is at its end, its torrent is not: until the client lets it go, the acquisition is
        still on its way and « En cours » lists it, where no screen did. That is a season the cutoff
        fell back to its episodes while its pack is still coming, no tunnel opened on it yet. Keyed on
        the torrent (row 627): once a tunnel holds its current hash, whatever its state, the pack is
        that tunnel's; a regrab is a new hash, lifted again until its own tunnel opens. A row no tunnel
        ever carried (v0's, carried by the reprise without tunnels) whose provenance says the pack was
        dispatched only seeds a filed release.

        Args:
            acquisition: The acquisition.
            tunneled: The hashes, lowercase, some tunnel holds.
            download: Its grabbed torrent as the client holds it (:meth:`_held_download`).

        Returns:
            Whether it is a ``fallback_episodes`` row whose grabbed torrent no tunnel holds, its pack not
            dispatched, and the client holds.
        """
        return (
            acquisition.status == _FALLBACK
            and not acquisition.dispatched
            and acquisition.grabbed_hash is not None
            and acquisition.grabbed_hash.lower() not in tunneled
            and download is not None
            and not download.removed
        )

    @requires("readJourney")
    def journey(self, actor: Actor, journey_id: TunnelId) -> tuple[Stage, ...] | None:
        """Read one journey's ladder: the same list its card carries.

        Args:
            actor: The reader.
            journey_id: The tunnel's id.

        Returns:
            The ladder, or ``None`` when no tunnel has that id or the reader may not see it.
        """
        tunnel = self._tunnels.get(journey_id)
        if tunnel is None:
            return None
        # The same owners the queue reads, so a staged folder's ladder is the one its card carries.
        staged = {self._media_id(folder.path) for folder in self._folders.staged_folders()}
        card = self._tunnel_card(tunnel, owners=staged_owners(self._tunnels.listed(), staged, self._staging_root))
        return card.ladder if self._readable(actor, card) else None

    @requires("readStaging")
    def staging(self, actor: Actor) -> StagingBuckets:
        """Read the staging's three buckets: the open staged tunnels, then the folders no tunnel carries.

        Args:
            actor: The reader.

        Returns:
            ``settled`` a tunnel at its Plex check, which carries no folder once filed (one staged at
            its old name is another medium, with its own card); ``stuck`` a blocked one before it, and
            a folder a ``superseded`` tunnel holds (stopped before its filing, its torrent left
            seeding), its closure named, with no card once somebody marked it seen, and one a person
            left as it is, set aside on the rung it stands on; ``moving`` the
            rest and every film's or show's folder no tunnel carries or holds yet (it waits at « arrivé » for the
            sweep that opens its tunnel, O-7 A), one listed at a name a reclassification moved a medium out of
            among them (the held folder is elsewhere), save one a medium was reclassified into, which has no
            card; each card keyed by its ``mediaId``.
        """
        stuck: list[Card] = []
        moving: list[Card] = []
        settled: list[Card] = []
        tunnels = self._tunnels.listed()
        staged = self._folders.staged_folders()
        folder_of = {self._media_id(folder.path): folder for folder in staged}
        owners = staged_owners(tunnels, folder_of, self._staging_root)
        for tunnel in tunnels:
            if tunnel.staging_path is None or tunnel.state not in OPEN_STATES:
                continue
            # A filed tunnel's medium left the staging: a folder at its old name is not its own.
            lent = folder_of.get(self._media_id(tunnel.staging_path)) if tunnel.carries_staged_folder else None
            card = self._tunnel_card(tunnel, lent, owners=owners, reader=actor)
            if not self._readable(actor, card):
                continue
            if tunnel.rung in _SETTLED_RUNGS:
                settled.append(card)
            elif tunnel.state is TunnelState.BLOCKED:
                stuck.append(card)
            else:
                moving.append(card)
        # By mediaId on both sides: a tunnel's path and the folder's may differ in their Unicode form
        # (NFD on macOS) or in being relative to the staging root.
        carried = {self._media_id(tunnel.staging_path) for tunnel in tunnels if tunnel.carries_staged_folder}
        held = ended_holds(tunnels, self._staging_root)
        # A medium moved aside as no medium has left the staging read, as it leaves the acquisitions.
        reclassified = reclassified_places(self._tunnels.reclassifications(), self._staging_root)
        for folder in staged:
            media_id = staging_media_id(folder.path, self._staging_root)
            # No tunnel ever opens on what is no medium: a card would say it is on its way.
            if media_id in carried or media_id in reclassified or not (folder.is_medium or media_id in held):
                continue
            closed = held.get(media_id)
            # A held folder taken away is not at its name: one listed there is another.
            if closed is None or closed.folder_taken_by is not None:
                card, bucket = self._folder_card(folder), moving
            else:
                card, bucket = self._tunnel_card(closed, folder, owners=owners, reader=actor), stuck
            if self._readable(actor, card) and (card.closure is None or card.closure.seen is None):
                bucket.append(card)
        return StagingBuckets(*(_as_served(actor, cards) for cards in (stuck, moving, settled)))

    @requires("readAcquisitionQueue")
    def waiting_for_a_hand(self, actor: Actor) -> tuple[WaitingItem, ...]:
        """Read the cards of « À traiter » a person alone can lift: what its push announces.

        A rung blocked whose block a hand lifts (:class:`Resumes`): never an outage or a full disk, which the
        engine resumes itself, a closure, a folder set aside, a download kept for seeding, which only waits. And a
        request whose every release was refused by a demand a person can change (:func:`_refused_item`).

        Args:
            actor: The reader.

        Returns:
            The items, as :meth:`queue` orders their cards; one the reader may not see is left out.
        """
        queue = self.queue(actor)
        found = [item for card in queue.blocked if (item := _refused_item(card, self._owner.account_id)) is not None]
        for card in queue.arrivals:
            key = card.journey_id or card.media_id
            if key is None or card.closure is not None:
                continue
            stopped = next(
                (one for one in card.ladder if one.state is StageState.BLOCKED and one.resumes is Resumes.HAND),
                None,
            )
            if stopped is None or any(one.state is StageState.ASIDE for one in card.ladder):
                continue
            found.append(
                WaitingItem(
                    key=key,
                    title=_numbered(card),
                    journey_id=card.journey_id,
                    since=stopped.blocked_since,
                    askers=frozenset(one.account_id for one in card.requesters or (self._owner,)),
                    settled_by=_settled_by(card, stopped.reason),
                )
            )
        return tuple(found)

    def _readable(self, actor: Actor, card: Card) -> bool:
        """Whether an actor reads a card: ``acquisition.see.others``, else membership (as K3).

        Args:
            actor: The reader.
            card: The card.

        Returns:
            True when the actor holds ``see.others`` or is among the card's requesters — the
            owner's, for a card nobody asked for.
        """
        return may_read(actor, (one.account_id for one in card.requesters or (self._owner,)))

    def _media_id(self, staging_path: str | None) -> str | None:
        """The ``mediaId`` of a staging folder.

        Args:
            staging_path: The folder, absolute under the staging root or already relative.

        Returns:
            Its id, or ``None`` for a tunnel with no folder.
        """
        return None if staging_path is None else staging_media_id(staging_path, self._staging_root)

    def _tunnel_card(
        self,
        tunnel: Tunnel,
        folder: StagedFolder | None = None,
        *,
        owners: Mapping[str, str] | None = None,
        reader: Actor | None = None,
        settled: bool = False,
        read: Mapping[int, Acquisition | None] = MappingProxyType({}),
    ) -> Card:
        """Build one tunnel's card.

        Args:
            tunnel: The tunnel.
            folder: Its staging folder, when the staging is read: its directory says the kind the
                tunnel and its acquisition do not.
            owners: By the ``mediaId`` of every folder the staging lists, the tunnel that can own it
                (:func:`staged_owners`). The tunnel's ``staging_path`` stays its last once its folder
                left (filed, removed by hand): the card names a staged medium only while the folder
                there is its own — listed, the tunnel the latest opened on that path, its medium not
                filed and its folder never seen gone — else ``media_id`` is ``None``: never an id a
                verb answers ``media.not_found`` to, or a later folder of the same name.

            reader: Who reads: what another requester's journey put in a shared folder is not named to one who does
                not see that journey; ``None`` names everything.
            settled: Its closure is marked seen, which every reading of the queue builds again: no library disk is
                read for it, and it says what its journey and its folder's name do.
            read: The acquisitions already read for this answer, by wanted row; another is read by itself.

        Returns:
            Its card.
        """
        if tunnel.wanted_id is None:
            acquisition = None
        elif tunnel.wanted_id in read:
            acquisition = read[tunnel.wanted_id]
        else:
            acquisition = self._acquisitions.acquisition(tunnel.wanted_id)
        media_id = self._media_id(tunnel.staging_path)
        owns = (
            media_id is not None
            and (owners or {}).get(media_id) == tunnel.id
            and not tunnel.filed
            and tunnel.folder_left_at is None
        )
        owner = None if owns or media_id is None else self._tunnels.get(TunnelId((owners or {}).get(media_id, "")))
        # ONE FOLDER, ONE ANSWER: each journey stopped alike on it names the folder, or it is answered from the latest
        # one's card only. The path alone does not say they share it: a folder of that name can have come since.
        shares = owner is not None and _stopped_alike(tunnel, owner)
        # STOPPED ELSEWHERE THAN THE FOLDER'S LATEST, it is removed from its own card all the same: the act takes its
        # own files alone (``StagedMedia.discard``). Every other act on the folder stays with the latest.
        removable = (
            owner is not None
            and not shares
            and on_its_folder(owner)
            and on_its_folder(tunnel)
            and (tunnel.holds_set_aside or (tunnel.state is TunnelState.BLOCKED and tunnel.resumes is Resumes.HAND))
        )
        # Only the folder the tunnel owns now holds its grabs: never a later folder of the same name.
        carried = self._carried(tunnel) if acquisition is None and owns else ()
        # The acquisition that names the medium: the tunnel's own, else the first its folder carries.
        named = acquisition if acquisition is not None else (carried[0] if carried else None)
        # Until its scrape names the medium, the grab says it: the wanted row that grabbed the hash,
        # whatever its status, so a season waiting on its show's lock is known on its way (row 420).
        # Its identity only — a closed row is no acquisition the card names (row 100).
        grabbed = None
        if tunnel.media_key is None:
            grabbed = acquisition
            if grabbed is None and tunnel.info_hash is not None:
                grabbed = self._acquisitions.grabbed_by(tunnel.info_hash)
        dropped = tunnel.info_hash is None and tunnel.wanted_id is None and not carried
        if acquisition is not None:
            requesters = acquisition.requesters
        elif carried:
            requesters = _requesters_of(carried)
        elif tunnel.info_hash is not None and tunnel.wanted_id is None:
            requesters = (self._owner,)
        else:
            requesters = ()
        # IDENTIFIED OTHERWISE THAN ASKED: the card leads to the medium identified, so it names and draws that one.
        other = self._identified_otherwise(tunnel, acquisition, settled=settled)
        title = (
            other.title
            if other is not None and other.title is not None
            else named.title
            if named is not None and other is None
            # A journey no acquisition names: its medium's own title once filed, the release's only before.
            else (None if settled else self._kept_title(tunnel))
            or _filed_title(tunnel.filed_path)
            or tunnel.release_name
            or (PurePosixPath(tunnel.staging_path).name if tunnel.staging_path else None)
            or tunnel.id
        )
        closure = None
        if tunnel.state is TunnelState.CLOSED and tunnel.closure_reason is not None and tunnel.closed_at is not None:
            closure = Closure(
                tunnel.closure_reason,
                tunnel.closed_at,
                tunnel.closure_winner,
                # The ingest closes before any staging folder exists: a tunnel that has one was closed past it.
                folder_gone=tunnel.closure_reason is ClosureReason.FILES_ABSENT and tunnel.staging_path is not None,
                library_folder=tunnel.closure_reason is ClosureReason.FILES_ABSENT and tunnel.filed_path is not None,
                seen=self._sight_of(tunnel),
            )
        series = (
            folder.series
            if folder is not None
            else self._directory_of(tunnel.staging_path) in self._show_dirs or self._filed_as_series(tunnel) is True
        )
        season = grabbed.season if grabbed is not None else tunnel.season
        episode = grabbed.episode if grabbed is not None else tunnel.episode
        holds = self._shared_holds(tunnel, reader, episode) if (owns or shares) and series else ()
        journeys = self._at_rest_with(tunnel, reader)
        read_title = holds or (series and owns and (tunnel.holds_set_aside or tunnel.state is TunnelState.BLOCKED))
        if read_title and named is None and tunnel.staging_path is not None:
            # THE FOLDER IS THE SHOW'S, never one release's: its card names the show, and every episode it holds. So
            # does the card of the one journey left at rest there, once the others went.
            title = _filed_title(tunnel.staging_path) or title
        return Card(
            journey_id=tunnel.id,
            title=title,
            kind=tunnel.kind
            or (acquisition.kind if acquisition is not None else None)
            or (folder.kind if folder is not None else None)
            or (grabbed.kind if grabbed is not None else None)
            or self._kind_left(tunnel),
            media_key=grabbed.media_key
            if grabbed is not None
            else tunnel.media_key
            if settled
            else self._key_held(tunnel),
            info_hash=tunnel.info_hash,
            ladder=self._tunnel_ladder(tunnel, acquisition, carried),
            requesters=requesters,
            trigger=named.trigger if named is not None else None,
            season=season,
            episode=episode,
            folder_holds=holds,
            folder_journeys=journeys,
            remarks=() if self._remarks is None else self._remarks(tunnel.id),
            release=_release_of(tunnel, acquisition),
            asked_for=acquisition.title if other is not None and acquisition is not None else None,
            # Only once filed: until then its request still stands, and asking again would ask twice.
            asked_for_key=acquisition.media_key
            if other is not None and acquisition is not None and tunnel.filed and tunnel.kind is TunnelKind.MOVIE
            else None,
            taken_instead=next(
                (
                    one.taken_instead
                    for one in (acquisition, *carried)
                    if one is not None and one.grabbed_hash is not None and one.grabbed_hash == tunnel.info_hash
                ),
                None,
            )
            if other is None
            else None,
            # A row since committed to another release says nothing of this one.
            release_cost=next(
                (
                    one.release_cost
                    for one in (acquisition, *carried)
                    if one is not None and one.grabbed_hash is not None and one.grabbed_hash == tunnel.info_hash
                ),
                None,
            ),
            whole_season=acquisition.whole_season if acquisition is not None else None,
            plex_match=self._plex_match(tunnel),
            plex_check=plex_check(tunnel),
            # A tunnel at its end keeps the block it ended under (``Tunnel.done``), but no step is failing now.
            failed_step=tunnel.failed_step if tunnel.state is not TunnelState.DONE else None,
            failed_reason=_failed_reason(tunnel),
            lacks=tunnel.lacks,
            typed_year=correctable_year(tunnel),
            tracks_read=tunnel.tracks_read,
            dropped_by_hand=dropped,
            closure=closure,
            media_id=media_id if owns or shares else None,
            removal_media_id=media_id if removable else None,
            wanted_id=tunnel.wanted_id,
            series=series,
            poster=next((one.poster for one in (acquisition, *carried) if one is not None and one.poster), None)
            if other is None
            else other.poster,
            replacing=any(one.replacing for one in (acquisition, *carried) if one is not None),
            subtitles_accepted=any(one.subtitles_accepted for one in (acquisition, *carried) if one is not None),
        )

    def folder_askers(self, staging_path: str, journeys: Sequence[Tunnel]) -> list[frozenset[AccountId]]:
        """Who asked for the files of a staged folder: the accounts each card on it is readable by.

        Args:
            staging_path: The folder, absolute.
            journeys: Those whose files are in it, those stopped before their filing among them.

        Returns:
            By journey, then by download attached to the folder, its accounts; those of the folder's own card when no
            journey is on it. Empty for a folder nothing says anything of.
        """
        folder_of = {self._media_id(folder.path): folder for folder in self._folders.staged_folders()}
        owners = staged_owners(self._tunnels.listed(), folder_of, self._staging_root)
        cards = [self._tunnel_card(one, owners=owners) for one in journeys]
        folder = folder_of.get(self._media_id(staging_path))
        if not cards and folder is not None:
            cards = [self._folder_card(folder)]
        # A DOWNLOAD ATTACHED TO THE FOLDER is its requesters' too, whichever journey's card names them.
        attached = self._acquisitions.acquisitions_in(staging_path)
        asked = [*(card.requesters for card in cards), *(one.requesters for one in attached)]
        return [frozenset(asker.account_id for asker in one or (self._owner,)) for one in asked]

    def _at_rest_with(self, tunnel: Tunnel, reader: Actor | None) -> tuple[FolderJourney, ...]:
        """The journeys at rest on a tunnel's folder as it is: stopped on one answer, or left there by a person.

        ONE CARD STANDS FOR THEM ALL, and names each: the server alone counts them, for a folder that waits as for one
        set aside.

        Args:
            tunnel: The tunnel whose card it is.
            reader: Who reads: one it does not see is not named; ``None`` asks nothing.

        Returns:
            Them, itself among them, the oldest first; none when it is alone there.
        """
        if reader is None or tunnel.staging_path is None:
            return ()
        if tunnel.state is not TunnelState.BLOCKED and not tunnel.holds_set_aside:
            return ()
        alike = [
            one
            for one in journeys_on(self._tunnels.on_staging_path(tunnel.staging_path))
            if (one.holds_set_aside if tunnel.holds_set_aside else _stopped_alike(one, tunnel))
        ]
        if len(alike) < 2:
            return ()
        cards = [(one, self._tunnel_card(one, settled=True)) for one in alike]
        named = [
            (one.created_at, FolderJourney(one.id, card.season, card.episode))
            for one, card in cards
            if self._readable(reader, card)
        ]
        return tuple(journey for _, journey in sorted(named, key=lambda pair: pair[0])) if len(named) > 1 else ()

    def _shared_holds(self, tunnel: Tunnel, reader: Actor | None, episode: int | None) -> tuple[str, ...]:
        """What a show's staged folder holds, when it is more than the release of the card says: an act takes it all.

        Args:
            tunnel: The tunnel whose card names the folder.
            reader: Who reads: nothing is named to one who does not see all its requesters; ``None`` sees them.
            episode: The one episode the card is of, if any.

        Returns:
            Every episode or video of it; none when the card says as much.
        """
        if self._videos is None or tunnel.staging_path is None:
            return ()
        names = self._videos(Path(self._staging_root) / tunnel.staging_path) or ()
        journeys = journeys_on(self._tunnels.on_staging_path(tunnel.staging_path))
        if len(names) < 2 or (len(journeys) < 2 and episode is None):
            return ()
        if reader is not None and not reader.holds(Right.ACQUISITION_SEE_OTHERS):
            askers = self.folder_askers(str(Path(self._staging_root) / tunnel.staging_path), journeys)
            if any(reader.account_id not in one for one in askers):
                return ()
        return units_of(names)

    def _directory_of(self, staging_path: str | None) -> str | None:
        """The staging directory a tunnel's folder was opened in, by name under the root.

        Args:
            staging_path: The folder, absolute under the staging root or already relative to it.

        Returns:
            The directory's name; ``None`` for a tunnel with no folder, or one outside the root.
        """
        if staging_path is None:
            return None
        path = PurePosixPath(unicodedata.normalize("NFC", staging_path))
        root = PurePosixPath(unicodedata.normalize("NFC", str(self._staging_root)))
        relative = path.relative_to(root) if path.is_relative_to(root) else path
        return relative.parts[0] if len(relative.parts) > 1 else None

    def _kind_left(self, tunnel: Tunnel) -> TunnelKind | None:
        """What a tunnel whose own kind and acquisition say nothing is, from its directory and its name.

        The staging's folder, which says a film by its directory, is not read for a folder that left the
        disk; the tunnel keeps where it was opened. Then the name: a release naming a season is one.

        Args:
            tunnel: The tunnel.

        Returns:
            Its kind, or ``None`` when nothing says it.
        """
        if self._directory_of(tunnel.staging_path) in self._film_dirs or self._filed_as_series(tunnel) is False:
            return TunnelKind.MOVIE
        name = tunnel.release_name or (PurePosixPath(tunnel.staging_path).name if tunnel.staging_path else "")
        return kind_named_by(name)

    def _identified_otherwise(
        self, tunnel: Tunnel, acquisition: Acquisition | None, *, settled: bool = False
    ) -> SheetMedium | None:
        """The medium a tunnel's folder was identified as, when it is another than the one its request asked for.

        Args:
            tunnel: The tunnel.
            acquisition: What was asked for; ``None`` when the tunnel is no request's.
            settled: Its closure is marked seen: nothing is read of a folder filed in the library.

        Returns:
            It (:func:`identified_otherwise`).
        """
        if acquisition is None:
            return None
        asked = acquisition.asked_keys or frozenset(filter(None, [acquisition.media_key]))
        return identified_otherwise(
            tunnel,
            asked,
            staging_root=self._staging_root,
            sheet_medium=None if settled and tunnel.filed_path is not None else self._sheet_medium,
            held_key=None if settled else self._held_key,
        )

    def _kept_title(self, tunnel: Tunnel) -> str | None:
        """The title of the medium a correction's folder is still held as, its scrape not passed.

        A show's folder can bear the chosen show's name while its sheet, its key and the library keep the former one.

        Args:
            tunnel: The tunnel.

        Returns:
            The title its sheet gives that medium; ``None`` for any other tunnel, or a sheet that does not name it.
        """
        if self._held_title is None or tunnel.media_key is None:
            return None
        if tunnel.filed_path is None or not _correction_unfinished(tunnel):
            return None
        return self._held_title(Path(tunnel.filed_path), tunnel.media_key)

    def _key_held(self, tunnel: Tunnel) -> str | None:
        """The medium a tunnel's card leads to (:func:`_key_held_by`).

        Args:
            tunnel: The tunnel.

        Returns:
            Its key; ``None`` for a medium not identified.
        """
        return _key_held_by(tunnel, self._held_key)

    def _filed_as_series(self, tunnel: Tunnel) -> bool | None:
        """Whether the library category a tunnel's medium is filed in holds series.

        A correction opened on a library folder names no kind, and a film and a show can share one provider number.

        Args:
            tunnel: The tunnel.

        Returns:
            Whether it does; ``None`` for a medium not filed, or a category of neither.
        """
        if tunnel.filed_path is None:
            return None
        return self._library_series.get(unicodedata.normalize("NFC", PurePosixPath(tunnel.filed_path).parent.name))

    def _carried(self, tunnel: Tunnel) -> tuple[Acquisition, ...]:
        """The acquisitions a staged folder's tunnel carries though it names none (row 410).

        A folder a batch run staged opens a tunnel of its own, with no torrent and no wanted row
        (``arrivals``, « left by the batch »); the torrents ``staging_provenance`` holds in that folder
        are still the grabs of wanted rows. Only those of the tunnel's own medium are its: until its
        scrape names that medium, the folder may hold another's grabs, so it carries none. The caller
        asks only for a tunnel that owns its folder now.

        Args:
            tunnel: The tunnel.

        Returns:
            Those acquisitions; none for a tunnel of a torrent or of a wanted row, one with no folder
            or no medium yet, or a folder the provenance holds nothing open of its medium in.
        """
        if (
            tunnel.wanted_id is not None
            or tunnel.info_hash is not None
            or tunnel.staging_path is None
            or tunnel.media_key is None
        ):
            return ()
        return tuple(
            one for one in self._acquisitions.acquisitions_in(tunnel.staging_path) if one.media_key == tunnel.media_key
        )

    def _parked_card(self, parked: ParkedFolder) -> Card:
        """Build the card of a film the sorter parked and that is still beside its place (row 694).

        No tunnel carries it and none will: the sort left it aside, so it stands blocked before
        its identification, until a hand answers. Its
        ``media_id`` is the parked folder's own, so « Abandonner » moves that folder, and no other, to the
        quarantine; the film in place has its own card.

        Args:
            parked: The parked folder.

        Returns:
            Its card: the owner's, a film, blocked at « identifié » with the reason that names the folder.
        """
        return Card(
            journey_id=None,
            title=parked.name,
            kind=TunnelKind.MOVIE,
            media_key=None,
            info_hash=None,
            ladder=(
                *(Stage(token, StageState.SKIPPED) for token in _BEFORE_ARRIVAL),
                Stage(LadderRung.ARRIVED, StageState.DONE),
                Stage(LadderRung.IDENTIFIED, StageState.BLOCKED, reason=BlockReason.STEP_ERROR, resumes=Resumes.HAND),
                _pending_shelf(),
                Stage(LadderRung.VERIFIED, StageState.PENDING),
            ),
            requesters=(),
            trigger=None,
            season=None,
            episode=None,
            failed_step=Rung.SORT,
            failed_reason=StepReason(StepReasonCode.SORT_PARKED_LEFT, {"name": parked.name, "path": parked.path}),
            media_id=self._media_id(parked.path),
        )

    def _folder_card(self, folder: StagedFolder) -> Card:
        """Build the card of a staged folder no open tunnel carries.

        Args:
            folder: The folder.

        Returns:
            Its card: no journey yet, waiting at « arrivé »; its rungs before « arrivé » are its
            acquisition's when it has one, else never lived.
        """
        acquisition = self._acquisitions.acquisition(folder.wanted_id) if folder.wanted_id is not None else None
        before: tuple[Stage, ...]
        if acquisition is not None:
            requesters = acquisition.requesters
            before = (
                Stage(LadderRung.REQUESTED, StageState.DONE, at=acquisition.enqueued_at),
                _dated(LadderRung.SEARCHED, acquisition.last_search_at),
                _dated(LadderRung.GRABBED, acquisition.grabbed_at),
                _dated(LadderRung.DOWNLOADING, acquisition.grabbed_at),
            )
        else:
            requesters = (self._owner,) if folder.info_hash is not None else ()
            before = tuple(Stage(token, StageState.SKIPPED) for token in _BEFORE_ARRIVAL)
        return Card(
            journey_id=None,
            title=acquisition.title if acquisition is not None else PurePosixPath(folder.path).name,
            kind=folder.kind or (acquisition.kind if acquisition is not None else None),
            media_key=acquisition.media_key if acquisition is not None else None,
            info_hash=folder.info_hash,
            ladder=(
                *before,
                Stage(LadderRung.ARRIVED, StageState.WAITING),
                Stage(LadderRung.IDENTIFIED, StageState.PENDING),
                _pending_shelf(),
                Stage(LadderRung.VERIFIED, StageState.PENDING),
            ),
            requesters=requesters,
            trigger=acquisition.trigger if acquisition is not None else None,
            season=acquisition.season if acquisition is not None else None,
            episode=acquisition.episode if acquisition is not None else None,
            release=acquisition.release_name if acquisition is not None else None,
            taken_instead=acquisition.taken_instead if acquisition is not None else None,
            release_cost=acquisition.release_cost if acquisition is not None else None,
            whole_season=acquisition.whole_season if acquisition is not None else None,
            dropped_by_hand=folder.info_hash is None and acquisition is None,
            media_id=self._media_id(folder.path),
            wanted_id=folder.wanted_id,
            series=folder.series,
            poster=acquisition.poster if acquisition is not None else None,
            replacing=acquisition is not None and acquisition.replacing,
            subtitles_accepted=acquisition is not None and acquisition.subtitles_accepted,
        )

    @staticmethod
    def _plex_match(tunnel: Tunnel) -> PlexMatch | None:
        """Plex's match, while the tunnel is blocked on it; one under check asks nothing.

        Args:
            tunnel: The tunnel.

        Returns:
            The match its block names — not found or not recognised, under the title held, when Plex showed no
            item or matched it to nothing — or ``None``.
        """
        if tunnel.state is not TunnelState.BLOCKED or tunnel.block_reason is not BlockReason.PLEX_MATCH:
            return None
        details = tunnel.block_details
        cause = details.get(_CAUSE)
        if cause in (_CAUSE_NOT_FOUND, _CAUSE_NO_SECTION, _CAUSE_UNRECOGNISED):
            held = details.get(_HELD_TITLE)
            if not isinstance(held, str):
                return None
            if cause == _CAUSE_UNRECOGNISED:
                return PlexMatch(held, recognised=False)
            return PlexMatch(held, found=False, no_section=cause == _CAUSE_NO_SECTION)
        title = details.get(_MATCH_TITLE)
        if not isinstance(title, str):
            return None
        key = details.get(_MATCH_KEY)
        year, held_year, held_key = details.get("match_year"), details.get("held_year"), details.get("held_key")
        return PlexMatch(
            title,
            key if isinstance(key, str) else None,
            title_suspect=cause == _CAUSE_TITLE_SUSPECT,
            year=year if isinstance(year, int) else None,
            held_year=held_year if isinstance(held_year, int) else None,
            held_key=held_key if isinstance(held_key, str) else None,
        )

    def _tunnel_ladder(
        self, tunnel: Tunnel, acquisition: Acquisition | None, carried: Sequence[Acquisition] = ()
    ) -> tuple[Stage, ...]:
        """Lay a tunnel's eight rungs.

        Args:
            tunnel: The tunnel.
            acquisition: Its acquisition, if it has one.
            carried: The acquisitions its staged folder carries when it names none (:meth:`_carried`).

        Returns:
            The ladder.
        """
        before: tuple[Stage, ...]
        if carried:
            # Asked when the first was, searched and grabbed when the last was; downloaded, as staged.
            before = (
                Stage(LadderRung.REQUESTED, StageState.DONE, at=min(one.enqueued_at for one in carried)),
                *_choice_stages(
                    _dated(LadderRung.SEARCHED, _latest(one.last_search_at for one in carried)),
                    _dated(LadderRung.GRABBED, _latest(one.grabbed_at for one in carried)),
                    carried,
                ),
                _dated(LadderRung.DOWNLOADING, _latest(one.grabbed_at for one in carried)),
            )
        elif tunnel.wanted_id is None:
            before = tuple(Stage(token, StageState.SKIPPED) for token in _BEFORE_ARRIVAL)
        else:
            grabbed_at = tunnel.chosen_at
            if grabbed_at is None and acquisition is not None:
                grabbed_at = acquisition.grabbed_at
            before = (
                Stage(LadderRung.REQUESTED, StageState.DONE, at=acquisition.enqueued_at if acquisition else None),
                *_choice_stages(
                    _dated(LadderRung.SEARCHED, acquisition.last_search_at if acquisition else None),
                    _dated(LadderRung.GRABBED, grabbed_at),
                    () if acquisition is None else (acquisition,),
                ),
                # A tunnel opens on its torrent's completion: the download is behind a grab that is known.
                _dated(LadderRung.DOWNLOADING, grabbed_at),
            )
        # The metadata and the posters are the scrape's own writes: fetched once it passed, and held by a filed medium.
        scraped_at = _left(tunnel, _IDENTIFIED)
        scraped = scraped_at is not None or tunnel.filed_path is not None
        fetched = StageState.DONE if scraped else StageState.PENDING
        enriched = _carrying(
            LadderRung.ENRICHED,
            (
                Stage(LadderRung.METADATA, fetched, at=scraped_at),
                Stage(LadderRung.POSTERS, fetched, at=scraped_at),
                _laid(LadderRung.TRAILER, tunnel, _TRAILER),
            ),
        )
        if tunnel.without_trailer and tunnel.rung is not Rung.TRAILERS:
            # THE TRAILER DID NOT COME, and the filing goes on without it: « en attente » on its own line, the rungs
            # above it standing where the filing stands.
            passed = _carrying(LadderRung.ENRICHED, enriched.steps[:-1])
            enriched = replace(passed, steps=(*passed.steps, Stage(LadderRung.TRAILER, StageState.WAITING)))
        steps = (
            _laid(LadderRung.SORTED, tunnel, _TIDYING, done_on=_SORTED),
            enriched,
            _laid(LadderRung.SHELVED, tunnel, _FILED, done_on=_DISPATCHED),
        )
        ladder = (
            *before,
            _arrived(tunnel),
            _laid(LadderRung.IDENTIFIED, tunnel, _IDENTIFYING, done_on=_IDENTIFIED),
            replace(_carrying(LadderRung.SHELVED, steps, self._kept_newer(tunnel)), filing=self._filing_of(tunnel)),
            _laid(LadderRung.VERIFIED, tunnel, _VERIFIED),
        )
        if tunnel.state in ENDED_STATES:
            # An ended journey goes no further: what it never reached will not come (row 866). A closed one keeps
            # the rung it stopped on, the first not reached, where its card stands; the sheet words it not applicable.
            stop = next((at for at, stage in enumerate(ladder) if stage.state not in _PASSED_OR_NEVER), None)
            kept = stop if tunnel.state is TunnelState.CLOSED else None
            return tuple(stage if at == kept else _not_coming(stage) for at, stage in enumerate(ladder))
        # A PAUSED PIPELINE STARTS NO TUNNEL: one stopped at a rung boundary stands on the rung it has not
        # entered, and « copie dans la zone de tri » over it promised a move nothing was making.
        paused = tunnel.state is TunnelState.QUEUED and self._paused is not None and self._paused()
        if paused:
            reason, stands = StageWait.PIPELINE_PAUSED, _MOVING | {StageState.PENDING}
        elif self._waits_on_medium(tunnel):
            # Refused at the lock a sibling's filing holds: the rung it stands on waits for that filing.
            reason, stands = StageWait.MEDIUM_HELD, _MOVING
        else:
            return ladder
        standing = next((index for index, stage in enumerate(ladder) if stage.state in stands), None)
        if standing is None:
            return ladder
        return (*ladder[:standing], _waiting_on(ladder[standing], reason), *ladder[standing + 1 :])

    def _filing_of(self, tunnel: Tunnel) -> FilingProgress | None:
        """Where a tunnel's copy stands, while its dispatch runs.

        Args:
            tunnel: The tunnel.

        Returns:
            It; ``None`` for a tunnel on another rung, stopped, or whose destination is not known yet.
        """
        if self._filings is None or tunnel.state is not TunnelState.RUNNING or tunnel.rung is not Rung.DISPATCH:
            return None
        return self._filings().get(tunnel.id)

    def _waits_on_medium(self, tunnel: Tunnel) -> bool:
        """Whether a tunnel on its way waits for the lock of a media folder another tunnel holds.

        Args:
            tunnel: The tunnel.

        Returns:
            Whether its last execution was refused at a lock still held, or it waits inside its scrape for the
            sheet of the folder it joins; ``False`` for a tunnel blocked or at its end, or with no wait wired.
        """
        if tunnel.waiting and tunnel.rung is Rung.SCRAPE:
            return True
        moving = tunnel.state in MOVING_STATES
        return moving and self._medium_waits is not None and self._medium_waits(tunnel.id)

    def _kept_newer(self, tunnel: Tunnel) -> tuple[FilingUnit, ...]:
        """The episodes a season pack's filing left to a release chosen later (BK4).

        Args:
            tunnel: The tunnel.

        Returns:
            For a pack past its filing, the units of its season in place, from another tunnel with a
            later choice date, when the pack's dispatch left — read from the records in place and
            those a later filing replaced since, so a third filing does not erase them; by season
            then episode, each once; empty otherwise.
        """
        if tunnel.kind is not TunnelKind.SEASON or tunnel.media_key is None or tunnel.chosen_at is None:
            return ()
        dispatched_at = _left(tunnel, _DISPATCHED)
        if dispatched_at is None:
            return ()
        in_place: list[tuple[FiledRelease, int | None]] = [
            (record, None) for record in self._tunnels.filed_of(tunnel.media_key)
        ]
        in_place += [
            (replaced.release, replaced.replaced_at) for replaced in self._tunnels.replaced_of(tunnel.media_key)
        ]
        kept = {
            record.unit
            for record, replaced_at in in_place
            if record.unit.season == tunnel.season
            and record.tunnel_id != tunnel.id
            and record.chosen_at > tunnel.chosen_at
            and record.filed_at <= dispatched_at
            and (replaced_at is None or replaced_at > dispatched_at)
        }
        return tuple(sorted(kept, key=lambda unit: (unit.season or 0, unit.episode or 0)))

    def _acquisition_card(
        self,
        acquisition: Acquisition,
        down: Sequence[TrackerDown] = (),
        download: Download | None = None,
    ) -> Card:
        """Build the card of an acquisition no open tunnel carries.

        An episode a season carries climbs the season's journey and points to it (SR1).

        Args:
            acquisition: The acquisition.
            down: The trackers that do not answer: a search they left inconclusive says so on its card.
            download: Its grabbed torrent as the client holds it (:meth:`_held_download`), read once.

        Returns:
            Its card.
        """
        absorbed_by: TunnelId | None = None
        ladder = self._acquisition_ladder(acquisition, down, download)
        if acquisition.status == _ABSORBED and acquisition.absorbed_by is not None:
            season = self._acquisitions.acquisition(acquisition.absorbed_by)
            season_tunnel = self._journey_of(acquisition.absorbed_by, self._tunnels.on_wanted(acquisition.absorbed_by))
            if season_tunnel is not None:
                absorbed_by = season_tunnel.id
                ladder = self._tunnel_ladder(season_tunnel, season)
            elif season is not None:
                ladder = self._acquisition_ladder(season)
        # What its last search concluded stands until the search asked since reaches it.
        concluded = acquisition.status == _PENDING and not acquisition.search_under_way
        # The releases kept for a person's pick outlive a search that concluded nothing, and so does why.
        kept = acquisition.last_search_refusals is not None and acquisition.last_search_refusals.leaves_a_pick
        refused = concluded and (acquisition.last_search_outcome in REFUSAL_OUTCOMES or kept)
        return Card(
            journey_id=None,
            title=acquisition.title,
            kind=acquisition.kind,
            media_key=acquisition.media_key,
            info_hash=acquisition.grabbed_hash,
            ladder=ladder,
            requesters=acquisition.requesters,
            trigger=acquisition.trigger,
            season=acquisition.season,
            episode=acquisition.episode,
            absorbed_by=absorbed_by,
            release=acquisition.release_name,
            taken_instead=acquisition.taken_instead,
            release_cost=acquisition.release_cost,
            whole_season=acquisition.whole_season,
            wanted_id=acquisition.wanted_id,
            poster=acquisition.poster,
            found_nothing=concluded and acquisition.last_search_outcome in CONCLUDED_OUTCOMES,
            all_filtered=concluded and acquisition.last_search_outcome == ALL_FILTERED,
            next_search_at=None
            if acquisition.search_under_way or acquisition.take_under_way
            else acquisition.next_search_at,
            # A FILM NOT OUT YET (row 813), said while its row still waits on a search.
            release_date=acquisition.release_date if acquisition.status == _PENDING else None,
            release_undated=acquisition.release_undated and acquisition.status == _PENDING,
            release_unread=acquisition.release_unread and acquisition.status == _PENDING,
            replacing=acquisition.replacing,
            subtitles_accepted=acquisition.subtitles_accepted,
            # Said only while the row still waits to be taken: a release grabbed since is the pick met.
            pick_held=None if acquisition.grabbed_hash is not None else held_pick_of(acquisition.last_grab_reason),
            grab_failed=acquisition.grab_failed,
            # THE ROW'S OWN REFUSAL (row 886): only while it waits on a search that read releases and kept none.
            search_refusals=acquisition.last_search_refusals if refused else None,
            searched_at=int(acquisition.last_search_at) if refused and acquisition.last_search_at else None,
            search_queued=acquisition.status == _PENDING and acquisition.search_queued,
            tracker_key_refused=concluded and acquisition.last_search_outcome == KEY_REFUSED_OUTCOME,
            criteria_unreadable=acquisition.criteria_unreadable,
        )

    @staticmethod
    def _journey_of(wanted_id: int, tunnels: Sequence[Tunnel]) -> Tunnel | None:
        """An acquisition's journey: its current tunnel, else its latest (DESIGN § 2.2).

        Args:
            wanted_id: The acquisition's wanted row.
            tunnels: Every tunnel, oldest first.

        Returns:
            The tunnel, or ``None`` when none carried it.
        """
        own = [tunnel for tunnel in tunnels if tunnel.wanted_id == wanted_id]
        current = [tunnel for tunnel in own if tunnel.state in OPEN_STATES]
        chosen = current or own
        return chosen[-1] if chosen else None

    def _acquisition_ladder(
        self, acquisition: Acquisition, down: Sequence[TrackerDown] = (), download: Download | None = None
    ) -> tuple[Stage, ...]:
        """Lay the ladder of an acquisition before a tunnel: the wanted row and the client.

        A search its trackers left inconclusive waits on « cherché » while a tracker that held it does not
        answer, the outage named as its reason, lifted on its own (ruling A): the card stays in « En cours ».

        Args:
            acquisition: The acquisition.
            down: The trackers that do not answer.
            download: Its grabbed torrent, when the caller read it (:meth:`_held_download`); read here otherwise.

        Returns:
            The ladder, « arrivé » and after not reached; « arrivé » waiting for a hand, its reason named, when
            the download is complete and the triage keeps its torrent (the arrival watch never takes it).
        """
        grabbed = acquisition.status in (_GRABBED, _FALLBACK)  # a fallen-back season still holds its pack
        holding = _held_by(acquisition, down)
        if acquisition.status == _SEARCHING:
            searched = Stage(LadderRung.SEARCHED, StageState.NOW)
        elif acquisition.search_under_way:
            searched = Stage(LadderRung.SEARCHED, StageState.WAITING if acquisition.search_queued else StageState.NOW)
        elif holding:
            searched = Stage(
                LadderRung.SEARCHED,
                StageState.WAITING,
                at=acquisition.last_search_at,
                reason=BlockReason.TRACKER_UNREACHABLE,
                resumes=BlockReason.TRACKER_UNREACHABLE.resumes,
                details={_TRACKER: _TRACKERS_JOINED.join(one.tracker for one in holding)},
            )
        elif (
            acquisition.criteria_unreadable
            or grabbed
            or was_searched(acquisition.last_search_at, acquisition.last_search_outcome)
        ):
            # EVERY TRACKER REFUSED ITS IDENTIFIER, OR ITS CRITERIA CANNOT BE READ: nothing searches it.
            refused = acquisition.criteria_unreadable or (
                not grabbed and acquisition.last_search_outcome == KEY_REFUSED_OUTCOME
            )
            state = StageState.WAITING if refused else StageState.DONE
            searched = Stage(LadderRung.SEARCHED, state, at=acquisition.last_search_at)
        else:
            searched = Stage(LadderRung.SEARCHED, StageState.PENDING)
        downloading = Stage(LadderRung.DOWNLOADING, StageState.PENDING)
        arrived = Stage(LadderRung.ARRIVED, StageState.PENDING)
        if grabbed and acquisition.grabbed_hash is not None:
            if download is None:
                download = self._downloads.download(acquisition.grabbed_hash)
            if download is not None:
                complete = download.progress >= 1.0 and not download.removed
                # Said only while it stands still: a record left for a download that finished or moved again is
                # never served (row 954).
                held = acquisition.replacement_withheld
                if held is not None and not held.stands_at(download.progress):
                    held = None
                downloading = Stage(
                    LadderRung.DOWNLOADING,
                    StageState.DONE
                    if complete
                    else StageState.WAITING
                    if download.standing in _HALTED
                    else StageState.NOW,
                    at=download.completed_at if complete else None,
                    replacement_withheld=None if download.removed else held,
                    download=None if complete else download,
                )
                waits_on = download.left_alone
                if waits_on is not None:
                    # No tunnel will open on it until a hand lifts the mark in the client.
                    arrived = Stage(
                        LadderRung.ARRIVED,
                        StageState.WAITING,
                        reason=waits_on,
                        resumes=Resumes.HAND,
                        blocked_since=download.completed_at,
                    )
        return (
            Stage(LadderRung.REQUESTED, StageState.DONE, at=acquisition.enqueued_at),
            *_choice_stages(
                searched,
                Stage(LadderRung.GRABBED, StageState.DONE, at=acquisition.grabbed_at)
                if grabbed
                else Stage(LadderRung.GRABBED, StageState.PENDING),
                (acquisition,),
            ),
            downloading,
            arrived,
            Stage(LadderRung.IDENTIFIED, StageState.PENDING),
            _pending_shelf(),
            Stage(LadderRung.VERIFIED, StageState.PENDING),
        )


#: What a person does of a block that waits on their judgement: the operations of the acts its card offers.
_SETTLED_BY: Final[Mapping[BlockReason, frozenset[str]]] = {
    BlockReason.IDENTITY_PENDING: frozenset({"resolveDecision"}),
    BlockReason.PLEX_MATCH: frozenset({"resolvePlexMatch", "requeueJourney"}),
    BlockReason.STEP_ERROR: frozenset({"requeueJourney", "abandonJourney"}),
}

#: The same for a block that names no reason.
_SETTLED_BY_ANY: Final = frozenset[str]().union(*_SETTLED_BY.values())

#: What a person does of a request whose every release was refused, where it is not to change its profile: pick one of
#: the releases kept, or raise the cost limit.
_SETTLED_BY_ANSWER: Final[Mapping[str, frozenset[str]]] = {
    "pick": frozenset({"grabForFollow"}),
    "over_size": frozenset({"updateConfigurationFile"}),
    "not_freeleech": frozenset({"updateConfigurationFile"}),
    "several": frozenset({"setAcquisitionProfile", "updateConfigurationFile"}),
}


def _settled_by(card: Card, reason: BlockReason | StageWait | None) -> frozenset[str]:
    """What a person does of a stopped card: the operations of the acts « À traiter » offers on it.

    Args:
        card: The card.
        reason: Why its rung is blocked.

    Returns:
        The operations; a match of the right identifier under another title is confirmed, and nothing else.
    """
    if card.plex_match is not None and card.plex_match.title_suspect:
        return frozenset({"resolvePlexMatch"})
    return _SETTLED_BY.get(reason, _SETTLED_BY_ANY) if isinstance(reason, BlockReason) else _SETTLED_BY_ANY


def _numbered(card: Card) -> str:
    """A card's title with its season and episode.

    Args:
        card: The card.

    Returns:
        « Title S02E03 », or the title alone for a film.
    """
    numbers = "" if card.season is None else f" S{card.season:02d}"
    numbers += "" if card.season is None or card.episode is None else f"E{card.episode:02d}"
    return f"{card.title}{numbers}"


def _refused_item(card: Card, owner: AccountId) -> WaitingItem | None:
    """What a request whose last search refused every release announces.

    Asked by hand, it is told at once. Asked by a follow, only once it waited :data:`_REFUSED_AFTER_S`: on the day an
    episode airs no release is in French yet, which is no news.

    Args:
        card: A card no journey carries.
        owner: The account a card with no requester belongs to.

    Returns:
        The item; ``None`` when nothing was refused, or by nothing a person can change.
    """
    refusals, asked_at = card.search_refusals, card.ladder[0].at
    demand = refusals.demand if card.all_filtered and refusals is not None else None
    if demand is None or card.wanted_id is None or card.searched_at is None:
        return None
    if card.trigger != "manual" and (asked_at is None or card.searched_at - asked_at < _REFUSED_AFTER_S):
        return None
    return WaitingItem(
        key=f"refused:{card.wanted_id}",
        title=_numbered(card),
        journey_id=None,
        since=card.searched_at,
        # Who paused its own ask waits for no release: it is not told of the refusal.
        askers=frozenset(one.account_id for one in card.requesters if not one.paused)
        if card.requesters
        else frozenset({owner}),
        settled_by=_SETTLED_BY_ANSWER.get(demand, frozenset({"setAcquisitionProfile"})),
        refused=demand,
    )
