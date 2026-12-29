"""The pause every trailer takes once YouTube refuses the machine.

« Sign in to confirm you're not a bot » is said to the machine's address, whatever the video: the next
video is refused too, and asking on only makes the refusal last. So the first refusal stops them all, for
a quarter of an hour, then longer if YouTube still refuses; the first trailer that comes ends it. The
media met meanwhile were not tried: their attempts are not spent. Nothing here, nor anywhere else, tries
to pass as someone else.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final

from personalscraper.core.json_ttl_cache import JsonTTLCache
from personalscraper.logger import get_logger

log = get_logger(__name__)

#: How long each refusal in a row pauses the trailers; the last repeats.
_LADDER: Final = (timedelta(minutes=15), timedelta(hours=1), timedelta(hours=6), timedelta(hours=24))

#: How long after a pause its rank is remembered: a refusal met later starts the ladder again.
_MEMORY: Final = timedelta(days=2)

_KEY: Final = "pause"


class YoutubePause:
    """The pause of one environment, kept in a file: each medium's trailer runs in a process of its own."""

    def __init__(self, path: Path) -> None:
        """Keep where the pause is written.

        Args:
            path: The file; it is made at the first refusal.
        """
        self._file = JsonTTLCache(path)

    def _read(self) -> tuple[int, datetime] | None:
        """The rank of the last refusal and the end of its pause, or ``None`` when none is remembered."""
        entry = self._file.get(_KEY)
        if not isinstance(entry, dict):
            return None
        try:
            return int(entry["refusals"]), datetime.fromisoformat(entry["until"])
        except (TypeError, KeyError, ValueError):
            return None

    def until(self) -> datetime | None:
        """When YouTube may be asked again, or ``None`` when it may be now."""
        kept = self._read()
        return kept[1] if kept is not None and datetime.now(UTC) < kept[1] else None

    def refused(self) -> datetime:
        """Pause the trailers: YouTube refused the machine.

        A refusal met while a pause runs (a download started before it) does not lengthen it.

        Returns:
            When YouTube may be asked again.
        """
        if (running := self.until()) is not None:
            return running
        kept = self._read()
        refusals = 1 if kept is None else kept[0] + 1
        lasts = _LADDER[min(refusals, len(_LADDER)) - 1]
        until = datetime.now(UTC) + lasts
        value = {"refusals": refusals, "until": until.isoformat()}
        self._file.set(_KEY, value, ttl_seconds=int((lasts + _MEMORY).total_seconds()))
        log.warning("trailers_paused_by_youtube", until=until.isoformat(), refusals=refusals)
        return until

    def answered(self) -> None:
        """Forget the refusals: YouTube gave a trailer."""
        if self._read() is not None:
            self._file.invalidate(_KEY)
