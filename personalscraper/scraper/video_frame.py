"""An image taken from the video itself, for a medium no provider has one of.

The last resort of the images' chain: a film nobody has a poster for is still told apart in a library by what it
shows. The frame is chosen a tenth of the way in, past the opening credits, as the most typical of the ones around it.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Final

from personalscraper.core.image_file import marked_stand_in
from personalscraper.logger import get_logger

__all__ = ["frame_of"]

log = get_logger("scraper.video_frame")

_TIMEOUT_S: Final = 90
#: How far in the frame is looked for: past the logos and the opening credits, before anything the story reveals.
_HOW_FAR: Final = 0.1
#: The frames compared to find a typical one: neither a black one nor a transition.
_COMPARED: Final = 50
#: A poster is two by three, cut out of the middle of the frame; any other image keeps the frame's shape.
_UPRIGHT: Final = "crop=min(iw\\,trunc(ih*2/3)):ih,scale=1000:1500"
_WIDE: Final = "scale=min(1920\\,iw):-2"


def frame_of(video: Path, *, upright: bool) -> bytes | None:
    """Take an image from a video, marked as taken by the application.

    Args:
        video: The video.
        upright: Whether a poster's shape is asked, instead of the video's own.

    Returns:
        A JPEG; ``None`` when the video gives none, or ``ffmpeg`` is not there.
    """
    command = [
        "ffmpeg", "-nostdin", "-v", "error", "-threads", "2",
        "-ss", f"{_duration(video) * _HOW_FAR:.2f}", "-i", str(video),
        "-map", "0:V:0", "-frames:v", "1", "-vf", f"thumbnail={_COMPARED},{_UPRIGHT if upright else _WIDE}",
        "-pix_fmt", "yuvj420p", "-q:v", "3", "-f", "image2pipe", "-c:v", "mjpeg", "-",
    ]  # fmt: skip
    try:
        done = subprocess.run(command, capture_output=True, timeout=_TIMEOUT_S, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        log.warning("video_frame_failed", video=video.name, error=type(exc).__name__)
        return None
    if done.returncode != 0 or not done.stdout:
        log.warning("video_frame_failed", video=video.name, exit_code=done.returncode)
        return None
    return marked_stand_in(done.stdout)


def _duration(video: Path) -> float:
    """How long a video lasts.

    Args:
        video: The video.

    Returns:
        Seconds; ``0`` when it does not say, and the frame is then taken at its start.
    """
    command = ["ffprobe", "-v", "quiet", "-print_format", "json", "-show_entries", "format=duration", str(video)]
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=_TIMEOUT_S, check=False)
        return float(json.loads(done.stdout)["format"]["duration"])
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError):
        return 0.0
