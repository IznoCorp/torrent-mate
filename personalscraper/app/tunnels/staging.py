"""``StagedMedia``: the staged medium's verbs (K4b, DESIGN § 2.12).

``continue_`` (the tunnel's resume), ``discard`` (any staged medium into the quarantine,
journaled), ``enqueue`` (the v1 twin of v0's ``POST …/enqueue``, ``web/routes/staging.py:408-536``,
duplicated: v1 never imports ``web/``), ``delete`` (the real deletion, journaled; the staging
clone's read-only ceiling forbids it), ``reclassify`` / ``restore`` (a ``reclassification`` row of
``app.db`` holds where the medium came from), ``destinations`` (the ``staging_dirs`` of a
non-medium file type) and ``copies`` (whether the client still holds the medium's files). Each
row names the medium it moves, and a medium is where its latest move left it: a verb forgets the
moves of the medium in the folder it acts on, never those another medium left behind there.
``reclassify``, ``restore`` and ``enqueue`` take the folder's grab records with it, as the engine's
moves do, so it stays dated by its grab. ``discard`` and ``delete`` close them: a removed release's
records are in no folder, so one of that name staged later never takes its grab date.

A medium is named by its ``mediaId``, v0's ``media_id_for``: it is matched against the ids of the
folders the staging holds now, so no client path ever reaches the disk. A verb that moves or
removes a folder a tunnel carries ends that tunnel first, through
:meth:`TunnelService.abandon` — refused while it runs — so no worker ever finds its folder gone;
``reclassify`` and ``restore`` end none: they are refused while a tunnel on its way carries the folder.
``discard`` and ``delete`` record gone the folder a ``superseded`` tunnel holds, once they removed it
at the name it is held under, or where a reclassification had put it. Which medium that is, the
tunnel itself keeps (``folder_taken_by``).
Every refusal is a domain error of this module; their wire answers are the route phase's (P20).
"""

from __future__ import annotations

import contextlib
import copy
import errno
import json
import os
import re
import shutil
import time
import unicodedata
import uuid
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field, replace
from functools import partial
from pathlib import Path
from typing import Any, Final, Literal, Protocol

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.authorise import requires
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.accounts.rights import Right
from personalscraper.app.decisions.search import ProviderSearchError
from personalscraper.app.errors import AppForbidden, RefusalCode
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor import hold
from personalscraper.app.supervisor.ids import RunUid
from personalscraper.app.supervisor.model import RequestState, RunRequest, RunTrigger, Settlement
from personalscraper.app.supervisor.service import RunAsked
from personalscraper.app.tunnels.blocks import block_for_removal, volume_of
from personalscraper.app.tunnels.decisions import DecisionRecords, DecisionRow
from personalscraper.app.tunnels.events import StagingChanged
from personalscraper.app.tunnels.folder_mark import interrupted_marks
from personalscraper.app.tunnels.model import (
    BlockReason,
    IllegalMove,
    MediumFiled,
    Reclassification,
    Tunnel,
    TunnelId,
    TunnelState,
)
from personalscraper.app.tunnels.read_model import ended_holds, media_id_for, staging_media_id
from personalscraper.app.tunnels.real_audio import OwnFiles, drop_emptied, own_files, release_home
from personalscraper.app.tunnels.service import JourneyRunning, MediumFiling, TunnelService, is_filing, runs
from personalscraper.app.tunnels.staged_contents import (
    Confirmed,
    Copies,
    StagedVideo,
    TorrentHolder,
    copies_of,
    journeys_on,
    label_of,
    left_superseded,
    on_its_folder,
    unclaimed,
    videos_in,
)
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.staging import StagingDirConfig
from personalscraper.conf.sandbox_guard import SandboxGuardError, assert_all_within_sandbox
from personalscraper.conf.staging import find_by_file_type, folder_name, staging_path
from personalscraper.core.event_bus import EventBus
from personalscraper.core.folder_renames import rename_folder
from personalscraper.core.media_types import VIDEO_EXTENSIONS, FileType
from personalscraper.core.path_forms import after_prefix
from personalscraper.core.sqlite import is_mounted
from personalscraper.indexer.destructive_journal import (
    DISCARD_DETAIL,
    FAILED_PREFIX,
    INTENT_PREFIX,
    OP_DELETE,
    journal_reachable,
    lines_beginning,
    list_recent,
    record_destruction,
)
from personalscraper.ingest.ingest import copy_verified
from personalscraper.lock import acquire_tunnel_lock, release_tunnel_lock, tunnel_locks_dir_for
from personalscraper.logger import get_logger
from personalscraper.pipeline_events import ItemProgressed
from personalscraper.scraper.decision_candidate import DecisionCandidate

__all__ = [
    "CandidateSearch",
    "Contents",
    "Copies",
    "Deleted",
    "Destination",
    "DestructionJournal",
    "Discarded",
    "Enqueued",
    "GrabRecords",
    "InTunnel",
    "JournalUnavailable",
    "KindRequired",
    "LibraryJournal",
    "LibraryUnavailable",
    "NotEnqueueable",
    "NotInTunnel",
    "NotReclassified",
    "OutsideSandbox",
    "PlaceTaken",
    "Reclassified",
    "Restored",
    "SetAside",
    "StagedMedia",
    "StagedMediumChanged",
    "StagedFolderGone",
    "StagedFolderUnread",
    "StagedMediumNotFound",
    "StagedShown",
    "StagingMoveFailed",
    "TorrentHolder",
    "UnknownDestination",
    "WriterRunning",
]

log = get_logger("app.tunnels.staging")

#: The quarantine, under the staging root: beside the categories, never one of them.
QUARANTINE_DIR: Final = "_quarantine"

#: Who the deletion journal names for the verbs: the web's operator, as v0 does.
_JOURNAL_ACTOR: Final = "web"

#: How many of the journal's latest rows a write is looked for in, to verify it landed.
_JOURNAL_READ_BACK: Final = 20

#: The file types a sort files as media: never a reclassification's destination.
_MEDIA_FILE_TYPES: Final = frozenset({FileType.MOVIE.value, FileType.TVSHOW.value})

#: The file types whose directory files the medium for good: nothing left to decide.
_TERMINAL_FILE_TYPES: Final = frozenset({FileType.EBOOK.value, FileType.AUDIO.value, FileType.APP.value})

#: The kinds an operator names for an unsorted item: the two a decision resolves.
_ENQUEUE_KINDS: Final = {"movie": FileType.MOVIE, "tvshow": FileType.TVSHOW}

#: ``Title (Year)`` at the end of a folder name: v0's ``_FOLDER_YEAR_RE``.
_FOLDER_YEAR_RE: Final = re.compile(r"^(?P<title>.*?)\s*\((?P<year>\d{4})\)\s*$")


class StagedMediumNotFound(LookupError):
    """No folder the staging holds has the ``mediaId`` asked."""


class StagedFolderGone(StagedMediumNotFound):
    """The folder a journey waits on is read as absent from a directory that is there: nothing of it is left."""


class StagedFolderUnread(StagedMediumNotFound):
    """Its directory cannot be read, or its disk is away: nothing says that the folder is gone."""


class NotEnqueueable(StagedMediumNotFound):
    """The medium is in no directory a decision resolves (the ingest's, or a filed kind's)."""


class NotInTunnel(LookupError):
    """No tunnel on its way carries the medium: there is nothing to resume."""


class InTunnel(IllegalMove):
    """A tunnel on its way carries the medium (queued, running or blocked): it is not moved by hand under it.

    An ``IllegalMove`` that is not a lock: it is answered ``staging.in_tunnel``.
    """


class WriterRunning(IllegalMove):
    """A writer of the staging holds it (a pipeline-lane request, a hand command), or the item is held.

    An ``IllegalMove`` the route answers ``library.locked``, as a library deletion a writer refuses.
    """


class StagedMediumChanged(IllegalMove):
    """A medium holds more than when the act that waited on it was confirmed: nothing is touched."""


class NotReclassified(LookupError):
    """The medium was never moved by hand: there is nowhere to put it back."""


class UnknownDestination(LookupError):
    """The destination named is not one :meth:`StagedMedia.destinations` lists."""


class PlaceTaken(FileExistsError):
    """A folder of that name is already where the medium would go."""


class KindRequired(ValueError):
    """An unsorted item is enqueued only under the kind the operator names (``movie`` or ``tvshow``)."""


class LibraryUnavailable(RuntimeError):
    """The journal or the decisions of ``app.db`` do not answer."""


class JournalUnavailable(LibraryUnavailable):
    """The deletion journal cannot be written: nothing is destroyed without its trace."""


class StagingMoveFailed(OSError):
    """The move or the removal of a medium's folder failed on the disk."""


class _NothingMoved(OSError):
    """A move of several files failed, and none of them is moved: those that went are back."""


class SourceNotRemoved(StagingMoveFailed):
    """The whole folder is at its target, and its source could not be removed."""


class OutsideSandbox(PermissionError):
    """In a sandbox (preprod, dev), a path the verb would write or purge is outside its marked, mounted roots."""


@dataclass(frozen=True, slots=True)
class Contents:
    """What a staged folder holds: what an act on it is confirmed on.

    Attributes:
        label: Its show or film, and every episode or video it holds.
        copies: Whether the folder holds the only copy of any of its files.
        videos: Every video of it; ``None`` when it cannot be read whole.
        holds_others: Whether the folder also holds files of requesters its reader does not see: nothing of it is
            named then, and the folder is not theirs to remove.
        staying: Where the act takes one journey's own files alone, as others use the folder: the files it leaves
            because nobody can say whose they are. ``None`` when the whole folder goes.
        journeys: The journeys that end with it, by id: every one of the folder's, or the one whose files go alone;
            ``None`` where nothing is named.
    """

    label: str
    copies: Copies
    videos: tuple[StagedVideo, ...] | None
    holds_others: bool = False
    staying: tuple[str, ...] | None = None
    journeys: tuple[str, ...] | None = None


@dataclass(frozen=True, slots=True)
class Destination:
    """A staging directory the sort files a non-medium folder into (the contract's ``StagingDestination``).

    Attributes:
        id: The directory's numeric prefix.
        name: Its label.
        file_type: The kind of file the sort files there.
    """

    id: int
    name: str
    file_type: str


@dataclass(frozen=True, slots=True)
class Discarded:
    """A medium in the quarantine.

    Attributes:
        quarantine_path: Where it was put; ``None`` when no file was surely its journey's: none moved.
        journaled: Whether the move was read back from the deletion journal.
    """

    quarantine_path: Path | None
    journaled: bool


@dataclass(frozen=True, slots=True)
class Deleted:
    """A medium gone from the disk.

    Attributes:
        journaled: Whether the deletion was read back from the deletion journal.
    """

    journaled: bool


@dataclass(frozen=True, slots=True)
class Reclassified:
    """A medium moved into another directory.

    Attributes:
        destination: The directory's label.
        media_id: The medium's ``mediaId`` there.
    """

    destination: str
    media_id: str


@dataclass(frozen=True, slots=True)
class Restored:
    """A medium put back where it came from.

    Attributes:
        media_id: Its ``mediaId`` there.
        left: The files that could not come back, their place being taken, by path below the folder.
    """

    media_id: str
    left: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Enqueued:
    """A pending decision filed for a medium, or the one already pending.

    Attributes:
        media_kind: ``movie`` or ``tvshow``.
        title: The folder-derived title sent to arbitration.
        decision_id: The pending decision, so the candidates screen opens on it.
        candidates_count: How many candidates it carries.
        candidates_seeded: False when no provider answered: filed with no candidate.
    """

    media_kind: str
    title: str
    decision_id: str | None
    candidates_count: int
    candidates_seeded: bool


#: The provider search (``app/decisions/search.py``'s ``search_candidates`` bound to the config and
#: the settings): ``(media_kind, title, year)`` → the scored candidates; raises
#: ``ProviderSearchError`` when no provider answers.
type CandidateSearch = Callable[[str, str, int | None], Sequence[DecisionCandidate]]


class GrabRecords(Protocol):
    """The engine's grab records, found by the folder a release is in (``ProvenanceGrabDates``)."""

    def move_path(self, old_path: str, new_path: str) -> None:
        """Point the records of a folder moved by hand at where it now is; advisory, it never raises.

        Args:
            old_path: Where the folder was.
            new_path: Where it is now.
        """
        ...

    def close_path(self, path: str) -> None:
        """Take the records of a removed folder out of every folder; advisory, it never raises.

        Args:
            path: Where the folder was.
        """
        ...

    def close_release(self, info_hash: str) -> None:
        """Take one release out of the folder it shared, its files gone from there; advisory, it never raises.

        Args:
            info_hash: The release's torrent.
        """
        ...

    def move_release(self, info_hash: str, new_path: str) -> None:
        """Point one release's record at the folder its files went to; advisory, it never raises.

        Args:
            info_hash: The release's torrent.
            new_path: Where its files are now.
        """
        ...

    def end_replacements(self, path: str) -> None:
        """End the replacements whose release is in a folder said to be no medium; advisory, it never raises.

        Args:
            path: The folder its records name.
        """
        ...


@dataclass(frozen=True, slots=True)
class SetAside:
    """What the journal says of a medium put in the quarantine.

    Attributes:
        origin: The staging folder it was, absolute.
        at: When it was put aside, epoch seconds.
    """

    origin: str
    at: float


class DestructionJournal(Protocol):
    """Where a destruction is traced before anyone may doubt it (``destructive_op`` of ``app.db``)."""

    def reachable(self) -> bool:
        """Say whether the journal answers, before anything is destroyed.

        Returns:
            True when it answers.
        """
        ...

    def record(self, path: Path, detail: str) -> bool:
        """Trace one destruction and read it back.

        Args:
            path: What was destroyed.
            detail: What became of it.

        Returns:
            Whether the trace was read back.
        """
        ...


