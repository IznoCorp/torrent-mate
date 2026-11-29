"""``StagedMedia``: the staged medium's verbs (K4b, DESIGN § 2.12).

``continue_`` (the tunnel's resume), ``discard`` (any staged medium into the quarantine,
journaled), ``enqueue`` (the v1 twin of v0's ``POST …/enqueue``, ``web/routes/staging.py:408-536``,
duplicated: v1 never imports ``web/``), ``delete`` (the real deletion, journaled; the staging
clone's read-only ceiling forbids it), ``reclassify`` / ``restore`` (a ``reclassification`` row of
``app.db`` holds where the medium came from), ``destinations`` (the ``staging_dirs`` of a
non-medium file type) and ``copies`` (whether the client still holds the medium's files).

A medium is named by its ``mediaId``, v0's ``media_id_for``: it is matched against the ids of the
folders the staging holds now, so no client path ever reaches the disk. A verb that moves or
removes a folder a tunnel carries ends that tunnel first, through
:meth:`TunnelService.abandon` — refused while it runs — so no worker ever finds its folder gone.
Every refusal is a domain error of this module; their wire answers are the route phase's (P20).
"""

from __future__ import annotations

import json
import re
import shutil
import sqlite3
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Final, Protocol

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.authorise import requires
from personalscraper.app.decisions.search import ProviderSearchError
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.model import RunTrigger
from personalscraper.app.supervisor.service import RunAsked
from personalscraper.app.tunnels.model import IllegalMove, Reclassification, Tunnel, TunnelState
from personalscraper.app.tunnels.read_model import media_id_for
from personalscraper.app.tunnels.service import TunnelService
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.staging import StagingDirConfig
from personalscraper.conf.staging import folder_name, staging_path
from personalscraper.core import ApiError
from personalscraper.core.media_types import FileType
from personalscraper.indexer.destructive_journal import OP_DELETE, list_recent, record_destruction
from personalscraper.ingest.tracker import IngestTracker
from personalscraper.logger import get_logger
from personalscraper.scraper.decision_candidate import DecisionCandidate

