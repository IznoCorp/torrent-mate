"""« It is another episode »: a file the catalogue does not know, renamed with its companions as what it is.

THREE STEPS. :meth:`EpisodeCorrections.preview` says every new name, or why it cannot be done, and a fingerprint of
what it read; :meth:`EpisodeCorrections.correct` does exactly that, or refuses when anything is no longer what was
shown; :meth:`EpisodeCorrections.undo` puts every file and the NFO back.

WHAT PROTECTS A FILE, in the order it is judged, all of it under the locks of the folders it leaves and enters:

* no writer runs and nobody else holds either folder (``library.locked``; the caller queues the act);
* the plan is made again and compared with the fingerprint (``library.folders_changed``);
* the target is an episode the catalogue holds, which no file of the show covers, under names nobody bears;
* no torrent of the client, whoever's, has its content there, and a client that does not answer refuses: what is not
  known is never taken for free;
* the sandbox's own roots, outside production;
* the journal takes the intent, and ``app.db`` what an undo needs, before the first rename;
* :func:`~personalscraper.app.library.episode_moves.carry_out` never overwrites, never deletes, and puts everything
  back when a step fails.

AN ACT CUT IN THE MIDDLE is finished by the undo: ``app.db`` says it began before its first rename, and the undo
reads on the disk which files are back. What names the files (index, seeding records, NFO) follows for all of
them, since the cut may have come before it did. When the undo itself refuses for good (the video was replaced since),
:meth:`EpisodeCorrections.dismiss` closes the act: the files stay where they are, which was said, and are free again.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from contextlib import AbstractContextManager, ExitStack
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Final

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.authorise import requires
from personalscraper.app.errors import AppConflict, AppInternalError, AppNotFound, RefusalCode
from personalscraper.app.library.catalogue import catalogue_key
from personalscraper.app.library.deleting import LIBRARY_FOLDER_WAIT_S, LibraryDeletion, _DeletionPlan
from personalscraper.app.library.deletion import follow_up_plex
from personalscraper.app.library.episode_moves import (
    HalfMoved,
    NameTaken,
    Rename,
    carry_out,
    companions_of,
    may_be_video,
    nfo_for,
    nfo_of,
    same_name,
    strays_of,
    tail_of,
    taken,
)
from personalscraper.app.library.identity import Provider, parse_media_ref
from personalscraper.app.library.listing import deletable_folder, open_reader
from personalscraper.app.library.off_catalogue import OffCatalogue, ShowOfFile
from personalscraper.app.store.off_catalogue_repository import Correction
from personalscraper.conf.environment import is_sandboxed
from personalscraper.core.delete_permit import ALLOW
from personalscraper.core.identity import ItemId
from personalscraper.core.path_forms import fold_text, is_same_or_under
from personalscraper.core.sqlite import SqliteLockError
from personalscraper.indexer.db import indexer_lock
from personalscraper.indexer.destructive_journal import OP_MOVE, PARTIAL_PREFIX
from personalscraper.indexer.episode_files import EpisodeFile, FileMove, follow_moves
from personalscraper.indexer.events import LibraryEpisodesCorrected
from personalscraper.indexer.folder_identity import NfoDoubt, names_another_medium, nfo_doubt
from personalscraper.indexer.library_view import IndexItem, LibraryIndex, LibraryReader
from personalscraper.logger import get_logger
from personalscraper.naming_patterns import NamingPatterns, season_number_from_dir
from personalscraper.scraper.episode_manager import episode_file_stem, episode_name_span, may_hold_episodes

if TYPE_CHECKING:
    from personalscraper.api.torrent import TorrentItem
    from personalscraper.app.library.episode_moves import MoveJournal
    from personalscraper.app.store.store import AppStore
    from personalscraper.core.event_bus import EventBus
    from personalscraper.core.filing_port import FiledRecords

log = get_logger("app.library.episode_correction")

__all__ = [
    "CorrectionBlock",
    "CorrectionDone",
    "CorrectionPreview",
    "CorrectionView",
    "EpisodeCorrections",
    "EpisodeTarget",
    "NfoDoubt",
]

#: How long a correction stays listed, with its undo.
SHOWN_S: Final = 30 * 24 * 3600.0

#: The longest name a disk holds, in bytes.
_NAME_BYTES: Final = 255

#: What a file's name takes more while it is written (:func:`~personalscraper.io_utils.atomic_write_text`).
_WRITTEN_AS: Final = ".tmp"

#: The widest span of episodes one file is said to hold.
_MAX_SPAN: Final = 60


class CorrectionBlock(StrEnum):
    """Why a file cannot be renamed so; nothing was touched."""

    DISK_UNREACHABLE = "disk_unreachable"
    """Its disk is not mounted."""
    UNREADABLE = "unreadable"
    """A folder, or its NFO, cannot be read, or is reached through a link."""
    FILE_CHANGED = "file_changed"
    """The file on the disk is not the one the index knows."""
    REPLACED = "replaced"
    """The file corrected is not there any more, or is another one: there is nothing to put back."""
    STOPPED = "stopped"
    """A correction of this very file was cut in the middle: its undo comes first."""
    OTHER_MEDIUM = "other_medium"
    """The NFO of the show's folder names another show."""
    NAME_TOO_LONG = "name_too_long"
    """A new name is longer than a disk holds."""
    UNKNOWN_EPISODE = "unknown_episode"
    """The show's catalogue holds no such episode."""
    EPISODE_HELD = "episode_held"
    """The library holds a file of that episode already."""
    NAME_TAKEN = "name_taken"
    """A file already bears one of the names."""
    SHARED_NAME = "shared_name"
    """Another video bears the same name: whose the companions are cannot be told."""
    OTHER_DISK = "other_disk"
    """The other show has no folder on the file's disk, or several."""
    SEEDING = "seeding"
    """A torrent seeds from the file itself."""
    SEEDING_UNKNOWN = "seeding_unknown"
    """Whether one does cannot be read."""
    FAILED = "failed"
    """A step failed; everything was put back."""
    OUTSIDE_SANDBOX = "outside_sandbox"
    """The folder lies outside this environment's own roots."""


