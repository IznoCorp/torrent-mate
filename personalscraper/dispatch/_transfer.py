"""Low-level transfer primitives for dispatch operations.

All functions are standalone (no Dispatcher dependency). Extracted from
``dispatcher.py`` during the module split so that ``_movie.py`` and
``_tv.py`` can call them directly.

Functions:
    force_rmtree: Remove a directory tree, handling macOS permission errors.
    remove_filed: Remove from the staging what a filing that leaves files there placed in the library.
    rsync: Execute rsync for cross-filesystem transfer.
    restore_merge_backup: Restore overwritten files from merge backup.
    verify_transfer: Verify file sizes match after transfer.
    has_ntfs_illegal_names: Check for NTFS-illegal characters in filenames.
    dir_size_gb: Calculate total size of a directory in GB.
"""

from __future__ import annotations

import errno
import os
import re
import shutil
import stat
import subprocess
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from pathlib import Path
from typing import Any

from personalscraper.core.media_types import VIDEO_EXTENSIONS
from personalscraper.dispatch.copy_hold import run_rsync
from personalscraper.dispatch.filing_progress import announce_copied, reading_copy, rsync_appends
from personalscraper.indexer._fs_capability import NTFS_MACFUSE, FilesystemCapability
from personalscraper.logger import get_logger
from personalscraper.text_utils import _NTFS_ILLEGAL
from personalscraper.verify.unplaced import is_unplaced

log = get_logger("dispatcher.transfer")


def _build_rsync_cmd(
    source: Path,
    dest: Path,
    capability: FilesystemCapability,
    *,
    delete: bool = False,
    resume: bool = False,
    leave: frozenset[Path] = frozenset(),
) -> list[str]:
    """Build the rsync argv from a :class:`FilesystemCapability`.

    Single source of truth of the flags. The capability provides the full rsync
    flag prefix; the ``"rsync"`` binary name and the source/dest paths are added
    here.

    Argv layout (matches the legacy ordering byte-for-byte for ``ntfs_macfuse``)::

        ["rsync", *capability.rsync_flags, (--delete?), (--append-verify?), f"{source}/", str(dest)]

    Args:
        source: Source directory.
        dest: Destination directory.
        capability: Filesystem capability for the destination volume.
        delete: When True, append ``--delete`` (used by :func:`rsync`).
        resume: When True, append ``--append-verify`` (used by :func:`rsync`): the destination
            already holds an interrupted copy of the source.
        leave: What is not copied, by path below the source: one anchored ``--exclude`` each.

    Returns:
        Complete rsync argv list (including the leading ``"rsync"`` binary name).
    """
    cmd = ["rsync", *capability.rsync_flags]
    if delete:
        cmd.append("--delete")
    if resume:
        cmd.append("--append-verify")
    cmd.extend(f"--exclude={_literal_pattern(path)}" for path in sorted(leave))
    cmd.extend([f"{source}/", str(dest)])
    return cmd


def _literal_pattern(path: Path) -> str:
    """Spell a path so that rsync excludes it alone.

    rsync reads a backslash as an escape only in a pattern that holds a wildcard.

    Args:
        path: The path below the source.

    Returns:
        The pattern, anchored at the source.
    """
    spelled = path.as_posix()
    if any(sign in spelled for sign in "*?["):
        spelled = re.sub(r"([\\*?\[])", r"\\\1", spelled)
    return f"/{spelled}"


#: The removers ``shutil.rmtree`` hands its error handler, each retried with the path alone. It also hands
#: ``os.lstat``, ``os.open``, ``os.path.islink``, ``os.scandir`` and ``os.close`` (Python 3.12): a failed
#: read or listing, which a retry with the path alone cannot redo (``os.open`` and ``os.close`` raise
#: ``TypeError``, ``os.lstat`` and ``os.path.islink`` answer without removing anything).
_REMOVERS = frozenset({os.unlink, os.rmdir, os.remove})


