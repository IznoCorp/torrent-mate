"""« It is another episode »: a file the catalogue does not know, renamed as the episode it is, of its show or another.

A file and its companions go from one episode to another, of the same show or of another show the library holds, and
back. ANOTHER SHOW means two folders, locked together in the one order of their keys, and sometimes two disks: the file
is then copied, read back and only then removed (:mod:`~personalscraper.app.library.episode_moves`). What is owed
follows it: every torrent whose records held the folder the file was in also holds its new place
(``carrying_filed``), and a journey that brought this very video and no other names the new folder. A torrent that
seeds from the file itself refuses the act, as within a show. An episode the other show holds is never replaced.

ONE RULE. ``app.db`` keeps what was asked: the list of renames, the video's size and date, the former NFO, and whether
the act ended. It never says where the files are: that is read on the disk every time, and every sentence a person
reads comes from that reading (:class:`~personalscraper.app.library.episode_moves.DiskReading`).

=========================  ========================  ===============================  ===============================
State                      On the disk               What the person is told          What they can do
=========================  ========================  ===============================  ===============================
1. to check                all under the old name    the file, what is near it, then  say it is right, or correct it
                                                     every new name before
                                                     confirming
-------------------------  ------------------------  -------------------------------  -------------------------------
2. refused                 nothing touched           the reason; the preview is read  choose again
                                                     again
-------------------------  ------------------------  -------------------------------  -------------------------------
3. queued: the folder is   nothing touched           it waits its turn                cancel the request
held, or a scan runs
-------------------------  ------------------------  -------------------------------  -------------------------------
4. under way: locks held,  some old, some new        it is being renamed              nothing
the act kept before the
first rename
-------------------------  ------------------------  -------------------------------  -------------------------------
5. corrected               all read under the new    the new name, and the old one    undo, for thirty days
                           name
-------------------------  ------------------------  -------------------------------  -------------------------------
6. corrected, no undo for  unchanged, or not         the reason                       undo later; no closing
now: disk away or          readable
unreadable, client
silent, file seeded
-------------------------  ------------------------  -------------------------------  -------------------------------
7. corrected, undo         unchanged                 the reason                       close, or free the name and
blocked: video replaced                                                               undo
or gone, old name or
number taken
-------------------------  ------------------------  -------------------------------  -------------------------------
8. stopped: a crash, or a  mixed, read file by file  where each file is; never « as   undo; close only when blocked
put-back that failed                                 before »                         as in 7, or when the video
                                                                                      itself is gone (listed absent,
                                                                                      not unreadable)
-------------------------  ------------------------  -------------------------------  -------------------------------
9. put back                all read under the old    put back, after an undo;         as in 1
                           name, the former NFO      nothing changed, after a
                           read back                 failure
-------------------------  ------------------------  -------------------------------  -------------------------------
10. closed                 wherever the files are;   no file moved                    correct, if off the catalogue
                           a show folder the act
                           made and left empty is
                           removed
=========================  ========================  ===============================  ===============================

WHERE A FAILURE LANDS:

* a refusal before the first rename, a journal that refuses the intent included: 2;
* a failure on the way: the files are put back, then the disk is read: all old, 9; else 8;
* a crash: read at the next display. All old, 1; else 8, even when every file has its new name already: what names the
  files (index, seeding records) may not have followed;
* an undo that fails: the disk is read. All as the correction had them: 5, 6 or 7; else 8;
* a disk that cannot be read then: 8, « where the files are is not known », without closing.

WHAT PROTECTS A FILE, in the order it is judged, all of it under the locks of the show's folder and of the index:

* no writer runs and nobody else holds the folder (``library.locked``; the caller queues the act);
* the plan is made again and compared with the fingerprint of the preview (``library.folders_changed``);
* the target is an episode the catalogue holds, whose number the index reads back, which no file of the show covers,
  under names nobody bears, in the show's own folder of the same disk;
* no torrent of the client, whoever's, has its content there, and a client that does not answer refuses: what is not
  known is never taken for free. With no client at all, the show's folder owes nothing by the seeding records;
* the sandbox's own roots, outside production;
* ``app.db`` takes what an undo needs, and the journal the intent, before the first rename;
* :func:`~personalscraper.app.library.episode_moves.carry_out` never overwrites, never deletes, and puts everything
  back when a step fails.

AN NFO UNDER THE NEW NAME, left there by an earlier act, refuses the correction and is named in the refusal: it is never
overwritten. One that an earlier correction wrote, letter for letter, as the journal's intent proves
(:func:`~personalscraper.app.library.episode_moves.nfo_mark`), is no obstacle: it gives way to the video's own, or
becomes the NFO of a video that has none. It is put back when the act fails.

A NUMBER TWO FILES BORE: the others that bore it when the file was corrected are kept with the correction, and do not
hold its undo, which puts back what was there. One that came since does, and so does a name that is taken. The file an
undo of another correction put back did not come since.

THE FORMER NFO'S TEXT is kept as long as an undo is possible: through 4 to 8. It goes at 9, at 10 (closing says so
before) and thirty days after a whole correction. An NFO that came after the correction describes the corrected episode:
the undo leaves it where it is, and says so.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from contextlib import AbstractContextManager, ExitStack, nullcontext
from dataclasses import dataclass
from enum import StrEnum
from functools import partial
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Final

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.authorise import requires
from personalscraper.app.errors import AppConflict, AppInternalError, AppNotFound, RefusalCode
from personalscraper.app.library.catalogue import catalogue_key
from personalscraper.app.library.deleting import LIBRARY_FOLDER_WAIT_S, LibraryDeletion, _DeletionPlan
from personalscraper.app.library.episode_moves import (
    DiskReading,
    HalfMoved,
    NameTaken,
    Rename,
    bearer_of,
    carry_out,
    companions_of,
    drop_twin,
    is_twin,
    may_be_video,
    nfo_for,
    nfo_mark,
    nfo_of,
    part_of,
    same_disk,
    same_name,
    strays_of,
    tail_of,
)
from personalscraper.app.library.identity import Provider, parse_media_ref
from personalscraper.app.library.listing import deletable_folder, open_reader
from personalscraper.app.library.new_show import DescribedShow, ShowFolders, take_back
from personalscraper.app.library.off_catalogue import OffCatalogue, ShowOfFile
from personalscraper.app.store.correction_repository import Correction
from personalscraper.app.tunnels.model import TunnelState
from personalscraper.core import disk_space
from personalscraper.core.delete_permit import ALLOW
from personalscraper.core.identity import ItemId
from personalscraper.core.path_forms import fold_text, is_same_or_under
from personalscraper.core.sqlite import SqliteLockError
from personalscraper.episode_names import episode_span
from personalscraper.indexer.db import indexer_lock
from personalscraper.indexer.destructive_journal import OP_CLOSED, OP_DELETE, OP_MOVE
from personalscraper.indexer.episode_files import EpisodeFile, FileMove, RowTaken, follow_moves
from personalscraper.indexer.events import LibraryEpisodesCorrected
from personalscraper.indexer.folder_identity import names_another_medium
from personalscraper.indexer.library_view import IndexItem, LibraryIndex, LibraryReader
from personalscraper.indexer.release_linker import parse_episode_span
from personalscraper.lock import is_index_held, is_library_folder_held
from personalscraper.logger import get_logger
from personalscraper.naming_patterns import NamingPatterns, season_number_from_dir
from personalscraper.scraper.episode_manager import episode_file_stem, may_hold_episodes
from personalscraper.written_files import WrittenFiles

if TYPE_CHECKING:
    from personalscraper.api.torrent import TorrentItem
    from personalscraper.app.library.episode_moves import MoveJournal
    from personalscraper.app.store.store import AppStore
    from personalscraper.app.tunnels.model import Tunnel
    from personalscraper.core.event_bus import EventBus
    from personalscraper.core.filing_port import CarriedRecords

log = get_logger("app.library.episode_correction")

__all__ = [
    "CorrectionBlock",
    "CorrectionDone",
    "CorrectionPreview",
    "CorrectionState",
    "CorrectionView",
    "EpisodeCorrections",
    "EpisodeTarget",
]

#: How long a correction stays listed, with its undo.
SHOWN_S: Final = 30 * 24 * 3600.0

#: The longest name a disk holds, in bytes.
_NAME_BYTES: Final = 255

#: What a file's name takes more while it is written (:func:`~personalscraper.io_utils.atomic_write_text`).
_WRITTEN_AS: Final = ".tmp"

#: The widest span of episodes one file is said to hold.
_MAX_SPAN: Final = 60

_GIB: Final = 1024**3


class CorrectionBlock(StrEnum):
    """Why a file cannot be renamed so; nothing was touched."""

    DISK_UNREACHABLE = "disk_unreachable"
    """Its disk is not mounted."""
    UNREADABLE = "unreadable"
    """The disk, a folder or the NFO cannot be read, or is reached through a link."""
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
    NUMBER_UNREADABLE = "number_unreadable"
    """The index cannot read the number back from a name: ten thousand and over."""
    OTHER_SPAN = "other_span"
    UNKNOWN_EPISODE = "unknown_episode"
    """The show's catalogue holds no such episode."""
    UNKNOWN_SHOW = "unknown_show"
    """The show it is said to belong to is not one the library holds with its catalogue."""
    NO_FOLDER = "no_folder"
    """The library holds no episode of that show on a mounted disk: where to put the file is not known."""
    NO_SPACE = "no_space"
    """The other show's disk has not the room, the disks' floor kept."""
    EPISODE_HELD = "episode_held"
    """The library holds a file of that episode already."""
    NAME_TAKEN = "name_taken"
    """A file already bears one of the names."""
    SHARED_NAME = "shared_name"
    """Another video bears the same name: whose the companions are cannot be told."""
    SEEDING = "seeding"
    """A torrent seeds from the file itself."""
    SEEDING_UNKNOWN = "seeding_unknown"
    """Whether one does cannot be read."""
    FAILED = "failed"
    """A step failed, and the disk says that every file has the name it had."""
    OUTSIDE_SANDBOX = "outside_sandbox"
    """The folder lies outside this environment's own roots."""