@dataclass(frozen=True, slots=True)
class EpisodeTarget:
    """What a file is said to be.

    Attributes:
        season: The season, 0 for a special.
        first: Its first episode.
        last: Its last one.
        show: ``(provider, id)`` of another show of the library; ``None`` for the same one.
    """

    season: int
    first: int
    last: int
    show: tuple[str, str] | None = None

    @property
    def numbers(self) -> range:
        """The episodes, in their season.

        Returns:
            Their numbers.
        """
        return range(self.first, self.last + 1)


@dataclass(frozen=True, slots=True)
class CorrectionPreview:
    """What a correction would do.

    Attributes:
        title: The show the file is filed under once corrected.
        episodes: The title of each episode it is said to be, ``None`` where the catalogue has none.
        folder: Where it goes: ``<category>/<show>/<season>``.
        renames: Each file's name before and after, the video first; empty when it cannot be done.
        left: The files of its episode whose video cannot be told: they stay under their name.
        rewrites_nfo: Whether its NFO is written again for the episode it becomes.
        folder_doubt: Why the NFO of the show's folder does not confirm which show it is; ``None`` when nothing
            leaves a doubt.
        folder_nfo_title: The title that NFO names, when it is another.
        block: Why it cannot be done; ``None`` when it can.
        seen: What the act gives back; empty when it cannot be done.
    """

    title: str
    episodes: tuple[str | None, ...]
    folder: str
    renames: tuple[tuple[str, str], ...] = ()
    left: tuple[str, ...] = ()
    rewrites_nfo: bool = False
    folder_doubt: NfoDoubt | None = None
    folder_nfo_title: str | None = None
    block: CorrectionBlock | None = None
    seen: str = ""


@dataclass(frozen=True, slots=True)
class CorrectionDone:
    """A correction, or its undo, once whole.

    Attributes:
        id: What an undo names.
        title: The show the file is filed under now.
        name: The video's name now.
        files: How many files were renamed.
    """

    id: int
    title: str
    name: str
    files: int


@dataclass(frozen=True, slots=True)
class CorrectionView:
    """One correction made lately, as the queue shows it.

    Attributes:
        id: What an undo names.
        title: The show the file was filed under.
        new_title: The one it is filed under now.
        before: The video's name before.
        after: Its name now.
        at: When, epoch seconds.
        whole: Whether it ended; ``False`` when the process stopped in the middle, and an undo puts back the rest.
        block: Why it cannot be undone now; ``None`` when it can.
        show: The provider and the id the file's show is known by now; ``None`` when that is not known.
        stays: Of one that stopped in the middle, where each of its files is now, below the disk's root; empty for a
            whole one, or when none can be seen.
    """

    id: int
    title: str
    new_title: str
    before: str
    after: str
    at: float
    whole: bool
    block: CorrectionBlock | None
    show: tuple[str, str] | None
    stays: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class GoingFile:
    """What an act that waits its turn is named by.

    Attributes:
        title: The show.
        paths: The folders it touches.
    """

    title: str
    paths: tuple[str, ...]


class _Blocked(Exception):
    """The plan cannot be made."""

    def __init__(self, block: CorrectionBlock) -> None:
        """Say why.

        Args:
            block: Why.
        """
        super().__init__(block.value)
        self.block = block


@dataclass(frozen=True, slots=True)
class _Plan:
    """A correction ready to be carried out.

    Attributes:
        file: The file.
        rename: What is renamed.
        left: The files of the episode that stay, their video unknown.
        old_title: The show it leaves.
        title: The show it enters.
        show_folders: The show folders touched, as the index spells them.
        doubt: What the NFO of the folder it enters leaves in doubt, and the title it names.
        seen: The fingerprint of all of it.
    """

    file: EpisodeFile
    rename: Rename
    left: tuple[str, ...]
    old_title: str
    title: str
    show_folders: tuple[str, ...]
    doubt: tuple[NfoDoubt | None, str | None]
    seen: str


@dataclass(frozen=True, slots=True)
class _HeldFiles:
    """The episode files of the index, found by show and by the folder that holds them.

    Attributes:
        by_show: Each show's files.
        shows: The shows with a file in each folder, by the folder's folded name.
    """

    by_show: Mapping[ItemId, Sequence[EpisodeFile]]
    shows: Mapping[str, Collection[ItemId]]

    @classmethod
    def of(cls, files: Iterable[EpisodeFile]) -> _HeldFiles:
        """Sort them.

        Args:
            files: The files.

        Returns:
            Them.
        """
        by_show: dict[ItemId, list[EpisodeFile]] = {}
        shows: dict[str, set[ItemId]] = {}
        for one in files:
            by_show.setdefault(one.item_id, []).append(one)
            shows.setdefault(one.media_folder, set()).add(one.item_id)
        folded: dict[str, set[ItemId]] = {}
        for folder, items in shows.items():
            folded.setdefault(fold_text(folder), set()).update(items)
        return cls(by_show, folded)

    def shows_in(self, place: PurePosixPath) -> Collection[ItemId]:
        """The shows with a file in the show's folder of a file.

        Args:
            place: The file, below its disk's root.

        Returns:
            Them.
        """
        return self.shows.get(fold_text("/".join(place.parts[:2])), ())


def _refused(block: CorrectionBlock) -> AppConflict:
    """The refusal a block is answered with.

    Args:
        block: Why.

    Returns:
        ``library.correction_refused``, its reason among its facts.
    """
    return AppConflict(
        "The file cannot be renamed so.", code=RefusalCode.LIBRARY_CORRECTION_REFUSED, params={"reason": block.value}
    )


def _changed() -> AppConflict:
    """The refusal of an act over something else than what was shown.

    Returns:
        ``library.folders_changed``.
    """
    return AppConflict("The file is not what was shown.", code=RefusalCode.LIBRARY_FOLDERS_CHANGED)


