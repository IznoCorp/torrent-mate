"""``read_once``: the acquire store as one reading of the downloads asks it.

A listing of several hundred torrents asks the same follow for each of its episodes, and one torrent's rows at
several places: asked once each, then answered from memory. Nothing outlives the reading, which writes nothing.
"""

from __future__ import annotations

from collections.abc import Iterable
from functools import cache
from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.domain import WantedItem

__all__ = ["read_once"]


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
