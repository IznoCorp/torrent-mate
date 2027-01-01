"""``LibraryDeletion``: a medium's deletion — its folder, its index rows, its Plex entry.

The deletion is ``library.delete``: the method is authorised by ``@requires`` before it
opens anything, and ``actor`` is consulted again only to journal who deleted. The folder,
index and Plex primitives are split: the folder and index ones (``delete_media_folder``,
``remove_items``) are in ``indexer/deletion.py``; the Plex follow-up (``follow_up_plex``) is in
``app/library/deletion.py``, asked until Plex lists nothing more by ``app/library/plex_gone.py``. An id held by two rows
is a duplicate, and the deletion refuses it (O-5 B); so is one row in two media folders, unless the request
names how many folders it knows the medium to sit in (what :meth:`LibraryDeletion.preview_deletion` lists):
the medium then goes whole, or not at all.
:meth:`LibraryDeletion.delete_lesser_copies` is what settles the second kind: it deletes the
named folders of one row's lesser copies (``app/library/copies.py`` chooses them), through the
same guards and the same steps, and the row stays.

A folder whose NFO names another medium than the one deleted is never taken: the index files it there because it was
corrected outside the application and not indexed since. Each medium's folders are read on the disk as its deletion
begins (:func:`_sparing`), whoever asked it; that folder stays, the medium's others go, and the report names it. One
found so when the deletion was planned stays too, whatever its NFO says once the locks are taken: the request was
judged without it.

A deletion takes no global lock. It holds the library folder lock of every folder it deletes
(:func:`~personalscraper.lock.library_folders_lock`), waiting up to :data:`LIBRARY_FOLDER_WAIT_S` for a
tunnel's dispatch filing into one of them, and only then reads who writes
(:func:`~personalscraper.app.supervisor.hold.writer`): a run, a rescrape or a maintenance write alive refuses it
at once. A tunnel filing another medium refuses nothing. The locks are held until Plex is told.

A deletion is WRITTEN DOWN before its first file goes, with what Plex will be owed, and forgotten once its index rows
are gone: what a process that died half way leaves is settled by :meth:`LibraryDeletion.settle_cut_short`.
"""

from __future__ import annotations

import filecmp
import functools
import hashlib
import json
import os
import socket
import sqlite3
import time
import unicodedata
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Final

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.authorise import requires
from personalscraper.app.errors import AppConflict, AppInternalError, AppNotFound, AppUnavailable, RefusalCode
from personalscraper.app.library.catalogue import catalogue_key
from personalscraper.app.library.copies import (
    CopyReport,
    CopyVerdict,
    GroupReport,
    KeptWhole,
    changed_since_read,
    companions,
    holds_video,
    indexed_videos,
    is_disposable,
    is_video,
    names_on_disk,
    read_folder,
    settle,
    translate,
    unaccounted,
)
from personalscraper.app.library.deletion import (
    TOMBSTONE_REASON,
    DeletionPreview,
    DeletionReport,
    FollowUps,
    KeptReason,
    MediaDeletion,
    PlexOutcome,
    PreviewVerdict,
)
from personalscraper.app.library.episode_copies import (
    EpisodeCopies,
    EpisodeVideo,
    compared_videos,
    episode_copies,
)
from personalscraper.app.library.identity import Provider, ref_key
from personalscraper.app.library.kept_video import unproved
from personalscraper.app.library.listing import deletable_folder, held_of, on_a_mounted_volume, open_reader
from personalscraper.app.library.plex_gone import PlexGone
from personalscraper.app.store.begun_deletion_repository import BegunDeletion, BegunEntry, BegunFolder
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor import hold
from personalscraper.app.supervisor.act_end import ends_a_deletion
from personalscraper.app.supervisor.ids import RunUid
from personalscraper.app.supervisor.launcher import RUN_UID_ENV
from personalscraper.conf.environment import StoreName, is_sandboxed, store_path
from personalscraper.conf.sandbox_guard import SandboxGuardError, assert_within_sandbox
from personalscraper.core.delete_permit import ALLOW, DeletePermit, PermitDecision
from personalscraper.core.identity import ItemId, MediaRef
from personalscraper.core.listed_absent import listed_absent
from personalscraper.core.path_forms import fold_text
from personalscraper.core.sqlite import SqliteLockError
from personalscraper.core.video_length import each_length_read_once
from personalscraper.indexer.deletion import (
    DeleteOutcome,
    delete_media_folder,
    forget_copy_files,
    remove_items,
    tell_gone,
)
from personalscraper.indexer.destructive_journal import FAILED_PREFIX, INTENT_PREFIX, OP_DELETE
from personalscraper.indexer.duplicates import DuplicateGroup, IndexCopy, IndexFile
from personalscraper.indexer.events import LibraryItemsDeleted
from personalscraper.indexer.folder_identity import names_another_medium
from personalscraper.indexer.library_view import LibraryIndex, LibraryReader, parse_ids
from personalscraper.indexer.outbox import drain_library
from personalscraper.indexer.read_headers import read_headers
from personalscraper.indexer.reidentify import stage_kept_folder
from personalscraper.lock import library_folders_lock
from personalscraper.logger import get_logger
from personalscraper.run_reaper import pid_alive

if TYPE_CHECKING:
    from personalscraper.api.plex import PlexClient
    from personalscraper.api.tracker import RankingConfig
    from personalscraper.conf.models.config import Config
    from personalscraper.core.destruction_port import DestructionPort
    from personalscraper.core.event_bus import EventBus
    from personalscraper.indexer.library_view import IndexItem

log = get_logger("app.library.deleting")

__all__ = ["LIBRARY_FOLDER_WAIT_S", "ConfirmedDeletion", "LibraryDeletion"]

#: How long a deletion waits for the folders a tunnel's dispatch holds, in seconds: the bound of Plex's own
#: wait (``PLEX_SCAN_WAIT_S``). A dispatch lasts as long as its copy, and a deletion no longer than its Plex step.
LIBRARY_FOLDER_WAIT_S: Final = 30.0


@dataclass(frozen=True)
class _DeletionPlan:
    """What one validated medium's deletion touches.

    Attributes:
        ref: The medium, as the request named it.
        item_id: The one index row holding it.
        targets: Its media folders, resolved inside their disks: ``(mount point, folder)``.
        unresolved: Its mounted media folders that do not resolve inside their disk, resolve
            through a symlink, or sit on a disk root on no mounted volume: never deleted,
            counted failed.
        unreachable: Its media folders on a disk the index says is not mounted.
        spelled: The same folders as the index spells them (``<mount point>/<media folder>``, not resolved
            through any symlink), which a dispatch locks them by: a folder lock is keyed by its path, so the
            deletion holds the resolved spelling and the index's.
        named: The same folders as a screen names them (``<category>/<media folder>``), one per target.
        gone: Its media folders the index holds and the disk no longer lists: nothing to delete there.
        kind: ``"movie"`` or ``"show"``, which says where its folders' NFO is.
        ids: Every provider id its index row holds, which each folder's NFO is compared with.
        of_another: Its folders whose NFO names another medium, as a screen names them: no longer among the targets.
        also_held: Folders held with the targets that nothing deletes from: the one whose videos stay, which must
            not change between their proof and the deletion.
    """

    ref: MediaRef
    item_id: ItemId
    targets: tuple[tuple[Path, Path], ...]
    unresolved: int
    unreachable: int
    spelled: tuple[Path, ...] = field(default=(), kw_only=True)
    named: tuple[str, ...] = field(default=(), kw_only=True)
    gone: int = field(default=0, kw_only=True)
    kind: str = field(kw_only=True)
    ids: Mapping[str, int | str] = field(kw_only=True)
    of_another: tuple[str, ...] = field(default=(), kw_only=True)
    also_held: tuple[Path, ...] = field(default=(), kw_only=True)


@dataclass(frozen=True)
class ConfirmedDeletion:
    """One medium's deletion as it was confirmed, for the moment its turn comes.

    Attributes:
        ref: The medium, as the request named it.
        item_id: The library entry it was.
        title: Its title.
        folders: The media folders that were to go, as a screen names them.
        paths: Those folders on the disks, in every spelling a dispatch may lock them by.
        fingerprint: The state of the folders: which there are, every file of each with its size and
            its modification time, and which folder names another medium.
    """

    ref: MediaRef
    item_id: int
    title: str
    folders: tuple[str, ...]
    paths: tuple[str, ...]
    fingerprint: str


def _state_of(plan: _DeletionPlan) -> str:
    """Name the state of what a medium's deletion touches, so a later look tells whether it is the same.

    EVERY FILE IS PART OF IT, its size and its modification time: a text or a picture put there by hand cannot be told
    from a scrape's own, and a video filed again under the same name and size is not the one confirmed. Refusing a
    deletion asks for it again; deleting what nobody confirmed gives nothing back. Only macOS's own files are left out.

    Args:
        plan: What the deletion touches.

    Returns:
        The digest.
    """
    folders = []
    for _root, folder in plan.targets:
        content = read_folder(folder)
        files = None if content is None else sorted([name, *facts] for name, facts in content.files.items())
        folders.append([unicodedata.normalize("NFC", str(folder)), files])
    state = {
        "item": int(plan.item_id),
        "folders": sorted(folders, key=lambda one: str(one[0])),
        "missing": [plan.unresolved, plan.unreachable, plan.gone],
        "of_another": sorted(plan.of_another),
    }
    return hashlib.sha256(json.dumps(state, ensure_ascii=True).encode()).hexdigest()[:32]


def _refuse_unreadable(plan: _DeletionPlan) -> None:
    """Refuse a deletion of a folder that cannot be read whole.

    Two unreadable looks are equal and say nothing: what is there may be more than what was shown.

    Args:
        plan: What it touches.

    Raises:
        AppConflict: ``library.folder_unreadable``.
    """
    if any(read_folder(folder) is None for _root, folder in plan.targets):
        raise AppConflict("A folder cannot be read whole.", code=RefusalCode.LIBRARY_FOLDER_UNREADABLE)


def _refuse_unseen(plans: Sequence[_DeletionPlan], seen: Mapping[tuple[str, str], str]) -> None:
    """Refuse a deletion whose folders do not hold what its asker was shown.

    Args:
        plans: What it touches.
        seen: The state shown for a medium, by ``(provider, provider id)``; one with none was shown none.

    Raises:
        AppConflict: ``library.folders_changed``, or ``library.folder_unreadable`` when what a folder holds cannot
            be compared. Nothing is deleted.
    """
    for plan in plans:
        provider, provider_id = ref_key(plan.ref)
        shown = seen.get((provider.value, provider_id))
        if shown is None:
            continue
        if shown != _state_of(plan):
            log.warning("app.library.delete_unseen", item_id=plan.item_id)
            raise AppConflict("The folders changed since they were shown.", code=RefusalCode.LIBRARY_FOLDERS_CHANGED)
        _refuse_unreadable(plan)


@dataclass(frozen=True)
class _CopyPlan(_DeletionPlan):
    """The deletion of a medium's lesser copies: its targets are their folders, and its row stays.

    Attributes:
        files: Each target folder's index files, ``{file id: path below the folder}``.
        kept_disk: ``disk.label`` of the copy kept.
        kept_folder: The media folder kept.
        origin: Who the journal names: the hand command (``cli``) or a screen (``web``).
        proof: Each video of the copy kept with its index row, proved before anything goes
            (:func:`~personalscraper.app.library.kept_video.unproved`).
    """

    files: Mapping[Path, Mapping[int, str]]
    kept_disk: str
    kept_folder: Path
    origin: str = "cli"
    proof: tuple[tuple[Path, IndexFile], ...] = ()


def _changed_on_disk(video: Path, indexed: IndexFile) -> bool:
    """Whether a video's change time on the disk is after its streams were read.

    Args:
        video: The file.
        indexed: Its index row.

    Returns:
        Whether it is; ``False`` when the file cannot be looked at, which the judgement says on its own.
    """
    try:
        return changed_since_read(int(video.lstat().st_ctime), indexed)
    except OSError:
        return False