def force_rmtree(path: Path) -> None:
    """Remove a directory tree, handling macOS permission errors.

    Uses an onerror handler that adds owner rwx permissions to the entry and to its
    folder in the tree before retrying a failed removal (``os.unlink``, ``os.rmdir``), so a read-only
    folder it could list goes in one pass. Handles .actors and other macOS-protected dirs.
    A failed read or listing (a folder it cannot open) is never retried nor unlocked: what
    it holds stays, and is reported, at every pass alike. Raises OSError if the directory
    could not be fully removed; no other error leaves it.

    Args:
        path: Directory to remove.

    Raises:
        OSError: If files remain after all retry attempts, naming *path*.
    """
    errors: list[tuple[str, OSError]] = []

    def _on_error(func: Callable[..., Any], fpath: str, exc: Any) -> None:
        """Add owner rwx permissions and retry a removal; record any other failure as it came.

        Args:
            func: The function that raised the exception (os.unlink, os.open, etc.).
            fpath: Path of the file/dir that could not be removed.
            exc: Exception info -- tuple (type, value, tb) for onerror,
                or BaseException for onexc (Python 3.12+).
        """
        if func not in _REMOVERS:
            # A read or a listing failed: unlocking the folder would let a later pass remove what this one
            # could not see, and the retry cannot be made with the path alone (wave 3, row 782).
            errors.append((fpath, exc if isinstance(exc, OSError) else exc[1]))  # onexc: the error; onerror: a tuple
            return
        try:
            if os.fspath(fpath) != os.fspath(path):
                # A read-only folder of the tree refuses its entries' removal; the folder holding the tree is
                # never touched.
                os.chmod(os.path.dirname(fpath), stat.S_IRWXU)
            if not os.path.islink(fpath):
                # ``chmod`` follows a link: unlocking one would change the mode of its TARGET, a file
                # outside the tree. A link's own removal needs only its folder's permission.
                os.chmod(fpath, stat.S_IRWXU)
            func(fpath)
        except OSError as e:
            errors.append((fpath, e))

    # Python 3.12 uses onexc; earlier versions use onerror.
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_on_error)
    else:
        shutil.rmtree(path, onerror=_on_error)

    if errors and path.exists():
        for fpath, err in errors[:5]:
            log.warning("rmtree_partial_failure", path=fpath, error=str(err))
        raise OSError(f"force_rmtree incomplete for {path}: {len(errors)} file(s) could not be removed")


def list_tree_entries(root: Path) -> tuple[list[Path], int]:
    """List every entry of *root* that is not a folder, and count the folders that could not be read.

    A plain ``rglob`` skips the contents of a folder it cannot read without a word; a caller about to
    remove a tree it believes emptied needs to know.

    Args:
        root: The tree.

    Returns:
        ``(files and symlinks, folders that could not be listed)``; a symlink to a folder is an entry,
        never followed.
    """
    entries: list[Path] = []
    errors: list[OSError] = []
    for folder, dirs, files in os.walk(root, onerror=errors.append):
        base = Path(folder)
        entries.extend(base / name for name in files)
        entries.extend(base / name for name in dirs if (base / name).is_symlink())
    return entries, len(errors)


def remove_emptied_tree(root: Path) -> bool:
    """Remove *root*'s folders bottom-up with ``rmdir`` alone, so nothing they still hold is deleted.

    Args:
        root: A tree whose entries were all moved out.

    Returns:
        ``True`` once *root* is gone; ``False`` when a folder could not be read or still holds anything
        (the tree is then left, its contents intact).
    """
    errors: list[OSError] = []
    for folder, dirs, _files in os.walk(root, topdown=False, onerror=errors.append):
        for name in dirs:
            try:
                (Path(folder) / name).rmdir()
            except OSError as e:
                errors.append(e)
    if errors:
        return False
    try:
        root.rmdir()
    except OSError:
        return False
    return True


#: Set by :func:`linking`: the transfers of the block link files in place of copying them, and whether a
#: transfer that cannot is copied.
_LINK: ContextVar[bool | None] = ContextVar("transfer_link", default=None)


@contextmanager
def linking(allow_copy: bool) -> Iterator[None]:
    """File the block's transfers by hard link: on one volume no byte is read or written.

    The stage then holds the source's very files, and everything a filing does with a copy (measure it, rename it
    into place, drop it on a failure, remove the source) is unchanged.

    Args:
        allow_copy: Copy what cannot be linked; else such a transfer fails, and nothing moves.

    Yields:
        Once, the mode in place.
    """
    token = _LINK.set(allow_copy)
    try:
        yield
    finally:
        _LINK.reset(token)


def _link_tree(source: Path, dest: Path, leave: frozenset[Path]) -> bool:
    """Give every file of *source* a second name under *dest*.

    Args:
        source: The folder.
        dest: The stage.
        leave: What is not linked, by path below *source*.

    Returns:
        Whether all are linked. On a failure every name it made is taken back, so that nothing under *dest* is
        the source's own file when rsync writes there.
    """

    def refuse(error: OSError) -> None:
        raise error

    made: list[Path] = []
    try:
        for where, folders, names in os.walk(source, onerror=refuse):
            below = Path(where).relative_to(source)
            (dest / below).mkdir(parents=True, exist_ok=True)
            links = [name for name in folders if (Path(where) / name).is_symlink()]
            for name in [*names, *links]:
                entry, target = Path(where) / name, dest / below / name
                if leave and is_unplaced(below / name, leave):
                    continue
                if os.path.lexists(target):
                    if os.path.samestat(os.lstat(entry), os.lstat(target)):
                        continue
                    target.unlink()
                if entry.is_symlink():
                    os.symlink(os.readlink(entry), target)
                else:
                    os.link(entry, target)
                made.append(target)
    except OSError as e:
        log.warning("transfer_link_failed", source=source.name, dest=str(dest), error=str(e))
        for target in made:
            with suppress(OSError):
                target.unlink()
        return False
    return True


