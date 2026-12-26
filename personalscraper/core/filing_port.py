"""Core port for what is recorded of a folder the library holds: its rename takes those records with it.

A library folder's path is what the deletion authority finds its seeding obligations by. Renamed without them, the
folder answers « nothing owed » and may be deleted while its torrent still owes its seeding. The scrape lies below the
acquire lobe and cannot import it: it receives the records through this port, injected where it is built.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path
from typing import Protocol


class FiledRecords(Protocol):
    """The records naming a library folder by its path."""

    def moving_filed(self, old: Path, new: Path) -> AbstractContextManager[None]:
        """Point every record at *old* or below it at *new*, committed only if the block ends.

        The caller renames the folder inside the block: a rename that fails leaves the records as they were.
        Never advisory: records that cannot be written raise, and the folder must keep its name.
        """
        ...


class NoFiledRecords:
    """The records of an instance with no acquire store: there are none to move."""

    @contextmanager
    def moving_filed(self, old: Path, new: Path) -> Iterator[None]:
        """Move nothing.

        Args:
            old: Where the folder was.
            new: Where it goes.

        Yields:
            Nothing.
        """
        del old, new
        yield
