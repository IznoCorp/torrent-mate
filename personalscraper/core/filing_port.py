"""Core port for what is recorded of a folder the library holds: its rename takes those records with it.

A library folder's path is what the deletion authority finds its seeding obligations by. Renamed without them, the
folder answers « nothing owed » and may be deleted while its torrent still owes its seeding. The scrape lies below the
acquire lobe and cannot import it: it receives the records through this port, injected where it is built.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import AbstractContextManager, closing, contextmanager
from pathlib import Path
from typing import Protocol

from personalscraper.core.app_store import connect_for_write
from personalscraper.core.path_forms import rebased


class FiledRecords(Protocol):
    """The records naming a library folder by its path."""

    def moving_filed(self, old: Path, new: Path) -> AbstractContextManager[None]:
        """Point every record at *old* or below it at *new*, committed only if the block ends.

        The caller renames the folder inside the block: a rename that fails leaves the records as they were.
        Never advisory: records that cannot be written raise, and the folder must keep its name.
        """
        ...


class SeedingRecords(Protocol):
    """The seeding records of the library's folders."""

    def renaming_filed(self, old: Path, new: Path) -> AbstractContextManager[None]:
        """:meth:`FiledRecords.moving_filed`, the folder owed for by whichever name a kill leaves it."""
        ...


class JourneysToo:
    """The seeding records of the library's folders, and the journeys that filed into them (``app.db``).

    A correction renamed the folder with its seeding records and the path of its own journey: every other journey of
    that folder kept a path where nothing is any more, and was found by it no longer.

    THE CORRECTION THAT RENAMES IT IS NOT MOVED HERE. It carries its folder's mark (``folder_mark``) until its scrape
    ends, and is started again from the name it began on: moved, it would find the folder there, killed half-way,
    and never take up what is left to do.
    """

    def __init__(self, records: SeedingRecords, app_db: Path) -> None:
        """Hold both.

        Args:
            records: The seeding records.
            app_db: The ``app`` store's file; absent, it holds no journey.
        """
        self._records = records
        self._app_db = app_db

    @contextmanager
    def moving_filed(self, old: Path, new: Path) -> Iterator[None]:
        """Point the seeding records and the journeys at the folder's new name, or neither.

        THE SEEDING RECORDS ARE COMMITTED LAST: whatever fails before leaves them on the folder's former name, which
        the caller gives back. A kill leaves the folder owed for by the name it has.

        Args:
            old: The library folder before its rename.
            new: The folder after it.

        Yields:
            Nothing; both write transactions are open.

        Raises:
            sqlite3.Error: One store cannot be read or written.
        """
        with self._records.renaming_filed(old, new):
            if not self._app_db.is_file():
                yield
                return
            with closing(connect_for_write(self._app_db)) as conn:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    # A journey that takes over a library folder names it as its staged path too.
                    for column in ("filed_path", "staging_path"):
                        rows = conn.execute(
                            f"SELECT id, {column} FROM tunnel WHERE {column} IS NOT NULL"  # noqa: S608 — fixed names
                            " AND (folder_mark IS NULL OR state IN ('done', 'closed'))"
                        ).fetchall()
                        moved = [(there, row[0]) for row in rows if (there := rebased(row[1], old, new)) is not None]
                        conn.executemany(
                            f"UPDATE tunnel SET {column} = ? WHERE id = ?",  # noqa: S608 — fixed names
                            moved,
                        )
                    yield
                except BaseException:
                    conn.execute("ROLLBACK")
                    raise
                conn.execute("COMMIT")


class CarriedRecords(FiledRecords, Protocol):
    """The records as a file that leaves its show asks for them: what is owed follows it."""

    def carrying_filed(self, video: Path, new: Path) -> AbstractContextManager[None]:
        """Refuse the video's new place as long as its old one was refused, committed only if the block ends."""
        ...

    def refile(self, info_hash: str, old: Path, new: Path) -> None:
        """Name *new* where a torrent's records name the folder *old*."""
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