class EpisodeCorrections:
    """Previews, carries out and undoes the corrections of episode files."""

    def __init__(
        self,
        *,
        queue: OffCatalogue,
        index: LibraryIndex,
        index_db: Path,
        store: AppStore,
        deletion: LibraryDeletion,
        journal: MoveJournal,
        records: Callable[[], AbstractContextManager[FiledRecords]],
        torrents: Callable[[], Sequence[TorrentItem] | None],
        bus: EventBus,
        clock: Callable[[], float] = time.time,
    ) -> None:
        """Hold what the acts go through; nothing is opened yet.

        Args:
            queue: The files the catalogue does not know.
            index: ``library.db``, read-only.
            index_db: Its path, which the act writes the new places in.
            store: The environment's ``app.db``, which keeps what an undo needs.
            deletion: The library's deletion, whose folder locks, writer check, sandbox guard and Plex client serve
                here; nothing is deleted through it.
            journal: Where each rename is traced.
            records: Opens the seeding records that name library files by their path.
            torrents: Lists every torrent of the client, whoever's; ``None`` when no client is configured. It raises
                when the client does not answer.
            bus: The process's bus, where a correction is published.
            clock: The epoch clock.
        """
        self._queue = queue
        self._index = index
        self._index_db = index_db
        self._store = store
        self._deletion = deletion
        self._journal = journal
        self._records = records
        self._torrents = torrents
        self._bus = bus
        self._clock = clock

    @requires("previewEpisodeCorrection")
    def preview(self, actor: Actor, file_id: int, target: EpisodeTarget) -> CorrectionPreview:
        """Say what a correction would rename, or why it cannot be done; nothing is touched.

        Args:
            actor: Who asks; authorised by ``@requires``.
            file_id: The file.
            target: What it is said to be.

        Returns:
            The new names, or the reason.

        Raises:
            AppNotFound: ``media.not_found`` when the file does not wait any more, or no such show is held.
            AppUnavailable: ``library.unavailable``.
        """
        del actor  # authorised by ``@requires``
        with open_reader(self._index) as reader:
            own, file = self._queue.waiting_file(reader, file_id)
            show = self._target_show(reader, own, target)
            named = tuple(
                None if (known := show.catalogue.get((target.season, number))) is None else known.title
                for number in target.numbers
            )
            try:
                plan = self._plan(reader, own, file, show, target)
                self._free_of_torrents(plan.rename.root, plan.rename.moves)
            except _Blocked as exc:
                return CorrectionPreview(title=show.row.title, episodes=named, folder="", block=exc.block)
        return CorrectionPreview(
            title=show.row.title,
            episodes=named,
            folder=str(plan.rename.moves[0].new.parent),
            renames=tuple((move.old.name, move.new.name) for move in plan.rename.moves),
            left=plan.left,
            rewrites_nfo=plan.rename.nfo is not None,
            folder_doubt=plan.doubt[0],
            folder_nfo_title=plan.doubt[1],
            seen=plan.seen,
        )

    @requires("correctEpisode")
    def correct(
        self, actor: Actor, file_id: int, target: EpisodeTarget, *, seen: str, wait_s: float = LIBRARY_FOLDER_WAIT_S
    ) -> CorrectionDone:
        """Rename a file and its companions as the episode it is.

        Args:
            actor: Who asks; authorised by ``@requires``.
            file_id: The file.
            target: What it is.
            seen: The fingerprint of the preview that was confirmed.
            wait_s: How long it waits for a folder something holds, before ``library.locked``.

        Returns:
            What was done.

        Raises:
            AppNotFound: ``media.not_found`` when the file does not wait any more; nothing is touched.
            AppConflict: ``library.locked``, ``library.folders_changed`` or ``library.correction_refused``; nothing
                is touched, or everything was put back.
            AppInternalError: ``internal`` when it failed on the way and not everything could be put back: the
                correction is listed as stopped, and its undo puts back the rest.
            AppUnavailable: ``library.unavailable``.
        """
        plan = self._as_shown(file_id, target, seen)
        plans = [self._plan_of(plan.rename.root, folder) for folder in plan.show_folders]
        with ExitStack() as locks:
            self._deletion._hold(locks, plans, wait_s=wait_s)
            self._hold_index(locks, wait_s)
            # THE FOLDERS ARE HELD NOW: anything written there while the locks were awaited changes the plan.
            plan = self._as_shown(file_id, target, seen)
            self._inside_sandbox(plans)
            self._judge_torrents(plan.rename)
            now = self._clock()
            stat = os.stat(plan.rename.root / plan.rename.moves[0].old)
            kept = Correction(
                id=0,
                by=actor.account_id,
                title=plan.old_title,
                new_title=plan.title,
                disk_id=plan.file.disk_id,
                root=plan.rename.root,
                moves=plan.rename.moves,
                size_bytes=stat.st_size,
                mtime_ns=stat.st_mtime_ns,
                nfo_before=plan.rename.nfo_before,
                begun_at=now,
            )
            correction_id = self._store.off_catalogue.begin(kept)
            try:
                self._carry_out(actor, plan.rename, plan.file.disk_id)
            except AppConflict:
                self._store.off_catalogue.forget(correction_id)
                raise
            self._store.off_catalogue.done(correction_id, self._clock())
            self._deletion._drain_outbox()
        video = plan.rename.moves[0]
        log.info("app.library.episode_corrected", correction=correction_id, files=len(plan.rename.moves))
        self._told(plan.rename)
        return CorrectionDone(correction_id, plan.title, video.new.name, len(plan.rename.moves))

    @requires("undoEpisodeCorrection")
    def undo(self, actor: Actor, correction_id: int, *, wait_s: float = LIBRARY_FOLDER_WAIT_S) -> CorrectionDone:
        """Put a corrected file, its companions and its NFO back where they were.

        Args:
            actor: Who asks; authorised by ``@requires``.
            correction_id: The correction.
            wait_s: How long it waits for a folder something holds, before ``library.locked``.

        Returns:
            What was put back.

        Raises:
            AppNotFound: ``media.not_found`` when no such correction stands.
            AppConflict: ``library.locked`` or ``library.correction_refused``; nothing is touched, or everything is
                as it was before the undo.
            AppInternalError: ``internal`` when it failed on the way and not everything could be put back.
        """
        correction = self._standing(correction_id)
        root = correction.root
        plans = [self._plan_of(root, folder) for folder in _folders_of(correction)]
        with ExitStack() as locks:
            self._deletion._hold(locks, plans, wait_s=wait_s)
            self._hold_index(locks, wait_s)
            correction = self._standing(correction_id)
            self._inside_sandbox(plans)
            with open_reader(self._index) as reader:
                files = _HeldFiles.of(reader.episode_files())
            try:
                back = self._way_back(correction, files)
            except _Blocked as exc:
                raise _refused(exc.block) from exc
            if back.moves:
                self._judge_torrents(back)
            came = tuple(one for move in back.moves if (one := move.reversed()) not in correction.moves)
            # KNOWN BEFORE THE FIRST RENAME: cut from here on, the undo is listed as stopped, and taken up again.
            self._store.off_catalogue.undoing(correction_id, self._clock(), (*correction.moves, *came))
            try:
                self._carry_out(actor, back, correction.disk_id)
            except AppConflict:
                if correction.undo_begun_at is None:
                    self._store.off_catalogue.not_undone(correction_id)
                raise
            self._store.off_catalogue.undone(correction_id, self._clock())
            self._deletion._drain_outbox()
        log.info("app.library.episode_correction_undone", correction=correction_id, files=len(back.moves))
        self._told(back)
        return CorrectionDone(correction_id, correction.title, back.video.new.name, len(back.moves))

    @requires("dismissEpisodeCorrection")
    def dismiss(self, actor: Actor, correction_id: int, *, wait_s: float = LIBRARY_FOLDER_WAIT_S) -> None:
        """Close an act that stopped in the middle: its files stay where they are, and can be corrected again.

        No file is touched, so no folder is locked: the index's lock, which every correction and undo holds from
        before its first rename to its end, says that this one is over.

        Args:
            actor: Who asks; authorised by ``@requires``.
            correction_id: The act.
            wait_s: How long it waits for the index, before ``library.locked``.

        Raises:
            AppNotFound: ``media.not_found`` when no such correction stands.
            AppConflict: ``library.locked``; ``library.folders_changed`` when it is whole;
                ``library.correction_refused`` when the seeding records could not follow. It stands then.
        """
        with ExitStack() as locks:
            self._hold_index(locks, wait_s)
            one = self._standing(correction_id)
            if one.whole:
                raise _changed()
            self._records_say_where(one)
            video, stays = one.moves[0], _where(one)
            detail = f"{PARTIAL_PREFIX}closed as it is: {', '.join(stays)}"
            self._journal.record(op=OP_MOVE, path=one.root / video.old, actor=f"web:{actor.account_id}", detail=detail)
            self._store.off_catalogue.forget(correction_id)
        log.info("app.library.episode_correction_dismissed", correction=correction_id, files=len(stays))
        self._bus.emit(LibraryEpisodesCorrected(files=1))

    def _records_say_where(self, one: Correction) -> None:
        """Make the seeding records name the files where a stopped act left them.

        They follow at the end of an act: one that was cut left them naming the place before.

        Args:
            one: The act.

        Raises:
            AppConflict: ``library.correction_refused`` when they cannot be written.
        """
        ways = one.moves if one.done_at is None else tuple(move.reversed() for move in one.moves)
        try:
            with self._records() as records, ExitStack() as following:
                for move in ways:
                    was, now = one.root / move.old, one.root / move.new
                    if os.path.isfile(now) and not os.path.lexists(was):
                        following.enter_context(records.moving_filed(was, now))
        except Exception as exc:  # nothing was written, and the act stands
            log.warning("app.library.correction_records_unwritten", error=type(exc).__name__, exc_info=True)
            raise _refused(CorrectionBlock.FAILED) from exc

    def _hold_index(self, locks: ExitStack, wait_s: float) -> None:
        """Be the index's one writer for as long as the files are renamed.

        A scan that walks the folder meanwhile would keep a row of a name that is gone.

        Args:
            locks: Where the lock is held; the caller's ``with`` gives it back on every way out.
            wait_s: How long it is waited for.

        Raises:
            AppConflict: ``library.locked`` when a scan holds it still: the caller queues the act.
        """
        try:
            locks.enter_context(indexer_lock(self._index_db, timeout=wait_s))
        except SqliteLockError as exc:
            raise AppConflict("The library is being scanned.", code=RefusalCode.LIBRARY_LOCKED) from exc

    @requires("readOffCatalogue")
    def lately(self, actor: Actor) -> tuple[CorrectionView, ...]:
        """The corrections made lately that stand, each with whether it can be undone.

        Args:
            actor: Who reads; authorised by ``@requires``.

        Returns:
            Them, the latest first.
        """
        del actor  # authorised by ``@requires``
        found: list[CorrectionView] = []
        corrections = self._store.off_catalogue.corrections(since=self._clock() - SHOWN_S)
        if not corrections:
            return ()
        with open_reader(self._index) as reader:
            files = _HeldFiles.of(reader.episode_files())
            rows = {row.item_id: row for row in reader.live_items() if row.kind == "show"}
        for one in corrections:
            block = None
            try:
                self._way_back(one, files)
            except _Blocked as exc:
                block = exc.block
            video = one.moves[0]
            filed = [rows[item] for item in files.shows_in(video.new) if item in rows]
            found.append(
                CorrectionView(
                    id=one.id,
                    title=one.title,
                    new_title=one.new_title,
                    before=video.old.name,
                    after=video.new.name,
                    at=one.begun_at,
                    whole=one.whole,
                    block=block,
                    show=catalogue_key(filed[0].ids, filed[0].canonical_provider) if len(filed) == 1 else None,
                    stays=() if one.whole else _where(one),
                )
            )
        return tuple(found)

    def going(self, file_id: int, target: EpisodeTarget, seen: str) -> GoingFile:
        """What a correction touches, for an act that waits its turn.

        Args:
            file_id: The file.
            target: What it is.
            seen: The fingerprint confirmed.

        Returns:
            The show and the folders.

        Raises:
            AppNotFound: ``media.not_found``.
            AppConflict: ``library.folders_changed`` or ``library.correction_refused``.
        """
        plan = self._as_shown(file_id, target, seen)
        return self._going(plan.old_title, plan.rename.root, plan.show_folders)

    def going_back(self, correction_id: int) -> GoingFile:
        """What an undo touches, for an act that waits its turn.

        Args:
            correction_id: The correction.

        Returns:
            The show and the folders.

        Raises:
            AppNotFound: ``media.not_found``.
        """
        one = self._standing(correction_id)
        return self._going(one.title, one.root, _folders_of(one))

    def _going(self, title: str, root: Path, folders: Sequence[str]) -> GoingFile:
        """Name what is touched, in every spelling a dispatch may lock it by.

        Args:
            title: The show.
            root: The disk's root.
            folders: The show folders, below it.

        Returns:
            Them.

        Raises:
            AppConflict: ``library.correction_refused`` when a folder is not reached.
        """
        plans = [self._plan_of(root, folder) for folder in folders]
        paths = dict.fromkeys(
            str(folder) for plan in plans for folder in (*(one for _root, one in plan.targets), *plan.spelled)
        )
        return GoingFile(title, tuple(paths))

    def _standing(self, correction_id: int) -> Correction:
        """Read a correction that was not undone.

        Args:
            correction_id: The correction.

        Returns:
            It.

        Raises:
            AppNotFound: ``media.not_found``.
        """
        found = self._store.off_catalogue.correction(correction_id)
        if found is None or found.undone_at is not None:
            raise AppNotFound("No such correction stands.", code=RefusalCode.MEDIA_NOT_FOUND)
        return found

    def _target_show(self, reader: LibraryReader, own: ShowOfFile, target: EpisodeTarget) -> ShowOfFile:
        """The show a file is said to belong to.

        Args:
            reader: The open index.
            own: The one it is filed under.
            target: What it is said to be.

        Returns:
            It.

        Raises:
            AppNotFound: ``media.not_found`` when the library holds no such show with a catalogue, or several rows.
        """
        if target.show is None or target.show == (own.provider, own.provider_id):
            return own
        rows: list[IndexItem] = reader.holders(*target.show, "show")
        found = [show for row in rows if (show := self._queue.show_of(row)) is not None]
        if len(found) != 1:
            raise AppNotFound("No such show is held.", code=RefusalCode.MEDIA_NOT_FOUND)
        return found[0]

    def _as_shown(self, file_id: int, target: EpisodeTarget, seen: str) -> _Plan:
        """Make the plan again and hold it to what was confirmed.

        Args:
            file_id: The file.
            target: What it is.
            seen: The fingerprint confirmed.

        Returns:
            The plan.

        Raises:
            AppNotFound: ``media.not_found``.
            AppConflict: ``library.folders_changed`` or ``library.correction_refused``.
        """
        with open_reader(self._index) as reader:
            own, file = self._queue.waiting_file(reader, file_id)
            try:
                plan = self._plan(reader, own, file, self._target_show(reader, own, target), target)
            except _Blocked as exc:
                raise _refused(exc.block) from exc
        if plan.seen != seen:
            raise _changed()
        return plan

    def _plan(
        self, reader: LibraryReader, own: ShowOfFile, file: EpisodeFile, show: ShowOfFile, target: EpisodeTarget
    ) -> _Plan:
        """Say every rename of a correction, over the index and the disk as they are now.

        Args:
            reader: The open index.
            own: The show the file is filed under.
            file: The file.
            show: The one it is said to belong to.
            target: What it is said to be.

        Returns:
            The plan.

        Raises:
            _Blocked: It cannot be done.
        """
        if not target.first <= target.last <= target.first + _MAX_SPAN or not show.knows(target.season, target.numbers):
            raise _Blocked(CorrectionBlock.UNKNOWN_EPISODE)
        if not file.mounted or file.mount_path is None:
            raise _Blocked(CorrectionBlock.DISK_UNREACHABLE)
        self._not_stopped(file)
        folder = file.media_folder
        if show is not own:
            folders = OffCatalogue.folders_on(reader, show.row, file)
            if len(folders) != 1:
                raise _Blocked(CorrectionBlock.OTHER_DISK)
            folder = folders[0]
        if any(
            other.file_id != file.file_id
            and other.item_id == show.row.item_id
            and other.season == target.season
            and set(other.numbers) & set(target.numbers)
            for other in reader.episode_files()
        ):
            raise _Blocked(CorrectionBlock.EPISODE_HELD)
        root = Path(file.mount_path)
        for one in {file.media_folder, folder}:
            if deletable_folder((file.mount_path, one)) is None:
                raise _Blocked(CorrectionBlock.UNREADABLE)
        if names_another_medium(root / folder, "show", show.row.ids):
            raise _Blocked(CorrectionBlock.OTHER_MEDIUM)
        try:
            return self._plan_on_disk(root, own, file, show, folder, target)
        except (OSError, UnicodeDecodeError) as exc:
            log.warning("app.library.correction_unreadable", file_id=file.file_id, error=type(exc).__name__)
            raise _Blocked(CorrectionBlock.UNREADABLE) from exc

    def _not_stopped(self, file: EpisodeFile) -> None:
        """Refuse a file whose correction, or its undo, was cut in the middle.

        Args:
            file: The file.

        Raises:
            _Blocked: ``stopped``.
        """
        place = fold_text(str(PurePosixPath(file.directory.strip("/")) / file.name))
        for cut in self._store.off_catalogue.corrections(since=self._clock()):
            if not cut.whole and place in {fold_text(str(one)) for one in (cut.moves[0].old, cut.moves[0].new)}:
                raise _Blocked(CorrectionBlock.STOPPED)

    def _plan_on_disk(
        self,
        root: Path,
        own: ShowOfFile,
        file: EpisodeFile,
        show: ShowOfFile,
        folder: str,
        target: EpisodeTarget,
    ) -> _Plan:
        """Say every rename over the two folders' content.

        Args:
            root: The disk's root, as the index spells it.
            own: The show the file is filed under.
            file: The file.
            show: The one it is said to belong to.
            folder: That one's folder, below the root.
            target: What it is said to be.

        Returns:
            The plan.

        Raises:
            _Blocked: It cannot be done.
            OSError: A folder cannot be read.
            UnicodeDecodeError: The NFO is no UTF-8 text: an undo could not put it back.
        """
        directory = PurePosixPath(file.directory.strip("/"))
        _no_link(root, directory)
        name = next((one for one in os.listdir(root / directory) if fold_text(one) == fold_text(file.name)), None)
        if name is None:
            raise _Blocked(CorrectionBlock.FILE_CHANGED)
        video = root / directory / name
        stat = os.lstat(video)
        if video.is_symlink() or stat.st_size != file.size_bytes:
            raise _Blocked(CorrectionBlock.FILE_CHANGED)
        companions = companions_of(video)
        if companions is None:
            raise _Blocked(CorrectionBlock.SHARED_NAME)
        season = _season_dir(root, folder, target.season)
        if (root / season).is_dir():
            _no_link(root, season)
        _free_on_disk(root / season, target.season, target.numbers, but=video)
        entry = show.catalogue[(target.season, target.first)]
        title = entry.title or f"Episode {target.first}"
        stem = episode_file_stem(NamingPatterns(), target.season, target.first, title, target.last)
        moves, left = _named(root, video, companions, season, stem)
        nfo = nfo_before = None
        nfo_new = nfo_of(moves[0].new, [move.new for move in moves])
        nfo_at = next((move for move in moves if move.new == nfo_new), None)
        if nfo_at is not None:
            nfo_before = (root / nfo_at.old).read_bytes().decode("utf-8")
            nfo = nfo_for(root / nfo_at.old, [_facts(show, target.season, number) for number in target.numbers])
        doubt = nfo_doubt(root / folder, show.row.ids, (show.row.title, show.row.original_title, show.row.stored_title))
        state = [
            file.file_id,
            str(root),
            [[str(one.old), str(one.new), *_sizes(root / one.old)] for one in moves],
            [show.provider, show.provider_id, target.season, target.first, target.last],
            nfo_before,
            sorted(left),
            doubt,
        ]
        return _Plan(
            file=file,
            rename=Rename(root, moves[0], moves, nfo, nfo_before),
            left=tuple(sorted(left)),
            old_title=own.row.title,
            title=show.row.title,
            show_folders=tuple(dict.fromkeys((file.media_folder, folder))),
            doubt=doubt,
            seen=hashlib.sha256(json.dumps(state, ensure_ascii=True).encode()).hexdigest()[:32],
        )

    def _way_back(self, correction: Correction, files: _HeldFiles) -> Rename:
        """Say the renames that undo a correction, over the disk as it is now.

        Of an act that stopped in the middle, only the files still under their new name are renamed; what names the
        others follows with them. A file that came beside the video since the correction, under its new name, goes
        with it.

        Args:
            correction: The correction.
            files: Every episode file of the index.

        Returns:
            The renames.

        Raises:
            _Blocked: It cannot be undone.
        """
        root = correction.root
        if any(deletable_folder((str(root), folder)) is None for folder in _folders_of(correction)):
            raise _Blocked(CorrectionBlock.DISK_UNREACHABLE if not root.is_dir() else CorrectionBlock.UNREADABLE)
        video = correction.moves[0]
        try:
            there = [move for move in correction.moves if (root / move.new).is_file()]
            stat = os.lstat(root / (video.new if video in there else video.old))
            if stat.st_size != correction.size_bytes or stat.st_mtime_ns != correction.mtime_ns:
                raise _Blocked(CorrectionBlock.REPLACED)
            if correction.whole and video not in there:
                raise _Blocked(CorrectionBlock.REPLACED)
            there += _came_since(root, correction)
            if any(taken(root / move.old, but=root / move.new) for move in there):
                raise _Blocked(CorrectionBlock.NAME_TAKEN)
            if correction.whole:
                # One cut in the middle goes to its end: its files are half under the one number, half under the other.
                self._old_number_free(correction, files)
            nfo, now = _former_nfo(correction, there)
        except FileNotFoundError as exc:
            raise _Blocked(CorrectionBlock.REPLACED) from exc
        except (OSError, UnicodeDecodeError) as exc:
            raise _Blocked(CorrectionBlock.UNREADABLE) from exc
        back = tuple(move.reversed() for move in there)
        return Rename(
            root,
            video.reversed(),
            back,
            nfo,
            now,
            already=tuple(one for move in correction.moves if (one := move.reversed()) not in back),
        )

    def _old_number_free(self, correction: Correction, files: _HeldFiles) -> None:
        """Refuse to put a file back at a number another one holds now.

        Args:
            correction: The correction.
            files: Every episode file of the index.

        Raises:
            _Blocked: ``episode_held``.
            OSError: The season's folder cannot be read.
        """
        video = correction.moves[0]
        span = episode_name_span(video.old.name)
        if span is None:
            return
        season, numbers = span[0], range(span[1], span[2] + 1)
        _free_on_disk(correction.root / video.old.parent, season, numbers, but=correction.root / video.new)
        own = {fold_text(str(place)) for place in (video.old, video.new)}
        for one in (one for item in files.shows_in(video.old) for one in files.by_show[item]):
            if (
                one.season == season
                and set(one.numbers) & set(numbers)
                and fold_text(f"{one.directory.strip('/')}/{one.name}") not in own
            ):
                raise _Blocked(CorrectionBlock.EPISODE_HELD)

    def _free_of_torrents(self, root: Path, moves: Sequence[FileMove]) -> None:
        """Know that no torrent has its content where the files are.

        Args:
            root: The disk's root.
            moves: The renames.

        Raises:
            _Blocked: One has, or it cannot be known.
        """
        files = [root / move.old for move in moves]
        try:
            torrents = self._torrents()
        except Exception as exc:
            log.warning("app.library.correction_client_unread", error=type(exc).__name__)
            raise _Blocked(CorrectionBlock.SEEDING_UNKNOWN) from exc
        if torrents is None:
            # No client to ask: a file the seeding records protect stays as it is.
            permit = self._deletion.permit
            if permit is None or any(permit.may_delete(file) is not ALLOW for file in files):
                raise _Blocked(CorrectionBlock.SEEDING_UNKNOWN)
            return
        for torrent in torrents:
            if torrent.content_path:
                if any(is_same_or_under(file, torrent.content_path) for file in files):
                    raise _Blocked(CorrectionBlock.SEEDING)
            elif not torrent.save_path or any(is_same_or_under(file, torrent.save_path) for file in files):
                raise _Blocked(CorrectionBlock.SEEDING_UNKNOWN)

    def _judge_torrents(self, rename: Rename) -> None:
        """Refuse the act while a torrent may seed from its files.

        Args:
            rename: The renames.

        Raises:
            AppConflict: ``library.correction_refused``.
        """
        try:
            self._free_of_torrents(rename.root, rename.moves)
        except _Blocked as exc:
            raise _refused(exc.block) from exc

    def _plan_of(self, root: Path, folder: str) -> _DeletionPlan:
        """Name a show's folder to the deletion's locks and sandbox guard, in the disk's and the index's spelling.

        Args:
            root: The disk's root.
            folder: ``<category>/<show>``.

        Returns:
            What :meth:`LibraryDeletion._hold` locks.

        Raises:
            AppConflict: ``library.correction_refused`` when the folder is not reached.
        """
        target = deletable_folder((str(root), folder))
        if target is None:
            raise _refused(CorrectionBlock.UNREADABLE if root.is_dir() else CorrectionBlock.DISK_UNREACHABLE)
        return _DeletionPlan(
            ref=parse_media_ref(Provider.TVDB, "1"),
            item_id=ItemId(0),
            targets=(target,),
            unresolved=0,
            unreachable=0,
            spelled=(root / folder,),
            named=(folder,),
            kind="show",
            ids={},
        )

    def _inside_sandbox(self, plans: Sequence[_DeletionPlan]) -> None:
        """Refuse a folder outside a sandbox's own roots; a no-op in production.

        Args:
            plans: The folders.

        Raises:
            AppConflict: ``library.correction_refused``.
        """
        if any(self._deletion._judged_in_sandbox(plan, Provider.TVDB) != (0, 0) for plan in plans):
            raise _refused(CorrectionBlock.OUTSIDE_SANDBOX)

    def _carry_out(self, actor: Actor, rename: Rename, disk_id: int) -> None:
        """Rename, or answer what stopped it.

        Args:
            actor: Who asked.
            rename: The renames.
            disk_id: The index's disk.

        Raises:
            AppConflict: ``library.correction_refused``: everything is where it was.
            AppInternalError: ``internal``: not everything could be put back.
        """
        try:
            with self._records() as records:
                carry_out(
                    rename,
                    journal=self._journal,
                    records=records,
                    follow=lambda moves: follow_moves(self._index_db, disk_id, rename.root, moves),
                    actor=f"web:{actor.account_id}",
                )
        except NameTaken as exc:
            raise _refused(CorrectionBlock.NAME_TAKEN) from exc
        except HalfMoved as exc:
            log.error("app.library.correction_half_done", detail=str(exc), exc_info=True)
            raise AppInternalError("Files were left renamed.", code=RefusalCode.INTERNAL) from exc
        except Exception as exc:  # whatever failed, :func:`carry_out` put everything back
            log.warning("app.library.correction_failed", error=type(exc).__name__, exc_info=True)
            raise _refused(CorrectionBlock.FAILED) from exc

    def _told(self, rename: Rename) -> None:
        """Tell the screens, then Plex: the folder the file left is scanned with its trash, and the one it entered.

        Args:
            rename: What was renamed.
        """
        self._bus.emit(LibraryEpisodesCorrected(files=1))
        plex = self._deletion._plex
        if plex is None:
            return
        video = rename.video
        try:
            # The new place first: a Plex that saw it already keeps what it knows of the file when the old one goes.
            entered = plex.refresh(rename.root / video.new.parent)
            follow_up_plex(
                plex,
                [rename.root / video.old],
                disk_unmounted=self._deletion._disk_unmounted(),
                clean_bundles=False,
                own_sections_only=is_sandboxed(),
                sleep=self._deletion._sleep,
                clock=self._deletion._monotonic,
            )
        except Exception:  # the files are renamed: Plex finds them at its next scan
            log.warning("app.library.correction_plex_failed", exc_info=True)
            return
        log.info("app.library.correction_plex", refreshed=entered)


