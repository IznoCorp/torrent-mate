"""What is kept apart from the library: the staging's quarantine, and the files a correction moved out of a folder.

« Abandonner » moves a staged medium into ``<staging>/_quarantine`` (:meth:`StagedMedia.discard`) and nothing ever
emptied it. Here each entry is listed with its size and where it came from, and the ones a person chose are
deleted, under the guards of every other deletion: the sandbox's roots, a journal that answers, no writer at work,
the entry's own lock, and its content still what was shown.

NOTHING A TORRENT NEEDS IS DELETED. The ingest copies a torrent that seeds and moves one that no longer does, so a
staged medium is never a seeding torrent's own files. It is proved again for each entry: the client holds no torrent
whose files are in it, and none of its files is a second name (hard link) of a file kept elsewhere. A client that
does not answer proves nothing: the entry is kept.

An entry is named by its name in the quarantine, matched against what the folder lists now: no path a client sends
ever reaches the disk.

THE FILES OF A CORRECTED FOLDER ARE LISTED BESIDE THEM (:mod:`personalscraper.former_files`). They are not in the
staging's folder: it is on another disk than the library's, where they would only go by a copy and a deletion. Each
library disk keeps its own, hidden at its root; they are listed, judged and deleted as the others are, and they alone
are given back (:meth:`Quarantine.give_back`).
"""

from __future__ import annotations

import hashlib
import os
import shutil
import stat
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Final, Protocol

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.authorise import requires
from personalscraper.app.errors import AppConflict, AppNotFound, RefusalCode
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor import hold
from personalscraper.app.tunnels.events import StagingChanged
from personalscraper.app.tunnels.staging import (
    QUARANTINE_DIR,
    DestructionJournal,
    JournalUnavailable,
    OutsideSandbox,
    SetAside,
    WriterRunning,
)
from personalscraper.conf.models.config import Config
from personalscraper.conf.sandbox_guard import SandboxGuardError, assert_all_within_sandbox
from personalscraper.core.event_bus import EventBus
from personalscraper.core.sqlite import SqliteLockError, is_mounted
from personalscraper.former_files import RECORD, GivenBack, KeptAside, LeftKept, kept_places, may_be_kept
from personalscraper.indexer.destructive_journal import (
    FAILED_PREFIX,
    INTENT_PREFIX,
    PARTIAL_PREFIX,
    AppDestructionJournal,
)
from personalscraper.lock import (
    acquire_tunnel_lock,
    library_folders_lock,
    release_tunnel_lock,
    tunnel_locks_dir_for,
)
from personalscraper.logger import get_logger
from personalscraper.written_files import WrittenFiles

if TYPE_CHECKING:
    from personalscraper.api.torrent._base import TorrentItem

__all__ = [
    "GivenBack",
    "LeftKept",
    "Quarantine",
    "QuarantineJournal",
    "QuarantineKept",
    "QuarantineUnreadable",
    "Quarantined",
    "QuarantinedEnd",
]

log = get_logger("app.tunnels.quarantine")


class QuarantineUnreadable(RuntimeError):
    """What the quarantine holds is not known: it is a link, or cannot be listed. Never said empty."""


class QuarantineKept(StrEnum):
    """Why an entry of the quarantine is not deleted."""

    #: The client holds a torrent whose files are in it.
    TORRENT_HELD = "torrent_held"
    #: One of its files is also a file kept elsewhere, under another name of the same data.
    LINKED_ELSEWHERE = "linked_elsewhere"
    #: The client does not answer: whether a torrent needs it is not known.
    CLIENT_UNREADABLE = "client_unreadable"
    #: It cannot be read whole, or is no plain file or folder.
    UNREADABLE = "unreadable"
    #: It is no longer what was shown when its deletion was confirmed.
    CHANGED = "changed"
    #: Its removal failed on the way: part of it may be gone.
    FAILED = "failed"


class QuarantineJournal(DestructionJournal, Protocol):
    """The deletion journal, which also says what was put in the quarantine."""

    def set_aside(self) -> Mapping[str, SetAside]:
        """Read what the journal says was put in the quarantine.

        Returns:
            By the path it was put at.
        """
        ...

    def record(self, path: Path, detail: str, *, actor: str = "web") -> bool:
        """Trace one destruction, with who asked it, and read it back.

        Args:
            path: What was destroyed.
            detail: What became of it.
            actor: Who destroyed it (``web:<account id>``).

        Returns:
            Whether the trace was read back.
        """
        ...


