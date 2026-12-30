"""A deletion of the library whose process died half way: what is left of it, settled by what the disks show.

A medium's deletion is written down before its first file goes (``app/store/begun_deletion_repository.py``) and
forgotten once its index rows are gone. Its process holds the locks of its folders all along, and the kernel gives them
back when it dies: one found here whose folders nobody holds was cut short. Until 2026-12-30 nothing looked: the page,
the index and Plex said a film was there whose video was gone, and nothing searched for it again.

WHAT IS SETTLED IS WHAT THE DISKS SAY, never what was confirmed:

* every video still there: nothing is retired, the act is closed as not done;
* some gone: the rows of those leave the index, Plex is told, and the person is told how many remain;
* none left in a folder: its leavings (sheets, images, subtitles, empty folders) go as the deletion would have
  taken them, and the medium's index row with them once no folder of it holds a video.

NO VIDEO IS EVER DELETED HERE (:func:`~.copies.holds_video`): only the leavings, listed one by one, are unlinked, and
only empty folders removed. A disk that is away or cannot be read settles nothing.
A file that came since the deletion began says the medium was filed again: the folder is then left as it is.

The supervisor looks at each watch cycle, and the web process as it starts: either may be the one that is down.
"""

from __future__ import annotations

import os
import sqlite3
import time
from collections.abc import Sequence
from contextlib import ExitStack
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.errors import AppConflict, AppRefusal
from personalscraper.app.library.copies import holds_video, is_disposable, listed
from personalscraper.app.library.deleting import LibraryDeletion, _DeletionPlan
from personalscraper.app.library.deletion import TOMBSTONE_REASON
from personalscraper.app.library.identity import Provider, parse_media_ref
from personalscraper.app.library.listing import on_a_mounted_volume, open_reader
from personalscraper.app.store.begun_deletion_repository import BegunDeletion, BegunFolder
from personalscraper.app.supervisor.act_end import CUT_SHORT, ActEnd, ActResult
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
from personalscraper.indexer.deletion import _publish_deleted, clear_leavings, forget_copy_files, remove_items
from personalscraper.indexer.destructive_journal import (
    FAILED_PREFIX,
    OP_DELETE,
    PARTIAL_PREFIX,
    intent_is_open,
)
from personalscraper.indexer.events import LibraryItemsDeleted
from personalscraper.indexer.folder_identity import names_another_medium
from personalscraper.lock import is_index_held
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.app.store.store import AppStore

__all__ = ["settle_cut_short"]

log = get_logger("app.library.cut_short")


@dataclass(frozen=True)
class _Found:
    """What a folder of a deletion cut short holds now.

    Attributes:
        begun: The folder, as the deletion began on it.
        there: Whether the disk lists it still.
        kept: The medium's own videos still there, by path below it.
        leavings: The files that go with a folder that holds none of those.
        came: Whether it is no longer what the deletion left: a file came since, or its sheet names another medium.
    """

    begun: BegunFolder
    there: bool
    kept: frozenset[str] = frozenset()
    leavings: tuple[Path, ...] = ()
    came: bool = False

    @property
    def gone(self) -> tuple[Path, ...]:
        """What Plex lists no more reason for: the folder, or the files it lost while it stands."""
        if not self.there or (not self.kept and not self.came):
            return (self.begun.folder,)
        return tuple(self.begun.folder / name for name in sorted(self.begun.videos - self.kept))


class _Later(Exception):
    """Nothing can be settled now; nothing was."""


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
    for begun in store.begun_deletions.rows():
        try:
            with ExitStack() as held:
                deletion._hold(held, [_plan_of(begun)], wait_s=0)
                # READ AGAIN UNDER ITS LOCKS: its process may have ended it between the two.
                if all(one.id != begun.id for one in store.begun_deletions.rows()):
                    continue
                _Settling(deletion, store, app_db, begun).run()
        except AppConflict:
            continue  # its process is at it, or a writer of the library runs
        except _Later as later:
            log.info("app.library.cut_short_later", item_id=begun.item_id, title=begun.title, why=str(later))
        except (AppRefusal, OSError, sqlite3.Error):
            log.warning("app.library.cut_short_failed", item_id=begun.item_id, title=begun.title, exc_info=True)
        else:
            settled += 1
    return settled


