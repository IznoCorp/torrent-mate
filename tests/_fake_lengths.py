"""Fake videos that say their own length: « 119|the film » is a video of 119 minutes, with no ffprobe."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Final

from personalscraper.dispatch._item import _covered_episodes

__all__ = ["BROKEN", "UNKNOWN", "fake_ffprobe", "video"]

#: The length of a file that is no readable video, and that of one nothing could measure (no ffprobe, a slow disk).
BROKEN: Final = 0
UNKNOWN: Final = -1
#: The length of a file of a test that says none: every one is a whole video, as long as the others, a double twice it.
_ANY_LENGTH: Final = 100
_SAID_RE: Final = re.compile(rb"(-?\d+)(?:/(\d+))?\|")


def video(minutes: int, words: str, *, stops_at: int | None = None) -> bytes:
    """The bytes of a fake video.

    Args:
        minutes: The length it announces, or :data:`BROKEN`, or :data:`UNKNOWN`.
        words: What tells it from another.
        stops_at: The minute it stops at, when it does not go to its end.

    Returns:
        Them.
    """
    return f"{minutes}{'' if stops_at is None else f'/{stops_at}'}|{words}".encode()


def fake_ffprobe(path: Path, *question: str) -> str | None:
    """Answer as ffprobe would of a fake video (:func:`personalscraper.core.video_length._ask`).

    Args:
        path: The file.
        question: What is asked: its length, or its last pictures.

    Returns:
        The answer, in seconds; empty for a broken file, ``None`` when nothing could tell.
    """
    with path.open("rb") as file:
        said = _SAID_RE.match(file.read(32))
    minutes = int(said[1]) if said else _ANY_LENGTH * max(1, len(_covered_episodes(path.name) or ()))
    if minutes <= 0:
        return "" if minutes == BROKEN else None
    if "json" in question:
        return "{}"  # it says nothing of its tracks
    if said and said[2] and "-read_intervals" in question:
        minutes = int(said[2])
    return f"{minutes * 60}\n"
