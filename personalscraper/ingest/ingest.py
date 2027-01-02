"""Main ingest orchestrator — run_ingest() entry point.

Coordinates the boot-wired torrent client, IngestTracker, and atomic file
transfers to move completed torrents from torrents/complete/ to staging area.
The lock is managed by the CLI caller, not by this module.
"""

from __future__ import annotations

import ctypes
import errno
import hashlib
import os
import shutil
import stat
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, cast

from personalscraper.api.torrent._base import list_whole, scoped, scoped_hashes, tags_to_take, triage_skip_reason
from personalscraper.api.torrent._errors import (
    TorrentAuthError,
    TorrentLockoutError,
    TorrentUnreachableError,
)
from personalscraper.brought_files import BroughtFiles, sort_out
from personalscraper.conf.models.config import Config
from personalscraper.conf.sandbox_guard import SandboxGuardError, assert_all_within_sandbox
from personalscraper.conf.staging import find_by_file_type, find_ingest_dir, folder_name, staging_path
from personalscraper.config import Settings
from personalscraper.core import disk_space
from personalscraper.core.delete_permit import ObligationState, SeedObligationChecker
from personalscraper.core.event_bus import EventBus, current_run_uid
from personalscraper.core.media_types import VIDEO_EXTENSIONS, FileType
from personalscraper.core.provenance_port import StagingProvenanceWriter
from personalscraper.core.source_absent import every_content_missing
from personalscraper.ingest.outcome import DeferralReason, IngestOutcome, OutcomeKind
from personalscraper.ingest.tracker import IngestTracker
from personalscraper.logger import get_logger
from personalscraper.models import StepReport
from personalscraper.pipeline_events import ItemProgressed
from personalscraper.reports.ingest import IngestDetails
from personalscraper.reports.reasons import StepReason, StepReasonCode, staging_relative

if TYPE_CHECKING:
    # Imported under TYPE_CHECKING to mirror AppContext and avoid a circular
    # import: the torrent client modules transitively reach back into config.
    from personalscraper.api.torrent._base import TorrentItem
    from personalscraper.api.torrent.qbittorrent import QBitClient
    from personalscraper.conf.models.api_config import ClientScope

log = get_logger("ingest")

STAGING_TMP_PREFIX = ".ingest_tmp_"
#: Prefix of the note a copy keeps beside its temporary place, for as long as that place may hold something of it. It is
#: what proves a leftover is a copy of this application's own: hidden, as the place is.
COPY_NOTE_PREFIX = ".ingest_copy_"
#: The tracker action of a move whose destination was verified but whose source could not be removed.
SOURCE_LEFT_ACTION = "moved_source_left"
#: The tracker action of a torrent whose files were in the staging already, under its name.
FOUND_ACTION = "found_in_staging"


def _is_orphan_tracker_entry(entry: dict[str, object], ingest_dir: Path | None = None) -> bool:
    """Return ``True`` when a tracker entry's recorded destination is gone.

    Used to detect *orphan tracker entries*: items recorded as ``"copied"`` in
    ``ingested_torrents.json`` whose ``dest_path`` no longer exists on disk —
    typically because a downstream step (sort/process/dispatch) silently
    failed and removed the staging copy without producing a final
    destination. The tracker keeps skipping the hash on every subsequent
    ingest and the operator never sees the item lost.

    The check is intentionally conservative: it relies on the explicit
    ``dest_path`` field stored at ingest time. Legacy entries written before
    ``dest_path`` was recorded return ``False`` (no opinion) so the probe
    never produces false positives on torrents whose destination was never
    captured. Filename-based heuristics are not used here because the
    canonical downstream folder name diverges from the torrent name in
    too many lawful ways (year suffix, translated title, season layout).

    The ``ingest_dir`` argument suppresses a pervasive false positive: when
    sort moves the freshly-ingested file out of the ingest staging dir
    (e.g. ``097-TEMP``) into a category dir (``002-TVSHOWS``), the tracker
    keeps the old path.  Recorded paths inside ``ingest_dir`` that no
    longer exist are therefore *expected* — sort completed successfully —
    rather than orphaned.  Without this carve-out the warning fires on
    every pipeline run after the first successful sort, drowning the
    legitimate "downstream silently failed" signal.

    Args:
        entry: A single tracker dict as returned by
            :meth:`personalscraper.ingest.tracker.IngestTracker.get_entry`.
        ingest_dir: Resolved ingest staging directory.  When provided,
            ``dest_path`` values inside it are treated as "naturally moved
            by sort" and not flagged.

    Returns:
        ``True`` when ``entry['dest_path']`` is set, the path does not
        exist on disk, and (when ``ingest_dir`` is provided) the path is
        not inside the ingest staging area.
    """
    raw_dest = entry.get("dest_path") if isinstance(entry, dict) else None
    if not isinstance(raw_dest, str) or not raw_dest:
        return False
    dest_path = Path(raw_dest)
    if dest_path.exists():
        return False
    if ingest_dir is not None:
        try:
            dest_path.resolve().relative_to(ingest_dir.resolve())
        except (OSError, ValueError):
            # Recorded path is outside the ingest staging dir — it's a
            # final-destination path whose disappearance is a real
            # orphan signal.
            return True
        # Recorded path was inside the ingest staging dir; sort
        # consumed it, no longer interesting.
        return False
    return True


def _tree_listing(path: Path) -> tuple[dict[str, int], list[str]]:
    """List the files of a file or directory tree with their sizes, and the entries that could not be read.

    Uses ``os.scandir`` recursively rather than ``Path.rglob('*')`` +
    ``Path.stat()``: scandir returns DirEntry objects whose ``stat()``
    method reads from the same syscall used to enumerate the directory,
    saving one ``stat()`` per file on filesystems where ``rglob`` would
    issue a separate one (notably NTFS-via-macFUSE on USB).

    An entry that cannot be listed or stat-ed is returned by its path and is not in the sizes: a tree
    with an unread entry is an estimate, never a measure. Broken symlinks are silently skipped
    (DirEntry.is_file() returns False for them when ``follow_symlinks=False``).

    Args:
        path: Directory or file path to list.

    Returns:
        ``(relative path to size of each file read, relative paths of the entries that could not be
        read)``. For a file, ``{".": its size}`` and no unread entry.
    """
    if path.is_file():
        return {".": path.stat().st_size}, []

    sizes: dict[str, int] = {}
    unread: list[str] = []
    pending: list[str] = [str(path)]
    while pending:
        current = pending.pop()
        try:
            it = os.scandir(current)
        except OSError as exc:
            log.warning("cannot_scan_dir", path=current, error=str(exc))
            unread.append(os.path.relpath(current, path))
            continue
        with it:
            for entry in it:
                try:
                    if entry.is_dir(follow_symlinks=False):
                        pending.append(entry.path)
                    elif entry.is_file(follow_symlinks=False):
                        sizes[os.path.relpath(entry.path, path)] = entry.stat(follow_symlinks=False).st_size
                except OSError:
                    log.warning("cannot_stat_file", path=entry.path)
                    unread.append(os.path.relpath(entry.path, path))
    return sizes, unread


class LinkKind(StrEnum):
    """What a symbolic link found in a download points at, as a refused transfer reports it (row 841).

    Attributes:
        ROOT: The download itself is the link.
        FILE: A link under it to a file.
        DIRECTORY: A link under it to a directory.
        DANGLING: A link under it to nothing that can be reached.
    """

    ROOT = "root"
    FILE = "file"
    DIRECTORY = "directory"
    DANGLING = "dangling"


def _first_link(path: Path) -> tuple[Path, LinkKind] | None:
    """Find a symbolic link in a download, judged without following any link (row 841).

    A move renames the whole tree as it is and a copy follows a link to a directory: either way a link
    would bring into staging, then the library, what may lie outside every root. The item itself or a
    link anywhere under it (a dangling one too) stops the transfer.

    Args:
        path: The download's file or directory.

    Returns:
        The first link met and its kind, else ``None``.

    Raises:
        OSError: A directory of the tree cannot be listed: what it holds cannot be judged, so the
            transfer fails with nothing touched.
    """
    if path.is_symlink():
        return path, LinkKind.ROOT
    if not path.is_dir():
        return None
    pending: list[str] = [str(path)]
    while pending:
        with os.scandir(pending.pop()) as it:
            for entry in it:
                if entry.is_symlink():
                    # Only the kind follows the link, to say what it points at; the walk never does.
                    if not os.path.exists(entry.path):
                        return Path(entry.path), LinkKind.DANGLING
                    return Path(entry.path), LinkKind.DIRECTORY if os.path.isdir(entry.path) else LinkKind.FILE
                if entry.is_dir(follow_symlinks=False):
                    pending.append(entry.path)
    return None


def _measure_dir(path: Path) -> tuple[int, int]:
    """Measure a file or directory tree in bytes, and count the entries that could not be read.

    Args:
        path: Directory or file path to measure.

    Returns:
        ``(total bytes of what was read, number of entries that could not be read)``. For a file,
        its size and ``0``.
    """
    sizes, unread = _tree_listing(path)
    return sum(sizes.values()), len(unread)


