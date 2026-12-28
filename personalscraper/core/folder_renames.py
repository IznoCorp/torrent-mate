"""The signal that a staged media folder changed its name, from the rename itself to whoever keeps a record of it.

A staged folder is renamed by several steps (the clean, the scrape, the verification), and what is recorded of
it names it by its path: the journeys that carry it, and the provenance of its torrents, by which the filing finds
the seeding obligations it must point at the library. A rename that no record follows files the medium with no
obligation on its library folder, which then reads as free to delete.

The announcement goes through the context rather than a parameter of every step: the renames sit under batch and
single entry points that have nothing else to say about it. Whoever runs a step on real records listens
(:mod:`personalscraper.app.tunnels.renames`); a library folder is no staged one, and its rename takes its records
along in its own transaction.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

__all__ = ["announce_renamed", "following_renames"]

_LISTENER: ContextVar[Callable[[Path, Path], None] | None] = ContextVar("folder_rename_listener", default=None)


@contextmanager
def following_renames(listener: Callable[[Path, Path], None]) -> Iterator[None]:
    """Have *listener* called at each rename of a staged folder announced within the block.

    Args:
        listener: Called with the folder before and after, at once: what fails later finds the records moved.
            It must not raise, the folder being renamed whatever it does.

    Yields:
        Once, the listener in place of any outer one.
    """
    token = _LISTENER.set(listener)
    try:
        yield
    finally:
        _LISTENER.reset(token)


def announce_renamed(old: Path, new: Path) -> None:
    """Tell the listener, if there is one, that a staged folder is no longer where it was.

    Args:
        old: The folder before, gone from its place.
        new: Where its medium is now: the folder renamed, or the one it was merged into.
    """
    listener = _LISTENER.get()
    if listener is not None and new != old:
        listener(old, new)
