"""How many of the last trailers came, so that a downloader YouTube has outgrown is seen at once.

yt-dlp ages: YouTube changes, and an old release is refused more and more, one medium at a time, each
refusal looking like that medium's own. Together they say it. When most of the last days' trailers were
refused, one ERROR line a day tells it: the health check reads the log's errors, reports them on its run
and pushes them.
"""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final

from personalscraper.core.json_ttl_cache import JsonTTLCache
from personalscraper.logger import get_logger

log = get_logger(__name__)

#: What the rate is read on: the media tried in these days, at least so many, at most so many.
_WINDOW: Final = timedelta(days=7)
_LEAST: Final = 8
_KEPT: Final = 40

#: Under this share of trailers that came, it is told; and once told, not again for this long.
_FLOOR: Final = 0.6
_TOLD_FOR: Final = timedelta(days=1)

_OUTCOMES: Final = "outcomes"
_TOLD: Final = "told"

#: What the outcome of a trailer that came is.
_CAME: Final = "came"


class DownloadTally:
    """The last outcomes of one environment, kept in a file: each trailer runs in a process of its own."""

    def __init__(self, path: Path) -> None:
        """Keep where the outcomes are written.

        Args:
            path: The file; it is made at the first outcome.
        """
        self._file = JsonTTLCache(path)

    def came(self) -> None:
        """A medium's trailer came."""
        self._add(_CAME)

    def refused(self, cause: str) -> None:
        """Every address of a medium failed, though it has some; tell it when most media end so.

        Args:
            cause: The last address's failure, as the downloader names it.
        """
        outcomes = self._add(cause)
        came = sum(outcome == _CAME for outcome in outcomes)
        if len(outcomes) < _LEAST or came >= _FLOOR * len(outcomes) or self._file.get(_TOLD) is not None:
            return
        self._file.set(_TOLD, True, ttl_seconds=int(_TOLD_FOR.total_seconds()))
        log.error(
            "trailers_mostly_refused",
            came=came,
            tried=len(outcomes),
            causes=dict(Counter(outcome for outcome in outcomes if outcome != _CAME)),
            hint="yt-dlp may be out of date: merge its update, or look at its log lines",
        )

    def _add(self, outcome: str) -> list[str]:
        """Write one outcome down.

        Args:
            outcome: The outcome.

        Returns:
            Those of the last days, this one included.
        """
        now = datetime.now(UTC)
        held = self._file.get(_OUTCOMES)
        since = (now - _WINDOW).isoformat()
        kept = [entry for entry in held if entry[0] >= since] if isinstance(held, list) else []
        kept = [*kept, [now.isoformat(), outcome]][-_KEPT:]
        self._file.set(_OUTCOMES, kept, ttl_seconds=int(_WINDOW.total_seconds()))
        return [entry[1] for entry in kept]