def _proven_episode(entry: EpisodeCopies) -> EpisodeCopies:
    """Keep an episode's videos all when the one that would stay is not proved on the disk.

    Args:
        entry: The episode judged.

    Returns:
        It as it stands, or kept whole with the file and why.
    """
    if entry.reason is not None:
        return entry
    for one in entry.files:
        if one.verdict is CopyVerdict.KEEP and one.indexed is not None:
            doubt = unproved(one.path, one.indexed)
            if doubt is not None:
                return entry.kept_whole(doubt, one.indexed.name)
    return entry


def _sparing(plan: _DeletionPlan) -> _DeletionPlan:
    """Leave out of a plan the folders whose NFO, read now, names another medium.

    Args:
        plan: What a medium's deletion touches.

    Returns:
        The plan without them, each named in ``of_another``; the same plan when there is none.
    """
    named = plan.named or tuple(f"{folder.parent.name}/{folder.name}" for _root, folder in plan.targets)
    another = [names_another_medium(folder, plan.kind, plan.ids) for _root, folder in plan.targets]
    if not any(another):
        return plan
    return replace(
        plan,
        targets=tuple(target for target, other in zip(plan.targets, another, strict=True) if not other),
        named=tuple(name for name, other in zip(named, another, strict=True) if not other),
        of_another=(*plan.of_another, *(name for name, other in zip(named, another, strict=True) if other)),
    )


def _who(actor: Actor, plan: _DeletionPlan) -> str:
    """Who the journal names for a deletion.

    Args:
        actor: Who deletes.
        plan: What it touches.

    Returns:
        Where it was asked, and the account.
    """
    return f"{plan.origin if isinstance(plan, _CopyPlan) else 'web'}:{actor.account_id}"


def _files_gone(plan: _CopyPlan, deleted: Sequence[Path]) -> list[int]:
    """The index files of the lesser copies that are no longer on disk.

    Args:
        plan: The copies' deletion plan.
        deleted: The folders that went whole.

    Returns:
        Their ``media_file`` ids: every one of a deleted folder, and of a folder that stands
        (a deletion that failed half way) those it no longer holds.
    """
    gone: list[int] = []
    for root, directory in plan.targets:
        files = plan.files[directory]
        if directory in deleted:
            gone.extend(files)
            continue
        present = names_on_disk(root, directory)
        if present is not None:
            gone.extend(file_id for file_id, name in files.items() if name not in present)
    return gone


@dataclass(frozen=True)
class _Deleted:
    """One medium's deletion before Plex is told.

    Attributes:
        deletion: What was done, Plex not yet asked.
        folders: Its deleted folders.
        item_id: Its index row, naming it in the log.
        spelled: Its folders as the index spells them, beside the resolved ones; none when no folder went.
        rows_stay: Its index rows could not be written: what is written down of the deletion retires them later.
    """

    deletion: MediaDeletion
    folders: tuple[Path, ...]
    item_id: int
    spelled: tuple[str, ...] = ()
    rows_stay: bool = False


class _Decided:
    """The permit decisions of a request's folders, read once, all before any folder goes.

    A :class:`DeletePermit` the folder-deletion primitive consults: it answers each
    folder the decision read for it. Reading them all up front is what makes R1's refusal
    whole: a deletion authority that cannot read the seed obligations refuses the request
    before its first folder is touched, never halfway through it. The decisions cannot
    go stale meanwhile: a seed obligation's path is
    written by a dispatch, which is either a tunnel's, holding the library folder lock of the
    folder it files into, or the batch's, a writer. The request holds the lock of every folder
    whose decision it reads and has found no writer, so it reads them after both: a tunnel's
    dispatch of that folder has ended or waits, and none runs beside it.
    """

    def __init__(self, decisions: Mapping[Path, PermitDecision]) -> None:
        """Hold the decisions read.

        Args:
            decisions: Each folder's decision.
        """
        self._decisions = dict(decisions)

    @classmethod
    def read(cls, permit: DeletePermit, plans: Sequence[_DeletionPlan]) -> _Decided:
        """Read the permit's decision for every folder the request deletes.

        Args:
            permit: The deletion authority.
            plans: The request's validated media.

        Returns:
            The decisions.

        Raises:
            AppUnavailable: ``library.obligations_unreadable`` when the permit cannot read
                the seed obligations of a folder (:class:`ObligationsUnreadable`), or fails
                in any other way: a folder whose seeding owed is unknown is never deleted.
        """
        decisions: dict[Path, PermitDecision] = {}
        for plan in plans:
            for _root, directory in plan.targets:
                try:
                    decisions[directory] = permit.may_delete(directory)
                except Exception as exc:
                    # ObligationsUnreadable, or any other failure of the lookup: unknown is refused.
                    log.error(
                        "app.library.delete_obligations_unreadable",
                        item_id=plan.item_id,
                        error=type(exc).__name__,
                        detail=str(exc),
                    )
                    raise AppUnavailable(
                        "The seed obligations cannot be read.", code=RefusalCode.LIBRARY_OBLIGATIONS_UNREADABLE
                    ) from exc
        return cls(decisions)

    def may_delete(self, path: Path) -> PermitDecision:
        """The decision read for a folder.

        Args:
            path: A folder of the request.

        Returns:
            Its decision.
        """
        return self._decisions[path]

    def owed_until(self, path: Path) -> int | None:
        """When a vetoed folder's seeding is met, as its veto says.

        Args:
            path: A vetoed folder of the request.

        Returns:
            Epoch seconds, or ``None`` when the permit does not know it.
        """
        owed: int | None = getattr(self._decisions[path], "owed_until", None)
        return owed

    def rules_unwritten_tracker(self, path: Path) -> str | None:
        """The tracker whose seeding rules are not written, when that is why a folder was vetoed.

        Args:
            path: A vetoed folder of the request.

        Returns:
            The tracker's name, or ``None`` when the veto is a dated (or undated) seed owed.
        """
        tracker: str | None = getattr(self._decisions[path], "rules_unwritten_tracker", None)
        return tracker

    def state_unrecorded(self, path: Path) -> bool:
        """Whether a folder was vetoed because what a torrent filed there owes is not recorded.

        Args:
            path: A vetoed folder of the request.

        Returns:
            ``True`` when its seeding state is recorded nowhere (row 873), or when a torrent still owed its
            seeding may be filed there (:meth:`filing_unknown`): no debt of the folder is known.
        """
        return bool(getattr(self._decisions[path], "state_unrecorded", False)) or self.filing_unknown(path)

    def filing_unknown(self, path: Path) -> bool:
        """Whether a folder was vetoed because a torrent still owed its seeding may be filed there.

        Args:
            path: A vetoed folder of the request.

        Returns:
            ``True`` on such a veto: nothing recorded says where the torrent was filed.
        """
        return bool(getattr(self._decisions[path], "filing_unknown", False))


#: The Plex outcomes of a medium's sections, the worst first: the worst speaks for it.
_PLEX_SEVERITY: Final[tuple[PlexOutcome, ...]] = (
    PlexOutcome.FAILED,
    PlexOutcome.TRASH_KEPT,
    PlexOutcome.REFRESHED,
)


def _copy_folder(copy: IndexCopy) -> tuple[Path, Path] | None:
    """Resolve a copy's media folder for deletion (:func:`deletable_folder`), one directory only.

    Args:
        copy: The copy, as the index names it.

    Returns:
        ``(mount point, folder)`` resolved, or ``None`` when one of its spellings does not
        resolve, or when they are two directories.
    """
    if copy.mount_path is None:
        return None
    found: dict[tuple[int, int], tuple[Path, Path]] = {}
    for spelling in copy.spellings:
        resolved = deletable_folder((copy.mount_path, spelling))
        identity = _folder_identity(resolved[1]) if resolved is not None else None
        if resolved is None or identity is None:
            return None
        found[identity] = resolved
    return next(iter(found.values())) if len(found) == 1 else None


def _begun_folder(item_id: ItemId, label: str, root: Path, folder: Path) -> BegunFolder:
    """Read what a folder holds as its deletion begins; what cannot be read is left out.

    Args:
        item_id: The index row it is of.
        label: Its disk's name.
        root: Its disk's root.
        folder: It.

    Returns:
        Its videos and its other files, for whoever finds the deletion cut short.
    """
    videos: set[str] = set()
    others: set[str] = set()
    for current, _folders, names in os.walk(folder):
        for one in names:
            path = Path(current) / one
            name = unicodedata.normalize("NFC", path.relative_to(folder).as_posix())
            if is_disposable(name):
                continue
            try:
                size = path.lstat().st_size
            except OSError:
                size = 0
            (videos if holds_video(name, size) else others).add(name)
    name = unicodedata.normalize("NFC", f"{label}:{folder.parent.name}/{folder.name}")
    return BegunFolder(int(item_id), name, root, folder, frozenset(videos), frozenset(others))


def _folder_identity(folder: Path) -> tuple[int, int] | None:
    """Name a folder by its device and inode, whatever spelling reached it.

    Args:
        folder: A resolved folder.

    Returns:
        ``(st_dev, st_ino)``, or ``None`` when the folder can no longer be read.
    """
    try:
        stat = folder.stat()
    except OSError:
        return None
    return stat.st_dev, stat.st_ino


def _not_all_its_own(
    reader: LibraryReader,
    group: DuplicateGroup,
    copies: Sequence[IndexCopy],
    targets: Sequence[tuple[Path, Path]],
) -> tuple[KeptWhole, str | None] | None:
    """Say why one of a medium's folders is not its own, or not its own alone.

    Args:
        reader: The open index.
        group: The medium's group, of one row.
        copies: Its copies.
        targets: Their folders on the disks, in the order of *copies*.

    Returns:
        The reason, and the folder it is about when one is; ``None`` when each folder is this medium's alone.
    """
    [row] = group.rows
    ids = parse_ids(row.external_ids_json)
    for (_root, folder), copy in zip(targets, copies, strict=True):
        # Two media under one id, one of them corrected outside the application: they are no copies of each other.
        if names_another_medium(folder, group.kind, ids):
            return KeptWhole.ANOTHER_MEDIUM, f"{copy.disk_label}:{copy.folder}"
    held = reader.folder_holders({f"{copy.disk_id}:{copy.folder}" for copy in copies})
    if any(holders - {row.item_id} for holders in held.values()):
        return KeptWhole.FOLDER_SHARED, None
    return None


def _episodes_refused(
    reader: LibraryReader,
    copy: IndexCopy,
    folder: tuple[Path, Path] | None,
    item_id: int,
    ids: Mapping[str, int | str],
) -> str | None:
    """Why no video of a show's folder may go.

    Args:
        reader: The open index.
        copy: The folder, as the index holds it.
        folder: ``(mount point, folder)`` resolved, or ``None``.
        item_id: The show's index row.
        ids: Its provider ids.

    Returns:
        The reason, or ``None``.
    """
    if not copy.mounted:
        return KeptWhole.DISK_UNMOUNTED
    if folder is None:
        return KeptWhole.FOLDER_UNRESOLVED
    if names_another_medium(folder[1], "show", ids):
        return KeptWhole.ANOTHER_MEDIUM
    held = reader.folder_holders({f"{copy.disk_id}:{copy.folder}"}).values()
    return KeptWhole.FOLDER_SHARED if any(holders - {item_id} for holders in held) else None


def _already_gone(mounted: tuple[str, str]) -> bool:
    """Read, positively, that a media folder is no longer on its mounted disk.

    The disk sits on a mounted volume, the folder's category is not a symlink, and the shared reading
    (:func:`~personalscraper.core.listed_absent.listed_absent`) shows the folder absent: its category
    lists without error and lacks its name, compared NFC and casefolded; or the category is gone
    too (deletions removed the ones they emptied until 2026-12-29) and the disk's root lists without error and
    lacks the category's name. Anything else — the disk off its volume, the category unreadable or a symlink, a
    name listed that does not resolve (an NTFS ghost entry) — is not read as gone.

    Args:
        mounted: ``(mount path, "<category>/<media folder>")`` as the index names it.

    Returns:
        ``True`` only when the listing shows the folder absent.
    """
    mount_path, folder = mounted
    # The index's media folder is ``<category>/<media folder>`` by construction (MEDIA_FOLDER_DEPTH).
    category_name, name = Path(folder).parts
    root = Path(mount_path)
    category = root / category_name
    try:
        if not on_a_mounted_volume(root.resolve(strict=True)) or category.is_symlink():
            return False
    except (OSError, RuntimeError):
        return False
    return listed_absent(category / name, root)