def rsync(
    source: Path,
    dest: Path,
    delete: bool = False,
    capability: FilesystemCapability = NTFS_MACFUSE,
    resume: bool = False,
    leave: frozenset[Path] = frozenset(),
) -> bool:
    """Execute rsync for cross-filesystem transfer.

    The rsync flag prefix is provided by *capability*.  For the default
    ``NTFS_MACFUSE`` capability the flags are byte-identical to the legacy
    hardcoded list (``-a --no-perms --no-owner --no-group --no-times
    --omit-dir-times --inplace --partial --exclude=.DS_Store --exclude=._*``).
    The rationale for each NTFS flag is documented on
    :data:`personalscraper.indexer._fs_capability.NTFS_MACFUSE` and in
    ``audit/13-ntfs-cache-pressure.md``; ``--checksum`` is intentionally
    omitted (the size+mtime heuristic is correct for an immutable library).

    Args:
        source: Source path (trailing / added for contents).
        dest: Destination path.
        delete: If True, delete extraneous files in dest.
        capability: Filesystem capability for the destination volume.
            Defaults to ``NTFS_MACFUSE`` (byte-identical to the legacy
            hardcoded flags) so every existing caller that does not pass a
            capability is unaffected.
        resume: True when *dest* holds an interrupted copy of *source*. The NTFS flags carry
            ``--no-times``, so rsync's size-and-mtime check never matches and would send every
            file again whole; ``--append-verify`` skips a file whose size already matches and
            appends only the missing end of a shorter one, after checking the bytes it keeps
            (a mismatch sends the file whole). It says nothing of a file of the right size that comes
            from elsewhere, nor of a longer one: *dest* holds only what
            :meth:`~personalscraper.dispatch.copy_hold.CopyHold.keep_what_is_of` left there.
        leave: What is not copied, by path below *source*.

    Returns:
        True if rsync succeeded (returncode 0).
    """
    allow_copy = _LINK.get()
    if allow_copy is not None:
        if _link_tree(source, dest, leave):
            announce_copied()
            return True
        if not allow_copy:
            return False
    if resume and not rsync_appends():
        # macOS's own rsync refuses the option, and no attempt after a cut would ever pass: it starts over.
        log.warning("rsync_cannot_resume", dest=str(dest))
        force_rmtree(dest)
        resume = False
    cmd = _build_rsync_cmd(source, dest, capability, delete=delete, resume=resume, leave=leave)

    log.info("rsync_start", source=source.name, dest=str(dest))
    try:
        # Read while it runs, when someone follows the filing; the command is *cmd*, untouched, otherwise.
        with reading_copy(cmd, source, dest, resume=resume, leave=leave) as (followed, stdout):
            proc = run_rsync(followed, stdout=stdout, timeout=3600)
        if proc.returncode != 0:
            log.error("rsync_failed", returncode=proc.returncode, stderr=proc.stderr)
            return False
        announce_copied()
        return True
    except subprocess.TimeoutExpired:
        log.error("rsync_timeout", source=source.name)
        return False


def restore_merge_backup(dest: Path, backup_dir: Path) -> int:
    """Restore overwritten files from merge backup.

    Renames the files of backup_dir back to their original locations
    within dest, on the same volume: each is whole at one place or the
    other whatever cuts it. Then removes the emptied backup directory. Continues restoring
    remaining files even if one file fails. A backup holding a folder
    that cannot be listed, or anything left, is kept (row 645).

    Args:
        dest: Destination directory to restore into.
        backup_dir: Backup directory with original files.

    Returns:
        Number of files restored (0 if backup_dir doesn't exist).
    """
    if not backup_dir.exists():
        return 0

    restored = 0
    backup_files, failed = list_tree_entries(backup_dir)
    for backup_file in backup_files:
        rel = backup_file.relative_to(backup_dir)
        original = dest / rel
        try:
            original.parent.mkdir(parents=True, exist_ok=True)
            os.replace(backup_file, original)
            restored += 1
            log.info("backup_file_restored", rel=str(rel))
        except OSError as e:
            failed += 1
            log.error("backup_file_restore_failed", rel=str(rel), error=str(e))

    if failed:
        log.error("merge_backup_restore_partial", restored=restored, failed=failed)
    elif not remove_emptied_tree(backup_dir):
        # Never a forced removal: what the listing could not see may be the only copy of an episode.
        log.warning("backup_dir_cleanup_failed", path=str(backup_dir))

    return restored


