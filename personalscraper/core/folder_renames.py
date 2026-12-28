"""The one place a staged media folder changes its name, and the signal of it to whoever keeps a record of the folder.

A staged folder is renamed by several steps (the clean, the scrape, the verification, the enforcement), and what is
recorded of it names it by its path: the journeys that carry it, and the provenance of its torrents, by which the
filing finds the seeding obligations it must point at the library. A rename that no record follows files the medium
with no obligation on its library folder, which then reads as free to delete.

Every one of those steps renames through :func:`rename_folder`, and merges within :func:`merging_folder`
(``tests/architecture/test_staged_folder_renames.py`` refuses any other way). Both tell the listener through the
context rather than through a parameter of every step: the renames sit under batch and single entry points that have
nothing else to say about it. A journey's rung listens for its own block (:func:`following_renames`); everything else
is followed by the process's own listener, which the composition root sets with the application context
(:func:`follow_every_rename`), so no caller has to think of it. A library folder is no staged one: its rename takes
its records along in its own transaction.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Protocol

__all__ = ["RenameListener", "follow_every_rename", "following_renames", "merging_folder", "rename_folder"]


class RenameListener(Protocol):
    """Whoever keeps records of the staged folders. It must not raise: the folder is renamed whatever it does."""

    def renaming(self, old: Path) -> None:
        """Hear that a folder is about to leave its name, before anything moves.

        Args:
            old: The folder, still there.
        """
        ...

    def renamed(self, old: Path, new: Path) -> None:
        """Hear that a folder is no longer where it was.

        Args:
            old: The folder before, gone from its place.
            new: Where its medium is now: the folder renamed, or the one it was merged into.
        """
        ...

    def parted(self, old: Path, new: Path) -> None:
        """Hear that a merge left something behind: what a folder held may now be in both.

        Args:
            old: The folder, still there.
            new: The folder it was being merged into.
        """
        ...


#: The listener of the block being run: a journey's.
_LISTENER: ContextVar[RenameListener | None] = ContextVar("folder_rename_listener", default=None)

#: The process's own, for every rename no block listens to; not a context variable, so a thread hears it too.
_process: list[RenameListener] = []


def follow_every_rename(listener: RenameListener | None) -> None:
    """Set who hears the renames no block listens to, in the whole process.

    Args:
        listener: It, in place of the former; ``None`` when nobody is left to hear them.
    """
    _process[:] = [] if listener is None else [listener]


@contextmanager
def following_renames(listener: RenameListener) -> Iterator[None]:
    """Have *listener* hear each rename of a staged folder made within the block, at once.

    Args:
        listener: It: what fails later in the block finds the records moved.

    Yields:
        Once, the listener in place of any outer one and of the process's.
    """
    token = _LISTENER.set(listener)
    try:
        yield
    finally:
        _LISTENER.reset(token)


def rename_folder(old: Path, new: Path, move: Callable[[Path, Path], object] | None = None) -> None:
    """Rename a staged folder, and tell the listener before and after: a process killed between the two left a trace.

    Args:
        old: The folder.
        new: Its new path, in the same parent.
        move: What renames it, when a plain rename will not do.

    Raises:
        OSError: The rename failed: the folder keeps its name, and nothing is told.
    """
    listener = _heard_by() if new != old else None
    if listener is not None:
        listener.renaming(old)
    if move is None:
        old.rename(new)
    else:
        move(old, new)
    if listener is not None:
        listener.renamed(old, new)


@contextmanager
def merging_folder(old: Path, new: Path) -> Iterator[None]:
    """Tell the listener of a merge of two staged folders, then what it did, however it ended.

    Args:
        old: The folder being merged.
        new: The folder it goes into.

    Yields:
        Once, for the merge.
    """
    listener = _heard_by()
    if listener is not None:
        listener.renaming(old)
    try:
        yield
    finally:
        if listener is not None:
            if os.path.lexists(old):
                listener.parted(old, new)
            else:
                listener.renamed(old, new)


def _heard_by() -> RenameListener | None:
    """Say who hears a rename made here.

    Returns:
        The block's listener, else the process's, else ``None``.
    """
    return _LISTENER.get() or next(iter(_process), None)
