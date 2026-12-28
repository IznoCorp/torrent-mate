"""Deletion by medium: what a deletion reports, and the steps after its folders go (K2-10).

:meth:`LibraryDeletion.delete_media <personalscraper.app.library.deleting.LibraryDeletion.delete_media>`
validates every reference, then deletes each medium's folders through the one folder-deletion
primitive (``indexer/deletion.py``). This module holds what follows a folder's deletion, each
step reported, none rolled back:

- the parent folders the deletion left empty are removed, up to and never including the
  library root (the disk's mount point the index names);
- the medium's index rows are removed, each with its ``deleted_item`` tombstone and its
  ``destructive_op`` journal row;
- Plex is told once every deletion of the request is done, per section touched (the
  section indexing the deleted folder): one partial scan per refresh path (the nearest
  ancestor of a deleted folder still standing inside the section's location, else that
  location), ONE bounded wait for that section's scan to end, one emptied trash; then ONE
  bundle clean for the whole request. The trash is kept, for a named reason, while a
  location of the section is missing or a disk is unmounted: emptying it then would purge
  the items Plex holds as unavailable. A Plex failure is reported, never undone: the files
  are gone, and Plex catches up on its next scan.

Every artwork of a medium (poster, fanart, season posters…) lives in its media folder, so
the folder's deletion takes them all.
"""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Final

from personalscraper.conf.sandbox_guard import under_own_root
from personalscraper.core.identity import MediaRef
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.api.plex import PlexClient, PlexSection

log = get_logger("app.library.deletion")

__all__ = [
    "PLEX_SCAN_GRACE_S",
    "PLEX_SCAN_POLL_S",
    "PLEX_SCAN_WAIT_S",
    "DeletionPreview",
    "DeletionReport",
    "FollowUps",
    "KeptReason",
    "MediaDeletion",
    "PlexOutcome",
    "TOMBSTONE_REASON",
    "PlexSteps",
    "PreviewVerdict",
    "TrashKept",
    "follow_up_plex",
    "remove_empty_parents",
]

#: ``deleted_item.reason`` of a row removed with its medium.
TOMBSTONE_REASON: Final[str] = "media_deleted"

#: The longest a request waits for one section's scan to end, in seconds: the deletion
#: holds its folders' locks meanwhile.
PLEX_SCAN_WAIT_S: Final[float] = 30.0

#: The pause before the first read of a section's scan state: Plex starts a requested scan
#: a moment after it answers, and a scan read idle before it starts is no scan done.
PLEX_SCAN_GRACE_S: Final[float] = 2.0

#: The pause between two reads of a section's scan state.
PLEX_SCAN_POLL_S: Final[float] = 1.0


class FollowUps:
    """Runs what follows a deletion apart from its answer, each on a thread of its own.

    A web process answers and forgets it; a worker waits for it before it exits (:meth:`wait`).
    """

    def __init__(self) -> None:
        """Hold none yet."""
        self._threads: list[threading.Thread] = []

    def start(self, follow_up: Callable[[], object]) -> None:
        """Start one.

        Args:
            follow_up: What to run; its failure is logged, nobody being left to hear it.
        """

        def run() -> None:
            """Run it, and log what it raises."""
            try:
                follow_up()
            except Exception:
                log.exception("app.library.delete_follow_up_failed")

        thread = threading.Thread(target=run, name="deletion-follow-up", daemon=True)
        self._threads = [one for one in self._threads if one.is_alive()]
        self._threads.append(thread)
        thread.start()

    def wait(self) -> None:
        """Wait for every one started: each is bounded by the time a Plex scan is waited for."""
        for thread in list(self._threads):
            thread.join()


class PlexOutcome(StrEnum):
    """How Plex was told of one medium's deletion."""

    REFRESHED = "refreshed"
    """Its section rescanned, the scan ended, the trash emptied and the bundles cleaned."""
    FAILED = "failed"
    """One step at least failed (see :class:`PlexSteps`), or no section indexes the folder."""
    NOT_CONFIGURED = "not_configured"
    """No Plex server is configured: nothing was asked."""
    NOT_NEEDED = "not_needed"
    """No folder of the medium was deleted: Plex was left alone."""
    FOLLOWING = "following"
    """Plex is told apart, after the deletion was answered: its scan can last as long as a large copy does."""
    TRASH_KEPT = "trash_kept"
    """Its section rescanned, the scan ended and the bundles cleaned, its trash kept on
    purpose (see :class:`TrashKept`): the medium leaves Plex at a later emptied trash."""


