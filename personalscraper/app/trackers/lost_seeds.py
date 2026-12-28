"""The torrents whose files left the disk while their seeding was owed, for « À traiter ».

The obligation sweep stamps such a row broken and keeps its mark while the files are gone
(``acquire.obligations``): the store alone answers, no call to the download client.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from contextlib import closing
from typing import TYPE_CHECKING

from personalscraper.acquire.obligations import FILES_GONE_MARK
from personalscraper.app.trackers.media import composed_title, wanted_by_hash
from personalscraper.app.tunnels.read_model import LostSeed

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore


class AcquireLostSeeds:
    """The lost seeds of ``acquire.db`` (a ``LostSeedFacts``)."""

    def __init__(self, open_store: Callable[[], AcquireStore]) -> None:
        """Hold how ``acquire.db`` is opened.

        Args:
            open_store: Opens ``acquire.db`` for one call; the store is closed after it.
        """
        self._open_store = open_store

    def lost_seeds(self) -> Sequence[LostSeed]:
        """Read the unreleased obligations broken by the loss of their torrent's files.

        Returns:
            Them, oldest obligation first.
        """
        with closing(self._open_store()) as store:
            marked = store.watch.get_marks(FILES_GONE_MARK)
            if not marked:
                return []
            rows = [
                (row, row.breached_at)
                for row in store.seed.list_unreleased()
                if row.breached_at is not None and str(row.id) in marked
            ]
            wanted = wanted_by_hash(store, [row.info_hash for row, _ in rows])
            return [
                LostSeed(
                    info_hash=row.info_hash.lower(),
                    tracker=row.source_tracker,
                    title=composed_title(store, wanted.get(row.info_hash.lower()), row.dispatched_path)
                    or row.info_hash.lower(),
                    since=broken_at,
                )
                for row, broken_at in rows
            ]
