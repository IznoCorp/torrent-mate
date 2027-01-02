"""The changes of a play queue that take several requests: stop after this item, and putting an order back.

Plex has no such command, so both are made of additions, removals and moves. Each takes a queue just read and
raises ``remote.not_accepted`` at the first request Plex does not answer with the queue. Only a window of the
queue is read at a time (100 items): a longer one is cut window by window, and neither put in order nor added to in
its middle, since what is not read would be lost. None of this was tried on a device.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from personalscraper.api.plex_remote import PlexQueue, PlexQueueItem, PlexRemote
from personalscraper.app.errors import AppBadRequest, AppConflict, RefusalCode
from personalscraper.app.store.store import AppStore

__all__ = ["Held", "add_item", "change_one", "held_of", "move_stop", "put_order", "stop_after"]

#: Windows of a queue cut before giving up.
_ROUNDS: Final = 30


@dataclass(frozen=True, slots=True)
class Held:
    """What « stop after this one » took out of a queue.

    Attributes:
        queue_id: The queue.
        item_id: The item it stops after.
        keys: What followed, in order.
    """

    queue_id: int
    item_id: int
    keys: tuple[str, ...]


def held_of(store: AppStore, device_id: int) -> Held | None:
    """Read what is held for a device.

    Args:
        store: The environment's ``app.db``.
        device_id: The device.

    Returns:
        It, or ``None``.
    """
    stored = store.playback.held_queue(device_id)
    if stored is None:
        return None
    found = json.loads(stored)
    return Held(found["queue"], found["item"], tuple(found["keys"]))


def _keep(store: AppStore, device_id: int, held: Held | None) -> None:
    """Write what is held for a device.

    Args:
        store: The environment's ``app.db``.
        device_id: The device.
        held: It; ``None`` to forget.
    """
    written = None if held is None else json.dumps({"queue": held.queue_id, "item": held.item_id, "keys": held.keys})
    with store.immediate():
        store.playback.hold_queue(device_id, written)


def changed_or_refused(queue: PlexQueue | None) -> PlexQueue:
    """Give the queue a change answered.

    Args:
        queue: What Plex answered.

    Returns:
        It.

    Raises:
        AppConflict: ``remote.not_accepted`` without one.
    """
    if queue is None:
        raise AppConflict("Plex did not change the queue.", code=RefusalCode.REMOTE_NOT_ACCEPTED)
    return queue


def _read_whole(queue: PlexQueue) -> None:
    """Refuse a change that needs every place of a queue read in part, before its first write.

    Args:
        queue: The queue as just read.

    Raises:
        AppConflict: ``remote.not_accepted``.
    """
    if not queue.whole:
        raise AppConflict("The queue is too long for this change.", code=RefusalCode.REMOTE_NOT_ACCEPTED)


def add_item(remote: PlexRemote, machine_id: str, queue: PlexQueue, key: str, *, after: int | None) -> None:
    """Add an item at a queue's end, or behind a place.

    Args:
        remote: What changes the queue.
        machine_id: Plex's identifier of the device.
        queue: The queue as just read.
        key: The item.
        after: The place it goes behind; ``None`` for the end.

    Raises:
        AppConflict: ``remote.not_accepted``.
    """
    if after is not None:
        _read_whole(queue)
    before = {one.item_id for one in queue.items}
    added = changed_or_refused(remote.queue_add(machine_id, queue.queue_id, [key]))
    new = next((one.item_id for one in added.items if one.item_id not in before), None)
    if after is not None and new is not None:
        changed_or_refused(remote.queue_move(machine_id, queue.queue_id, new, after))


def change_one(
    remote: PlexRemote,
    machine_id: str,
    queue: PlexQueue,
    act: str,
    place: int | None,
    behind: int | None,
) -> None:
    """Remove a place, move it, or shuffle the queue.

    Args:
        remote: What changes the queue.
        machine_id: Plex's identifier of the device.
        queue: The queue as just read.
        act: ``remove``, ``move`` or ``shuffle``.
        place: The place removed or moved.
        behind: The place it goes behind; ``None`` for the head.

    Raises:
        AppBadRequest: ``request.invalid`` when the act lacks what it is done on.
        AppConflict: ``remote.not_accepted``.
    """
    if act == "remove" and place is not None:
        changed_or_refused(remote.queue_remove(machine_id, queue.queue_id, place))
    elif act == "move" and place is not None:
        changed_or_refused(remote.queue_move(machine_id, queue.queue_id, place, behind))
    elif act == "shuffle":
        changed_or_refused(remote.queue_shuffle(machine_id, queue.queue_id, not queue.shuffled))
    else:
        raise AppBadRequest("The act lacks what it is done on.", code=RefusalCode.REQUEST_INVALID)


def _split(queue: PlexQueue, current: int | None) -> tuple[list[PlexQueueItem], list[PlexQueueItem]]:
    """Split a queue at the item playing.

    Args:
        queue: The queue.
        current: The place played.

    Returns:
        Those up to it, itself included, and those after.

    Raises:
        AppConflict: ``remote.moved`` when the item playing is not in it.
    """
    for number, one in enumerate(queue.items):
        if one.item_id == current:
            return list(queue.items[: number + 1]), list(queue.items[number + 1 :])
    raise AppConflict("The queue has changed.", code=RefusalCode.REMOTE_MOVED)


def stop_after(
    store: AppStore,
    remote: PlexRemote,
    device_id: int,
    machine_id: str,
    queue: PlexQueue,
    current: int | None,
    *,
    on: bool,
) -> None:
    """Take out what follows the item playing and keep it, or put it back.

    Args:
        store: The environment's ``app.db``.
        remote: What changes the queue.
        device_id: The device.
        machine_id: Plex's identifier of it.
        queue: The queue as just read.
        current: The place played.
        on: Stop after this item; false to go on.

    Raises:
        AppConflict: ``remote.moved``, ``remote.not_accepted``.
    """
    held = held_of(store, device_id)
    if held is not None and held.queue_id != queue.queue_id:
        held = None
    if not on:
        if held is not None and held.keys:
            changed_or_refused(remote.queue_add(machine_id, queue.queue_id, held.keys))
        _keep(store, device_id, None)
        return
    head, after = _split(queue, current)
    cut: list[str] = []
    earlier = () if held is None else held.keys
    try:
        for _ in range(_ROUNDS):
            if not after:
                break
            left = queue
            for one in after:
                left = changed_or_refused(remote.queue_remove(machine_id, queue.queue_id, one.item_id))
                cut.append(one.rating_key)
            after = _split(left, current)[1]
    finally:
        # Written even when a removal fails: what was taken out can be put back.
        _keep(store, device_id, Held(queue.queue_id, head[-1].item_id, (*cut, *earlier)))


def move_stop(store: AppStore, remote: PlexRemote, device_id: int, machine_id: str, queue_id: int) -> None:
    """After a change of a cut queue, have the playback stop after its new last item.

    An item added behind the one it stops after would play on while the screen says it stops.

    Args:
        store: The environment's ``app.db``.
        remote: What reads the queue.
        device_id: The device.
        machine_id: Plex's identifier of it.
        queue_id: The queue changed.
    """
    held = held_of(store, device_id)
    if held is None or held.queue_id != queue_id:
        return
    left = remote.queue(machine_id, queue_id)
    if left is not None and left.items:
        _keep(store, device_id, Held(queue_id, left.items[-1].item_id, held.keys))


def put_order(
    remote: PlexRemote,
    machine_id: str,
    queue: PlexQueue,
    current: int | None,
    wanted: Sequence[str],
    *,
    name_of: Callable[[int], str],
    known: Mapping[str, str],
) -> None:
    """Make what follows the item playing be what is named, in that order.

    Args:
        remote: What changes the queue.
        machine_id: Plex's identifier of the device.
        queue: The queue as just read.
        current: The place played.
        wanted: The names, as a screen read them; those up to the item playing are ignored.
        name_of: Names a place.
        known: Name → item, for a place no longer in the queue.

    Raises:
        AppConflict: ``remote.moved`` for a name never read, ``remote.not_accepted``.
    """
    _read_whole(queue)
    head, after = _split(queue, current)
    before = {name_of(one.item_id) for one in head}
    names = [name for name in dict.fromkeys(wanted) if name not in before]
    places = {name_of(one.item_id): one.item_id for one in after}
    if any(name not in places and name not in known for name in names):
        raise AppConflict("The queue has changed.", code=RefusalCode.REMOTE_MOVED)
    for name, place in places.items():
        if name not in names:
            changed_or_refused(remote.queue_remove(machine_id, queue.queue_id, place))
    seen = {one.item_id for one in queue.items}
    for name in names:
        if name in places:
            continue
        added = changed_or_refused(remote.queue_add(machine_id, queue.queue_id, [known[name]]))
        places[name] = next((one.item_id for one in added.items if one.item_id not in seen), 0)
        seen |= {one.item_id for one in added.items}
    behind = head[-1].item_id
    for name in names:
        changed_or_refused(remote.queue_move(machine_id, queue.queue_id, places[name], behind))
        behind = places[name]
