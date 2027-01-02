"""``read_once``: the acquire store as one reading of the downloads asks it.

A listing of several hundred torrents asks the same follow for each of its episodes, and one torrent's rows at
several places: asked once each, then answered from memory. Nothing outlives the reading, which writes nothing.
"""

from __future__ import annotations

from collections.abc import Iterable
from functools import cache
from typing import TYPE_CHECKING, Any, Protocol, cast

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.domain import WantedItem
    from personalscraper.app.tunnels.model import Tunnel

__all__ = ["ReadsJourneys", "journeys_once", "read_once"]


class ReadsJourneys(Protocol):
    """The slice of the tunnel repository a reading of many torrents needs."""

    def by_hash(self, info_hash: str) -> Tunnel | None:
        """Return a torrent's tunnel, or ``None``."""
        ...

    def by_hashes(self, hashes: Iterable[str]) -> dict[str, Tunnel]:
        """Return the tunnel of each torrent of a list that has one."""
        ...


def journeys_once[Journeys: ReadsJourneys](journeys: Journeys, hashes: Iterable[str]) -> Journeys:
    """Give a reading the journeys of its torrents, read together.

    Asked torrent by torrent, four hundred torrents made twelve hundred statements, and twice over where two parts of
    one answer asked them.

    Args:
        journeys: The tunnel repository.
        hashes: The torrents of the reading, in any letter case.

    Returns:
        The repository: a torrent of the reading answered from the one read of them all, everything else its own.
    """
    listed = {one.lower() for one in hashes}
    found = journeys.by_hashes(listed)

    def by_hash(info_hash: str) -> Tunnel | None:
        """Answer one torrent's journey; the repository is asked for a torrent outside the reading."""
        return found.get(info_hash) if info_hash in listed else journeys.by_hash(info_hash)

    return cast("Journeys", _Held(journeys, by_hash=by_hash))


def read_once(store: AcquireStore, hashes: Iterable[str]) -> AcquireStore:
    """Give a reading the store it asks each thing of once.

    Args:
        store: The open store.
        hashes: The torrents of the reading: their ``wanted`` rows are read together.

    Returns:
        The store: each follow, follow card and journey asked once, the rows of one torrent answered from the
        one read of them all; everything else as the store answers it.
    """
    grabbed: dict[str, list[WantedItem]] = {one.lower(): [] for one in hashes}
    for row in store.wanted.list_by_grabbed_hashes(grabbed):
        grabbed[(row.grabbed_hash or "").lower()].append(row)

    def rows_of(asked: Iterable[str]) -> list[WantedItem]:
        """The rows holding one of *asked*, oldest first, as the store's own read.

        Args:
            asked: Info hashes, in any letter case.

        Returns:
            The rows; the store is asked for a hash outside the reading.
        """
        wanted = {one.lower() for one in asked}
        if not wanted <= grabbed.keys():
            return store.wanted.list_by_grabbed_hashes(wanted)
        return sorted((row for one in wanted for row in grabbed[one]), key=lambda row: row.id or 0)

    return cast(
        "AcquireStore",
        _Held(
            store,
            follow=_Held(store.follow, get=cache(store.follow.get), card=cache(store.follow.card)),
            provenance=_Held(store.provenance, by_hash=cache(store.provenance.by_hash)),
            wanted=_Held(store.wanted, list_by_grabbed_hashes=rows_of),
        ),
    )


class _Held:
    """An object with some of its attributes answered by the reading, every other its own."""

    def __init__(self, own: object, **answered: object) -> None:
        """Keep the object and what the reading answers for it.

        Args:
            own: The object.
            **answered: The attributes the reading answers.
        """
        self._own = own
        self.__dict__.update(answered)

    def __getattr__(self, name: str) -> Any:
        """Answer an attribute the reading does not.

        Args:
            name: The attribute.

        Returns:
            The object's own.
        """
        return getattr(self._own, name)