class KeptReason(StrEnum):
    """Why a medium was kept (operator ruling R2).

    The first that holds, in the order :attr:`MediaDeletion.kept_reason` reads them:
    ``seed_rules_unwritten`` / ``seed_filing_unknown`` / ``seed_owed`` / ``seed_state_unrecorded`` (a vetoed
    folder, rows 832 and 873), ``disk_unreachable``,
    ``failed`` for a folder whose removal failed, ``outside_sandbox``, ``another_medium``, then
    ``failed`` for whatever else kept it.
    """

    SEED_RULES_UNWRITTEN = "seed_rules_unwritten"
    """The deletion authority kept one of its folders: its tracker's seeding rules are not written,
    so nothing is known of what it is owed (row 832)."""
    SEED_OWED = "seed_owed"
    """The deletion authority kept one of its folders: a tracker is still owed its seeding."""
    SEED_STATE_UNRECORDED = "seed_state_unrecorded"
    """The deletion authority kept its folders: a torrent filed there has no recorded seeding state (no
    obligation row, or one naming no tracker), and what it owes is unknown (row 873)."""
    SEED_FILING_UNKNOWN = "seed_filing_unknown"
    """The deletion authority kept its folders: a torrent still owed its seeding may have been filed there, and
    nothing recorded says where it went."""
    DISK_UNREACHABLE = "disk_unreachable"
    """One of its folders is on a disk the index says is not mounted."""
    FAILED = "failed"
    """A folder's removal failed or was refused for its own state, or its index rows could not be removed."""
    OUTSIDE_SANDBOX = "outside_sandbox"
    """In a sandbox, the guard refused one of its folders: it lies outside the sandbox's own marked roots
    (prod's library, copied into the preprod's index), so this environment never removes it (row 718)."""
    ANOTHER_MEDIUM = "another_medium"
    """No folder of it went: the NFO in the folders asked names another medium, which the index does not know yet."""


class TrashKept(StrEnum):
    """Why a section's trash was not emptied, though Plex answered.

    Plex's emptyTrash purges every item of the section it holds as unavailable, and the
    items of a disk that is not there are unavailable too: emptying the trash then would
    take them from Plex.
    """

    LOCATION_MISSING = "location_missing"
    """A location of the section is not an existing directory (and no deletion of the
    request removed it)."""
    DISK_UNMOUNTED = "disk_unmounted"
    """A disk the index knows is not mounted."""
    NOT_OWN_SECTION = "not_own_section"
    """In a sandbox, a location of the section lies outside the sandbox's own marked roots: the
    section is prod's too on the shared server, and its trash holds prod's unavailable items."""


@dataclass(frozen=True)
class PlexSteps:
    """Each Plex step's outcome for one section.

    Attributes:
        section: The section's key, or ``None`` when no section indexes the folder.
        refreshed: Every partial scan asked of the section was accepted.
        scan_ended: The section was read idle within :data:`PLEX_SCAN_WAIT_S`.
        trash_emptied: The section's trash emptying was accepted.
        bundles_cleaned: The request's one bundle clean was accepted.
        trash_kept: Why the trash was not asked to empty, ``None`` when it was asked.
        bundles_skipped: The bundle clean was not asked, on purpose: a sandbox shares prod's
            Plex server and the clean purges the whole server.
    """

    section: str | None
    refreshed: bool
    scan_ended: bool
    trash_emptied: bool
    bundles_cleaned: bool
    trash_kept: TrashKept | None = None
    bundles_skipped: bool = False

    @property
    def outcome(self) -> PlexOutcome:
        """How Plex was told, from its steps.

        Returns:
            ``REFRESHED`` when every step succeeded; ``TRASH_KEPT`` when every step asked
            succeeded and the trash was kept on purpose; else ``FAILED``.
        """
        asked = self.refreshed and self.scan_ended and (self.bundles_cleaned or self.bundles_skipped)
        if asked and self.trash_kept is not None:
            return PlexOutcome.TRASH_KEPT
        return PlexOutcome.REFRESHED if asked and self.trash_emptied else PlexOutcome.FAILED


