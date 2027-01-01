"""Neutral ownership-checker port (RP6).

Import direction: stdlib + typing only (mirrors core/delete_permit.py).
Never imported by indexer/ at the top level — inject via the composition root.

The acquire lobe depends ONLY on these core port types. The concrete
IndexerOwnershipChecker implementation (indexer/ownership.py) is injected
at the composition root. This ensures acquire/ never imports indexer/.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal, Protocol, runtime_checkable

if TYPE_CHECKING:
    from personalscraper.core.identity import MediaRef


#: The reason code every engine site logs and shows when the library could not answer.
OWNERSHIP_UNKNOWN = "ownership_unknown"


class OwnershipUnknown(Exception):
    """The library could not say whether it owns a work.

    The third answer, beside owned (``True``) and not owned (``False``). An engine that meets it
    opens, closes, absorbs and requeues nothing for that medium in that pass, and says so.

    Attributes:
        reason: Why it could not answer: ``no_index_configured`` (no index path is configured),
            ``index_missing`` (no ``library.db``), ``never_scanned`` (no completed full scan in it),
            ``scan_running`` (a full scan is under way and none completed), ``disks_unfinished`` (every
            completed full scan left a disk the config lists unread), or ``unreadable`` (it cannot be opened or read).
        detail: What the reason adds (the labels of the disks the latest full scan did not finish), empty when it
            adds nothing.
    """

    def __init__(self, reason: str = "unreadable", detail: str = "") -> None:
        """Say why the library could not answer.

        Args:
            reason: One of the reasons the class lists.
            detail: What the reason adds.
        """
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason
        self.detail = detail


def reason_of(exc: BaseException) -> str:
    """Name why a lookup gave no answer.

    Args:
        exc: What the ownership port raised.

    Returns:
        The reason of an :class:`OwnershipUnknown` followed by ``: <detail>`` when it has one (the engine's
        summaries carry that one string to the operator), ``unreadable`` for any other error.
    """
    if not isinstance(exc, OwnershipUnknown):
        return "unreadable"
    return f"{exc.reason}: {exc.detail}" if exc.detail else exc.reason


@dataclass(frozen=True)
class LiveTitles:
    """Every title the library holds, read at once.

    Attributes:
        ids: ``(kind, provider, id)`` for each id of each title held, a show by its folder: ``"movie"`` or ``"show"``;
            ``"tvdb"``, ``"tmdb"`` or ``"imdb"``; the id as text.
        unknown: Why a title absent from ``ids`` may be held all the same (one of :class:`OwnershipUnknown`'s
            reasons), ``None`` when the library was read whole.
    """

    ids: frozenset[tuple[str, str, str]] = frozenset()
    unknown: str | None = None

    def holds(self, kind: str, ref: MediaRef) -> bool:
        """Whether a title is held, under any id it is known by.

        Args:
            kind: ``"movie"`` or ``"show"``.
            ref: Its ids.

        Returns:
            ``True`` when a title of that kind is held under one of them.
        """
        known = (("tvdb", ref.tvdb_id), ("tmdb", ref.tmdb_id), ("imdb", ref.imdb_id))
        return any((kind, provider, str(one)) in self.ids for provider, one in known if one is not None)


@runtime_checkable
class OwnershipChecker(Protocol):
    """Protocol for ownership-check implementations.

    An ``OwnershipChecker`` answers "does the library already contain this
    work?" ``True`` means ownership is confirmed, ``False`` that the library
    was read and holds no live file for it. An implementation that cannot
    read the library either raises :class:`OwnershipUnknown` (the engine's
    checker) or, for a screen, answers ``False`` (lenient mode).
    """

    def owns(
        self,
        media_ref: MediaRef,
        *,
        kind: Literal["movie", "episode"],
        season: int | None = None,
        episode: int | None = None,
    ) -> bool:
        """Return True iff the library contains a live file for this work.

        Args:
            media_ref: Provider IDs for the work (tvdb primary, tmdb fallback,
                imdb last resort).
            kind: ``"movie"`` or ``"episode"``.
            season: Season number; required when ``kind="episode"``.
            episode: Episode number; required when ``kind="episode"``.

        Returns:
            ``True`` if a live (non-soft-deleted) file exists for the work;
            ``False`` otherwise, including on any lookup error (fail-open).
        """
        ...


@runtime_checkable
class TellsUnknown(Protocol):
    """A checker that answers « not owned » for a library it cannot read, and tells it apart when asked."""

    def why_unknown(self) -> str | None:
        """Say why the library cannot answer now.

        Returns:
            One of :class:`OwnershipUnknown`'s reasons; ``None`` when it can.
        """
        ...


@runtime_checkable
class TellsAwaitingIndex(Protocol):
    """A checker that tells a folder whose files the index does not hold whole yet.

    « Not owned » read of such a folder is no answer: the files may be there, not linked to their episodes.
    """

    def filing_owed(self, folder: Path) -> bool:
        """Say whether the library is still to be told files of a folder, by what says so by itself.

        Args:
            folder: A media folder of the library.

        Returns:
            ``True`` while a filing of it is not told to the index, or its disk is absent.

        Raises:
            Exception: Whatever the records or the index raise: nothing is known then.
        """
        ...

    def unlinked_videos(self, folder: Path) -> list[str]:
        """The videos of a folder the index gives to no medium.

        Args:
            folder: A media folder of the library.

        Returns:
            Their file names.

        Raises:
            Exception: Whatever the index or the disk raises: nothing is known then.
        """
        ...


class NullOwnershipChecker:
    """Fail-open no-op OwnershipChecker — always returns False.

    Used as the default for tests, for commands when no library.db is
    configured, and as the fallback when the DB connection is unavailable.
    Returning False ("not owned") keeps the pipeline safe: a wanted item
    is never silently skipped because ownership could not be verified.
    """

    def owns(
        self,
        media_ref: MediaRef,
        *,
        kind: Literal["movie", "episode"],
        season: int | None = None,
        episode: int | None = None,
    ) -> bool:
        """Always return False (not owned).

        Args:
            media_ref: Ignored.
            kind: Ignored.
            season: Ignored.
            episode: Ignored.

        Returns:
            Always ``False``.
        """
        return False


class UnconfiguredOwnershipChecker:
    """The engine's checker when no library index is configured: every question is unknown.

    A library nobody pointed an index at is no proof that it owns nothing, so it never answers « not
    owned » (that is :class:`NullOwnershipChecker`'s, for tests and screens).
    """

    def owns(
        self,
        media_ref: MediaRef,
        *,
        kind: Literal["movie", "episode"],
        season: int | None = None,
        episode: int | None = None,
    ) -> bool:
        """Say that the library cannot answer.

        Args:
            media_ref: Ignored.
            kind: Ignored.
            season: Ignored.
            episode: Ignored.

        Raises:
            OwnershipUnknown: Always, ``no_index_configured``.
        """
        raise OwnershipUnknown("no_index_configured")

    def owned_pairs(self, media_ref: MediaRef) -> set[tuple[int, int]]:
        """Say that the library cannot answer.

        Args:
            media_ref: Ignored.

        Raises:
            OwnershipUnknown: Always, ``no_index_configured``.
        """
        raise OwnershipUnknown("no_index_configured")


__all__ = [
    "OWNERSHIP_UNKNOWN",
    "NullOwnershipChecker",
    "UnconfiguredOwnershipChecker",
    "OwnershipChecker",
    "OwnershipUnknown",
    "TellsUnknown",
    "reason_of",
]
