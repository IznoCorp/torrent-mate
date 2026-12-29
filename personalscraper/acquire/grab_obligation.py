"""The seeding obligation of a grab, written BEFORE its torrent is handed to the client.

A torrent taken from a tracker owes its seeding from its first byte: added with no obligation, nothing
keeps its files from a deletion and its tracker counts a hit-and-run. So the grab writes the obligation
first, with the intent on its request, in one transaction (:func:`reserve`), or takes nothing.

Written first, the row speaks for a torrent that may never come. A mark in ``watch_state`` says so until
the client is known to hold it, and the row then ends one of two ways:

- the add succeeded (:func:`confirm`), or a later reading lists the torrent (the obligation sweep): the
  mark goes, the row is an obligation like any other;
- the client refused the torrent, or two readings apart did not list it (a crash before the add, an add
  whose answer never came): the row is withdrawn (:func:`withdraw`). It is deleted, not released: a
  release says a torrent left the client, and none ever entered it.

Only a marked row is ever withdrawn, and never one a sweep read figures of, one filed, met or broken: a
row this module did not write is never touched.
"""

from __future__ import annotations

import sqlite3
import time
from typing import TYPE_CHECKING, Final

from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.domain import SeedObligation

log = get_logger("acquire.grab_obligation")

#: The namespace of the marks: an obligation written for a torrent not yet known to be in the client.
UNCONFIRMED_ADD: Final = "unconfirmed_add:"


class ObligationUnwritten(Exception):
    """The seeding obligation of a release about to be added could not be written: it must not be added."""


def reserve(store: AcquireStore, row: SeedObligation) -> bool:
    """Write the obligation of a torrent about to be added, marked as not yet known to be in the client.

    Runs inside the caller's transaction, which writes the intent too. A row already standing for the hash
    is left as it is: when an earlier add of the same release left it marked, its mark and its absence
    start again, so that no pass withdraws it under this add.

    Args:
        store: The acquire store.
        row: The obligation, as the one builder makes it.

    Returns:
        ``True`` when this call wrote the row; ``False`` when one already stood.
    """
    info_hash = row.info_hash.lower()
    written = store.seed.add_if_absent(row) is not None
    if written or info_hash in unconfirmed(store):
        store.watch.set_marks(UNCONFIRMED_ADD, {info_hash: time.time()})
    if not written:
        for standing in store.seed.list_active_by_hash(row.info_hash):
            if standing.id is not None and standing.absent_since is not None:
                store.seed.clear_absent(standing.id)
    return written


def unconfirmed(store: AcquireStore) -> dict[str, float]:
    """Return the marks standing now.

    Args:
        store: The acquire store.

    Returns:
        ``{lowercase info-hash: when it was marked}``.
    """
    return store.watch.get_marks(UNCONFIRMED_ADD)


def confirm(store: AcquireStore, *info_hashes: str) -> None:
    """Drop the marks of torrents the client holds: their rows are obligations like any other.

    A mark that cannot be dropped now is dropped by the next obligation sweep, which reads the torrent.

    Args:
        store: The acquire store.
        *info_hashes: Their info-hashes.
    """
    try:
        store.watch.set_marks(UNCONFIRMED_ADD, {}, delete={h.lower() for h in info_hashes})
    except sqlite3.Error as exc:
        log.warning("acquire.grab_obligation.mark_not_dropped", info_hashes=sorted(info_hashes), error=str(exc))


def withdraw(store: AcquireStore, info_hash: str, marked_at: float | None = None) -> bool:
    """Delete the obligation written for a torrent that never entered the client, and its mark.

    Args:
        store: The acquire store.
        info_hash: The torrent's info-hash.
        marked_at: The mark the caller judged on; another one standing now is a newer add of the same
            release, and nothing is withdrawn. ``None`` for the grab that wrote it itself.

    Returns:
        Whether a row was withdrawn.
    """
    key = info_hash.lower()
    with store.transaction():
        mark = unconfirmed(store).get(key)
        if mark is None or (marked_at is not None and mark != marked_at):
            return False
        withdrawn = store.seed.withdraw_unadded(key) > 0
        store.watch.set_marks(UNCONFIRMED_ADD, {}, delete={key})
    if withdrawn:
        log.info("acquire.grab_obligation.withdrawn", info_hash=key, reason="never-added")
    return withdrawn


__all__ = ["UNCONFIRMED_ADD", "ObligationUnwritten", "confirm", "reserve", "unconfirmed", "withdraw"]
