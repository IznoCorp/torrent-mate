"""A deletion of the library whose process died half way: what is left of it, settled by what the disks show.

A medium's deletion is written down before its first file goes (``app/store/begun_deletion_repository.py``) and
forgotten once its index rows are gone. Its process holds the locks of its folders all along, and the kernel gives them
back when it dies: one found here whose folders nobody holds was cut short. Until 2026-12-30 nothing looked: the page,
the index and Plex said a film was there whose video was gone, and nothing searched for it again.

WHAT IS SETTLED IS WHAT THE DISKS SAY, never what was confirmed:

* every video still there: nothing is retired, the act is closed as not done;
* some gone: the rows of those leave the index, Plex is told, and the person is told how many remain;
* none left in a folder: its leavings (sheets, images, subtitles, empty folders) go as the deletion would have
  taken them, each folder with its line in the journal, and the medium's index row with them once no folder of it
  holds a video;
* leavings that cannot go: looked at again a few times (:data:`LEAVINGS_LOOKS`), then the person is told which folder
  stays.

« Garder ce dossier » is settled the same, as ONE act: what it had not begun on is said to remain, and the folder kept
is never touched nor advised to be deleted.

NO VIDEO IS EVER DELETED HERE (:func:`~.copies.holds_video`): only the leavings, listed one by one, are unlinked, and
only empty folders removed. A disk that is away or cannot be read settles nothing.
A file that came since the deletion began says the medium was filed again: the folder is then left as it is, and the
former videos still in it are said.

A deletion seen to its end whose act never said so (its process died in between) is read back, nothing touched: the act
is done when the journal's last line of each folder says it whole, and neither the disks nor the index hold a former
file; else it stays interrupted, with its reason.

The supervisor looks at each watch cycle, and the web process as it starts: either may be the one that is down. The
same look ends the filings of the staging area cut short after their last file
(``StagedMedia.settle_cut_filings``).
"""

from __future__ import annotations

import os
import sqlite3
import time
import unicodedata
from collections.abc import Collection, Sequence
from contextlib import ExitStack
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Literal

from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.errors import AppConflict, AppForbidden, AppRefusal
from personalscraper.app.library.copies import holds_video, is_disposable, is_video, listed
from personalscraper.app.library.deleting import LibraryDeletion, _DeletionPlan
from personalscraper.app.library.deletion import TOMBSTONE_REASON
from personalscraper.app.library.identity import Provider, parse_media_ref
from personalscraper.app.library.listing import on_a_mounted_volume, open_reader
from personalscraper.app.store.begun_deletion_repository import BegunDeletion, BegunEntry, BegunFolder
from personalscraper.app.supervisor.act_end import CUT_SHORT, UNPROVEN, ActEnd, ActResult, ends_a_deletion
from personalscraper.app.supervisor.events import RunSettled
from personalscraper.app.supervisor.ids import RunUid
from personalscraper.app.supervisor.model import (
    ActVerb,
    HandAct,
    RequestState,
    RunKind,
    RunRequest,
    RunTrigger,
)
from personalscraper.core.delete_permit import ALLOW
from personalscraper.core.identity import ItemId
from personalscraper.core.listed_absent import absence, listed_absent
from personalscraper.core.path_forms import fold_text
from personalscraper.indexer.deletion import clear_leavings, forget_copy_files, remove_items, tell_gone
from personalscraper.indexer.destructive_journal import (
    FAILED_PREFIX,
    INTENT_PREFIX,
    OP_DELETE,
    PARTIAL_PREFIX,
    intent_is_open,
    last_deletion_since,
)
from personalscraper.indexer.events import LibraryItemsDeleted
from personalscraper.indexer.folder_identity import names_another_medium
from personalscraper.lock import is_index_held
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.app.services import AppServices
    from personalscraper.app.store.store import AppStore

__all__ = ["LEAVINGS_LOOKS", "LEAVINGS_WAIT_S", "settle_cut_short", "settle_what_is_due"]

log = get_logger("app.library.cut_short")

#: How many looks try to take leavings that stay, before the person is told which folder does.
LEAVINGS_LOOKS: Final = 5

#: How long between two of them, seconds: a file another program holds is let go meanwhile.
LEAVINGS_WAIT_S: Final = 600.0


