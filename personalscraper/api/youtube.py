"""Whether a video is still on YouTube, asked of its public oEmbed address: no key, no account."""

from __future__ import annotations

import time
from collections.abc import Callable
from http import HTTPStatus
from typing import Final

import requests

from personalscraper.logger import get_logger

__all__ = ["VideosGone"]

log = get_logger("api.youtube")

_OEMBED: Final = "https://www.youtube.com/oembed"
#: A sheet waits for the answer: past this it is not known.
_WAIT_S: Final = 2.0
#: How long an answer is kept: a video removed today is no longer offered tomorrow.
_KEPT_S: Final = 86_400.0
#: How many answers are kept; past it they are all asked again.
_KEPT_VIDEOS: Final = 2_000


class VideosGone:
    """Says which videos YouTube no longer has, each asked once a day at most."""

    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        """Start with nothing known.

        Args:
            clock: Seconds, for the age of an answer.
        """
        self._clock = clock
        self._known: dict[str, tuple[float, bool]] = {}

    def __call__(self, key: str) -> bool:
        """Ask whether a video was removed.

        Args:
            key: The video's YouTube key.

        Returns:
            ``True`` only when YouTube answers that it holds no such video. Silence, a refusal or an error says
            nothing of the video, is not kept, and reads ``False``.
        """
        known = self._known.get(key)
        if known is not None and self._clock() - known[0] < _KEPT_S:
            return known[1]
        params = {"url": f"https://www.youtube.com/watch?v={key}", "format": "json"}
        try:
            status = requests.get(_OEMBED, params=params, timeout=_WAIT_S).status_code
        except requests.RequestException as exc:
            log.debug("youtube_video_unread", key=key, error_type=type(exc).__name__)
            return False
        if status not in (HTTPStatus.OK, HTTPStatus.NOT_FOUND):
            log.debug("youtube_video_unread", key=key, status=status)
            return False
        gone = status == HTTPStatus.NOT_FOUND
        if len(self._known) >= _KEPT_VIDEOS:
            self._known.clear()
        self._known[key] = (self._clock(), gone)
        return gone
