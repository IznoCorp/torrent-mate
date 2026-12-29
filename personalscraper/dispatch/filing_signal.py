"""The signal that a medium is filed, from the move that commits it to whoever must know.

A move is committed before it is over: the copy stands at its destination, then the move removes the
staged folder, and the dispatch runs more work after it. From the commit on, interrupting that work
leaves a medium filed and half gone from the staging, which nothing can resume. A tunnel worker listens
here, to stop letting ``killPipeline`` interrupt it from that instant; a batch run has no listener.

The announcement goes through the context rather than a parameter of every move: the three moves sit
under a strategy table and two entry points that have nothing else to say about it.

The filing is complete later: the move returned, the staged folder removed, and, under a precedence,
what it filed recorded. From then on the medium is never filed again from the staging: the tunnel
runner listens to that second signal, to keep the filed folder on the tunnel before the long work that
follows (the outbox drain, the enrich, the maintenance). Between the two signals the staged folder is
being removed, so the medium may no longer be filed again and nothing says it is filed yet: a tunnel
worker holds the machine's SIGTERM from the first until the folder is saved.

Before the copy, the other way round: a filing may wait an hour for its disk, and a stop asked meanwhile must keep
the medium from being filed at all. Whoever runs the dispatch says how to read that stop
(:func:`stoppable_before_the_copy`), and the filing reads it once its locks are taken, nothing written yet
(:func:`stop_if_asked`).

Between the two, the destination: its locks taken, the filing says where it is about to copy
(:func:`announce_filing_begins`), for whoever must write down what a filing will owe before anything can cut it short.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

__all__ = [
    "FilingStopped",
    "announce_filed",
    "announce_filing_begins",
    "announce_filing_complete",
    "listening_for_complete_filing",
    "listening_for_filed",
    "listening_for_filing_begins",
    "stop_if_asked",
    "stoppable_before_the_copy",
]

_LISTENER: ContextVar[Callable[[], None] | None] = ContextVar("filed_listener", default=None)

_COMPLETE_LISTENER: ContextVar[Callable[[Path], None] | None] = ContextVar("complete_filing_listener", default=None)

_BEGIN_LISTENER: ContextVar[Callable[[str, Path], None] | None] = ContextVar("filing_begin_listener", default=None)

_STOP_ASKED: ContextVar[Callable[[], bool] | None] = ContextVar("filing_stop_asked", default=None)


class FilingStopped(Exception):
    """A stop was asked while the filing waited for its locks: nothing was written, the medium stays staged."""


@contextmanager
def stoppable_before_the_copy(asked: Callable[[], bool]) -> Iterator[None]:
    """Let a filing of the block be stopped until its copy begins.

    Args:
        asked: Whether its stop was asked.

    Yields:
        Once, the reading in place.
    """
    token = _STOP_ASKED.set(asked)
    try:
        yield
    finally:
        _STOP_ASKED.reset(token)


def stop_if_asked() -> None:
    """Stop the filing here when its stop was asked; nothing for a filing no one can stop.

    Raises:
        FilingStopped: The stop was asked.
    """
    asked = _STOP_ASKED.get()
    if asked is not None and asked():
        raise FilingStopped


@contextmanager
def listening_for_filing_begins(listener: Callable[[str, Path], None]) -> Iterator[None]:
    """Have *listener* called before each copy of the block, once its destination is known.

    Args:
        listener: Called with the disk's id and the media folder about to be filed into; what it raises stops the
            filing, nothing being written yet.

    Yields:
        Once, the listener in place.
    """
    token = _BEGIN_LISTENER.set(listener)
    try:
        yield
    finally:
        _BEGIN_LISTENER.reset(token)


def announce_filing_begins(disk: str, folder: Path) -> None:
    """Tell the listener, if there is one, that a medium is about to be filed.

    Args:
        disk: The id of the disk.
        folder: The media folder it is filed into.
    """
    listener = _BEGIN_LISTENER.get()
    if listener is not None:
        listener(disk, folder)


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
            and must raise no ``Exception``, the medium being filed whatever it does (a stop the
            worker held, a ``BaseException``, may leave it).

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
