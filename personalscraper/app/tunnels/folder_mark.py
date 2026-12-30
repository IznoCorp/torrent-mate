"""What proves a staged folder is the one a journey was working on, whatever its name is now.

A step renames its medium's folder and the records follow at once (:mod:`personalscraper.app.tunnels.renames`), yet the
process can be killed between the two. The journey then stands on a name that is gone, and nothing but the disk says
where the medium is.

THE PROOF IS THE DISK'S OWN: a rename keeps a folder's inode and its files'. Both are asked, because a freed inode is
given again on some file systems: another folder never holds the same file. No name, title or size alone is a proof.
A medium that is a lone file, as the ingest may leave one, is proven by its own inode, size and date.
"""

from __future__ import annotations

import stat
from collections.abc import Iterable, Iterator
from pathlib import Path

from personalscraper.app.tunnels.model import Tunnel
from personalscraper.logger import get_logger

__all__ = ["bears", "find_marked", "find_marked_in", "find_moved", "holds_marked", "interrupted_marks", "mark_of"]

log = get_logger(__name__)


def _files(folder: Path) -> Iterator[tuple[int, str]]:
    """Every regular file under a folder, by its weight and its identity on the disk; no link is followed.

    Args:
        folder: The folder.

    Yields:
        Its size, and its inode, size and date in one word.

    Raises:
        OSError: Part of the folder cannot be read.
    """
    for entry in [folder] if not folder.is_dir() else folder.rglob("*"):
        found = entry.lstat()
        if stat.S_ISREG(found.st_mode):
            yield found.st_size, f"{found.st_ino}:{found.st_size}:{found.st_mtime_ns}"


def mark_of(folder: Path) -> str | None:
    """Read what identifies a folder on the disk: its inode, and its heaviest file's.

    Args:
        folder: The folder.

    Returns:
        The mark; ``None`` for a folder that holds no file or cannot be read: nothing would prove it.
    """
    try:
        heaviest = max(_files(folder), default=None)
        return None if heaviest is None else f"{folder.lstat().st_ino}/{heaviest[1]}"
    except OSError as exc:
        log.warning("tunnel.folder_unmarked", folder=str(folder), error=str(exc))
        return None


def bears(folder: Path, mark: str) -> bool:
    """Say whether a folder is the one a mark was read from.

    Args:
        folder: The folder.
        mark: The mark.

    Returns:
        ``True`` when it has the same inode and holds the same file, or is it; ``False`` too when it cannot be read.
    """
    inode, _, file = mark.partition("/")
    try:
        found = folder.lstat()
        return (
            not stat.S_ISLNK(found.st_mode)
            and str(found.st_ino) == inode
            and any(identity == file for _, identity in _files(folder))
        )
    except OSError:
        return False


def find_marked(former: Path, marks: Iterable[str]) -> Path | None:
    """Find where the folder that bears one of the marks is: beside the name it had, or whole in a folder there.

    A rename keeps it where it was; a join puts it in the folder its medium already had
    (``scraper.rename_service._join``), which is its medium's from then on.

    Args:
        former: The folder's former path.
        marks: The marks.

    Returns:
        The folder, or the one it was joined to; ``None`` when none there is proved to be it.
    """
    wanted = tuple(marks)
    try:
        beside = sorted(former.parent.iterdir()) if wanted else []
    except OSError:
        return None
    found = next((folder for folder in beside if any(bears(folder, mark) for mark in wanted)), None)
    return found or next((folder for folder in beside if holds_marked(folder, wanted)), None)


def find_moved(categories: Iterable[Path], mark: str) -> Path | None:
    """Find a medium a sort moved, in its category's folder or one level inside a folder there.

    Args:
        categories: The categories' folders.
        mark: What proves the medium.

    Returns:
        The medium; ``None`` when none there is proven to be it.
    """
    for category in categories:
        try:
            there = sorted(one for one in category.iterdir() if not one.name.startswith("."))
        except OSError:
            continue
        for one in there:
            if (found := find_marked_in(one, mark)) is not None:
                return found
    return None


def find_marked_in(folder: Path, mark: str) -> Path | None:
    """Find a medium that is a folder, or lies directly in it.

    Args:
        folder: The folder.
        mark: What proves the medium.

    Returns:
        The medium; ``None`` when neither is proven to be it.
    """
    if bears(folder, mark):
        return folder
    if not holds_marked(folder, (mark,)):
        return None
    return next((inner for inner in folder.iterdir() if bears(inner, mark)), None)


def holds_marked(folder: Path, marks: tuple[str, ...]) -> bool:
    """Say whether a folder or a file directly in a folder bears one of the marks.

    Args:
        folder: The other folder.
        marks: The marks.

    Returns:
        Whether one does; ``False`` too when *folder* is a link or cannot be listed.
    """
    try:
        inside = [] if folder.is_symlink() or not folder.is_dir() else list(folder.iterdir())
    except OSError:
        return False
    return any(bears(one, mark) for one in inside for mark in marks)


def interrupted_marks(tunnels: Iterable[Tunnel]) -> list[str]:
    """The marks of the journeys still carrying a staged folder whose last step never said it ended.

    Args:
        tunnels: The journeys.

    Returns:
        The marks, none for journeys whose steps all ended.
    """
    return [one.folder_mark for one in tunnels if one.folder_mark is not None and one.carries_staged_folder]