@dataclass(frozen=True, slots=True)
class Quarantined:
    """One entry of the quarantine.

    Attributes:
        id: Its name there: what a deletion names.
        title: The folder it was in the staging; its name there when the journal does not say.
        origin: Where it was, relative to the staging; ``None`` when the journal does not say.
        set_aside_at: When it was put aside; ``None`` when the journal does not say.
        size_bytes: What its files weigh.
        files: How many they are.
        state: What it holds now, which a deletion is judged against.
        kept: Why it would not be deleted; ``None`` when it would.
        former: Whether it is what a correction moved out of a library folder, which can be given back.
    """

    id: str
    title: str
    origin: str | None
    set_aside_at: float | None
    size_bytes: int
    files: int
    state: str
    kept: QuarantineKept | None
    former: bool = False


@dataclass(frozen=True, slots=True)
class QuarantinedEnd:
    """What became of one entry's deletion.

    Attributes:
        deleted: Whether it went by this call.
        kept: Why it is still there; ``None`` when it went, or was gone already.
    """

    deleted: bool
    kept: QuarantineKept | None = None


@dataclass(frozen=True, slots=True)
class _Content:
    """What an entry holds, read once.

    Attributes:
        size_bytes: What its files weigh.
        files: How many they are.
        state: The digest of their names, sizes and dates.
        linked: Whether one of them has another name on the disk.
    """

    size_bytes: int
    files: int
    state: str
    linked: bool


#: The digest of an entry that could not be read: no confirmation ever matches it.
_UNREAD: Final = ""