def _where(correction: Correction) -> tuple[str, ...]:
    """Where the files of a correction are now.

    Args:
        correction: The correction.

    Returns:
        Each one seen under its new name or its old one, below the disk's root, the video first.
    """
    places = dict.fromkeys(str(place) for move in correction.moves for place in (move.new, move.old))
    return tuple(place for place in places if os.path.isfile(correction.root / place))


def _folders_of(correction: Correction) -> tuple[str, ...]:
    """The show folders a correction touched.

    Args:
        correction: The correction.

    Returns:
        ``<category>/<show>`` each, once.
    """
    return tuple(
        dict.fromkeys("/".join(place.parts[:2]) for move in correction.moves for place in (move.new, move.old))
    )


def _named(
    root: Path, video: Path, companions: Sequence[str], season: PurePosixPath, stem: str
) -> tuple[tuple[FileMove, ...], list[str]]:
    """Give a video and what is its own their new names.

    Args:
        root: The disk's root.
        video: The video.
        companions: The files of its own name.
        season: The folder it enters.
        stem: Its new name, without its extension.

    Returns:
        Every rename, the video first; then the files of its episode that stay under their name.

    Raises:
        _Blocked: A name is taken, or longer than a disk holds.
        OSError: A folder cannot be read.
    """
    tails = {one: tail_of(one, video.stem) for one in (video.name, *companions)}
    strays, left = strays_of(video, companions)
    for one, tail in strays.items():
        if fold_text(tail) in {fold_text(kept) for kept in tails.values()}:
            left.append(one)
        else:
            tails[one] = tail
    directory = PurePosixPath(video.parent.relative_to(root))
    moves = tuple(FileMove(directory / one, season / (stem + tail)) for one, tail in tails.items())
    if any(len(os.fsencode(move.new.name + _WRITTEN_AS)) > _NAME_BYTES for move in moves):
        raise _Blocked(CorrectionBlock.NAME_TOO_LONG)
    if (root / season).is_dir() and companions_of(root / season / f"{stem}{video.suffix}") != []:
        # A file left there by another video would pass for this one's own, an undo included.
        raise _Blocked(CorrectionBlock.NAME_TAKEN)
    if any(taken(root / move.new, but=root / move.old) for move in moves):
        raise _Blocked(CorrectionBlock.NAME_TAKEN)
    return moves, left