#: The errnos of a source entry that is a dangling or looping symlink, the only stat failures
#: :func:`verify_transfer` skips (the ones ``Path.is_file()`` itself ignores on Python 3.12).
_BROKEN_LINK_ERRNOS = frozenset({errno.ENOENT, errno.ENOTDIR, errno.ELOOP})


def verify_transfer(source: Path, dest: Path, leave: frozenset[Path] = frozenset()) -> bool:
    """Verify file sizes match after transfer.

    Args:
        source: Source directory.
        dest: Destination directory.
        leave: What was not copied, by path below *source*, and is not looked for.

    Returns:
        True if all file sizes match.
    """
    for src_file in source.rglob("*"):
        if leave and is_unplaced(src_file.relative_to(source), leave):
            continue
        try:
            # stat, not is_file(): Python 3.14+ is_file() answers False on every OSError.
            if not stat.S_ISREG(src_file.stat().st_mode):
                continue
        except OSError as exc:
            if exc.errno in _BROKEN_LINK_ERRNOS:
                continue  # A broken or looping symlink: no file behind it to compare
            # An entry nobody could read (EACCES, EIO) is not verified: the caller deletes the source on True.
            log.warning("verify_stat_failed", rel=str(src_file.relative_to(source)), error=str(exc))
            return False
        rel = src_file.relative_to(source)
        dst_file = dest / rel
        if not dst_file.exists():
            log.warning("verify_missing_file", rel=str(rel))
            return False
        try:
            if src_file.stat().st_size != dst_file.stat().st_size:
                log.warning("verify_size_mismatch", rel=str(rel))
                return False
        except OSError as exc:
            # A size nobody could read is not a verified transfer: the caller deletes the source on True.
            log.warning("verify_stat_failed", rel=str(rel), error=str(exc))
            return False
    return True


def remove_filed(source: Path, dest: Path, leave: frozenset[Path]) -> None:
    """Remove from a staged show what its filing put in the library, and nothing else.

    Called once the copy is verified, for a filing that leaves files in the staging: the show's folder stays, so it
    is emptied file by file. A file goes only when *dest* holds one of its size at its place, asked again here: one
    that came since is in no other place, and stays, said. The files at the show's root that are no video (its NFO,
    its images) stay too: they say whose the folder left is. No error is raised, the medium being filed.

    Args:
        source: The staged show.
        dest: Its folder in the library.
        leave: What the filing left, by path below *source*.
    """
    entries, unread = list_tree_entries(source)
    if unread:
        log.warning("staged_folders_unread_kept", path=str(source), folders=unread)
    for entry in sorted(entries):
        below = entry.relative_to(source)
        names_the_show = len(below.parts) == 1 and entry.suffix.lstrip(".").lower() not in VIDEO_EXTENSIONS
        if names_the_show or is_unplaced(below, leave):
            continue
        try:
            copy = dest / below
            if not copy.is_file() or copy.stat().st_size != entry.stat().st_size:
                log.warning("staged_file_not_filed_kept", path=str(entry))
                continue
            entry.unlink()
        except OSError as e:
            log.warning("staged_file_kept", path=str(entry), error=str(e))
    for folder, _dirs, _files in os.walk(source, topdown=False):
        if Path(folder) != source and not is_unplaced(Path(folder).relative_to(source), leave):
            with suppress(OSError):  # it still holds something
                os.rmdir(folder)


def has_ntfs_illegal_names(
    directory: Path,
    pattern: re.Pattern[str] | None = _NTFS_ILLEGAL,
) -> bool:
    r"""Check if any file in directory has filesystem-illegal characters.

    Scans recursively for filenames matching *pattern*.  Used as a pre-check
    before rsync to filesystems with naming restrictions.

    Args:
        directory: Directory to scan.
        pattern: Compiled regex for illegal characters.  Defaults to the NTFS
            illegal-character set (``<>:"/\|?*``) so every existing caller is
            unaffected.  Pass ``None`` to skip the check entirely (POSIX
            filesystems with no naming restrictions, e.g. APFS/HFS+).

    Returns:
        True if any file has illegal characters (always False when *pattern*
        is ``None``).
    """
    if pattern is None:
        return False
    illegal = [f for f in directory.rglob("*") if f.is_file() and pattern.search(f.name)]
    for f in illegal:
        log.warning("ntfs_illegal_filename", path=str(f))
    return len(illegal) > 0


def dir_size_gb(directory: Path, leave: frozenset[Path] = frozenset()) -> float:
    """Calculate total size of a directory in GB.

    Args:
        directory: Directory to measure.
        leave: What is not counted, by path below it.

    Returns:
        Size in GB.
    """
    total = 0
    for f in directory.rglob("*"):
        try:
            if f.is_file() and not is_unplaced(f.relative_to(directory), leave):
                total += f.stat().st_size
        except OSError:
            pass  # Broken symlinks, NTFS metadata permission errors
    return total / (1024**3)