class LibraryJournal:
    """The deletion journal of ``app.db`` (``destructive_op``), through the engine's ``destructive_journal``."""

    def __init__(self, db_path: Path) -> None:
        """Bind the journal to its database.

        Args:
            db_path: ``app.db`` (``Config.app_db_path``).
        """
        self._db_path = db_path

    def reachable(self) -> bool:
        """Probe the journal through the indexer: a missing or broken database refuses the destruction.

        Returns:
            True when ``destructive_op`` answers.
        """
        return journal_reachable(self._db_path)

    def record(self, path: Path, detail: str, *, actor: str = _JOURNAL_ACTOR) -> bool:
        """Trace one deletion and look for it among the latest rows (the write is fail-soft).

        Args:
            path: What was destroyed.
            detail: What became of it; unique to the act, so an older row is never taken for it.
            actor: Who destroyed it, as stored.

        Returns:
            Whether the row was read back.
        """
        record_destruction(self._db_path, op=OP_DELETE, path=str(path), actor=actor, detail=detail)
        return any(
            row.get("op") == OP_DELETE
            and row.get("path") == str(path)
            and row.get("actor") == actor
            and row.get("detail") == detail
            for row in list_recent(self._db_path, limit=_JOURNAL_READ_BACK)
        )

    def set_aside(self) -> dict[str, SetAside]:
        """Read what the journal says was put in the quarantine, the latest line speaking for a path.

        Returns:
            By the path it was put at; empty when the journal does not answer.
        """
        # THE LINE WRITTEN BEFORE THE MOVE SPEAKS TOO: stopped right after it, no other says where the entry came from.
        lines = [
            line
            for prefix in (DISCARD_DETAIL, f"{INTENT_PREFIX}{DISCARD_DETAIL}")
            for line in lines_beginning(self._db_path, op=OP_DELETE, actor=_JOURNAL_ACTOR, prefix=prefix)
        ]
        found: dict[str, SetAside] = {}
        for at, path, detail in sorted(lines, key=lambda line: line[0]):
            # The name may itself hold an arrow: the line ends with the path, which the quarantine names itself.
            _, arrow, put = detail.rpartition(" -> ")
            if not arrow:
                continue
            # A file set aside alone is under its entry, as it was under its medium's folder: the entry came from there.
            parts = Path(put).parts
            depth = len(parts) - parts.index(QUARANTINE_DIR) - 2 if QUARANTINE_DIR in parts else 0
            for _level in range(max(depth, 0)):
                put, path = str(Path(put).parent), str(Path(path).parent)
            found[put] = SetAside(origin=path, at=at)
        return found


@dataclass(frozen=True, slots=True)
class _Staged:
    """A medium's folder, found by its ``mediaId``.

    Attributes:
        folder: The folder, absolute.
        entry: The staging directory it is in.
    """

    folder: Path
    entry: StagingDirConfig


@dataclass(frozen=True, slots=True)
class StagedShown:
    """A staged medium as an act on it was confirmed.

    Attributes:
        media_id: Its id then.
        title: Its title, from its folder's name, and the episodes or videos the act takes.
        folder: Its folder then.
        tunnel_id: The tunnel that carried it, or held it set aside, if any.
        videos: The sizes of its videos, sorted; ``None`` when the folder could not be read whole.
        folder_id: What the disk knows its folder by, which a move inside the staging keeps; ``None`` when unread.
    """

    media_id: str
    title: str
    folder: Path
    tunnel_id: TunnelId | None
    videos: tuple[int, ...] | None
    folder_id: int | None


@dataclass(frozen=True, slots=True)
class _Claim:
    """The journeys of a folder about to be removed, and their queued requests, as they stood.

    Attributes:
        journeys: The journeys.
        requests: The requests, given up.
    """

    journeys: tuple[Tunnel, ...]
    requests: tuple[RunRequest, ...]


@dataclass(frozen=True, slots=True)
class Before:
    """What « Ce n'est pas un média » is about to end, as it stands: what its undo puts back.

    Attributes:
        journeys: Per journey on its way with the folder, whether it was blocked (else it waited its turn), and
            whether the stay it waited in was not left.
        asked: The queued requests of those journeys.
        requests: The acquisitions that hold a release of the folder, and how (``TunnelService.requests_of``).
        question: Whether a decision waited on the folder, which the act dismissed.
        part_of: The one journey whose files alone were filed, others using the folder; ``None`` for one filed whole.
        files: Those files, by path below the folder: what is still to put back.
        rest: Whether only the files an undo could not put back are left of the act: the journey is back, and nothing
            but them is to undo.
        moving: What is under way on the move: ``away`` while a whole folder is filed, ``back`` while anything is put
            back; ``None`` once every write of it is made. One found with nobody at it was cut short.
        folder_id: What the disk knows the whole folder being moved by: another one that came at its place since is
            never taken for it.
    """

    journeys: dict[str, tuple[bool, bool]] = field(default_factory=dict)
    asked: tuple[str, ...] = ()
    requests: list[tuple[int, dict[str, Any]]] = field(default_factory=list)
    question: bool = False
    part_of: str | None = None
    files: tuple[str, ...] = ()
    rest: bool = False
    moving: Literal["away", "back"] | None = None
    folder_id: int | None = None

    def to_json(self) -> str | None:
        """The text its record keeps.

        Returns:
            It; ``None`` when the act ends nothing.
        """
        if not (self.journeys or self.requests or self.question or self.part_of or self.moving):
            return None
        kept = asdict(self)
        for name in ("moving", "folder_id"):
            if kept[name] is None:
                del kept[name]
        return json.dumps(kept, sort_keys=True)

    @classmethod
    def of(cls, record: Reclassification) -> Before:
        """Read what a record kept.

        Args:
            record: The move.

        Returns:
            It; nothing for a move that ended nothing, or made before this was kept.
        """
        return cls() if record.before_json is None else cls(**json.loads(record.before_json))


def _in_its_stay(tunnel: Tunnel) -> bool:
    """Whether a journey has not left the last stay of its climb.

    Args:
        tunnel: The journey.

    Returns:
        Whether it is there still.
    """
    return bool(tunnel.rungs) and tunnel.rungs[-1].left_at is None


def _folder_id(folder: Path) -> int | None:
    """What the disk knows a folder by (its inode), whatever it is called or moved to on that disk.

    Args:
        folder: The folder.

    Returns:
        It; ``None`` when the folder cannot be read.
    """
    try:
        return folder.stat().st_ino
    except OSError:
        return None


def _worst(cases: Sequence[Copies]) -> Copies:
    """What is said of files of several releases: the only copy of any of them is one to lose.

    Args:
        cases: Each release's case.

    Returns:
        ``only_copy`` when one is, else ``unknown`` when one is or there is none, else ``keeps_files``.
    """
    return next((one for one in (Copies.ONLY_COPY, Copies.UNKNOWN) if one in cases), None) or (
        Copies.KEEPS_FILES if cases else Copies.UNKNOWN
    )


def _title_from_folder(folder: str) -> str:
    """The title of a folder named ``Title (Year)``: v0's ``_title_from_folder``.

    Args:
        folder: The folder's name.

    Returns:
        The name without its trailing year, or the name unchanged.
    """
    match = _FOLDER_YEAR_RE.match(folder)
    if match:
        return match.group("title").strip() or folder
    return folder


def _year_from_folder(folder: str) -> int | None:
    """The year of a folder named ``Title (Year)``: v0's ``_year_from_folder``.

    Args:
        folder: The folder's name.

    Returns:
        Its trailing year, or ``None``.
    """
    match = _FOLDER_YEAR_RE.match(folder)
    return int(match.group("year")) if match else None


