"""A download removed from the torrent client, searched again at once when a person asks for it.

The engine searches such a request again by itself, once its reconciliation confirmed the absence (thirty minutes
between two readings). A person who taps has said what that delay waits to learn: the torrent was meant to go.

A TAP ACTS ON THREE ANSWERS OF THE CLIENT, never on one: the two of the watcher that make a torrent read as removed
(:mod:`personalscraper.acquire.download_readings`), and the client's own at the tap. A client that does not answer, or
one that holds the torrent again, refuses. A torrent paused or standing still was never read as removed.

What it writes is what the reconciliation writes for the same request: the release remembered as tried, the row back in
the queue, its card told why. The seeding obligation of the former torrent is not touched.

A DOWNLOAD THAT WILL NEVER BE FILED (kept for seeding, taken once already, superseded) brings nothing either: a season
asked again, or a search asked of the follow, puts its request back in the queue too. Its torrent stays in the client, owing what it owes, and its release
is remembered as tried, so the search never takes it a second time.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Collection, Mapping
from contextlib import closing
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from personalscraper.acquire.domain import TORRENT_GONE
from personalscraper.acquire.events import AcquisitionChanged, TorrentRemoved
from personalscraper.app.acquisition.refusals import refuse_client_silent, refuse_still_arriving
from personalscraper.core import ApiError
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.domain import WantedItem, WantedKind
    from personalscraper.app.acquisition.model import AcquisitionKey
    from personalscraper.core.event_bus import EventBus
    from personalscraper.core.identity import MediaRef

__all__ = ["Freed", "RemovedDownloads"]

log = get_logger("app.acquisition.removed_downloads")

_KINDS: Final[tuple[WantedKind, ...]] = ("season", "episode", "movie")

_GRABBED: Final = "grabbed"


@dataclass(frozen=True)
class Freed:
    """What one tap put back in the queue.

    Attributes:
        media_ref: The medium, when a request of it was put back; ``None`` when none was.
        hashes: The torrents they held that were removed; none of those that stay in the client.
    """

    media_ref: MediaRef | None = None
    hashes: tuple[str, ...] = ()

    def __bool__(self) -> bool:
        """Whether a request was put back.

        Returns:
            It.
        """
        return self.media_ref is not None


class RemovedDownloads:
    """Finds the requests of a follow whose torrent was removed, and puts them back in the queue."""

    def __init__(
        self,
        *,
        open_store: Callable[[], AcquireStore],
        listed: Callable[[Collection[str]], Mapping[str, object]],
        journeyed: Callable[[str], bool],
        bus: EventBus,
        clock: Callable[[], float] = time.time,
    ) -> None:
        """Hold what it reads; nothing is opened nor asked until a call.

        Args:
            open_store: Opens the acquire store for one read (closed after it).
            listed: Of some hashes, the torrents the client holds, whoever's they are; it raises when the client does
                not answer.
            journeyed: Whether a journey stands, or stood, for a torrent: its files are then the journey's to follow.
            bus: The process's bus, where what was put back is told once committed.
            clock: The epoch clock.
        """
        self._open_store = open_store
        self._listed = listed
        self._journeyed = journeyed
        self._bus = bus
        self._clock = clock

    def absent(self, key: AcquisitionKey, followed_id: int, season: int | None = None) -> frozenset[str]:
        """Ask the client again of the torrents the watcher read as removed. Outside any transaction: it can be slow.

        Args:
            key: The acquisition's key, which a refusal names.
            followed_id: Its row.
            season: One season alone; ``None`` for every request of it.

        Returns:
            The hashes the client holds no more; none, the client not asked, when the watcher read none as removed.

        Raises:
            AppUnavailable: ``acquisition.client_silent`` when the client does not answer.
            AppConflict: ``acquisition.still_arriving`` when it holds every one of them again.
        """
        with closing(self._open_store()) as store:
            hashes = {
                info_hash
                for row in _taken(store, followed_id, season)
                if (reading := store.download_readings.get(info_hash := (row.grabbed_hash or "").lower())) is not None
                and reading.removed_at is not None
            }
        hashes = {one for one in hashes if not self._journeyed(one)}
        if not hashes:
            return frozenset()
        try:
            back = self._listed(hashes)
        except ApiError as exc:
            log.info("app.acquisition.removed_unconfirmed", followed_id=followed_id, error=type(exc).__name__)
            raise refuse_client_silent(key) from exc
        gone = frozenset(hashes - {one.lower() for one in back})
        if not gone:
            log.info("app.acquisition.removed_back", followed_id=followed_id)
            raise refuse_still_arriving(key)
        return gone

    def requeue(
        self,
        store: AcquireStore,
        followed_id: int,
        gone: Collection[str],
        season: int | None = None,
        *,
        refused: Collection[str] = (),
    ) -> Freed:
        """Put back in the queue the requests still holding one of these torrents.

        Args:
            store: The open store, its transaction open: a second tap then finds no row to put back.
            followed_id: The acquisition's row.
            gone: What :meth:`absent` answered. A row given another torrent since is left alone.
            season: One season alone; ``None`` for every request of it.
            refused: The torrents whose complete download will never be filed (``Coming.refused``), left as they are.

        Returns:
            What was put back, to hand to :meth:`tell` once the transaction is committed.
        """
        now = int(self._clock())
        media_ref: MediaRef | None = None
        freed: dict[str, None] = {}
        for row in _taken(store, followed_id, season) if gone or refused else ():
            info_hash = (row.grabbed_hash or "").lower()
            removed = info_hash in gone
            if row.id is None or not (removed or info_hash in refused):
                continue
            store.wanted.append_tried_hash(row.id, info_hash, removed=removed)
            if not store.wanted.requeue_missing(row.id):
                continue
            media_ref = media_ref or row.media_ref
            if removed:
                store.wanted.record_grab_failure(row.id, TORRENT_GONE, now)
                freed[info_hash] = None
            log.info("app.acquisition.requeued", wanted_id=row.id, info_hash=info_hash, removed=removed)
        return Freed(media_ref, tuple(freed))

    def tell(self, freed: Freed) -> None:
        """Say what was put back, its transaction committed.

        Args:
            freed: What :meth:`requeue` answered.
        """
        if freed.media_ref is None:
            return
        with closing(self._open_store()) as store:
            for one in freed.hashes:
                # AS THE RECONCILIATION SAYS IT, once per torrent whoever sees it first; the obligation is only read.
                if store.download_marks.try_mark_gone(one):
                    owed = store.seed.find_active_by_hash(one)
                    tracker = None if owed is None else owed.source_tracker
                    self._bus.emit(TorrentRemoved(info_hash=one, tracker=tracker, by="goneFromClient"))
        self._bus.emit(AcquisitionChanged(media_ref=freed.media_ref))


def _taken(store: AcquireStore, followed_id: int, season: int | None) -> list[WantedItem]:
    """The requests of an acquisition that hold a torrent.

    Args:
        store: The open store.
        followed_id: The acquisition's row.
        season: One season alone; ``None`` for all.

    Returns:
        Them.
    """
    return [
        row
        for kind in _KINDS
        for row in store.wanted.list_for_followed(followed_id, kind=kind)
        if row.status == _GRABBED and row.grabbed_hash and (season is None or row.season == season)
    ]
