"""Fake videos that say their own length: « 119|the film » is a video of 119 minutes, with no ffprobe."""

from __future__ import annotations

from pathlib import Path

import pytest

__all__ = ["say_lengths", "video"]

_READERS = (
    "personalscraper.scraper._pieces",
    "personalscraper.scraper._root_videos",
    "personalscraper.dispatch._whole",
)


def _said_length(path: Path) -> float | None:
    """Read the length a fake video says.

    Args:
        path: The file.

    Returns:
        Its minutes; ``None`` for a file that says none, as ffprobe on a file it cannot read.
    """
    head = path.read_bytes().split(b"|", 1)[0]
    return float(head) if head.isdigit() and int(head) else None


def say_lengths(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make every reader of a video's length read what the fake one says.

    Args:
        monkeypatch: The patcher.
    """
    for module in _READERS:
        monkeypatch.setattr(f"{module}.video_minutes", _said_length)


def video(minutes: int, words: str) -> bytes:
    """The bytes of a fake video.

    Args:
        minutes: Its length; 0 for one nobody can read.
        words: What tells it from another.

    Returns:
        Them.
    """
    return f"{minutes}|{words}".encode()
