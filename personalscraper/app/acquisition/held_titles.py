"""The titles the library holds, read through the indexer (K3 P11c).

The suggestions refresh seeds the providers' recommendations with them. The library is read
through ``LibraryIndex.reader()`` → ``LibraryReader.live_items()``, each ``IndexItem.media_ref()``
(DESIGN § 2.11), never ``library.db`` by SQL.
"""

from __future__ import annotations

from contextlib import AbstractContextManager
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from personalscraper.acquire.suggestions_refresh import HeldTitle
    from personalscraper.indexer.library_view import IndexItem

__all__ = ["held_titles"]


class _Reader(Protocol):
    """What is read of the library index."""

    def live_items(self) -> list[IndexItem]:
        """Read every live, identified row, the most recently added first."""
        ...


class _Index(Protocol):
    """The library index: :class:`~personalscraper.indexer.library_view.LibraryIndex`, or a test's."""

    def reader(self) -> AbstractContextManager[_Reader]:
        """Open a reader; raises ``IndexUnavailable`` when the index cannot be read."""
        ...


def held_titles(index: _Index) -> list[HeldTitle]:
    """Read the titles the library holds that carry a provider id.

    Args:
        index: The library index.

    Returns:
        Each title's provider ids and kind, the most recently added first; empty when the library
        holds none. An index that cannot be read is NOT an empty library: it raises.

    Raises:
        IndexUnavailable: The index is absent, cannot be opened or is not a database. Read as empty, it
            had the refresh seed from the follows alone and replace the whole deck by what they gave,
            the run ending ``success`` (audit J-12). The supervisor boots the index before any job runs
            (``commands/supervise.py`` ``_migrate_library``), so an absent one is a loss, not a fresh start.
    """
    with index.reader() as reader:
        items = reader.live_items()
    titles: list[HeldTitle] = []
    for item in items:
        ref = item.media_ref()
        if ref is not None:
            titles.append((ref, item.kind))
    return titles