def _get_dir_size(path: Path) -> int:
    """Estimate the total size of a directory tree in bytes, for the free-space check.

    What cannot be read counts as nothing (see :func:`_tree_listing`): an estimate to size a transfer
    by, never a figure to verify one with (:func:`_tree_mismatch` refuses a tree with an unread entry).

    Args:
        path: Directory or file path to measure.

    Returns:
        Total size in bytes of what could be read.  For a file, returns its size directly.
    """
    return _measure_dir(path)[0]


def _tree_mismatch(source: Path, dest: Path, *, allow_extra: bool = False) -> str | None:
    """Compare two trees path by path, and name the first entry that does not match.

    Every relative path of the source must be in the destination with the same size, and the
    destination holds no path the source lacks. An entry that cannot be read on either side fails the
    comparison: an unread entry is never a number to compare. Contents are not read.

    Args:
        source: Original source path.
        dest: Transferred destination path.
        allow_extra: The destination may hold more than the source: the question is whether it
            covers the source, as when a source left half removed is checked before it is removed.

    Returns:
        ``None`` when the trees match, else the relative path of the first entry (in sorted order,
        an unread one first) that is unread, missing from the destination, of another size, or extra.
    """
    if not os.path.lexists(dest):
        return "."
    source_sizes, source_unread = _tree_listing(source)
    dest_sizes, dest_unread = _tree_listing(dest)
    unread = sorted({*source_unread, *dest_unread})
    if unread:
        log.error(
            "transfer_size_unknown",
            source=str(source),
            dest=str(dest),
            source_unread=source_unread,
            dest_unread=dest_unread,
        )
        return unread[0]
    for rel in sorted({*source_sizes, *dest_sizes}):
        if source_sizes.get(rel) != dest_sizes.get(rel) and not (allow_extra and rel not in source_sizes):
            return rel
    return None


def _verify_transfer(source: Path, dest: Path) -> bool:
    """Verify that dest holds exactly what source holds, path by path and size by size.

    Catches a short or missing file whatever the totals say, without reading file contents. A tree
    with one entry that could not be read never verifies (:func:`_tree_mismatch`).

    Args:
        source: Original source path.
        dest: Transferred destination path.

    Returns:
        True if every path matches and every entry of both trees was read.
    """
    return _tree_mismatch(source, dest) is None


def _sweep_ingest_orphans(
    ingest_dir: Path, *, dry_run: bool, recover_orphans: bool, config: Config | None = None
) -> int:
    """Sweep ``.ingest_tmp_*`` orphans via the single-owner crash-recovery sweep.

    Standalone ``personalscraper ingest`` (``recover_orphans=True``) owns its
    own crash-recovery sweep of the ingest dir. In a full pipeline run boot
    already swept it once (the :class:`~personalscraper.pipeline_steps.IngestStep`
    passes ``recover_orphans=False``), so this is a no-op — no double-execution.

    Args:
        ingest_dir: The ingest directory to sweep.
        dry_run: Whether the ingest step is a preview (sweep is SKIP-in-dry-run).
        recover_orphans: When False, boot already swept — do nothing.
        config: Loaded configuration, naming the sandbox's roots for the sweep's guard
            (required in a sandbox).

    Returns:
        Number of orphaned temp directories removed.
    """
    if not recover_orphans:
        return 0
    # Imported lazily to avoid a dispatch↔ingest import cycle at module load.
    from personalscraper.dispatch.crash_recovery import RootKind, SweepRoot, sweep_orphans

    return sweep_orphans([SweepRoot(ingest_dir, RootKind.INGEST_DIR)], dry_run=dry_run, config=config)


def _load_clonefile() -> Callable[[bytes, bytes, int], int] | None:
    """Return macOS ``clonefile(2)`` from libc, or ``None`` where it does not exist.

    Returns:
        The C function, typed, or ``None`` off macOS or when libc lacks it.
    """
    if sys.platform != "darwin":
        return None
    clonefile = getattr(ctypes.CDLL(None, use_errno=True), "clonefile", None)
    if clonefile is None:
        return None
    clonefile.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint32]
    clonefile.restype = ctypes.c_int
    return cast("Callable[[bytes, bytes, int], int]", clonefile)


_CLONEFILE = _load_clonefile()


class _StatFs(ctypes.Structure):
    """macOS ``struct statfs`` (64-bit inodes), read for its ``f_fstypename``."""

    _fields_ = [  # noqa: RUF012 — ctypes reads the class attribute
        ("f_bsize", ctypes.c_uint32),
        ("f_iosize", ctypes.c_int32),
        ("f_blocks", ctypes.c_uint64),
        ("f_bfree", ctypes.c_uint64),
        ("f_bavail", ctypes.c_uint64),
        ("f_files", ctypes.c_uint64),
        ("f_ffree", ctypes.c_uint64),
        ("f_fsid", ctypes.c_int32 * 2),
        ("f_owner", ctypes.c_uint32),
        ("f_type", ctypes.c_uint32),
        ("f_flags", ctypes.c_uint32),
        ("f_fssubtype", ctypes.c_uint32),
        ("f_fstypename", ctypes.c_char * 16),
        ("f_mntonname", ctypes.c_char * 1024),
        ("f_mntfromname", ctypes.c_char * 1024),
        ("f_flags_ext", ctypes.c_uint32),
        ("f_reserved", ctypes.c_uint32 * 7),
    ]


def _fs_type(path: Path) -> str | None:
    """Name the filesystem ``path`` is on (``apfs``, ``hfs``, ``msdos``…), read with macOS ``statfs(2)``.

    Args:
        path: An existing path on the volume.

    Returns:
        The filesystem's type name, or ``None`` off macOS or when ``statfs`` fails.
    """
    if sys.platform != "darwin":
        return None
    libc = ctypes.CDLL(None, use_errno=True)
    try:
        statfs = libc["statfs$INODE64"]  # Intel: the 64-bit-inode variant; on Apple silicon statfs is that variant
    except AttributeError:
        statfs = libc.statfs
    buf = _StatFs()
    if statfs(os.fsencode(path), ctypes.byref(buf)) != 0:
        return None
    name: bytes = buf.f_fstypename
    return name.decode(errors="replace")