__all__ = [
    "CandidateSearch",
    "Copies",
    "Deleted",
    "Destination",
    "DestructionJournal",
    "Discarded",
    "Enqueued",
    "JournalUnavailable",
    "KindRequired",
    "LibraryJournal",
    "LibraryUnavailable",
    "NotEnqueueable",
    "NotInTunnel",
    "NotReclassified",
    "PlaceTaken",
    "Reclassified",
    "Restored",
    "StagedMedia",
    "StagedMediumNotFound",
    "StagingMoveFailed",
    "TorrentHolder",
    "UnknownDestination",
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

#: The tunnel states still on their way (a tunnel at its end carries nothing).
_OPEN: Final = frozenset({TunnelState.QUEUED, TunnelState.RUNNING, TunnelState.BLOCKED})

#: ``Title (Year)`` at the end of a folder name: v0's ``_FOLDER_YEAR_RE``.
_FOLDER_YEAR_RE: Final = re.compile(r"^(?P<title>.*?)\s*\((?P<year>\d{4})\)\s*$")

#: The tracker's ``action`` for a torrent's files ingest copied, and for those it moved.
_COPIED: Final = "copied"
_MOVED: Final = "moved"


class StagedMediumNotFound(LookupError):
    """No folder the staging holds has the ``mediaId`` asked."""


class NotEnqueueable(StagedMediumNotFound):
    """The medium is in no directory a decision resolves (the ingest's, or a filed kind's)."""


class NotInTunnel(LookupError):
    """No tunnel on its way carries the medium: there is nothing to resume."""


class NotReclassified(LookupError):
    """The medium was never moved by hand: there is nowhere to put it back."""


class UnknownDestination(LookupError):
    """The destination named is not one :meth:`StagedMedia.destinations` lists."""


class PlaceTaken(FileExistsError):
    """A folder of that name is already where the medium would go."""


class KindRequired(ValueError):
    """An unsorted item is enqueued only under the kind the operator names (``movie`` or ``tvshow``)."""


class LibraryUnavailable(RuntimeError):
    """``library.db`` is not configured, or does not answer."""


class JournalUnavailable(LibraryUnavailable):
    """The deletion journal cannot be written: nothing is destroyed without its trace."""


class StagingMoveFailed(OSError):
    """The move or the removal of a medium's folder failed on the disk."""


class Copies(StrEnum):
    """Whether the staging holds the only copy of a medium's files (``readStagedMediaCopies``)."""

    KEEPS_FILES = "keeps_files"
    ONLY_COPY = "only_copy"
    UNKNOWN = "unknown"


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
        quarantine_path: Where it was put.
        journaled: Whether the move was read back from the deletion journal.
    """

    quarantine_path: Path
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
    """

    media_id: str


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


class TorrentHolder(Protocol):
    """The slice of the download client ``copies`` reads: the torrents it holds, by hash."""

    def get_by_hashes(self, hashes: set[str]) -> Sequence[object]:
        """Answer the torrents among *hashes* the client holds.

        Args:
            hashes: The hashes asked.

        Returns:
            One torrent per hash held.

        Raises:
            ApiError: The client does not answer (``TorrentClientError``).
        """
        ...


class DestructionJournal(Protocol):
    """Where a destruction is traced before anyone may doubt it (``destructive_op`` of ``library.db``)."""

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
    """The deletion journal of ``library.db``, through the indexer's ``destructive_journal``."""

    def __init__(self, db_path: Path) -> None:
        """Bind the journal to its database.

        Args:
            db_path: ``library.db``.
        """
        self._db_path = db_path

    def reachable(self) -> bool:
        """Probe the journal's table, read-only: a missing or broken database refuses the destruction.

        Returns:
            True when ``destructive_op`` answers.
        """
        try:
            conn = sqlite3.connect(f"file:{self._db_path}?mode=ro", uri=True)
        except sqlite3.Error:
            return False
        try:
            conn.execute("SELECT 1 FROM destructive_op LIMIT 1")
        except sqlite3.Error:
            return False
        finally:
            conn.close()
        return True

    def record(self, path: Path, detail: str) -> bool:
        """Trace one deletion and look for it among the latest rows (the write is fail-soft).

        Args:
            path: What was destroyed.
            detail: What became of it; unique to the act, so an older row is never taken for it.

        Returns:
            Whether the row was read back.
        """
        record_destruction(self._db_path, op=OP_DELETE, path=str(path), actor=_JOURNAL_ACTOR, detail=detail)
        return any(
            row.get("op") == OP_DELETE
            and row.get("path") == str(path)
            and row.get("actor") == _JOURNAL_ACTOR
            and row.get("detail") == detail
            for row in list_recent(self._db_path, limit=_JOURNAL_READ_BACK)
        )


@dataclass(frozen=True, slots=True)
class _Staged:
    """A medium's folder, found by its ``mediaId``.

    Attributes:
        folder: The folder, absolute.
        entry: The staging directory it is in.
    """

    folder: Path
    entry: StagingDirConfig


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
            clock: The epoch clock.
        """
        self._config = config
        self._store = store
        self._tunnels = tunnels
        self._journal = journal
        self._search = search
        self._client = client
        self._tracker_path = tracker_path
        self._clock = clock

    @requires("continueStagedMedia")
    def continue_(self, actor: Actor, media_id: str) -> RunAsked:
        """Resume the tunnel carrying a medium (« Continuer »).

        Args:
            actor: Who asks.
            media_id: The medium.

        Returns:
            The request answering the ask; a join when the tunnel is already on its way.

        Raises:
            StagedMediumNotFound: No staged folder has that id.
            NotInTunnel: No tunnel on its way carries it.
            AppForbidden: ``right.missing``, ``instance.forbidden_write`` or ``instance.read_only``.
        """
        staged = self._find(media_id)
        tunnel = self._carrying(staged.folder)
        if tunnel is None:
            raise NotInTunnel(f"no tunnel carries staged medium {media_id}")
        return self._tunnels.resume(actor, tunnel.id, trigger=RunTrigger.WEB)

    @requires("discardStagedMedia")
    def discard(self, actor: Actor, media_id: str) -> Discarded:
        """Move any staged medium into the quarantine, journaled (« Abandonner »).

        Args:
            actor: Who asks.
            media_id: The medium.

        Returns:
            Where it was put, and whether the journal holds the move.

        Raises:
            StagedMediumNotFound: No staged folder has that id.
            JournalUnavailable: The journal does not answer: nothing moved.
            IllegalMove: The tunnel carrying it runs: nothing moved.
            StagingMoveFailed: The move failed; its tunnel, if any, has ended.
            AppForbidden: ``right.missing``, ``instance.forbidden_write`` or ``instance.read_only``.
        """
        staged = self._find(media_id)
        self._require_journal()
        self._end_tunnel(actor, staged.folder)
        quarantine = self._quarantine_path(media_id)
        self._move(staged.folder, quarantine, media_id)
        journaled = self._journal.record(staged.folder, f"Discard staged medium: {staged.folder.name} -> {quarantine}")
        self._store.tunnels.drop_reclassification(str(staged.folder))
        log.info("app.tunnels.staging.discarded", media_id=media_id, journaled=journaled, account_id=actor.account_id)
        return Discarded(quarantine_path=quarantine, journaled=journaled)

    @requires("deleteStagedMedia")
    def delete(self, actor: Actor, media_id: str) -> Deleted:
        """Remove a staged medium from the disk, journaled.

        A removal that fails part way is journaled too: some of the folder is gone.

        Args:
            actor: Who asks.
            media_id: The medium.

        Returns:
            Whether the journal holds the deletion.

        Raises:
            StagedMediumNotFound: No staged folder has that id.
            JournalUnavailable: The journal does not answer: nothing removed.
            IllegalMove: The tunnel carrying it runs: nothing removed.
            StagingMoveFailed: The removal failed part way, journaled.
            AppForbidden: ``right.missing``, ``instance.forbidden_write`` (the staging clone's
                ceiling) or ``instance.read_only``.
        """
        staged = self._find(media_id)
        self._require_journal()
        self._end_tunnel(actor, staged.folder)
        try:
            shutil.rmtree(staged.folder)
        except OSError as exc:
            self._journal.record(staged.folder, f"Delete staged medium, failed part way: {staged.folder.name}")
            raise StagingMoveFailed(f"deletion of staged medium {media_id} failed: {exc.__class__.__name__}") from exc
        journaled = self._journal.record(staged.folder, f"Delete staged medium: {staged.folder.name} at {self._now()}")
        self._store.tunnels.drop_reclassification(str(staged.folder))
        log.info("app.tunnels.staging.deleted", media_id=media_id, journaled=journaled, account_id=actor.account_id)
        return Deleted(journaled=journaled)

    @requires("reclassifyStagedMedia")
    def reclassify(self, actor: Actor, media_id: str, destination: str) -> Reclassified:
        """File a medium into a non-medium directory, recording where it came from.

        Args:
            actor: Who asks.
            media_id: The medium.
            destination: The label of a directory :meth:`destinations` lists.

        Returns:
            The directory, and the medium's id there.

        Raises:
            StagedMediumNotFound: No staged folder has that id.
            UnknownDestination: No listed directory has that label.
            PlaceTaken: The directory holds a folder of that name, or the medium is already there.
            IllegalMove: A tunnel on its way carries it.
            StagingMoveFailed: The move failed.
            AppForbidden: ``right.missing``, ``instance.forbidden_write`` or ``instance.read_only``.
        """
        staged = self._find(media_id)
        entry = next((one for one in self._destination_entries() if one.name == destination), None)
        if entry is None:
            raise UnknownDestination(f"no staging destination {destination!r}")
        if self._carrying(staged.folder) is not None:
            raise IllegalMove(f"reclassification of staged medium {media_id} refused: a tunnel carries it")
        target = staging_path(self._config, entry) / staged.folder.name
        if target.exists():
            raise PlaceTaken(f"{folder_name(entry)} already holds a folder of that name")
        self._move(staged.folder, target, media_id)
        new_id = media_id_for(f"{folder_name(entry)}/{target.name}")
        self._store.tunnels.record_reclassification(
            Reclassification(media_id=new_id, from_path=str(staged.folder), to_path=str(target), at=self._now())
        )
        log.info("app.tunnels.staging.reclassified", media_id=media_id, destination=destination)
        return Reclassified(destination=destination, media_id=new_id)

    @requires("restoreReclassifiedMedia")
    def restore(self, actor: Actor, media_id: str) -> Restored:
        """Put a reclassified medium back where it came from.

        Args:
            actor: Who asks.
            media_id: The medium, where it was reclassified to.

        Returns:
            Its id where it is back.

        Raises:
            StagedMediumNotFound: No staged folder has that id.
            NotReclassified: It was never moved by hand.
            PlaceTaken: A folder now holds its old place: nothing moves, the record stays.
            StagingMoveFailed: The move failed.
            AppForbidden: ``right.missing``, ``instance.forbidden_write`` or ``instance.read_only``.
        """
        staged = self._find(media_id)
        record = self._store.tunnels.reclassification_to(str(staged.folder))
        if record is None:
            raise NotReclassified(f"staged medium {media_id} was never reclassified")
        origin = Path(record.from_path)
        if origin.exists():
            raise PlaceTaken(f"the place staged medium {media_id} came from is taken")
        self._move(staged.folder, origin, media_id)
        self._store.tunnels.drop_reclassification(str(staged.folder))
        log.info("app.tunnels.staging.restored", media_id=media_id, account_id=actor.account_id)
        return Restored(media_id=media_id_for(origin.relative_to(self._config.paths.staging_dir).as_posix()))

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
    def copies(self, actor: Actor, media_id: str) -> Copies:
        """Say whether the staging holds the only copy of a medium's files.

        ``keeps_files`` while the client holds the torrent ingest copied from; ``only_copy`` when
        ingest moved its files, when the torrent left the client, or for a folder dropped by hand;
        ``unknown`` when the client does not answer, when no tunnel names its torrent, or when the
        tracker does not say how ingest took it.

        Args:
            actor: Who reads.
            media_id: The medium.

        Returns:
            The case.

        Raises:
            StagedMediumNotFound: No staged folder has that id.
        """
        staged = self._find(media_id)
        tunnel = self._store.tunnels.by_staging_path(str(staged.folder))
        if tunnel is None:
            return Copies.UNKNOWN
        if tunnel.info_hash is None:
            return Copies.ONLY_COPY if tunnel.wanted_id is None else Copies.UNKNOWN
        entry = IngestTracker(self._tracker_path).get_entry(tunnel.info_hash)
        action = None if entry is None else entry.get("action")
        if action == _MOVED:
            return Copies.ONLY_COPY
        if self._client is None:
            return Copies.UNKNOWN
        try:
            held = bool(self._client.get_by_hashes({tunnel.info_hash}))
        except ApiError:
            return Copies.UNKNOWN
        if not held:
            return Copies.ONLY_COPY
        return Copies.KEEPS_FILES if action == _COPIED else Copies.UNKNOWN

    @requires("enqueueForResolution")
    def enqueue(self, actor: Actor, media_id: str, media_kind: str | None = None) -> Enqueued:
        """File a pending decision for a medium no match identified, seeded with the providers' candidates.

        A film or a show is searched by its folder's title and year. An item of an ``other`` directory
        is placed first into the kind the operator names, as a sort would (``Sorter.reclass_item``),
        and searched under the cleaned name. Idempotent: an existing pending decision is refreshed.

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
            LibraryUnavailable: No ``library.db`` is configured: nothing moved.
            PlaceTaken: The reclassed item's place is taken: nothing moved.
            StagingMoveFailed: The reclass move failed.
            AppForbidden: ``right.missing``, ``instance.forbidden_write`` or ``instance.read_only``.
        """
        # Before any move: an unsorted item reclassed with no decision to show for it is lost.
        db_path = self._config.indexer.db_path
        if db_path is None:
            raise LibraryUnavailable("no library database is configured")
        staged = self._find(media_id)
        file_type = staged.entry.file_type
        folder = staged.folder
        title, year = _title_from_folder(folder.name), _year_from_folder(folder.name)
        if staged.entry.role is None and file_type in _MEDIA_FILE_TYPES:
            kind = file_type
        elif staged.entry.role is None and file_type not in _TERMINAL_FILE_TYPES:
            if media_kind is None:
                raise KindRequired(f"staged medium {media_id} is unsorted: name its kind")
            if media_kind not in _ENQUEUE_KINDS:
                raise ValueError(f"kind {media_kind!r} is neither movie nor tvshow")
            kind = media_kind
            folder = self._reclass(folder, _ENQUEUE_KINDS[media_kind])
            # The sorter named the folder from its CLEANED title: the raw release name finds nothing.
            cleaned_title, cleaned_year = _title_from_folder(folder.name), _year_from_folder(folder.name)
            if cleaned_title != folder.name or cleaned_year is not None:
                title = cleaned_title
                year = cleaned_year if cleaned_year is not None else year
        else:
            raise NotEnqueueable(f"staged medium {media_id} is not one a decision resolves")
        seeded = True
        try:
            candidates = list(self._search(kind, title, year))
        except ProviderSearchError as exc:
            log.warning("app.tunnels.staging.seed_failed", media_id=media_id, error=str(exc))
            candidates, seeded = [], False
        decision_id = self._upsert(db_path, folder, kind, title, year, candidates)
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
            decision_id=None if decision_id is None else str(decision_id),
            candidates_count=len(candidates),
            candidates_seeded=seeded,
        )

    def _upsert(
        self, db_path: Path, folder: Path, kind: str, title: str, year: int | None, candidates: list[DecisionCandidate]
    ) -> int | None:
        """File the decision, reopened: the operator's explicit ask overrides an earlier verdict.

        Args:
            db_path: ``library.db``.
            folder: The medium's folder.
            kind: ``movie`` or ``tvshow``.
            title: The title searched.
            year: The year searched.
            candidates: What the providers found.

        Returns:
            The decision's id.
        """
        from personalscraper.scraper.decision_writer import DecisionWriter  # noqa: PLC0415 — the scraper's writer

        return DecisionWriter(db_path).upsert(
            staging_path=folder,
            media_kind=kind,
            extracted_title=title,
            extracted_year=year,
            trigger="manual",
            candidates_json=json.dumps([one.model_dump() for one in candidates]),
            run_uid=None,
            reopen=True,
        )

    def _reclass(self, folder: Path, file_type: FileType) -> Path:
        """Place an unsorted item as a sort would place it under the kind named.

        Args:
            folder: The item.
            file_type: The kind.

        Returns:
            Its new folder.

        Raises:
            PlaceTaken: A folder of that name is in the kind's directory.
            StagingMoveFailed: The move failed.
        """
        from personalscraper.sorter.sorter import Sorter  # noqa: PLC0415 — the sorter loads its strategies

        result = Sorter(self._config, dry_run=False).reclass_item(folder, self._config.paths.staging_dir, file_type)
        if result.status == "moved":
            return result.destination
        if result.status == "skipped":
            raise PlaceTaken(f"a {result.destination.name!r} folder is already in the {file_type.value} directory")
        raise StagingMoveFailed(f"reclass of {folder.name!r} failed: {result.message}")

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
                if child.is_dir():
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
            The latest tunnel opened on it, when it is neither closed nor done; else ``None``.
        """
        tunnel = self._store.tunnels.by_staging_path(str(folder))
        return tunnel if tunnel is not None and tunnel.state in _OPEN else None

    def _end_tunnel(self, actor: Actor, folder: Path) -> None:
        """End the tunnel carrying a folder about to leave the staging.

        Args:
            actor: Who asks.
            folder: The folder.

        Raises:
            IllegalMove: The tunnel runs.
        """
        tunnel = self._carrying(folder)
        if tunnel is not None:
            self._tunnels.abandon(actor, tunnel.id)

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

    @staticmethod
    def _move(source: Path, target: Path, media_id: str) -> None:
        """Move a medium's folder; on failure, a half-written target is removed while the source is whole.

        Args:
            source: Where it is.
            target: Where it goes; free.
            media_id: The medium, for the error.

        Raises:
            StagingMoveFailed: The move failed.
        """
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.move(str(source), str(target))
        except OSError as exc:
            if source.exists():
                shutil.rmtree(target, ignore_errors=True)
            raise StagingMoveFailed(f"move of staged medium {media_id} failed: {exc.__class__.__name__}") from exc

    def _now(self) -> int:
        """The clock, in whole seconds.

        Returns:
            Now.
        """
        return int(self._clock())
