"""A request whose stored criteria cannot be read: said, and asked again.

A request's choices are two texts of the store: its own (``wanted.criteria_json``) and its follow's profile
(``followed_series.quality_profile_json``). One that no longer decodes stops every search of the request: the
passes leave it in the queue, its card says so, and asking a search again writes ordinary choices in its place.
"""

from __future__ import annotations

import json
from dataclasses import replace
from typing import TYPE_CHECKING, Final

from personalscraper.acquire.desired import (
    HeldCopy,
    SourceCriteria,
    quality_profile_from_json,
    source_criteria_from_json,
    source_criteria_to_json,
)
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.domain import FollowedSeries, WantedItem

log = get_logger("acquire.stored_criteria")

#: The log says a row once in this long.
SAID_EVERY_S: Final = 3600
#: What decoding a damaged text raises: no JSON, a value of no known word, a text that is no object.
_DAMAGED: Final = (ValueError, TypeError, AttributeError, KeyError)
#: The statuses of a request still waiting on a search or a grab.
OPEN_STATUSES: Final = ("pending", "searching", "available")


def _criteria_unreadable(blob: str | None) -> bool:
    """Whether a request's own stored criteria fail to decode.

    Args:
        blob: Its ``criteria_json``.

    Returns:
        True when they do.
    """
    try:
        source_criteria_from_json(blob)
    except _DAMAGED:
        return True
    return False


def _profile_unreadable(blob: str | None) -> bool:
    """Whether a follow's stored profile fails to decode.

    Args:
        blob: Its ``quality_profile_json``.

    Returns:
        True when it does.
    """
    try:
        quality_profile_from_json(blob)
    except _DAMAGED:
        return True
    return False


def taken_by_episodes(blob: str | None) -> bool:
    """Whether a closed season's criteria say it was taken episode by episode.

    Args:
        blob: Its ``criteria_json``.

    Returns:
        What they say; True where they cannot be read, so nothing is reopened on a guess.
    """
    try:
        return source_criteria_from_json(blob).by_episodes
    except _DAMAGED:
        return True


def unreadable(item: WantedItem, follow: FollowedSeries | None) -> bool:
    """Whether a waiting request cannot be searched: its criteria, or its follow's profile, do not decode.

    Args:
        item: The wanted row.
        follow: Its follow's row, if read.

    Returns:
        True for a row waiting, holding no torrent, that no pass can search.
    """
    if item.status not in OPEN_STATUSES or item.grabbed_hash is not None:
        return False
    return _criteria_unreadable(item.criteria_json) or (
        follow is not None and _profile_unreadable(follow.quality_profile_json)
    )


def left_in_queue(store: AcquireStore, item: WantedItem, follow: FollowedSeries | None, now: int) -> bool:
    """Put a request a pass cannot read back in the queue, its log line said at most once an hour.

    Args:
        store: The acquire store.
        item: The row the pass met.
        follow: Its follow's row, if read.
        now: Epoch seconds of the pass.

    Returns:
        True when the pass must leave the row.
    """
    if item.id is None or not unreadable(item, follow):
        return False
    if item.status != "pending":
        store.wanted.set_status_from(item.id, "pending", expected=item.status)
    if store.wanted.say_unreadable(item.id, now, every=SAID_EVERY_S):
        log.warning("acquire.service.item_bad_criteria_json", wanted_id=item.id)
    return True


def _repaired(blob: str | None) -> str:
    """Ordinary criteria in place of damaged ones, the copy a replacement must beat kept where it still reads.

    Args:
        blob: The damaged ``criteria_json``.

    Returns:
        The criteria to store.
    """
    try:
        held = HeldCopy.from_dict(json.loads(blob or "{}").get("held_copy"))
    except _DAMAGED:
        held = None
    return source_criteria_to_json(replace(SourceCriteria(), held_copy=held))


def repair(store: AcquireStore, followed_id: int) -> bool:
    """Write ordinary choices over the damaged ones of a follow and of its waiting requests.

    Args:
        store: The acquire store, its transaction open.
        followed_id: The follow's row.

    Returns:
        True when the follow's profile was damaged: the caller writes what its requesters ask of it again.
    """
    follow = store.follow.get(followed_id)
    for kind in ("episode", "season", "movie"):
        for item in store.wanted.list_for_followed(followed_id, kind=kind):
            if item.id is not None and item.status in OPEN_STATUSES and _criteria_unreadable(item.criteria_json):
                store.wanted.set_criteria(item.id, _repaired(item.criteria_json))
                log.info("acquire.service.item_criteria_repaired", wanted_id=item.id)
    if follow is None or not _profile_unreadable(follow.quality_profile_json):
        return False
    store.follow.clear_quality_profile(followed_id)
    log.info("acquire.service.profile_repaired", followed_id=followed_id)
    return True