def _the_one_holder(holders: Sequence[IndexItem], key: tuple[Provider, str]) -> IndexItem:
    """The one library row a deletion's id names, or the refusal of a request that names none or several.

    Args:
        holders: The rows holding the id, of either kind.
        key: The medium's provider and id.

    Returns:
        The row.

    Raises:
        AppNotFound: ``media.not_found`` when no row holds the id.
        AppConflict: ``media.ambiguous`` when several rows hold it.
    """
    params = {"provider": key[0].value, "providerId": key[1]}
    if not holders:
        raise AppNotFound("No library row holds this id.", code=RefusalCode.MEDIA_NOT_FOUND, params=params)
    if len(holders) > 1:
        raise AppConflict("Several library rows hold this id.", code=RefusalCode.MEDIA_AMBIGUOUS, params=params)
    [row] = holders
    return row


def _kept_whole(plan: _DeletionPlan, permit: _Decided) -> tuple[bool, list[Path]]:
    """Whether a medium in several folders is kept whole, and the folders the authority keeps.

    Args:
        plan: What the medium's deletion touches.
        permit: The decisions read for every folder of the request.

    Returns:
        ``(held back, folders vetoed)``: held back when any folder of a several-folder medium is
        vetoed, unresolved or on a disk that is not there. A one-folder medium and a copy plan
        are never held back, and answer no folder.
    """
    if isinstance(plan, _CopyPlan) or len(plan.targets) + plan.unresolved + plan.unreachable <= 1:
        return False, []
    vetoed = [directory for _root, directory in plan.targets if permit.may_delete(directory) != ALLOW]
    held_back = bool(vetoed or plan.unresolved or plan.unreachable)
    if held_back:
        log.info("app.library.delete_medium_kept_whole", item_id=plan.item_id, folders=len(plan.targets))
    return held_back, vetoed