def _plan_of(begun: BegunDeletion) -> _DeletionPlan:
    """The plan of a deletion written down, for its locks and its guards.

    Args:
        begun: It.

    Returns:
        The plan.
    """
    return _DeletionPlan(
        ref=parse_media_ref(begun.provider, begun.provider_id),
        item_id=ItemId(begun.item_id),
        targets=tuple((one.root, one.folder) for one in begun.folders),
        unresolved=0,
        unreachable=0,
        spelled=tuple(Path(one) for one in begun.spelled),
        kind=begun.kind,
        ids=begun.ids,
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
        if request is not None and request.state is not RequestState.SETTLED:
            raise _Later("its act is not settled yet")
        if is_index_held(self._deletion._index_db):
            raise _Later("the index is held")
        found = [self._look(one) for one in begun.folders]
        total = sum(len(one.begun.videos) for one in found)
        left = sum(len(one.kept) for one in found)
        came = any(one.came for one in found)
        untouched = left == total > 0 and not came
        if not untouched:
            gone = [path for one in found for path in one.gone]
            # Written first, as the deletion itself does: what follows may be cut short.
            self._deletion._owe_plex(gone)
            for one in found:
                if one.there and not one.kept and not one.came:
                    self._clear(one)
            self._retire(found)
            removed = self._forget_medium(found)
            self._deletion._bus.emit(LibraryItemsDeleted(media_count=1))
            self._tell_folders(found)
            self._deletion._tell_plex_apart(gone)
        else:
            removed = False
        self._close_intents(found)
        with self._store.immediate():
            ended = self._say(request, left, total, untold=came or left == 0)
            assert begun.id is not None  # read from its row
            self._store.begun_deletions.forget(begun.id)
        if ended is not None:
            self._deletion._bus.emit(ended)
        log.warning(
            "app.library.deletion_cut_short_settled",
            item_id=begun.item_id,
            title=begun.title,
            videos_left=left,
            videos_before=total,
            came_back=came,
            row_removed=removed,
        )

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
        came = names_another_medium(folder, self._begun.kind, self._begun.ids)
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
        return _Found(begun, True, frozenset(kept), tuple(leavings), came)

    def _clear(self, found: _Found) -> None:
        """Take the leavings of a folder that holds none of the medium's own files.

        Args:
            found: The folder.

        Raises:
            _Later: What the folder still owes cannot be read, or the sandbox's guard refuses it.
        """
        folder = found.begun.folder
        plan = replace(_plan_of(self._begun), targets=((found.begun.root, folder),))
        if self._deletion._judged_in_sandbox(plan, Provider(self._begun.provider)) != (0, 0):
            raise _Later(f"the sandbox's guard keeps {folder}")
        try:
            allowed = self._deletion._required_permit().may_delete(folder) is ALLOW
        except Exception as exc:  # what is owed is unknown: unknown is never deleted
            raise _Later(f"what {folder} owes cannot be read") from exc
        if not allowed or not clear_leavings(folder, found.leavings):
            log.warning("app.library.cut_short_leavings_kept", folder=str(folder), allowed=allowed)

    def _retire(self, found: Sequence[_Found]) -> None:
        """Have the index forget the files that are gone.

        Args:
            found: The folders.

        Raises:
            _Later: It still holds one of them.
        """
        for one in found:
            _publish_deleted(one.begun.folder, "deletion cut short", self._deletion._index_db)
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
            for copy in reader.item_copies(ItemId(self._begun.item_id)):
                if copy.mount_path is None:
                    continue
                for spelling in copy.spellings:
                    folder = Path(copy.mount_path).resolve() / spelling
                    root = next((root for one, root in roots.items() if _same(one, folder)), None)
                    if root is not None and any(listed_absent(folder / file.name, root) for file in copy.files):
                        return True
        return False

    def _forget_medium(self, found: Sequence[_Found]) -> bool:
        """Remove the medium's index row once it holds no file, or point it at the folder kept.

        THE ROW IS ITS OWN ONLY WHILE IT HOLDS ITS ID: a number is given again to another medium.

        Args:
            found: The folders.

        Returns:
            Whether the row was removed.
        """
        begun = self._begun
        item = ItemId(begun.item_id)
        with open_reader(self._deletion._index) as reader:
            holders = reader.holders(begun.provider, begun.provider_id)
            if all(row.item_id != item for row in holders):
                return False
            live = bool(reader.live_folders([item]).get(item))
        if begun.kept is not None:
            disk, folder = begun.kept
            if Path(folder).is_dir():
                forget_copy_files(self._deletion._index_db, item, [], kept_disk=disk, kept_folder=Path(folder))
            return False
        if live or any(one.kept or one.came for one in found):
            return False
        return bool(
            remove_items(self._deletion._index_db, [item], journal=None, actor=begun.actor, reason=TOMBSTONE_REASON)
        )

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
        begun = self._begun
        detail = f"{begun.actor}: media {begun.provider}/{begun.provider_id}"
        for one in found:
            folder = one.begun.folder
            if not intent_is_open(self._app_db, op=OP_DELETE, path=folder, actor=begun.actor):
                continue
            lost = len(one.begun.videos) - len(one.kept)
            if one.there and not lost:
                said = f"{FAILED_PREFIX}{detail}"
            elif os.path.lexists(folder):
                said = f"{PARTIAL_PREFIX}{detail} — cut short, {lost} gone, {len(one.kept)} left"
            else:
                said = detail
            self._deletion._journal.record(
                op=OP_DELETE, path=folder, actor=begun.actor, detail=said, run_uid=begun.run_uid
            )

    def _say(self, request: RunRequest | None, left: int, total: int, *, untold: bool) -> RunSettled | None:
        """Tell the person how the deletion ended: the act they asked, or one made for a deletion answered at once.

        Args:
            request: The act it ran under, settled.
            left: How many of the medium's videos are still there.
            total: How many there were.
            untold: Nothing is left to do: only an act already listed as interrupted is put right.

        Returns:
            The event that has the pages read it again; ``None`` when nothing was said.
        """
        begun, now = self._begun, time.time()
        end = (
            ActEnd(ActResult.DONE)
            if untold
            else ActEnd(ActResult.INTERRUPTED, CUT_SHORT, {"videosLeft": left, "videosBefore": total})
        )
        if request is None:
            if untold:
                return None
            verb = ActVerb.DELETE_LIBRARY if begun.kept is None else ActVerb.KEEP_FOLDER
            act = HandAct(
                verb=verb,
                target=str(begun.item_id),
                title=begun.title,
                confirmed={
                    "provider": begun.provider,
                    "provider_id": begun.provider_id,
                    "item_id": begun.item_id,
                },
            )
            request = RunRequest.ask(RunKind.ACT, RunTrigger.WEB, act, AccountId(begun.account_id), begun.begun_at)
            request.admit(None, now)
            request.settle(end.settlement, now)
            request.outcome_json = end.to_json()
            self._store.runs.insert(request)
        else:
            self._store.runs.say_end_again(request.uid, end.to_json(), end.settlement, now)
        return RunSettled(uid=request.uid, kind=RunKind.ACT, settlement=end.settlement)


def _same(one: Path, other: Path) -> bool:
    """Whether two paths name one folder, whatever the spelling of its accents and letters.

    Args:
        one: A path.
        other: The other.

    Returns:
        Whether they do.
    """
    return fold_text(str(one)) == fold_text(str(other))
