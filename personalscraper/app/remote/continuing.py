"""« Continue on… »: what a playback is, read just before another player starts it, and the wait for it to play.

The new player starts first; the old one is ended only once the new one is seen playing the medium. None of this was
tried on a device.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final

from personalscraper.api.plex_playback import PlexSession
from personalscraper.api.plex_remote import PlexRemote, PlexTimeline, Sent

__all__ = ["Carried", "carried", "seen_playing"]

#: Askings of the new player, and the seconds between two.
_TRIES: Final = 15
_PAUSE_S: Final = 1.0
#: Seconds after which it is no longer waited for, however slow each answer was.
_DEADLINE_S: Final = 20.0


@dataclass(frozen=True, slots=True)
class Carried:
    """What goes from one player to another.

    Attributes:
        keys: The item playing, then what follows in its queue.
        position_ms: Where it is.
        audio_id: The audio stream played; ``None`` when not known.
        subtitle_id: The subtitle stream shown, 0 for none; ``None`` when not known.
    """

    keys: tuple[str, ...]
    position_ms: int
    audio_id: int | None
    subtitle_id: int | None


def carried(
    remote: PlexRemote, machine_id: str, line: PlexTimeline | None, session: PlexSession | None, *, most: int
) -> Carried:
    """Read what a playback is, from the player itself where it says, else from the server.

    Args:
        remote: What asks.
        machine_id: The player's identifier.
        line: What it says it plays, for a player that is commanded.
        session: What the server says plays on it.
        most: The most items taken along.

    Returns:
        It; one of ``line`` and ``session`` is given.
    """
    if line is None:
        assert session is not None, "a playback is read from its player or from the server"
        return Carried((session.rating_key,), session.position_ms, session.audio_id, session.subtitle_id)
    keys = [line.rating_key]
    queue = None if line.queue_id is None else remote.queue(machine_id, line.queue_id)
    if queue is not None:
        here = next((number for number, one in enumerate(queue.items) if one.item_id == line.queue_item_id), None)
        if here is not None:
            keys += [one.rating_key for one in queue.items[here + 1 :]]
    return Carried(tuple(keys[:most]), line.position_ms, line.audio_id, line.subtitle_id)


def seen_playing(
    remote: PlexRemote,
    machine_id: str,
    rating_key: str,
    before: PlexTimeline | None,
    *,
    sleep: Callable[[float], None],
) -> PlexTimeline | None:
    """Wait, a bounded time, for a player to say it plays an item.

    Args:
        remote: What asks.
        machine_id: The player's identifier.
        rating_key: The item.
        before: What it said before the start: the same item in the same queue is not the start.
        sleep: Waits between two askings.

    Returns:
        What it then says; ``None`` when it was never seen playing the item.
    """
    end = time.monotonic() + _DEADLINE_S
    for _ in range(_TRIES):
        sleep(_PAUSE_S)
        sent, line = remote.timeline(machine_id)
        if sent is Sent.ACCEPTED and line is not None and line.rating_key == rating_key and line.state == "playing":
            if before is None or (before.rating_key, before.queue_id) != (rating_key, line.queue_id):
                return line
        if time.monotonic() >= end:
            break
    return None