class LibraryDeletion:
    """Deletes media everywhere: their folders, their index rows, their Plex entries."""

    def __init__(
        self,
        *,
        index: LibraryIndex,
        index_db: Path,
        journal: DestructionPort,
        data_dir: Path,
        bus: EventBus,
        plex: PlexClient | None = None,
        delete_permit: DeletePermit | None = None,
        config: Config | None = None,
        store: AppStore | None = None,
        sleep: Callable[[float], None] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
        on_deleted: Callable[[Sequence[str]], None] | None = None,
        follow_ups: FollowUps | None = None,
    ) -> None:
        """Hold the index, the clients and the authority; nothing is opened yet.

        Args:
            index: ``library.db``, read-only.
            index_db: Path of ``library.db``, which the deletion writes through the indexer.
            journal: The destructive journal, given by the composition root, that records the files that went.
            data_dir: The pipeline data directory holding the library folder locks.
            bus: The process's bus, where a deletion that removed something is published.
            plex: The Plex server a deletion tells; ``None`` when none is configured.
            delete_permit: The deletion authority a deletion consults (fail-open); ``None``
                when none is wired, and then every deletion is refused (no permit, no
                deletion: a folder that still owes seeding is never deleted unasked).
            config: The loaded configuration, naming the sandbox's roots: required in
                a sandbox, where a deletion without it deletes nothing.
            store: The environment's ``app.db``, where the writer is read; ``None`` opens it from
                ``data_dir`` for each read.
            sleep: Pauses a deletion's wait for a Plex scan, and for a folder a dispatch holds.
            monotonic: Monotonic seconds, bounding those waits.
            on_deleted: Told every folder deleted, in the index's spelling, before Plex is: what waits for a word on
                one closes there (``DecisionService.library_folders_deleted``); ``None`` tells no one.
            follow_ups: Runs what is told to Plex apart from the deletion's answer; ``None`` waits for Plex.
        """
        self._index = index
        self._index_db = index_db
        self._journal = journal
        self._data_dir = data_dir
        self._bus = bus
        self._plex = plex
        self._delete_permit = delete_permit
        self._config = config
        self._store = store
        self._sleep = sleep
        self._monotonic = monotonic
        self.on_deleted = on_deleted
        self._follow_ups = follow_ups

    def wait_for_plex(self) -> None:
        """Wait until Plex was told of every deletion answered before it was."""
        if self._follow_ups is not None:
            self._follow_ups.wait()

    @property
    def permit(self) -> DeletePermit | None:
        """The deletion authority.

        Returns:
            It; ``None`` when none is wired, and then nothing is deleted.
        """
        return self._delete_permit

    @requires("deleteLibraryItems")
    def delete_media(
        self,
        actor: Actor,
        refs: Sequence[MediaRef],
        *,
        known_folders: Mapping[tuple[str, str], int] | None = None,
        seen: Mapping[tuple[str, str], str] | None = None,
        wait_s: float = LIBRARY_FOLDER_WAIT_S,
    ) -> DeletionReport:
        """Delete media everywhere: their folders on the disks, their index rows, their Plex entries.

        All or nothing at the refusal: every reference is validated, the library folder lock of
        every folder to delete is taken (:meth:`_hold`), no writer is found, and every folder's
        permit decision is read, before any folder is touched; the locks are held for the whole
        request, Plex's follow-up included when it is not run apart. Then, per medium, each
        of its media folders (one per distinct directory on its disks) is deleted through
        the folder-deletion primitive (the deletion authority consulted, the deletion
        journaled with ``web:<account id>``, the indexer told), the parent folders each left
        empty are removed up to the library root, and its index rows are removed with their
        tombstones — only when no folder of it was kept. Plex is told last, once every
        deletion is done, per section touched (:func:`follow_up_plex`). Nothing is
        rolled back: a kept folder, a failed removal, a failed index write (the medium
        reported not deleted, its rows live, the request going on to the next) or a Plex
        failure is reported. A request that removed a folder or a row is published as
        ``LibraryItemsDeleted``, before Plex is told.

        Args:
            actor: Who deletes; authorised by ``@requires`` (``library.delete``).
            refs: The media, each by the one id the wire names; a medium named twice (by
                one id twice, or by two of its ids) is deleted once.
            known_folders: For a medium the caller knows to sit in several media folders, how many,
                by ``(provider, provider id)``: what :meth:`preview_deletion` listed. One row
                whose deletion would remove several folders goes whole only when the count named
                is theirs; any other request is refused ``media.ambiguous``, as it always was (O-5 B).
            seen: The state :meth:`preview_deletion` answered for a medium, by ``(provider, provider id)``: it goes
                only while its folders hold exactly that.
            wait_s: How long it waits for a folder a dispatch holds, before ``library.locked``.

        Returns:
            The report: how many media went entirely, and what each deletion did.

        Raises:
            AppInternalError: ``internal`` when no deletion authority is wired: nothing is
                deleted, the lock is not taken.
            AppConflict: ``library.locked`` while a run, a rescrape or a maintenance write runs, or a
                tunnel's dispatch still holds one of the folders after ``LIBRARY_FOLDER_WAIT_S``;
                ``media.ambiguous`` (``params.provider`` / ``params.providerId``) when two
                or more rows hold an id, or the deletion would remove two or more media folders of
                one row that the request does not name the count of (operator ruling O-5 B), or when another
                row holds live files in the medium's media folder. Nothing is deleted.
            AppNotFound: ``media.not_found`` (``params.provider`` / ``params.providerId``)
                when no index row holds an id. Nothing is deleted.
            AppUnavailable: ``library.obligations_unreadable`` when the deletion authority
                cannot read the seed obligations of a folder (operator ruling R1): every
                folder's decision is read before any folder goes, so nothing is deleted;
                ``library.unavailable`` when ``library.db`` cannot be read.
        """
        permit = self._required_permit()
        plans = self._deletion_plans(refs, known_folders or {})
        with ExitStack() as held:
            self._hold(held, plans, wait_s=wait_s)
            _refuse_unseen(plans, seen or {})
            decided = _Decided.read(permit, plans)
            done = [self._delete_one(actor, plan, decided) for plan in plans]
            self._drain_outbox()
            removed = sum(1 for one in done if one.deletion.folders_deleted or one.deletion.rows_removed)
            if removed:
                self._bus.emit(LibraryItemsDeleted(media_count=removed))
            return self._told_plex(done)

    @requires("deleteLibraryItems")
    def confirm(
        self,
        actor: Actor,
        refs: Sequence[MediaRef],
        *,
        known_folders: Mapping[tuple[str, str], int],
        seen: Mapping[tuple[str, str], str] | None = None,
    ) -> tuple[ConfirmedDeletion | MediaDeletion, ...]:
        """Judge a deletion that cannot run now, and hand back what its turn will be judged against.

        THE SAME READING AS THE DELETION'S: the same plans, the same refusals, the same authority asked of each
        folder. A medium that would be kept is answered now, as it always was: it waits for nothing.

        Args:
            actor: Who deletes; authorised by ``@requires`` (``library.delete``).
            refs: The media.
            known_folders: As :meth:`delete_media` takes it.
            seen: As :meth:`delete_media` takes it.

        Returns:
            Per distinct medium, in request order: what was confirmed, or the medium kept and why.

        Raises:
            AppInternalError: ``internal`` when no deletion authority is wired.
            AppConflict: ``media.ambiguous``.
            AppNotFound: ``media.not_found``.
            AppUnavailable: ``library.obligations_unreadable`` or ``library.unavailable``.
        """
        del actor  # authorised by ``@requires``; nothing is deleted here
        permit = self._required_permit()
        plans = self._deletion_plans(refs, known_folders)
        _refuse_unseen(plans, seen or {})
        decided = _Decided.read(permit, plans)
        with open_reader(self._index) as reader:
            titles = {plan.item_id: self._title_of(reader, plan) for plan in plans}
        confirmed: list[ConfirmedDeletion | MediaDeletion] = []
        for plan in plans:
            judged, reason = self._judged(plan, decided)
            if reason is not None:
                confirmed.append(judged)
                continue
            paths = dict.fromkeys((*(str(folder) for _root, folder in plan.targets), *map(str, plan.spelled)))
            confirmed.append(
                ConfirmedDeletion(
                    ref=plan.ref,
                    item_id=int(plan.item_id),
                    title=titles[plan.item_id],
                    folders=plan.named,
                    paths=tuple(paths),
                    fingerprint=_state_of(plan),
                )
            )
        return tuple(confirmed)

    @staticmethod
    def _title_of(reader: LibraryReader, plan: _DeletionPlan) -> str:
        """The title of the entry a plan deletes.

        Args:
            reader: The open index.
            plan: The plan.

        Returns:
            Its title; its first folder's name when the entry is no longer read.
        """
        holders = [*held_of(reader, plan.ref, "movie")[0], *held_of(reader, plan.ref, "show")[0]]
        found = next((row.title for row in holders if row.item_id == plan.item_id), None)
        return found or next(iter(plan.named), "")

    @requires("deleteLibraryItems")
    def delete_confirmed(self, actor: Actor, confirmed: ConfirmedDeletion) -> MediaDeletion:
        """Delete one medium confirmed earlier, when it is still what the confirmation showed.

        NEVER MORE THAN WHAT WAS CONFIRMED: the medium is planned and judged again, before its folders are held
        and again under their locks. Another entry, another folder, a file more, less or written again, a folder
        that became another medium's: any difference refuses the whole.

        Args:
            actor: Who confirmed it; authorised by ``@requires`` (``library.delete``) as it stands now.
            confirmed: What was confirmed.

        Returns:
            What the deletion did; ``kept_reason`` says why when it was kept.

        Raises:
            AppInternalError: ``internal`` when no deletion authority is wired.
            AppConflict: ``library.folders_changed`` when it is no longer what was confirmed;
                ``library.folder_unreadable`` when that cannot be told; ``library.locked`` while something still
                holds a folder of it; ``media.ambiguous``. Nothing is deleted.
            AppNotFound: ``media.not_found`` when the library no longer holds it.
            AppUnavailable: ``library.obligations_unreadable`` or ``library.unavailable``. Nothing is deleted.
        """
        permit = self._required_permit()
        with ExitStack() as held:
            self._hold(held, [self._as_confirmed(confirmed)], wait_s=0)
            # THE FOLDERS ARE HELD NOW: what was filed there while the locks were taken refuses the deletion.
            plan = self._as_confirmed(confirmed)
            decided = _Decided.read(permit, [plan])
            done = self._delete_one(actor, plan, decided)
            self._drain_outbox()
            if done.deletion.folders_deleted or done.deletion.rows_removed:
                self._bus.emit(LibraryItemsDeleted(media_count=1))
            [told] = self._told_plex([done]).media
        return told

    def _as_confirmed(self, confirmed: ConfirmedDeletion) -> _DeletionPlan:
        """Plan a confirmed medium's deletion now, and refuse it when it is not what was confirmed.

        Args:
            confirmed: What was confirmed.

        Returns:
            The plan.

        Raises:
            AppConflict: ``library.folders_changed``, ``library.folder_unreadable`` when what a folder holds
                cannot be compared, or ``media.ambiguous``.
            AppNotFound: ``media.not_found``.
            AppUnavailable: ``library.unavailable``.
        """
        [plan] = self._deletion_plans([confirmed.ref], None)
        if int(plan.item_id) != confirmed.item_id or _state_of(plan) != confirmed.fingerprint:
            log.warning("app.library.delete_confirmed_changed", item_id=plan.item_id)
            raise AppConflict("The folders changed since they were shown.", code=RefusalCode.LIBRARY_FOLDERS_CHANGED)
        _refuse_unreadable(plan)
        return plan

    def _required_permit(self) -> DeletePermit:
        """The deletion authority, or the refusal of a deletion with none.

        Returns:
            It.

        Raises:
            AppInternalError: ``internal`` when none is wired.
        """
        if self._delete_permit is None:
            log.error("app.library.delete_without_permit")
            raise AppInternalError("No deletion authority is wired.", code=RefusalCode.INTERNAL)
        return self._delete_permit

    @requires("previewLibraryDeletion")
    def preview_deletion(self, actor: Actor, refs: Sequence[MediaRef]) -> tuple[DeletionPreview, ...]:
        """Say what a deletion of these media would do now, medium by medium, and delete nothing.

        The verdict is the deletion's own, read the way :meth:`delete_media` reads it: the same plan
        (the row, its folders on the disks), the same deletion authority asked of each folder, the same
        sandbox guard. Nothing is locked and no writer is read: a deletion asked later may still be
        refused ``library.locked``, and a folder's seeding may change between the two.

        Args:
            actor: Who asks; authorised by ``@requires`` (``library.delete``).
            refs: The media, each by the one id the wire names.

        Returns:
            One preview per reference, in request order.

        Raises:
            AppInternalError: ``internal`` when no deletion authority is wired.
            AppUnavailable: ``library.unavailable`` when ``library.db`` cannot be read.
        """
        del actor  # authorised by ``@requires``; a preview journals nothing
        permit = self._required_permit()
        return tuple(self._preview_one(permit, ref) for ref in refs)

    def _preview_one(self, permit: DeletePermit, ref: MediaRef) -> DeletionPreview:
        """Read one medium's verdict.

        Args:
            permit: The deletion authority.
            ref: The medium.

        Returns:
            Its preview: it goes, it is kept and why, or the deletion would be refused and why.
        """
        try:
            [plan] = self._deletion_plans([ref], None)
            decided = _Decided.read(permit, [plan])
        except (AppNotFound, AppConflict) as refusal:
            if refusal.code is None:
                raise
            return DeletionPreview(ref=ref, verdict=PreviewVerdict.REFUSED, reason=str(refusal.code.value))
        except AppUnavailable as refusal:
            if refusal.code is not RefusalCode.LIBRARY_OBLIGATIONS_UNREADABLE:
                raise
            return DeletionPreview(ref=ref, verdict=PreviewVerdict.REFUSED, reason=str(refusal.code.value))
        judged, reason = self._judged(plan, decided)
        return DeletionPreview(
            ref=ref,
            verdict=PreviewVerdict.KEEPS if reason is not None else PreviewVerdict.DELETES,
            reason=reason.value if reason is not None else None,
            folders=plan.named,
            folders_gone=plan.gone,
            owed_until=judged.owed_until if reason is KeptReason.SEED_OWED else None,
            tracker=judged.rules_unwritten_tracker if reason is KeptReason.SEED_RULES_UNWRITTEN else None,
            folders_of_another=plan.of_another,
            state=_state_of(plan) if reason is None else None,
        )

    def _judged(self, plan: _DeletionPlan, decided: _Decided) -> tuple[MediaDeletion, KeptReason | None]:
        """Say what one medium's deletion would do now: the same reading as the deletion's own report.

        Args:
            plan: What it touches.
            decided: The decisions read for its folders.

        Returns:
            The deletion as it would be reported were it kept, and why it would be; ``None`` when it would go.
        """
        provider, _provider_id = ref_key(plan.ref)
        refused, unjudged = self._judged_in_sandbox(plan, provider)
        vetoes = [directory for _root, directory in plan.targets if decided.may_delete(directory) != ALLOW]
        owed = [decided.owed_until(directory) for directory in vetoes]
        known = [moment for moment in owed if moment is not None]
        unwritten = [decided.rules_unwritten_tracker(directory) for directory in vetoes]
        # What would be kept is judged by its counts.
        judged = MediaDeletion(
            ref=plan.ref,
            folders_deleted=0,
            folders_vetoed=len(vetoes),
            folders_failed=plan.unresolved + unjudged,
            folders_unreachable=plan.unreachable,
            rows_removed=0,
            plex=PlexOutcome.NOT_NEEDED,
            owed_until=max(known) if owed and len(known) == len(owed) else None,
            rules_unwritten_tracker=next((tracker for tracker in unwritten if tracker is not None), None),
            folders_refused=refused,
            state_unrecorded=bool(vetoes) and all(decided.state_unrecorded(directory) for directory in vetoes),
            filing_unknown=bool(vetoes) and all(decided.filing_unknown(directory) for directory in vetoes),
            folders_of_another=plan.of_another,
        )
        kept = judged.folders_vetoed + judged.folders_failed + judged.folders_unreachable + judged.folders_refused
        nothing_goes = bool(plan.of_another) and not plan.targets
        return judged, judged.kept_reason if kept or nothing_goes else None

    def _hold(self, held: ExitStack, plans: Sequence[_DeletionPlan], *, wait_s: float = LIBRARY_FOLDER_WAIT_S) -> None:
        """Take the lock of every folder the plans delete, then refuse while a writer runs.

        The order is the claim-first-then-verify of ``lock.py``: the folder locks first, so a tunnel's
        dispatch asking for one waits and a pipeline holder or the pipeline lane's admission backs off; then
        the writer, which a batch's dispatch (it takes no folder lock) is. The folders are taken in the order
        of their keys, waiting up to *wait_s* for all together.

        Args:
            held: Where the locks are held; the caller's ``with`` gives them back on every way out.
            plans: What the request deletes.
            wait_s: How long the folders are waited for.

        Raises:
            AppConflict: ``library.locked`` when a folder is still held at the bound, when a lock file
                cannot be opened (an unreadable lock never reads free), or when a writer is alive.
        """
        folders = [
            folder
            for plan in plans
            for folder in (*(directory for _root, directory in plan.targets), *plan.spelled, *plan.also_held)
        ]
        try:
            held.enter_context(
                library_folders_lock(
                    folders,
                    self._data_dir,
                    timeout=wait_s,
                    sleep=self._sleep,
                    monotonic=self._monotonic,
                )
            )
        except SqliteLockError as exc:
            log.warning("app.library.delete_folder_held", folders=len(folders), wait_s=wait_s)
            raise AppConflict("A tunnel is filing into a folder to delete.", code=RefusalCode.LIBRARY_LOCKED) from exc
        except OSError as exc:
            log.error("app.library.delete_folder_lock_unreadable", error=type(exc).__name__, detail=str(exc))
            raise AppConflict("A folder lock cannot be read.", code=RefusalCode.LIBRARY_LOCKED) from exc
        if self._written():
            raise AppConflict("The pipeline holds the library.", code=RefusalCode.LIBRARY_LOCKED)

    def _written(self) -> bool:
        """Whether a writer of the staging and the library is alive, but for the request this one runs under.

        The request is named by ``PERSONALSCRAPER_RUN_UID`` (a maintenance command's own deletion runs
        under its request, which is not its own writer).

        Returns:
            ``True`` when one excludes this deletion.
        """
        uid = os.environ.get(RUN_UID_ENV) or None
        with self._opened_store() as store:
            found = hold.writer(
                store,
                time.time(),
                pid_alive=pid_alive,
                this_host=socket.gethostname(),
                but=RunUid(uid) if uid else None,
            )
        if hold.excludes(found):
            log.info("app.library.delete_refused_writer", kind=found.kind if found else None)
            return True
        return False

    @contextmanager
    def _opened_store(self) -> Iterator[AppStore]:
        """The environment's ``app.db``.

        Yields:
            The store given, or one opened from the data directory and closed after.
        """
        if self._store is not None:
            yield self._store
            return
        store = AppStore(store_path(self._data_dir, StoreName.APP))
        try:
            yield store
        finally:
            store.close()

    @requires("deleteLibraryItems")
    def settle_cut_short(self, actor: Actor) -> int:
        """Settle the deletions whose process died half way, by what the disks show (:mod:`~.cut_short`).

        Args:
            actor: The system; authorised by ``@requires``: an instance that deletes nothing settles nothing.

        Returns:
            How many were settled. It never raises: what cannot be settled now waits for the next look.
        """
        from personalscraper.app.library.cut_short import settle_cut_short  # noqa: PLC0415 — it uses this module

        del actor  # authorised by ``@requires``; each line names who asked its deletion
        try:
            with self._opened_store() as store:
                return settle_cut_short(self, store, store_path(self._data_dir, StoreName.APP))
        except Exception:  # a housekeeping look never stops its caller
            log.exception("app.library.settle_cut_short_failed")
            return 0

    def _begin(
        self,
        actor: Actor,
        plans: Sequence[_DeletionPlan],
        going: Sequence[Sequence[tuple[Path, Path]]],
        run_uid: str | None,
        kept: tuple[str, str] | None,
    ) -> tuple[int | None, Sequence[tuple[Path, Path]]]:
        """Write a medium's deletion down WHOLE, and what Plex will be owed, before its first file goes.

        Args:
            actor: Who deletes.
            plans: What the deletion touches, one plan an index row; the first names the medium.
            going: Each plan's folders that go.
            run_uid: The run its journal lines are tied to, if any.
            kept: The disk's label and the folder that stays, when only a medium's other folders go.

        Returns:
            The row to forget once it ended, ``None`` without one; and the folders that may not go, all of them when
            it could not be written: what a process that died half way left could not be found again.
        """
        targets = [target for some in going for target in some]
        if not targets:
            return None, ()
        plan = plans[0]
        provider, provider_id = ref_key(plan.ref)
        # THE MOMENT IS READ BEFORE THE FOLDERS: a file written from here on came after.
        begun_at = time.time()
        labels: dict[Path, str] = {}
        try:
            with open_reader(self._index) as reader:
                title = self._title_of(reader, plan)
                for one in plans:
                    for copy in reader.item_copies(one.item_id):
                        if copy.mount_path is not None:
                            labels[Path(copy.mount_path).resolve()] = copy.disk_label
        except (AppUnavailable, OSError, sqlite3.Error):
            title = next(iter(plan.named), "")
        begun = BegunDeletion(
            id=None,
            begun_at=begun_at,
            provider=provider.value,
            provider_id=provider_id,
            kind=plan.kind,
            entries=tuple(
                BegunEntry(int(one.item_id), dict(one.ids), stays=isinstance(one, _CopyPlan)) for one in plans
            ),
            title=title or targets[0][1].name,
            account_id=str(actor.account_id),
            actor=_who(actor, plan),
            folders=tuple(
                _begun_folder(one.item_id, labels.get(root.resolve(), root.name), root, folder)
                for one, some in zip(plans, going, strict=True)
                for root, folder in some
            ),
            spelled=tuple(str(folder) for one in plans for folder in one.spelled),
            act_uid=os.environ.get(RUN_UID_ENV) or None,
            run_uid=run_uid,
            kept=kept,
        )
        try:
            with self._opened_store() as store:
                row = store.begun_deletions.insert(begun)
        except Exception:
            log.error("app.library.delete_not_written_down", item_id=plan.item_id, exc_info=True)
            return None, targets
        # HARMLESS WHEN NOTHING GOES IN THE END: the retry forgets a folder that is still there.
        self._owe_plex([folder for _root, folder in targets])
        return row, ()

    def _ended(self, row: int | None) -> None:
        """Forget a deletion written down: its process saw it to its end.

        ONE THAT RAN UNDER AN ACT STAYS UNTIL THE ACT SAYS ITS END: a process that dies in between would leave the act
        without one, and nothing to read it back from (:mod:`~.cut_short` forgets it).

        Args:
            row: Its row, if any; one that stays is settled at the next look, which finds nothing left to do.
        """
        if row is None:
            return
        try:
            with self._opened_store() as store:
                uid = os.environ.get(RUN_UID_ENV)
                if uid and ends_a_deletion(store.runs.get(RunUid(uid))):
                    store.begun_deletions.end(row)
                else:
                    store.begun_deletions.forget(row)
        except Exception:  # never the deletion's failure
            log.warning("app.library.begun_deletion_not_forgotten", exc_info=True)

    def _owe_plex(self, gone: Sequence[Path]) -> None:
        """Write down what Plex is to be told of.

        Args:
            gone: The folders, or the files.
        """
        if self._plex is not None:
            self._plex_gone(self._plex).owe(gone)

    def _tell_plex_apart(self, gone: Sequence[Path]) -> None:
        """Tell Plex what went without waiting for it; with nobody to do it apart, the hourly retry tells it.

        Args:
            gone: The folders, or the files.
        """
        plex = self._plex
        if plex is not None and gone and self._follow_ups is not None:
            self._follow_ups.start(lambda: self._plex_gone(plex).tell(gone))

    def _deletion_plans(
        self, refs: Sequence[MediaRef], known_folders: Mapping[tuple[str, str], int] | None
    ) -> list[_DeletionPlan]:
        """Validate every reference and name what each deletion touches; refuse before anything goes.

        Args:
            refs: The media asked.
            known_folders: How many media folders the caller knows a medium to sit in, by
                ``(provider, provider id)``; ``None`` asks nothing of the caller (a preview, which
                deletes nothing and lists the folders itself).

        Returns:
            One plan per distinct medium (one index row, whichever of its ids named it), in
            request order, without the folders whose NFO names another medium.

        Raises:
            AppNotFound: ``media.not_found`` when no row holds an id.
            AppConflict: ``media.ambiguous`` when an id is held more than once, when another row
                holds live files in the medium's media folder, or when the deletion would remove
                several media folders of one row whose count the caller does not name: one row in
                several folders goes whole, and only for a caller that was told how many — any other
                request would delete folders it never saw.
        """
        plans: list[_DeletionPlan] = []
        seen: set[tuple[Provider, str]] = set()
        planned: set[int] = set()
        with open_reader(self._index) as reader:
            for ref in refs:
                key = ref_key(ref)
                if key in seen:
                    continue
                seen.add(key)
                provider, provider_id = key
                params = {"provider": provider.value, "providerId": provider_id}
                # The wire names no kind, and a TMDB number is two ids (a film's, a show's): every row
                # of either kind holding it counts, so a show and a film sharing it are ambiguous, never
                # the film preferred.
                movies, movie_folders = held_of(reader, ref, "movie")
                shows, show_folders = held_of(reader, ref, "show")
                holders, folders = [*movies, *shows], {**movie_folders, **show_folders}
                row = _the_one_holder(holders, key)
                if row.item_id in planned:
                    # One row named by two of its ids (its TVDB and its TMDB id): deleted once,
                    # under the first ref that named it.
                    continue
                planned.add(row.item_id)
                own = folders.get(row.item_id, set())
                if any(holders_of - {row.item_id} for holders_of in reader.folder_holders(own).values()):
                    # Another row's live files sit in this medium's folder: deleting it would
                    # take them while that row stays live.
                    raise AppConflict(
                        "Another library row holds files in this media folder.",
                        code=RefusalCode.MEDIA_AMBIGUOUS,
                        params=params,
                    )
                mounted = reader.mounted_media_folders(row.item_id)
                # Keyed by the folder's (device, inode): two spellings of one folder (NFC / NFD,
                # unequal as paths, one directory on APFS) delete it once.
                targets: dict[tuple[int, int], tuple[Path, Path]] = {}
                named: dict[tuple[int, int], str] = {}
                spelled: list[Path] = []
                unresolved = gone = 0
                for one in mounted:
                    found = deletable_folder(one)
                    identity = _folder_identity(found[1]) if found is not None else None
                    if found is None and _already_gone(one):
                        # Removed outside the app, or by an earlier call whose index write failed: nothing
                        # to delete, and nothing that keeps the medium's rows (HR-7).
                        log.info("app.library.delete_folder_already_gone", item_id=row.item_id, folder=one[1])
                        gone += 1
                        continue
                    if found is None or identity is None:
                        unresolved += 1
                        continue
                    targets.setdefault(identity, found)
                    named.setdefault(identity, unicodedata.normalize("NFC", one[1]))
                    spelled.append(Path(one[0]) / one[1])
                # The count asked of the caller is the one the preview hands it: the folders this plan
                # would remove, never the index's (which also counts a folder the disks no longer list, a
                # disk that is not mounted and a second spelling of one directory). A request never
                # removes several folders it was not told of; a folder that is not removed asks no count.
                plan = _DeletionPlan(
                    ref=ref,
                    item_id=row.item_id,
                    targets=tuple(targets.values()),
                    unresolved=unresolved,
                    unreachable=max(0, len(folders.get(row.item_id, ())) - len(mounted)),
                    spelled=tuple(spelled),
                    named=tuple(named.values()),
                    gone=gone,
                    kind=row.kind,
                    ids=row.ids,
                )
                # A FOLDER SPARED HERE STAYS SPARED: read again under the locks, a NFO being written at that moment
                # contradicts nothing, and the folder would go with a count that never covered it.
                plan = _sparing(plan)
                if len(targets) > 1 and known_folders is not None:
                    # A folder that names another medium stays: the preview counted the others alone. A caller
                    # told of them all, before that folder's NFO changed, was told of every folder that goes.
                    told = known_folders.get((provider.value, provider_id))
                    going = len(plan.targets)
                    if going > 1 and told not in (going, len(targets)):
                        raise AppConflict(
                            "Several media folders hold this id.", code=RefusalCode.MEDIA_AMBIGUOUS, params=params
                        )
                plans.append(plan)
        return plans

    def _compared_copies(self) -> list[tuple[IndexCopy, IndexFile]]:
        """The videos whose facts choose between the folders of one row, every folder of it mounted."""
        with open_reader(self._index) as reader:
            held = [
                reader.item_copies(ItemId(group.rows[0].item_id))
                for group in reader.duplicate_groups()
                if len(group.rows) == 1
            ]
        return [
            (copy, one)
            for copies in held
            if all(copy.mounted for copy in copies)
            for copy in copies
            for one in copy.files
            if is_video(one.name)
        ]

    def _compared_episodes(self, shows: Sequence[str]) -> list[tuple[IndexCopy, IndexFile]]:
        """The videos of the episodes held by several in one folder, of the shows asked.

        Args:
            shows: Titles or provider ids chosen; every show when empty.

        Returns:
            Each with its folder.
        """
        wanted = {fold_text(one) for one in shows}
        found: list[tuple[IndexCopy, IndexFile]] = []
        with open_reader(self._index) as reader:
            for row_id, title, external_ids, canonical in reader.shows_with_files_side_by_side():
                key = catalogue_key(parse_ids(external_ids), canonical)
                if wanted and not {fold_text(title), fold_text(key[1] if key else "")} & wanted:
                    continue
                for copy in reader.item_copies(ItemId(row_id)):
                    if copy.mounted:
                        found += [(copy, one) for one in compared_videos(copy)]
        return found

    def _read_stale(self, videos: Iterable[tuple[IndexCopy, IndexFile]]) -> None:
        """Read again, one disk after the other, the compared videos whose streams are older than their file.

        Older by the index's own times, or by the change time the disk gives now. Only those: no pass takes a
        video again for its change time alone, and no disk is read whole. One that cannot be read again stays
        out of date, and everything it is compared with stays.

        Args:
            videos: Each compared video with its folder.
        """
        asked: dict[int, Path] = {}
        for copy, one in sorted(videos, key=lambda pair: pair[0].disk_id):
            folder = _copy_folder(copy)
            if folder is not None and (one.stale or _changed_on_disk(folder[1] / one.name, one)):
                asked[one.file_id] = folder[1] / one.name
        read_headers(self._index_db, list(asked.items()))

    @requires("deleteLibraryItems")
    def delete_lesser_copies(
        self, actor: Actor, ranking: RankingConfig, *, apply: bool, run_uid: str | None = None
    ) -> tuple[GroupReport, ...]:
        """Keep the best copy of each medium one row holds in several folders, and delete the others.

        A compared video whose streams are older than its file is read again first, its headers only, and its
        tracks written in the index: a trial does it too.

        Each copy is scored by the acquisition ranking over the index's facts
        (``app/library/copies.py``). A group the facts do not settle, one with a copy on an
        unmounted disk, one whose videos on disk are not the index's, and one with a lesser
        copy still owing seeding is kept whole and reported with its reason. So is one whose videos
        to keep are not proved on the disk just before the others would go
        (``app/library/kept_video.py``); a trial proves them too, and says the same. A chosen group's
        lesser folders go as :meth:`delete_media`'s do (permit, journal, Plex),
        their files leave the index, and the row stays.

        Args:
            actor: Who deletes; authorised by ``@requires`` (``library.delete``).
            ranking: The configured acquisition ranking.
            apply: Delete; ``False`` only reports what would be, taking no lock.
            run_uid: The ``pipeline_run`` uid of the run that asked the deletion, written on each
                folder's journal row; ``None`` outside a run.

        Returns:
            One report per group.

        Raises:
            AppInternalError: ``internal`` when no deletion authority is wired.
            AppConflict: ``library.locked`` when ``apply`` and a run, a rescrape or a maintenance write runs,
                or a tunnel's dispatch still holds one of the folders after ``LIBRARY_FOLDER_WAIT_S``.
            AppUnavailable: ``library.obligations_unreadable`` when the seed obligations of a
                folder to delete cannot be read (nothing is deleted);
                ``library.unavailable`` when ``library.db`` cannot be read.
        """
        permit = self._required_permit()
        self._read_stale(self._compared_copies())
        with open_reader(self._index) as reader:
            groups = [group for group in reader.duplicate_groups() if len(group.rows) == 1]
            judged = [self._judge(reader, group, ranking) for group in groups]
        plans = [plan for _report, plan in judged if plan is not None]
        with ExitStack() as held:
            if apply:
                self._hold(held, plans)
                # The folders are held now: what was filed into them while the locks were awaited
                # (a dispatch the wait was for, a batch ended meanwhile) is judged before anything goes.
                judged = self._judged_again(groups, judged, ranking)
                plans = [plan for _report, plan in judged if plan is not None]
            decided = _Decided.read(permit, plans)
            judged = [self._held_back(report, plan, decided) for report, plan in judged]
            if not apply:
                return tuple(self._proven(report, plan)[0] for report, plan in judged)
            done: dict[ItemId, _Deleted] = {}
            settled: list[tuple[GroupReport, _CopyPlan | None]] = []
            for report, plan in judged:
                # Each group's proof just before its own copies go, not all ahead of the first deletion.
                report, plan = self._proven(report, plan)
                if plan is not None:
                    done[plan.item_id] = self._delete_one(actor, plan, decided, run_uid=run_uid)
                settled.append((report, plan))
            judged = settled
            self._drain_outbox()
            told = self._told_plex(list(done.values()), apart=False)
            plex = dict(zip(done, (one.plex for one in told.media), strict=True))
            return tuple(
                report if plan is None else self._applied(report, plan, done[plan.item_id].folders, plex[plan.item_id])
                for report, plan in judged
            )

    @requires("deleteLibraryItems")
    def delete_episode_copies(
        self,
        actor: Actor,
        ranking: RankingConfig,
        *,
        apply: bool,
        titles: Callable[[Mapping[str, int | str], str | None], Mapping[tuple[int, int], str]],
        shows: Sequence[str] = (),
        run_uid: str | None = None,
    ) -> tuple[tuple[EpisodeCopies, ...], tuple[EpisodeCopies, ...]]:
        """Keep the best video of each episode held by several in one folder, and delete the others.

        The choice is ``app/library/episode_copies.py``'s. The same deletion authority, folder locks, writer
        exclusion, journal and sandbox guard as the other deletions; a show's folder that still owes seeding,
        or may, keeps every file of it.

        Args:
            actor: Who deletes; authorised by ``@requires`` (``library.delete``).
            ranking: The configured acquisition ranking.
            apply: Delete; ``False`` only reports what would be, taking no lock.
            titles: Reads a show's catalogue from its ids and canonical provider.
            shows: Titles or provider ids the deletion is limited to; every show when empty.
            run_uid: The run written on each journal row.

        Returns:
            The episodes of the chosen shows, and those of the others, which nothing touches.

        Raises:
            AppNotFound: ``media.not_found`` when a named show holds no such files.
            AppConflict: ``media.ambiguous`` when a name is that of two shows.
            AppInternalError: ``internal`` when no deletion authority is wired.
            AppConflict: ``library.locked``, as :meth:`delete_lesser_copies`.
            AppUnavailable: ``library.obligations_unreadable``, ``library.unavailable``.
        """
        permit = self._required_permit()
        self._read_stale(self._compared_episodes(shows))
        chosen, left = self._episodes_judged(ranking, titles, shows)
        with ExitStack() as held:
            if apply:
                # The folders are held, then judged again: only what is still so may go.
                locked = self._episode_plans(chosen)
                self._hold(held, locked)
                first = {one.file_id for entry in chosen for one in entry.files if one.verdict is CopyVerdict.DELETE}
                chosen, left = self._episodes_judged(ranking, titles, shows)
                folders = {plan.targets[0][1] for plan in locked}
                chosen = [
                    entry.kept_whole(KeptWhole.FILES_DIFFER)
                    if entry.reason is None
                    and (
                        entry.media_folder not in folders
                        or any(one.verdict is CopyVerdict.DELETE and one.file_id not in first for one in entry.files)
                    )
                    else entry
                    for entry in chosen
                ]
            decided = _Decided.read(permit, self._episode_plans(chosen))
            chosen = [
                entry.kept_whole(KeptWhole.SEED_OWED)
                if entry.reason is None
                and entry.media_folder is not None
                and decided.may_delete(entry.media_folder) is not ALLOW
                else entry
                for entry in chosen
            ]
            if apply:
                chosen = self._delete_episode_files(actor, chosen, run_uid)
            else:
                chosen = [_proven_episode(entry) for entry in chosen]
        return tuple(chosen), tuple(left)

    def _episodes_judged(
        self,
        ranking: RankingConfig,
        titles: Callable[[Mapping[str, int | str], str | None], Mapping[tuple[int, int], str]],
        shows: Sequence[str],
    ) -> tuple[list[EpisodeCopies], list[EpisodeCopies]]:
        """Judge every episode held by several videos of one folder, and part the chosen shows' from the rest.

        Args:
            ranking: The configured acquisition ranking.
            titles: Reads a show's catalogue.
            shows: Titles or provider ids chosen; every show when empty.

        Returns:
            ``(chosen, left)``.

        Raises:
            AppNotFound: ``media.not_found`` when a named show holds no such files.
            AppConflict: ``media.ambiguous`` when a name is that of two shows.
        """
        wanted = {fold_text(one) for one in shows}
        named: dict[str, set[int]] = {}
        chosen: list[EpisodeCopies] = []
        left: list[EpisodeCopies] = []
        with open_reader(self._index) as reader, each_length_read_once():
            for row_id, title, external_ids, canonical in reader.shows_with_files_side_by_side():
                ids = parse_ids(external_ids)
                key = catalogue_key(ids, canonical)
                show_id = key[1] if key else ""
                entries: list[EpisodeCopies] = []
                for copy in reader.item_copies(ItemId(row_id)):
                    folder = _copy_folder(copy) if copy.mounted else None
                    refused = _episodes_refused(reader, copy, folder, row_id, ids)
                    entries += episode_copies(
                        row_id,
                        title,
                        show_id,
                        copy,
                        folder,
                        refused,
                        ranking,
                        functools.partial(titles, ids, canonical),
                    )
                names = {fold_text(title), fold_text(show_id)} & wanted
                if entries:
                    for name in names:
                        named.setdefault(name, set()).add(row_id)
                (chosen if names or not wanted else left).extend(entries)
        twice = sorted(name for name, rows in named.items() if len(rows) > 1)
        if twice:
            raise AppConflict(
                "Two shows bear this name.",
                code=RefusalCode.MEDIA_AMBIGUOUS,
                params={"providerId": ", ".join(twice)},
            )
        if wanted - named.keys():
            raise AppNotFound(
                "No show of this name holds such files.",
                code=RefusalCode.MEDIA_NOT_FOUND,
                params={"providerId": ", ".join(sorted(wanted - named.keys()))},
            )
        return chosen, left

    def _episode_plans(self, entries: Sequence[EpisodeCopies]) -> list[_DeletionPlan]:
        """One plan a show folder a video is to leave: what is locked and whose seeding is asked.

        Args:
            entries: The episodes judged.

        Returns:
            Them.
        """
        folders = {
            entry.media_folder: (entry.item_id, entry.root, entry.spelled)
            for entry in entries
            if entry.reason is None and entry.media_folder is not None and entry.root is not None
        }
        return [
            _DeletionPlan(
                ref=MediaRef(tvdb_id=0),
                item_id=ItemId(item_id),
                targets=((root, folder),),
                unresolved=0,
                unreachable=0,
                kind="show",
                ids={},
                spelled=spelled,
            )
            for folder, (item_id, root, spelled) in folders.items()
        ]

    def _delete_episode_files(
        self, actor: Actor, entries: Sequence[EpisodeCopies], run_uid: str | None
    ) -> list[EpisodeCopies]:
        """Delete the videos judged to go and their companions, retire their rows, and tell Plex.

        Args:
            actor: Who deletes.
            entries: The episodes judged, under their folders' locks.
            run_uid: The run written on each journal row.

        Returns:
            The entries, each video to delete now deleted or failed.
        """
        done: list[EpisodeCopies] = []
        gone: list[Path] = []
        for judged in entries:
            entry = _proven_episode(judged)
            kept = next((one.path for one in entry.files if one.verdict is CopyVerdict.KEEP), None)
            outcomes: dict[int, CopyVerdict] = {}
            # The twins first: each is compared with its file while that file is still there.
            for one in sorted(entry.files, key=lambda video: video.same_as is None):
                if one.verdict is not CopyVerdict.DELETE or kept is None:
                    continue
                outcomes[one.file_id] = self._unlink_copy(actor, one, kept, run_uid)
                if outcomes[one.file_id] is CopyVerdict.DELETED:
                    gone.append(one.path)
            files = tuple(replace(one, verdict=outcomes.get(one.file_id, one.verdict)) for one in entry.files)
            done.append(replace(entry, files=files))
        for item_id in {entry.item_id for entry in done}:
            ids = [
                one.file_id
                for entry in done
                if entry.item_id == item_id
                for one in entry.files
                if one.verdict is CopyVerdict.DELETED
            ]
            try:
                forget_copy_files(self._index_db, ItemId(item_id), ids)
            except sqlite3.Error:
                # The files are gone: the outbox event below, or the next scan, retires their rows.
                log.error("app.library.delete_rows_failed", item_id=item_id, exc_info=True)
        self._drain_outbox()
        if gone and self._plex is not None:
            self._owe_plex(gone)
            self._plex_gone(self._plex).tell(gone)
        return done

    def _still_a_copy(self, video: EpisodeVideo, kept: Path) -> bool:
        """Whether a video may still go, read on the disk just before it would.

        Args:
            video: It.
            kept: The file kept.

        Returns:
            Whether the sandbox's guard passes, and the file kept is there and is another file.
        """
        try:
            if is_sandboxed():
                if self._config is None:
                    raise SandboxGuardError(f"cannot delete {video.path}: a sandbox needs the config")
                assert_within_sandbox(self._config, video.path)
            # One file under two index rows is no copy: removing « the other » would remove it.
            if video.path.samefile(kept):
                return False
        except (SandboxGuardError, OSError) as exc:
            log.warning("app.library.episode_copy_refused", path=str(video.path), error=str(exc))
            return False
        return True

    def _differs(self, video: EpisodeVideo) -> bool:
        """Whether a video going as another's content is not that content, byte for byte.

        Args:
            video: It.

        Returns:
            Whether the two differ; ``False`` for a video the quality rules judged.

        Raises:
            OSError: One of the two cannot be read.
        """
        if video.same_as is None or filecmp.cmp(video.same_as, video.path, shallow=False):
            return False
        log.warning("app.library.episode_copy_not_identical", path=str(video.path))
        return True

    def _unlink_copy(self, actor: Actor, video: EpisodeVideo, kept: Path, run_uid: str | None) -> CopyVerdict:
        """Delete one video, then its own companions, each with its journal lines.

        Args:
            actor: Who deletes.
            video: It.
            kept: The file kept, which must still be there.
            run_uid: The run written on each journal row.

        Returns:
            ``DELETED`` once the video is gone, ``DIFFERS`` when it is not the content it was to go as, ``FAILED``
            otherwise. A companion that stays is logged and changes nothing.
        """
        who = f"cli:{actor.account_id}"
        if not self._still_a_copy(video, kept):
            return CopyVerdict.FAILED
        try:
            if self._differs(video):
                return CopyVerdict.DIFFERS
        except OSError as exc:
            log.warning("app.library.episode_copy_refused", path=str(video.path), error=str(exc))
            return CopyVerdict.FAILED
        if not self._unlink_journaled(video.path, who, run_uid):
            return CopyVerdict.FAILED
        try:
            # Read once the video is gone: what another video owns, one still to go or one refused, stays.
            own = companions(video.path.parent, video.path.name)
        except OSError as exc:
            log.warning("app.library.episode_companions_unread", path=str(video.path), error=str(exc))
            own = []
        for path in own:
            self._unlink_journaled(path, who, run_uid)
        tell_gone(video.path, self._index_db)
        return CopyVerdict.DELETED

    def _unlink_journaled(self, path: Path, who: str, run_uid: str | None) -> bool:
        """Remove one file between its two journal lines.

        Args:
            path: The file.
            who: Who the journal names.
            run_uid: The run written on each journal row.

        Returns:
            Whether it went.
        """
        if not self._journal.reachable():
            log.warning("library_clean_journal_unreachable", path=str(path))
            return False
        detail = f"{who}: lesser episode copy"
        self._journal.record(op=OP_DELETE, path=path, actor=who, detail=f"{INTENT_PREFIX}{detail}", run_uid=run_uid)
        try:
            path.unlink()
        except OSError as exc:
            failed = f"{FAILED_PREFIX}{detail}"
            self._journal.record(op=OP_DELETE, path=path, actor=who, detail=failed, run_uid=run_uid)
            log.warning("library_clean_file_delete_failed", path=str(path), error=str(exc))
            return False
        self._journal.record(op=OP_DELETE, path=path, actor=who, detail=detail, run_uid=run_uid)
        return True

    def _judge(
        self, reader: LibraryReader, group: DuplicateGroup, ranking: RankingConfig
    ) -> tuple[GroupReport, _CopyPlan | None]:
        """Choose one group's copy to keep, behind the guards a deletion asks.

        Args:
            reader: The open index.
            group: A group of one row.
            ranking: The configured acquisition ranking.

        Returns:
            Its report, and its deletion plan when a copy is chosen.
        """
        [row] = group.rows
        item_id = ItemId(row.item_id)
        copies = reader.item_copies(item_id)
        folders = [_copy_folder(copy) if copy.mounted else None for copy in copies]
        contents = [read_folder(found[1]) if found is not None else None for found in folders]
        reports = tuple(
            CopyReport(
                folder=f"{copy.disk_label}:{copy.folder}",
                verdict=CopyVerdict.KEPT,
                files=translate(copy, content, ranking, group.kind),
            )
            for copy, content in zip(copies, contents, strict=True)
        )
        report = GroupReport(group.provider, group.provider_id, row.item_id, row.title, None, None, reports)

        ref: MediaRef | None = None
        if group.provider_id.isdigit():
            number = int(group.provider_id)
            ref = MediaRef(tvdb_id=number) if group.provider == "tvdb" else MediaRef(tmdb_id=number)
        if ref is None or [holder.item_id for holder in held_of(reader, ref)[0]] != [row.item_id]:
            return replace(report, reason=KeptWhole.AMBIGUOUS), None
        if not all(copy.mounted for copy in copies):
            return replace(report, reason=KeptWhole.DISK_UNMOUNTED), None
        targets = [found for found in folders if found is not None]
        if len(targets) != len(copies) or len({_folder_identity(found[1]) for found in targets}) != len(copies):
            return replace(report, reason=KeptWhole.FOLDER_UNRESOLVED), None
        ids = parse_ids(row.external_ids_json)
        foreign = _not_all_its_own(reader, group, copies, targets)
        if foreign is not None:
            return replace(report, reason=foreign[0], detail=foreign[1]), None
        for copy, content, one in zip(copies, contents, reports, strict=True):
            if content is None or content.videos != indexed_videos(copy):
                return replace(report, reason=KeptWhole.FILES_DIFFER, detail=one.folder), None
        best, reason, detail = settle(reports, group.kind)
        if best is None:
            return replace(report, reason=reason, detail=detail), None
        lost = unaccounted(reports, contents, best)
        if lost is not None:
            return replace(report, reason=KeptWhole.OTHER_FILES, detail=lost), None

        kept = copies[best]
        assert kept.mount_path is not None  # its folder resolved above
        lesser = [index for index in range(len(copies)) if index != best]
        plan = _CopyPlan(
            ref=ref,
            item_id=item_id,
            targets=tuple(targets[index] for index in lesser),
            unresolved=0,
            unreachable=0,
            files={targets[index][1]: {one.file_id: one.name for one in copies[index].files} for index in lesser},
            kept_disk=kept.disk_label,
            kept_folder=Path(kept.mount_path) / kept.spellings[0],
            spelled=tuple(
                Path(mount) / spelling
                for index in lesser
                if (mount := copies[index].mount_path)
                for spelling in copies[index].spellings
            ),
            kind=group.kind,
            ids=ids,
            also_held=(targets[best][1], *(Path(kept.mount_path) / spelling for spelling in kept.spellings)),
            proof=tuple((targets[best][1] / one.name, one) for one in kept.files if is_video(one.name)),
        )
        verdicts = tuple(
            replace(one, verdict=CopyVerdict.KEEP if index == best else CopyVerdict.DELETE)
            for index, one in enumerate(reports)
        )
        return replace(report, copies=verdicts), plan

    def _proven(self, report: GroupReport, plan: _CopyPlan | None) -> tuple[GroupReport, _CopyPlan | None]:
        """Keep a chosen group whole when a video of the copy to keep is not proved on the disk.

        Args:
            report: The group's report.
            plan: Its deletion plan, ``None`` when already kept whole.

        Returns:
            The report and plan as they stand, or the group kept whole with the file and why.
        """
        if plan is None:
            return report, plan
        for video, indexed in plan.proof:
            doubt = unproved(video, indexed)
            if doubt is not None:
                stays = next(one.folder for one in report.copies if one.verdict is CopyVerdict.KEEP)
                kept = tuple(replace(one, verdict=CopyVerdict.KEPT) for one in report.copies)
                return replace(report, reason=doubt, detail=f"{stays}/{indexed.name}", copies=kept), None
        return report, plan

    def _judged_again(
        self,
        groups: Sequence[DuplicateGroup],
        judged: Sequence[tuple[GroupReport, _CopyPlan | None]],
        ranking: RankingConfig,
    ) -> list[tuple[GroupReport, _CopyPlan | None]]:
        """Judge again, once their folders are held, the groups a copy was chosen in.

        Args:
            groups: The groups, in the order of *judged*.
            judged: Their first judgement, read before the folder locks were taken.
            ranking: The configured acquisition ranking.

        Returns:
            Each group's judgement as its folders stand now. A group judged again to delete
            other folders than those held is kept whole (``files_differ``): only the held
            folders may go.
        """
        again: list[tuple[GroupReport, _CopyPlan | None]] = []
        with open_reader(self._index) as reader:
            for group, (report, plan) in zip(groups, judged, strict=True):
                if plan is None:
                    again.append((report, plan))
                    continue
                report, replan = self._judge(reader, group, ranking)
                if replan is not None and replan.targets != plan.targets:
                    kept = tuple(replace(one, verdict=CopyVerdict.KEPT) for one in report.copies)
                    report, replan = replace(report, reason=KeptWhole.FILES_DIFFER, copies=kept), None
                again.append((report, replan))
        return again

    def _held_back(
        self, report: GroupReport, plan: _CopyPlan | None, permit: _Decided
    ) -> tuple[GroupReport, _CopyPlan | None]:
        """Keep a chosen group whole when one of its lesser folders still owes seeding.

        Args:
            report: The group's report.
            plan: Its deletion plan, ``None`` when already kept whole.
            permit: The decisions read for the lesser folders.

        Returns:
            The report and plan as they stand, or the group kept whole.
        """
        if plan is None or all(permit.may_delete(directory) is ALLOW for _root, directory in plan.targets):
            return report, plan
        kept = tuple(replace(one, verdict=CopyVerdict.KEPT) for one in report.copies)
        return replace(report, reason=KeptWhole.SEED_OWED, copies=kept), None

    def _applied(self, report: GroupReport, plan: _CopyPlan, deleted: Sequence[Path], plex: PlexOutcome) -> GroupReport:
        """Say what a group's deletion did to each of its lesser copies.

        Args:
            report: The group's report, its lesser copies marked to delete.
            plan: Its deletion plan, whose targets follow the lesser copies' order.
            deleted: The folders that went.
            plex: How Plex was told.

        Returns:
            The report, each lesser copy deleted or failed.
        """
        targets = iter(plan.targets)
        copies = tuple(
            replace(one, verdict=CopyVerdict.DELETED if next(targets)[1] in deleted else CopyVerdict.FAILED)
            if one.verdict is CopyVerdict.DELETE
            else one
            for one in report.copies
        )
        return replace(report, copies=copies, plex=plex)

    def _judged_in_sandbox(self, plan: _DeletionPlan, provider: Provider) -> tuple[int, int]:
        """Judge every folder of a medium against a sandbox's roots before any of them is removed (row 718).

        A medium with one folder outside the roots keeps them all: none is removed before the guard refuses
        the other. A no-op in prod. Only the guard's refusal counts as one: an ``OSError`` while a folder's
        real path is read is no pass either, and keeps the medium as failed.

        Args:
            plan: What the medium's deletion touches.
            provider: The provider the medium is named at, for the log.

        Returns:
            ``(refused, failed)``: the folders the guard refused, and the folders that could not be judged
            (every folder of the medium when one could not). ``(0, 0)`` lets the removal go.
        """
        if not is_sandboxed():
            return 0, 0
        refused = 0
        for _root, directory in plan.targets:
            try:
                if self._config is None:
                    raise SandboxGuardError(f"cannot delete {directory}: a sandbox needs the config to know its roots")
                assert_within_sandbox(self._config, directory)
            except SandboxGuardError as exc:
                log.warning("app.library.delete_preprod_refused", provider=provider.value, error=str(exc))
                refused += 1
            except OSError as exc:
                log.warning("app.library.delete_sandbox_unjudged", provider=provider.value, error=str(exc))
                return 0, len(plan.targets)
        return refused, 0

    def _delete_one(
        self,
        actor: Actor,
        plan: _DeletionPlan,
        permit: _Decided,
        *,
        run_uid: str | None = None,
        written_down: bool = False,
    ) -> _Deleted:
        """Delete one validated medium's folders and, when nothing was kept, its rows.

        A :class:`_CopyPlan` deletes the lesser copies' folders alone. Whatever their outcomes,
        the files that left the disk are tombstoned (``rows_removed`` counts them), the medium's
        dispatch folder points at the copy kept and its row stays.

        An index write failure (``sqlite3.Error`` from :func:`~personalscraper.indexer.deletion.remove_items` or
        :func:`~personalscraper.indexer.deletion.forget_copy_files`) is logged and never raised:
        the medium is reported with ``rows_removed = 0``, so not deleted, and its deleted folders
        are still told to Plex.

        Args:
            actor: Who deletes.
            plan: What the medium's deletion touches.
            permit: The decisions read for every folder of the request, which each
                folder's deletion consults.
            run_uid: The ``pipeline_run`` uid each folder's journal row is tied to, ``None``
                outside a run (a web request).
            written_down: The caller wrote the deletion down, this plan among others, and forgets it.

        Returns:
            What was done, and its deleted folders (for Plex).
        """
        # READ AGAIN, under the folder's lock, just before it would go: a plan's reading spares, it never condemns.
        plan = _sparing(plan)
        who = _who(actor, plan)
        provider, provider_id = ref_key(plan.ref)
        deleted = vetoed = partial = 0
        failed = plan.unresolved
        if plan.unresolved:
            log.warning("app.library.delete_folder_unresolved", provider=provider.value, item_id=plan.item_id)
        folders: list[Path] = []
        owed: list[int | None] = []
        unwritten: list[str | None] = []
        unrecorded: list[bool] = []
        unplaced: list[bool] = []
        refused, judged = self._judged_in_sandbox(plan, provider)
        failed += judged
        # A medium in several folders goes whole or not at all (row 840): one folder owed to a tracker, on
        # a disk that is not there or that does not resolve keeps the others, so the answer « kept » never
        # covers a folder that went. The copies of a _CopyPlan are each their own deletion.
        held_back, vetoed_first = _kept_whole(plan, permit)
        vetoed += len(vetoed_first)
        owed.extend(permit.owed_until(directory) for directory in vetoed_first)
        unwritten.extend(permit.rules_unwritten_tracker(directory) for directory in vetoed_first)
        unrecorded.extend(permit.state_unrecorded(directory) for directory in vetoed_first)
        unplaced.extend(permit.filing_unknown(directory) for directory in vetoed_first)
        going = plan.targets if refused + judged == 0 and not held_back else ()
        allowed = [target for target in going if permit.may_delete(target[1]) == ALLOW]
        kept = (plan.kept_disk, str(plan.kept_folder)) if isinstance(plan, _CopyPlan) else None
        begun, undone = (None, ()) if written_down else self._begin(actor, [plan], [allowed], run_uid, kept)
        failed += len(undone)
        for _root, directory in [target for target in going if target not in undone]:
            try:
                result = delete_media_folder(
                    directory,
                    db_path=self._index_db,
                    journal=self._journal,
                    actor=who,
                    label=f"media {provider.value}/{provider_id}",
                    permit=permit,
                    run_uid=run_uid,
                    config=self._config,
                )
            except SandboxGuardError as exc:
                # Every folder passed the guard above: a refusal now (a link moved between the two) follows the
                # removal of the folders before it, so it is a failure of the medium, never « nothing tried ».
                log.warning("app.library.delete_preprod_refused", item_id=plan.item_id, error=str(exc))
                failed += 1
                continue
            if result.outcome is DeleteOutcome.VETOED:
                vetoed += 1
                owed.append(permit.owed_until(directory))
                unwritten.append(permit.rules_unwritten_tracker(directory))
                unrecorded.append(permit.state_unrecorded(directory))
                unplaced.append(permit.filing_unknown(directory))
            elif result.outcome is DeleteOutcome.FAILED:
                failed += 1
            elif result.outcome is DeleteOutcome.PARTIAL:
                # Part of the folder is gone, the rest is still there: it was not deleted. Its journal says
                # what was left, and its index event retires the files that went.
                log.warning("app.library.delete_folder_partial", item_id=plan.item_id, error=result.error)
                failed += 1
                partial += 1
            else:
                deleted += 1
                folders.append(directory)
        unreachable = plan.unreachable
        rows = 0
        rows_stay = False
        # A folder of another medium does not keep this one, whose own folders went: its row goes, and the next
        # indexing files that folder under the medium it names. Where nothing went, the row stays with it.
        nothing_went = bool(plan.of_another) and not folders
        if isinstance(plan, _CopyPlan) or (vetoed + failed + unreachable + refused == 0 and not nothing_went):
            try:
                if isinstance(plan, _CopyPlan):
                    rows = forget_copy_files(
                        self._index_db,
                        plan.item_id,
                        _files_gone(plan, folders),
                        kept_disk=plan.kept_disk,
                        kept_folder=plan.kept_folder,
                    )
                    self._read_kept(plan)
                else:
                    rows = remove_items(
                        self._index_db,
                        [plan.item_id],
                        # The folders just deleted are journaled by their own paths, which name the
                        # medium; a second, untitled « index:media_item/<id> » line would list the
                        # one deletion twice. Without a folder, the row's removal is the only trace.
                        journal=None if folders else self._journal,
                        actor=who,
                        reason=TOMBSTONE_REASON,
                    )
            except sqlite3.Error as exc:
                # The folders are gone already: the request goes on, the rows stay live and the
                # medium is reported not deleted. Its line stays: the next look retires them.
                rows_stay = True
                log.error(
                    "app.library.delete_rows_failed",
                    provider=provider.value,
                    item_id=plan.item_id,
                    error=type(exc).__name__,
                    detail=str(exc),
                )
        self._ended(None if rows_stay else begun)
        # The latest moment its vetoed folders' seeding is met; unknown when any one's is.
        known = [moment for moment in owed if moment is not None]
        owed_until = max(known) if owed and len(known) == len(owed) else None
        # The first tracker whose rules are not written, named for the screen (row 832).
        rules_unwritten_tracker = next((tracker for tracker in unwritten if tracker is not None), None)
        log.info(
            "app.library.media_deleted",
            provider=provider.value,
            item_id=plan.item_id,
            folders_deleted=deleted,
            folders_vetoed=vetoed,
            folders_failed=failed,
            folders_unreachable=unreachable,
            folders_refused=refused,
            folders_of_another=list(plan.of_another),
            rows_removed=rows,
        )
        return _Deleted(
            MediaDeletion(
                ref=plan.ref,
                folders_deleted=deleted,
                folders_vetoed=vetoed,
                folders_failed=failed,
                folders_unreachable=unreachable,
                rows_removed=rows,
                plex=PlexOutcome.NOT_NEEDED,
                owed_until=owed_until,
                rules_unwritten_tracker=rules_unwritten_tracker,
                folders_refused=refused,
                # Every vetoed folder's seeding state unrecorded: none named a debt (row 873).
                state_unrecorded=bool(unrecorded) and all(unrecorded),
                filing_unknown=bool(unplaced) and all(unplaced),
                folders_partial=partial,
                folders_of_another=plan.of_another,
            ),
            tuple(folders),
            plan.item_id,
            # A folder the plan could not delete is still there: whoever is told reads the disk.
            tuple(str(one) for one in (*plan.spelled, *folders)) if folders else (),
            rows_stay,
        )

    def _read_kept(self, plan: _CopyPlan) -> None:
        """Read the folder kept into the medium's row, which was read from another of its folders.

        Fail-soft: the row already points at the folder and bears its title; the next scan reads the rest.

        Args:
            plan: The deletion of the medium's other folders.
        """
        if self._config is None:
            return
        try:
            stage_kept_folder(self._config, plan.kept_folder)
        except (OSError, sqlite3.Error):
            log.warning("app.library.kept_folder_unread", item_id=plan.item_id, exc_info=True)

    def _delete_together(
        self, actor: Actor, plans: Sequence[_DeletionPlan], permit: _Decided, *, kept: tuple[str, str]
    ) -> MediaDeletion:
        """Delete several plans as one act, all of them or none, and tell Plex once.

        A folder vetoed or refused by the sandbox's guard keeps every folder of every plan: the operator asked
        for one outcome, never for part of it. A folder that names another medium is no part of it: it stays
        alone. A removal that fails stops the act there, the later plans kept. The caller holds the folders'
        locks (:meth:`_hold`) and read the decisions under them.

        Args:
            actor: Who deletes.
            plans: What goes, at least one; their first names the medium.
            permit: The decisions read for every folder.
            kept: The disk's label and the folder that stays.

        Returns:
            What was done over all the plans, as one medium's deletion.
        """
        provider, _provider_id = ref_key(plans[0].ref)
        plans = [_sparing(plan) for plan in plans]
        vetoed = [folder for plan in plans for _root, folder in plan.targets if permit.may_delete(folder) != ALLOW]
        judged = [self._judged_in_sandbox(plan, provider) for plan in plans]
        refused, unjudged = sum(one[0] for one in judged), sum(one[1] for one in judged)
        owed = [permit.owed_until(folder) for folder in vetoed]
        known = [moment for moment in owed if moment is not None]
        unwritten = [permit.rules_unwritten_tracker(folder) for folder in vetoed]
        whole = MediaDeletion(
            ref=plans[0].ref,
            folders_deleted=0,
            folders_vetoed=len(vetoed),
            folders_failed=unjudged,
            folders_unreachable=0,
            rows_removed=0,
            plex=PlexOutcome.NOT_NEEDED,
            owed_until=max(known) if owed and len(known) == len(owed) else None,
            rules_unwritten_tracker=next((tracker for tracker in unwritten if tracker is not None), None),
            folders_refused=refused,
            state_unrecorded=bool(vetoed) and all(permit.state_unrecorded(folder) for folder in vetoed),
            filing_unknown=bool(vetoed) and all(permit.filing_unknown(folder) for folder in vetoed),
            folders_of_another=tuple(name for plan in plans for name in plan.of_another),
        )
        if vetoed or refused or unjudged:
            log.info("app.library.delete_together_kept", plans=len(plans), reason=whole.kept_reason)
            return whole
        # ONE LINE FOR THE WHOLE ACT: cut short at the first row, the next ones were to go too, and are said to remain.
        begun, undone = self._begin(actor, plans, [plan.targets for plan in plans], None, kept)
        if undone:
            return replace(whole, folders_failed=len(undone))
        done: list[_Deleted] = []
        for plan in plans:
            done.append(self._delete_one(actor, plan, permit, written_down=True))
            if done[-1].deletion.kept_reason not in (None, KeptReason.ANOTHER_MEDIUM):
                break
        self._ended(None if any(one.rows_stay for one in done) else begun)
        self._drain_outbox()
        if any(one.deletion.folders_deleted or one.deletion.rows_removed for one in done):
            self._bus.emit(LibraryItemsDeleted(media_count=1))
        media = self._told_plex(done).media
        return replace(
            whole,
            folders_deleted=sum(one.folders_deleted for one in media),
            folders_vetoed=sum(one.folders_vetoed for one in media),
            folders_failed=sum(one.folders_failed for one in media),
            folders_partial=sum(one.folders_partial for one in media),
            rows_removed=sum(one.rows_removed for one in media),
            folders_of_another=tuple(dict.fromkeys(name for one in media for name in one.folders_of_another)),
            plex=next((one.plex for one in media if one.plex is not PlexOutcome.NOT_NEEDED), PlexOutcome.NOT_NEEDED),
        )

    def _drain_outbox(self) -> None:
        """Apply the index events the folders' deletions published, under the folder locks still held (row 885).

        Each folder's deletion publishes the event that retires its files gone from the disk, and nothing
        else on the web path drains it: the System page counted it pending until the next dispatch, rescrape or scan.
        Every pending event is applied, as the dispatch's drain does, by
        :func:`~personalscraper.indexer.outbox.drain_library` on a connection of its own, opened once the
        deletion's index writes are committed and closed (``remove_items``, ``forget_copy_files``), so no
        transaction of the deletion is open on ``library.db``. A drain that fails is logged and changes nothing
        of the deletion's answer: its events stay pending, counted, for the next drain.
        """
        started = self._monotonic()
        try:
            applied = drain_library(self._index_db, None if self._config is None else self._config.indexer)
        except Exception:  # the folders are gone and answered for; the events wait for the next drain
            log.warning("app.library.delete_outbox_drain_failed", exc_info=True)
            return
        log.info("app.library.delete_outbox_drained", applied=applied, seconds=round(self._monotonic() - started, 3))

    def _plex_gone(self, plex: PlexClient) -> PlexGone:
        """What tells Plex a folder went, and keeps telling it.

        Args:
            plex: The Plex server.

        Returns:
            It, over this deletion's store.
        """
        return PlexGone(
            plex, self._index, store=self._store, config=self._config, sleep=self._sleep, monotonic=self._monotonic
        )

    def _tell_deleted(self, done: Sequence[_Deleted]) -> None:
        """Tell :attr:`on_deleted` the folders that went, each spelling once.

        Args:
            done: Each medium's deletion.
        """
        gone = list(dict.fromkeys(folder for one in done for folder in one.spelled))
        if gone and self.on_deleted is not None:
            self.on_deleted(gone)

    def _told_plex(self, done: Sequence[_Deleted], *, apart: bool = True) -> DeletionReport:
        """Tell Plex of every deleted folder at once, and fold its steps into each medium's report.

        THE FOLDERS ARE GONE: the answer does not wait for Plex, whose scan lasts past half a minute while a large
        file is copied. With ``follow_ups`` it is told apart, and the report says it follows.

        A sandbox (every environment but prod) tells its own sections, on the Plex server it
        shares with prod, but never cleans the bundles: that clean purges the whole server.

        Called once every deletion of the request is done: one scan and one trash a section.

        Args:
            done: Each medium's deletion and its deleted folders.
            apart: Whether Plex may be told after the answer; a command prints what became of it, and waits.

        Returns:
            The request's report.
        """
        self._tell_deleted(done)
        if self._plex is not None:
            # Written down again as it went: a retry that came while the folder stood forgot it.
            self._owe_plex([folder for one in done for folder in one.folders])
        if apart and self._follow_ups is not None and self._plex is not None and any(one.folders for one in done):
            self._follow_ups.start(lambda: self._with_plex(done))
            media = tuple(
                replace(one.deletion, plex=PlexOutcome.FOLLOWING) if one.folders else one.deletion for one in done
            )
            return DeletionReport(deleted=sum(1 for one in media if one.deleted), media=media)
        return self._with_plex(done)

    def _with_plex(self, done: Sequence[_Deleted]) -> DeletionReport:
        """Tell Plex, wait for it, and fold its steps into each medium's report.

        Args:
            done: Each medium's deletion.

        Returns:
            The report.
        """
        deleted = [folder for one in done for folder in one.folders]
        steps = self._plex_gone(self._plex).tell(deleted) if self._plex is not None and deleted else {}
        media: list[MediaDeletion] = []
        for one in done:
            report = one.deletion
            if one.folders and self._plex is None:
                report = replace(report, plex=PlexOutcome.NOT_CONFIGURED)
            elif one.folders:
                # The worst of its folders' sections speaks for the medium.
                mine = [steps[folder] for folder in one.folders]
                chosen = min(mine, key=lambda step: _PLEX_SEVERITY.index(step.outcome))
                report = replace(report, plex=chosen.outcome, plex_steps=chosen)
            # The outcome is not on the wire: the log is where it is read.
            log.info("app.library.delete_plex", item_id=one.item_id, outcome=report.plex.value)
            media.append(report)
        return DeletionReport(deleted=sum(1 for one in media if one.deleted), media=tuple(media))