def _came_since(root: Path, correction: Correction) -> list[FileMove]:
    """The files that came beside a corrected video under its new name: they are its own, and go back with it.

    Args:
        root: The disk's root.
        correction: The correction.

    Returns:
        The move the correction would have made of each.

    Raises:
        _Blocked: Another video bears the same name: whose they are cannot be told.
        OSError: The folder cannot be read.
    """
    video = correction.moves[0]
    if not (root / video.new.parent).is_dir():
        return []
    beside = companions_of(root / video.new)
    if beside is None:
        raise _Blocked(CorrectionBlock.SHARED_NAME)
    known = {fold_text(move.new.name) for move in correction.moves}
    return [
        FileMove(video.old.with_name(video.old.stem + tail_of(name, video.new.stem)), video.new.with_name(name))
        for name in beside
        if fold_text(name) not in known
    ]


def _former_nfo(correction: Correction, there: Sequence[FileMove]) -> tuple[str | None, str | None]:
    """What an undo writes in the video's NFO, and what it says now.

    Args:
        correction: The correction.
        there: The files still under their new name.

    Returns:
        The former text, ``None`` when the NFO says it already or the video had none; then what it says now, ``None``
        when it is gone: the undo writes it again at its old place.

    Raises:
        _Blocked: The corrected NFO is gone, and another file bears its old name.
        OSError: It cannot be read.
        UnicodeDecodeError: It is no UTF-8 text.
    """
    corrected = nfo_of(correction.moves[0].new, [move.new for move in correction.moves])
    nfo_at = next((move for move in correction.moves if move.new == corrected), None)
    if nfo_at is None or correction.nfo_before is None:
        return None, None
    if nfo_at not in there and correction.whole and taken(correction.root / nfo_at.old):
        raise _Blocked(CorrectionBlock.NAME_TAKEN)
    place = correction.root / (nfo_at.new if nfo_at in there else nfo_at.old)
    now = place.read_bytes().decode("utf-8") if place.is_file() else None
    return (None if now == correction.nfo_before else correction.nfo_before), now