class Quarantine:
    """Lists the staging's quarantine and deletes what is chosen of it."""

    def __init__(
        self,
        *,
        config: Config,
        store: AppStore,
        journal: QuarantineJournal,
        torrents: Callable[[], Sequence[TorrentItem]] | None,
        bus: EventBus,
        folder_now: Callable[[int], tuple[Path, str] | None] = lambda _decision: None,
        mounted: Callable[[Path], bool] = is_mounted,
    ) -> None:
        """Bind it to where it reads and deletes.

        Args:
            config: The staging layout, and the sandbox's roots.
            store: The environment's ``app.db``, where the writer is read.
            journal: The deletion journal.
            torrents: Lists every torrent of the download client, whoever's; ``None`` when no client is configured,
                and then no torrent is held.
            bus: The process's bus, where a deletion is published.
            folder_now: The folder a correction's decision names now, whatever it was called when it lost its files,
                and its kind (``movie`` or ``tvshow``); ``None`` when no decision says.
            mounted: Whether a disk is there.
        """
        self._config = config
        self._store = store
        self._journal = journal
        self._torrents = torrents
        self._bus = bus
        self._folder_now = folder_now
        self._mounted = mounted

    @property
    def root(self) -> Path:
        """The quarantine's folder.

        Returns:
            It, there or not.
        """
        return Path(self._config.paths.staging_dir) / QUARANTINE_DIR

    @requires("readQuarantine")
    def read(self, actor: Actor) -> tuple[Quarantined, ...]:
        """List what the quarantine holds, the heaviest first.

        Args:
            actor: Who reads.

        Returns:
            Its entries; none when it does not exist.

        Raises:
            QuarantineUnreadable: What it holds is not known.
        """
        del actor  # authorised by ``@requires``
        entries = self._entries()
        said = self._journal.set_aside() if entries else {}
        torrents = self._torrent_paths() if entries else ()
        staging = Path(self._config.paths.staging_dir)
        listed: list[Quarantined] = []
        for entry in entries:
            aside = said.get(str(entry))
            origin = None if aside is None else Path(aside.origin)
            content = _content_of(entry)
            if content is None and _gone(entry):
                continue  # deleted while the list was read: gone, never « unreadable »
            listed.append(
                Quarantined(
                    id=entry.name,
                    title=entry.name if origin is None else origin.name,
                    origin=None
                    if origin is None
                    else str(origin.relative_to(staging) if origin.is_relative_to(staging) else origin),
                    set_aside_at=None if aside is None else aside.at,
                    size_bytes=0 if content is None else content.size_bytes,
                    files=0 if content is None else content.files,
                    state=_UNREAD if content is None else content.state,
                    kept=_kept(entry, content, torrents),
                )
            )
        listed.extend(self._read_kept())
        return tuple(sorted(listed, key=lambda one: (-one.size_bytes, one.title)))

    def _read_kept(self) -> list[Quarantined]:
        """List what the library's disks keep of corrected folders.

        A disk that is not there is logged, and what it keeps is listed once it is back.

        Returns:
            One entry a folder; none for a place that holds no file.
        """
        places, _whole = kept_places([disk.path for disk in self._config.disks], mounted=self._mounted)
        torrents = self._torrent_paths() if places else ()
        listed: list[Quarantined] = []
        for one in places:
            content = _content_of(one.place)
            if content is not None and content.files == 0:
                continue
            disk = next((each.id for each in self._config.disks if one.place.is_relative_to(each.path)), "")
            listed.append(
                Quarantined(
                    id=one.place.name,
                    title=one.title,
                    origin=None if one.folder is None else f"{disk}:{one.folder.parent.name}/{one.folder.name}",
                    set_aside_at=one.at or None,
                    size_bytes=0 if content is None else content.size_bytes,
                    files=0 if content is None else content.files,
                    state=_UNREAD if content is None else content.state,
                    kept=_kept(one.place, content, torrents),
                    former=one.folder is not None,
                )
            )
        return listed

    @requires("returnQuarantined")
    def give_back(self, actor: Actor, entry_id: str, *, seen: str) -> GivenBack:
        """Give a library folder back the files its correction moved out of it.

        Each goes under the name the medium bears today, in exchange for what bears it
        (:meth:`~personalscraper.former_files.KeptAside.give_back`).

        Args:
            actor: Who asks.
            entry_id: The entry's name.
            seen: Its ``state`` when it was shown.

        Returns:
            What became of each file.

        Raises:
            AppNotFound: ``media.not_found`` when no such entry is there.
            AppConflict: ``quarantine.not_returnable`` for one no correction put there; ``quarantine.folder_gone``
                when its folder is not there; ``library.folders_changed`` when it is no longer what was shown;
                ``library.locked`` while the folder is held or a writer is at work; ``library.folder_unreadable`` when
                a file could not go back: it and those after it are still kept. But for that one, nothing moved.
            QuarantineUnreadable: What is kept is not known.
            OutsideSandbox: In a sandbox, one of the two is outside its roots: nothing moved.
            JournalUnavailable: The journal does not answer: nothing moved.
        """
        kept = self._kept_named(entry_id)
        if kept is None:
            if self.path_of(entry_id) is None:
                raise AppNotFound("Nothing of that name is kept.", code=RefusalCode.MEDIA_NOT_FOUND)
            raise AppConflict("No library folder is named for it.", code=RefusalCode.QUARANTINE_NOT_RETURNABLE)
        if kept.folder is None:
            raise AppConflict("Its record cannot be read.", code=RefusalCode.QUARANTINE_NOT_RETURNABLE)
        folder, kind = self._folder_of(kept, kept.folder)
        try:
            assert_all_within_sandbox(self._config, kept.place, folder)
        except SandboxGuardError as exc:
            raise OutsideSandbox(str(exc)) from exc
        if not self._journal.reachable():
            raise JournalUnavailable("the deletion journal is unavailable")
        db_path = Path(self._config.app_db_path)
        with self._folder_held(folder), self._claimed(folder):
            content = _content_of(kept.place)
            if content is None or content.state != seen:
                raise AppConflict("It is no longer what was shown.", code=RefusalCode.LIBRARY_FOLDERS_CHANGED)
            try:
                done = kept.give_back(folder, kind, WrittenFiles(db_path), AppDestructionJournal(db_path))
            except OSError as exc:
                log.error("app.tunnels.quarantine.not_given_back", place=str(kept.place), error=str(exc))
                self._bus.emit(StagingChanged(media_id=entry_id))
                raise AppConflict("A file could not go back.", code=RefusalCode.LIBRARY_FOLDER_UNREADABLE) from exc
        self._bus.emit(StagingChanged(media_id=entry_id))
        log.info(
            "app.tunnels.quarantine.given_back",
            folder=str(folder),
            back=len(done.back),
            kept=len(done.kept),
            account_id=actor.account_id,
        )
        return done

    def _folder_of(self, kept: KeptAside, then: Path) -> tuple[Path, str]:
        """The folder a kept place's files go back to, under its name of today.

        Args:
            kept: The place.
            then: The folder's path when it lost them.

        Returns:
            It, and its kind.

        Raises:
            AppConflict: ``quarantine.folder_gone``.
        """
        now = self._folder_now(kept.decision)
        folder, kind = (then, "tvshow" if (then / "tvshow.nfo").is_file() else "movie") if now is None else now
        disk = kept.place.parent.parent
        # ON THE DISK THAT KEEPS THEM: a folder moved to another one since would only be reached by a copy.
        if not folder.is_dir() or not folder.is_relative_to(disk):
            raise AppConflict("The folder is not there.", code=RefusalCode.QUARANTINE_FOLDER_GONE)
        return folder, kind

    @contextmanager
    def _folder_held(self, folder: Path) -> Iterator[None]:
        """Hold a library folder as a dispatch does, or refuse at once.

        Args:
            folder: The folder.

        Yields:
            Once, held.

        Raises:
            AppConflict: ``library.locked``.
        """
        with ExitStack() as held:
            try:
                held.enter_context(library_folders_lock([folder], Path(self._config.paths.data_dir), timeout=0))
            except (SqliteLockError, OSError) as exc:
                raise AppConflict("The folder is held.", code=RefusalCode.LIBRARY_LOCKED) from exc
            yield

    def _kept_named(self, entry_id: str) -> KeptAside | None:
        """Find a place of the library's disks by its name.

        Args:
            entry_id: The name.

        Returns:
            It; ``None`` when no disk has it.

        Raises:
            QuarantineUnreadable: None has it, a disk is not there, and the name is one of a disk's: it is not said
                gone. A staged medium's is, whatever disk is away.
        """
        places, whole = kept_places([disk.path for disk in self._config.disks], mounted=self._mounted)
        found = next((one for one in places if one.place.name == entry_id), None)
        if found is None and not whole and may_be_kept(entry_id):
            raise QuarantineUnreadable("a disk is not there")
        return found

    @requires("deleteQuarantined")
    def delete(self, actor: Actor, entry_id: str, *, seen: str) -> QuarantinedEnd:
        """Delete one entry for good, when it is still what was shown and no torrent needs it.

        Args:
            actor: Who asks.
            entry_id: The entry's name.
            seen: Its ``state`` when the deletion was confirmed.

        Returns:
            What became of it; an entry gone already is neither deleted nor kept.

        Raises:
            QuarantineUnreadable: What the quarantine holds is not known: the entry is not said gone.
            OutsideSandbox: In a sandbox, it is outside its roots: nothing is removed.
            JournalUnavailable: The journal does not answer: nothing is removed.
            WriterRunning: A run or another writer is at work, or the entry is held: nothing is removed.
        """
        entry = self.path_of(entry_id)
        if entry is None:
            return QuarantinedEnd(deleted=False)
        try:
            assert_all_within_sandbox(self._config, entry)
        except SandboxGuardError as exc:
            raise OutsideSandbox(str(exc)) from exc
        if not self._journal.reachable():
            raise JournalUnavailable("the deletion journal is unavailable")
        # WHO DELETED IT is in the journal, as for the library's deletions (product-intent § 7).
        by = f"web:{actor.account_id}"
        with self._claimed(entry):
            # READ UNDER THE LOCK: what was judged is what goes.
            content = _content_of(entry)
            if content is None and _gone(entry):
                return QuarantinedEnd(deleted=False)  # another request deleted it while this one waited
            kept = _kept(entry, content, self._torrent_paths())
            if kept is None and (content is None or content.state != seen):
                kept = QuarantineKept.CHANGED
            if kept is not None:
                log.info("app.tunnels.quarantine.kept", entry=entry_id, reason=kept.value)
                return QuarantinedEnd(deleted=False, kept=kept)
            detail = f"Delete quarantined medium: {entry.name}"
            # BEFORE THE FIRST FILE GOES, as the library's deletion does: a process killed midway leaves its trace.
            self._journal.record(entry, f"{INTENT_PREFIX}{detail}", actor=by)
            try:
                if entry.is_dir():
                    shutil.rmtree(entry)
                else:
                    entry.unlink()
            except OSError as exc:
                self._journal.record(entry, _cut_short(detail, content, _content_of(entry)), actor=by)
                log.error("app.tunnels.quarantine.delete_failed", path=str(entry), error=str(exc))
                self._bus.emit(StagingChanged(media_id=entry_id))
                return QuarantinedEnd(deleted=False, kept=QuarantineKept.FAILED)
        journaled = self._journal.record(entry, f"{detail} at {int(time.time())}", actor=by)
        self._bus.emit(StagingChanged(media_id=entry_id))
        log.info("app.tunnels.quarantine.deleted", path=str(entry), journaled=journaled, account_id=actor.account_id)
        return QuarantinedEnd(deleted=True)

    def title_of(self, entry_id: str) -> str:
        """The title of an entry, for the act that waits on it.

        Args:
            entry_id: Its name.

        Returns:
            The folder it was; its name when the journal does not say.
        """
        places, _whole = kept_places([disk.path for disk in self._config.disks], mounted=self._mounted)
        kept = next((one for one in places if one.place.name == entry_id), None)
        if kept is not None:
            return kept.title
        aside = self._journal.set_aside().get(str(self.root / entry_id))
        return entry_id if aside is None else Path(aside.origin).name

    def path_of(self, entry_id: str) -> Path | None:
        """Find an entry by its name, among what the quarantine lists now.

        Args:
            entry_id: The name asked.

        Returns:
            Its path; ``None`` when nothing of that name is there.

        Raises:
            QuarantineUnreadable: What the quarantine holds is not known.
        """
        found = next((entry for entry in self._entries() if entry.name == entry_id), None)
        if found is not None:
            return found
        kept = self._kept_named(entry_id)
        return None if kept is None else kept.place

    def _entries(self) -> tuple[Path, ...]:
        """The quarantine's own children, hidden files left out.

        A quarantine that is itself a link is not followed: what it points at is not the staging's. NOT READ IS NOT
        EMPTY: an entry would be said gone, and its act done, with its files still there.

        Returns:
            Them; none when nothing was ever set aside.

        Raises:
            QuarantineUnreadable: It is a link, it cannot be listed, or the staging itself is not there.
        """
        root = self.root
        if root.is_symlink():
            log.warning("app.tunnels.quarantine.is_a_link", path=str(root))
            raise QuarantineUnreadable("the quarantine is a link")
        try:
            return tuple(sorted(entry for entry in root.iterdir() if not entry.name.startswith(".")))
        except FileNotFoundError as exc:
            if root.parent.is_dir():
                return ()
            log.warning("app.tunnels.quarantine.no_staging", path=str(root.parent))
            raise QuarantineUnreadable("the staging is not there") from exc
        except OSError as exc:
            log.warning("app.tunnels.quarantine.unlisted", path=str(root), error=str(exc))
            raise QuarantineUnreadable("the quarantine cannot be listed") from exc

    def _torrent_paths(self) -> tuple[str, ...] | None:
        """Where every torrent the client holds has its files, the other instances' torrents included.

        Returns:
            The paths, in the comparable spelling; ``None`` when the client does not answer.
        """
        if self._torrents is None:
            return ()
        try:
            return tuple(path for one in self._torrents() for path in _paths_of(one))
        except Exception as exc:  # noqa: BLE001 — a client that cannot list keeps every entry, whatever it raises
            # Whatever a client raises when it cannot list: it proves nothing, and the caller keeps the entry.
            log.warning("app.tunnels.quarantine.client_unreadable", error=str(exc))
            return None

    @contextmanager
    def _claimed(self, entry: Path) -> Iterator[None]:
        """Hold an entry's item lock while it is deleted, no writer running.

        Args:
            entry: The entry.

        Yields:
            Once, the lock held.

        Raises:
            WriterRunning: A writer is alive, or the entry is held.
        """
        read_writer = hold.reader(self._store)
        claim = acquire_tunnel_lock(
            entry, lambda: hold.excludes(read_writer()), tunnel_locks_dir_for(Path(self._config.paths.data_dir))
        )
        if claim is None:
            raise WriterRunning(f"deletion of {entry.name!r} refused: a writer holds the staging")
        try:
            yield
        finally:
            release_tunnel_lock(claim)


