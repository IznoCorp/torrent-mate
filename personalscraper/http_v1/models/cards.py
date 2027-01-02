"""The card bodies: a ``QueueCard`` and its ladder (``JourneyStage``), from the one card read-model.

Written from the contract's ``QueueCard``, ``JourneyStage``, ``LiftedBlock``, ``Closure``, ``PlexMatch``,
``Requester`` and ``AccountRef``, for every answer that carries cards (``readStaging`` first). The read
model holds facts the contract shapes; three places say more than the read model holds, and the
mapping is deliberate:

* ``acquisitionId`` is the card's wanted row, ``null`` for a direct add, a folder dropped by hand,
  and a staged folder no tunnel links to its torrent yet (the folders carry no wanted row, row 100);
* ``kind`` is required, ``movie``, ``show`` or ``null``: a film is a ``movie``; an episode, a season
  and a folder of a show's directory a ``show``; a card whose kind nothing says (a folder of the
  ingest's or of the « other » directory, no acquisition behind it) ``null`` (row 106);
* ``mediaId`` is the staged medium's staging id, the key the staging verbs are addressed by;
  ``null`` where no staging folder backs the card (row 106);
* ``poster`` is the medium's library folder's, else its follow's; ``null`` and ``withoutPoster`` true where none is
  known (a direct add, a folder dropped by hand, a follow whose provider gave none).

A block's details are named as the engine writes them (``tracker``, ``threshold``, ``provider``,
``size_bytes``, or ``size_gb`` for a filing) and served under the contract's names.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, Annotated, Any, Final, Literal, get_args

from pydantic import ValidationError, WithJsonSchema

from personalscraper.app.acquisition.follows import RefusedSearch
from personalscraper.app.acquisition.model import AcquisitionKey
from personalscraper.app.errors import AppBadRequest
from personalscraper.app.tunnels.model import BlockDetails, FilingUnit, LiftedBlock, TracksRead, TunnelKind
from personalscraper.app.tunnels.plex_wait import PlexCheck
from personalscraper.app.tunnels.read_model import (
    Card,
    CardRequester,
    Closure,
    Download,
    FolderJourney,
    PlexMatch,
    Stage,
    WholeSeason,
    was_stopped,
)
from personalscraper.app.tunnels.real_audio import search_asked
from personalscraper.http_v1.contract import ContractModel
from personalscraper.http_v1.models.acquisition import GrabFailure, HeldPick, SearchRefusalsModel
from personalscraper.http_v1.models.acquisition_reads import ProviderIdsOrNull, ids_of
from personalscraper.http_v1.models.filing import FilingProgressModel
from personalscraper.http_v1.models.media import ProviderIdValue
from personalscraper.http_v1.models.ratio_measures import RatioCostModel
from personalscraper.http_v1.models.reason import StepReason
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire._stall_watch import ReplacementWithheld

log = get_logger("http_v1.models.cards")

#: The contract's ``BlockReason``: the engine's eleven, ``queued`` (a rung waiting behind a bound),
#: ``medium_held`` (a rung waiting for the media folder a sibling tunnel files, ``StageWait``),
#: ``pipeline_paused`` (a journey the pipeline's pause holds in the queue), and the
#: triage's ``kept_for_seeding`` and ``not_own`` (« arrivé » of a complete download the arrival watch will
#: never take, ``StageWait``).
_BlockReason = Literal[
    "ratio_below_threshold",
    "insufficient_space",
    "content_missing",
    "library_full",
    "tracker_unreachable",
    "provider_unreachable",
    "plex_unreachable",
    "client_unreachable",
    "identity_pending",
    "plex_match",
    "step_error",
    "queued",
    "medium_held",
    "pipeline_paused",
    "kept_for_seeding",
    "not_own",
    "already_taken",
    "superseded",
]

#: ``JourneyStage.diskState``, with the ``null`` the contract lists among its members.
_DiskState = Annotated[
    Literal["absent", "unreadable", "read_only"] | None,
    WithJsonSchema({"type": ["string", "null"], "enum": ["absent", "unreadable", "read_only", None]}),
]

#: The contract's ``JourneyStage.clientRefusal``: how the torrent client that answers refuses the engine.
_ClientRefusal = Annotated[
    Literal["login", "banned"] | None,
    WithJsonSchema({"type": ["string", "null"], "enum": ["login", "banned", None]}),
]

#: ``JourneyStage.resumes``, with the ``null`` the contract lists among its members.
_Resumes = Annotated[
    Literal["auto", "hand"] | None,
    WithJsonSchema({"type": ["string", "null"], "enum": ["auto", "hand", None]}),
]

#: ``QueueCard.kind``, with the ``null`` the contract lists among its members: a kind nothing says.
_Kind = Annotated[
    Literal["movie", "show"] | None,
    WithJsonSchema({"type": ["string", "null"], "enum": ["movie", "show", None]}),
]

#: ``QueueCard.trigger``, with the ``null`` the contract lists among its members.
_Trigger = Annotated[
    Literal["manual", "automatic"] | None,
    WithJsonSchema({"type": ["string", "null"], "enum": ["manual", "automatic", None]}),
]

#: The contract's ``QueueCard.failedStep``: the engine's steps a tunnel error stops on.
_FailedStep = Literal["ingest", "sort", "clean", "scrape", "cleanup", "enforce", "verify", "trailers", "dispatch"]

#: The rungs ``failedStep`` names: a step error at the Plex check (``plex``, no pipeline step) is told
#: by the ladder's blocked rung alone.
_FAILED_STEPS: Final[frozenset[str]] = frozenset(get_args(_FailedStep))

#: The engine's block details → the contract's ``JourneyStage`` names.
_DETAIL_NAMES = {
    "tracker": "tracker",
    "threshold": "minimum_ratio",
    "ratio": "ratio",
    "provider": "provider",
    "size_bytes": "size",
    "disk_state": "disk_state",
    "client_refusal": "client_refusal",
    "size_gb": "size",
}

#: The size a filing with no room wrote, in the binary gigabytes the engine measures a folder in.
_SIZE_IN_GIB: Final = "size_gb"
_BYTES_PER_GIB: Final = 1024**3

#: The details served as numbers.
_NUMERIC_DETAILS: Final = frozenset({"minimum_ratio", "ratio", "size"})


class SearchAskedModel(ContractModel):
    """The contract's ``SearchAsked``: what the search a person's « look for another » asked was answered.

    Attributes:
        run_uid: The search's run, ``None`` when it was refused.
        refused: The refusal's code, ``None`` when it was asked.
    """

    run_uid: str | None
    refused: str | None


class LiftedBlockModel(ContractModel):
    """The contract's ``LiftedBlock``: a block the engine lifted.

    Attributes:
        reason: Why it was blocked.
        since: When it was blocked, epoch seconds.
        resumed_at: When it was resumed, epoch seconds.
        stopped: Whether it was stopped on purpose: nothing had failed. Left out of any other block.
        disk_state: For ``content_missing``, what was wrong with the disk waited on. Left out of any other block.
        search: What the search its answer asked was answered. Left out of a block whose answer asked none.
    """

    reason: _BlockReason
    since: float
    resumed_at: float
    stopped: bool | None = None
    disk_state: Literal["absent", "unreadable", "read_only"] | None = None
    search: SearchAskedModel | None = None

    @classmethod
    def from_block(cls, block: LiftedBlock) -> LiftedBlockModel:
        """Map one lifted block.

        Args:
            block: The read model's block.

        Returns:
            The body.
        """
        served = cls(reason=block.reason.value, since=block.blocked_at, resumed_at=block.resumed_at)
        # Set only when it was: a field never set is left out of the answer, as the cards' other optional facts are.
        told: dict[str, object] = {"stopped": True} if was_stopped(block.details) else {}
        if (disk_state := _details(block.details).get("disk_state")) is not None:
            told["disk_state"] = disk_state
        if (asked := search_asked(block.details)) is not None:
            told["search"] = SearchAskedModel(run_uid=asked.run_uid, refused=asked.refused)
        return served.model_copy(update=told)


#: The contract's ``ReplacementWithheld.reason``: the codes of a pass that holds the replacement of a dead download
#: back (``WithheldBecause``), save ``client_unavailable``, which reads no download and records none (row 954).
_WithheldReason = Literal[
    "all_broken",
    "all_stalled",
    "marks_unreadable",
    "download_root_absent",
    "download_root_unknown",
    "download_root_unmounted",
    "free_space_unreadable",
    "disk_full",
    "client_disconnected",
    "connection_unreadable",
    "connection_unknown",
    "client_idle",
    "transfer_unreadable",
    "pass_gap",
    "connection_recent",
    "size_unknown",
    "download_path_unknown",
    "no_other_release",
    "search_unanswered",
    "seeding_owed",
    "rules_unknown",
]


class ReplacementWithheldModel(ContractModel):
    """The contract's ``ReplacementWithheld``: a dead download whose replacement the reswitch holds back (row 954).

    Attributes:
        reason: The cause the last pass read.
        since: When the unbroken run of passes that held this download back began, epoch seconds.
        read_at: When the last of them read that cause, epoch seconds.
    """

    reason: _WithheldReason
    since: float
    read_at: float

    @classmethod
    def from_record(cls, record: ReplacementWithheld | None) -> ReplacementWithheldModel | None:
        """Map the store's record; one whose cause the contract does not name is left unsaid, logged.

        Args:
            record: The record, or ``None`` when no pass holds the download back.

        Returns:
            The body, or ``None``.
        """
        if record is None:
            return None
        if record.reason not in get_args(_WithheldReason):
            log.error("http_v1.cards.withheld_reason_unspellable", reason=record.reason)
            return None
        return cls.model_validate({"reason": record.reason, "since": record.since, "readAt": record.read_at})


class DownloadStandingModel(ContractModel):
    """The contract's ``DownloadStanding``: where a download under way stands in the torrent client.

    Attributes:
        state: How it stands; ``removed`` once two answers of the client in a row lacked it.
        progress: The share downloaded, ``0`` to ``1``.
        since: Since when it stands still, is broken or was removed; ``None`` when no reading dated it.
        known_at: While the client does not answer, when it last said this state; ``None`` while it answers.
    """

    state: Literal["running", "paused", "queued", "still", "broken", "removed"]
    progress: float
    since: float | None = None
    known_at: float | None = None

    @classmethod
    def of(cls, download: Download) -> DownloadStandingModel:
        """Map a download.

        Args:
            download: The read model's download.

        Returns:
            The body.
        """
        return cls(
            state=download.standing.value,
            progress=download.progress,
            since=download.since,
            known_at=download.known_at,
        )


class JourneyStageModel(ContractModel):
    """The contract's ``JourneyStage``: one rung of a ladder, or one step a rung carries.

    Attributes:
        rung: Which rung.
        state: How it stands.
        at: When it was passed, or since when it runs; ``None`` when unknown or not reached.
        reason: Why it is blocked, while it is.
        tracker: For a ratio block, the tracker under its own threshold; ``None`` since the ingest defers
            under the global floor alone (rows 826, 832).
        minimum_ratio: For a ratio block, the floor the torrent's ratio was compared with.
        ratio: For a ratio block, the torrent's ratio as the deferral read it (row 849).
        provider: For ``provider_unreachable``, the provider that does not answer.
        size: For ``library_full``, the bytes the medium needs.
        disk: For ``content_missing``, the disk waited on, by its name; several are separated by a comma. For
            ``library_full``, the one disk that must have the room, where a copy in place keeps its own.
        disk_state: For ``content_missing``, what is wrong with it.
        client_refusal: For ``client_unreachable``, how a client that answers refuses the engine: its sign-in, or
            its address, banned for a while; ``None`` when it does not answer.
        resumes: Who lifts the block; ``None`` on a rung not stopped.
        blocked_since: When it stopped.
        blocks: The blocks the engine lifted on it, oldest first.
        kept_newer: On « rangé », the episodes a pack's filing left to a later choice (``S03E07``).
        unanswered_trackers: On « searched », or on « grabbed » once its release is taken, the trackers that did
            not answer the search that chose it.
        steps: The steps it carries, in order.
        replacement_withheld: On « downloading » while it runs: why the replacement of this dead download is held
            back, and since when (row 954); ``None`` otherwise.
        filing: On « rangé » while its dispatch runs: where the copy stands; ``None`` otherwise.
        download: On « downloading » while it is not done: where the download stands; ``None`` otherwise.
    """

    rung: Literal[
        "requested",
        "searched",
        "grabbed",
        "downloading",
        "arrived",
        "identified",
        "shelved",
        "verified",
        "sorted",
        "enriched",
        "metadata",
        "posters",
        "trailer",
    ]
    state: Literal["done", "now", "waiting", "blocked", "aside", "skipped", "pending"]
    at: float | None = None
    reason: _BlockReason | None = None
    tracker: str | None = None
    minimum_ratio: float | None = None
    ratio: float | None = None
    provider: str | None = None
    size: float | None = None
    disk: str | None = None
    disk_state: _DiskState = None
    client_refusal: _ClientRefusal = None
    resumes: _Resumes = None
    blocked_since: float | None = None
    blocks: list[LiftedBlockModel] | None = None
    kept_newer: list[str] | None = None
    unanswered_trackers: list[str] | None = None
    steps: list[JourneyStageModel] | None = None
    replacement_withheld: ReplacementWithheldModel | None = None
    filing: FilingProgressModel | None = None
    download: DownloadStandingModel | None = None

    @classmethod
    def from_stage(cls, stage: Stage) -> JourneyStageModel:
        """Map one rung, and the steps it carries.

        Args:
            stage: The read model's rung.

        Returns:
            The body; only what the rung holds is set.
        """
        values: dict[str, Any] = {"rung": stage.rung.value, "state": stage.state.value, "at": stage.at}
        if stage.reason is not None:
            values["reason"] = stage.reason.value
            values["blocked_since"] = stage.blocked_since
        if stage.resumes is not None:
            values["resumes"] = stage.resumes.value
        values.update(_details(stage.details))
        if stage.blocks:
            values["blocks"] = [LiftedBlockModel.from_block(block) for block in stage.blocks]
        if stage.kept_newer:
            values["kept_newer"] = [_episode_label(unit) for unit in stage.kept_newer]
        if stage.unanswered_trackers:
            values["unanswered_trackers"] = list(stage.unanswered_trackers)
        if stage.steps:
            values["steps"] = [cls.from_stage(step) for step in stage.steps]
        if stage.replacement_withheld is not None:
            values["replacement_withheld"] = ReplacementWithheldModel.from_record(stage.replacement_withheld)
        if stage.filing is not None:
            values["filing"] = FilingProgressModel.of(stage.filing)
        if stage.download is not None:
            values["download"] = DownloadStandingModel.of(stage.download)
        return cls(**values)


class ClosureModel(ContractModel):
    """The contract's ``Closure``: a tunnel closed without filing.

    Attributes:
        reason: Why; ``kept_for_seeding`` and ``not_own`` are the triage's: the torrent is kept for seeding
            only, or no longer this instance's, and will not be filed.
        at: When, epoch seconds.
        winner: For ``superseded``, the release line in place.
        folder_gone: For ``files_absent``, the medium's staging folder left the disk (not the torrent's
            content from the client's); served only when true.
        library_folder: That folder was the library's, where the medium was filed; served only when true.
        seen_by: Who marked it seen, for everybody; left out while it is still to read, and for a reader who may not
            see others, unless it is itself.
        seen_at: When, epoch seconds; left out while it is still to read.
    """

    reason: Literal["torrent_removed", "files_absent", "superseded", "kept_for_seeding", "not_own"]
    at: float
    winner: str | None
    folder_gone: bool | None = None
    library_folder: bool | None = None
    seen_by: CardAccountModel | None = None
    seen_at: float | None = None

    @classmethod
    def from_closure(cls, closure: Closure) -> ClosureModel:
        """Map one closure.

        Args:
            closure: The read model's closure.

        Returns:
            The body.
        """
        extra: dict[str, Any] = {"folder_gone": True} if closure.folder_gone else {}
        if closure.library_folder:
            extra["library_folder"] = True
        if closure.seen is not None:
            if closure.seen.account_id is not None:
                by = CardAccountModel(id=closure.seen.account_id, name=closure.seen.name)
                extra["seen_by"] = by.model_copy(update={"removed": True}) if closure.seen.removed else by
            extra["seen_at"] = closure.seen.at
        return cls(reason=closure.reason.value, at=closure.at, winner=closure.winner, **extra)


class PlexMatchModel(ContractModel):
    """The contract's ``PlexMatch``: the medium Plex matched a filed folder to.

    Attributes:
        title: Its title; the title held when nothing was found or recognised.
        ids: Its provider identity, ``None`` when the match names no key the providers know.
        found: ``False`` when Plex showed no item for the filed folder; left out otherwise.
        no_section: ``True`` beside it when no section of Plex covers that folder; left out otherwise.
        title_suspect: ``True`` when Plex holds the identifier held under another title: the match is
            the right one, to confirm, and no correction would change it; left out otherwise.
        recognised: ``False`` when Plex lists the item and matched it to nothing; left out otherwise.
        year: The year Plex displays for the match; left out when unknown.
        held_year: The year of the medium held; left out when unknown.
        held_ids: The medium held, at the provider compared: what tells two of one title and year apart. Left out
            beside a match that is not another medium.
    """

    title: str
    ids: ProviderIdsOrNull = None
    found: bool = True
    title_suspect: bool = False
    recognised: bool = True
    no_section: bool = False
    year: int | None = None
    held_year: int | None = None
    held_ids: ProviderIdsOrNull = None

    @classmethod
    def from_match(cls, match: PlexMatch) -> PlexMatchModel:
        """Map one match.

        Args:
            match: The read model's match.

        Returns:
            The body.
        """
        if match.no_section:
            return cls(title=match.title, ids=None, found=False, no_section=True)
        if not match.found:
            return cls(title=match.title, ids=None, found=False)
        if not match.recognised:
            return cls(title=match.title, ids=None, recognised=False)
        if match.title_suspect:
            return cls(title=match.title, ids=_ids_of_key(match.media_key), title_suspect=True)
        known: dict[str, Any] = {
            "year": match.year,
            "held_year": match.held_year,
            "held_ids": _ids_of_key(match.held_key),
        }
        said = {name: value for name, value in known.items() if value is not None}
        return cls(title=match.title, ids=_ids_of_key(match.media_key), **said)


class PlexCheckModel(ContractModel):
    """The contract's ``PlexCheck``: the Plex check under way of a filed medium.

    Attributes:
        since: When it began, or was asked for while it waits its turn, epoch seconds.
        until: When its answer comes at the latest, epoch seconds; left out while it waits its turn.
    """

    since: float
    until: float | None = None

    @classmethod
    def from_check(cls, check: PlexCheck) -> PlexCheckModel:
        """Map one check.

        Args:
            check: The read model's check.

        Returns:
            The body.
        """
        return cls(since=check.since) if check.until is None else cls(since=check.since, until=check.until)


class RequesterModel(ContractModel):
    """The contract's ``Requester``: who asked for a card's medium, and where.

    Attributes:
        name: The account's display name; the one it had, once deleted.
        via: Where it asked.
    """

    name: str
    via: Literal["follow", "followRemoved", "qbittorrent", "request", "requestRemoved"]


class CardAccountModel(ContractModel):
    """The contract's ``CardAccount``: an account a card's ``requesters`` names, with where it asked.

    Each requester carries its OWN ``via``: a series one account requested and another follows says
    both, where the card's single ``requester`` can only name the first asker's (row 586).

    Attributes:
        id: The account's key.
        name: Its display name; the one it had, once deleted.
        removed: True for a deleted account; left out for any other.
        via: Where this account asked; always set by the server, optional on the wire so an older answer still reads.
    """

    id: str
    name: str
    removed: bool | None = None
    via: Literal["follow", "followRemoved", "qbittorrent", "request", "requestRemoved"] | None = None

    @classmethod
    def from_requester(cls, requester: CardRequester) -> CardAccountModel:
        """Map one requester.

        Args:
            requester: The read model's requester.

        Returns:
            The body.
        """
        named = cls(id=requester.account_id, name=requester.name, via=requester.via.value)
        return named.model_copy(update={"removed": True}) if requester.removed else named


class TracksReadModel(ContractModel):
    """The contract's ``TracksRead``: what a release's files really hold, where that has something to say.

    Attributes:
        audio: ``present``, ``absent`` (certainly: every audio track names a language, none is the one asked) or
            ``unknown`` (a track names none, or no file could be read).
        accepted: The audio its request accepts.
        found: The languages held by the files that verdict is about.
        episodes: Those files' episodes; empty for a film.
        announced_resolution: The resolution the release's name says, when its files' is lower; left out else.
        real_resolution: Theirs; left out with it.
    """

    audio: Literal["present", "absent", "unknown"]
    accepted: list[str]
    found: list[str]
    episodes: list[str]
    announced_resolution: str | None = None
    real_resolution: str | None = None

    @classmethod
    def worth_saying(cls, read: TracksRead | None) -> TracksReadModel | None:
        """Map what a journey keeps of its files, where a card has something to say of it.

        Args:
            read: It; ``None`` while they were not read.

        Returns:
            The body; ``None`` for files that are what was asked and announced.
        """
        if read is None or not read.worth_saying:
            return None
        values: dict[str, Any] = {
            "audio": read.audio.value,
            "accepted": list(read.accepted),
            "found": list(read.found),
            "episodes": list(read.episodes),
        }
        if read.announced_resolution is not None:
            values |= {"announced_resolution": read.announced_resolution, "real_resolution": read.real_resolution}
        return cls(**values)


class WholeSeasonModel(ContractModel):
    """The contract's ``WholeSeason``: why the engine asked a season whole.

    Attributes:
        episodes: The episodes nothing gave alone.
        aired: How many episodes the season has.
        held: How many of them the library held when it was asked.
        size_bytes: The pack's size; left out before one is found, or when its tracker stated none.
    """

    episodes: list[int]
    aired: int
    held: int
    size_bytes: int | None = None

    @classmethod
    def from_season(cls, whole: WholeSeason) -> WholeSeasonModel:
        """Map one season asked whole.

        Args:
            whole: Why it was, and its pack's size.

        Returns:
            The body; the size is left out, never null, when none is known.
        """
        size = {} if whole.size_bytes is None else {"size_bytes": whole.size_bytes}
        why = whole.reason
        return cls(episodes=list(why.episodes), aired=why.aired, held=why.held, **size)


class FolderJourneyModel(ContractModel):
    """The contract's ``FolderJourney``: one journey at rest on a staged folder.

    Attributes:
        journey_id: The tunnel's opaque id.
        season: Its season; ``None`` for a film, or one not known.
        episode: Its episode; ``None`` for a whole season or a film.
    """

    journey_id: str
    season: int | None
    episode: int | None

    @classmethod
    def from_journey(cls, journey: FolderJourney) -> FolderJourneyModel:
        """Map one journey.

        Args:
            journey: The read model's.

        Returns:
            The body.
        """
        return cls(journey_id=journey.journey_id, season=journey.season, episode=journey.episode)


class QueueCardModel(ContractModel):
    """The contract's ``QueueCard``: one acquisition's card, on its ladder.

    Attributes:
        journey_id: The tunnel's opaque id; ``None`` before a tunnel carries it.
        acquisition_id: The wanted row's opaque id; ``None`` where the card names none.
        media_id: The staged medium's staging id; ``None`` where no staging folder backs the card.
        removal_media_id: The staged medium its removal names, its own files alone, where the folder is a later
            journey's; left out on any other card.
        title: The medium's title, else the release's name.
        secondary_line: Never served: the contract carries the maquette's pre-formatted line verbatim
            (D-L08-5), and a server sends facts.
        kind: ``movie`` or ``show``; ``None`` when nothing says it.
        without_poster: True when no poster is known; left out when one is.
        ids: The medium's provider identity, ``None`` before it is identified.
        poster: The poster's address; ``None`` when none is known.
        requester: The first who asked, and where, when anyone did.
        ladder: The eight rungs.
        failed_step: The pipeline step whose error stopped it; left out for a step error at the Plex check.
        failed_reason: Why that step refused, in its own words, when it said so (a skipped dispatch's identity
            veto names its cause); left out when the step said nothing, the card then names the step alone.
        lacks: What its scrape could not put in place, or put for want of better; left out when nothing lacks.
        typed_year: The year a person typed for its film, while it can still be corrected; left out otherwise.
        tracks_read: What its files really hold, once its verification read them, where it differs from what was asked
            or announced; left out otherwise.
        plex_match: Plex's match, while it waits for the operator.
        plex_check: Its Plex check under way: since when, and until when at the latest; left out otherwise.
        dropped_by_hand: The folder was put in the staging by hand.
        requesters: Who asked for it.
        season: Its season, if any.
        episode: Its episode, if any.
        absorbed_by: The season's journey that carries it, if any.
        trigger: Who launched the acquisition, when known.
        release: The release it follows, once one is taken.
        asked_for: What its request asked for, when its medium was identified as another: the title, the ids and the
            poster are the medium identified's; left out else.
        asked_for_ids: The film ``asked_for`` names, once the other one is filed; left out else.
        taken_instead: What that release names when it is another film than the one asked for; left out else.
        release_cost: What taking it cost in ratio, fixed at the grab; left out when no grab recorded it.
        whole_season: Why the engine asked its season whole; left out otherwise.
        closure: The tunnel's closure, until the reader saw it.
        found_nothing: Its last search concluded and nothing is being grabbed (no release is there yet, or the
            profile rejects every one there is); left out otherwise.
        all_filtered: Releases exist and none passes the quality profile (with ``found_nothing``); left out otherwise.
        release_date: Its film's release date while it is ahead and the request waits on a search (row 813): no
            search runs before it; left out otherwise.
        release_undated: Its film is announced with no date; left out otherwise.
        release_unread: With it: the provider was not asked for the date yet; left out otherwise.
        next_search_at: The search pass that finds it due again, epoch seconds; left out when
            the row is not waiting on one.
        replacing: Its acquisition replaces the copy the library holds, from the ask until the replacement ends
            (row 1012); left out otherwise.
        subtitles_accepted: Its acquisition also takes a release subtitled in French; left out otherwise.
        pick_held: Why the release a person picked for it was not taken, while its row is held for that pick;
            left out for a row no pick holds.
        grab_failed: Why it still waits after a grab; left out when no grab left a reason, or once searched since.
        search_refusals: What this row's own last search found and which demand refused it, while the row waits
            on a search that kept none (row 886); left out otherwise.
        search_queued: The pass asked for its follow waits in the supervisor's queue; left out otherwise.
        tracker_key_refused: Every tracker refused its last search for the identifier given; left out otherwise.
        criteria_unreadable: Its stored criteria cannot be read, so nothing searches it; left out otherwise.
        folder_holds: Every episode or video of its staged folder, when the folder holds more than this card's
            release; left out otherwise.
        folder_journeys: Every journey at rest on its staged folder as it is, itself among them; left out for one alone.
        remarks: What its scrape, though it passed, left for a person; left out when it left nothing.
    """

    journey_id: str | None
    acquisition_id: str | None
    media_id: str | None
    removal_media_id: str | None = None
    title: str
    secondary_line: str | None = None
    kind: _Kind
    without_poster: bool | None = None
    ids: ProviderIdsOrNull
    poster: str | None
    requester: RequesterModel | None = None
    ladder: list[JourneyStageModel] | None = None
    failed_step: _FailedStep | None = None
    failed_reason: StepReason | None = None
    lacks: list[StepReason] | None = None
    typed_year: int | None = None
    tracks_read: TracksReadModel | None = None
    plex_match: PlexMatchModel | None = None
    plex_check: PlexCheckModel | None = None
    dropped_by_hand: bool | None = None
    requesters: list[CardAccountModel] | None = None
    season: int | None = None
    episode: int | None = None
    absorbed_by: str | None = None
    trigger: _Trigger = None
    release: str | None = None
    asked_for: str | None = None
    asked_for_ids: dict[str, ProviderIdValue] | None = None
    taken_instead: str | None = None
    release_cost: RatioCostModel | None = None
    whole_season: WholeSeasonModel | None = None
    closure: ClosureModel | None = None
    found_nothing: bool | None = None
    release_date: str | None = None
    release_undated: bool | None = None
    release_unread: bool | None = None
    all_filtered: bool | None = None
    next_search_at: float | None = None
    replacing: bool | None = None
    subtitles_accepted: bool | None = None
    pick_held: HeldPick | None = None
    grab_failed: GrabFailure | None = None
    search_refusals: SearchRefusalsModel | None = None
    search_queued: bool | None = None
    tracker_key_refused: bool | None = None
    criteria_unreadable: bool | None = None
    folder_holds: list[str] | None = None
    folder_journeys: list[FolderJourneyModel] | None = None
    remarks: list[StepReason] | None = None

    @classmethod
    def from_card(cls, card: Card) -> QueueCardModel:
        """Map one card.

        Args:
            card: The read model's card.

        Returns:
            The body; an optional field the card does not hold is left out.
        """
        values: dict[str, Any] = {
            "journey_id": card.journey_id,
            "acquisition_id": None if card.wanted_id is None else str(card.wanted_id),
            "media_id": card.media_id,
            "title": card.title,
            "kind": _kind_of(card),
            "ids": _ids_of_key(card.media_key),
            "poster": card.poster,
            "ladder": [JourneyStageModel.from_stage(stage) for stage in card.ladder],
            "dropped_by_hand": card.dropped_by_hand,
            "requesters": [CardAccountModel.from_requester(one) for one in card.requesters],
            "season": card.season,
            "episode": card.episode,
            "absorbed_by": card.absorbed_by,
            "trigger": card.trigger if card.trigger in ("manual", "automatic") else None,
            "release": card.release,
        }
        if card.poster is None:
            values["without_poster"] = True
        if card.requesters:
            first = card.requesters[0]
            values["requester"] = RequesterModel(name=first.name, via=first.via.value)
        if card.failed_step is not None and card.failed_step.value in _FAILED_STEPS:
            values["failed_step"] = card.failed_step.value
        if card.failed_reason is not None:
            values["failed_reason"] = StepReason(code=card.failed_reason.code, params=card.failed_reason.params)
        if card.typed_year is not None:
            values["typed_year"] = card.typed_year
        if card.plex_match is not None:
            values["plex_match"] = PlexMatchModel.from_match(card.plex_match)
        if card.closure is not None:
            values["closure"] = ClosureModel.from_closure(card.closure)
        if card.release_cost is not None:
            values["release_cost"] = RatioCostModel.from_cost(card.release_cost)
        # Each left out, never null, when the card holds none.
        optional = {
            "removal_media_id": card.removal_media_id,
            "next_search_at": card.next_search_at,
            "pick_held": card.pick_held,
            "grab_failed": card.grab_failed,
            "release_date": card.release_date,
            "asked_for": card.asked_for,
            "asked_for_ids": _ids_of_key(card.asked_for_key),
            "taken_instead": card.taken_instead,
            "folder_holds": list(card.folder_holds) or None,
            "folder_journeys": [FolderJourneyModel.from_journey(one) for one in card.folder_journeys] or None,
            "tracks_read": TracksReadModel.worth_saying(card.tracks_read),
            "whole_season": card.whole_season and WholeSeasonModel.from_season(card.whole_season),
            "lacks": [StepReason(code=one.code, params=one.params) for one in card.lacks] or None,
            "remarks": [StepReason(code=one.code, params=one.params) for one in card.remarks] or None,
            "plex_check": card.plex_check and PlexCheckModel.from_check(card.plex_check),
        }
        values.update({name: value for name, value in optional.items() if value is not None})
        if card.search_refusals is not None:
            values["search_refusals"] = SearchRefusalsModel.from_refusals(
                RefusedSearch(
                    refusals=card.search_refusals,
                    season=card.season,
                    episode=card.episode,
                    searched_at=card.searched_at,
                )
            )
        # Each said only when true: left out, never false.
        said = {
            "found_nothing": card.found_nothing,
            "all_filtered": card.all_filtered,
            "replacing": card.replacing,
            "subtitles_accepted": card.subtitles_accepted,
            "search_queued": card.search_queued,
            "tracker_key_refused": card.tracker_key_refused,
            "criteria_unreadable": card.criteria_unreadable,
            "release_undated": card.release_undated,
            "release_unread": card.release_unread,
        }
        values.update({name: True for name, holds in said.items() if holds})
        return cls(**values)


def spelt(cards: Sequence[Card]) -> list[QueueCardModel]:
    """Map a bucket's cards; one the contract cannot spell is logged and left out, the rest served.

    One card's mapping failing must not make a whole queue or staging a 500: the operator still sees
    every other medium, and the log names the one left out.

    Args:
        cards: The read model's cards.

    Returns:
        Their bodies, in order.
    """
    bodies: list[QueueCardModel] = []
    for card in cards:
        try:
            bodies.append(QueueCardModel.from_card(card))
        except ValidationError as exc:
            log.error(
                "http_v1.cards.card_unspellable",
                journey_id=card.journey_id,
                media_id=card.media_id,
                errors=exc.error_count(),
            )
    return bodies


def _kind_of(card: Card) -> Literal["movie", "show"] | None:
    """Say a card's kind as the contract does.

    Args:
        card: The card.

    Returns:
        ``movie`` for a film; ``show`` for an episode, a season or a show's folder; ``None`` for a
        card whose kind nothing says (row 106).
    """
    if card.kind is TunnelKind.MOVIE:
        return "movie"
    if card.kind is None and not card.series:
        return None
    return "show"


def _details(details: BlockDetails) -> dict[str, Any]:
    """Name a block's details as the contract does; a detail it does not name is left out.

    Args:
        details: What the block names beside its reason.

    Returns:
        The ``JourneyStage`` fields they set.
    """
    named: dict[str, Any] = {}
    for engine, wire in _DETAIL_NAMES.items():
        value = details.get(engine)
        if wire in _NUMERIC_DETAILS:
            if isinstance(value, int | float) and not isinstance(value, bool):
                named[wire] = float(value) * (_BYTES_PER_GIB if engine == _SIZE_IN_GIB else 1)
        elif isinstance(value, str):
            named[wire] = value
    volume = details.get("volume")
    if isinstance(volume, str):
        # A block on a volume waits for its mount: the disk is known by its mount point's name.
        named["disk"] = volume.rsplit("/", 1)[-1]
        named["disk_state"] = "absent"
    elif ("disk_state" in named or "size_gb" in details) and isinstance(details.get("disk"), str):
        named["disk"] = details["disk"]
    return named


def _episode_label(unit: FilingUnit) -> str:
    """Label a filed unit as the journey names it.

    Args:
        unit: The unit.

    Returns:
        ``S03E07`` for an episode; the medium's key for a film.
    """
    if unit.season is None or unit.episode is None:
        return unit.media_key
    return f"S{unit.season:02d}E{unit.episode:02d}"


def _ids_of_key(media_key: str | None) -> dict[str, ProviderIdValue] | None:
    """Spell a medium's ``AcquisitionKey`` wire form as the contract's ``ProviderIds``.

    Args:
        media_key: ``tvdb:81189``, ``tmdb:603``…; ``None`` before the medium is identified.

    Returns:
        Its ids; ``None`` for no key, or one no provider can hold.
    """
    if media_key is None:
        return None
    try:
        return ids_of(AcquisitionKey.parse(media_key).ref())
    except AppBadRequest:
        return None