def _clone_file(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
    """Clone one file copy-on-write (APFS): the clone shares the source's blocks.

    Args:
        src: File to clone.
        dst: Path of the clone, which must not exist.

    Raises:
        OSError: ``clonefile`` is unavailable, or it failed (another volume, a
            filesystem without clones, …).
    """
    if _CLONEFILE is None:
        raise OSError(errno.ENOTSUP, "clonefile unavailable", str(src))
    if _CLONEFILE(os.fsencode(src), os.fsencode(dst), 0) != 0:
        err = ctypes.get_errno()
        raise OSError(err, os.strerror(err), str(src))


def _clone_or_copy(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> str | os.PathLike[str]:
    """Clone a file, falling back to a real copy when the clone fails.

    The ``copy_function`` of ``shutil.copytree`` on the clone path.

    Args:
        src: File to clone or copy.
        dst: Destination path.

    Returns:
        The destination, as ``shutil.copy2`` does.
    """
    try:
        _clone_file(src, dst)
    except OSError as exc:
        log.warning("clone_fallback", src=str(src), dst=str(dst), reason=str(exc))
        return shutil.copy2(src, dst)
    return dst


def _clones_in_place(source: Path, dest_dir: Path) -> bool:
    """Tell whether a copy of ``source`` into ``dest_dir`` is a clone.

    A seeding torrent's payload copied to staging on the same APFS volume costs
    no free space when it is cloned: a 162 GB season pack copied for real would
    fill the SSD it shares with prod's downloads.

    Args:
        source: Content to copy.
        dest_dir: Directory the copy lands in.

    Returns:
        True when ``clonefile`` exists and both paths are on the same APFS volume.
    """
    if _CLONEFILE is None:
        return False
    try:
        same_volume = os.stat(source).st_dev == os.stat(dest_dir).st_dev
    except OSError:
        return False
    return same_volume and _fs_type(dest_dir) == "apfs"


def _check_disk_space(staging_dir: Path, required_bytes: int, min_free_gb: int) -> bool:
    """Check if staging disk has enough free space.

    Args:
        staging_dir: Path on the target filesystem.
        required_bytes: Space needed for the transfer (bytes).
        min_free_gb: Minimum free space threshold (GB).

    Returns:
        True if there is enough space.
    """
    free_after = disk_space.free_for_filing(staging_dir) - required_bytes
    return free_after >= min_free_gb * (1024**3)


def _remove_path(path: Path) -> None:
    """Remove a file, a link or a whole folder.

    Args:
        path: It.

    Raises:
        OSError: It cannot be removed.
    """
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink()


def _discard_tmp(tmp_dest: Path) -> None:
    """Remove a ``.ingest_tmp_`` copy this call made, best effort.

    Only ever called on the place this very call holds (:func:`_place_to_copy`).

    Args:
        tmp_dest: The temporary copy, whole or partial.
    """
    try:
        if os.path.lexists(tmp_dest):
            _remove_path(tmp_dest)
    except OSError as cleanup_err:
        log.warning("cleanup_failed_after_transfer", path=str(tmp_dest), error=str(cleanup_err))


@contextmanager
def _place_to_copy(dest: Path) -> Iterator[Path]:
    """Hold a free temporary place beside *dest*, what a copy cut short left there removed first.

    THE PROOF IS THE NOTE: it is written before anything is copied, at a place nothing was at, and names that place. A
    leftover it names is a copy whose process is gone (the note's lock is free), and the source it was made from is
    still whole, a source being removed only once its copy is in place. A leftover no note names is not known to be
    ours: it stays, said, and the copy takes another place.

    Args:
        dest: The final destination.

    Yields:
        The place, free.

    Raises:
        OSError: Another process copies to *dest* now, or the leftover or the note cannot be written.
    """
    from personalscraper.dispatch.copy_hold import _open_locked, _read, _write  # noqa: PLC0415 — the engine's own lock

    note = _copy_note(dest)
    fd = _open_locked(note, create=True)
    if fd is None:
        raise OSError(errno.EBUSY, "another copy to this place is under way", str(dest))
    place: Path | None = None
    try:
        ours = _read(fd).get("stage")
        first = f"{STAGING_TMP_PREFIX}{dest.name}"
        named = [first, *(f"{STAGING_TMP_PREFIX}{number}_{dest.name}" for number in range(2, 10))]
        if ours in named and os.path.lexists(dest.parent / ours):
            log.warning("ingest.cut_copy_restarted", path=str(dest.parent / ours))
            _remove_path(dest.parent / ours)
        free = [name for name in named if not os.path.lexists(dest.parent / name)]
        if not free:
            raise OSError(errno.EEXIST, "leftovers of unknown origin take every temporary place", str(dest))
        if free[0] != first:
            log.warning("ingest.unproven_leftover_kept", path=str(dest.parent / first))
        place = dest.parent / free[0]
        _write(fd, {"stage": place.name})
        yield place
    finally:
        try:
            # Kept while its place holds something: the next copy knows it for this one's.
            if place is not None and not os.path.lexists(place):
                note.unlink(missing_ok=True)
        except OSError as exc:
            log.warning("ingest.copy_note_left", path=str(note), error=str(exc))
        os.close(fd)


def _drop_cut_copy(dest: Path) -> None:
    """Remove what a copy to *dest* cut short left, on the same proof as the copy itself; best effort.

    Args:
        dest: The final destination.
    """
    if not os.path.lexists(_copy_note(dest)):
        return
    try:
        with _place_to_copy(dest):
            pass
    except OSError as exc:
        log.warning("ingest.cut_copy_kept", dest=str(dest), error=str(exc))


def _copy_note(dest: Path) -> Path:
    """Name the note a copy to *dest* keeps.

    Args:
        dest: The final destination.

    Returns:
        Its path, beside it.
    """
    return dest.parent / f"{COPY_NOTE_PREFIX}{hashlib.sha256(os.fsencode(dest.name)).hexdigest()[:24]}"


def copy_verified(source: Path, dest: Path, *, clone: bool, refused: list[Path] | None = None) -> bool:
    """Copy *source* to a temporary sibling of *dest*, verify it, and only then rename it to *dest*.

    *dest* never holds a partial copy: a copy that raises or that does not verify is removed from its
    temporary place, and *dest* is not touched. One whose process was killed is started again by the next
    (:func:`_place_to_copy`). The ingest and the staging tunnels' move both copy
    through here.

    Args:
        source: Source path.
        dest: Final destination; free, or an empty folder the caller created to claim it (the rename
            replaces it).
        clone: Clone each file on the same APFS volume (a copy that keeps the source); else a real copy.
        refused: When given, receives the source path that did not verify, on a refusal.

    Returns:
        True once *dest* holds the verified copy, False when it was refused (nothing at *dest*).

    Raises:
        OSError: The copy or the final rename failed; the temporary copy is removed first.
    """
    with _place_to_copy(dest) as tmp_dest:
        try:
            copy_file = _clone_or_copy if clone and _clones_in_place(source, tmp_dest.parent) else shutil.copy2
            # A clone takes no room; a real copy promises the room it is about to take.
            size = 0 if copy_file is _clone_or_copy else _get_dir_size(source)
            with disk_space.filing_promise(dest.parent, size, landing=(tmp_dest,)):
                if source.is_dir():
                    shutil.copytree(source, tmp_dest, copy_function=copy_file)
                else:
                    copy_file(source, tmp_dest)
            if not _verify_transfer(source, tmp_dest):
                mismatch = _tree_mismatch(source, tmp_dest)
                log.error("transfer_size_mismatch", source=str(source), tmp=str(tmp_dest), path=mismatch)
                if refused is not None:
                    refused.append(source if mismatch is None else source / mismatch)
                _discard_tmp(tmp_dest)
                return False
            # Atomic rename (same filesystem): the only moment dest comes to exist.
            os.rename(tmp_dest, dest)
        except OSError:
            _discard_tmp(tmp_dest)
            raise
    return True


def transfer_torrent(
    source: Path,
    dest: Path,
    copy: bool,
    dry_run: bool = False,
    sources_left: list[Path] | None = None,
    refused: list[Path] | None = None,
    links: list[tuple[Path, LinkKind]] | None = None,
) -> bool:
    """Transfer a torrent's content to staging via atomic copy or move.

    A destination only ever appears whole: it is renamed into place from a ``.ingest_tmp_`` sibling
    that was verified against the source, or the source itself is renamed there. A place already taken
    is refused, never replaced nor nested into.

    For copy (seeding torrents): copies to a .ingest_tmp_ directory first, verifies it path by path,
    then renames atomically. On the same APFS volume each file is cloned rather than copied, falling
    back to a real copy when the clone fails. For move (stopped torrents): renames the source, atomic
    on one filesystem; a rename that crosses volumes (``EXDEV``) copies, verifies, renames, and only
    then removes the source; any other refusal of the rename fails with nothing touched. A tree that
    holds a symbolic link (:func:`_first_link`) is refused before any copy or rename, with nothing touched.

    Args:
        source: Source path in torrents/complete/.
        dest: Destination path in staging area; must not exist.
        copy: True to copy (torrent is seeding), False to move.
        dry_run: If True, log the action without performing it.
        sources_left: When given, receives *source* if a move succeeded with its source still in place:
            the destination was verified whole but the source could not be removed.
        refused: When given, receives the path a refusal names: the destination already taken, or the
            source path the copy did not verify.
        links: When given, receives the symbolic link a transfer was refused for, with its kind.

    Returns:
        True if transfer succeeded (or dry_run), False on failure; on False the source is whole and
        nothing was left at *dest*.
    """
    action = "copy" if copy else "move"

    # os.rename replaces an empty folder or a file, shutil.move nests into a folder: neither is a move.
    if os.path.lexists(dest):
        log.error("transfer_dest_exists", source=str(source), dest=str(dest), action=action)
        if refused is not None:
            refused.append(dest)
        return False

    try:
        # Judged before any copy or rename: the rename moves links unchecked, the copy follows them.
        link = _first_link(source)
        if link is not None:
            log.error("transfer_symlink_refused", source=str(source), dest=str(dest), link=str(link[0]), kind=link[1])
            if links is not None:
                links.append(link)
            return False
        # A preview says what the run would do: judged like it up to here, and nothing is touched.
        if dry_run:
            log.info("transfer_dry_run", source=str(source), dest=str(dest), action=action)
            return True
        dest.parent.mkdir(parents=True, exist_ok=True)
        if copy:
            if not copy_verified(source, dest, clone=True, refused=refused):
                return False
        else:
            try:
                os.rename(source, dest)
            except OSError as exc:
                # Any refusal but a volume boundary touches nothing: no copy stands in for a rename.
                if exc.errno != errno.EXDEV:
                    raise
                # Another volume: copy, verify, rename in, and only then remove the source.
                if not copy_verified(source, dest, clone=False, refused=refused):
                    return False
                try:
                    shutil.rmtree(source) if source.is_dir() else source.unlink()
                except OSError as rm_err:
                    # dest is whole and verified, the source may be partial: dest is the copy to keep,
                    # and the caller, seeing the source still there, keeps the torrent and says so.
                    log.warning("transfer_source_left", source=str(source), dest=str(dest), error=str(rm_err))
                    if sources_left is not None:
                        sources_left.append(source)

            if not dest.exists():
                log.error("transfer_dest_missing", source=str(source), dest=str(dest))
                return False

        log.info("transfer_complete", source=str(source), dest=str(dest), action=action)
        return True

    except (OSError, PermissionError) as e:
        log.error("transfer_failed", source=str(source), dest=str(dest), error=str(e))
        return False


@dataclass
class IngestTally:
    """The ingest step's report and its typed-payload accumulators, filled per torrent.

    The batch keeps one tally across its loop; a tunnel's single ``ingest_one``
    gets a fresh one. Skip reasons that are NOT "already present"
    (ratio/seed-pure/insufficient-space) and the step-level torrent-client errors
    are intentionally not represented in the lists — ``IngestDetails`` has no
    field for them (honest under-representation, not a metric invented here).

    Attributes:
        report: The step report the counters and reasons go to.
        copied: Names of the torrents transferred.
        skipped_present: Names of the torrents skipped as already present.
        failed: ``(name, reason)`` of the torrents that failed or had no content.
        content_missing: How many torrents had no content on disk and no staging copy.
    """

    report: StepReport = field(default_factory=lambda: StepReport(name="ingest"))
    copied: list[str] = field(default_factory=list)
    skipped_present: list[str] = field(default_factory=list)
    failed: list[tuple[str, str]] = field(default_factory=list)
    content_missing: int = 0


@dataclass
class IngestContext:
    """What ``ingest_one`` needs around the torrent it ingests.

    Attributes:
        config: Loaded configuration.
        client: The boot-wired torrent client.
        tracker: The ingested-torrents tracker (file-locked writes, safe to share).
        event_bus: The bus the per-torrent ``ItemProgressed`` events go to.
        scope: The client scope the triage judges the torrent under.
        ingest_dir: Resolved ingest directory the content is transferred into.
        staging_dir: Resolved staging root, probed for an already-staged copy.
        dry_run: Preview: transfer, provenance and tracker writes are skipped.
        seed_checker: Optional seed-obligation checker for the copy-vs-move decision.
        provenance: Optional advisory provenance writer.
        tally: The report and accumulators the outcome is recorded in.
        min_ratio: The ratio floor the torrent is deferred under; ``None`` reads
            ``config.ingest.min_ratio``, the one floor every ingest defers under (row 826:
            a tracker's ``economy.min_ratio`` is its obligation floor only, so no caller
            passes it here).
        filed_at: Reads, by info-hash, the library folder a torrent's medium was filed in, ``None`` when
            no record says it was; ``None`` here when nothing can be asked. A source a move left behind
            is cleaned on that proof alone once its staged copy is gone (row 725).
    """

    config: Config
    client: QBitClient
    tracker: IngestTracker
    event_bus: EventBus
    scope: ClientScope | None
    ingest_dir: Path
    staging_dir: Path
    dry_run: bool = False
    seed_checker: SeedObligationChecker | None = None
    provenance: StagingProvenanceWriter | None = None
    tally: IngestTally = field(default_factory=IngestTally)
    min_ratio: float | None = None
    filed_at: Callable[[str], Path | None] | None = None


def _mark_taken(torrent: TorrentItem, ctx: IngestContext) -> None:
    """Tag a torrent the ingest takes with production's instance tags, where it was added by hand.

    Best-effort: a client that refuses the tag does not fail the ingest.

    Args:
        torrent: The torrent being taken.
        ctx: The ingest context; a dry run writes nothing.
    """
    if ctx.dry_run:
        return
    tags = tags_to_take(torrent, ctx.scope)
    if not tags:
        return
    try:
        ctx.client.add_tags(torrent.hash, tags)
    except Exception as exc:  # noqa: BLE001 — best-effort: the media is taken all the same
        log.warning("ingest.instance_tag_failed", hash=torrent.hash, error=str(exc))


def _remove_moved_torrent(torrent: TorrentItem, ctx: IngestContext) -> None:
    """Remove from the client a torrent whose files a move relocated.

    A MOVE relocated the payload out of the download dir: the torrent can no longer seed. Leaving it
    registered in the client turns it into a missingFiles/error torrent (a dangling "en erreur"
    entry, cf. the downloads panel). Files already moved, so ``delete_files=False``. Fail-soft: a
    client error never fails the ingest, it is a reason in the report.

    Args:
        torrent: The moved torrent.
        ctx: The ingest context (client and report).
    """
    try:
        ctx.client.delete(torrent.hash, delete_files=False)
        log.info("ingest.torrent_removed_after_move", hash=torrent.hash, name=torrent.name)
    except Exception as exc:  # noqa: BLE001 — client cleanup is best-effort
        log.warning("ingest.torrent_remove_failed", hash=torrent.hash, name=torrent.name, error=str(exc))
        ctx.tally.report.reasons.append(
            StepReason(
                StepReasonCode.INGEST_CLIENT_REMOVAL_FAILED,
                {"name": torrent.name, "errorClass": type(exc).__name__},
            )
        )


def _read_presence(path: Path) -> bool | None:
    """Read whether *path* is there, as a positive reading either way.

    ``os.path.lexists`` answers False on any ``lstat`` error: an unmounted volume or an unsearchable
    parent would read as a removed source. Here a path is gone only when ``lstat`` says it does not
    exist and its parent directory is read present.

    Args:
        path: The path to read.

    Returns:
        True when it is there, False when it is positively gone, None when it could not be read.
    """
    try:
        os.lstat(path)
    except FileNotFoundError:
        try:
            return False if stat.S_ISDIR(os.stat(path.parent).st_mode) else None
        except OSError:
            return None
    except OSError:
        return None
    return True


def _overlaps(first: Path, second: Path) -> bool:
    """Tell whether two paths are the same file, or one lies inside the other.

    A path read missing is no file of the other's, yet it can still be named inside the other (a torrent
    whose files are not written yet): the two are then compared as they are spelled, symlinks of the
    part that exists resolved. Any other failure to read is a doubt, and a doubt overlaps.

    Args:
        first: A path.
        second: Another path.

    Returns:
        True when they are the same file, one contains the other, or it could not be read.
    """
    try:
        if os.path.samefile(first, second):
            return True
    except FileNotFoundError:
        pass
    except OSError:
        return True
    first_real, second_real = Path(os.path.realpath(first)), Path(os.path.realpath(second))
    return first_real.is_relative_to(second_real) or second_real.is_relative_to(first_real)


def filed_reader(provenance: object | None) -> Callable[[str], Path | None] | None:
    """Build the read of where a torrent's medium was filed, from the journey record when it can answer.

    The record is the acquire store's ``staging_provenance``: its ``by_hash`` row names the dispatch
    path once the dispatch has filed the medium. A torrent no record follows (added by hand) has no
    row: nothing says its copy was filed, and its left source is kept.

    Args:
        provenance: The provenance store, or ``None``. Looked up on the class: a mock answers any
            attribute, a real store declares ``by_hash``.

    Returns:
        The read, or ``None`` when the record cannot be asked.
    """
    if provenance is None or not callable(getattr(type(provenance), "by_hash", None)):
        return None

    def filed_at(info_hash: str) -> Path | None:
        row = provenance.by_hash(info_hash)  # type: ignore[attr-defined]
        if row is None or not row.dispatch_path or row.dispatched_at is None:
            return None
        return Path(row.dispatch_path)

    return filed_at


#: How much of two files is read at a time when they are compared byte for byte.
_COMPARE_CHUNK = 1024 * 1024


def _same_content(first: Path, second: Path) -> bool:
    """Compare two files byte for byte, stopping at the first difference.

    Args:
        first: One file.
        second: The other.

    Returns:
        True when both were read to their end and every byte matched.

    Raises:
        OSError: A file could not be opened or read.
    """
    with first.open("rb") as one, second.open("rb") as other:
        while True:
            left, right = one.read(_COMPARE_CHUNK), other.read(_COMPARE_CHUNK)
            if left != right:
                return False
            if not left:
                return True


def _uncovered_by(source: Path, filed: Path, brought: BroughtFiles) -> str | None:
    """Name the first file left in *source* that the filed medium does not hold, byte for byte.

    The filing renames the files, so names prove nothing: a source file is covered when the filed
    medium holds a file of the same size and the same content. A file the clean left out of the medium
    on purpose needs no copy there; a source holding nothing else is not covered. Sizes are compared first, for every
    file, so that nothing is read when one file has no candidate. An entry that cannot be listed or
    read on either side covers nothing.

    Args:
        source: What the move left in the download root (a folder or a file).
        filed: The library folder the medium was filed in.
        brought: What releases brought beside their videos: the clean leaves these files out of what is filed.

    Returns:
        ``None`` when every file of the source is in the filed medium, else the relative path of the
        first one (in sorted order, an unread entry first) that is not.
    """
    try:
        source_sizes, source_unread = _tree_listing(source)
        filed_sizes, _filed_unread = _tree_listing(filed)
    except OSError as exc:
        log.warning("left_source_unread", source=str(source), filed=str(filed), error=str(exc))
        return "."
    if source_unread:
        return sorted(source_unread)[0]
    by_size: dict[int, list[str]] = {}
    for rel, size in filed_sizes.items():
        by_size.setdefault(size, []).append(rel)
    left_out: set[str] = set()
    if source.is_dir():
        try:
            left_out = {
                path.relative_to(source).as_posix() for path in sort_out(source, brought.held_by(source)).left_out
            }
        except Exception as exc:  # noqa: BLE001 — nothing is known to be left out: each file asks for its copy
            log.warning("left_source_unread", source=str(source), filed=str(filed), error=str(exc))
    wanted = sorted(rel for rel in source_sizes if rel not in left_out)
    if not wanted:
        return "."
    for rel in wanted:
        if source_sizes[rel] not in by_size:
            return rel
    for rel in wanted:
        left = source if rel == "." else source / rel
        try:
            held = any(
                _same_content(left, filed if candidate == "." else filed / candidate)
                for candidate in sorted(by_size[source_sizes[rel]])
            )
        except OSError as exc:
            log.warning("left_source_unread", source=str(left), filed=str(filed), error=str(exc))
            return rel
        if not held:
            return rel
    return None


def _held_by_a_torrent(torrent: TorrentItem, source: Path, ctx: IngestContext) -> str | None:
    """Say what in the client still holds the files a move left behind, if anything does.

    The torrent itself holds them when it seeds again or when what it owes is not positively nothing
    (the judgement the move was made on, read again). Another entry of the client holds them when its
    content path is the source, lies in it or contains it (a cross-seed of the same files), whoever's
    it is: the listing is the whole client's. A client that cannot be listed holds them: unknown keeps.

    Args:
        torrent: The torrent whose move left its source.
        source: The path left.
        ctx: The ingest context.

    Returns:
        Why the files are held, or ``None`` when no torrent of the client holds them.
    """
    try:
        if ctx.client.is_seeding(torrent):
            return "the torrent seeds again"
        state = ctx.seed_checker.obligation_state(torrent) if ctx.seed_checker is not None else ObligationState.UNKNOWN
        if state is not ObligationState.FREE:
            return f"its seed obligation is {state}"
        for other in list_whole(ctx.client):
            if other.hash.lower() == torrent.hash.lower():
                continue
            if _overlaps(source, ctx.client.get_content_path(other)):
                return f"torrent {other.hash} holds the same files"
    except Exception as exc:  # noqa: BLE001 — a client or a store that cannot answer keeps the files
        log.warning("left_source_holders_unread", source=str(source), error=str(exc))
        return "the client could not be read"
    return None


def _filed_copy_frees(torrent: TorrentItem, source: Path, ctx: IngestContext) -> bool:
    """Whether a source a move left behind may go: its copy is filed whole, and no torrent holds it (row 725).

    Once the sort has consumed the staged destination, the source was said left on every run until a
    hand removed it. It goes on two proofs, both read at the moment of the removal: the record of the
    torrent's journey names the library folder its medium was filed in, that folder is there and holds
    every file of the source byte for byte (:func:`_uncovered_by`); and no torrent of the client still
    holds the files (:func:`_held_by_a_torrent`). Anything unknown keeps the source.

    Args:
        torrent: The torrent whose move left its source.
        source: The path left, read present.
        ctx: The ingest context.

    Returns:
        True only when both proofs hold.
    """
    if ctx.filed_at is None:
        return False
    try:
        filed = ctx.filed_at(torrent.hash)
    except Exception as exc:  # noqa: BLE001 — a record that cannot be read proves nothing
        log.warning("left_source_filing_unread", hash=torrent.hash, error=str(exc))
        return False
    if filed is None or _read_presence(filed) is not True:
        return False
    try:
        overlapping = _overlaps(source, filed)
    except OSError as exc:
        log.warning("left_source_filing_unread", hash=torrent.hash, filed=str(filed), error=str(exc))
        return False
    if overlapping:
        # The torrent was relocated onto the filed medium: the tree covers itself, and is the only copy.
        log.warning("transfer_source_is_dest", source=str(source), dest=str(filed))
        return False
    held = _held_by_a_torrent(torrent, source, ctx)
    if held is not None:
        log.info("left_source_held", source=str(source), reason=held)
        return False
    uncovered = _uncovered_by(source, filed, BroughtFiles(ctx.config.app_db_path))
    if uncovered is not None:
        log.info("left_source_not_covered", source=str(source), filed=str(filed), first=uncovered)
        return False
    log.info("left_source_covered_by_filed_copy", source=str(source), filed=str(filed))
    return True


def _finish_left_source(torrent: TorrentItem, ctx: IngestContext, entry: dict[str, object]) -> None:
    """Retry, alone, the removal of a source a verified move left behind.

    The source goes only when the recorded destination is still in place and covers every file of what
    is left of it (:func:`_tree_mismatch` with ``allow_extra``), or, once the sort has consumed that
    destination, when the medium is filed whole and no torrent of the client holds the files
    (:func:`_filed_copy_frees`): otherwise nothing proves the source safe to remove. While the source stays, the
    torrent stays in the client and the left path is said again. Once it is gone the torrent is removed
    from the client and the entry becomes a plain ``moved``. Gone is a positive reading
    (:func:`_read_presence`), and a content path that is the destination, or holds it, or lies in it, is
    never removed against it.

    Args:
        torrent: The torrent whose entry says its source was left.
        ctx: The ingest context.
        entry: The torrent's tracker entry.
    """
    source = ctx.client.get_content_path(torrent)
    recorded = entry.get("dest_path")
    dest = Path(recorded) if isinstance(recorded, str) and recorded else None
    removable = (
        not ctx.dry_run
        and _read_presence(source) is True
        and dest is not None
        and _tree_mismatch(source, dest, allow_extra=True) is None
    )
    if removable and dest is not None and _overlaps(source, dest):
        # The torrent was relocated onto its own destination: the tree covers itself, and is the only copy.
        log.warning("transfer_source_is_dest", source=str(source), dest=str(dest))
        removable = False
    if not removable and not ctx.dry_run and _read_presence(source) is True:
        # The sort consumed the staged destination: the copy to prove is the one the dispatch filed (row 725).
        removable = _filed_copy_frees(torrent, source, ctx)
    if removable:
        try:
            # The path is read again from the shared client, which may have moved the files since: a purge is
            # judged against the sandbox's roots like the first move (a no-op in prod).
            assert_all_within_sandbox(ctx.config, source)
        except SandboxGuardError as exc:
            log.warning("transfer_source_left_outside_sandbox", source=str(source), error=str(exc))
            removable = False
    if removable:
        try:
            shutil.rmtree(source) if source.is_dir() else source.unlink()
        except OSError as exc:
            log.warning("transfer_source_left", source=str(source), dest=str(dest), error=str(exc))
    if _read_presence(source) is not False:
        ctx.tally.report.reasons.append(
            StepReason(StepReasonCode.INGEST_SOURCE_LEFT, {"name": torrent.name, "path": str(source)})
        )
        return
    if not ctx.dry_run:
        _remove_moved_torrent(torrent, ctx)
        ctx.tracker.mark_ingested(torrent.hash, torrent.name, "moved", dest_path=str(dest) if dest else None)


def _record_staged(torrent: TorrentItem, dest: Path, ctx: IngestContext) -> None:
    """Record which staged folder holds a torrent's files, whoever added it; advisory, it never fails the ingest.

    The scrape reads a follow's identity by that folder (#30), and the filing reads by it which seeding obligations
    it must point at the library.

    Args:
        torrent: The torrent.
        dest: Its folder in the staging.
        ctx: The ingest's context.
    """
    if ctx.provenance is None or ctx.dry_run:
        return
    try:
        ctx.provenance.set_ingest(
            torrent.hash,
            ingest_path=str(dest),
            ingested_at=int(time.time()),
            run_uid=current_run_uid(),  # F3: the ingesting run (None outside a run)
        )
    except Exception as exc:  # noqa: BLE001 — advisory: never fails ingest
        log.warning("ingest_provenance_write_failed", name=torrent.name, error=str(exc))


def landed_before(info_hash: str, torrent: TorrentItem | None, ctx: IngestContext) -> Path | None:
    """Find where a torrent already recorded as ingested landed, for a journey killed before it kept the place.

    TWO PROOFS, never the name alone. While the torrent's files are there, the staged ones match them path by path and
    size by size, the ingest's own judgement of a destination already present. Once a move took them, the tracker and
    the provenance, both written by torrent once its files had landed whole, name the same place.

    What the ingest does after its tracker's write is done again: the instance's tag, and the leaving of the client by
    a torrent whose files were moved away.

    Args:
        info_hash: The torrent.
        torrent: It, as the client lists it; ``None`` when it left the client, as a moved one does.
        ctx: The ingest's context.

    Returns:
        The staged folder or file, where the ingest had it; ``None`` when it is not proven.
    """
    entry = ctx.tracker.get_entry(info_hash) or {}
    recorded, action = entry.get("dest_path"), entry.get("action")
    if not isinstance(recorded, str) or not recorded or (torrent is None and action != "moved"):
        return None
    dest = Path(recorded)
    # What was found in the staging may have been in its category already; what is copied never is.
    placed = dest.parent == ctx.ingest_dir or (action == FOUND_ACTION and dest.is_relative_to(ctx.staging_dir))
    if not placed or _read_presence(dest) is not True:
        return None
    source = None if torrent is None else ctx.client.get_content_path(torrent)
    if source is not None and _read_presence(source) is not False:
        mismatch = _tree_mismatch(source, dest, allow_extra=action == SOURCE_LEFT_ACTION)
        if mismatch is not None:
            log.warning("ingest.landed_unproven", hash=info_hash, dest=str(dest), path=mismatch)
            return None
    elif _ingest_path_of(ctx.provenance, info_hash) != str(dest):
        log.warning("ingest.landed_unproven", hash=info_hash, dest=str(dest), path=None)
        return None
    log.info("ingest.landed_before", hash=info_hash, dest=str(dest))
    if torrent is not None:
        _mark_taken(torrent, ctx)
        if action == "moved" and source is not None and _read_presence(source) is False:
            _remove_moved_torrent(torrent, ctx)
    return dest


def _ingest_path_of(provenance: object | None, info_hash: str) -> str | None:
    """Read where the provenance says a torrent was ingested.

    Args:
        provenance: The provenance store, or ``None``; looked up on the class, as :func:`filed_reader` does.
        info_hash: The torrent.

    Returns:
        The place; ``None`` when it does not say.
    """
    if provenance is None or not callable(getattr(type(provenance), "ingest_path_of", None)):
        return None
    said = provenance.ingest_path_of(info_hash)  # type: ignore[attr-defined]
    return said if isinstance(said, str) else None


def _listed_videos(client: object, info_hash: str, source: Path) -> list[tuple[Path | None, bool]]:
    """Read the videos a client says it holds whole, and compare each one's size with the disk's.

    Args:
        client: The torrent client.
        info_hash: The torrent.
        source: Its content on the disk.

    Returns:
        Per video, where it is on the disk (``None``: not found) and whether it has the size the client gives it;
        none when the client gives no sizes, or refused them.

    Raises:
        TorrentClientError: The client could not be reached, or refused the session.
    """
    from personalscraper.api._contracts import ApiError  # noqa: PLC0415 — the engine loads lazily
    from personalscraper.api.torrent import TorrentClientError  # noqa: PLC0415 — idem
    from personalscraper.api.torrent._contracts import WholeFilesReader  # noqa: PLC0415 — idem

    if not isinstance(client, WholeFilesReader):
        return []
    try:
        listed = client.whole_files(info_hash)
    except TorrentClientError:
        raise
    except ApiError as exc:
        log.warning("ingest.file_sizes_unread", hash=info_hash, error=str(exc))
        return []
    videos: list[tuple[Path | None, bool]] = []
    for name, size in listed:
        if Path(name).suffix.lstrip(".").lower() not in VIDEO_EXTENSIONS:
            continue
        # Under the save path; under the content, for a torrent saved with no folder of its own; the content
        # itself, for a folder of one file.
        places = [source.parent / name, source / name, *([source] if source.name == Path(name).name else [])]
        found = {place: place.stat().st_size for place in places if place.is_file()}
        videos.append((next(iter(found), None), size in found.values()))
    return videos


def cut_video(client: object, info_hash: str, source: Path) -> Path | None:
    """Find a video whose size on the disk is not the one the client gives it, for a file it says whole.

    Only a client that gives the sizes, and a file found on the disk, say anything: all else is no doubt.

    Args:
        client: The torrent client.
        info_hash: The torrent.
        source: Its content on the disk.

    Returns:
        The first such video; ``None`` when there is none, or nothing says so.

    Raises:
        TorrentClientError: The client could not be reached, or refused the session.
    """
    return next((place for place, right in _listed_videos(client, info_hash, source) if place and not right), None)


def videos_proven_whole(client: object, info_hash: str, source: Path) -> bool:
    """Whether the client lists the videos of a torrent, and each is on the disk with the size it gives.

    The proof :func:`cut_video` does not need: where nothing says anything, nothing is proven.

    Args:
        client: The torrent client.
        info_hash: The torrent.
        source: Its content on the disk.

    Returns:
        Whether they are.

    Raises:
        TorrentClientError: The client could not be reached, or refused the session.
    """
    videos = _listed_videos(client, info_hash, source)
    return bool(videos) and all(right for _, right in videos)


def ingest_one(torrent: TorrentItem, ctx: IngestContext) -> IngestOutcome:
    """Ingest one completed torrent: the ingest step's kernel.

    Checks, in order: already ingested → ratio → triage skip → content
    resolution → already present → disk space, then copies or moves the content
    into the ingest directory and marks it in the tracker. Emits the torrent's
    ``ItemProgressed`` events and records its counters and reasons in
    ``ctx.tally`` exactly as the batch loop always did; ``run_ingest`` loops over
    it, a tunnel calls it on its own release.

    Args:
        torrent: The completed torrent.
        ctx: The client, tracker, paths and tally it runs in.

    Returns:
        What happened: transferred (with its destination), deferred (with its
        :class:`DeferralReason`), skipped (with its reason) or failed.
    """
    tally = ctx.tally
    report = tally.report
    tracker = ctx.tracker
    client = ctx.client
    config = ctx.config
    event_bus = ctx.event_bus
    name = torrent.name
    torrent_hash = torrent.hash

    event_bus.emit(ItemProgressed(step="ingest", item=name, status="started"))

    # Skip already ingested
    if tracker.is_ingested(torrent_hash):
        log.debug("already_ingested", name=name)
        report.skip_count += 1
        tally.skipped_present.append(name)
        # Orphan-tracker safety net: when a prior ingest
        # recorded a dest_path and that file/directory has
        # since vanished without a successor on disk, the
        # tracker is silently lying — a likely sign of a
        # mid-pipeline failure. Surface it so the operator
        # can remove the entry and re-ingest. Legacy
        # entries without dest_path are skipped (the helper
        # returns False on missing field).
        entry = tracker.get_entry(torrent_hash)
        if entry is not None and _is_orphan_tracker_entry(entry, ctx.ingest_dir):
            dest_str = str(entry.get("dest_path", ""))
            log.warning(
                "ingest.orphan_tracker_entry",
                hash=torrent_hash,
                name=name,
                dest_path=dest_str,
            )
            report.reasons.append(
                StepReason(
                    StepReasonCode.INGEST_ORPHAN_ENTRY,
                    {"name": name, "path": staging_relative(Path(dest_str), ctx.staging_dir)},
                )
            )
        if entry is not None and entry.get("action") == SOURCE_LEFT_ACTION:
            _finish_left_source(torrent, ctx, entry)
        event_bus.emit(
            ItemProgressed(step="ingest", item=name, status="skipped", details={"reason": "already_ingested"})
        )
        return IngestOutcome(OutcomeKind.SKIPPED, reason="already_ingested")

    # Skip the torrents the triage leaves alone — unscoped, those
    # tagged seed-pure (downloaded only for ratio seeding); under a
    # scope, the torrents that are not this instance's and its own
    # seed-only cross-seeds (``triage_skip_reason``). They must
    # never enter the media library. This check is unconditional
    # (no config gate). Check order: already-ingested → triage skip →
    # ratio → content resolution. The triage comes BEFORE the ratio
    # (rows 919, 988): a torrent the ingest will never take does not
    # wait on its ratio — kept for seeding and under ``ingest.min_ratio``
    # it was deferred on ``ratio_below_threshold`` at every pass, and
    # its request's closure, which reads the triage's answer, never fired.
    skip_reason = triage_skip_reason(torrent, ctx.scope)
    if skip_reason is not None:
        log.info(
            "ingest.seed_pure_skipped" if skip_reason == "seed_pure" else "ingest.triage_skipped",
            name=name,
            reason=skip_reason,
            tags=getattr(torrent, "tags", None) or [],
        )
        report.skip_count += 1
        event_bus.emit(
            ItemProgressed(
                step="ingest",
                item=name,
                status="skipped",
                details={"reason": skip_reason},
            )
        )
        return IngestOutcome(OutcomeKind.SKIPPED, reason=skip_reason)

    # Skip torrents that have not yet reached the minimum ratio threshold.
    # config.ingest.min_ratio == 0.0 (default) disables this guard so
    # existing deployments that don't configure a threshold are unaffected.
    torrent_ratio = getattr(torrent, "ratio", None)
    if torrent_ratio is None:
        # Attribute absent: warn so operators can diagnose silent skips
        # when min_ratio > 0.0 causes the torrent to fall through to the
        # guard below (0.0 < min_ratio → skip with no other diagnostic).
        log.warning(
            "ingest.torrent_ratio_missing",
            hash=torrent_hash,
            name=name,
        )
        torrent_ratio = 0.0
    min_ratio = ctx.min_ratio if ctx.min_ratio is not None else config.ingest.min_ratio
    if min_ratio > 0.0 and torrent_ratio < min_ratio:
        log.info(
            "ingest.ratio_below_threshold",
            name=name,
            ratio=torrent_ratio,
            min_ratio=min_ratio,
        )
        report.skip_count += 1
        event_bus.emit(
            ItemProgressed(
                step="ingest",
                item=name,
                status="skipped",
                details={"reason": "ratio_below_threshold"},
            )
        )
        return IngestOutcome(
            OutcomeKind.DEFERRED,
            reason=DeferralReason.RATIO_BELOW_THRESHOLD,
            details={"ratio": torrent_ratio, "min_ratio": min_ratio},
        )

    # Resolve content path — if missing, check if already in staging
    source = client.get_content_path(torrent)
    if not source.exists():
        # Check staging dirs for this content (already ingested pre-tracker).
        _movies_dir = folder_name(find_by_file_type(config, FileType.MOVIE))
        _tvshows_dir = folder_name(find_by_file_type(config, FileType.TVSHOW))
        staging_dirs = [
            ctx.staging_dir / _movies_dir,
            ctx.staging_dir / _tvshows_dir,
            ctx.ingest_dir,
        ]
        # Find the actual staging path so the orphan probe can
        # validate it on subsequent runs.
        staging_dest = next(
            (d / source.name for d in staging_dirs if (d / source.name).exists()),
            None,
        )
        if staging_dest is not None:
            log.info("already_in_staging", name=name)
            # Before the tracker says it done: killed after, the place is proven by this record.
            _record_staged(torrent, staging_dest, ctx)
            tracker.mark_ingested(
                torrent_hash,
                name,
                FOUND_ACTION,
                dest_path=str(staging_dest),
            )
            _mark_taken(torrent, ctx)
            report.skip_count += 1
            tally.skipped_present.append(name)
            event_bus.emit(
                ItemProgressed(
                    step="ingest",
                    item=name,
                    status="skipped",
                    details={"reason": "found_in_staging"},
                )
            )
            return IngestOutcome(OutcomeKind.SKIPPED, reason="found_in_staging", dest=staging_dest)
        else:
            log.warning("content_missing", name=name, path=str(source))
            tally.content_missing += 1
            report.skip_count += 1
            tally.failed.append((name, "content_missing"))
            report.reasons.append(StepReason(StepReasonCode.INGEST_CONTENT_MISSING, {"name": name}))
            event_bus.emit(
                ItemProgressed(
                    step="ingest",
                    item=name,
                    status="failed",
                    details={"error": "content_missing"},
                )
            )
            return IngestOutcome(
                OutcomeKind.DEFERRED, reason=DeferralReason.CONTENT_MISSING, details={"path": str(source)}
            )

    cut = cut_video(client, torrent_hash, source)
    if cut is not None:
        # Copied as it is, it would be filed and announced, and could replace a whole one in the library.
        log.error("ingest.video_size_differs", name=name, path=str(cut))
        report.error_count += 1
        tally.failed.append((name, "size_differs"))
        report.reasons.append(StepReason(StepReasonCode.INGEST_SIZE_DIFFERS, {"name": name, "file": cut.name}))
        event_bus.emit(ItemProgressed(step="ingest", item=name, status="failed", details={"error": "size_differs"}))
        return IngestOutcome(OutcomeKind.FAILED, reason="size_differs")

    # Destination in {ingest_dir}/ (sort picks up from here)
    dest = ctx.ingest_dir / source.name
    if os.path.lexists(dest):
        # A destination is already ingested only on a positive verification against the source, the one
        # the transfer uses. Anything else is a collision: nothing is overwritten, removed or marked.
        mismatch = _tree_mismatch(source, dest)
        if mismatch is not None:
            log.error("ingest.dest_collision", name=name, source=str(source), dest=str(dest), path=mismatch)
            report.error_count += 1
            tally.failed.append((name, "dest_collision"))
            report.reasons.append(
                StepReason(
                    StepReasonCode.INGEST_DEST_COLLISION,
                    {
                        "name": name,
                        "source": str(source),
                        "dest": staging_relative(dest, ctx.staging_dir),
                        "path": mismatch,
                    },
                )
            )
            event_bus.emit(
                ItemProgressed(step="ingest", item=name, status="failed", details={"error": "dest_collision"})
            )
            return IngestOutcome(OutcomeKind.FAILED, reason="dest_collision", dest=dest)
        log.info("already_exists", name=name, dest=str(dest))
        report.skip_count += 1
        tally.skipped_present.append(name)
        # Still mark as ingested to avoid re-checking
        BroughtFiles(config.app_db_path).note(dest)
        tracker.mark_ingested(torrent_hash, name, "skipped_exists", dest_path=str(dest))
        _record_staged(torrent, dest, ctx)
        _mark_taken(torrent, ctx)
        event_bus.emit(ItemProgressed(step="ingest", item=name, status="skipped", details={"reason": "already_exists"}))
        return IngestOutcome(OutcomeKind.SKIPPED, reason="already_exists", dest=dest)

    if not ctx.dry_run:
        _drop_cut_copy(dest)  # the room it takes is this copy's
    # Check disk space
    source_size = _get_dir_size(source)
    min_free = config.thresholds.min_free_space_staging_gb
    # A clone (or a move) on the same volume takes no free space; only the floor applies.
    required = 0 if _clones_in_place(source, ctx.ingest_dir) else source_size
    if not _check_disk_space(ctx.ingest_dir, required, min_free):
        log.warning("insufficient_space", name=name, size_mb=source_size // (1024 * 1024))
        report.skip_count += 1
        report.reasons.append(StepReason(StepReasonCode.INGEST_INSUFFICIENT_SPACE, {"name": name}))
        event_bus.emit(
            ItemProgressed(
                step="ingest",
                item=name,
                status="skipped",
                details={"reason": "insufficient_space"},
            )
        )
        details: dict[str, object] = {"size_bytes": source_size, "min_free_gb": min_free}
        if required != source_size:
            details["required_bytes"] = required  # a clone: the space lift charges this, not the size
        return IngestOutcome(OutcomeKind.DEFERRED, reason=DeferralReason.INSUFFICIENT_SPACE, details=details)

    # Copy-vs-move — fail-safe toward COPY (§7, HnR). A live
    # seeding torrent is copied (its payload keeps seeding). A
    # torrent that is NOT seeding right now (paused, stopped, a
    # transient client hiccup) is moved only when its files are
    # positively known to owe nothing (audit A1): an obligation still
    # owed, a running cross-seed of the same files, and an obligation
    # that is not known (no row, a store that cannot answer) all copy —
    # moving would destroy the download-dir payload and break a seed
    # the tracker may still expect (a hit-and-run).
    # No checker wired is the most unknown case of all (auditor, ruling A1): it copies too.
    state = ctx.seed_checker.obligation_state(torrent) if ctx.seed_checker is not None else ObligationState.UNKNOWN
    force_copy = getattr(config.ingest, "force_copy", False)
    seeding = client.is_seeding(torrent)
    is_copy = force_copy or seeding or state is not ObligationState.FREE
    # A copy made only because what is owed is unknown says so, in its own reason.
    copied_unknown = not (force_copy or seeding) and state is ObligationState.UNKNOWN
    if copied_unknown:
        log.info("ingest.copied_obligation_unknown", hash=torrent_hash, name=name)
    action = "copied" if is_copy else "moved"
    # A move purges the client's download root: judge both ends (a no-op in prod).
    assert_all_within_sandbox(config, source, dest)
    sources_left: list[Path] = []
    refused: list[Path] = []
    links: list[tuple[Path, LinkKind]] = []
    success = transfer_torrent(
        source, dest, copy=is_copy, dry_run=ctx.dry_run, sources_left=sources_left, refused=refused, links=links
    )

    if success:
        report.success_count += 1
        tally.copied.append(name)
        # A move whose destination was verified but whose source could not be removed: the files stay in
        # the download root, so the torrent stays in the client and the left path is said.
        source_left = bool(sources_left)
        if source_left:
            report.reasons.append(StepReason(StepReasonCode.INGEST_SOURCE_LEFT, {"name": name, "path": str(source)}))
        else:
            if copied_unknown:
                done = StepReasonCode.INGEST_COPIED_OBLIGATION_UNKNOWN
            else:
                done = StepReasonCode.INGEST_COPIED if is_copy else StepReasonCode.INGEST_MOVED
            report.reasons.append(StepReason(done, {"name": name}))
        _record_staged(torrent, dest, ctx)
        event_bus.emit(
            ItemProgressed(
                step="ingest",
                item=name,
                status="copied",
                details={"action": action, "dest": str(dest)},
            )
        )
        if not ctx.dry_run:
            # Before the tracker says it done: what the release brought is told from a person's files by this alone.
            BroughtFiles(config.app_db_path).note(dest)
            tracker.mark_ingested(
                torrent_hash, name, SOURCE_LEFT_ACTION if source_left else action, dest_path=str(dest)
            )
            _mark_taken(torrent, ctx)
            if not is_copy and not source_left:
                _remove_moved_torrent(torrent, ctx)
        return IngestOutcome(OutcomeKind.TRANSFERRED, dest=dest, action=action)
    else:
        report.error_count += 1
        tally.failed.append((name, "transfer_failed"))
        if links:
            report.reasons.append(
                StepReason(
                    StepReasonCode.INGEST_SYMLINK_REFUSED,
                    {"name": name, "path": str(links[0][0]), "kind": str(links[0][1])},
                )
            )
        elif refused:
            report.reasons.append(
                StepReason(StepReasonCode.INGEST_TRANSFER_REFUSED, {"name": name, "path": str(refused[0])})
            )
        else:
            report.reasons.append(StepReason(StepReasonCode.INGEST_TRANSFER_FAILED, {"name": name}))
        event_bus.emit(
            ItemProgressed(
                step="ingest",
                item=name,
                status="failed",
                details={"error": "transfer failed"},
            )
        )
        return IngestOutcome(OutcomeKind.FAILED, reason="transfer failed")


def run_ingest(
    settings: Settings,
    *,
    dry_run: bool = False,
    ingest_dir: Path | None = None,
    staging_dir: Path | None = None,
    config: Config,
    event_bus: EventBus,
    torrent_client: QBitClient | None = None,
    seed_checker: SeedObligationChecker | None = None,
    provenance: StagingProvenanceWriter | None = None,
    recover_orphans: bool = True,
) -> StepReport:
    """Run the ingest pipeline step.

    Lists completed torrents via the boot-wired torrent client and transfers
    new ones to the staging area. The lock is managed by the CLI caller.

    Args:
        settings: Pipeline configuration.
        dry_run: If True, preview actions without modifying the filesystem.
        ingest_dir: Absolute path to the ingest directory ({ingest_dir}/).
            When None, resolved from ``config`` via find_ingest_dir.
        staging_dir: Explicit staging area override. When None, resolved from
            ``config.paths.staging_dir``.
        config: Loaded Config instance (required) for staging dir name resolution.
        event_bus: Required in-process EventBus. Each per-torrent lifecycle
            transition emits an ``ItemProgressed`` event on the bus.
        torrent_client: Boot-wired torrent client read from
            ``AppContext.torrent_client`` (DESIGN D3). ``None`` when no torrent
            client is configured (DESIGN D9); in that case the step returns an
            error report instead of building one inline.
        seed_checker: Optional :class:`SeedObligationChecker` (the acquire
            ``DeleteAuthority`` injected at the composition root via the core
            port). Drives the fail-safe copy-vs-move decision (§7 HnR): a
            torrent that is not seeding is moved only when its files are known
            to owe nothing. ``None`` ⇒ nothing is known: every torrent is copied.
        provenance: Optional advisory provenance writer (the acquire store's
            ``staging_provenance`` sub-store, injected via the core port). Links
            each ingested torrent's hash → its staging folder for the #30
            deterministic scrape and for the filing, a torrent added by hand included.
            Best-effort; ``None`` ⇒ no provenance is recorded.
        recover_orphans: When True (standalone ingest), sweep ``.ingest_tmp_*``
            orphans before ingesting. The full-run
            :class:`~personalscraper.pipeline_steps.IngestStep` passes False
            because boot already swept once per run (PIPELINE-CORE-07).

    Returns:
        StepReport with success/skip/error counts and details.
    """
    # The report and the typed-payload accumulators (STEP_REPORT_CONTRACT:
    # IngestDetails), filled by ``ingest_one`` as each torrent is classified.
    tally = IngestTally()
    report = tally.report
    _copied = tally.copied
    _skipped_present = tally.skipped_present
    _failed = tally.failed

    # Resolve ingest_dir + staging_dir up-front so both the orphan-tracker
    # probe and the per-torrent transfer path use the same paths.
    resolved_ingest_dir: Path = ingest_dir if ingest_dir is not None else staging_path(config, find_ingest_dir(config))
    resolved_staging_dir: Path = staging_dir if staging_dir is not None else config.paths.staging_dir
    # Sandbox guard (a no-op in prod): nothing is created, swept or moved outside its roots.
    assert_all_within_sandbox(config, resolved_ingest_dir, resolved_staging_dir)
    resolved_ingest_dir.mkdir(parents=True, exist_ok=True)

    # Crash-recovery orphan sweep (single owner). Standalone ingest owns its
    # own sweep; inside a full pipeline run boot already swept
    # (``recover_orphans=False`` ⇒ no double-execution).
    _sweep_ingest_orphans(resolved_ingest_dir, dry_run=dry_run, recover_orphans=recover_orphans, config=config)

    # Torrent client is boot-wired into AppContext (DESIGN D3) and read here
    # rather than built inline. None when no torrent client is configured
    # (DESIGN D9) — surface a clear error instead of silently doing nothing.
    client = torrent_client
    if client is None and config.torrent.client_off():
        # Nobody asked a client to answer (none active, or the active one switched off): the
        # composition builds none on purpose. That is a state of the configuration, said as
        # one — an error here was counted by every run for as long as the client stayed off.
        log.info("ingest_torrent_client_off")
        report.reasons.append(StepReason(StepReasonCode.INGEST_CLIENT_OFF))
        return report
    if client is None:
        log.warning(
            "ingest_no_torrent_client",
            hint="Set torrent.active in torrent.json5 to enable torrent ingestion",
        )
        report.error_count = 1
        report.reasons.append(StepReason(StepReasonCode.INGEST_NO_TORRENT_CLIENT))
        return report

    try:
        try:
            scope = config.torrent.active_scope()
            torrents = scoped(client.get_completed(), scope)
            active_hashes = scoped_hashes(client, scope)
            log.info("torrents_found", completed=len(torrents), total=len(active_hashes))

            tracker = IngestTracker(config.paths.data_dir / "ingested_torrents.json")

            # Clean tracker of removed torrents
            tracker.cleanup(active_hashes)

            ctx = IngestContext(
                config=config,
                client=client,
                tracker=tracker,
                event_bus=event_bus,
                scope=scope,
                ingest_dir=resolved_ingest_dir,
                staging_dir=resolved_staging_dir,
                dry_run=dry_run,
                seed_checker=seed_checker,
                provenance=provenance,
                filed_at=filed_reader(provenance),
                tally=tally,
            )
            consecutive_errors = 0
            last_error_type = None
            for torrent in torrents:
                name = torrent.name

                try:
                    ingest_one(torrent, ctx)
                except Exception as torrent_err:
                    # Isolate per-torrent failures so other torrents still process.
                    # OSError/PermissionError from filesystem operations are the most
                    # common — a bad disk sector should not block the whole batch.
                    log.error(
                        "torrent_ingest_failed",
                        name=name,
                        error=str(torrent_err),
                        exc_info=True,
                    )
                    report.error_count += 1
                    _failed.append((name, f"{type(torrent_err).__name__}: {torrent_err}"))
                    report.reasons.append(
                        StepReason(
                            StepReasonCode.INGEST_ITEM_FAILED,
                            {"name": name, "errorClass": type(torrent_err).__name__},
                        )
                    )
                    event_bus.emit(
                        ItemProgressed(
                            step="ingest",
                            item=name,
                            status="failed",
                            details={"error": str(torrent_err)},
                        )
                    )

                    # Abort on 2 consecutive identical errors (systemic failure)
                    err_key = type(torrent_err).__name__
                    if err_key == last_error_type:
                        consecutive_errors += 1
                    else:
                        consecutive_errors = 1
                        last_error_type = err_key
                    if consecutive_errors >= 2:
                        log.error(
                            "systemic_failure_detected",
                            error_type=err_key,
                            count=consecutive_errors,
                        )
                        report.reasons.append(
                            StepReason(
                                StepReasonCode.INGEST_ABORTED, {"count": consecutive_errors, "errorClass": err_key}
                            )
                        )
                        break

            # Escalate if ALL completed torrents had missing content paths
            # — likely means the source volume is unmounted (the reswitch withholds on the same rule)
            content_missing_count = tally.content_missing
            if every_content_missing(content_missing_count, len(torrents)):
                log.error(
                    "all_content_missing",
                    count=content_missing_count,
                )
                report.error_count += 1
                report.reasons.append(
                    StepReason(StepReasonCode.INGEST_ALL_CONTENT_MISSING, {"count": content_missing_count})
                )
        finally:
            if hasattr(client, "logout"):
                try:
                    client.logout()
                except Exception:
                    pass

    except TorrentLockoutError as e:
        # Family-neutral: the torrent client's anti-ban lockout is active. The
        # client layer translated its provider-specific lockout exception here.
        log.exception("ingest_qbit_auth_lockout", error=str(e))
        report.error_count += 1
        report.reasons.append(StepReason(StepReasonCode.INGEST_CLIENT_LOCKED_OUT))
    except TorrentAuthError as e:
        # Family-neutral auth rejection. http_status distinguishes the operator
        # remedy: 403 = IP-banned by the client's Web-UI ban list, 401 = wrong
        # credentials. The client layer already baked the actionable guidance
        # into ``e.message`` (with the offending op); surface it verbatim.
        if e.http_status == 403:
            log.exception("ingest_qbit_forbidden", error=str(e))
        else:
            log.exception("ingest_qbit_login_failed", error=str(e))
        report.error_count += 1
        report.reasons.append(StepReason(StepReasonCode.INGEST_CLIENT_AUTH_REFUSED, {"status": e.http_status}))
    except TorrentUnreachableError as e:
        log.exception("ingest_qbit_unreachable", error=str(e))
        report.error_count += 1
        report.reasons.append(StepReason(StepReasonCode.INGEST_CLIENT_UNREACHABLE))
    # safety catch-all for tracker I/O and unexpected qbittorrentapi changes; preserves pipeline continuation on
    # unknown failures
    except Exception as e:
        # Safety catch-all for unexpected errors (e.g. tracker I/O, unexpected API changes)
        log.exception("ingest_unexpected_error", error=str(e), error_type=type(e).__name__)
        report.error_count += 1
        report.reasons.append(StepReason(StepReasonCode.INGEST_FAILED, {"errorClass": type(e).__name__}))

    # Typed details payload (STEP_REPORT_CONTRACT: IngestDetails), flattened to a
    # JSON-safe dict for envelope round-trip + standalone-CLI consistency.
    report.details_payload = asdict(
        IngestDetails(copied=_copied, skipped_already_present=_skipped_present, failed=_failed)
    )

    log.info(
        "ingest_complete",
        success=report.success_count,
        skipped=report.skip_count,
        errors=report.error_count,
        dry_run=dry_run,
    )
    return report