def _comparable(path: str | Path) -> str:
    """Spell a path so two names of one place are equal: links followed, and case left aside as the disk leaves it.

    Args:
        path: The path.

    Returns:
        The spelling.
    """
    return os.path.realpath(path).casefold()


def _paths_of(torrent: TorrentItem) -> tuple[str, ...]:
    """Where a torrent's files may be: its content, its folder with its name, and its folder while incomplete.

    Args:
        torrent: The torrent, as the client answers it.

    Returns:
        The paths the client states, in the comparable spelling.
    """
    stated: list[str | Path] = [] if torrent.content_path is None else [torrent.content_path]
    stated.extend(Path(folder) / torrent.name for folder in (torrent.save_path, torrent.download_path) if folder)
    return tuple(_comparable(path) for path in stated)


def _kept(entry: Path, content: _Content | None, torrents: Sequence[str] | None) -> QuarantineKept | None:
    """Why an entry may not be deleted.

    Args:
        entry: The entry.
        content: What it holds; ``None`` when it could not be read whole.
        torrents: Where the client's torrents have their files; ``None`` when it does not answer.

    Returns:
        The reason; ``None`` when it may.
    """
    if content is None:
        return QuarantineKept.UNREADABLE
    if torrents is None:
        return QuarantineKept.CLIENT_UNREADABLE
    own = _comparable(entry)
    if any(_overlap(own, path) for path in torrents):
        return QuarantineKept.TORRENT_HELD
    return QuarantineKept.LINKED_ELSEWHERE if content.linked else None