def _free_on_disk(season_dir: Path, season: int, numbers: range, *, but: Path) -> None:
    """Refuse episodes a video of a season's folder already holds, or may hold, read by a scan or not.

    A name nobody can read for sure (``S01E05-S01E06``), or an extension the pipeline does not handle, is no proof
    that the episode is free.

    Args:
        season_dir: The folder; one that does not exist holds nothing.
        season: The season.
        numbers: The episodes.
        but: The file that is to take them.

    Raises:
        _Blocked: ``episode_held``.
        OSError: The folder cannot be read.
    """
    if not season_dir.is_dir():
        return
    for name in os.listdir(season_dir):
        if not may_be_video(name) or same_name(season_dir / name, but) or (season_dir / name).is_dir():
            continue
        if may_hold_episodes(name, season, numbers):
            raise _Blocked(CorrectionBlock.EPISODE_HELD)


def _no_link(root: Path, directory: PurePosixPath) -> None:
    """Refuse a directory reached through a link: the files would not be on this disk.

    Args:
        root: The disk's root.
        directory: The directory, below it.

    Raises:
        _Blocked: One of its parts is a link.
    """
    place = root
    for part in directory.parts:
        place = place / part
        if place.is_symlink():
            raise _Blocked(CorrectionBlock.UNREADABLE)


