"""Who asked for a medium the dispatch filed: the accounts its arrival is told to.

An account that reads only its own cards is told only its own arrivals (product intent, §17): the push of a
filing follows the rule its card follows. The lookup is by provider id, within the medium's kind, in
``acquire.db``. A better copy of a film already held is told only to who asked for it (:func:`better_copy_of`).
"""

from __future__ import annotations

from collections.abc import Callable, Collection
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final

from personalscraper.acquire.desired import Resolution, source_criteria_from_json
from personalscraper.acquire.held_copy import resolution_named
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire.domain import FollowKind
    from personalscraper.acquire.store import ConcreteAcquireStore
    from personalscraper.app.store.store import AppStore
    from personalscraper.core.identity import MediaRef

__all__ = ["BetterCopy", "askers_of", "better_copy_of"]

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


@dataclass(frozen=True)
class BetterCopy:
    """The better copy of a held film that was asked for and is now filed.

    Attributes:
        accounts: Who asked for it.
        quality: Its resolution (``"2160p"``) when it is known to be above the former copy's; ``None`` when the gain is
            elsewhere (its source), or when either resolution is unknown.
    """

    accounts: frozenset[str]
    quality: str | None


def better_copy_of(
    open_store: Callable[[], ConcreteAcquireStore], app_store: AppStore, media_ref: MediaRef | None, folder: Path
) -> BetterCopy | None:
    """The replacement whose release was just filed in a film's folder, and who asked for it.

    Read from the want itself, never from the follow's replacement flag: the sweep may lower the flag as soon as the
    release is filed. The want's release must be the LAST one filed there, so a copy added by hand since is told to
    nobody.

    Args:
        open_store: Builds an acquire store of this call's own, closed here.
        app_store: The environment's ``app.db``, for the rights of who asked.
        media_ref: The film's provider ids; ``None`` when the filing names none.
        folder: The library folder it was filed in.

    Returns:
        It; ``None`` when nobody asked for what was filed, or when the store cannot be read (logged).
    """
    from personalscraper.app.acquisition.follow_repository import (  # noqa: PLC0415 — every command imports this module
        requester_of,
    )
    from personalscraper.app.acquisition.follows import account_rights  # noqa: PLC0415 — idem
    from personalscraper.app.acquisition.replacement import already_asks  # noqa: PLC0415 — idem

    if media_ref is None:
        return None
    try:
        with closing(open_store()) as store:
            filed = store.provenance.release_filed_at(folder)
            if filed is None:
                return None
            for row in store.follow.find_all_by_ref(media_ref, kind="movie"):
                if row.id is None:
                    continue
                for want in store.wanted.list_for_followed(row.id, kind="movie"):
                    former = source_criteria_from_json(want.criteria_json).held_copy
                    taken = store.provenance.by_hash(want.grabbed_hash) if former and want.grabbed_hash else None
                    if former is None or taken is None or taken.release_name != filed:
                        continue
                    held = Resolution.from_token(former.resolution)
                    known = None if held is Resolution.UNKNOWN else held
                    holds = account_rights(app_store)
                    asked = (requester_of(one) for one in store.requesters.list_for(row.id))
                    named = resolution_named(filed)
                    above = known is not None and Resolution.from_token(named) > known
                    return BetterCopy(
                        frozenset(str(one.account_id) for one in asked if already_asks(one, holds, known)),
                        named if above else None,
                    )
    except Exception:  # a side signal: the filing goes on, and a doubt tells nobody
        log.warning("better_copy_askers_unreadable", exc_info=True)
    return None