@dataclass(frozen=True)
class MediaDeletion:
    """What the deletion of one medium did.

    Attributes:
        ref: The medium, as the request named it.
        folders_deleted: Its media folders deleted.
        folders_vetoed: Its media folders the deletion authority kept (a seed obligation).
        folders_failed: Its media folders whose removal failed, that do not
            resolve inside their disk (reached through a symlink, or absent without its category
            listing it as absent), or whose disk
            root is on no mounted volume though the index says it is mounted.
        folders_unreachable: Its media folders on a disk the index says is not mounted.
        parents_removed: The parent folders its deletion left empty, removed.
        rows_removed: Its index rows removed (none unless every folder was deleted or already gone); for a
            deletion of lesser copies, the files of the deleted folders tombstoned.
        plex: How Plex was told.
        plex_steps: Each Plex step's outcome, ``None`` when Plex was not asked.
        owed_until: When the seeding its vetoed folders owe is met, epoch seconds — the
            latest over them — or ``None`` when none was vetoed or the authority does not
            know it.
        rules_unwritten_tracker: The first tracker whose seeding rules are not written among its
            vetoed folders' (row 832), ``None`` when none is.
        state_unrecorded: Every vetoed folder was kept because the seeding state of a torrent filed
            there is recorded nowhere (row 873), or because one still owed its seeding may be filed there.
        filing_unknown: Every vetoed folder was kept for the latter.
        folders_refused: Its media folders the sandbox guard refused: in a sandbox, a folder
            outside its own marked roots. Counted apart from ``folders_failed``: nothing was
            tried on them, and the medium is kept for its own reason (row 718).
        folders_partial: Its media folders whose removal failed once part of their files were gone,
            counted in ``folders_failed`` too.
        folders_of_another: Its media folders the index files under it and whose NFO, read as they were about to
            go, names another medium, as a screen names them: never deleted, and never what keeps the medium when
            another folder of it went.
    """

    ref: MediaRef
    folders_deleted: int
    folders_vetoed: int
    folders_failed: int
    folders_unreachable: int
    parents_removed: int
    rows_removed: int
    plex: PlexOutcome
    plex_steps: PlexSteps | None = None
    owed_until: int | None = None
    rules_unwritten_tracker: str | None = None
    folders_refused: int = 0
    state_unrecorded: bool = False
    filing_unknown: bool = False
    folders_partial: int = 0
    folders_of_another: tuple[str, ...] = ()

    @property
    def deleted(self) -> bool:
        """Whether the medium went entirely: no folder kept, and its rows removed or its folders deleted.

        Folders deleted whose rows an index write failed to remove are gone all the same (HR-7): the
        rows left live are removed by the identical call, which finds the folders already gone.
        """
        kept = self.folders_vetoed + self.folders_failed + self.folders_unreachable + self.folders_refused
        return kept == 0 and (self.rows_removed > 0 or self.folders_deleted > 0)

    @property
    def kept_reason(self) -> KeptReason | None:
        """Why the medium was kept, ``None`` when it went: the first of :class:`KeptReason` that holds.

        A folder whose removal failed outranks one the sandbox guard refused: the failure is what the
        operator must hear, and the refusal's reason never covers it.
        """
        if self.deleted:
            return None
        if self.folders_vetoed:
            # Rules not written name no date at all: they speak first (row 832).
            if self.rules_unwritten_tracker:
                return KeptReason.SEED_RULES_UNWRITTEN
            if self.filing_unknown:
                return KeptReason.SEED_FILING_UNKNOWN
            # A debt known on one folder speaks before a state unknown on another (row 873).
            return KeptReason.SEED_STATE_UNRECORDED if self.state_unrecorded else KeptReason.SEED_OWED
        if self.folders_unreachable:
            return KeptReason.DISK_UNREACHABLE
        if self.folders_refused and not self.folders_failed:
            return KeptReason.OUTSIDE_SANDBOX
        if self.folders_of_another and not self.folders_failed:
            return KeptReason.ANOTHER_MEDIUM
        return KeptReason.FAILED


class PreviewVerdict(StrEnum):
    """What a deletion asked now would do to one medium."""

    DELETES = "deletes"
    """Every folder of it would go, and its rows."""
    KEEPS = "keeps"
    """It would be kept, for a :class:`KeptReason`."""
    REFUSED = "refused"
    """The request naming it would be refused whole, with a refusal code."""