def _overlap(one: str, other: str) -> bool:
    """Whether one of two places is the other, or holds it.

    Args:
        one: A path.
        other: Another.

    Returns:
        Whether they share files.
    """
    return Path(one).is_relative_to(other) or Path(other).is_relative_to(one)


def _cut_short(detail: str, before: _Content | None, after: _Content | None) -> str:
    """Say what a deletion stopped by an error did, in the words the journal's page reads.

    Args:
        detail: The act.
        before: What the entry held.
        after: What it holds now; ``None`` when that cannot be read, which is never « nothing went ».

    Returns:
        The line: failed when nothing went, else partial, with how much did.
    """
    if before is not None and after is not None and after.state == before.state:
        return f"{FAILED_PREFIX}{detail}"
    if before is None or after is None:
        return f"{PARTIAL_PREFIX}{detail} — what is left is unreadable"
    return f"{PARTIAL_PREFIX}{detail} — {before.files - after.files} gone, {after.files} left"


def _gone(entry: Path) -> bool:
    """Whether an entry is no longer there, which a disk that answers an error does not say.

    ``os.path.lexists`` answers « no » to any error: a folder still there would leave the list, said deleted.

    Args:
        entry: The entry.

    Returns:
        ``True`` only when nothing of that name is there; ``False`` when it is, or cannot be read.
    """
    try:
        entry.lstat()
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return False