@dataclass(frozen=True)
class _Found:
    """What a folder of a deletion cut short holds now.

    Attributes:
        begun: The folder, as the deletion began on it.
        there: Whether the disk lists it still.
        kept: The medium's own videos still there, by path below it.
        leavings: The files that go with a folder that holds none of those.
        came: Whether it is no longer what the deletion left: a file came since, or its sheet names another medium.
        another: Whether its sheet names another medium: nothing in it is this one's to count any more.
    """

    begun: BegunFolder
    there: bool
    kept: frozenset[str] = frozenset()
    leavings: tuple[Path, ...] = ()
    came: bool = False
    another: bool = False

    @property
    def videos_left(self) -> int:
        """How many videos are left to delete, as the index counts a medium's."""
        return 0 if self.another else sum(map(is_video, self.kept))

    @property
    def by_hand(self) -> bool:
        """Whether it stays with nothing in it but what the application never deletes on a guess (a disc image)."""
        return self.there and not self.another and bool(self.kept) and self.videos_left == 0

    @property
    def gone(self) -> tuple[Path, ...]:
        """What Plex has no reason to list any more: the folder, or the files it lost while it stands."""
        if not os.path.lexists(self.begun.folder):
            return (self.begun.folder,)
        return tuple(self.begun.folder / name for name in sorted(self.begun.videos - self.kept))


class _Later(Exception):
    """Nothing can be settled now; nothing was."""


def settle_what_is_due(services: AppServices) -> None:
    """Look at the acts cut short, for a process that starts or a loop: it never raises.

    The deletions of the library, then the filings of « Ce n'est pas un média » whose files had all gone: one that
    fails keeps the other from nothing.

    THE ACTOR IS ASKED ONLY WHEN THERE IS SOMETHING TO SETTLE: an instance with no account says so with a warning, and
    nearly every look finds nothing.

    Args:
        services: The process's services.
    """
    system = services.credentials.system_actor

    def deletions() -> None:
        """Settle the deletions."""
        if services.app_store.begun_deletions.due(time.time()):
            services.deletion.settle_cut_short(system())

    for look in (deletions, lambda: services.acts.settle_cut_filings(system)):
        try:
            look()
        except AppForbidden:
            continue  # an instance that deletes and files nothing leaves them as they are
        except Exception:  # the supervisor looks again at each of its cycles
            log.warning("app.library.cut_short_unsettled", exc_info=True)


def settle_cut_short(deletion: LibraryDeletion, store: AppStore, app_db: Path) -> int:
    """Settle every deletion begun that nobody is at any more.

    Args:
        deletion: The library's deletion, whose locks, index and Plex are used.
        store: The environment's ``app.db``.
        app_db: Its file, whose journal holds the intents.

    Returns:
        How many were settled; those whose folders are held, or whose disk does not answer, wait for the next look.
    """
    settled = 0
    for begun in store.begun_deletions.due(time.time()):
        named = {"title": begun.title, "provider": begun.provider, "provider_id": begun.provider_id}
        try:
            with ExitStack() as held:
                deletion._hold(held, [_plan_of(begun, one) for one in begun.entries], wait_s=0)
                # READ AGAIN UNDER ITS LOCKS: its process may have ended it between the two.
                if all(one.id != begun.id for one in store.begun_deletions.rows()):
                    continue
                _Settling(deletion, store, app_db, begun).run()
        except AppConflict:
            continue  # its process is at it, or a writer of the library runs
        except _Later as later:
            log.info("app.library.cut_short_later", why=str(later), **named)
        except (AppRefusal, OSError, sqlite3.Error):
            log.warning("app.library.cut_short_failed", exc_info=True, **named)
        else:
            settled += 1
    return settled


def _plan_of(begun: BegunDeletion, entry: BegunEntry) -> _DeletionPlan:
    """The plan of one index row of a deletion written down, for its locks and its guards.

    Args:
        begun: The deletion.
        entry: The row.

    Returns:
        The plan.
    """
    return _DeletionPlan(
        ref=parse_media_ref(begun.provider, begun.provider_id),
        item_id=ItemId(entry.item_id),
        targets=tuple((one.root, one.folder) for one in begun.folders if one.item_id == entry.item_id),
        unresolved=0,
        unreachable=0,
        spelled=tuple(Path(one) for one in begun.spelled),
        kind=begun.kind,
        ids=entry.ids,
    )