@dataclass(frozen=True)
class DeletionPreview:
    """What the deletion of one medium would do, read without deleting.

    Attributes:
        ref: The medium, as the request named it.
        verdict: Whether it would go, be kept, or have its request refused.
        reason: A :class:`KeptReason` value on ``keeps``, a refusal code (``media.not_found``,
            ``media.ambiguous``, ``library.obligations_unreadable``) on ``refused``, ``None`` on ``deletes``.
        folders: Its media folders on the disks, as a screen names them (``<category>/<media folder>``):
            what would go on ``deletes``, what stays on ``keeps``. Empty on ``refused``.
        folders_gone: Its media folders the index holds and the disk no longer lists: on ``deletes``
            with no folder, only its rows would be removed.
        owed_until: On ``seed_owed``, when the seeding is met, epoch seconds, ``None`` when unknown.
        tracker: On ``seed_rules_unwritten``, the tracker whose seeding rules are not written.
        folders_of_another: Its media folders whose NFO names another medium: they stay whatever the verdict.
        state: On ``deletes``, what the folders hold, file by file: a deletion that names it goes only while it is so.
    """

    ref: MediaRef
    verdict: PreviewVerdict
    reason: str | None
    folders: tuple[str, ...] = ()
    folders_gone: int = 0
    owed_until: int | None = None
    tracker: str | None = None
    folders_of_another: tuple[str, ...] = ()
    state: str | None = None


@dataclass(frozen=True)
class DeletionReport:
    """What a deletion request did.

    Attributes:
        deleted: The media deleted entirely (the contract's ``{deleted}``).
        media: Each medium's deletion, in request order.
    """

    deleted: int
    media: tuple[MediaDeletion, ...]


def remove_empty_parents(folder: Path, root: Path, *, gone: set[Path] | None = None) -> tuple[Path, ...]:
    """Remove the parents of a deleted folder that it left empty, up to *root*, never *root*.

    Only an empty directory is removed (``rmdir`` refuses any other), from the nearest
    parent up; the walk stops at the first one that is not empty or cannot be removed,
    and never climbs outside *root*.

    Args:
        folder: The folder just deleted.
        root: The library root holding it (the disk's mount point).
        gone: When given, a preview: nothing is removed, the folders it holds count as already
            deleted, and each parent that would go is added to it.

    Returns:
        The parents removed (that would be, in a preview), nearest first.
    """
    removed: list[Path] = []
    parent = folder.parent
    while parent != root and parent.is_relative_to(root):
        try:
            if gone is None:
                os.rmdir(parent)
            elif any(child not in gone for child in parent.iterdir()):
                break
        except OSError:
            break
        if gone is None:
            log.info("app.library.delete_parent_removed", path=str(parent))
        else:
            gone.add(parent)
        removed.append(parent)
        parent = parent.parent
    return tuple(removed)


def _wait_for_scan(
    plex: PlexClient,
    section: str,
    *,
    sleep: Callable[[float], None],
    clock: Callable[[], float],
) -> bool:
    """Wait, bounded, for a section's scan to end.

    Args:
        plex: The Plex client.
        section: The section's key.
        sleep: Pauses for a number of seconds.
        clock: Monotonic seconds.

    Returns:
        ``True`` when the section was read idle within :data:`PLEX_SCAN_WAIT_S`; ``False``
        when it still scanned at the cap, or its state could not be read.
    """
    deadline = clock() + PLEX_SCAN_WAIT_S
    sleep(PLEX_SCAN_GRACE_S)
    while True:
        refreshing = plex.section_refreshing(section)
        if refreshing is None:
            return False
        if not refreshing:
            return True
        if clock() + PLEX_SCAN_POLL_S > deadline:
            log.warning("app.library.delete_plex_scan_timeout", section=section)
            return False
        sleep(PLEX_SCAN_POLL_S)


def _location_of(section: PlexSection, folder: Path) -> Path:
    """The section location holding a folder: the deepest one that prefixes it.

    Args:
        section: The section indexing the folder.
        folder: A folder below one of its locations.

    Returns:
        That location.
    """
    target = str(folder)
    roots = [location.rstrip("/") for location in section.locations if location.rstrip("/")]
    held = [root for root in roots if target == root or target.startswith(f"{root}/")]
    return Path(max(held, key=len))


def _refresh_path(folder: Path, location: Path) -> Path:
    """The path Plex rescans for a deleted folder, read once every deletion is done.

    Args:
        folder: The deleted folder.
        location: The section location holding it.

    Returns:
        The nearest ancestor of *folder* still standing inside *location*, else
        *location* itself.
    """
    for ancestor in folder.parents:
        if not ancestor.is_relative_to(location):
            break
        if ancestor.is_dir():
            return ancestor
    return location


