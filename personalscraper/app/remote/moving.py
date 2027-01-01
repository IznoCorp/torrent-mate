"""Starting a list of items on a device, and getting it to the next or the previous one, whatever the way.

A way is the device's own ``skipNext``, a jump in its queue, or a new queue started at the neighbouring episode;
when a device refuses one, the next is tried. Previous is always the previous item: ``skipPrevious``, which may
restart the current one, is never sent. None of this was tried on a device.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from personalscraper.api.plex_playback import PlexPlayer
from personalscraper.api.plex_remote import PlexQueue, PlexQueueItem, PlexRemote, PlexTimeline, Sent
from personalscraper.app.errors import AppConflict, RefusalCode
from personalscraper.app.playback.shelf import PlexShelf

__all__ = ["Way", "move", "start", "way_to"]


@dataclass(frozen=True, slots=True)
class Way:
    """How to get to a neighbouring item.

    Attributes:
        command: ``skipNext``, when the device takes it.
        item: The queue's place, when there is one.
        keys: What can be started instead, from the neighbour on.
    """

    command: str | None = None
    item: PlexQueueItem | None = None
    keys: tuple[str, ...] = ()


def _neighbours(shelf: PlexShelf | None, line: PlexTimeline, step: int) -> tuple[str, ...]:
    """Give the episodes from the one after, or before, that playing; specials are among themselves.

    Args:
        shelf: Finds episodes in Plex.
        line: What plays.
        step: 1 or -1.

    Returns:
        Their keys; none for a film, at an end, or when Plex does not say.
    """
    medium = None if shelf is None else shelf.medium(line.rating_key)
    if shelf is None or medium is None or medium.kind != "episode" or not medium.show_key:
        return ()
    alike = [one for one in shelf.episodes(medium.show_key) or [] if bool(one.season) == bool(medium.season)]
    place = next((number for number, one in enumerate(alike) if one.rating_key == line.rating_key), None)
    if place is None or not 0 <= place + step < len(alike):
        return ()
    return tuple(one.rating_key for one in alike[place + step :])


def way_to(shelf: PlexShelf | None, line: PlexTimeline, queue: PlexQueue | None, *, step: int) -> Way | None:
    """Say how to get to the item after or before the one playing.

    Args:
        shelf: Finds episodes in Plex.
        line: What the device plays.
        queue: Its queue, when it could be read.
        step: 1 for the next, -1 for the previous.

    Returns:
        The way; ``None`` at an end, or when the device takes nothing.
    """
    if not line.controllable:
        return None
    skips = step > 0 and "skipNext" in line.controllable
    keys = _neighbours(shelf, line, step)
    if queue is not None:
        place = next((number for number, one in enumerate(queue.items) if one.item_id == line.queue_item_id), None)
        if place is not None and 0 <= place + step < len(queue.items):
            return Way("skipNext" if skips else None, queue.items[place + step], keys)
    if keys:
        return Way(keys=keys)
    # A queue that could not be read is left to the device.
    return Way("skipNext") if skips and queue is None else None


def move(remote: PlexRemote, machine_id: str, player: PlexPlayer, way: Way) -> Sent:
    """Get a device to a neighbouring item, the next way tried when one is refused.

    Args:
        remote: What acts.
        machine_id: Plex's identifier of the device.
        player: It, as listed.
        way: The way.

    Returns:
        What became of the last request.
    """
    # A command a player does not know is answered « not found »: the next way is tried then too.
    not_done = (Sent.REFUSED, Sent.GONE)
    sent = Sent.REFUSED
    if way.command is not None:
        sent = remote.command(machine_id, way.command)
    if sent in not_done and way.item is not None:
        target = {"key": f"/library/metadata/{way.item.rating_key}", "playQueueItemID": str(way.item.item_id)}
        sent = remote.command(machine_id, "skipTo", target)
    if sent in not_done:
        keys = way.keys or (() if way.item is None else (way.item.rating_key,))
        if keys:
            sent = start(remote, machine_id, player, keys, offset=0)
    return sent


def start(
    remote: PlexRemote,
    machine_id: str,
    player: PlexPlayer,
    keys: Sequence[str],
    *,
    offset: int,
    shuffled: Sequence[str] | None = None,
) -> Sent:
    """Make a queue and tell a device to play it.

    Args:
        remote: What acts.
        machine_id: Plex's identifier of the device.
        player: It, as listed.
        keys: The items, in order.
        offset: Where the first starts, in milliseconds.
        shuffled: The same items as aired, for Plex to shuffle when it takes no order of ours.

    Returns:
        What became of it.

    Raises:
        AppConflict: ``remote.not_accepted`` when Plex made no queue.
    """
    queue = remote.create_queue(machine_id, keys, first=keys[0])
    if queue is None and shuffled is not None:
        queue = remote.create_queue(machine_id, shuffled, shuffle=True)
    if queue is None:
        raise AppConflict("Plex made no queue.", code=RefusalCode.REMOTE_NOT_ACCEPTED)

    def play(at: int) -> Sent:
        return remote.play_media(
            machine_id,
            device_address=player.address,
            rating_key=keys[0],
            queue_id=queue.queue_id,
            offset_ms=at,
        )

    sent = play(offset)
    # An application that takes no start position starts, then is moved there.
    if sent is Sent.REFUSED and offset and (sent := play(0)) is Sent.ACCEPTED:
        remote.command(machine_id, "seekTo", {"offset": str(offset)})
    return sent
