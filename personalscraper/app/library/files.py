"""What a medium's media folders hold on disk: the files a deletion of it would remove.

A deletion takes the whole media folder (``deleting.py``), so the honest figures of its
confirmation are the folder's own: the videos by name and size, the trailers, and every other
file it holds (metadata, artwork, subtitles, hidden files), each group counted and summed: a
trailer can weigh more than its film, so it is never one of the « other files ». The index knows
the videos only, so this reads the disk.

Nothing here changes a file, and a folder that cannot be read whole is reported
unread: it is never counted as empty.
"""

from __future__ import annotations

import os
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from personalscraper.app.library.copies import SubtitleTrack, VideoTracks, is_video
from personalscraper.core.media_types import (
    TRAILER_EXTENSIONS,
    TV_TRAILER_SUBFOLDER,
    VIDEO_EXTENSIONS,
    is_trailer_filename,
)

__all__ = ["MediumFiles", "VideoFile", "measure_folders"]


@dataclass(frozen=True)
class VideoFile:
    """One video of a medium.

    Attributes:
        name: The file's own name, NFC, with no folder.
        size_bytes: Its size on disk.
        tracks: Its quality, its audio and its subtitles; ``None`` while no pass has read it.
    """

    name: str
    size_bytes: int
    tracks: VideoTracks | None = None


@dataclass(frozen=True)
class MediumFiles:
    """The files of one medium's media folders.

    Attributes:
        videos: Its videos (an episode each for a show), sorted by name.
        trailer_files: How many trailers its folders hold.
        trailer_bytes: Their size together.
        side_files: How many other files its folders hold.
        side_bytes: Their size together.
        unread: How many of its media folders could not be measured (a disk that is not
            mounted, a folder that does not resolve inside its disk, an unreadable
            directory): the figures above leave them out.
        unplaced_subtitles: The subtitle files of a show that no episode is known to go with.
        unplaced_videos: The names of a show's videos the index gives no episode: none of its counts holds them.
    """

    videos: tuple[VideoFile, ...]
    trailer_files: int
    trailer_bytes: int
    side_files: int
    side_bytes: int
    unread: int
    unplaced_subtitles: tuple[SubtitleTrack, ...] = ()
    unplaced_videos: tuple[str, ...] = ()


def _is_trailer(relative: PurePosixPath) -> bool:
    """Whether a file of a media folder is a trailer: named as a film's, or a video of a trailers folder.

    Args:
        relative: The file's path inside the media folder.

    Returns:
        True for a trailer, false for any other file.
    """
    if relative.suffix.lstrip(".").casefold() not in {*VIDEO_EXTENSIONS, *TRAILER_EXTENSIONS}:
        return False
    folders = {part.casefold() for part in relative.parts[:-1]}
    return is_trailer_filename(relative.name) or TV_TRAILER_SUBFOLDER.casefold() in folders


def _read_folder(
    directory: Path, tracks: Mapping[str, VideoTracks]
) -> tuple[list[VideoFile], list[int], list[int]] | None:
    """Measure one media folder, every level of it.

    Args:
        directory: The media folder, resolved.
        tracks: What is known of its videos, by their path below it (NFC).

    Returns:
        ``(videos, the size of each trailer, the size of each other file)``, or ``None`` when a
        directory below it cannot be listed or a file cannot be stat'ed. A symlink counts as the
        link itself: a deletion removes the link and never what it points to.
    """

    def failed(error: OSError) -> None:
        raise error

    videos: list[VideoFile] = []
    trailers: list[int] = []
    others: list[int] = []
    try:
        for current, folders, names in os.walk(directory, onerror=failed):
            base = Path(current)
            # A symlink to a directory is listed with the directories and never walked: it is a
            # file of the folder as far as a deletion goes, which removes the link itself.
            links = [name for name in folders if (base / name).is_symlink()]
            for name in (*names, *links):
                path = base / name
                size = path.lstat().st_size
                relative = path.relative_to(directory).as_posix()
                if is_video(relative):
                    known = tracks.get(unicodedata.normalize("NFC", relative))
                    videos.append(VideoFile(unicodedata.normalize("NFC", name), size, known))
                else:
                    (trailers if _is_trailer(PurePosixPath(relative)) else others).append(size)
    except OSError:
        return None
    return videos, trailers, others


def measure_folders(
    folders: Iterable[Path],
    *,
    unresolved: int = 0,
    tracks: Mapping[Path, Mapping[str, VideoTracks]] | None = None,
    unplaced: Iterable[SubtitleTrack] = (),
    unplaced_videos: Iterable[str] = (),
) -> MediumFiles:
    """Measure a medium's media folders together.

    Args:
        folders: The folders, each resolved inside its disk and distinct (one directory once).
        unresolved: How many more folders the caller could not reach (counted unread).
        tracks: What is known of the videos of each folder, by their path below it.
        unplaced: The subtitle files no episode is known to go with.
        unplaced_videos: The names of the videos no episode holds.

    Returns:
        Their files together, the videos sorted by name.
    """
    videos: list[VideoFile] = []
    trailers: list[int] = []
    others: list[int] = []
    unread = unresolved
    for folder in folders:
        measured = _read_folder(folder, (tracks or {}).get(folder, {}))
        if measured is None:
            unread += 1
            continue
        videos.extend(measured[0])
        trailers.extend(measured[1])
        others.extend(measured[2])
    return MediumFiles(
        videos=tuple(sorted(videos, key=lambda video: video.name)),
        trailer_files=len(trailers),
        trailer_bytes=sum(trailers),
        side_files=len(others),
        side_bytes=sum(others),
        unread=unread,
        unplaced_subtitles=tuple(unplaced),
        unplaced_videos=tuple(sorted(set(unplaced_videos))),
    )