#: The blocks an undo does not get out of by waiting: the correction may be closed as it is.
_CLOSABLE: Final = frozenset(
    {
        CorrectionBlock.REPLACED,
        CorrectionBlock.NAME_TAKEN,
        CorrectionBlock.EPISODE_HELD,
        CorrectionBlock.SHARED_NAME,
    }
)


@dataclass(frozen=True, slots=True)
class EpisodeTarget:
    """What a file is said to be.

    Attributes:
        season: The season, 0 for a special.
        first: Its first episode.
        last: Its last one.
        show: The show it belongs to, by provider and id; ``None`` for the show it is filed under.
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
        title: The show.
        episodes: The title of each episode it is said to be, ``None`` where the catalogue has none.
        folder: Where it goes: ``<category>/<show>/<season>``.
        renames: Each file's name before and after, the video first; empty when it cannot be done.
        left: The files of its episode whose video cannot be told: they stay under their name.
        rewrites_nfo: Whether its NFO is written again for the episode it becomes.
        block: Why it cannot be done; ``None`` when it can.
        seen: What the act gives back; empty when it cannot be done.
        taken_by: On ``name_taken``, the file that bears one of the names, when it is known.
        replaces_nfo: The NFO an earlier correction wrote under the new name, which this one's replaces.
        holds: On ``episode_held``, the files that stand there already.
        copies_to: The disk the files are copied to when it is not theirs, by its label; ``None`` otherwise.
        new_folder: The folder made for a show the library does not hold, ``<category>/<show>``; ``None`` otherwise.
        new_folder_disk: The disk it is made on, by its label.
    """

    title: str
    episodes: tuple[str | None, ...]
    folder: str
    renames: tuple[tuple[str, str], ...] = ()
    left: tuple[str, ...] = ()
    rewrites_nfo: bool = False
    block: CorrectionBlock | None = None
    seen: str = ""
    taken_by: str | None = None
    replaces_nfo: str | None = None
    holds: tuple[str, ...] = ()
    copies_to: str | None = None
    new_folder: str | None = None
    new_folder_disk: str | None = None


@dataclass(frozen=True, slots=True)
class CorrectionDone:
    """A correction, or its undo, once whole.

    Attributes:
        id: The correction.
        title: The show.
        name: The video's name now.
        files: How many files were renamed.
        left: The NFO that came after the correction, which the undo left where it is.
    """

    id: int
    title: str
    name: str
    files: int
    left: tuple[str, ...] = ()


class CorrectionState(StrEnum):
    """Where a correction made lately stands: the states 4, 5 to 7 and 8 of the table."""

    UNDER_WAY = "under_way"
    """Its files are being renamed."""
    CORRECTED = "corrected"
    """It is whole; its block says whether it can be undone, and whether it can be closed."""
    STOPPED = "stopped"
    """It, or its undo, stopped on the way."""


@dataclass(frozen=True, slots=True)
class CorrectionView:
    """One correction made lately, as the queue shows it.

    Attributes:
        id: What an undo names.
        seen: Which act it is, given back with the id by an undo or a closing.
        title: The show.
        before: The video's name before.
        after: Its name once corrected.
        at: When, epoch seconds.
        state: Where it stands.
        block: Why it cannot be undone now; ``None`` when it can, or while it is under way.
        closable: Whether it may be closed as it is: its undo will not go by itself.
        former_nfo: Whether it keeps the former NFO's text, which closing it drops.
        show: The provider and the id the file's show is known by; ``None`` when that is not known.
        stays: Of one that stopped, where each of its files is now, below the disk's root; ``None`` when that cannot be
            read, empty for the others.
        leaves: The NFO that came after the correction, which an undo would leave where it is.
        taken_by: On ``name_taken``, the file that bears one of the old names, when it is known.
    """

    id: int
    seen: str
    title: str
    before: str
    after: str
    at: float
    state: CorrectionState
    block: CorrectionBlock | None
    closable: bool
    former_nfo: bool
    show: tuple[str, str] | None
    stays: tuple[str, ...] | None = ()
    leaves: tuple[str, ...] = ()
    taken_by: str | None = None


@dataclass(frozen=True, slots=True)
class GoingFile:
    """What an act that waits its turn is named by.

    Attributes:
        title: The show.
        paths: The show's folder, in every spelling something may hold it by.
    """

    title: str
    paths: tuple[str, ...]


class _Blocked(Exception):
    """The plan cannot be made."""

    def __init__(self, block: CorrectionBlock, taken_by: str | None = None, holds: tuple[str, ...] = ()) -> None:
        """Say why.

        Args:
            block: Why.
            taken_by: On ``name_taken``, the file that bears the name.
            holds: On ``episode_held``, the files that stand there.
        """
        super().__init__(block.value)
        self.block = block
        self.taken_by = taken_by
        self.holds = holds


@dataclass(frozen=True, slots=True)
class _Plan:
    """A correction ready to be carried out.

    Attributes:
        file: The file.
        rename: What is renamed.
        left: The files of the episode that stay, their video unknown.
        title: The show.
        seen: The fingerprint of all of it.
        twins: The other files that bear the number it leaves, each by its place and its size.
        disk_id: The index's disk the files go to.
        disk: Its label.
        new_show: The show whose folder is made for this file; ``None`` when the folder is there.
    """

    file: EpisodeFile
    rename: Rename
    left: tuple[str, ...]
    title: str
    seen: str
    twins: frozenset[tuple[str, int]]
    disk_id: int
    disk: str
    new_show: DescribedShow | None = None


@dataclass(frozen=True, slots=True)
class _Place:
    """The folder a file goes to, and the show it is then of.

    Attributes:
        show: The show.
        root: The disk's root, as the index spells it.
        disk_id: The index's disk.
        disk: Its label.
        folder: ``<category>/<show>``.
        new_show: The show whose folder is to be made; ``None`` when it is there.
    """

    show: ShowOfFile
    root: Path
    disk_id: int
    disk: str
    folder: str
    new_show: DescribedShow | None = None


@dataclass(frozen=True, slots=True)
class _Ends:
    """The two disks of a correction, as they are read now.

    Attributes:
        old: The one the files were on: the old places are below it.
        new: The one they went to, the same when they stayed.
    """

    old: DiskReading
    new: DiskReading

    @classmethod
    def of(cls, correction: Correction, read: dict[Path, DiskReading] | None = None) -> _Ends:
        """Read them.

        Args:
            correction: The correction.
            read: The disks already read.

        Returns:
            Both.
        """
        read = {} if read is None else read
        old = read.setdefault(correction.root, DiskReading(correction.root))
        return cls(old, read.setdefault(correction.dest_root, DiskReading(correction.dest_root)))


@dataclass(frozen=True, slots=True)
class _Back:
    """An undo ready to be carried out.

    Attributes:
        rename: What is renamed.
        leaves: The NFO that came after the correction, which stays.
    """

    rename: Rename
    leaves: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _Client:
    """What the torrent client answered.

    Attributes:
        torrents: Every torrent; ``None`` when no client is configured.
        answered: Whether it did.
    """

    torrents: Sequence[TorrentItem] | None
    answered: bool = True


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


