"""The signal that a medium is filed, from the move that commits it to whoever must know.

A move is committed before it is over: the copy stands at its destination, then the move removes the
staged folder, and the dispatch runs more work after it. From the commit on, interrupting that work
leaves a medium filed and half gone from the staging, which nothing can resume. A tunnel worker listens
here, to stop letting ``killPipeline`` interrupt it from that instant; a batch run has no listener.

The announcement goes through the context rather than a parameter of every move: the three moves sit
under a strategy table and two entry points that have nothing else to say about it.

The filing is complete later: the move returned, the staged folder removed, and, under a precedence,
what it filed recorded. A medium interrupted before that may still be filed again from the staging;
after it, never: the tunnel runner listens to that second signal, to keep the filed folder on the
tunnel before the long work that follows (the outbox drain, the enrich, the maintenance).
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

__all__ = ["announce_filed", "announce_filing_complete", "listening_for_complete_filing", "listening_for_filed"]

_LISTENER: ContextVar[Callable[[], None] | None] = ContextVar("filed_listener", default=None)

_COMPLETE_LISTENER: ContextVar[Callable[[Path], None] | None] = ContextVar("complete_filing_listener", default=None)


@contextmanager
def listening_for_filed(listener: Callable[[], None]) -> Iterator[None]:
    """Have *listener* called at each filing announced within the block.

    Args:
        listener: Called with nothing; it may be called more than once for one medium.

    Yields:
        Once, the listener in place.
    """
    token = _LISTENER.set(listener)
    try:
        yield
    finally:
        _LISTENER.reset(token)


def announce_filed() -> None:
    """Tell the listener, if there is one, that the medium being dispatched is filed."""
    listener = _LISTENER.get()
    if listener is not None:
        listener()


@contextmanager
def listening_for_complete_filing(listener: Callable[[Path], None]) -> Iterator[None]:
    """Have *listener* called at each complete filing announced within the block.

    Args:
        listener: Called with the folder filed into; it may be called more than once for one medium,
            and must not raise, the medium being filed whatever it does.

    Yields:
        Once, the listener in place.
    """
    token = _COMPLETE_LISTENER.set(listener)
    try:
        yield
    finally:
        _COMPLETE_LISTENER.reset(token)


def announce_filing_complete(folder: Path) -> None:
    """Tell the listener, if there is one, that the medium's filing is complete.

    Args:
        folder: The folder it was filed into.
    """
    listener = _COMPLETE_LISTENER.get()
    if listener is not None:
        listener(folder)
