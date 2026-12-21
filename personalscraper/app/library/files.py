"""What a medium's media folders hold on disk: the files a deletion of it would remove.

A deletion takes the whole media folder (``deleting.py``), so the honest figures of its
confirmation are the folder's own: the videos by name and size, and every other file it
holds (metadata, artwork, subtitles, trailers, hidden files) counted and summed. The index
knows the videos only, so this reads the disk.

Nothing here changes a file, and a folder that cannot be read whole is reported
unread: it is never counted as empty.
"""

from __future__ import annotations

import os
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from personalscraper.app.library.copies import is_video

__all__ = ["MediumFiles", "VideoFile", "measure_folders"]


@dataclass(frozen=True)
class VideoFile:
    """One video of a medium.

    Attributes:
        name: The file's own name, NFC, with no folder.
        size_bytes: Its size on disk.
    """

    name: str
    size_bytes: int


@dataclass(frozen=True)
class MediumFiles:
    """The files of one medium's media folders.

    Attributes:
        videos: Its videos (an episode each for a show), sorted by name.
        side_files: How many other files its folders hold.
        side_bytes: Their size together.
        unread: How many of its media folders could not be measured (a disk that is not
            mounted, a folder that does not resolve inside its disk, an unreadable
            directory): the figures above leave them out.
    """

    videos: tuple[VideoFile, ...]
    side_files: int
    side_bytes: int
    unread: int


def _read_folder(directory: Path) -> tuple[list[VideoFile], int, int] | None:
    """Measure one media folder, every level of it.

    Args:
        directory: The media folder, resolved.

    Returns:
        ``(videos, side files, side bytes)``, or ``None`` when a directory below it cannot be
        listed or a file cannot be stat'ed. A symlink counts as the link itself: a deletion
        removes the link and never what it points to.
    """

    def failed(error: OSError) -> None:
        raise error

    videos: list[VideoFile] = []
    side_files = side_bytes = 0
    try:
        for current, folders, names in os.walk(directory, onerror=failed):
            base = Path(current)
            # A symlink to a directory is listed with the directories and never walked: it is a
            # file of the folder as far as a deletion goes, which removes the link itself.
            links = [name for name in folders if (base / name).is_symlink()]
            for name in (*names, *links):
                path = base / name
                size = path.lstat().st_size
                if is_video(path.relative_to(directory).as_posix()):
                    videos.append(VideoFile(unicodedata.normalize("NFC", name), size))
                else:
                    side_files += 1
                    side_bytes += size
    except OSError:
        return None
    return videos, side_files, side_bytes


def measure_folders(folders: Iterable[Path], *, unresolved: int = 0) -> MediumFiles:
    """Measure a medium's media folders together.

    Args:
        folders: The folders, each resolved inside its disk and distinct (one directory once).
        unresolved: How many more folders the caller could not reach (counted unread).

    Returns:
        Their files together, the videos sorted by name.
    """
    videos: list[VideoFile] = []
    side_files = side_bytes = 0
    unread = unresolved
    for folder in folders:
        measured = _read_folder(folder)
        if measured is None:
            unread += 1
            continue
        videos.extend(measured[0])
        side_files += measured[1]
        side_bytes += measured[2]
    return MediumFiles(
        videos=tuple(sorted(videos, key=lambda video: video.name)),
        side_files=side_files,
        side_bytes=side_bytes,
        unread=unread,
    )