def _refused(block: CorrectionBlock, taken_by: str | None = None) -> AppConflict:
    """The refusal a block is answered with.

    Args:
        block: Why.
        taken_by: On ``name_taken``, the file that bears the name.

    Returns:
        ``library.correction_refused``, its reason among its facts.
    """
    params = {"reason": block.value} if taken_by is None else {"reason": block.value, "name": taken_by}
    return AppConflict("The file cannot be renamed so.", code=RefusalCode.LIBRARY_CORRECTION_REFUSED, params=params)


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
        records: Callable[[], AbstractContextManager[CarriedRecords]],
        torrents: Callable[[], Sequence[TorrentItem] | None],
        bus: EventBus,
        written: WrittenFiles,
        min_free_gb: float,
        clock: Callable[[], float] = time.time,
        shows: ShowFolders | None = None,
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
            written: The record of the files the application writes, which the corrected NFO enters.
            min_free_gb: The library disks' floor (``thresholds.min_free_space_disk_gb``), kept by a copy.
            clock: The epoch clock.
            shows: What makes the folder of a show the library does not hold; ``None`` offers no such show.
        """
        self._queue = queue
        self._index = index
        self._index_db = index_db
        self._store = store
        self._deletion = deletion
        self._journal = journal
        self._written = written
        self._min_free_gb = min_free_gb
        self._records = records
        self._torrents = torrents
        self._bus = bus
        self._clock = clock
        self._shows = shows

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
            AppNotFound: ``library.file_not_waiting`` when the file does not wait any more.
            AppUnavailable: ``library.unavailable``.
        """
        del actor  # authorised by ``@requires``
        with open_reader(self._index) as reader:
            show, file = self._queue.waiting_file(reader, file_id)
            title = show.row.title
            other = self._other_show(reader, file, target)
            if other is not None:
                show, title = other[0], other[0].row.title
            named = tuple(
                None if (known := show.catalogue.get((target.season, number))) is None else known.title
                for number in target.numbers
            )
            try:
                plan = self._plan(reader, *self._queue.waiting_file(reader, file_id), target)
                self._free_of_torrents(plan.rename.root, plan.rename.moves, self._ask_client())
            except _Blocked as exc:
                return CorrectionPreview(
                    title=title,
                    episodes=named,
                    folder="",
                    block=exc.block,
                    taken_by=exc.taken_by,
                    holds=exc.holds,
                )
        return CorrectionPreview(
            title=plan.title,
            copies_to=None if plan.rename.to_root is None else plan.disk,
            new_folder=None if plan.new_show is None else plan.new_show.folder,
            new_folder_disk=None if plan.new_show is None else plan.disk,
            episodes=named,
            folder=str(plan.rename.video.new.parent),
            renames=tuple((move.old.name, move.new.name) for move in plan.rename.moves),
            left=plan.left,
            rewrites_nfo=plan.rename.nfo is not None,
            seen=plan.seen,
            replaces_nfo=None if plan.rename.stale is None else plan.rename.stale[0].name,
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
            AppNotFound: ``library.file_not_waiting`` when the file does not wait any more; nothing is touched.
            AppConflict: ``library.locked``, ``library.folders_changed`` or ``library.correction_refused``: every file
                has the name it had.
            AppInternalError: ``internal`` when it stopped on the way: the correction is listed as stopped, and its
                undo puts back the rest.
            AppUnavailable: ``library.unavailable``.
        """
        plan = self._as_shown(file_id, target, seen)
        made = plan.new_show is not None
        folders = self._folders(plan.rename.root, plan.rename.dest_root, plan.rename.video, made=made)
        with ExitStack() as locks:
            # BOTH FOLDERS AT ONCE: ``_hold`` takes them in the order of their keys, whichever way the file goes.
            self._deletion._hold(locks, folders, wait_s=wait_s)
            self._hold_index(locks, wait_s)
            # THE FOLDERS ARE HELD NOW: anything written there while the locks were awaited changes the plan.
            plan = self._as_shown(file_id, target, seen)
            self._inside_sandbox(folders)
            self._judge_torrents(plan.rename)
            now = self._clock()
            # READ HERE, NEVER THE PREVIEW'S: it is what tells this very video from another at the undo.
            size, mtime = _sizes(plan.rename.root / plan.rename.video.old)
            kept = Correction(
                id=0,
                by=actor.account_id,
                title=plan.title,
                disk_id=plan.file.disk_id,
                root=plan.rename.root,
                moves=plan.rename.moves,
                size_bytes=size,
                mtime_ns=mtime,
                nfo_before=plan.rename.nfo_before,
                begun_at=now,
                twins=plan.twins,
                to_disk_id=None if plan.rename.to_root is None else plan.disk_id,
                to_root=plan.rename.to_root,
            )
            journeys = self._brought_alone(plan.rename, size, mtime)
            corrections = self._store.corrections
            corrections.expire(before=now - SHOWN_S)
            correction_id = corrections.begin(kept)
            if plan.new_show is not None:
                self._make_folder(plan.new_show, target, correction_id)

            def unchanged() -> None:
                """Leave nothing of the act: every file has the name it had."""
                self._take_back(actor, corrections.correction(correction_id))
                corrections.forget(correction_id)

            place, nfo, mark = plan.rename.nfo_place, plan.rename.nfo, ""
            if place is not None and nfo is not None:
                mark = " " + nfo_mark(PurePosixPath(place.relative_to(plan.rename.dest_root)), nfo.encode())
            self._carry_out(
                actor,
                plan.rename,
                (plan.file.disk_id, plan.disk_id),
                carries=_leaves_folder(plan.rename.root, plan.rename.dest_root, plan.rename.video),
                unchanged=unchanged,
                mark=mark,
            )
            corrections.done(correction_id, self._clock())
            self._journeys_follow(plan.rename, journeys)
            if place is not None and nfo is not None:
                self._written.note(place)
            self._deletion._drain_outbox()
        log.info("app.library.episode_corrected", correction=correction_id, files=len(plan.rename.moves))
        self._told(plan.rename)
        if plan.new_show is not None:
            self._read_folder(plan.disk_id, plan.rename.dest_root / plan.new_show.folder)
        return CorrectionDone(correction_id, plan.title, plan.rename.video.new.name, len(plan.rename.moves))

    @requires("undoEpisodeCorrection")
    def undo(
        self, actor: Actor, correction_id: int, *, seen: str, wait_s: float = LIBRARY_FOLDER_WAIT_S
    ) -> CorrectionDone:
        """Put a corrected file, its companions and its NFO back where they were.

        Args:
            actor: Who asks; authorised by ``@requires``.
            correction_id: The correction.
            seen: What the page showed of it (:attr:`Correction.seen`): another correction is never touched for it.
            wait_s: How long it waits for a folder something holds, before ``library.locked``.

        Returns:
            What was put back.

        Raises:
            AppNotFound: ``library.correction_gone`` when no such correction stands.
            AppConflict: ``library.locked`` or ``library.correction_refused``: every file is where it was before the
                undo.
            AppInternalError: ``internal`` when it stopped on the way: it is listed as stopped, and can be taken up
                again.
        """
        # JUDGED BEFORE THE LOCKS TOO: a folder that is gone has none to take, and its reason is to be said.
        correction, _ = self._judged_back(correction_id, seen)
        folders = self._folders(correction.root, correction.dest_root, correction.moves[0])
        with ExitStack() as locks:
            self._deletion._hold(locks, folders, wait_s=wait_s)
            self._hold_index(locks, wait_s)
            correction, back = self._judged_back(correction_id, seen)
            self._inside_sandbox(folders)
            if back.rename.moves:
                self._judge_torrents(back.rename)
            # A COPY IS REMOVED ONLY NOW, when nothing can refuse the act any more. Only a cut leaves two copies of a
            # file: what stands at the old place of a whole correction was put there since.
            if correction.to_root is not None and not correction.whole:
                self._drop_twins(actor, correction)
                correction, back = self._judged_back(correction_id, seen)
            rename = back.rename
            journeys = self._brought_alone(rename, correction.size_bytes, correction.mtime_ns)
            corrections = self._store.corrections
            came = tuple(one for move in rename.moves if (one := move.reversed()) not in correction.moves)
            # KNOWN BEFORE THE FIRST RENAME: cut from here on, the undo is listed as stopped, and taken up again.
            back_at = (fold_text(str(correction.moves[0].old)), correction.size_bytes)
            corrections.undoing(correction_id, self._clock(), (*correction.moves, *came), back=back_at)

            def unchanged() -> None:
                """Say the correction whole again, unless some files are back already since an undo cut before."""
                if correction.undo_begun_at is None or not _some_back(correction):
                    corrections.not_undone(correction_id)

            self._carry_out(actor, rename, (correction.dest_disk_id, correction.disk_id), unchanged=unchanged)
            self._take_back(actor, correction)
            corrections.forget(correction_id)
            self._journeys_follow(rename, journeys)
            self._deletion._drain_outbox()
        log.info("app.library.episode_correction_undone", correction=correction_id, files=len(rename.moves))
        self._told(rename)
        if correction.made is not None:
            self._read_folder(correction.dest_disk_id, _made_folder(correction))
        name = rename.video.new.name
        return CorrectionDone(correction_id, correction.title, name, len(rename.moves), back.leaves)

    @requires("dismissEpisodeCorrection")
    def dismiss(self, actor: Actor, correction_id: int, *, seen: str, wait_s: float = LIBRARY_FOLDER_WAIT_S) -> None:
        """Close a correction whose undo will not go: its files stay where they are.

        No file is renamed: the index's lock, which every correction and undo holds from before its first rename to
        its end, says that this one is over. A stopped act may have made a show folder: it goes when it holds only
        what the act made, under its own lock.

        Args:
            actor: Who asks; authorised by ``@requires``.
            correction_id: The correction.
            seen: What the page showed of it (:attr:`Correction.seen`): another correction is never touched for it.
            wait_s: How long it waits for the index, before ``library.locked``.

        Raises:
            AppNotFound: ``library.correction_gone`` when no such correction stands.
            AppConflict: ``library.locked``; ``library.folders_changed`` when it can be undone, or may be later;
                ``library.correction_refused`` when the seeding records could not follow. It stands then.
        """
        cut = self._standing(correction_id, seen)
        folder = _made_folder(cut) if cut.made is not None and not cut.whole else None
        if folder is not None and not folder.is_dir():
            folder = None
        with ExitStack() as locks:
            if folder is not None:
                # FOLDER THEN INDEX, as every act takes them.
                plan = self._plan_of(cut.dest_root, folder.relative_to(cut.dest_root).as_posix(), made=True)
                self._deletion._hold(locks, [plan], wait_s=wait_s)
                self._inside_sandbox([plan])
            self._hold_index(locks, wait_s)
            one = self._standing(correction_id, seen)
            disk = _Ends.of(one)
            with open_reader(self._index) as reader:
                block = self._block_of(one, _HeldFiles.of(reader.episode_files()), disk)
            if block not in _CLOSABLE:
                raise _changed()
            video = {str(one.moves[0].new), str(one.moves[0].old)}
            stays = [place for place, at in _found(one, disk) if place not in video or _is_the_video(one, at)]
            if not one.whole:
                self._follow_where_left(one, disk)
            detail = f"closed as it is: {', '.join(stays) or 'none of its files is there'}"
            place = one.dest_root / one.moves[0].new
            self._journal.record(op=OP_CLOSED, path=place, actor=f"web:{actor.account_id}", detail=detail)
            if folder is not None:
                self._take_back(actor, one)
            self._store.corrections.forget(correction_id)
        log.info("app.library.episode_correction_dismissed", correction=correction_id, files=len(stays))
        self._bus.emit(LibraryEpisodesCorrected(files=1))
        if folder is not None:
            self._read_folder(one.dest_disk_id, folder)

    def _follow_where_left(self, one: Correction, disk: _Ends) -> None:
        """Make the seeding records, then the index, name the files where a stopped act left them.

        They follow at the end of an act: one that was cut left them naming the place before.

        Args:
            one: The act.
            disk: Its disks, as they are read now.

        Raises:
            AppConflict: ``library.correction_refused`` when the records cannot be written; the index's are left to
                the next scan.
        """
        forward = one.done_at is None
        ways = one.moves if forward else tuple(move.reversed() for move in one.moves)
        before, after = (disk.old, disk.new) if forward else (disk.new, disk.old)
        source, dest = (one.root, one.dest_root) if forward else (one.dest_root, one.root)
        disks = (one.disk_id, one.dest_disk_id) if forward else (one.dest_disk_id, one.disk_id)
        followed = []
        for way in ways:
            now = after.find(way.new)
            if now is None or before.find(way.old) is not None:
                continue
            if way.new in (one.moves[0].new, one.moves[0].old) and not _is_the_video(one, now):
                # Another video took the name: what is owed is owed by the one that was corrected.
                continue
            followed.append(way)
        video = one.moves[0]
        try:
            # WHERE THE VIDEO MAY LIE, what was owed of it holds: a doubt on which file is there keeps the claim.
            with (
                self._records() as records,
                records.carrying_filed(one.root / video.old, one.dest_root / video.new)
                if _leaves_folder(one.root, one.dest_root, video)
                else nullcontext(),
            ):
                pass
            self._records_follow(source, dest, followed)
        except Exception as exc:  # nothing was written, and the act stands
            log.warning("app.library.correction_records_unwritten", error=type(exc).__name__, exc_info=True)
            raise _refused(CorrectionBlock.FAILED) from exc
        try:
            follow_moves(self._index_db, disks[0], source, followed, to_disk_id=disks[1], to_root=dest)
        except (RowTaken, OSError, sqlite3.Error):
            log.warning("app.library.correction_index_unwritten", exc_info=True)

    def _records_follow(self, source: Path, dest: Path, moves: Sequence[FileMove]) -> None:
        """Point the seeding records at files renamed already.

        Args:
            source: The root the old places are below.
            dest: The root of the new ones.
            moves: The renames.
        """
        with self._records() as records, ExitStack() as following:
            for move in moves:
                following.enter_context(records.moving_filed(source / move.old, dest / move.new))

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
        """The corrections made lately that stand, each read on the disk as it is now.

        One that a crash stopped, and whose files are all back, is no correction: it leaves here.

        Args:
            actor: Who reads; authorised by ``@requires``.

        Returns:
            Them: those that stopped, then the latest first.
        """
        del actor  # authorised by ``@requires``
        corrections = self._store.corrections.corrections(since=self._clock() - SHOWN_S)
        if not corrections:
            return ()
        disks: dict[Path, DiskReading] = {}
        standing = []
        for one in corrections:
            if one.whole or not self._settled(one, _Ends.of(one, disks)):
                standing.append(one)
        with open_reader(self._index) as reader:
            files = _HeldFiles.of(reader.episode_files())
            rows = {row.item_id: row for row in reader.live_items() if row.kind == "show"}
        client: _Client | None = None
        found = []
        for one in standing:
            under_way = not one.whole and self._under_way(one)
            block: CorrectionBlock | None = None
            taken_by: str | None = None
            leaves: tuple[str, ...] = ()
            if not under_way:
                try:
                    back = self._way_back(one, files, _Ends.of(one, disks))
                    if back.rename.moves:
                        client = client or self._ask_client()
                        self._free_of_torrents(back.rename.root, back.rename.moves, client)
                    leaves = back.leaves
                except _Blocked as exc:
                    block, taken_by = exc.block, exc.taken_by
            filed = [rows[item] for item in files.shows_in(one.moves[0].new) if item in rows]
            found.append(
                CorrectionView(
                    id=one.id,
                    seen=one.seen,
                    title=one.title,
                    before=one.moves[0].old.name,
                    after=one.moves[0].new.name,
                    at=one.begun_at,
                    state=(
                        CorrectionState.UNDER_WAY
                        if under_way
                        else CorrectionState.CORRECTED
                        if one.whole
                        else CorrectionState.STOPPED
                    ),
                    block=block,
                    closable=block in _CLOSABLE,
                    former_nfo=one.nfo_before is not None,
                    show=catalogue_key(filed[0].ids, filed[0].canonical_provider) if len(filed) == 1 else None,
                    stays=() if one.whole or under_way else _where_or_unknown(one, _Ends.of(one, disks)),
                    leaves=leaves,
                    taken_by=taken_by,
                )
            )
        return tuple(found)

    def _under_way(self, one: Correction) -> bool:
        """Whether an act not ended is being carried out: it holds the index and the show's folder.

        Args:
            one: The act.

        Returns:
            Whether both are held.
        """
        folder = one.root / _folder_of(one)
        return is_index_held(self._index_db) and is_library_folder_held(folder, self._deletion._data_dir)

    def _settled(self, one: Correction, disk: _Ends) -> bool:
        """Drop an act a crash stopped, whose files are all back: the index and the records follow, and it is over.

        Args:
            one: The act.
            disk: Its disks, as they are read now.

        Returns:
            Whether it is over; ``False`` too while something writes the index, and when what names the files cannot
            follow: it stays listed, with where its files are.
        """
        try:
            if not _as_before(one, disk):
                return False
            with ExitStack() as locks:
                if one.made is not None:
                    # FOLDER THEN INDEX, as every act takes them: one that is held is left, and settled later.
                    folder = "/".join(one.moves[0].new.parts[:2])
                    self._deletion._hold(locks, [self._plan_of(one.dest_root, folder, made=True)], wait_s=0)
                self._hold_index(locks, 0)
                now = self._store.corrections.correction(one.id)
                if now is None:
                    return True
                if now.whole or not _as_before(now, _Ends.of(now)) or (now.made is None) != (one.made is None):
                    return False
                if now.to_root is not None:
                    _drop_parts(now)
                back = [move.reversed() for move in now.moves]
                self._records_follow(now.dest_root, now.root, back)
                follow_moves(
                    self._index_db, now.dest_disk_id, now.dest_root, back, to_disk_id=now.disk_id, to_root=now.root
                )
                self._take_back(None, now)
                self._store.corrections.forget(now.id)
            if now.made is not None:
                # An undo cut at its end had the folder's row entered: the index reads it again, or forgets it.
                self._read_folder(now.dest_disk_id, _made_folder(now))
        except Exception as exc:  # noqa: BLE001 — whatever cannot be read or written: nothing is said that was not seen
            log.warning("app.library.correction_not_settled", correction=one.id, error=type(exc).__name__)
            return False
        log.info("app.library.correction_settled", correction=one.id)
        self._bus.emit(LibraryEpisodesCorrected(files=1))
        return True

    def going(self, file_id: int, target: EpisodeTarget, seen: str) -> GoingFile:
        """What a correction touches, for an act that waits its turn.

        Args:
            file_id: The file.
            target: What it is.
            seen: The fingerprint confirmed.

        Returns:
            The show and its folder.

        Raises:
            AppNotFound: ``library.file_not_waiting``.
            AppConflict: ``library.folders_changed`` or ``library.correction_refused``.
        """
        plan = self._as_shown(file_id, target, seen)
        ends = _ends_of(plan.rename.root, plan.rename.dest_root, plan.rename.video)
        return self._going(plan.title, ends, made=plan.new_show is not None)

    def going_back(self, correction_id: int, seen: str) -> GoingFile:
        """What an undo touches, for an act that waits its turn.

        Args:
            correction_id: The correction.
            seen: What the page showed of it (:attr:`Correction.seen`): another correction is never touched for it.

        Returns:
            The show and its folder.

        Raises:
            AppNotFound: ``library.correction_gone``.
            AppConflict: ``library.correction_refused`` when the folder is not reached.
        """
        one = self._standing(correction_id, seen)
        return self._going(one.title, _ends_of(one.root, one.dest_root, one.moves[0]))

    def going_closed(self, correction_id: int, seen: str) -> GoingFile:
        """What closing a correction is named by, for an act that waits its turn.

        It renames no file; it removes a show folder the act made only when it holds nothing but what the act put.

        Args:
            correction_id: The correction.
            seen: What the page showed of it (:attr:`Correction.seen`): another correction is never touched for it.

        Returns:
            The show and its folder, which may be gone.

        Raises:
            AppNotFound: ``library.correction_gone``.
        """
        one = self._standing(correction_id, seen)
        folders = _ends_of(one.root, one.dest_root, one.moves[0])
        return GoingFile(one.title, tuple(str(root / folder) for root, folder in folders))

    def _going(self, title: str, folders: Sequence[tuple[Path, str]], *, made: bool = False) -> GoingFile:
        """Name what is touched, in every spelling a dispatch may lock it by.

        Args:
            title: The show.
            folders: Each show folder touched: its disk's root, and its place below.
            made: Whether the last one is not there yet, the act making it.

        Returns:
            Them.

        Raises:
            AppConflict: ``library.correction_refused`` when a folder is not reached.
        """
        plans = [
            self._plan_of(root, folder, made=made and at == len(folders) - 1)
            for at, (root, folder) in enumerate(folders)
        ]
        paths = [str(one) for plan in plans for one in (*(one for _root, one in plan.targets), *plan.spelled)]
        return GoingFile(title, tuple(dict.fromkeys(paths)))

    def _folders(self, root: Path, dest_root: Path, video: FileMove, *, made: bool = False) -> list[_DeletionPlan]:
        """Name the show folders a move touches, to the locks and the sandbox guard.

        Args:
            root: The root the video's old place is below.
            dest_root: That of its new one.
            video: The video's move.
            made: Whether the folder it enters is not there yet, the act making it.

        Returns:
            One, or two.

        Raises:
            AppConflict: ``library.correction_refused`` when a folder is not reached.
        """
        ends = _ends_of(root, dest_root, video)
        return [self._plan_of(at, folder, made=made and n == len(ends) - 1) for n, (at, folder) in enumerate(ends)]

    def copies(self, file_id: int, target: EpisodeTarget, seen: str) -> bool:
        """Whether a correction copies files from a disk to another, which takes too long to be waited for.

        Args:
            file_id: The file.
            target: What it is.
            seen: The fingerprint confirmed.

        Returns:
            Whether it does.

        Raises:
            AppNotFound: ``library.file_not_waiting``.
            AppConflict: ``library.folders_changed`` or ``library.correction_refused``.
        """
        if target.show is None:
            return False
        plan = self._as_shown(file_id, target, seen)
        return plan.new_show is not None or plan.rename.to_root is not None

    def undo_copies(self, correction_id: int, seen: str) -> bool:
        """Whether an undo copies files back from another disk.

        Args:
            correction_id: The correction.
            seen: What the page showed of it.

        Returns:
            Whether it does.

        Raises:
            AppNotFound: ``library.correction_gone``.
        """
        one = self._standing(correction_id, seen)
        return one.to_root is not None or one.made is not None

    def _standing(self, correction_id: int, seen: str) -> Correction:
        """Read a correction that can still be undone or closed.

        Args:
            correction_id: The correction.
            seen: What the page showed of it (:attr:`Correction.seen`): another correction is never touched for it.

        Returns:
            It.

        Raises:
            AppNotFound: ``library.correction_gone``, thirty days after a whole one too.
            AppConflict: ``library.folders_changed`` when it is not the one that was shown.
        """
        found = self._store.corrections.correction(correction_id)
        if found is None or (found.whole and found.begun_at < self._clock() - SHOWN_S):
            raise AppNotFound("No such correction stands.", code=RefusalCode.LIBRARY_CORRECTION_GONE)
        if found.seen != seen:
            raise _changed()
        return found

    def _as_shown(self, file_id: int, target: EpisodeTarget, seen: str) -> _Plan:
        """Make the plan again and hold it to what was confirmed.

        Args:
            file_id: The file.
            target: What it is.
            seen: The fingerprint confirmed.

        Returns:
            The plan.

        Raises:
            AppNotFound: ``library.file_not_waiting``.
            AppConflict: ``library.folders_changed`` or ``library.correction_refused``.
        """
        with open_reader(self._index) as reader:
            show, file = self._queue.waiting_file(reader, file_id)
            try:
                plan = self._plan(reader, show, file, target)
            except _Blocked as exc:
                raise _refused(exc.block, exc.taken_by) from exc
        if plan.seen != seen:
            raise _changed()
        return plan

    def _plan(self, reader: LibraryReader, show: ShowOfFile, file: EpisodeFile, target: EpisodeTarget) -> _Plan:
        """Say every rename of a correction, over the index and the disk as they are now.

        Args:
            reader: The open index.
            show: The file's show.
            file: The file.
            target: What it is said to be.

        Returns:
            The plan.

        Raises:
            _Blocked: It cannot be done.
        """
        if target.last - target.first != file.numbers[-1] - file.numbers[0]:
            raise _Blocked(CorrectionBlock.OTHER_SPAN)
        other = self._other_show(reader, file, target)
        dest = show if other is None else other[0]
        if target.show is not None and other is None and not self._is_its_show(reader, file, target.show):
            unheld = self._shows is not None and not reader.holders(*target.show, "show")
            raise _Blocked(CorrectionBlock.NO_FOLDER if unheld else CorrectionBlock.UNKNOWN_SHOW)
        if not target.first <= target.last <= target.first + _MAX_SPAN or not dest.knows(target.season, target.numbers):
            raise _Blocked(CorrectionBlock.UNKNOWN_EPISODE)
        if not file.mounted or file.mount_path is None:
            raise _Blocked(CorrectionBlock.DISK_UNREACHABLE)
        self._not_stopped(file)
        # A show may have several rows: every one of them holds its episodes.
        rows = (
            {row.item_id for row in reader.holders(show.provider, show.provider_id, "show")} | {file.item_id}
            if other is None
            else other[1]
        )
        files = tuple(reader.episode_files())
        held = tuple(
            one.name
            for one in files
            if one.file_id != file.file_id
            and one.item_id in rows
            and one.season == target.season
            and set(one.numbers) & set(target.numbers)
        )
        if held:
            raise _Blocked(CorrectionBlock.EPISODE_HELD, holds=held)
        root = Path(file.mount_path)
        try:
            _reached(root, file.media_folder)
            if names_another_medium(root / file.media_folder, "show", show.row.ids):
                raise _Blocked(CorrectionBlock.OTHER_MEDIUM)
            place = _place_of(show, other, rows, files, file, target.season)
            return self._plan_on_disk(root, file, place, target, _HeldFiles.of(files))
        except (OSError, UnicodeDecodeError) as exc:
            log.warning("app.library.correction_unreadable", file_id=file.file_id, error=type(exc).__name__)
            raise _Blocked(CorrectionBlock.UNREADABLE) from exc

    def _other_show(
        self, reader: LibraryReader, file: EpisodeFile, target: EpisodeTarget
    ) -> tuple[ShowOfFile, set[ItemId], DescribedShow | None] | None:
        """The other show a file is said to belong to.

        Args:
            reader: The open index.
            file: The file.
            target: What it is said to be.

        Returns:
            It, its rows, and what its folder would be when the library holds it not; ``None`` when the file stays in
            its show, or the show named cannot be chosen.
        """
        if target.show is None or self._is_its_show(reader, file, target.show):
            return None
        held = self._queue.held_show(reader, *target.show)
        if held is not None:
            return (*held, None)
        if self._shows is None or reader.holders(*target.show, "show"):
            return None
        try:
            new = self._shows.describe(*target.show, file.size_bytes)
        except Exception as exc:
            log.warning("app.library.correction_show_not_described", error=type(exc).__name__, exc_info=True)
            return None
        if new is None:
            return None
        provider, provider_id = target.show
        row = IndexItem(
            item_id=ItemId(0),
            kind="show",
            title=new.title,
            title_sort=new.title,
            original_title=None,
            year=None,
            category_id="",
            overview=None,
            ids={provider: int(provider_id)},
            canonical_provider=provider,
            poster_url=None,
            has_local_poster=False,
            date_created=0,
            date_provider_read=None,
        )
        return ShowOfFile(row, provider, provider_id, new.catalogue), set(), new

    def _is_its_show(self, reader: LibraryReader, file: EpisodeFile, show: tuple[str, str]) -> bool:
        """Whether an id names the show a file is filed under.

        Args:
            reader: The open index.
            file: The file.
            show: The provider and the id.

        Returns:
            Whether it does.
        """
        return file.item_id in {row.item_id for row in reader.holders(*show, "show")}

    def _not_stopped(self, file: EpisodeFile) -> None:
        """Refuse a file whose correction, or its undo, was cut in the middle.

        Args:
            file: The file.

        Raises:
            _Blocked: ``stopped``.
        """
        place = fold_text(str(PurePosixPath(file.directory.strip("/")) / file.name))
        for cut in self._store.corrections.corrections(since=self._clock()):
            if not cut.whole and place in {fold_text(str(one)) for one in (cut.moves[0].old, cut.moves[0].new)}:
                raise _Blocked(CorrectionBlock.STOPPED)

    def _plan_on_disk(
        self,
        root: Path,
        file: EpisodeFile,
        place: _Place,
        target: EpisodeTarget,
        files: _HeldFiles,
    ) -> _Plan:
        """Say every rename over the folder's content.

        Args:
            root: The disk's root, as the index spells it.
            file: The file.
            place: Where it goes, and the show it is then of.
            target: What it is said to be.
            files: Every episode file of the index.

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
        show, dest = place.show, place.root
        season = _season_dir(dest, place.folder, target.season)
        if (dest / season).is_dir():
            _no_link(dest, season)
        _free_on_disk(dest / season, target.season, target.numbers, but=video)
        entry = show.catalogue[(target.season, target.first)]
        title = entry.title or f"Episode {target.first}"
        stem = episode_file_stem(NamingPatterns(), target.season, target.first, title, target.last)
        if parse_episode_span(stem + video.suffix) != (target.first, target.last):
            raise _Blocked(CorrectionBlock.NUMBER_UNREADABLE)
        moves, left, ours = _named(root, dest, video, companions, season, stem, self._wrote)
        # A folder still to be made is on the disk of what is above it.
        there = next(one for one in (dest / place.folder, *(dest / place.folder).parents) if one.is_dir())
        if not same_disk(video.parent, there):
            # A copy is written under a longer name first.
            if any(len(os.fsencode(part_of(dest / move.new).name)) > _NAME_BYTES for move in moves):
                raise _Blocked(CorrectionBlock.NAME_TOO_LONG)
            size = sum(os.lstat(root / move.old).st_size for move in moves)
            # The dispatch's own rule: the floor kept, and room for one and a half times what arrives.
            if disk_space.free_for_filing(there) < max(self._min_free_gb * _GIB, size * 1.5):
                raise _Blocked(CorrectionBlock.NO_SPACE)
        nfo = nfo_before = None
        nfo_new = nfo_of(moves[0].new, [move.new for move in moves])
        nfo_at = next((move for move in moves if move.new == nfo_new), None)
        if nfo_at is not None:
            nfo_before = (root / nfo_at.old).read_bytes().decode("utf-8")
            nfo = nfo_for(root / nfo_at.old, [_facts(show, target.season, number) for number in target.numbers])
        # WITH NO NFO OF ITS OWN, the video takes the one that is there: it describes this very episode.
        stale = None if ours is None or nfo is None else (ours, (dest / ours).read_bytes().decode("utf-8"))
        state = [
            file.file_id,
            str(root),
            [[str(one.old), str(one.new), *_sizes(root / one.old)] for one in moves],
            [show.provider, show.provider_id, target.season, target.first, target.last],
            nfo_before,
            sorted(left),
            None if stale is None else [str(stale[0]), stale[1]],
            str(dest),
        ]
        return _Plan(
            file=file,
            rename=Rename(root, moves[0], moves, nfo, nfo_before, stale=stale, to_root=None if dest == root else dest),
            disk_id=place.disk_id,
            disk=place.disk,
            left=tuple(sorted(left)),
            title=show.row.title,
            seen=hashlib.sha256(json.dumps(state, ensure_ascii=True).encode()).hexdigest()[:32],
            twins=_bearers(root, moves[0], files, at=moves[0].old),
            new_show=place.new_show,
        )

    def _judged_back(self, correction_id: int, seen: str) -> tuple[Correction, _Back]:
        """Read a correction and say the renames that undo it.

        Args:
            correction_id: The correction.
            seen: What the page showed of it (:attr:`Correction.seen`): another correction is never touched for it.

        Returns:
            Both.

        Raises:
            AppNotFound: ``library.correction_gone``.
            AppConflict: ``library.correction_refused`` when it cannot be undone.
        """
        correction = self._standing(correction_id, seen)
        with open_reader(self._index) as reader:
            files = _HeldFiles.of(reader.episode_files())
        try:
            return correction, self._way_back(correction, files, _Ends.of(correction))
        except _Blocked as exc:
            raise _refused(exc.block, exc.taken_by) from exc

    def _block_of(self, correction: Correction, files: _HeldFiles, disk: _Ends) -> CorrectionBlock | None:
        """Say why a correction cannot be undone, the torrent client aside.

        Args:
            correction: The correction.
            files: Every episode file of the index.
            disk: Its disk, as it is read now.

        Returns:
            Why; ``None`` when it can.
        """
        try:
            self._way_back(correction, files, disk)
        except _Blocked as exc:
            return exc.block
        return None

    def _way_back(self, correction: Correction, files: _HeldFiles, disk: _Ends) -> _Back:
        """Say the renames that undo a correction, over the disk as it is now.

        Of an act that stopped in the middle, only the files still under their new name are renamed; what names the
        others follows with them.

        Args:
            correction: The correction.
            files: Every episode file of the index.
            disk: Its disk.

        Returns:
            The renames.

        Raises:
            _Blocked: It cannot be undone.
        """
        root, dest, video = correction.root, correction.dest_root, correction.moves[0]
        try:
            if not (disk.old.reachable and disk.new.reachable):
                raise _Blocked(CorrectionBlock.DISK_UNREACHABLE)
            there = [move for move in correction.moves if disk.new.find(move.new) is not None]
            former = disk.old.find(video.old)
            at = disk.new.find(video.new) or (None if correction.whole else former)
            if at is None:
                raise _Blocked(CorrectionBlock.REPLACED)
            for folder_root, folder in _ends_of(root, dest, video):
                if deletable_folder((str(folder_root), folder)) is None:
                    raise _Blocked(CorrectionBlock.UNREADABLE)
            if not _is_the_video(correction, at):
                raise _Blocked(CorrectionBlock.REPLACED)
            came, leaves = _came_since(correction)
            there += came
            twins = correction.to_root is not None and not correction.whole
            _names_free(dest, root, (move.reversed() for move in there), twins=twins)
            if video in there:
                # One whose video is back already goes to its end: its files are half under one number, half the other.
                # Those that bore its number when it was corrected are what was there: it goes back beside them.
                twin = twins and former is not None and is_twin(former, at)
                if _bearers(root, video, files, at=video.old if twin else video.new) - correction.twins:
                    raise _Blocked(CorrectionBlock.EPISODE_HELD)
            nfo, now = _former_nfo(correction, there)
        except (OSError, UnicodeDecodeError) as exc:
            raise _Blocked(CorrectionBlock.UNREADABLE) from exc
        back = tuple(move.reversed() for move in there)
        rename = Rename(
            dest,
            video.reversed(),
            back,
            nfo,
            now,
            already=tuple(one for move in correction.moves if (one := move.reversed()) not in back),
            to_root=None if correction.to_root is None else root,
        )
        return _Back(rename, leaves)

    def _ask_client(self) -> _Client:
        """List the torrents of the client.

        Returns:
            What it answered, or that it did not.
        """
        try:
            return _Client(self._torrents())
        except Exception as exc:  # noqa: BLE001 — whatever its library raises, whether a torrent seeds is not known
            log.warning("app.library.correction_client_unread", error=type(exc).__name__)
            return _Client(None, answered=False)

    def _free_of_torrents(self, root: Path, moves: Sequence[FileMove], client: _Client) -> None:
        """Know that no torrent has its content where the files are.

        Args:
            root: The disk's root.
            moves: The renames.
            client: What the torrent client answered.

        Raises:
            _Blocked: One has, or it cannot be known.
        """
        if not client.answered:
            raise _Blocked(CorrectionBlock.SEEDING_UNKNOWN)
        if client.torrents is None:
            if not self._owes_nothing(root, PurePosixPath(*moves[0].old.parts[:2])):
                raise _Blocked(CorrectionBlock.SEEDING_UNKNOWN)
            return
        files = [root / move.old for move in moves]
        for torrent in client.torrents:
            if torrent.content_path:
                if any(is_same_or_under(file, torrent.content_path) for file in files):
                    raise _Blocked(CorrectionBlock.SEEDING)
            elif not torrent.save_path or any(is_same_or_under(file, torrent.save_path) for file in files):
                raise _Blocked(CorrectionBlock.SEEDING_UNKNOWN)

    def _owes_nothing(self, root: Path, folder: PurePosixPath) -> bool:
        """Whether the seeding records say that nothing filed in a show's folder is owed.

        ASKED OF THE FOLDER, as a dispatch records it: which of its files a torrent brought is written nowhere, and the
        file asked alone would be answered « nothing is owed ».

        Args:
            root: The disk's root.
            folder: ``<category>/<show>``.

        Returns:
            Whether they do; ``False`` when they cannot be read, or nobody can say.
        """
        try:
            permit = self._deletion.permit
            return permit is not None and permit.may_delete(root / folder) is ALLOW
        except Exception as exc:  # noqa: BLE001 — ``ObligationsUnreadable`` or whatever else: unknown is never free
            log.warning("app.library.correction_obligations_unread", error=type(exc).__name__)
            return False

    def _judge_torrents(self, rename: Rename) -> None:
        """Refuse the act while a torrent may seed from its files.

        Args:
            rename: The renames.

        Raises:
            AppConflict: ``library.correction_refused``.
        """
        try:
            self._free_of_torrents(rename.root, rename.moves, self._ask_client())
        except _Blocked as exc:
            raise _refused(exc.block, exc.taken_by) from exc

    def _plan_of(self, root: Path, folder: str, *, made: bool = False) -> _DeletionPlan:
        """Name a show's folder to the deletion's locks and sandbox guard, in the disk's and the index's spelling.

        Args:
            root: The disk's root.
            folder: ``<category>/<show>``.
            made: Whether it is not there yet: it is locked by the name it is to take.

        Returns:
            What :meth:`LibraryDeletion._hold` locks.

        Raises:
            AppConflict: ``library.correction_refused`` when the folder is not reached.
        """
        try:
            if not DiskReading(root).reachable:
                raise _refused(CorrectionBlock.DISK_UNREACHABLE)
            target = deletable_folder((str(root), folder))
            if target is None and made and not os.path.lexists(root / folder):
                target = (root.resolve(), root.resolve() / folder)
        except OSError as exc:  # a mount that is dead answers nothing
            raise _refused(CorrectionBlock.UNREADABLE) from exc
        if target is None:
            raise _refused(CorrectionBlock.UNREADABLE)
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

    def _wrote(self, root: Path, place: PurePosixPath) -> bool:
        """Whether an NFO is what an earlier correction wrote there, letter for letter: the journal says it.

        Args:
            root: The disk's root.
            place: The NFO.

        Returns:
            Whether it is; ``False`` when the journal cannot be read.

        Raises:
            OSError: The NFO cannot be read.
        """
        return self._journal.says(op=OP_MOVE, under=root, said=nfo_mark(place, (root / place).read_bytes()))

    def _make_folder(self, show: DescribedShow, target: EpisodeTarget, correction_id: int) -> None:
        """Make the folder of a show the library does not hold, the file proved and its new names free.

        Args:
            show: The show described.
            target: What the file is said to be.
            correction_id: The correction, kept already: it keeps what the folder holds before the folder is there.

        Raises:
            AppConflict: ``library.correction_refused``: nothing was made, and the correction is forgotten.
        """
        assert self._shows is not None and target.show is not None  # a described show comes from both
        corrections = self._store.corrections
        # ASKED AGAIN HERE: the disk may have gone since the plan.
        if not DiskReading(show.root).reachable:
            corrections.forget(correction_id)
            raise _refused(CorrectionBlock.DISK_UNREACHABLE)
        try:
            self._shows.make(show, *target.show, target.season, partial(corrections.made, correction_id))
        except Exception as exc:
            log.warning("app.library.correction_folder_not_made", error=type(exc).__name__, exc_info=True)
            corrections.forget(correction_id)
            raise _refused(CorrectionBlock.FAILED) from exc

    def _take_back(self, actor: Actor | None, correction: Correction | None) -> None:
        """Remove the folder a correction made, its files gone back, when it holds nothing else. It never raises.

        Args:
            actor: Who asked; ``None`` for an act a crash stopped.
            correction: The correction.
        """
        if correction is None or correction.made is None:
            return
        folder = _made_folder(correction)
        by = "correction" if actor is None else f"web:{actor.account_id}"
        try:
            gone = take_back(
                folder,
                correction.made,
                record=lambda path: self._journal.record_strict(
                    op=OP_DELETE, path=path, actor=by, detail="correction-folder"
                ),
            )
        except Exception as exc:
            log.warning("app.library.correction_folder_left", error=type(exc).__name__, exc_info=True)
            return
        if not gone:
            log.warning("app.library.correction_folder_left", error="holds more than the act put there")

    def _read_folder(self, disk_id: int, folder: Path) -> None:
        """Have the index read a folder a correction made or took back. It never raises.

        Args:
            disk_id: The index's disk.
            folder: The folder.
        """
        if self._shows is None:
            return
        try:
            self._shows.index(disk_id, folder)
        except Exception:  # the files are where they are: the next scan reads them
            log.warning("app.library.correction_folder_not_read", exc_info=True)
        self._bus.emit(LibraryEpisodesCorrected(files=1))

    def _drop_twins(self, actor: Actor, correction: Correction) -> None:
        """Bring back to one each file a cut between two disks left in two copies, and drop the copies under way.

        Only a copy whose bytes are read to be those of the file at its old place goes; the old place keeps it.

        Args:
            actor: Who asked.
            correction: The correction.

        Raises:
            AppConflict: ``library.correction_refused``: nothing was removed that was not a second copy.
        """
        disk = _Ends.of(correction)
        try:
            _drop_parts(correction)
            for move in correction.moves:
                old, new = disk.old.find(move.old), disk.new.find(move.new)
                if old is None or new is None or not is_twin(old, new):
                    continue
                self._journal.record_strict(
                    op=OP_DELETE, path=new, actor=f"web:{actor.account_id}", detail=f"{move.old} = {move.new}"
                )
                drop_twin(old, new)
        except NameTaken as exc:
            raise _refused(CorrectionBlock.NAME_TAKEN, Path(str(exc)).name) from exc
        except OSError as exc:
            raise _refused(CorrectionBlock.UNREADABLE) from exc

    def _brought_alone(self, rename: Rename, size: int, mtime_ns: int) -> list[Tunnel]:
        """The journeys that brought this very video and no other, where the file itself proves it.

        Args:
            rename: The move, before it is made.
            size: The video's size.
            mtime_ns: Its date.

        Returns:
            Those filed into the folder the video leaves for another show's; none when it stays in its show.
        """
        if not _leaves_folder(rename.root, rename.dest_root, rename.video):
            return []
        folder = rename.root / "/".join(rename.video.old.parts[:2])
        proof = (size, mtime_ns // 1_000_000_000)
        found = []
        for one in self._store.tunnels.filed_into(str(folder)):
            if one.state is not TunnelState.DONE or len(one.brought_files) != 1:
                continue
            _inode, its_size, its_mtime = one.brought_files[0].split(":")
            if (int(its_size), int(its_mtime) // 1_000_000_000) == proof:
                found.append(one)
        return found

    def _journeys_follow(self, rename: Rename, journeys: Sequence[Tunnel]) -> None:
        """Name the folder the video went to where those journeys, and their records, named the one it left.

        Never fails the move: the files are there, and what they owe holds their new place already.

        Args:
            rename: The move, made.
            journeys: What :meth:`_brought_alone` found before it.
        """
        video = rename.video
        for one in journeys:
            try:
                new = rename.dest_root / "/".join(video.new.parts[:2])
                if one.info_hash is not None:
                    with self._records() as records:
                        left = rename.root / video.old.parent
                        records.refile(one.info_hash, left.parent, new)
                        records.refile(one.info_hash, left, rename.dest_root / video.new.parent)
                one.filed_path = str(new)
                self._store.tunnels.save(one)
            except Exception:  # a record that lags; the permit holds the new place already
                log.warning("app.library.correction_journey_not_followed", tunnel=one.id, exc_info=True)

    def _carry_out(
        self,
        actor: Actor,
        rename: Rename,
        disks: tuple[int, int],
        *,
        unchanged: Callable[[], None],
        mark: str = "",
        carries: bool = False,
    ) -> None:
        """Rename, then read on the disk what came of it.

        Args:
            actor: Who asked.
            rename: The renames.
            disks: The index's disks: the one the files are on, and the one they go to.
            carries: Whether the video leaves its show for another: what is owed is then asked of its new place too.
            unchanged: Called when it failed and the disk says every file has the name it had: the act is over.
            mark: What the journal's intent says besides.

        Raises:
            AppConflict: ``library.correction_refused``: every file has the name it had, read on the disk.
            AppInternalError: ``internal``: it stopped on the way, and stays listed so.
        """
        source, dest = disks
        try:
            with self._records() as records:
                video = rename.video
                carry_out(
                    rename,
                    journal=self._journal,
                    records=records,
                    follow=lambda moves: follow_moves(
                        self._index_db, source, rename.root, moves, to_disk_id=dest, to_root=rename.dest_root
                    ),
                    follow_back=lambda moves: follow_moves(
                        self._index_db, dest, rename.dest_root, moves, to_disk_id=source, to_root=rename.root
                    ),
                    claims=(
                        partial(records.carrying_filed, rename.root / video.old, rename.dest_root / video.new)
                        if carries
                        else nullcontext
                    ),
                    actor=f"web:{actor.account_id}",
                    mark=mark,
                )
        except Exception as exc:
            if isinstance(exc, HalfMoved) or not _untouched(rename):
                raise self._stopped(exc) from exc
            log.warning("app.library.correction_failed", error=type(exc).__name__, exc_info=True)
            unchanged()
            taken_name = isinstance(exc, NameTaken)
            raise _refused(CorrectionBlock.NAME_TAKEN if taken_name else CorrectionBlock.FAILED) from exc
        if not _all_renamed(rename):
            raise self._stopped(None)

    def _stopped(self, exc: Exception | None) -> AppInternalError:
        """Tell the screens that an act stopped on the way: it is listed, with where each file is.

        Args:
            exc: What stopped it; ``None`` when nothing failed and the disk does not show the new names.

        Returns:
            What is raised.
        """
        log.error("app.library.correction_stopped", detail=str(exc), exc_info=exc)
        self._bus.emit(LibraryEpisodesCorrected(files=1))
        return AppInternalError("The renaming stopped on the way.", code=RefusalCode.INTERNAL)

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
            entered = plex.refresh(rename.dest_root / video.new.parent)
            left = [rename.root / video.old]
            gone = self._deletion._plex_gone(plex)
            gone.owe(left)
            gone.tell(left, clean_bundles=False)
        except Exception:  # the files are renamed: Plex finds them at its next scan
            log.warning("app.library.correction_plex_failed", exc_info=True)
            return
        log.info("app.library.correction_plex", refreshed=entered)


def _found(correction: Correction, disk: _Ends) -> list[tuple[str, Path]]:
    """Where the files of a correction are now.

    Args:
        correction: The correction.
        disk: Its disks, as they are read now.

    Returns:
        Each one's place below its disk's root and its path, the video first. Where both its names are borne, the one
        the act did not give it is a newcomer's; of a whole correction, any old name is.

    Raises:
        OSError: It cannot be read.
    """
    found: list[tuple[str, Path]] = []
    for move in correction.moves:
        new, old = (disk.new, move.new), (disk.old, move.old)
        given, former = (new, old) if correction.undo_begun_at is None else (old, new)
        names = (given,) if correction.whole else (given, former)
        borne = [(str(place), at) for reading, place in names if (at := reading.find(place)) is not None]
        if move is correction.moves[0]:
            borne = [one for one in borne if _is_the_video(correction, one[1])] or borne
        found += borne[:1]
    return found


def _is_the_video(correction: Correction, place: Path) -> bool:
    """Whether a file is the video that was corrected, and not another one under its name.

    Args:
        correction: The correction, with the size and the date read right before the rename.
        place: The file.

    Returns:
        Whether it is. Across two disks the dates are compared to the second, a disk's own precision.

    Raises:
        OSError: It cannot be read.
    """
    size, mtime = _sizes(place)
    fine = 1 if correction.to_root is None else 1_000_000_000
    return (size, mtime // fine) == (correction.size_bytes, correction.mtime_ns // fine)


def _as_before(correction: Correction, disk: _Ends) -> bool:
    """Whether every file of a correction is back where it was, and its NFO says again what it said.

    Args:
        correction: The correction.
        disk: Its disks, as they are read now.

    Returns:
        Whether it is.

    Raises:
        OSError: It cannot be read.
    """
    video = disk.old.find(correction.moves[0].old)
    if video is None or not _is_the_video(correction, video):
        return False
    nfo_at = _nfo_move(correction)
    if any(disk.new.find(move.new) is not None for move in correction.moves if move != nfo_at):
        return False
    if nfo_at is None or correction.nfo_before is None:
        return nfo_at is None or disk.new.find(nfo_at.new) is None
    # ITS OWN SAYS WHAT IT SAID, SO IT IS BACK: one under the new name is another act's, which this one never moved.
    nfo = disk.old.find(nfo_at.old)
    return nfo is not None and nfo.read_bytes() == correction.nfo_before.encode("utf-8")


def _untouched(rename: Rename) -> bool:
    """Whether every file an act was to rename still has the name it had, and its NFO the text.

    Args:
        rename: The act.

    Returns:
        Whether it does; ``False`` too when the disk cannot be read: nothing is said that was not read.
    """
    disk = DiskReading(rename.root)
    try:
        if any(disk.find(move.old) is None for move in rename.moves):
            return False
        # ACROSS TWO DISKS the old name still borne is not enough: a second copy may stand at the new one.
        if rename.to_root is not None:
            there = DiskReading(rename.to_root)
            if any(there.find(move.new) is not None for move in rename.moves):
                return False
        if rename.nfo is None or rename.nfo_before is None or rename.nfo_place is None:
            return True
        now = rename.nfo_place.relative_to(rename.dest_root)
        was = next((move.old for move in rename.moves if move.new == PurePosixPath(now)), PurePosixPath(now))
        nfo = disk.find(was)
        return nfo is not None and nfo.read_bytes() == rename.nfo_before.encode("utf-8")
    except OSError:
        log.warning("app.library.correction_disk_unread", exc_info=True)
        return False


def _all_renamed(rename: Rename) -> bool:
    """Whether every file of an act has its new name.

    Args:
        rename: The act.

    Returns:
        Whether it does; ``False`` too when the disk cannot be read.
    """
    old, new = DiskReading(rename.root), DiskReading(rename.dest_root)
    try:
        return all(new.find(move.new) is not None and old.find(move.old) is None for move in rename.moves)
    except OSError:
        log.warning("app.library.correction_disk_unread", exc_info=True)
        return False


def _nfo_move(correction: Correction) -> FileMove | None:
    """The move of a correction's own NFO.

    Args:
        correction: The correction.

    Returns:
        It; ``None`` when the video had none.
    """
    corrected = nfo_of(correction.moves[0].new, [move.new for move in correction.moves])
    return next((move for move in correction.moves if move.new == corrected), None)


def _folder_of(correction: Correction) -> str:
    """The show's folder a correction renames in.

    Args:
        correction: The correction.

    Returns:
        ``<category>/<show>``.
    """
    return "/".join(correction.moves[0].old.parts[:2])


def _made_folder(correction: Correction) -> Path:
    """The folder a correction made, whichever way its renames read now.

    Args:
        correction: The correction.

    Returns:
        It.
    """
    return correction.dest_root / "/".join(correction.moves[0].new.parts[:2])


def _ends_of(root: Path, dest_root: Path, video: FileMove) -> list[tuple[Path, str]]:
    """The show folders a video's move touches.

    Args:
        root: The root its old place is below.
        dest_root: That of its new one.
        video: Its move.

    Returns:
        Each folder's disk root and ``<category>/<show>``; one when the video stays in its show.
    """
    ends = [(root, "/".join(video.old.parts[:2])), (dest_root, "/".join(video.new.parts[:2]))]
    return ends if _leaves_folder(root, dest_root, video) else ends[:1]


def _leaves_folder(root: Path, dest_root: Path, video: FileMove) -> bool:
    """Whether a move takes its video out of its show's folder: another name, or one name on another disk.

    Args:
        root: The root its old place is below.
        dest_root: That of its new one.
        video: The video's move.

    Returns:
        Whether it does.
    """
    return root != dest_root or fold_text("/".join(video.old.parts[:2])) != fold_text("/".join(video.new.parts[:2]))


def _place_of(
    show: ShowOfFile,
    other: tuple[ShowOfFile, set[ItemId], DescribedShow | None] | None,
    rows: Collection[ItemId],
    files: Sequence[EpisodeFile],
    file: EpisodeFile,
    season: int,
) -> _Place:
    """The folder a file goes to: its own, another show's, or one still to be made.

    Args:
        show: The file's show.
        other: The other show it is said to belong to; ``None`` when it stays in its own.
        rows: The rows of the show it goes to.
        files: Every episode file of the index.
        file: The file.
        season: The season it enters.

    Returns:
        The folder.

    Raises:
        _Blocked: ``no_folder``, ``unreadable`` or ``other_medium``.
        OSError: A sheet cannot be read.
    """
    if other is None:
        assert file.mount_path is not None  # the caller refused an unmounted file
        return _Place(show, Path(file.mount_path), file.disk_id, file.disk, file.media_folder)
    dest, _, new = other
    if new is not None:
        return _Place(dest, new.root, new.disk_id, new.disk, new.folder, new_show=new)
    return _other_folder(dest, rows, files, file, season)


def _reached(root: Path, folder: str) -> None:
    """Refuse a show folder that cannot be worked in, its disk judged as it is now.

    The index says a disk is mounted as it was at the last scan: one unplugged since is said away, never unreadable.

    Args:
        root: The disk's root, as the index spells it.
        folder: ``<category>/<show>``.

    Raises:
        _Blocked: ``disk_unreachable`` or ``unreadable``.
        OSError: The disk does not answer.
    """
    if not DiskReading(root).reachable:
        raise _Blocked(CorrectionBlock.DISK_UNREACHABLE)
    if deletable_folder((str(root), folder)) is None:
        raise _Blocked(CorrectionBlock.UNREADABLE)


def _other_folder(
    show: ShowOfFile, rows: Collection[ItemId], files: Sequence[EpisodeFile], file: EpisodeFile, season: int
) -> _Place:
    """The folder of another show, checked as the file's own is.

    Args:
        show: The show.
        rows: Its rows.
        files: Every episode file of the index.
        file: The file that enters.
        season: The season it enters.

    Returns:
        The folder.

    Raises:
        _Blocked: ``no_folder``, ``unreadable`` or ``other_medium``.
        OSError: A sheet cannot be read.
    """
    place = _folder_for(show, rows, files, file, season)
    _reached(place.root, place.folder)
    if names_another_medium(place.root / place.folder, "show", show.row.ids):
        raise _Blocked(CorrectionBlock.OTHER_MEDIUM)
    return place


def _folder_for(
    show: ShowOfFile, rows: Collection[ItemId], files: Sequence[EpisodeFile], file: EpisodeFile, season: int
) -> _Place:
    """The folder of another show a file enters: the one that holds the season, else the one of most episodes.

    Args:
        show: The show.
        rows: Its rows.
        files: Every episode file of the index.
        file: The file that enters.
        season: The season it enters.

    Returns:
        The folder, on a mounted disk; among equals, one on the file's own disk.

    Raises:
        _Blocked: ``no_folder``.
    """
    held: dict[tuple[int, str], list[EpisodeFile]] = {}
    for one in files:
        if one.item_id in rows and one.mounted and one.mount_path is not None:
            held.setdefault((one.disk_id, one.media_folder), []).append(one)
    if not held:
        raise _Blocked(CorrectionBlock.NO_FOLDER)

    def rank(key: tuple[int, str]) -> tuple[bool, bool, int]:
        """Order the folders.

        Args:
            key: A disk and a folder.

        Returns:
            What it is chosen by, the greatest first.
        """
        return (any(one.season == season for one in held[key]), key[0] == file.disk_id, len(held[key]))

    disk_id, folder = max(sorted(held), key=rank)
    first = held[(disk_id, folder)][0]
    assert first.mount_path is not None  # filtered above
    return _Place(show, Path(first.mount_path), disk_id, first.disk, folder)


def _drop_parts(correction: Correction) -> None:
    """Remove the copies a cut left unfinished, on either disk: hidden files that only the act writes.

    Args:
        correction: A correction between two disks.

    Raises:
        OSError: One cannot be removed.
    """
    for move in correction.moves:
        for place in (correction.root / move.old, correction.dest_root / move.new):
            part_of(place).unlink(missing_ok=True)


def _where_or_unknown(correction: Correction, disk: _Ends) -> tuple[str, ...] | None:
    """Where the files of a stopped act are, when the disk says it.

    Args:
        correction: The act.
        disk: Its disk, as it is read now.

    Returns:
        Their places; ``None`` when the disk cannot be read.
    """
    try:
        return tuple(place for place, _at in _found(correction, disk))
    except OSError:
        return None


def _some_back(correction: Correction) -> bool:
    """Whether a file of a correction is under its old name.

    Args:
        correction: The correction.

    Returns:
        Whether one is; ``True`` too when the disk cannot be read: the act is not said whole.
    """
    disk = DiskReading(correction.root)
    try:
        return any(disk.find(move.old) is not None for move in correction.moves)
    except OSError:
        return True


def _named(
    root: Path,
    dest: Path,
    video: Path,
    companions: Sequence[str],
    season: PurePosixPath,
    stem: str,
    wrote: Callable[[Path, PurePosixPath], bool],
) -> tuple[tuple[FileMove, ...], list[str], PurePosixPath | None]:
    """Give a video and what is its own their new names.

    Args:
        root: The disk's root.
        dest: That of the disk it goes to.
        video: The video.
        companions: The files of its own name.
        season: The folder it enters.
        stem: Its new name, without its extension.
        wrote: Says whether an NFO is what an earlier correction wrote there.

    Returns:
        Every rename, the video first; the files of its episode that stay under their name; then the NFO an earlier
        correction left under the new name, if there is one.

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
    ours = None
    if (dest / season).is_dir():
        there = companions_of(dest / season / f"{stem}{video.suffix}")
        if there is None:
            raise _Blocked(CorrectionBlock.NAME_TAKEN)
        nfo = nfo_of(season / f"{stem}{video.suffix}", [season / one for one in there])
        if nfo is not None and wrote(dest, nfo):
            ours = nfo
        # A file left there by another video would pass for this one's own, an undo included.
        for one in there:
            if ours is None or one != ours.name:
                raise _Blocked(CorrectionBlock.NAME_TAKEN, one)
    _names_free(root, dest, (move for move in moves if ours is None or not same_name(move.new, ours)))
    return moves, left, ours


def _names_free(root: Path, dest: Path, moves: Iterable[FileMove], *, twins: bool = False) -> None:
    """Refuse renames to a name somebody bears.

    Args:
        root: The root the old places are below.
        dest: That of the new ones.
        moves: The renames.
        twins: Whether a second copy of the very file, left by a cut between two disks, takes no name.

    Raises:
        _Blocked: ``name_taken``, with the file that bears it.
        OSError: A folder cannot be read.
    """
    for move in moves:
        source, there = root / move.old, dest / move.new
        bearer = bearer_of(there, but=source)
        if bearer is not None:
            if twins and source.is_file() and is_twin(source, there.with_name(bearer)):
                continue
            raise _Blocked(CorrectionBlock.NAME_TAKEN, bearer)


def _came_since(correction: Correction) -> tuple[list[FileMove], tuple[str, ...]]:
    """The files that came beside a corrected video under its new name.

    A subtitle or an image is of the video, and goes back with it. An NFO describes the episode the file was corrected
    to: it stays.

    Args:
        correction: The correction.

    Returns:
        The move the correction would have made of each that goes back; then the names that stay.

    Raises:
        _Blocked: Another video bears the same name: whose they are cannot be told.
        OSError: The folder cannot be read.
    """
    video, root = correction.moves[0], correction.dest_root
    if not (root / video.new.parent).is_dir():
        return [], ()
    beside = companions_of(root / video.new)
    if beside is None:
        raise _Blocked(CorrectionBlock.SHARED_NAME)
    known = {fold_text(move.new.name) for move in correction.moves}
    came = [name for name in beside if fold_text(name) not in known]
    stay = tuple(name for name in came if name.lower().endswith(".nfo"))
    return [
        FileMove(video.old.with_name(video.old.stem + tail_of(name, video.new.stem)), video.new.with_name(name))
        for name in came
        if name not in stay
    ], stay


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
    nfo_at = _nfo_move(correction)
    if nfo_at is None or correction.nfo_before is None:
        return None, None
    if nfo_at not in there and correction.whole:
        bearer = bearer_of(correction.root / nfo_at.old)
        if bearer is not None:
            raise _Blocked(CorrectionBlock.NAME_TAKEN, bearer)
    place = correction.dest_root / nfo_at.new if nfo_at in there else correction.root / nfo_at.old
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
    if next(_holding(season_dir, season, numbers, but=but), None) is not None:
        raise _Blocked(CorrectionBlock.EPISODE_HELD)


def _holding(season_dir: Path, season: int, numbers: range, *, but: Path) -> Iterator[str]:
    """The videos of a season's folder that hold some episodes, or may.

    Args:
        season_dir: The folder; one that does not exist holds nothing.
        season: The season.
        numbers: The episodes.
        but: The file that is not looked at.

    Yields:
        Their names.

    Raises:
        OSError: The folder cannot be read.
    """
    if not season_dir.is_dir():
        return
    for name in os.listdir(season_dir):
        if not may_be_video(name) or same_name(season_dir / name, but) or (season_dir / name).is_dir():
            continue
        if may_hold_episodes(name, season, numbers):
            yield name


def _bearers(root: Path, video: FileMove, files: _HeldFiles, *, at: PurePosixPath) -> frozenset[tuple[str, int]]:
    """The other files that bear the number a video leaves, or goes back to: on the disk, and in the index.

    Args:
        root: The disk's root.
        video: The video's move, as the correction makes it.
        files: Every episode file of the index.
        at: Where the video is now.

    Returns:
        Each one's place below its disk's root and its size; none when the former name says no number.

    Raises:
        OSError: The season's folder cannot be read.
    """
    span = episode_span(video.old.name)
    if span is None:
        return frozenset()
    season, numbers = span[0], range(span[1], span[2] + 1)
    folder = video.old.parent
    found = {
        (fold_text(str(folder / name)), os.lstat(root / folder / name).st_size)
        for name in _holding(root / folder, season, numbers, but=root / at)
    }
    own = {fold_text(str(place)) for place in (video.old, video.new)}
    for one in (one for item in files.shows_in(video.old) for one in files.by_show[item]):
        place = fold_text(f"{one.directory.strip('/')}/{one.name}")
        if one.season == season and set(one.numbers) & set(numbers) and place not in own:
            found.add((place, one.size_bytes))
    return frozenset(found)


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
    entries = os.scandir(root / folder) if (root / folder).is_dir() else ()
    held = sorted(one.name for one in entries if season_number_from_dir(one.name) == season and one.is_dir())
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
