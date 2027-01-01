"""The torrents whose files left the disk while their seeding was owed, for « À traiter ».

The obligation sweep stamps such a row broken and keeps its marks until the client seeds the files again
(``acquire.lost_files``): the store alone answers, no call to the download client.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from contextlib import closing
from typing import TYPE_CHECKING

from personalscraper.acquire.lost_files import Loss, LossMarks
from personalscraper.app.trackers.media import composed_title, wanted_by_hash
from personalscraper.app.tunnels.read_model import LostSeed

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.app.trackers.corrected import CorrectedMediaRead


class AcquireLostSeeds:
    """The lost seeds of ``acquire.db`` (a ``LostSeedFacts``)."""

    def __init__(self, open_store: Callable[[], AcquireStore], corrected: CorrectedMediaRead | None = None) -> None:
        """Hold how ``acquire.db`` is opened.

        Args:
            open_store: Opens ``acquire.db`` for one call; the store is closed after it.
            corrected: Reads the medium a torrent holds when its request does not say it; ``None`` knows of none.
        """
        self._corrected = corrected
        self._open_store = open_store

    def lost_seeds(self) -> Sequence[LostSeed]:
        """Read the unreleased obligations broken by the loss of their torrent's files.

        Returns:
            Them, oldest obligation first.
        """
        with closing(self._open_store()) as store:
            marks = LossMarks(store)
            rows = [
                (row, row.breached_at, stage is Loss.BACK)
                for row in store.seed.list_unreleased()
                if row.cross_seed_of is None
                and (stage := marks.stage_of(row)) in (Loss.BROKEN, Loss.BACK)
                and row.breached_at is not None
            ]
            wanted = wanted_by_hash(store, [row.info_hash for row, _, _ in rows])
            held = (
                {}
                if self._corrected is None
                else self._corrected.held(store, wanted, [row.info_hash for row, _, _ in rows])
            )
            return [
                LostSeed(
                    info_hash=row.info_hash.lower(),
                    tracker=row.source_tracker,
                    title=composed_title(
                        store, wanted.get(hashed := row.info_hash.lower()), row.dispatched_path, held.get(hashed)
                    )
                    or row.info_hash.lower(),
                    since=broken_at,
                    files_back=files_back,
                )
                for row, broken_at, files_back in rows
            ]
