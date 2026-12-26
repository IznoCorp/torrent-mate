"""The one title a medium is said with on every screen (row 811).

A follow keeps the provider's title of the day it was asked; the library says the title its NFO names
(what the folder and Plex say). The two differ for one medium (« Pinky and the Brain » in Suivis,
« Minus et Cortex » in the library, the same TVDB id), and each screen said whichever store it read.

THE RULE: a medium the library holds is said with the library's title on every screen; a medium it does
not hold is said with its follow's title, which the follow and the detection keep in the metadata
language. The rule is applied where a read composes its answer (the follows, the queue's cards, the
torrents, the obligations, the discovery's reasons): no stored row is rewritten, so a medium that leaves the
library reads its follow's title again, and the trackers are still searched under the follow's own titles.

The library is read through ``LibraryIndex.reader()`` → ``LibraryReader.live_items()`` (the rows holding
live files, identified), never ``library.db`` by SQL here. An index that cannot be read hides no screen:
every title then reads its fallback, and the failure is logged once per read.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager
from typing import TYPE_CHECKING, Final, Literal, Protocol

from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.core.identity import MediaRef
    from personalscraper.indexer.library_view import IndexItem

__all__ = ["NO_LIBRARY_TITLES", "MediumKind", "OneTitle", "TitleBook"]

log = get_logger("app.library.one_title")

#: A medium's kind as the library and the follows both name it.
MediumKind = Literal["movie", "show"]

#: The providers a title is looked up by, the follow's primary first.
_PROVIDERS: Final = ("tvdb", "tmdb", "imdb")

#: How long one read of the library's titles is said again, in seconds: a queue reads a title per card, and
#: the index is not read once per card. A title the library just changed is said within that time.
_KEPT_S: Final = 30.0

#: The kinds an id is tried under when the caller knows none: a TVDB id names a show first.
_KINDS: Final[tuple[MediumKind, ...]] = ("show", "movie")


class _Reader(Protocol):
    """What is read of the library index."""

    def live_items(self) -> list[IndexItem]:
        """Read every live, identified row, the most recently added first."""
        ...


class _Index(Protocol):
    """The library index: :class:`~personalscraper.indexer.library_view.LibraryIndex`, or a test's."""

    def reader(self) -> AbstractContextManager[_Reader]:
        """Open a reader; raises when the index cannot be read."""
        ...


class TitleBook:
    """The library's titles as one read of the application sees them, by kind and provider id."""

    def __init__(self, titles: Mapping[tuple[str, str, str], str]) -> None:
        """Hold the titles.

        Args:
            titles: ``{(kind, provider, id as text): title}`` of the media the library holds.
        """
        self._titles = titles

    def held(self, ref: MediaRef | None, kind: MediumKind | None) -> str | None:
        """The library's title of a medium, when the library holds it.

        Args:
            ref: The medium's provider ids; ``None`` names nothing.
            kind: ``"movie"`` or ``"show"``; ``None`` tries a show, then a film (TMDB numbers them apart).

        Returns:
            The title, or ``None`` when the library holds no row of that kind under one of the ids.
        """
        if ref is None:
            return None
        ids = {"tvdb": ref.tvdb_id, "tmdb": ref.tmdb_id, "imdb": ref.imdb_id}
        for one in (kind,) if kind is not None else _KINDS:
            for provider in _PROVIDERS:
                value = ids[provider]
                if value is None:
                    continue
                title = self._titles.get((one, provider, str(value)))
                if title:
                    return title
        return None

    def of(self, ref: MediaRef | None, kind: MediumKind | None, fallback: str) -> str:
        """The one title a medium is said with: the library's when it holds the medium, else *fallback*.

        Args:
            ref: The medium's provider ids; ``None`` names nothing.
            kind: ``"movie"`` or ``"show"``; ``None`` when the caller knows none.
            fallback: The title the caller holds (its follow's).

        Returns:
            The title to say.
        """
        return self.held(ref, kind) or fallback


#: The book of a library that holds nothing, or that no reader was wired to: every title reads its fallback.
NO_LIBRARY_TITLES: Final = TitleBook({})


class OneTitle:
    """Opens, for one read of the application, the book of the titles the library says."""

    def __init__(
        self, index: _Index | None, *, kept_s: float = _KEPT_S, clock: Callable[[], float] = time.monotonic
    ) -> None:
        """Name the index; nothing is opened yet.

        Args:
            index: The library index; ``None`` when none is configured (every title reads its fallback).
            kept_s: How long one read is said again, in seconds; ``0`` reads the index at every call.
            clock: A monotonic clock, in seconds.
        """
        self._index = index
        self._kept_s = kept_s
        self._clock = clock
        self._kept: tuple[float, TitleBook] | None = None

    def book(self) -> TitleBook:
        """The library's titles, read at most once per :data:`_KEPT_S`.

        Returns:
            The book; an empty one when no index is wired or it cannot be read (logged, and asked again at
            the next call).
        """
        if self._index is None:
            return NO_LIBRARY_TITLES
        now = self._clock()
        if self._kept is not None and now - self._kept[0] < self._kept_s:
            return self._kept[1]
        book = self._read()
        if book is not NO_LIBRARY_TITLES:
            self._kept = (now, book)
        return book

    def _read(self) -> TitleBook:
        """Read the library's titles from the index.

        Returns:
            The book; :data:`NO_LIBRARY_TITLES` when the index cannot be read (logged).
        """
        assert self._index is not None  # checked by the caller
        try:
            with self._index.reader() as reader:
                items = reader.live_items()
        except Exception:
            log.warning("app.library.one_title.index_unread", exc_info=True)
            return NO_LIBRARY_TITLES
        titles: dict[tuple[str, str, str], str] = {}
        # The most recently added row first: an older row of the same id does not replace it.
        for item in items:
            if not item.title:
                continue
            for provider, value in item.ids.items():
                titles.setdefault((item.kind, provider, str(value)), item.title)
        return TitleBook(titles)
