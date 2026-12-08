"""What names a torrent's title, for the exclusions (K6 DESIGN § 2.1, backend brief § 5 Q15).

Public for ``app/``, which may not import a private engine module: it also hands on :func:`title_keys`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

from personalscraper.acquire._title_keys import title_keys

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore


class TitleIds(Protocol):
    """The title keys of a torrent, from whatever the caller can read."""

    def keys_of(self, info_hash: str) -> tuple[str, ...]:
        """Return the title keys of one torrent (:func:`~personalscraper.acquire._title_keys.title_keys`)."""
        ...


class AcquireTitleIds:
    """The title keys ``acquire.db`` knows: the ids of the acquisition that grabbed the torrent and of its follow."""

    def __init__(self, store: AcquireStore) -> None:
        """Read from *store*.

        Args:
            store: The acquire store.
        """
        self._store = store

    def keys_of(self, info_hash: str) -> tuple[str, ...]:
        """Return the title keys of one torrent.

        Args:
            info_hash: The torrent's info-hash, in any case.

        Returns:
            ``hash:<hash>`` first, then one key per provider id known of its medium.
        """
        keys = list(title_keys(info_hash))
        for wanted in self._store.wanted.list_by_grabbed_hashes([info_hash]):
            # A season's or an episode's torrent is its show's.
            keys += title_keys(info_hash, "movie" if wanted.kind == "movie" else "show", wanted.media_ref)
            follow = None if wanted.followed_id is None else self._store.follow.get(wanted.followed_id)
            if follow is not None:
                keys += title_keys(info_hash, follow.kind, follow.media_ref)
        return tuple(dict.fromkeys(keys))


__all__ = ["AcquireTitleIds", "TitleIds", "title_keys"]
