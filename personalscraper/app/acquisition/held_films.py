"""The film the library holds, as a replacement reads it : its folders and whether its disk answers.

``askReplacement`` replaces a held film only: the library must hold a live file of it, by provider id
(``library.db``, never the disk, so a copy on a disk that is not mounted is still held and the ask is
accepted). Its media folders name the hashes already held (so the search never picks the copy in place)
and the seeding its torrent may still owe (``SearchResult.ownedCopy``).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from personalscraper.app.library.copies import frame_size_name
from personalscraper.app.library.listing import held_of, open_reader

if TYPE_CHECKING:
    from personalscraper.core.identity import MediaRef
    from personalscraper.indexer.duplicates import IndexFile
    from personalscraper.indexer.library_view import LibraryIndex

__all__ = ["HeldFilm", "HeldFilms", "IndexedFilms"]


@dataclass(frozen=True)
class HeldFilm:
    """A film the library holds a live file of.

    Attributes:
        folders: Its media folders, ordered.
        disk_readable: Every folder answers on its disk: ``False`` when one is on a disk not mounted, or
            cannot be read (the replacement then waits staged for it, ``ExistingCopyUnknown``).
        names: Its media folders as the library names them (``<category>/<media folder>``), ordered: what a
            confirmation shows; a folder on a disk not mounted is named all the same.
        quality: The frame size of its largest video file (``"1080p"``), ``None`` when its streams were
            never read.
    """

    folders: tuple[Path, ...]
    disk_readable: bool
    names: tuple[str, ...] = ()
    quality: str | None = None


class HeldFilms(Protocol):
    """What the library holds of a film, by provider id."""

    def held(self, ref: MediaRef) -> HeldFilm | None:
        """The film the library holds under these ids.

        Args:
            ref: The film's provider ids.

        Returns:
            The held film, ``None`` when no live file holds it.

        Raises:
            AppUnavailable: ``library.unavailable`` when ``library.db`` cannot be read.
        """
        ...


class IndexedFilms:
    """:class:`HeldFilms` over ``library.db``, a reader opened per call."""

    def __init__(self, index: LibraryIndex) -> None:
        """Hold the index; nothing is opened yet.

        Args:
            index: The library index.
        """
        self._index = index

    def held(self, ref: MediaRef) -> HeldFilm | None:
        """The film the library holds under these ids, read from ``library.db``.

        Args:
            ref: The film's provider ids.

        Returns:
            The held film, ``None`` when no row of kind movie holds a live file.

        Raises:
            AppUnavailable: ``library.unavailable`` when ``library.db`` cannot be read.
        """
        with open_reader(self._index) as reader:
            # ``item_copies`` reads live files alone: a row whose files are all deleted holds no copy.
            holders, _live = held_of(reader, ref, "movie")
            copies = [copy for row in holders for copy in reader.item_copies(row.item_id)]
        # The folder as the index spells it under its disk's root: the path provenance and the seed obligations
        # recorded at the filing. A disk with no root known names no folder.
        paths = tuple(
            sorted({Path(copy.mount_path) / copy.spellings[0] for copy in copies if copy.mount_path and copy.spellings})
        )
        if not copies:
            return None
        readable = all(
            copy.mounted and copy.mount_path and copy.spellings and _answers(Path(copy.mount_path) / copy.spellings[0])
            for copy in copies
        )
        return HeldFilm(
            folders=paths,
            disk_readable=bool(readable),
            names=tuple(sorted({copy.folder for copy in copies})),
            quality=_quality([file for copy in copies for file in copy.files]),
        )


def _quality(files: list[IndexFile]) -> str | None:
    """The frame size of the largest file whose video stream was read.

    Args:
        files: The copy's live files.

    Returns:
        ``"2160p"``, ``"1080p"``, ``"720p"`` or ``"480p"``; ``None`` when no file has a measured video stream.
    """
    for file in sorted(files, key=lambda one: one.size_bytes, reverse=True):
        video = next((one for one in file.streams if one.kind == "video" and one.width and one.height), None)
        if video is not None and video.width and video.height:
            return frame_size_name(video.width, video.height)
    return None


def _answers(folder: Path) -> bool:
    """Whether a library folder answers on its disk.

    Args:
        folder: The folder.

    Returns:
        True when it is a directory that can be read; an unmounted disk or an OS error reads ``False``.
    """
    try:
        return folder.is_dir()
    except OSError:
        return False