def _season_dir(root: Path, folder: str, season: int) -> PurePosixPath:
    """The directory a show keeps a season in: the one it has, else the one the scrape would make.

    Args:
        root: The disk's root.
        folder: The show's folder.
        season: The season.

    Returns:
        Its place below the root.
    """
    held = sorted(
        one.name for one in os.scandir(root / folder) if season_number_from_dir(one.name) == season and one.is_dir()
    )
    return PurePosixPath(folder) / (held[0] if held else NamingPatterns().format("season_dir", Season=season))


def _facts(show: ShowOfFile, season: int, number: int) -> dict[str, str | int]:
    """What the catalogue says of an episode, as the NFO generator reads it.

    Args:
        show: The show.
        season: The season.
        number: The episode.

    Returns:
        The generator's facts.
    """
    known = show.catalogue[(season, number)]
    return {
        "name": known.title or f"Episode {number}",
        "showtitle": show.row.title,
        "season_number": season,
        "episode_number": number,
        "aired": known.air_date.isoformat() if known.air_date is not None else "",
    }


def _sizes(file: Path) -> tuple[int, int]:
    """What tells a file from another at the same place.

    Args:
        file: The file.

    Returns:
        Its size and modification time.
    """
    stat = os.lstat(file)
    return stat.st_size, stat.st_mtime_ns
