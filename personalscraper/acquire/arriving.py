"""What already comes to the library, read by the engine before it asks, searches or takes a release.

A torrent added by hand is known to no wanted row: its journey alone says what it brings. The detection opened a
request beside it, and the grab took a second release of the same season, episode or film. Every door of the engine
asks here first, of the one reader the screens' figures use (:mod:`personalscraper.app.tunnels.on_its_way`), handed
over at the composition root: this package imports nothing of ``app``.

UNREAD, IT HOLDS EVERYTHING BACK: a journey nobody could read is no « nothing is coming ». The pass says so in the
log, writes nothing, and the next one asks again.

A journey whose torrent the request has already tried brings that request nothing: the release was given up, or is
the copy a replacement is asked for. So does, for a replacement, a journey that has filed its film.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from personalscraper.acquire.reconcile import missing_of_season
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.domain import WantedItem
    from personalscraper.core.identity import MediaRef
    from personalscraper.core.ownership import OwnershipChecker

__all__ = ["Arriving", "ArrivingRead", "ReadsArriving", "read_arriving"]

log = get_logger("acquire.arriving")


class Arriving(Protocol):
    """What comes, read once (``app/tunnels/on_its_way.py``'s ``Coming``)."""

    def without(self, torrents: Collection[str], *, filed: bool) -> Arriving:
        """Leave out what some torrents bring.

        Args:
            torrents: Their info hashes, lower case.
            filed: Leave out too what the journeys that filed their medium bring.

        Returns:
            The rest.
        """
        ...

    def brings(self, ref: MediaRef, season: int | None = None, episode: int | None = None) -> bool:
        """Say whether a medium comes.

        Args:
            ref: The film, or the show.
            season: The show's season; ``None`` asks of the film.
            episode: Its episode; ``None`` asks of the season whole.

        Returns:
            Whether it does.
        """
        ...

    def taken(self, ids: MediaRef) -> frozenset[tuple[int, int | None]]:
        """The seasons and episodes of one show that come.

        Args:
            ids: The show.

        Returns:
            Them, a season whole with no episode.
        """
        ...


class ReadsArriving(Protocol):
    """Reads what comes now."""

    def taken_now(self) -> Arriving:
        """Read what a release taken or a journey not ended brings.

        Returns:
            It.

        Raises:
            Exception: It cannot be read.
        """
        ...


@dataclass(frozen=True)
class ArrivingRead:
    """One reading of what comes, asked of each request it could hold back.

    Attributes:
        store: The acquire store: what a request tried, and whether it replaces a film.
        arriving: What comes; ``None`` when nobody reads it here, or when it could not be read.
        ownership: What the library holds, asked for a season; ``None`` when the caller has no reader of it.
        unread: Whether it could not be read.
    """

    store: AcquireStore
    arriving: Arriving | None
    ownership: OwnershipChecker | None
    unread: bool = False

    def holds_back(self, item: WantedItem) -> bool:
        """Say whether a request must neither be opened, searched nor taken now: what it asks is coming.

        A season is held back when every aired episode the library does not hold comes: one that nothing brings is
        enough to ask it. Those are read HERE, so that no reader can answer another thing than the engine. While
        something of the season comes and nobody can say what it lacks, it is held back: a doubt spends no ratio.

        Args:
            item: The request, written or about to be.

        Returns:
            Whether it must; always when what comes is unread.
        """
        if self.unread:
            return True
        if self.arriving is None:
            return False
        tried = frozenset(self.store.wanted.list_tried_hashes(item.id)) if item.id is not None else frozenset()
        follow = self.store.follow.get(item.followed_id) if item.kind == "movie" else None
        coming = self.arriving.without(tried, filed=follow is not None and follow.replace_owned)
        ref, season = item.media_ref, item.season
        if item.kind != "season":
            return coming.brings(ref, season, item.episode)
        if coming.brings(ref, season):
            return True
        if all(one != season for one, _ in coming.taken(ref)):
            return False  # nothing of it comes: the library is not asked
        lacking = missing_of_season(self.store, self.ownership, item)
        return lacking is None or (bool(lacking) and all(coming.brings(ref, season, one) for one in lacking))


def read_arriving(
    store: AcquireStore, reader: ReadsArriving | None, ownership: OwnershipChecker | None
) -> ArrivingRead:
    """Read what comes now, for the requests about to be decided.

    Args:
        store: The acquire store.
        reader: The reader; ``None`` for a caller that knows no journey, which holds nothing back.
        ownership: What the library holds; ``None`` when the caller has no reader of it.

    Returns:
        The reading; one that could not be made holds everything back (logged).
    """
    if reader is None:
        return ArrivingRead(store, None, ownership)
    try:
        return ArrivingRead(store, reader.taken_now(), ownership)
    except Exception:  # noqa: BLE001 — whatever stops the reading, what comes is not known
        log.warning("acquire.arriving.unread", exc_info=True)
        return ArrivingRead(store, None, ownership, unread=True)
