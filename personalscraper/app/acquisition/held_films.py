"""The film the library holds, as a replacement reads it (row 1012): its folders and whether its disk answers.

``askReplacement`` replaces a held film only: the library must hold a live file of it, by provider id
(``library.db``, never the disk, so a copy on a disk that is not mounted is still held and the ask is
accepted). Its media folders name the hashes already held (so the search never picks the copy in place)
and the seeding its torrent may still owe (``SearchResult.ownedCopy``).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from personalscraper.app.library.listing import held_of, open_reader

if TYPE_CHECKING:
    from personalscraper.core.identity import MediaRef
    from personalscraper.indexer.library_view import LibraryIndex

__all__ = ["HeldFilm", "HeldFilms", "IndexedFilms"]


@dataclass(frozen=True)
class HeldFilm:
    """A film the library holds a live file of.

    Attributes:
        folders: Its media folders, ordered.
        disk_readable: Every folder answers on its disk: ``False`` when one is on a disk not mounted, or
            cannot be read (the replacement then waits staged for it, ``ExistingCopyUnknown``).
    """

    folders: tuple[Path, ...]
    disk_readable: bool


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
        return HeldFilm(folders=paths, disk_readable=bool(readable))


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