def _content_of(entry: Path) -> _Content | None:
    """Read what an entry holds, no link followed.

    Args:
        entry: The entry: a folder or a file.

    Returns:
        Its content; ``None`` when part of it cannot be read, it is itself a link, or it is no longer there.
    """

    def refuse(error: OSError) -> None:
        """Stop at a folder that cannot be listed, which ``os.walk`` would pass in silence."""
        raise error

    try:
        mode = entry.lstat().st_mode
        if stat.S_ISREG(mode):
            files = [entry]
        elif stat.S_ISDIR(mode):
            files = [Path(folder) / name for folder, _, names in os.walk(entry, onerror=refuse) for name in names]
        else:
            return None
        read = sorted((str(file.relative_to(entry.parent)), file.lstat()) for file in files)
    except OSError as exc:
        if not _gone(entry):
            log.warning("app.tunnels.quarantine.unread", path=str(entry), error=str(exc))
        return None
    # Two names of one file inside the entry go together: only a name left outside keeps the data needed.
    inside: dict[tuple[int, int], int] = {}
    for _, one in read:
        inside[one.st_dev, one.st_ino] = inside.get((one.st_dev, one.st_ino), 0) + 1
    state = hashlib.sha256()
    # What a kept place says of itself is no file of a person's: it is neither counted nor weighed.
    read = [(name, one) for name, one in read if not Path(name).name.startswith(RECORD)]
    for name, one in read:
        state.update(f"{name}\0{one.st_size}\0{one.st_mtime_ns}\n".encode("utf-8", "surrogateescape"))
    return _Content(
        size_bytes=sum(one.st_size for _, one in read),
        files=len(read),
        state=state.hexdigest(),
        linked=any(one.st_nlink > inside[one.st_dev, one.st_ino] for _, one in read),
    )