class _Settling:
    """One deletion cut short, its folders held."""

    def __init__(self, deletion: LibraryDeletion, store: AppStore, app_db: Path, begun: BegunDeletion) -> None:
        """Hold what it uses.

        Args:
            deletion: The library's deletion.
            store: The environment's ``app.db``.
            app_db: Its file.
            begun: The deletion.
        """
        self._deletion = deletion
        self._store = store
        self._app_db = app_db
        self._begun = begun
        # The folders whose seeding is owed, or not known: they wait, however long, and nobody is told to delete them.
        self._owing: set[Path] = set()

    def run(self) -> None:
        """Settle it.

        EACH STEP CAN BE DONE AGAIN: this may be cut short too, and the row goes last.

        Raises:
            _Later: A disk does not answer, the index is held, or the act it is of is not settled yet.
            OSError: A disk or the store failed on the way.
            sqlite3.Error: A store refused a write.
        """
        begun = self._begun
        request = None if begun.act_uid is None else self._store.runs.get(RunUid(begun.act_uid))
        said = None if request is None else ActEnd.of(request)
        if begun.ended and (request is None or (said is not None and said.said)):
            assert begun.id is not None  # read from its row
            self._store.begun_deletions.forget(begun.id)  # as nearly always: its process said its act's end
            return
        if request is not None and request.state is not RequestState.SETTLED:
            raise _Later("its act is not settled yet")
        if is_index_held(self._deletion._index_db):
            raise _Later("the index is held")
        found = [self._look(one) for one in begun.folders]
        if begun.ended:
            self._read_back(request, found)
            return
        left = sum(one.videos_left for one in found)
        came = any(one.came for one in found)
        untouched = not came and all(one.kept == one.begun.videos for one in found) and any(one.kept for one in found)
        stuck: list[_Found] = []
        removed = 0
        if not untouched:
            # Written first, as the deletion itself does: what follows may be cut short.
            self._deletion._owe_plex([one.begun.folder for one in found if not one.kept and not one.came])
            stuck = [one for one in found if one.there and not one.kept and not one.came and not self._clear(one)]
            gone = [path for one in found for path in one.gone]
            self._deletion._owe_plex(gone)
            self._retire(found)
            # THE LAST LOOK LETS THE ROW GO: no video is left, and the person is told of the folder instead.
            again = bool(stuck) and left == 0 and (bool(self._owing) or begun.looks + 1 < LEAVINGS_LOOKS)
            removed = self._forget_medium(found, stuck if again else ())
            self._deletion._bus.emit(LibraryItemsDeleted(media_count=1))
            self._tell_folders(found)
            self._deletion._tell_plex_apart(gone)
            if again:
                self._store.begun_deletions.update(
                    replace(begun, looks=begun.looks + 1, look_from=time.time() + LEAVINGS_WAIT_S)
                )
                raise _Later(f"files stay in {', '.join(str(one.begun.folder) for one in stuck)}")
        self._close_intents(found)
        self._conclude(request, self._end(found, stuck))
        log.warning(
            "app.library.deletion_cut_short_settled",
            title=begun.title,
            provider=begun.provider,
            provider_id=begun.provider_id,
            videos_left=left,
            videos_before=_videos(found),
            came_back=came,
            folders_stay=[str(one.begun.folder) for one in stuck],
            rows_removed=removed,
        )

    def _read_back(self, request: RunRequest | None, found: Sequence[_Found]) -> None:
        """Say how an act ended whose process died once its deletion was over: read, never guessed, and nothing deleted.

        Args:
            request: The act, settled without an end.
            found: What the folders hold now.

        Raises:
            _Later: The index still holds a file that is gone.
        """
        gone = [path for one in found for path in one.gone]
        self._deletion._owe_plex(gone)
        self._retire(found)
        self._deletion._bus.emit(LibraryItemsDeleted(media_count=1))
        self._tell_folders(found)
        self._deletion._tell_plex_apart(gone)
        # GONE WHOLE BY THE JOURNAL, what a folder holds now came after it: it is no leaving of this deletion.
        whole = [one for one in found if self._is_whole(one.begun.folder)]
        stay = [one for one in found if one.there and not one.kept and not one.came and one not in whole]
        end = self._end(found, stay)
        if end.result is ActResult.DONE and len(whole) < len(found):
            end = ActEnd(ActResult.INTERRUPTED, UNPROVEN)
        self._conclude(request, end)
        log.warning(
            "app.library.deletion_end_read_back",
            title=self._begun.title,
            provider=self._begun.provider,
            provider_id=self._begun.provider_id,
            result=end.result.value,
            code=end.code,
        )

    def _is_whole(self, folder: Path) -> bool:
        """Whether the journal's last line of this deletion on a folder says that it went whole.

        Args:
            folder: The folder.

        Returns:
            Whether it does; an intent, a failure or a removal in part is no whole one.
        """
        begun = self._begun
        last = last_deletion_since(self._app_db, path=folder, actor=begun.actor, since=begun.begun_at)
        return last == self._detail

    def _conclude(self, request: RunRequest | None, end: ActEnd) -> None:
        """Say the end and forget the deletion, together.

        Args:
            request: The request it ran under, settled.
            end: How it ended.
        """
        with self._store.immediate():
            ended = self._say(request, end)
            assert self._begun.id is not None  # read from its row
            self._store.begun_deletions.forget(self._begun.id)
        if ended is not None:
            self._deletion._bus.emit(ended)

    def _look(self, begun: BegunFolder) -> _Found:
        """Read what one folder holds now.

        Args:
            begun: The folder.

        Returns:
            What it holds.

        Raises:
            _Later: Its disk is away, or no listing answers for it: an absent disk is never « every video is gone ».
        """
        folder = begun.folder
        if not on_a_mounted_volume(begun.root):
            raise _Later(f"the disk of {folder} is away")
        absent = absence(folder, begun.root)
        if absent is None:
            raise _Later(f"{folder} cannot be read")
        if absent:
            return _Found(begun, there=False)
        if folder.is_symlink() or not folder.is_dir():
            raise _Later(f"{folder} is no folder")
        kept: set[str] = set()
        leavings: list[Path] = []
        ids = next(one.ids for one in self._begun.entries if one.item_id == begun.item_id)
        came = another = names_another_medium(folder, self._begun.kind, ids)
        try:
            for name, path in listed(folder):
                # A LINE OF ITS DIRECTORY THAT CANNOT BE REACHED answers nothing: raised, it settles nothing.
                found = path.lstat()
                confirmed = found.st_ctime <= self._begun.begun_at
                if confirmed and name in begun.videos:
                    kept.add(name)
                elif not holds_video(name, found.st_size) and (
                    is_disposable(name) or (confirmed and name in begun.others)
                ):
                    leavings.append(path)
                else:
                    came = True
        except OSError as exc:
            raise _Later(f"{folder} cannot be read whole: {exc}") from exc
        if not on_a_mounted_volume(begun.root):
            raise _Later(f"the disk of {folder} went away")
        return _Found(begun, True, frozenset(kept), tuple(leavings), came, another)

    def _clear(self, found: _Found) -> bool:
        """Take the leavings of a folder that holds none of the medium's own files, its line in the journal first.

        Args:
            found: The folder.

        Returns:
            Whether the folder went; when it did not, or might not be touched, why is logged.
        """
        begun, folder = self._begun, found.begun.folder
        plan = _DeletionPlan(
            ref=parse_media_ref(begun.provider, begun.provider_id),
            item_id=ItemId(found.begun.item_id),
            targets=((found.begun.root, folder),),
            unresolved=0,
            unreachable=0,
            kind=begun.kind,
            ids={},
        )
        why = ""
        if self._deletion._judged_in_sandbox(plan, Provider(begun.provider)) != (0, 0):
            why = "the sandbox's guard"
        else:
            try:
                if self._deletion._required_permit().may_delete(folder) is not ALLOW:
                    why = "what it owes"
            except Exception as exc:  # noqa: BLE001 — what is owed is unknown: unknown is never deleted
                why = f"what it owes is unknown: {exc}"
            if why:
                self._owing.add(folder)
        if not why and not self._deletion._journal.reachable():
            why = "the journal does not answer"
        if not why:
            if not self._is_open(folder):
                self._write(folder, f"{INTENT_PREFIX}{self._detail}")
            if clear_leavings(folder, found.leavings):
                return True
            why = "files could not be removed"
        log.warning("app.library.cut_short_leavings_kept", folder=str(folder), why=why, looks=begun.looks + 1)
        return False

    @property
    def _detail(self) -> str:
        """What the journal says of the medium, as the deletion's own lines do."""
        return f"{self._begun.actor}: media {self._begun.provider}/{self._begun.provider_id}"

    def _is_open(self, folder: Path) -> bool:
        """Whether the journal holds a line on a folder that nothing closed.

        Args:
            folder: The folder.

        Returns:
            Whether it does.
        """
        return intent_is_open(self._app_db, op=OP_DELETE, path=folder, actor=self._begun.actor)

    def _write(self, folder: Path, said: str) -> None:
        """Write a line of the journal.

        Args:
            folder: What it is on.
            said: Its detail.
        """
        self._deletion._journal.record(
            op=OP_DELETE, path=folder, actor=self._begun.actor, detail=said, run_uid=self._begun.run_uid
        )

    def _retire(self, found: Sequence[_Found]) -> None:
        """Have the index forget the files that are gone.

        Args:
            found: The folders.

        Raises:
            _Later: It still holds one of them.
        """
        for one in found:
            tell_gone(one.begun.folder, self._deletion._index_db)
        self._deletion._drain_outbox()
        if self._still_live(found):
            raise _Later("the index did not retire every file")

    def _still_live(self, found: Sequence[_Found]) -> bool:
        """Whether the index holds live a file that is gone from one of the folders.

        Args:
            found: The folders.

        Returns:
            Whether it does.
        """
        roots = {one.begun.folder: one.begun.root for one in found}
        with open_reader(self._deletion._index) as reader:
            copies = [copy for entry in self._begun.entries for copy in reader.item_copies(ItemId(entry.item_id))]
        for copy in copies:
            if copy.mount_path is None:
                continue
            for spelling in copy.spellings:
                folder = Path(copy.mount_path).resolve() / spelling
                root = next((root for one, root in roots.items() if _same(one, folder)), None)
                if root is not None and any(listed_absent(folder / file.name, root) for file in copy.files):
                    return True
        return False

    def _forget_medium(self, found: Sequence[_Found], waiting: Collection[_Found]) -> int:
        """Remove each index row that holds no file any more, and point the one that stays at the folder kept.

        A ROW IS THE MEDIUM'S ONLY WHILE IT HOLDS ITS ID: a number is given again to another medium.

        Args:
            found: The folders.
            waiting: Those looked at again later, whose row stays until then.

        Returns:
            How many rows were removed.
        """
        begun, index_db = self._begun, self._deletion._index_db
        with open_reader(self._deletion._index) as reader:
            held = {int(row.item_id) for row in reader.holders(begun.provider, begun.provider_id, _kind(begun))}
            live = reader.live_folders([ItemId(one.item_id) for one in begun.entries])
        removed = 0
        for entry in begun.entries:
            item = ItemId(entry.item_id)
            if entry.item_id not in held:
                continue
            if entry.stays:
                if begun.kept is not None and Path(begun.kept[1]).is_dir():
                    disk, folder = begun.kept
                    forget_copy_files(index_db, item, [], kept_disk=disk, kept_folder=Path(folder))
                continue
            its = [one for one in found if one.begun.item_id == entry.item_id]
            if live.get(item) or any(one.kept or one.came or one in waiting for one in its):
                continue
            # A ROW WHOSE FOLDERS THE JOURNAL NAMES IS TRACED BY THEM; one that went with none has a line of its own.
            named = any(
                last_deletion_since(self._app_db, path=one.begun.folder, actor=begun.actor, since=begun.begun_at)
                is not None
                for one in its
            )
            journal = None if named else self._deletion._journal
            removed += remove_items(index_db, [item], journal=journal, actor=begun.actor, reason=TOMBSTONE_REASON)
        return removed

    def _tell_folders(self, found: Sequence[_Found]) -> None:
        """Tell what waits for a word on a folder that it went.

        Args:
            found: The folders.
        """
        gone = [one.begun.folder for one in found if not os.path.lexists(one.begun.folder)]
        spelled = [one for one in self._begun.spelled if any(_same(Path(one), folder) for folder in gone)]
        if gone and self._deletion.on_deleted is not None:
            self._deletion.on_deleted(list(dict.fromkeys((*map(str, gone), *spelled))))

    def _close_intents(self, found: Sequence[_Found]) -> None:
        """Close the journal's lines nothing closed, by how each folder ended.

        Args:
            found: The folders.
        """
        for one in found:
            folder = one.begun.folder
            if not self._is_open(folder):
                continue
            lost = len(one.begun.videos) - len(one.kept)
            if not os.path.lexists(folder):
                said = self._detail
            elif lost or not (one.kept or one.came):  # its videos, or some of its leavings
                said = f"{PARTIAL_PREFIX}{self._detail} — cut short, {lost} gone, {len(one.kept)} left"
            else:
                said = f"{FAILED_PREFIX}{self._detail}"
            self._write(folder, said)

    def _end(self, found: Sequence[_Found], stuck: Sequence[_Found]) -> ActEnd:
        """How the deletion ended, by what is left of what was to go.

        Args:
            found: The folders.
            stuck: Those whose leavings could not go.

        Returns:
            Done when nothing is; else what remains, and what a later read of the acts needs to see it finished.
        """
        begun = self._begun
        left = sum(one.videos_left for one in found)
        stay = [one for one in found if one.by_hand or (one in stuck and one.begun.folder not in self._owing)]
        if left == 0 and not stay:
            return ActEnd(ActResult.DONE)
        params: dict[str, Any] = {
            "videosLeft": left,
            "videosBefore": _videos(found),
            "foldersLeft": [one.begun.name for one in stay],
            "folderKept": None if begun.kept is None else _kept_name(*begun.kept),
            "filedAgain": any(one.came and not one.another for one in found),
            "look": {
                "kind": begun.kind,
                "entries": [one.item_id for one in begun.entries],
                "folders": [one.begun.name for one in found],
                "stay": [[str(one.begun.folder), str(one.begun.root)] for one in stay],
            },
        }
        return ActEnd(ActResult.INTERRUPTED, CUT_SHORT, params)

    def _say(self, request: RunRequest | None, end: ActEnd) -> RunSettled | None:
        """Tell the person how the deletion ended: the act they asked, or one made for a deletion that was none.

        ONLY A DELETION'S OWN ACT IS PUT RIGHT: a maintenance command that deleted keeps its end, and whoever asked it
        is told by an act.

        Args:
            request: The request it ran under, settled.
            end: How it ended.

        Returns:
            The event that has the pages read it again; ``None`` when nothing was said.
        """
        begun, now = self._begun, time.time()
        if request is not None and ends_a_deletion(request):
            self._store.runs.say_end_again(request.uid, end.to_json(), end.settlement, now)
            return RunSettled(uid=request.uid, kind=RunKind.ACT, settlement=end.settlement)
        if end.result is ActResult.DONE:
            return None
        act = HandAct(
            verb=ActVerb.DELETE_LIBRARY if begun.kept is None else ActVerb.KEEP_FOLDER,
            target=f"{begun.kind}:{begun.provider}:{begun.provider_id}",
            title=begun.title,
            confirmed={"provider": begun.provider, "provider_id": begun.provider_id},
        )
        asker = AccountId(begun.account_id) if request is None else request.asked_by
        told = RunRequest.ask(RunKind.ACT, RunTrigger.WEB, act, asker, begun.begun_at)
        told.admit(None, now)
        told.settle(end.settlement, now)
        told.outcome_json = end.to_json()
        self._store.runs.insert(told)
        return RunSettled(uid=told.uid, kind=RunKind.ACT, settlement=end.settlement)


def _videos(found: Sequence[_Found]) -> int:
    """How many videos the folders held as the deletion began.

    Args:
        found: The folders.

    Returns:
        Their number, as the index counts a medium's.
    """
    return sum(is_video(name) for one in found for name in one.begun.videos)


def _kind(begun: BegunDeletion) -> Literal["movie", "show"]:
    """The kind of a deletion's medium.

    Args:
        begun: The deletion.

    Returns:
        It.
    """
    return "movie" if begun.kind == "movie" else "show"


def _kept_name(disk: str, folder: str) -> str:
    """What a screen names the folder kept by.

    Args:
        disk: Its disk's label.
        folder: It.

    Returns:
        ``<disk>:<category>/<media folder>``.
    """
    return unicodedata.normalize("NFC", f"{disk}:{Path(folder).parent.name}/{Path(folder).name}")


def _same(one: Path, other: Path) -> bool:
    """Whether two paths name one folder, whatever the spelling of its accents and letters.

    Args:
        one: A path.
        other: The other.

    Returns:
        Whether they do.
    """
    return fold_text(str(one)) == fold_text(str(other))