def _trash_kept(section: PlexSection, removed: Collection[Path], disk_unmounted: bool) -> TrashKept | None:
    """Why a section's trash must not be emptied now, if it must not.

    Args:
        section: The section.
        removed: The parent folders the request's deletions removed.
        disk_unmounted: Whether a disk the index knows is not mounted.

    Returns:
        The reason to keep the trash, or ``None`` to empty it.
    """
    if disk_unmounted:
        return TrashKept.DISK_UNMOUNTED
    for location in section.locations:
        path = Path(location.rstrip("/") or "/")
        if not path.is_dir() and path not in removed:
            return TrashKept.LOCATION_MISSING
    return None


def follow_up_plex(
    plex: PlexClient,
    deleted: Sequence[Path],
    *,
    removed: Collection[Path] = (),
    disk_unmounted: bool = False,
    clean_bundles: bool = True,
    own_sections_only: bool = False,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> dict[Path, PlexSteps]:
    """Tell Plex of deleted folders: per section, rescan, wait once, empty its trash; then clean the bundles once.

    Called once every deletion of the request is done: each folder's section is the one
    indexing the deleted folder itself, and its refresh path the nearest ancestor still
    standing inside that section's location (else the location). A section's trash is
    kept (:class:`TrashKept`) while one of its locations is missing, unless this request's
    own deletions removed it as an emptied parent, or while *disk_unmounted*.

    Args:
        plex: The Plex client.
        deleted: The folders the request deleted.
        removed: The parent folders the request's deletions removed (emptied by them).
        disk_unmounted: Whether a disk the index knows is not mounted.
        clean_bundles: Whether to clean the server's bundles; a sandbox does not, as the clean
            purges the whole server, prod's sections included.
        own_sections_only: Whether to keep the trash of a section with a location outside this
            sandbox's own marked roots; a sandbox does, as that section is prod's too on the
            shared server.
        sleep: Pauses for a number of seconds (tests inject a fake).
        clock: Monotonic seconds (tests inject a fake).

    Returns:
        Each deleted folder's section steps; a folder no section indexes has
        ``section=None`` and every step false.
    """
    sections: dict[str | None, PlexSection | None] = {}
    by_section: dict[str | None, list[Path]] = {}
    for folder in dict.fromkeys(deleted):
        section = plex.section_for(folder)
        key = section.key if section is not None else None
        sections[key] = section
        by_section.setdefault(key, []).append(folder)
    done: dict[str | None, tuple[bool, bool, bool, TrashKept | None]] = {}
    for section_key, folders in by_section.items():
        section = sections[section_key]
        if section is None or section_key is None:
            log.warning("app.library.delete_plex_no_section", paths=[str(p) for p in folders])
            done[None] = (False, False, False, None)
            continue
        paths = dict.fromkeys(_refresh_path(folder, _location_of(section, folder)) for folder in folders)
        refreshed = all([plex.refresh(path) for path in paths])
        scan_ended = _wait_for_scan(plex, section_key, sleep=sleep, clock=clock)
        kept = _trash_kept(section, removed, disk_unmounted)
        if own_sections_only and not all(under_own_root(Path(location)) for location in section.locations):
            kept = TrashKept.NOT_OWN_SECTION
        if kept is not None:
            log.warning("app.library.delete_plex_trash_kept", section=section_key, reason=kept.value)
        emptied = plex.empty_trash(section_key) if kept is None else False
        done[section_key] = (refreshed, scan_ended, emptied, kept)
    sectioned = any(key is not None for key in by_section)
    bundles_cleaned = plex.clean_bundles() if clean_bundles and sectioned else False
    steps: dict[Path, PlexSteps] = {}
    for section_key, folders in by_section.items():
        refreshed, scan_ended, trash_emptied, kept = done[section_key]
        section_steps = PlexSteps(
            section=section_key,
            refreshed=refreshed,
            scan_ended=scan_ended,
            trash_emptied=trash_emptied,
            bundles_cleaned=bundles_cleaned and section_key is not None,
            trash_kept=kept,
            bundles_skipped=not clean_bundles and section_key is not None,
        )
        for folder in folders:
            steps[folder] = section_steps
    return steps