class StagedMedia:
    """The staged medium's verbs, each authorised by its operation's right."""

    def __init__(
        self,
        *,
        config: Config,
        store: AppStore,
        tunnels: TunnelService,
        journal: DestructionJournal,
        search: CandidateSearch,
        client: TorrentHolder | None,
        tracker_path: Path,
        grabs: GrabRecords,
        bus: EventBus,
        askers: Callable[[str, Sequence[Tunnel]], Sequence[frozenset[AccountId]]],
        clock: Callable[[], float] = time.time,
    ) -> None:
        """Bind the verbs to where they act.

        Args:
            config: The staging layout and ``library.db`` (the decisions).
            store: The environment's ``app.db`` (the tunnels, the reclassifications).
            tunnels: What resumes and abandons a tunnel.
            journal: The deletion journal.
            search: The provider search that seeds an enqueued decision.
            client: The download client, by hash; ``None`` when none is configured.
            tracker_path: The ingest tracker's file (``ingested_torrents.json``).
            grabs: The grab records, repointed with each folder a verb moves, closed with each it removes.
            bus: The process's bus, where a decision queued by hand is published.
            askers: The accounts that asked for each of a folder's files
                (:meth:`~personalscraper.app.tunnels.read_model.CardReads.folder_askers`).
            clock: The epoch clock.
        """
        self._config = config
        self._store = store
        self._tunnels = tunnels
        self._journal = journal
        self._search = search
        self._client = client
        self._tracker_path = tracker_path
        self._grabs = grabs
        self._bus = bus
        self._askers = askers
        self._clock = clock

    def shown(self, media_id: str, confirmed: Confirmed | None = None, journey_id: str | None = None) -> StagedShown:
        """What a staged medium is now: what an act on it that must wait is confirmed on.

        Args:
            media_id: The medium.
            confirmed: What a removal was confirmed on; ``None`` for an act that removes nothing.
            journey_id: The journey the act names, if any.

        Returns:
            It.

        Raises:
            StagedMediumNotFound: No staged folder has that id.
            StagedMediumChanged: It is not what was confirmed.
        """
        staged = self._find(media_id)
        named = confirmed is not None or journey_id is not None
        every = None if confirmed is None else confirmed.journeys
        mine = self._acting(staged.folder, journey_id, every) if named else None
        if confirmed is None:
            videos = videos_in(staged.folder)
        elif mine is None:
            videos = self._going(staged.folder, confirmed)
        else:
            videos = self._sized(staged.folder, self._own_going(staged.folder, mine, confirmed).videos)
        # The latest whose folder it is: a later one that ended names it too, and stops nothing.
        # One that holds it set aside is its tunnel too: taken up while the act waits, it is the same medium still.
        tunnel = mine or next((one for one in self._journeys_on(staged.folder) if on_its_folder(one)), None)
        return StagedShown(
            media_id=media_id,
            title=label_of(_title_from_folder(staged.folder.name), [one.name for one in videos or ()]),
            folder=staged.folder,
            tunnel_id=None if tunnel is None else tunnel.id,
            videos=None if videos is None else tuple(sorted(one.size_bytes for one in videos)),
            folder_id=_folder_id(staged.folder),
        )

    def sharing(self, tunnel_id: TunnelId) -> tuple[TunnelId, ...]:
        """The tunnels of the folder a tunnel carries, or holds set aside: the episodes of one show share it.

        Args:
            tunnel_id: The tunnel.

        Returns:
            It first, then the others.
        """
        tunnel = self._store.tunnels.get(tunnel_id)
        if tunnel is None or not on_its_folder(tunnel) or tunnel.staging_path is None:
            return (tunnel_id,)
        others = self._store.tunnels.on_staging_path(tunnel.staging_path)
        return (tunnel_id, *(one.id for one in others if one.id != tunnel_id and on_its_folder(one)))

    def elsewhere(self, folder_id: int | None) -> bool:
        """Whether a folder that is not where an act was confirmed is in the staging still, under another name.

        Args:
            folder_id: What the disk knew it by when the act was confirmed.

        Returns:
            Whether it is; ``False`` when it was not read then.
        """
        return folder_id is not None and any(_folder_id(child) == folder_id for _entry, child in self._folders())

    def already_sent(self, folder_id: int | None) -> bool:
        """Whether an unsorted item is among the films or the shows now: sending it to identification moved it there.

        A film's folder is put in its kind's directory, a show's below the folder of its show.

        Args:
            folder_id: What the disk knew its folder by when the act was confirmed.

        Returns:
            Whether it is; ``False`` when its folder was not read then.
        """
        if folder_id is None:
            return False
        for entry, child in self._folders():
            if entry.file_type not in _MEDIA_FILE_TYPES:
                continue
            try:
                below = [one for one in child.iterdir() if one.is_dir()]
            except OSError:
                below = []
            if any(_folder_id(folder) == folder_id for folder in (child, *below)):
                return True
        return False

    def as_shown(self, media_id: str, tunnel_id: TunnelId | None) -> str:
        """Find a medium an act waited on, wherever its tunnel took it.

        A tunnel cleans, sorts and renames the folder it carries, which changes the medium's ``mediaId``: the
        folder is the one the tunnel names now. What it holds is compared by the removal itself, once the folder
        is held.

        Args:
            media_id: The medium, as it was confirmed.
            tunnel_id: The tunnel that carried it then.

        Returns:
            Its ``mediaId`` now.

        Raises:
            StagedMediumNotFound: It is not in the staging any more.
            MediumFiled: Its tunnel filed it into the library meanwhile.
        """
        tunnel = None if tunnel_id is None else self._store.tunnels.get(tunnel_id)
        # Another tunnel of its folder files it whole: the records say that this one's release is in place.
        if tunnel is not None and (tunnel.filed or self._store.tunnels.filed_by(tunnel.id)):
            raise MediumFiled(f"staged medium {media_id} was filed by its tunnel")
        if tunnel is not None and on_its_folder(tunnel) and tunnel.staging_path is not None:
            media_id = staging_media_id(tunnel.staging_path, self._config.paths.staging_dir)
        self._find(media_id)
        return media_id

    def _journeys_on(self, folder: Path) -> list[Tunnel]:
        """The journeys whose files are in a staged folder (:func:`~.staged_contents.journeys_on`).

        Args:
            folder: The folder.

        Returns:
            Them.
        """
        return journeys_on(self._store.tunnels.on_staging_path(str(folder)))

    def _acting(self, folder: Path, journey_id: str | None, journeys: Sequence[str] | None = None) -> Tunnel | None:
        """Say whether a removal takes one journey's own files alone, or the folder whole.

        THE LAST JOURNEY TAKES THE FOLDER, its common files and what nobody brought with it: while another uses it, a
        removal is one journey's. A page that names none, opened before it could, is refused there: its confirmation
        listed the neighbour's videos.

        Args:
            folder: The folder.
            journey_id: The journey whose card asked it, if any.
            journeys: Every journey of the folder, where the person was shown them all.

        Returns:
            The journey, when others use the folder; ``None`` for a removal of the folder.

        Raises:
            StagedMediumChanged: Several journeys use it and none is named, the one named does not use it any more, or
                those named are not exactly those that use it.
        """
        using = self._using(folder)
        if journeys is not None:
            if {one.id for one in using} != set(journeys):
                raise StagedMediumChanged(f"{folder.name!r} is not used by the very journeys the removal names")
            return None
        mine = next((one for one in using if one.id == journey_id), None)
        if using and mine is None and (journey_id is not None or len(using) > 1):
            raise StagedMediumChanged(f"{folder.name!r} is used by journeys the removal does not name")
        return mine if len(using) > 1 else None

    def _using(self, folder: Path) -> list[Tunnel]:
        """The journeys that end with a staged folder when it goes: on their way with it, or left on it by a person.

        Args:
            folder: The folder.

        Returns:
            Them.
        """
        return [one for one in self._journeys_on(folder) if on_its_folder(one)]

    def _own_going(self, folder: Path, mine: Tunnel, confirmed: Confirmed) -> OwnFiles:
        """The files a removal asked from a card takes, when their videos are exactly those it was confirmed on.

        SURELY ITS OWN ALONE: one another journey may have brought, or that none did, stays.

        Args:
            folder: The folder, held or about to be.
            mine: The journey.
            confirmed: What was confirmed.

        Returns:
            Them.

        Raises:
            StagedMediumChanged: They are not those confirmed, or whose they are cannot be read.
        """
        own = self._own(folder, mine)
        if own is None or confirmed.videos is None:
            raise StagedMediumChanged(f"{folder.name!r} cannot be read whole: whose its videos are is unknown")
        self._refuse_changed(folder, self._sized(folder, own.videos), confirmed)
        return own

    def _own(self, folder: Path, mine: Tunnel) -> OwnFiles | None:
        """Tell a journey's files in a folder others use.

        Args:
            folder: The folder.
            mine: The journey.

        Returns:
            Them; ``None`` for a folder that is a link, or that cannot be read whole.
        """
        if videos_in(folder) is None:
            return None
        try:
            return own_files(folder, mine, self._journeys_on(folder))
        except OSError:
            return None

    @staticmethod
    def _sized(folder: Path, videos: Sequence[Path]) -> tuple[StagedVideo, ...]:
        """Videos as a confirmation names them.

        Args:
            folder: Their medium's folder.
            videos: Their paths below it.

        Returns:
            Them, by name.

        Raises:
            StagedMediumChanged: One left meanwhile.
        """
        try:
            found = [
                StagedVideo(unicodedata.normalize("NFC", one.as_posix()), (folder / one).lstat().st_size)
                for one in videos
            ]
        except OSError as exc:
            raise StagedMediumChanged(f"a video of {folder.name!r} left") from exc
        return tuple(sorted(found, key=lambda one: one.name))

    def _refuse_others(self, actor: Actor, folder: Path, journeys: Sequence[Tunnel] | None = None) -> None:
        """Refuse a removal that would take files of a requester its asker does not see.

        Asked again at each turn, on the rights the account has then.

        Args:
            actor: Who asks.
            folder: The folder.
            journeys: The journeys the act touches; ``None`` for those on the folder.

        Raises:
            AppForbidden: ``right.missing``.
        """
        if self._sees_all(actor, folder, journeys):
            return
        raise AppForbidden(
            "The folder holds files other accounts asked for.",
            code=RefusalCode.RIGHT_MISSING,
            params={"rights": [Right.ACQUISITION_SEE_OTHERS.value]},
        )

    def _sees_all(self, actor: Actor, folder: Path, journeys: Sequence[Tunnel] | None = None) -> bool:
        """Whether an actor sees whoever asked for the files of a folder.

        Args:
            actor: The actor.
            folder: The folder.
            journeys: Those whose files are there; ``None`` to read them.

        Returns:
            Whether they do.
        """
        if actor.holds(Right.ACQUISITION_SEE_OTHERS):
            return True
        askers = self._askers(str(folder), self._journeys_on(folder) if journeys is None else journeys)
        return bool(askers) and all(actor.account_id in one for one in askers)

    def _going(self, folder: Path, confirmed: Confirmed) -> tuple[StagedVideo, ...] | None:
        """The videos a removal takes, when they are exactly those it was confirmed on.

        ONE MORE OR ONE LESS REFUSES IT: what the person read is not what would go.

        Args:
            folder: The folder, held or about to be.
            confirmed: What was confirmed.

        Returns:
            Them; ``None`` for a folder that cannot be read whole, confirmed as such.

        Raises:
            StagedMediumChanged: They are not those confirmed, or the folder is a link: what it holds is elsewhere.
        """
        if folder.is_symlink():
            raise StagedMediumChanged(f"{folder.name!r} is a link")
        videos = videos_in(folder)
        if videos is None and confirmed.videos is None:
            return None
        if videos is None or confirmed.videos is None:
            raise StagedMediumChanged(f"{folder.name!r} is not what was confirmed")
        self._refuse_changed(folder, videos, confirmed)
        return videos

    @staticmethod
    def _refuse_changed(folder: Path, videos: Sequence[StagedVideo], confirmed: Confirmed) -> None:
        """Refuse a removal whose videos are not those confirmed.

        Args:
            folder: The folder.
            videos: Those that would go.
            confirmed: What was confirmed.

        Raises:
            StagedMediumChanged: They differ.
        """
        now, then = (
            Counter((one.size_bytes, "" if confirmed.renamed else one.name) for one in some)
            for some in (videos, confirmed.videos or ())
        )
        if now != then:
            raise StagedMediumChanged(f"{folder.name!r} does not hold the videos that were confirmed")

    @requires("continueStagedMedia")
    def continue_(self, actor: Actor, media_id: str, take_up: Callable[[Path], bool] | None = None) -> RunAsked:
        """Resume the tunnel carrying a medium (« Continuer »).

        A folder a person left as it is is taken up again first: no tunnel on its way carries it, and
        its card offers the act.

        Args:
            actor: Who asks.
            media_id: The medium.
            take_up: Takes up a folder set aside, its decision with it (``DecisionService.take_up_folder``).

        Returns:
            The request answering the ask; a join when the tunnel is already on its way.

        Raises:
            StagedMediumNotFound: No staged folder has that id.
            NotInTunnel: No tunnel on its way carries it.
            AppForbidden: ``right.missing``, ``instance.forbidden_write`` or ``instance.read_only``.
        """
        staged = self._find(media_id)
        tunnel = self._carrying(staged.folder)
        taken_up = tunnel is None and take_up is not None and take_up(staged.folder)
        if taken_up:
            tunnel = self._carrying(staged.folder)
        if tunnel is None:
            raise NotInTunnel(f"no tunnel carries staged medium {media_id}")
        answer = self._tunnels.resume(actor, tunnel.id, trigger=RunTrigger.WEB)
        for other in self._tunnels.waiting_beside(tunnel) if taken_up else ():
            self._tunnels.resume(actor, other, trigger=RunTrigger.WEB)
        return answer

    @requires("continueStagedMedia")
    def leave(self, actor: Actor, media_id: str, dismiss: Callable[[Actor, Path], bool]) -> RunAsked | None:
        """Leave a medium as it is (« Laisser tel quel »): its waiting decision dismissed, and it holds.

        Resuming its tunnel would scrape it again and ask the same question. A folder no decision waits
        on has no question to leave: its tunnel is resumed, with the result it has. One already left as it
        is stays so.

        Args:
            actor: Who asks.
            media_id: The medium.
            dismiss: Dismisses the decision waiting on a folder; ``False`` when none waits.

        Returns:
            The request answering the resume; ``None`` when a decision was dismissed, or had been.

        Raises:
            StagedMediumNotFound: No staged folder has that id.
            NotInTunnel: No decision waits on it and no tunnel on its way carries it.
            AppConflict: ``decision.started``: a tunnel carrying it runs, nothing moved.
            AppForbidden: ``right.missing``, ``instance.forbidden_write`` or ``instance.read_only``.
        """
        folder = self._find(media_id).folder
        if dismiss(actor, folder):
            return None
        latest = self._store.tunnels.by_staging_path(str(folder))
        if latest is not None and latest.set_aside and latest.folder_left_at is None:
            return None
        return self.continue_(actor, media_id)

    def _announce_moved(self, media_id: str) -> None:
        """Publish that a staged folder was moved or removed by hand.

        Args:
            media_id: The medium, as the act named it.
        """
        self._bus.emit(StagingChanged(media_id=media_id))

    @requires("discardStagedMedia")
    def discard(self, actor: Actor, media_id: str, confirmed: Confirmed, journey_id: str | None = None) -> Discarded:
        """Move any staged medium into the quarantine, journaled (« Abandonner »).

        While other journeys use its folder, the files of the journey named go alone, and it ends alone.

        Args:
            actor: Who asks.
            media_id: The medium.
            confirmed: The videos it was confirmed on.
            journey_id: The journey whose card asked it, if any.

        Returns:
            Where it was put, and whether the journal holds the move.

        Raises:
            StagedFolderGone: The folder is gone already: the journeys that waited on it are ended.
            StagedFolderUnread: Its directory cannot be read: nothing changed.
            StagedMediumNotFound: No staged folder has that id.
            StagedMediumChanged: Its videos are not those confirmed: nothing moved.
            OutsideSandbox: In a sandbox, the folder or the quarantine is outside its roots: nothing moved.
            JournalUnavailable: The journal does not answer: nothing moved.
            IllegalMove: The tunnel carrying it runs: nothing moved.
            WriterRunning: A run or another writer is at work, or the item is held: nothing moved.
            StagingMoveFailed: The move failed: its journeys are as they were, or wait for a person when the folder
                is in the quarantine and its source could not be removed.
            AppForbidden: ``right.missing``, ``instance.forbidden_write`` or ``instance.read_only``.
        """
        folder = self._find_to_remove(actor, media_id)
        self._refuse_others(actor, folder, self._touched(actor, folder, journey_id, confirmed.journeys))
        quarantine = self._quarantine_path(media_id)
        self._guard(folder, quarantine)
        self._require_journal()
        with self._claimed(folder, "discard"):
            self._refuse_others(actor, folder, self._touched(actor, folder, journey_id, confirmed.journeys))
            mine = self._acting(folder, journey_id, confirmed.journeys)
            if mine is not None:
                own = self._own_going(folder, mine, confirmed).going

                def put(one: Path) -> None:
                    """Move one file where it keeps its place below the show's folder."""
                    (quarantine / one).parent.mkdir(parents=True, exist_ok=True)
                    rename_folder(folder / one, quarantine / one)

                def words(one: Path) -> str:
                    """The words the quarantine's page reads where an entry came from off."""
                    return f"{DISCARD_DETAIL}{one.name} -> {quarantine / one}"

                journaled = self._take_own(actor, folder, media_id, mine, own, put, words)
                self._log_destroyed("app.tunnels.staging.own_discarded", media_id, journaled, actor)
                return Discarded(quarantine_path=quarantine if own else None, journaled=journaled)
            self._going(folder, confirmed)
            claim = self._claim(folder)
            said = f"{DISCARD_DETAIL}{folder.name} -> {quarantine}"
            # BEFORE THE MOVE: stopped right after it, the quarantine would hold an entry nobody can put back.
            self._journal.record(folder, f"{INTENT_PREFIX}{said}")
            try:
                self._move(folder, quarantine, media_id)
            except SourceNotRemoved:
                # The whole copy is in the quarantine: what remains here waits for a person, its journeys blocked.
                self._settle(media_id, lambda: self._grabs.close_path(str(folder)))
                raise
            except StagingMoveFailed:
                self._journal.record(folder, f"{FAILED_PREFIX}{said}")
                self._settle(media_id, lambda: self._give_back(claim))
                raise
            journaled = self._journal.record(folder, said)
            self._settle_removed(actor, folder, media_id, claim)
        self._log_destroyed("app.tunnels.staging.discarded", media_id, journaled, actor)
        return Discarded(quarantine_path=quarantine, journaled=journaled)

    @requires("deleteStagedMedia")
    def delete(self, actor: Actor, media_id: str, confirmed: Confirmed, journey_id: str | None = None) -> Deleted:
        """Remove a staged medium from the disk, journaled.

        A removal that fails part way is journaled too: some of the folder is gone. While other journeys use the folder,
        the files of the journey named go alone, and it ends alone.

        Args:
            actor: Who asks.
            media_id: The medium.
            confirmed: The videos it was confirmed on.
            journey_id: The journey whose card asked it, if any.

        Returns:
            Whether the journal holds the deletion.

        Raises:
            StagedFolderGone: The folder is gone already: the journeys that waited on it are ended.
            StagedFolderUnread: Its directory cannot be read: nothing changed.
            StagedMediumNotFound: No staged folder has that id.
            StagedMediumChanged: Its videos are not those confirmed, or cannot be read: nothing removed.
            OutsideSandbox: In a sandbox (preprod), the folder is outside its roots: nothing removed.
            JournalUnavailable: The journal does not answer: nothing removed.
            IllegalMove: The tunnel carrying it runs: nothing removed.
            WriterRunning: A run or another writer is at work, or the item is held: nothing removed.
            StagingMoveFailed: The removal failed part way, journaled: its journeys still own what remains, and wait
                for a person.
            AppForbidden: ``right.missing``, ``instance.forbidden_write`` (the staging clone's
                ceiling) or ``instance.read_only``.
        """
        folder = self._find_to_remove(actor, media_id)
        self._refuse_others(actor, folder, self._touched(actor, folder, journey_id, confirmed.journeys))
        self._guard(folder)
        self._require_journal()
        with self._claimed(folder, "deletion"):
            self._refuse_others(actor, folder, self._touched(actor, folder, journey_id, confirmed.journeys))
            mine = self._acting(folder, journey_id, confirmed.journeys)
            if mine is not None:
                own = self._own_going(folder, mine, confirmed).going
                journaled = self._take_own(
                    actor,
                    folder,
                    media_id,
                    mine,
                    own,
                    lambda one: (folder / one).unlink(),
                    lambda one: f"Delete staged medium: {one.name} at {self._now()}",
                )
                self._log_destroyed("app.tunnels.staging.own_deleted", media_id, journaled, actor)
                return Deleted(journaled=journaled)
            if self._going(folder, confirmed) is None:
                raise StagedMediumChanged(f"{folder.name!r} cannot be read whole: what would go is unknown")
            claim = self._claim(folder)
            try:
                shutil.rmtree(folder)
            except OSError as exc:
                self._journal.record(folder, f"Delete staged medium, failed part way: {folder.name}")
                self._settle(media_id)
                log.error("app.tunnels.staging.delete_failed", media_id=media_id, path=str(folder), error=str(exc))
                raise StagingMoveFailed(
                    f"deletion of staged medium {media_id} failed: {exc.__class__.__name__}"
                ) from exc
            journaled = self._journal.record(folder, f"Delete staged medium: {folder.name} at {self._now()}")
            self._settle_removed(actor, folder, media_id, claim)
        self._log_destroyed("app.tunnels.staging.deleted", media_id, journaled, actor)
        return Deleted(journaled=journaled)

    def _touched(
        self, actor: Actor, folder: Path, journey_id: str | None, journeys: Sequence[str] | None = None
    ) -> list[Tunnel] | None:
        """The journeys whose requesters a removal's asker must see.

        THE RIGHT BEFORE THE CHANGE: an asker that does not see them all was shown none, and is told that, never that
        the folder changed.

        Args:
            actor: Who asks.
            folder: The folder.
            journey_id: The journey whose card asked it, if any.
            journeys: Every journey of the folder, where the person was shown them all.

        Returns:
            The journey named, when it goes alone; ``None`` for every one of the folder.

        Raises:
            AppForbidden: ``right.missing``, the folder whole holding files of requesters the asker does not see.
            StagedMediumChanged: As :meth:`_acting`.
        """
        if journey_id is None:
            self._refuse_others(actor, folder)
        mine = self._acting(folder, journey_id, journeys)
        return None if mine is None else [mine]

    def _take_own(
        self,
        actor: Actor,
        folder: Path,
        media_id: str,
        mine: Tunnel,
        files: Sequence[Path],
        take: Callable[[Path], None],
        words: Callable[[Path], str],
    ) -> bool:
        """Take one journey's own files out of a folder others use, one by one, then end it alone.

        EACH FILE BETWEEN ITS TWO LINES, its videos last: stopped on the way, the journey waits for a person on what is
        left of its own, and the act done again takes the rest. Nothing of the folder's others is touched.

        Args:
            actor: Who asks.
            folder: The folder, held.
            media_id: The medium.
            mine: The journey.
            files: Its files, by path below the folder, its videos last; none ends it with no file taken.
            take: Moves or removes one file, by path below the folder.
            words: What the journal says of it.

        Returns:
            Whether the journal holds every line.

        Raises:
            JourneyRunning: A journey of the folder runs, which reads or moves it whole: nothing changed.
            StagingMoveFailed: A file could not be taken: the journey is as it was when none was, else it waits for a
                person with what remains.
        """
        claim = self._claim(folder, lambda one: one.id == mine.id)
        taken = 0
        journaled = True
        try:
            for one in files:
                said = words(one)
                if not self._journal.record(folder / one, f"{INTENT_PREFIX}{said}"):
                    raise OSError("the deletion journal does not answer")
                try:
                    take(one)
                except OSError:
                    self._journal.record(folder / one, f"{FAILED_PREFIX}{said}")
                    raise
                taken += 1
                journaled = self._journal.record(folder / one, said) and journaled
        except OSError as exc:
            self._settle(media_id, *([] if taken else [lambda: self._give_back(claim)]))
            log.error(
                "app.tunnels.staging.own_failed", media_id=media_id, tunnel_id=mine.id, taken=taken, error=str(exc)
            )
            raise StagingMoveFailed(
                f"removal of the files of tunnel {mine.id} failed: {exc.__class__.__name__}, {taken} taken"
            ) from exc
        # THE FOLDERS LEFT EMPTY go too, those of an act cut short included: the neighbour's show is refused for one.
        self._drop_emptied_below(folder)
        release = mine.info_hash
        self._settle(
            media_id,
            lambda: self._end_alone(actor, claim, mine.id),
            lambda: None if release is None else self._grabs.close_release(release),
        )
        return journaled

    def _end_alone(self, actor: Actor, claim: _Claim, mine: TunnelId, taken_with: str | None = None) -> None:
        """End a journey whose files left a folder others use: it names that folder no more, or it would be its latest.

        Args:
            actor: Who asks.
            claim: The journey, as it stood.
            mine: Its id.
            taken_with: The medium its files were filed as, where they can be put back; ``None`` when they are gone.
        """
        with self._store.immediate():
            self._end_claimed(actor, claim)
            ended = self._store.tunnels.get(mine)
            if ended is None:
                return
            if ended.holds_set_aside:
                if taken_with is None:
                    ended.folder_left(self._now())
                else:
                    ended.folder_taken(taken_with, self._now())
            ended.staging_path = None
            self._store.tunnels.save(ended)

    def _find_to_remove(self, actor: Actor, media_id: str) -> Path:
        """Find the folder a removal is asked of, and end its journeys when it is gone already.

        GONE BY ANOTHER HAND, the card that offered the removal waited on nothing: refused and left, it offered it
        again until the supervisor looked. A folder a step was cut short over may stand under another name, and a
        directory that cannot be read says nothing: those journeys are left.

        Args:
            actor: Who asks.
            media_id: The medium.

        Returns:
            Its folder.

        Raises:
            StagedFolderGone: It was there and is gone: its journeys are ended.
            StagedFolderUnread: Whether it is there cannot be read: nothing changed.
            StagedMediumNotFound: No staged folder has that id.
        """
        try:
            return self._find(media_id).folder
        except StagedMediumNotFound as exc:
            named = self._named(media_id)
            absence = self._absence(actor, media_id, named)
            if named is None or not isinstance(absence, StagedFolderGone):
                raise absence from exc
            try:
                self._settle_removed(actor, named, media_id, self._claim(named))
            except JourneyRunning:  # started since: it may have moved its folder
                raise exc from None
            log.info("app.tunnels.staging.gone_already", media_id=media_id, account_id=actor.account_id)
            raise absence from exc

    def _named(self, media_id: str) -> Path | None:
        """The folder a journey says a staged medium is, whether it is there or not.

        Args:
            media_id: The medium.

        Returns:
            It; ``None`` when no journey names it that carries its folder, or that a person ended leaving it as it
            is: that one still says where it was once it is seen gone, never once it was moved away.
        """
        root = self._config.paths.staging_dir
        return next(
            (
                Path(one.staging_path)
                for one in self._store.tunnels.listed()
                if one.staging_path is not None
                and (one.carries_staged_folder or (one.set_aside and one.folder_taken_by is None))
                and staging_media_id(one.staging_path, root) == media_id
            ),
            None,
        )

    def _absence(self, actor: Actor, media_id: str, named: Path | None) -> StagedMediumNotFound:
        """Say what a staged medium no folder answers to is: gone, not read, or unknown.

        GONE IS WHAT THE DISK SAYS, and only of a directory that was read: an error passed for an absence ends
        the journey of a folder that is still there. A folder whose journey runs, or was cut short over it, may
        stand under another name: that one is not said gone.

        Args:
            actor: Who asks: told nothing of a folder that others asked for.
            media_id: The medium.
            named: The folder a journey says it is.

        Returns:
            The refusal, to raise.
        """
        unknown = StagedMediumNotFound(f"no staged medium {media_id}")
        if named is not None and not self._sees_all(actor, named):
            return unknown
        unread = StagedFolderUnread(f"the directory of staged medium {media_id} cannot be read")
        if not self._is_readable(named):
            return unread
        if named is None:
            return unknown
        try:
            named.lstat()
        except FileNotFoundError:
            journeys = self._store.tunnels.on_staging_path(str(named))
            if interrupted_marks(journeys) or any(
                runs(one, self._store.runs.open_for_tunnel(one.id)) for one in journeys
            ):
                return unknown
            return StagedFolderGone(f"the folder of staged medium {media_id} is gone")
        except OSError:
            return unread
        return unknown

    def _is_readable(self, named: Path | None) -> bool:
        """Whether the disk can say that a staged folder is absent: mounted, its directory listed.

        Args:
            named: The folder; ``None`` for one no journey names, which every directory may hold.

        Returns:
            Whether it can. A directory of the configuration never made yet holds nothing: it hides no folder.
        """
        volume = volume_of(str(self._config.paths.staging_dir))
        if volume is not None and not is_mounted(volume):
            return False
        entries = self._config.staging_dirs
        for directory in [named.parent] if named is not None else [staging_path(self._config, one) for one in entries]:
            try:
                with os.scandir(directory):
                    pass
            except FileNotFoundError:
                if named is not None:
                    return False
            except OSError:
                return False
        return True

    def _settle_removed(self, actor: Actor, folder: Path, media_id: str, claim: _Claim) -> None:
        """Write everywhere that a folder left the staging, once the journal holds it.

        Args:
            actor: Who asked.
            folder: The folder, gone.
            media_id: The medium.
            claim: Its journeys, as they stood.
        """
        self._settle(
            media_id,
            lambda: self._end_claimed(actor, claim),
            lambda: self._grabs.close_path(str(folder)),
            lambda: self._release_hold(folder),
            # Before the records go: only they say the medium removed is the one a tunnel holds.
            lambda: self._release_hold_moved_away(folder),
            lambda: self._forget_medium(folder),
        )

    def _settle(self, media_id: str, *writes: Callable[[], object]) -> None:
        """Make the writes that follow a removal, then tell the interface to read again.

        WHAT HAPPENED ON THE DISK IS WHAT IS ANSWERED: a write that fails here is logged, and never turns the answer
        into a refusal that says nothing went. The rest is still written.

        Args:
            media_id: The medium, as the act named it.
            *writes: The writes, in order.
        """
        after: tuple[Callable[[], object], ...] = (*writes, partial(self._announce_moved, media_id))
        for write in after:
            try:
                write()
            except Exception:
                log.error("app.tunnels.staging.not_settled", media_id=media_id, exc_info=True)

    @requires("reclassifyStagedMedia")
    def reclassify(
        self,
        actor: Actor,
        media_id: str,
        destination: str,
        dismiss: Callable[[Actor, Path], bool] | None = None,
        journey_id: str | None = None,
        journeys: Sequence[str] | None = None,
    ) -> Reclassified:
        """File a medium into a non-medium directory, recording where it came from (« Ce n'est pas un média »).

        THE JOURNEY THAT WAITS ON THE FOLDER WAITS FOR THIS ANSWER: it ends with it, its request searched again
        without that release, and the decision it asked is dismissed. The torrent and what it owes its tracker stay.
        While other journeys use the folder, the files of the journey named go alone, under its release's name.

        Args:
            actor: Who asks.
            media_id: The medium.
            destination: The label of a directory :meth:`destinations` lists.
            dismiss: Dismisses the decision waiting on a folder (``DecisionService.dismiss_waiting_on``).
            journey_id: The journey said to be no medium, if one is named.
            journeys: Every journey of the folder, when it is said whole to be no medium, as the person was shown them.

        Returns:
            The directory, and the medium's id there.

        Raises:
            StagedMediumNotFound: No staged folder has that id.
            UnknownDestination: No listed directory has that label.
            StagedMediumChanged: Several journeys use the folder and none is named, the one named does not use it any
                more, those named are not exactly those that use it, or no file is surely its own: nothing moved.
            PlaceTaken: The directory holds a folder of that name, or the medium is already there.
            InTunnel: A tunnel carrying it runs: nothing moved.
            WriterRunning: A run or another writer is at work, or the item is held: nothing moved.
            OutsideSandbox: In a sandbox, the folder or the destination is outside its roots.
            StagingMoveFailed: The move failed: its record is dropped and its journeys are as they were, unless the
                whole copy reached the target; what remains then waits for a person.
            AppForbidden: ``right.missing``, ``instance.forbidden_write`` or ``instance.read_only``.
        """
        staged = self._find(media_id)
        entry = next((one for one in self._destination_entries() if one.name == destination), None)
        if entry is None:
            raise UnknownDestination(f"no staging destination {destination!r}")
        act = f"reclassification of staged medium {media_id}"
        # WHAT WOULD REFUSE IT ANYWAY IS SAID FIRST: a journey at work makes it wait, and is stopped for it.
        alone = self._touched(actor, staged.folder, journey_id, journeys)
        self._refuse_others(actor, staged.folder, alone)
        root = staging_path(self._config, entry)
        if alone is None and (root / staged.folder.name).exists():
            raise PlaceTaken(f"{folder_name(entry)} already holds a folder of that name")
        self._guard(staged.folder, root / staged.folder.name)
        if alone is not None:
            self._own_to_file(staged.folder, root / release_home(alone[0], staged.folder).name, alone[0])
        self._refuse_if_run(staged.folder, act)
        with self._claimed(staged.folder, "reclassification"):
            mine = self._acting(staged.folder, journey_id, journeys)
            # UNDER ITS RELEASE'S NAME: the folder's own is left to the journey that will take it whole.
            target = root / (staged.folder if mine is None else release_home(mine, staged.folder)).name
            if mine is not None:
                new_id = self._file_own_away(actor, staged.folder, target, media_id, mine, dismiss)
            else:
                new_id = self._file_away(actor, staged.folder, target, media_id, act, dismiss)
        log.info("app.tunnels.staging.reclassified", media_id=media_id, destination=destination)
        return Reclassified(destination=destination, media_id=new_id)

    def _file_away(
        self,
        actor: Actor,
        folder: Path,
        target: Path,
        media_id: str,
        act: str,
        dismiss: Callable[[Actor, Path], bool] | None,
    ) -> str:
        """Move a held folder out of the medium directories, its journeys ended and the move recorded.

        Args:
            actor: Who asks.
            folder: The folder, held.
            target: Its place.
            media_id: The medium.
            act: What is done, for the error.
            dismiss: Dismisses the decision waiting on a folder.

        Returns:
            The medium's id at its new place.

        Raises:
            InTunnel: A tunnel carrying it runs: nothing moved.
            StagingMoveFailed: The move failed.
        """
        new_id = media_id_for(target.relative_to(self._config.paths.staging_dir).as_posix())
        # The move goes on to the medium the records put here; any other folder is a medium of its own.
        previous = self._store.tunnels.reclassification_to(str(folder))
        medium = uuid.uuid4().hex if previous is None else previous.medium
        question = None if dismiss is None else DecisionRecords(self._config.app_db_path).of_folder(folder)
        # The rows first: a medium moved with no record of where it came from could never be put back.
        with self._store.immediate():
            # The first move out of a held name takes the held folder away; a later one is another folder's.
            held = self._held_at(folder)
            taken = [one for one in self._store.tunnels.on_staging_path(str(folder)) if one.holds_set_aside]
            if held is not None and held.folder_taken_by is None and all(one.id != held.id for one in taken):
                taken.append(held)
            try:
                claim = self._claim(folder, lambda one: one.carries_staged_folder)
            except JourneyRunning as exc:
                raise InTunnel(f"{act} refused: {exc}") from exc
            # A folder left as it is still holds its request: it goes, and the request with it.
            left = [one for one in taken if one.set_aside]
            before = Before(
                journeys={one.id: (one.state is TunnelState.BLOCKED, _in_its_stay(one)) for one in claim.journeys},
                asked=tuple(one.uid for one in claim.requests),
                requests=self._tunnels.requests_of([*claim.journeys, *left]),
                question=question is not None and question.status == "pending",
                moving="away",
                folder_id=_folder_id(folder),
            )
            self._store.tunnels.record_reclassification(
                Reclassification(
                    medium=medium,
                    media_id=new_id,
                    from_path=str(folder),
                    to_path=str(target),
                    at=self._now(),
                    before_json=before.to_json(),
                )
            )
            for one in taken:
                one.folder_taken(medium, self._now())
                self._store.tunnels.save(one)
        try:
            self._move(folder, target, media_id)
        except StagingMoveFailed as exc:
            # A failed removal of the source leaves the whole copy at the target: its records stay, and what remains
            # here waits for a person, its journeys blocked. Any other failure leaves the folder whole where it is.
            if isinstance(exc, SourceNotRemoved):
                self._grabs.move_path(str(folder), str(target))
                self._settle(media_id, lambda: self._mark_moving(target, None))
            else:
                self._settle(media_id, lambda: self._give_back(claim))
                with self._store.immediate():
                    self._store.tunnels.undo_reclassification(medium)
                    for one in taken:
                        one.folder_returned(self._now())
                        self._store.tunnels.save(one)
            raise
        self._end_filing(actor, folder, target, media_id, claim, left, before, medium, dismiss)
        return new_id

    def _end_filing(
        self,
        actor: Actor,
        folder: Path,
        target: Path,
        media_id: str,
        claim: _Claim,
        left: Sequence[Tunnel],
        before: Before,
        medium: str,
        dismiss: Callable[[Actor, Path], bool] | None,
    ) -> None:
        """Make the writes that follow a whole folder filed away, each of which may have been made already.

        Args:
            actor: Who asks.
            folder: The folder, where it was.
            target: Where it is.
            media_id: The medium.
            claim: The journeys still to end, as they stood.
            left: The journeys a person had left as they are, whose folder went.
            before: What the act ends.
            medium: The medium its record names.
            dismiss: Dismisses the decision waiting on a folder.
        """
        writes: list[Callable[[], object]] = [lambda: self._grabs.move_path(str(folder), str(target))]
        if before.journeys or left:
            writes = [
                lambda: self._end_away(actor, claim, medium),
                *(partial(self._tunnels.give_up_release, one) for one in left),
                lambda: self._grabs.end_replacements(str(folder)),
                *writes,
            ]
        if dismiss is not None:
            writes.append(lambda: dismiss(actor, folder))
        # LAST: until then, the next start makes them again.
        self._settle(media_id, *writes, lambda: self._mark_moving(target, None))

    def _mark_moving(self, target: Path, moving: Literal["away", "back"] | None, folder_id: int | None = None) -> None:
        """Write on the last move into a folder what is under way on it, or that nothing is any more.

        Args:
            target: The folder; one no record names is left alone.
            moving: What is.
            folder_id: What the disk knows the folder by, when it goes back whole.
        """
        with self._store.immediate():
            record = self._store.tunnels.reclassification_to(str(target))
            if record is None or (Before.of(record).moving, Before.of(record).folder_id) == (moving, folder_id):
                return
            self._store.tunnels.undo_reclassification(record.medium)
            marked = replace(Before.of(record), moving=moving, folder_id=folder_id)
            self._store.tunnels.record_reclassification(replace(record, before_json=marked.to_json()))

    def _own_to_file(
        self, folder: Path, target: Path, mine: Tunnel
    ) -> tuple[OwnFiles, Reclassification | None, list[str]]:
        """Read what one journey's own files would move to a place, refused when nothing can go there.

        ASKED BEFORE ANYTHING IS STOPPED TOO: a filing that cannot be done never costs a neighbour its work.

        Args:
            folder: The folder, which others use.
            target: The place of its files.
            mine: The journey.

        Returns:
            Its files; its own record of that place, this very act cut short or what an undo left there; the files
            that record names and that are there.

        Raises:
            StagedMediumChanged: No file is surely the journey's.
            PlaceTaken: Something else has that place, or that of one of its files.
        """
        own = self._own(folder, mine)
        there = self._store.tunnels.reclassification_to(str(target))
        earlier = there if there and there.from_path == str(folder) and Before.of(there).part_of == mine.id else None
        known = Before() if earlier is None else Before.of(earlier)
        went = [one for one in known.files if os.path.lexists(target / one)]
        cut_short = earlier is not None and not known.rest
        if own is None or not (own.going or (cut_short and went)):
            raise StagedMediumChanged(f"no file of {folder.name!r} is surely of tunnel {mine.id}")
        if (target.exists() and earlier is None) or any(os.path.lexists(target / one) for one in own.going):
            raise PlaceTaken(f"{target.parent.name} already holds a folder of that name, or a file of these")
        return own, earlier, went

    def _file_own_away(
        self,
        actor: Actor,
        folder: Path,
        target: Path,
        media_id: str,
        mine: Tunnel,
        dismiss: Callable[[Actor, Path], bool] | None,
    ) -> str:
        """Move one journey's own files out of a folder others use, that journey ended and the move recorded.

        CUT SHORT, some files are at each place under the record written first: the same act takes the rest, if any is
        left, and its undo brings back what went. FILED AGAIN after an undo that could not bring everything back, the
        record of what stayed gives way to a whole one, of those files and these.

        Args:
            actor: Who asks.
            folder: The folder, held.
            target: The place of its files.
            media_id: The medium.
            mine: The journey.
            dismiss: Dismisses the decision waiting on a folder.

        Returns:
            The id of what was filed, at its new place.

        Raises:
            StagedMediumChanged: No file is surely the journey's.
            PlaceTaken: Something else has that place, or that of one of its files.
            InTunnel: A journey of the folder runs, which reads or moves it whole: nothing moved.
            StagingMoveFailed: A file could not be moved.
        """
        own, earlier, went = self._own_to_file(folder, target, mine)
        known = Before() if earlier is None else Before.of(earlier)
        cut_short = earlier is not None and not known.rest
        new_id = media_id_for(target.relative_to(self._config.paths.staging_dir).as_posix())
        with self._store.immediate():
            waits = [one for one in self._using(folder) if one.block_reason is BlockReason.IDENTITY_PENDING]
            try:
                claim = self._claim(folder, lambda one: one.id == mine.id)
            except JourneyRunning as exc:
                raise InTunnel(f"reclassification of tunnel {mine.id} refused: {exc}") from exc
            files = tuple(sorted({*went, *(one.as_posix() for one in own.going)}))
            if cut_short:
                before = replace(known, files=files, moving=None)
            else:
                asked = None if dismiss is None else DecisionRecords(self._config.app_db_path).of_folder(folder)
                before = Before(
                    journeys={
                        one.id: (one.state is TunnelState.BLOCKED, _in_its_stay(one))
                        for one in claim.journeys
                        if one.carries_staged_folder
                    },
                    asked=tuple(one.uid for one in claim.requests),
                    requests=self._tunnels.requests_of(claim.journeys),
                    # THE FOLDER'S ONE QUESTION is left to a neighbour that waits on it too.
                    question=asked is not None
                    and asked.status == "pending"
                    and all(one.id == mine.id for one in waits),
                    part_of=mine.id,
                    files=files,
                )
            medium = uuid.uuid4().hex if earlier is None else earlier.medium
            if earlier is not None:
                self._store.tunnels.undo_reclassification(medium)
            self._store.tunnels.record_reclassification(
                Reclassification(
                    medium=medium,
                    media_id=new_id,
                    from_path=str(folder),
                    to_path=str(target),
                    at=self._now(),
                    before_json=before.to_json(),
                )
            )
        try:
            self._move_files(own.going, folder, target)
        except _NothingMoved as exc:
            with self._store.immediate():
                self._store.tunnels.undo_reclassification(medium)
                if earlier is not None:
                    self._store.tunnels.record_reclassification(earlier)
                self._give_back(claim)
            raise StagingMoveFailed(f"filing of tunnel {mine.id} failed, nothing moved") from exc
        self._drop_emptied_below(folder)
        release = mine.info_hash
        self._settle(
            media_id,
            lambda: self._end_alone(actor, claim, mine.id, taken_with=medium),
            *([] if mine.carries_staged_folder else [lambda: self._tunnels.give_up_release(mine)]),
            *([] if release is None else [lambda: self._grabs.move_release(release, str(target))]),
            lambda: self._grabs.end_replacements(str(target)),
            *([lambda: dismiss(actor, folder)] if before.question and dismiss is not None else []),
        )
        return new_id

    def cut_filings(self) -> list[Reclassification]:
        """The moves that no end was written of, by the store alone: the disk is not read.

        One that says what is under way was cut short, or is at it. So is the filing of one journey's files whose
        journey still names the folder: ended, it does no more.

        Returns:
            Them.
        """
        found = []
        for record in self._store.tunnels.reclassifications():
            before = Before.of(record)
            if before.moving is not None:
                found.append(record)
                continue
            mine = None if before.part_of is None or before.rest else self._store.tunnels.get(TunnelId(before.part_of))
            if mine is not None and mine.staging_path == record.from_path and on_its_folder(mine):
                found.append(record)
        return found

    @requires("reclassifyStagedMedia")
    def settle_cut_filings(
        self,
        actor: Actor,
        dismiss: Callable[[Actor, Path], bool] | None = None,
        ask_again: Callable[[Path], None] | None = None,
    ) -> int:
        """End the filings cut short once their last file was at its place, as the same act asked again does.

        ONLY THE WRITES ARE LEFT TO MAKE: no file is filed here. One cut before its last file, one of whose files is at
        both places or at none, or whose folder cannot be read, is left as it is for a person.

        AN UNDO GOES TO ITS END, its files included (:meth:`_settle_undo`): half made, its request is searched again
        while its files are back, and a second copy is downloaded.

        Args:
            actor: The system.
            dismiss: Dismisses the decision waiting on a folder.
            ask_again: Asks again the question closed on a folder.

        Returns:
            How many were ended.
        """
        ended = 0
        for found in self.cut_filings():
            folder, target = Path(found.from_path), Path(found.to_path)
            moving = Before.of(found).moving
            try:
                self._guard(folder, target)
                if moving == "back":
                    done = self._settle_undo(actor, found, dismiss, ask_again)
                elif moving == "away":
                    done = self._settle_whole(actor, found, dismiss)
                else:
                    done = self._settle_own(actor, found, dismiss)
            except (WriterRunning, JourneyRunning, InTunnel):
                continue  # its process is at it, or a writer or a journey is at work
            except Exception:  # the supervisor looks again at each of its cycles
                log.warning("app.tunnels.staging.cut_filing_unsettled", folder=str(folder), exc_info=True)
                continue
            if done:
                ended += 1
                log.info(
                    "app.tunnels.staging.cut_filing_ended",
                    folder=str(folder),
                    target=str(target),
                    undone=moving == "back",
                )
        return ended

    def _settle_own(self, actor: Actor, found: Reclassification, dismiss: Callable[[Actor, Path], bool] | None) -> bool:
        """End the filing of one journey's files cut short after its last one.

        Args:
            actor: The system.
            found: Its record.
            dismiss: Dismisses the decision waiting on a folder.

        Returns:
            Whether it was ended; not while the disk leaves a doubt.

        Raises:
            WriterRunning: Its process is at it, or a writer is at work.
        """
        folder, target = Path(found.from_path), Path(found.to_path)
        with self._claimed(folder, "end of a filing"):
            # READ AGAIN UNDER ITS LOCK: its process may have ended it between the two.
            record = next((one for one in self.cut_filings() if one.medium == found.medium), None)
            if record is None or record != self._store.tunnels.reclassification_to(str(target)):
                return False
            before = Before.of(record)
            mine = self._store.tunnels.get(TunnelId(before.part_of or ""))
            own = None if mine is None else self._own(folder, mine)
            if mine is None or own is None or own.going or not before.files:
                return False
            if any(os.path.lexists(folder / one) or not os.path.lexists(target / one) for one in before.files):
                return False
            media_id = media_id_for(folder.relative_to(self._config.paths.staging_dir).as_posix())
            self._file_own_away(actor, folder, target, media_id, mine, dismiss)
        return True

    def _still_marked(self, found: Reclassification) -> bool:
        """Say whether a move found cut short still is, read again under its lock.

        Args:
            found: The move, as it was found.

        Returns:
            Whether its record stands as it was.
        """
        return found == self._store.tunnels.reclassification_to(found.to_path)

    def _refuse_if_ended(self, record: Reclassification) -> None:
        """Refuse to undo a move that another process undid meanwhile, read again once its folder is held.

        Done a second time, its requests would stand again over what happened since.

        Args:
            record: The move, as it was read before.

        Raises:
            NotReclassified: Its record went, or is another move's.
        """
        if not self._still_marked(record):
            raise NotReclassified(f"{Path(record.to_path).name!r} was put back meanwhile")

    def _settle_whole(
        self, actor: Actor, found: Reclassification, dismiss: Callable[[Actor, Path], bool] | None
    ) -> bool:
        """End the filing of a whole folder cut short: its writes once it is at its place, else its record goes.

        Args:
            actor: The system.
            found: Its record.
            dismiss: Dismisses the decision waiting on a folder.

        Returns:
            Whether it was ended; not while the disk says neither.

        Raises:
            WriterRunning: Its process is at it, or a writer is at work.
            JourneyRunning: A journey runs on the folder.
        """
        folder, target = Path(found.from_path), Path(found.to_path)
        with self._claimed(folder, "end of a filing"):
            here, there = os.path.lexists(folder), os.path.lexists(target)
            if not self._still_marked(found) or here == there:
                return False
            held = [one for one in self._store.tunnels.on_staging_path(str(folder)) if one.folder_taken_by]
            mine = [one for one in held if one.folder_taken_by == found.medium]
            if here and _folder_id(folder) != Before.of(found).folder_id:
                return False  # another folder came at its name, and it was taken elsewhere: a person's doing
            if here:
                # It never left: its journeys, stopped for it, wait for a person who may ask again.
                with self._store.immediate():
                    self._store.tunnels.undo_reclassification(found.medium)
                    for one in mine:
                        one.folder_returned(self._now())
                        self._store.tunnels.save(one)
                return True
            claim = self._claim(folder, lambda one: one.carries_staged_folder)
            left = [one for one in mine if one.set_aside]
            media_id = media_id_for(folder.relative_to(self._config.paths.staging_dir).as_posix())
            self._end_filing(actor, folder, target, media_id, claim, left, Before.of(found), found.medium, dismiss)
            return True

    def _settle_undo(
        self,
        actor: Actor,
        found: Reclassification,
        dismiss: Callable[[Actor, Path], bool] | None,
        ask_again: Callable[[Path], None] | None,
    ) -> bool:
        """Take an undo cut short to its end, as its person asked; one the disk refuses is left to be asked again.

        Args:
            actor: The system.
            found: The record of the move it undoes.
            dismiss: Dismisses the decision waiting on a folder.
            ask_again: Asks again the question closed on a folder.

        Returns:
            Whether it was ended; not while the staging cannot be read.

        Raises:
            WriterRunning: Its process is at it, or a writer is at work.
            InTunnel: A journey runs on what it moves.
        """
        origin, filed, before = Path(found.from_path), Path(found.to_path), Before.of(found)
        if not origin.parent.is_dir() or not filed.parent.is_dir():
            return False
        try:
            if before.part_of is not None:
                self._restore_own(actor, filed, found, before, ask_again, dismiss)
                return True
            with self._claimed(filed, "end of an undo"):
                if not self._still_marked(found):
                    return False
                standing = [one for one in (origin, filed) if os.path.lexists(one)]
                # ANOTHER FOLDER at either place, or one at each: a person was there since, and nothing is moved.
                if len(standing) > 1 or any(_folder_id(one) != before.folder_id for one in standing):
                    raise PlaceTaken(f"another folder came where {filed.name!r} was or goes back")
                self._put_back_whole(actor, filed, found, ask_again, dismiss)
                return True
        except (PlaceTaken, NotReclassified, StagingMoveFailed) as refused:
            log.warning("app.tunnels.staging.cut_undo_given_up", folder=str(filed), error=str(refused))
            # NOT ANOTHER MOVE'S MARK: its process may have ended this one, and a person filed the folder away again.
            if (now := self._store.tunnels.reclassification_to(str(filed))) is not None and (now.medium, now.at) == (
                found.medium,
                found.at,
            ):
                self._mark_moving(filed, None)
            return False

    def _move_files(self, files: Sequence[Path], source: Path, target: Path) -> None:
        """Move files from a staged folder to another, each keeping its place below it, onto nothing: all or none.

        Args:
            files: Them, by path below the folder, in order.
            source: The folder they are in.
            target: The folder they go to.

        Raises:
            _NothingMoved: One could not be moved, and those before it are back.
            StagingMoveFailed: One could not be moved, nor one of those before it back: some are on each side.
        """
        moved: list[Path] = []
        try:
            for one in files:
                if os.path.lexists(target / one):
                    raise FileExistsError(f"{one.name!r} has a file in its place")
                (target / one).parent.mkdir(parents=True, exist_ok=True)
                rename_folder(source / one, target / one)
                moved.append(one)
        except OSError as exc:
            log.error(
                "app.tunnels.staging.files_not_moved",
                source=str(source),
                target=str(target),
                moved=len(moved),
                error=str(exc),
            )
            try:
                for one in reversed(moved):
                    rename_folder(target / one, source / one)
            except OSError as back:
                raise StagingMoveFailed(
                    f"move of files of {source.name!r} failed: {exc.__class__.__name__}, some are at each place"
                ) from back
            self._drop_emptied_below(target)
            with contextlib.suppress(OSError):
                target.rmdir()  # refuses a folder that still holds anything
            raise _NothingMoved from exc

    @staticmethod
    def _drop_emptied_below(folder: Path) -> None:
        """Remove the folders left empty below a staged one: a show is refused for a single one.

        Args:
            folder: It, kept.
        """
        for home in [Path(base) for base, _folders, _files in os.walk(folder)]:
            drop_emptied(folder, home)

    def _end_away(self, actor: Actor, claim: _Claim, medium: str) -> None:
        """End the journeys of a folder said to be no medium, those the folder can be put back to kept for it.

        Args:
            actor: Who asks.
            claim: The journeys, as they stood.
            medium: The medium the records moved.
        """
        with self._store.immediate():
            self._end_claimed(actor, claim)
            for journey in claim.journeys:
                ended = self._store.tunnels.get(journey.id)
                # Ended under its identity, it holds the folder: taken away with it, never seen as gone.
                if ended is not None and ended.holds_set_aside:
                    ended.folder_taken(medium, self._now())
                    self._store.tunnels.save(ended)

    @requires("restoreReclassifiedMedia")
    def restore(
        self,
        actor: Actor,
        media_id: str,
        ask_again: Callable[[Path], None] | None = None,
        dismiss: Callable[[Actor, Path], bool] | None = None,
    ) -> Restored:
        """Put a reclassified medium back where it came from.

        THE STATE FROM BEFORE THE ACT IS BACK, whatever its journeys had stopped on, from what the act recorded: each
        waits as it waited, its question asked and its request holding its release. A request that took another
        release meanwhile keeps it. One journey's files, taken out of a folder others use, come back into it one by one,
        never over a file that came since.

        A JOURNEY OPENED WHERE IT WAS FILED WAITS ON A FOLDER THAT GOES: it ends with it, and the decision it asked
        is dismissed, as :meth:`reclassify` does of the one it finds.

        Args:
            actor: Who asks.
            media_id: The medium, where it was reclassified to.
            ask_again: Asks again the question closed on a folder (``DecisionService.ask_again``).
            dismiss: Dismisses the decision waiting on a folder (``DecisionService.dismiss_waiting_on``).

        Returns:
            Its id where it is back, and the files that could not come back.

        Raises:
            StagedMediumNotFound: No staged folder has that id.
            NotReclassified: It was never moved by hand.
            InTunnel: A tunnel carrying it where it is now runs: nothing moved.
            WriterRunning: A run or another writer is at work, or the item is held: nothing moved.
            PlaceTaken: A folder now holds its old place, or another file that of each of its videos: nothing moves,
                the record stays.
            OutsideSandbox: In a sandbox, the folder or its origin is outside its roots.
            StagingMoveFailed: The move failed.
            AppForbidden: ``right.missing``, ``instance.forbidden_write`` or ``instance.read_only``.
        """
        staged = self._find(media_id)
        record = self._store.tunnels.reclassification_to(str(staged.folder))
        if record is None:
            raise NotReclassified(f"staged medium {media_id} was never reclassified")
        act = f"restore of staged medium {media_id}"
        origin, before = Path(record.from_path), Before.of(record)
        if before.part_of is not None:
            return self._restore_own(actor, staged.folder, record, before, ask_again, dismiss)
        ended = self._ended_by(record)
        # Their requests and their question change with it, as they did with the act.
        opened = self._journeys_on(staged.folder)
        self._refuse_others(actor, staged.folder, [*ended, *opened])
        if origin.exists():
            raise PlaceTaken(f"the place staged medium {media_id} came from is taken")
        self._guard(staged.folder, origin)
        # LAST: a journey at work makes it wait, and is stopped for it.
        self._refuse_if_run(staged.folder, act)
        with self._claimed(staged.folder, "restore"):
            self._refuse_if_ended(record)
            self._put_back_whole(actor, staged.folder, record, ask_again, dismiss)
        log.info("app.tunnels.staging.restored", media_id=media_id, account_id=actor.account_id)
        return Restored(media_id=media_id_for(origin.relative_to(self._config.paths.staging_dir).as_posix()))

    def _ended_by(self, record: Reclassification) -> list[Tunnel]:
        """The journeys the filing of a whole folder ended, or took the folder of.

        Args:
            record: The move.

        Returns:
            Them, as they are now.
        """
        journeys = Before.of(record).journeys
        return [
            one
            for one in self._store.tunnels.on_staging_path(record.from_path)
            if one.id in journeys or (one.folder_taken_by == record.medium and one.folder_left_at is None)
        ]

    def _put_back_whole(
        self,
        actor: Actor,
        filed: Path,
        record: Reclassification,
        ask_again: Callable[[Path], None] | None,
        dismiss: Callable[[Actor, Path], bool] | None,
    ) -> None:
        """Put a whole folder back where it came from, and everything as it stood before it left.

        DONE AGAIN, IT GOES ON FROM WHERE IT WAS STOPPED: a folder back already is not moved, and each write may have
        been made.

        Args:
            actor: Who asks.
            filed: Where it was filed, held.
            record: The move that put it there.
            ask_again: Asks again the question closed on a folder.
            dismiss: Dismisses the decision waiting on a folder.

        Raises:
            InTunnel: A tunnel carrying it where it is now runs: nothing moved.
            NotReclassified: It is at neither place.
            StagingMoveFailed: The move failed.
        """
        origin, before, media_id = Path(record.from_path), Before.of(record), record.media_id
        if not os.path.lexists(filed) and not os.path.lexists(origin):
            raise NotReclassified(f"{filed.name!r} is neither where it was filed nor where it came from")
        # Each journey that ended or that holds the folder, before any write changes what says so.
        ended = self._ended_by(record)
        claim = self._claim_for_move(filed, f"restore of staged medium {media_id}")
        if os.path.lexists(filed):
            self._mark_moving(filed, "back", _folder_id(filed))
            try:
                self._move(filed, origin, media_id)
            except StagingMoveFailed as exc:
                # A whole copy is back, its source not removed: what remains waits for a person, its journeys blocked.
                gives_back = [] if isinstance(exc, SourceNotRemoved) else [lambda: self._give_back(claim)]
                self._settle(media_id, *gives_back, lambda: self._mark_moving(filed, None))
                raise
            # A copy on another filesystem is another folder to the disk: it is known by its own number from here.
            self._mark_moving(filed, "back", _folder_id(origin))
        self._end_moved(actor, filed, media_id, claim, dismiss)
        # Before the store's write: the folder is back whether or not the store records it. The request first of
        # all: until it holds its release again, a search may take a second copy.
        self._tunnels.stand_again(before.requests)
        self._grabs.move_path(str(filed), str(origin))
        if before.question and ask_again is not None:
            self._settle(media_id, lambda: ask_again(origin))
        # THE RECORD GOES LAST: until then, the next start does all of it again.
        self._back_as_before(record, before, ended)
        self._settle(media_id)

    def _restore_own(
        self,
        actor: Actor,
        filed: Path,
        record: Reclassification,
        before: Before,
        ask_again: Callable[[Path], None] | None,
        dismiss: Callable[[Actor, Path], bool] | None,
    ) -> Restored:
        """Put one journey's files back into the folder it shared, wherever nothing took their place.

        THE FILES OF A VIDEO THAT STAYS stay with it: beside the video that took its place, they would pass for its own.
        What stays keeps its record, to be put back once its place is free.

        Args:
            actor: Who asks.
            filed: Where the files are.
            record: The move that put them there.
            before: What it ended.
            ask_again: Asks again the question closed on a folder.
            dismiss: Dismisses the decision waiting on a folder.

        Returns:
            The id of the folder, and the files that stay.

        Raises:
            NotReclassified: None of them is there any more.
            PlaceTaken: Another file has the place of each of its videos.
            OutsideSandbox: In a sandbox, a folder is outside its roots.
            WriterRunning: A writer is at work, a journey runs on the folder, or one of the two is held: nothing moved.
            StagingMoveFailed: A file could not be moved.
        """
        origin = Path(record.from_path)
        mine = self._store.tunnels.get(TunnelId(before.part_of or ""))
        opened = self._journeys_on(filed)
        self._refuse_others(actor, filed, [*opened, *([] if mine is None else [mine])])
        self._guard(filed, origin)
        act = f"restore of {filed.name!r}"
        self._to_put_back(filed, origin, before)
        # LAST: a journey at work makes it wait, and is stopped for it.
        self._refuse_if_run(filed, act)
        with self._claimed(filed, "restore"), self._claimed(origin, "restore"):
            self._refuse_if_ended(record)
            for one in self._journeys_on(origin):
                if runs(one, self._store.runs.open_for_tunnel(one.id)):
                    raise WriterRunning(f"restore into {origin.name!r} refused: tunnel {one.id} runs on it")
            there, kept = self._to_put_back(filed, origin, before)
            claim = self._claim_for_move(filed, act)
            self._mark_moving(filed, "back")
            try:
                self._move_files([one for one in there if one not in kept], filed, origin)
            except StagingMoveFailed:
                self._mark_moving(filed, None)
                raise
            except _NothingMoved as exc:
                self._settle(record.media_id, lambda: self._give_back(claim), lambda: self._mark_moving(filed, None))
                raise StagingMoveFailed(f"restore of {filed.name!r} failed, nothing moved") from exc
            if any(not one.is_dir() for one in filed.rglob("*")):
                # Something stays there: a journey opened on that folder has it still.
                self._settle(record.media_id, lambda: self._give_back(claim))
            else:
                self._end_moved(actor, filed, record.media_id, claim, dismiss)
            # The request first of all: until it holds its release again, a search may take a second copy.
            self._tunnels.stand_again(before.requests)
            if not before.rest and mine is not None and mine.info_hash is not None:
                self._grabs.move_release(mine.info_hash, str(origin))
            ended = mine is not None and (mine.id in before.journeys or mine.folder_taken_by == record.medium)
            left = tuple(sorted(one.as_posix() for one in kept))
            self._drop_emptied_below(filed)
            with contextlib.suppress(OSError):
                filed.rmdir()  # refuses a folder that still holds anything
            if before.question and ask_again is not None:
                self._settle(record.media_id, lambda: ask_again(origin))
            # THE RECORD GOES LAST: until then, the next start does all of it again.
            with self._store.immediate():
                self._back_as_before(record, before, [mine] if mine is not None and ended else [])
                if left:
                    rest = Before(part_of=before.part_of, files=left, rest=True)
                    self._store.tunnels.record_reclassification(replace(record, before_json=rest.to_json()))
            self._settle(record.media_id)
        log.info("app.tunnels.staging.own_restored", folder=str(origin), left=len(left), account_id=actor.account_id)
        media_id = media_id_for(origin.relative_to(self._config.paths.staging_dir).as_posix())
        return Restored(media_id=media_id, left=left)

    @staticmethod
    def _to_put_back(filed: Path, origin: Path, before: Before) -> tuple[list[Path], set[Path]]:
        """What of one journey's files is to go back into the folder it shared, and what stays.

        Args:
            filed: Where the files are.
            origin: The folder they came from.
            before: What the move ended.

        Returns:
            The files still there, by path below the folder, and those of them that stay.

        Raises:
            NotReclassified: None of them is there any more.
            PlaceTaken: Another file has the place of each of its videos.
        """
        there = [one for one in map(Path, before.files) if os.path.lexists(filed / one)]
        taken = {one for one in there if os.path.lexists(origin / one)}
        videos = [one for one in there if one.suffix.lstrip(".").lower() in VIDEO_EXTENSIONS]
        if not there and not any(os.path.lexists(origin / one) for one in map(Path, before.files)):
            raise NotReclassified(f"no file {filed.name!r} was given is there any more")
        # TAKEN UP AGAIN, its other videos are back already: what stays is its rest, and no refusal.
        begun = before.moving == "back" and any(
            not os.path.lexists(filed / one) and os.path.lexists(origin / one) for one in map(Path, before.files)
        )
        if videos and taken.issuperset(videos) and not begun:
            raise PlaceTaken(f"the places of the videos of {filed.name!r} are taken")
        kept = taken | {
            one
            for one in there
            for video in taken.intersection(videos)
            if one.parent == video.parent and (after_prefix(one.name, video.stem) or "").startswith((".", "-"))
        }
        return there, kept

    def _claim_for_move(self, folder: Path, act: str) -> _Claim:
        """Claim the journeys on their way with a folder about to go back where it came from.

        Args:
            folder: The folder, held.
            act: What is done, for the error.

        Returns:
            Them, as they stood.

        Raises:
            InTunnel: One of them runs: nothing moved.
        """
        try:
            return self._claim(folder, lambda one: one.carries_staged_folder)
        except JourneyRunning as exc:
            raise InTunnel(f"{act} refused: {exc}") from exc

    def _end_moved(
        self,
        actor: Actor,
        folder: Path,
        media_id: str,
        claim: _Claim,
        dismiss: Callable[[Actor, Path], bool] | None,
    ) -> None:
        """End the journeys whose folder went back where it came from, and dismiss what they asked.

        Args:
            actor: Who asks.
            folder: The folder, where it was.
            media_id: The medium.
            claim: The journeys, as they stood.
            dismiss: Dismisses the decision waiting on a folder.
        """
        if claim.journeys:
            self._settle(
                media_id,
                lambda: self._end_claimed(actor, claim),
                *([lambda: dismiss(actor, folder)] if dismiss is not None else []),
            )

    def _back_as_before(self, record: Reclassification, before: Before, ended: Sequence[Tunnel]) -> None:
        """Forget a move undone, the journeys it had ended or taken the folder of as they stood.

        Args:
            record: The move.
            before: What it ended.
            ended: Those journeys, as they are now.
        """
        with self._store.immediate():
            self._store.tunnels.undo_reclassification(record.medium)
            back: set[TunnelId] = set()
            for one in ended:
                if one.id not in before.journeys:
                    # Only the move out of the held name undone puts the held folder back: not a step before it.
                    one.folder_returned(self._now())
                elif one.state is TunnelState.DONE and not one.filed:
                    blocked, in_its_stay = before.journeys[one.id]
                    one.put_back(blocked=blocked, waiting_inside=in_its_stay, now=self._now())
                else:
                    log.warning("app.tunnels.staging.journey_not_put_back", tunnel_id=one.id, state=one.state)
                    continue
                # A journey whose files went alone names no folder until they are back.
                one.staging_path = record.from_path
                self._store.tunnels.save(one)
                back.add(one.id)
            for uid in before.asked:
                request = self._store.runs.get(RunUid(uid))
                if (
                    request is not None
                    and request.settlement is Settlement.ABANDONED
                    and request.tunnel_job.tunnel_id in back
                ):
                    request.wait_again()
                    self._store.runs.save(request)

    @requires("readStagingDestinations")
    def destinations(self, actor: Actor) -> tuple[Destination, ...]:
        """List the directories a non-medium folder is filed into, as the configuration declares them.

        Args:
            actor: Who reads.

        Returns:
            Them, in the configuration's order.
        """
        return tuple(
            Destination(id=entry.id, name=entry.name, file_type=entry.file_type or FileType.OTHER.value)
            for entry in self._destination_entries()
        )

    @requires("readStagedMediaCopies")
    def contents(self, actor: Actor, media_id: str, journey_id: str | None = None) -> Contents:
        """Say what a staged folder holds, and whether the staging holds the only copy of any of it.

        ``keeps_files`` while the client holds the torrent ingest copied from; ``only_copy`` when
        ingest moved its files, when the torrent left the client, or for a folder dropped by hand;
        ``unknown`` when the client does not answer, when no tunnel names its torrent, when the
        tracker does not say how ingest took it, or when no journey is known to have brought a video there. Of a
        folder several journeys share, the worst of them is said.

        Args:
            actor: Who reads.
            media_id: The medium.
            journey_id: The journey whose card asks: while others use the folder, its own files alone are said.

        Returns:
            What an act on it is confirmed on.

        Raises:
            StagedFolderGone: The folder is gone.
            StagedFolderUnread: Its directory cannot be read.
            StagedMediumNotFound: No staged folder has that id.
        """
        try:
            folder = self._find(media_id).folder
        except StagedMediumNotFound as exc:
            raise self._absence(actor, media_id, self._named(media_id)) from exc
        title = _title_from_folder(folder.name)
        try:
            mine = None if journey_id is None else self._acting(folder, journey_id)
        except StagedMediumChanged as exc:
            raise StagedMediumNotFound(f"journey {journey_id} left staged medium {media_id}") from exc
        if not self._sees_all(actor, folder, None if mine is None else [mine]):
            return Contents(title, Copies.UNKNOWN, None, holds_others=True)
        if mine is not None:
            own = self._own(folder, mine)
            if own is None:
                return Contents(title, Copies.UNKNOWN, None, staying=())
            going = self._sized(folder, own.videos)
            # NAMED TO WHO SEES THEM ALL: one of them may be another account's.
            return Contents(
                label_of(title, [one.name for one in going]),
                self._copies_of(mine),
                going,
                staying=tuple(one.as_posix() for one in own.staying) if self._sees_all(actor, folder) else (),
                journeys=(mine.id,),
            )
        videos = videos_in(folder)
        names = [one.name for one in videos or ()]
        journeys = self._journeys_on(folder)
        unknown = [Copies.UNKNOWN] if unclaimed(journeys, names) else []
        return Contents(
            label_of(title, names),
            _worst([*map(self._copies_of, journeys), *unknown]),
            videos,
            journeys=tuple(one.id for one in self._using(folder)),
        )

    def _copies_of(self, tunnel: Tunnel) -> Copies:
        """Say whether the staging holds the only copy of one journey's files.

        Args:
            tunnel: The journey, which speaks for the folder.

        Returns:
            The case.
        """
        return copies_of(tunnel, self._tracker_path, self._client)

    @requires("enqueueForResolution")
    def enqueue(self, actor: Actor, media_id: str, media_kind: str | None = None) -> Enqueued:
        """File a pending decision for a medium no match identified, seeded with the providers' candidates.

        A film or a show is searched by its folder's title and year. An item of an ``other`` directory
        is placed first into the kind the operator names, as a sort would (``Sorter.reclass_item``),
        and searched under the cleaned name; once its decision is written, the medium's reclassification
        records are forgotten. Idempotent: an existing pending decision is refreshed.

        Args:
            actor: Who asks.
            media_id: The medium.
            media_kind: ``movie`` or ``tvshow``: required for an ``other`` item, ignored otherwise.

        Returns:
            The decision filed.

        Raises:
            StagedMediumNotFound: No staged folder has that id.
            NotEnqueueable: It is in the ingest's directory or a filed kind's.
            KindRequired: An ``other`` item with no kind named.
            ValueError: A kind that is neither ``movie`` nor ``tvshow``.
            LibraryUnavailable: The journal or the decisions (``app.db``) do not answer (nothing moved),
                or the decision could not be written (a reclassed item is moved back first).
            PlaceTaken: The reclassed item's place is taken: nothing moved.
            WriterRunning: A writer of the staging is alive, or the item is held: nothing moved.
            IllegalMove: The tunnel carrying an ``other`` item runs: nothing moved.
            MediumFiling: A tunnel is filing the medium: its decision is as it was.
            OutsideSandbox: In a sandbox, the item or its new place is outside its roots: nothing moved.
            StagingMoveFailed: The reclass move failed.
            AppForbidden: ``right.missing``, ``instance.forbidden_write`` or ``instance.read_only``.
        """
        # Before any move: an unsorted item reclassed with no decision to show for it is lost.
        db_path = self._config.app_db_path
        staged = self._find(media_id)
        self._refuse_filing(staged.folder)
        kind, folder, title, year = self._enqueue_target(actor, staged, media_id, media_kind, db_path)
        seeded = True
        try:
            candidates = list(self._search(kind, title, year))
        except ProviderSearchError as exc:
            log.warning("app.tunnels.staging.seed_failed", media_id=media_id, error=str(exc))
            candidates, seeded = [], False
        self._refuse_filing(folder)  # it may have begun while the providers were asked
        settled = DecisionRecords(db_path).of_folder(folder)
        decision_id = self._upsert(db_path, folder, kind, title, year, candidates)
        if decision_id is not None:
            try:
                self._refuse_filing(folder)  # or since: whether its last look saw this decision is not known
            except MediumFiling:
                self._take_back(db_path, decision_id, settled)
                raise
        if decision_id is None:
            if folder != staged.folder:
                self._move_back(folder, staged.folder, media_id)
            raise LibraryUnavailable(f"the decision of staged medium {media_id} could not be written")
        if folder != staged.folder:
            # The medium left for good: a move of its still recorded would say it can be put back.
            self._forget_medium(staged.folder)
        # The status the scrape step queues a decision with: what another screen reads its decisions again on.
        self._bus.emit(ItemProgressed(step="scrape", item=folder.name, status="queued_for_decision"))
        log.info(
            "app.tunnels.staging.enqueued",
            media_id=media_id,
            media_kind=kind,
            candidates_count=len(candidates),
            candidates_seeded=seeded,
        )
        return Enqueued(
            media_kind=kind,
            title=title,
            decision_id=str(decision_id),
            candidates_count=len(candidates),
            candidates_seeded=seeded,
        )

    def _refuse_filing(self, folder: Path) -> None:
        """Refuse a correction of a folder a tunnel is filing.

        Args:
            folder: The folder.

        Raises:
            MediumFiling: One is.
        """
        for tunnel in self._store.tunnels.on_staging_path(str(folder)):
            if is_filing(tunnel):
                raise MediumFiling(tunnel.id)

    @staticmethod
    def _take_back(db_path: Path, decision_id: int, before: DecisionRow | None) -> None:
        """Put the decision of a folder back as it stood before it was filed by hand.

        Args:
            db_path: ``app.db``, the decisions.
            decision_id: The decision.
            before: Its row then; ``None`` when there was none, which leaves the folder as it is.
        """
        from personalscraper.scraper.decision_writer import DecisionWriter, SettledRow  # noqa: PLC0415 — idem _upsert

        writer = DecisionWriter(db_path)
        if before is None:
            writer.dismiss(decision_id)
        elif before.status != "pending":
            writer.undo_reopen(
                decision_id,
                SettledRow(
                    status=before.status,
                    staging_path=before.staging_path,
                    candidates_json=before.candidates_json,
                    created_at=before.created_at,
                    resolved_at=before.resolved_at,
                    settled_by=before.settled_by,
                    resolution_json=before.resolution_json,
                    trigger=before.trigger,
                ),
            )

    def _enqueue_target(
        self, actor: Actor, staged: _Staged, media_id: str, media_kind: str | None, db_path: Path
    ) -> tuple[str, Path, str, int | None]:
        """Say what an enqueue searches and where its decision is filed; an ``other`` item reclassed first.

        Args:
            actor: Who asks.
            staged: The medium.
            media_id: Its id, for the errors.
            media_kind: The kind the operator names, for an ``other`` item.
            db_path: ``app.db``, probed before a reclass.

        Returns:
            The kind, the folder, the title and the year.

        Raises:
            NotEnqueueable: It is in the ingest's directory or a filed kind's.
            KindRequired: An ``other`` item with no kind named.
            ValueError: A kind that is neither ``movie`` nor ``tvshow``.
            LibraryUnavailable: The library does not answer: nothing moved.
        """
        file_type = staged.entry.file_type
        folder = staged.folder
        title, year = _title_from_folder(folder.name), _year_from_folder(folder.name)
        if staged.entry.role is not None or file_type in _TERMINAL_FILE_TYPES:
            raise NotEnqueueable(f"staged medium {media_id} is not one a decision resolves")
        if file_type in _MEDIA_FILE_TYPES:
            if not journal_reachable(db_path):  # nothing to file the decision in: no search is wasted on it
                raise LibraryUnavailable("the app database does not answer")
            return file_type, folder, title, year
        if media_kind is None:
            raise KindRequired(f"staged medium {media_id} is unsorted: name its kind")
        if media_kind not in _ENQUEUE_KINDS:
            raise ValueError(f"kind {media_kind!r} is neither movie nor tvshow")
        if not journal_reachable(db_path):
            raise LibraryUnavailable("the library database does not answer")
        folder = self._reclass(actor, folder, _ENQUEUE_KINDS[media_kind])
        # The sorter named the folder from its CLEANED title: the raw release name finds nothing.
        cleaned_title, cleaned_year = _title_from_folder(folder.name), _year_from_folder(folder.name)
        if cleaned_title != folder.name or cleaned_year is not None:
            title = cleaned_title
            year = cleaned_year if cleaned_year is not None else year
        return media_kind, folder, title, year

    def _upsert(
        self, db_path: Path, folder: Path, kind: str, title: str, year: int | None, candidates: list[DecisionCandidate]
    ) -> int | None:
        """File the decision, reopened: the operator's explicit ask overrides an earlier verdict.

        Args:
            db_path: ``app.db``, the decisions.
            folder: The medium's folder.
            kind: ``movie`` or ``tvshow``.
            title: The title searched.
            year: The year searched.
            candidates: What the providers found.

        Returns:
            The decision's id; ``None`` when the write failed (the writer is fail-soft).
        """
        from personalscraper.scraper.decision_writer import (  # noqa: PLC0415 — the scraper's writer
            MANUAL_TRIGGER,
            DecisionWriter,
        )

        return DecisionWriter(db_path).upsert(
            staging_path=folder,
            media_kind=kind,
            extracted_title=title,
            extracted_year=year,
            trigger=MANUAL_TRIGGER,
            candidates_json=json.dumps([one.model_dump() for one in candidates]),
            run_uid=None,
            reopen=True,
        )

    def _reclass(self, actor: Actor, folder: Path, file_type: FileType) -> Path:
        """Place an unsorted item under the writers' admission: its item lock claimed, then no writer read.

        The claim-first-then-verify of ``lock.py``, as a tunnel's: a writer admitted before the claim
        refuses the reclass, and the pipeline lane's admission backs off from the claim held, so no sweep
        runs between the dry run and the move.

        Args:
            actor: Who asks.
            folder: The item.
            file_type: The kind.

        Returns:
            Its new folder.

        Raises:
            WriterRunning: A writer is alive, or the item is held: nothing moved.
            PlaceTaken: A folder of that name is in the kind's directory.
            OutsideSandbox: In a sandbox, the item or its place is outside its roots.
            IllegalMove: The tunnel carrying it runs.
            StagingMoveFailed: The move failed.
        """
        with self._claimed(folder, "reclass"):
            return self._reclass_held(actor, folder, file_type)

    @contextmanager
    def _claimed(self, folder: Path, act: str) -> Iterator[None]:
        """Hold a staged folder's item lock while an act moves or removes it, no writer running.

        A batch run holds no tunnel on the medium it is copying: only the writer read says it is at work.

        Args:
            folder: The folder.
            act: What is done to it, for the error.

        Yields:
            Once, the lock held.

        Raises:
            WriterRunning: A writer is alive, or the item is held.
        """
        read_writer = hold.reader(self._store)
        claim = acquire_tunnel_lock(
            folder, lambda: hold.excludes(read_writer()), tunnel_locks_dir_for(Path(self._config.paths.data_dir))
        )
        if claim is None:
            raise WriterRunning(f"{act} of {folder.name!r} refused: a writer holds the staging")
        try:
            yield
        finally:
            release_tunnel_lock(claim)

    def _reclass_held(self, actor: Actor, folder: Path, file_type: FileType) -> Path:
        """Place an unsorted item as a sort would place it under the kind named, the tunnel carrying it ended.

        The sorter's place is read first by a dry run: a folder already there refuses the reclass,
        where the sort itself would replace a film's folder with no trace.

        Args:
            actor: Who asks.
            folder: The item.
            file_type: The kind.

        Returns:
            Its new folder.

        Raises:
            PlaceTaken: A folder of that name is in the kind's directory.
            OutsideSandbox: In a sandbox, the item or its place is outside its roots.
            IllegalMove: The tunnel carrying it runs.
            StagingMoveFailed: The move failed.
        """
        from personalscraper.sorter.sorter import Sorter  # noqa: PLC0415 — the sorter loads its strategies

        root = self._config.paths.staging_dir
        planned = Sorter(self._config, dry_run=True).reclass_item(folder, root, file_type)
        if planned.status == "skipped" or (planned.status == "dry-run" and planned.destination.exists()):
            raise PlaceTaken(f"a {planned.destination.name!r} folder is already in the {file_type.value} directory")
        if planned.status != "dry-run":
            raise StagingMoveFailed(f"reclass of {folder.name!r} failed: {planned.message}")
        self._guard(folder, planned.destination, staging_path(self._config, find_by_file_type(self._config, file_type)))
        self._end_tunnel(actor, folder)
        result = Sorter(self._config, dry_run=False).reclass_item(folder, root, file_type)
        if result.status == "moved":
            # The folder moved, not its media folder: a move back takes no other release's record along.
            self._grabs.move_path(str(folder), str(result.destination))
            return result.destination
        if result.status == "skipped":
            raise PlaceTaken(f"a {result.destination.name!r} folder is already in the {file_type.value} directory")
        raise StagingMoveFailed(f"reclass of {folder.name!r} failed: {result.message}")

    def _move_back(self, folder: Path, origin: Path, media_id: str) -> None:
        """Put a reclassed item back where it was, its decision not written; a failure is logged with both paths.

        Args:
            folder: Where the reclass put it.
            origin: Where it was.
            media_id: The medium, for the log.
        """
        try:
            self._move(folder, origin, media_id)
        except StagingMoveFailed as exc:
            log.error(
                "app.tunnels.staging.enqueue_stranded",
                media_id=media_id,
                folder=str(folder),
                origin=str(origin),
                error=str(exc),
            )
            return
        self._grabs.move_path(str(folder), str(origin))

    def _find(self, media_id: str) -> _Staged:
        """Find a staged medium's folder by its id, among the folders the staging holds now.

        Args:
            media_id: The id.

        Returns:
            Its folder and directory.

        Raises:
            StagedMediumNotFound: No folder has that id.
        """
        for entry, child in self._folders():
            if media_id_for(f"{folder_name(entry)}/{child.name}") == media_id:
                return _Staged(folder=child, entry=entry)
        raise StagedMediumNotFound(f"no staged medium {media_id}")

    def _folders(self) -> Iterator[tuple[StagingDirConfig, Path]]:
        """Walk every first-level folder of every staging directory; an unreadable one yields none.

        Yields:
            Each folder with its directory.
        """
        for entry in self._config.staging_dirs:
            directory = staging_path(self._config, entry)
            try:
                children = sorted(directory.iterdir())
            except OSError:
                continue
            for child in children:
                if os.path.isdir(child):  # one that cannot be looked into is none, never an error
                    yield entry, child

    def _destination_entries(self) -> list[StagingDirConfig]:
        """The staging directories of a non-medium file type: neither a film's, a show's nor the ingest's.

        Returns:
            Them, in the configuration's order.
        """
        return [
            entry
            for entry in self._config.staging_dirs
            if entry.role is None and entry.file_type not in _MEDIA_FILE_TYPES
        ]

    def _carrying(self, folder: Path) -> Tunnel | None:
        """The tunnel on its way that carries a folder.

        Args:
            folder: The folder.

        Returns:
            The latest tunnel opened on it, when it still carries a staged folder
            (:attr:`~personalscraper.app.tunnels.model.Tunnel.carries_staged_folder`); else ``None``.
        """
        tunnel = self._store.tunnels.by_staging_path(str(folder))
        return tunnel if tunnel is not None and tunnel.carries_staged_folder else None

    def _refuse_if_run(self, folder: Path, act: str) -> None:
        """Refuse a move by hand of a folder a journey is at work on; one that waits on it is what the act answers.

        Args:
            folder: The folder.
            act: What is refused, for the error.

        Raises:
            InTunnel: A tunnel carrying it runs.
        """
        for tunnel in self._store.tunnels.on_staging_path(str(folder)):
            if tunnel.carries_staged_folder and runs(tunnel, self._store.runs.open_for_tunnel(tunnel.id)):
                raise InTunnel(f"{act} refused: a running tunnel carries it")

    def _end_tunnel(self, actor: Actor, folder: Path) -> None:
        """End every tunnel carrying a folder about to leave the staging: the episodes of one show share it.

        One left on its way would climb over a folder that is gone.

        Args:
            actor: Who asks.
            folder: The folder.

        Raises:
            JourneyRunning: One of them runs: none is ended.
        """
        with self._store.immediate():
            carrying = [one for one in self._store.tunnels.on_staging_path(str(folder)) if one.carries_staged_folder]
            for tunnel in carrying:
                if runs(tunnel, self._store.runs.open_for_tunnel(tunnel.id)):
                    raise JourneyRunning(f"tunnel {tunnel.id} runs on {folder.name!r}")
            for tunnel in carrying:
                self._tunnels.abandon(actor, tunnel.id)

    def _claim(self, folder: Path, which: Callable[[Tunnel], bool] = on_its_folder) -> _Claim:
        """Block the journeys of a folder on its removal, before the first file goes.

        STILL THEIRS UNTIL THE LAST IS GONE: ended first, a journey whose removal then failed left rejected files
        nobody owned. Blocked, it files nothing and its folder can be removed again.

        Args:
            folder: The folder, held.
            which: The journeys the act ends, among those whose files are there.

        Returns:
            The journeys and their queued requests, as they stood.

        Raises:
            JourneyRunning: A journey of the folder runs, which reads or moves it whole: nothing changed.
        """
        now = self._clock()
        with self._store.immediate():
            there = [(one, self._store.runs.open_for_tunnel(one.id)) for one in self._journeys_on(folder)]
            for one, requests in there:
                if runs(one, requests):
                    raise JourneyRunning(f"tunnel {one.id} runs on {folder.name!r}")
            asked = [(one, requests) for one, requests in there if which(one)]
            going = [one for one, _requests in asked]
            queued = [request for _one, requests in asked for request in requests]
            stood = _Claim(tuple(map(copy.deepcopy, going)), tuple(map(copy.deepcopy, queued)))
            for request in queued:
                request.abandon(now)
                self._store.runs.save(request)
            for one in going:
                block_for_removal(one, folder.name, int(now))
                self._store.tunnels.save(one)
        return stood

    def _give_back(self, claim: _Claim) -> None:
        """Put the journeys of a folder that did not move back where they stood, their requests queued again.

        Args:
            claim: What was claimed.
        """
        with self._store.immediate():
            for journey in claim.journeys:
                self._store.tunnels.save(journey)
            for request in claim.requests:
                # Its row reads settled since the claim: the state it is written over.
                request.read_state = RequestState.SETTLED
                self._store.runs.save(request)

    def _end_claimed(self, actor: Actor, claim: _Claim) -> None:
        """End the journeys whose folder is gone: each as it stood before the removal, then abandoned.

        Args:
            actor: Who asks.
            claim: The journeys, as they stood.
        """
        with self._store.immediate():
            for journey in claim.journeys:
                self._store.tunnels.save(journey)
                if journey.carries_staged_folder:
                    self._tunnels.abandon(actor, journey.id)

    def _forget_medium(self, folder: Path) -> None:
        """Forget every move of the medium the records put in a folder, gone from it for good.

        A folder they put no medium in forgets nothing, whatever passed there before it. A held
        folder that medium had taken from its name is no longer kept away by it.

        Args:
            folder: The folder the medium left, where it was.
        """
        record = self._store.tunnels.reclassification_to(str(folder))
        if record is None:
            return
        with self._store.immediate():
            self._store.tunnels.forget_reclassifications(record.medium)
            for held in self._holds().values():
                if held.folder_taken_by == record.medium:
                    for tunnel in self._taken_with(held):
                        tunnel.folder_returned(self._now())
                        self._store.tunnels.save(tunnel)

    def _release_hold(self, folder: Path) -> None:
        """Record gone a held folder removed at the name it is held under: that name is held no longer.

        At that name, the folder removed is the held one unless a reclassification keeps the held one
        away (``folder_taken_by``): then this is another. A held folder removed where it was moved is
        :meth:`_release_hold_moved_away`'s.

        Args:
            folder: The folder removed, where it was.
        """
        tunnel = self._held_at(folder)
        if tunnel is not None and tunnel.folder_taken_by is None:
            self._record_folder_left(tunnel)
        # Every journey left on that folder holds it no longer, whichever tunnel was the latest on it: none is
        # taken up on a later folder of that name.
        for other in self._store.tunnels.on_staging_path(str(folder)):
            if other.holds_set_aside or left_superseded(other):
                self._record_folder_left(other)

    def _release_hold_moved_away(self, folder: Path) -> None:
        """Record gone a held folder removed where a reclassification had put it.

        The medium removed is the held one when the tunnel holding the name says it took the folder
        away (``folder_taken_by``).

        Args:
            folder: The folder removed, where it was.
        """
        record = self._store.tunnels.reclassification_to(str(folder))
        if record is None:
            return
        for held in self._holds().values():
            if held.folder_taken_by == record.medium:
                for tunnel in self._taken_with(held):
                    self._record_folder_left(tunnel)

    def _taken_with(self, held: Tunnel) -> list[Tunnel]:
        """The tunnels whose folder a reclassification took away with *held*, itself among them.

        Args:
            held: The tunnel holding the name, its folder taken away.

        Returns:
            Them.
        """
        return [
            one
            for one in self._store.tunnels.on_staging_path(str(held.staging_path))
            if one.folder_taken_by == held.folder_taken_by and one.folder_left_at is None
        ]

    def _holds(self) -> dict[str, Tunnel]:
        """The folders the closed tunnels hold now.

        Returns:
            By ``mediaId``, the tunnel holding each.
        """
        return ended_holds(self._store.tunnels.listed(), self._config.paths.staging_dir)

    def _held_at(self, folder: Path) -> Tunnel | None:
        """The closed tunnel holding a folder's name.

        Args:
            folder: The folder.

        Returns:
            That tunnel, whether its folder is there or taken away; ``None`` when the name is not held.
        """
        return self._holds().get(staging_media_id(str(folder), self._config.paths.staging_dir))

    def _record_folder_left(self, tunnel: Tunnel) -> None:
        """Record that a closed tunnel's folder left the staging: its name is held no longer.

        Args:
            tunnel: The tunnel closed ``superseded``.
        """
        tunnel.folder_left(self._now())
        self._store.tunnels.save(tunnel)
        log.info("app.tunnels.staging.folder_left", tunnel_id=tunnel.id, staging_path=tunnel.staging_path)

    def _guard(self, *paths: Path) -> None:
        """Refuse, in a sandbox, a write or a purge outside its marked, mounted roots (a no-op in prod).

        Args:
            *paths: What the verb is about to write to or purge.

        Raises:
            OutsideSandbox: One of them is outside the roots, or its root is unmounted or unmarked.
        """
        try:
            assert_all_within_sandbox(self._config, *paths)
        except SandboxGuardError as exc:
            raise OutsideSandbox(str(exc)) from exc

    @staticmethod
    def _log_destroyed(event: str, media_id: str, journaled: bool, actor: Actor) -> None:
        """Log a destruction; one the journal does not hold is a warning, its trace lost.

        Args:
            event: The log event.
            media_id: The medium.
            journaled: Whether the journal holds it.
            actor: Who asked.
        """
        if journaled:
            log.info(event, media_id=media_id, journaled=True, account_id=actor.account_id)
        else:
            log.warning(event, media_id=media_id, journaled=False, account_id=actor.account_id)

    def _require_journal(self) -> None:
        """Refuse before destroying when the journal does not answer.

        Raises:
            JournalUnavailable: It does not.
        """
        if not self._journal.reachable():
            raise JournalUnavailable("the deletion journal is unavailable")

    def _quarantine_path(self, media_id: str) -> Path:
        """Where a medium goes in the quarantine: under its id, suffixed when the id is there already.

        Args:
            media_id: The medium.

        Returns:
            A free path.
        """
        base = self._config.paths.staging_dir / QUARANTINE_DIR
        path = base / media_id
        suffix = 1
        while path.exists():
            path = base / f"{media_id}_{suffix}"
            suffix += 1
        return path

    def _move(self, source: Path, target: Path, media_id: str) -> None:
        """Move a medium's folder to a free place; a failure never destroys its only whole copy.

        A rename first: on one filesystem nothing is copied, a failure leaves the source whole.
        Across filesystems the folder goes through the ingest's verified copy (copied aside, verified path
        by path, renamed onto the target this call claimed), and only then is its source removed. A copy
        that fails or does not verify leaves no copy behind, the source being whole: a target already in
        place is refused untouched; a removal of the source that fails keeps both, the target being the
        whole copy. Either destruction is journaled.

        Args:
            source: Where it is.
            target: Where it goes; free.
            media_id: The medium, for the error.

        Raises:
            StagingMoveFailed: The move failed; the error names where the whole copy is.
        """
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            log.error("app.tunnels.staging.target_not_created", media_id=media_id, target=str(target), error=str(exc))
            raise StagingMoveFailed(
                f"move of staged medium {media_id} failed creating its target: {exc.__class__.__name__}, "
                "nothing moved, source whole"
            ) from exc
        try:
            os.rename(source, target)
            return
        except OSError as exc:
            if exc.errno != errno.EXDEV:
                raise StagingMoveFailed(
                    f"move of staged medium {media_id} failed: {exc.__class__.__name__}, nothing moved"
                ) from exc
        try:
            # Created here, so that a target already in place is met as an error and never mistaken for a
            # partial copy of this call: only what this call created is removed below.
            target.mkdir()
        except FileExistsError as exc:
            log.error("app.tunnels.staging.target_taken", media_id=media_id, source=str(source), target=str(target))
            raise StagingMoveFailed(
                f"move of staged medium {media_id} failed: its target exists, nothing moved, source whole"
            ) from exc
        except OSError as exc:
            # Parent unwritable or gone: nothing was created, so nothing is removed and the source is whole.
            log.error(
                "app.tunnels.staging.target_not_created",
                media_id=media_id,
                source=str(source),
                target=str(target),
                error=str(exc),
            )
            raise StagingMoveFailed(
                f"move of staged medium {media_id} failed creating its target: {exc.__class__.__name__}, "
                "nothing moved, source whole"
            ) from exc
        try:
            verified = copy_verified(source, target, clone=False)
        except OSError as exc:
            self._remove_partial_copy(source, target, media_id, str(exc))
            raise StagingMoveFailed(
                f"move of staged medium {media_id} failed while copying: {exc.__class__.__name__}, source whole"
            ) from exc
        if not verified:
            self._remove_partial_copy(source, target, media_id, "copy not verified")
            raise StagingMoveFailed(f"move of staged medium {media_id} failed: its copy did not verify, source whole")
        try:
            shutil.rmtree(source)
        except OSError as exc:
            self._journal.record(source, f"Move of staged medium failed part way: whole copy at {target}")
            log.error(
                "app.tunnels.staging.source_removal_failed",
                media_id=media_id,
                source=str(source),
                target=str(target),
                error=str(exc),
            )
            raise SourceNotRemoved(
                f"move of staged medium {media_id} failed removing its source: {exc.__class__.__name__}, "
                "whole copy at its target"
            ) from exc

    def _remove_partial_copy(self, source: Path, target: Path, media_id: str, cause: str) -> None:
        """Journal and undo a copy that failed: the copy discarded its temporary, the claimed target goes too.

        Only an empty target is removed: what is in it is not this call's.

        Args:
            source: The whole source.
            target: The target this call created, empty.
            media_id: The medium, for the log.
            cause: Why the copy failed.
        """
        self._journal.record(target, f"Remove partial copy of staged medium: {source} -> {target}")
        try:
            target.rmdir()
        except OSError:
            pass
        log.error(
            "app.tunnels.staging.copy_failed",
            media_id=media_id,
            source=str(source),
            target=str(target),
            target_left=target.exists(),
            error=cause,
        )

    def _now(self) -> int:
        """The clock, in whole seconds.

        Returns:
            Now.
        """
        return int(self._clock())
