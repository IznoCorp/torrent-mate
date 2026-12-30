"""How long a video is, read from its own file."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Final

from personalscraper.logger import get_logger

__all__ = ["video_minutes"]

log = get_logger("video_length")

#: A header read, on a disk that may have to spin up.
_TIMEOUT_SECONDS: Final = 30


def video_minutes(video: Path) -> float | None:
    """Read a video's length with ffprobe.

    Args:
        video: The file.

    Returns:
        Its length in minutes; ``None`` when nothing could read one, which is never taken for « short ».
    """
    command = ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(video)]
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=_TIMEOUT_SECONDS)
        seconds = float(done.stdout.strip()) if done.returncode == 0 else 0.0
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        log.warning("video_length_unread", path=str(video), error=str(exc))
        return None
    if seconds <= 0:
        log.warning("video_length_unread", path=str(video), error=done.stderr.strip()[:200])
        return None
    return seconds / 60
