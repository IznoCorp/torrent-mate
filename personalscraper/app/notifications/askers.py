"""Who asked for a medium the dispatch filed: the accounts its arrival is told to.

An account that reads only its own cards is told only its own arrivals (product intent, §17): the push of a
filing follows the rule its card follows. The lookup is by provider id, within the medium's kind, in
``acquire.db``.
"""

from __future__ import annotations

from collections.abc import Callable, Collection
from contextlib import closing
from typing import TYPE_CHECKING, Final

from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire.domain import FollowKind
    from personalscraper.acquire.store import ConcreteAcquireStore
    from personalscraper.core.identity import MediaRef

__all__ = ["askers_of"]

log = get_logger("app.notifications.askers")

#: The kinds ``acquire.db`` stores a follow under; any other label looks the id up in both.
_KINDS: Final[dict[str, FollowKind]] = {"movie": "movie", "show": "show"}


def askers_of(
    open_store: Callable[[], ConcreteAcquireStore], media_ref: MediaRef | None, kind: str | None
) -> Collection[str]:
    """The accounts that asked for a medium, standing asks and those its filing closed alike.

    A film's follow is removed once it is acquired, its requesters kept: they are the ones waiting for it. An
    account that withdrew its ask has no requester row left, and is told nothing.

    Args:
        open_store: Builds an acquire store of this call's own, closed here: a connection belongs to the
            thread that opened it.
        media_ref: The medium's provider ids; ``None`` when the filing names none.
        kind: ``movie`` or ``show``, ``None`` when unknown.

    Returns:
        Their ids; empty for a medium nobody asked for, and when the store cannot be read (logged): an arrival
        is then told to fewer accounts, never to one it is not for.
    """
    if media_ref is None:
        return ()
    try:
        with closing(open_store()) as store:
            rows = store.follow.find_all_by_ref(media_ref, kind=_KINDS.get(kind or ""))
            return {
                requester.account_id
                for row in rows
                if row.id is not None
                for requester in store.requesters.list_for(row.id)
            }
    except Exception:  # an unreadable store must not cost the readers of every acquisition their push
        log.warning("arrival_askers_unreadable", exc_info=True)
        return ()
