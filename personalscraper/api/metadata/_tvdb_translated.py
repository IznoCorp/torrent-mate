"""The TVDB episode lists in the client's language, kept for the time of one pass."""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from typing import Any

#: How long a show's list in the client's language is kept, seconds: the time of one pass over its seasons.
_TRANSLATED_TTL_S = 600.0
#: How many shows' lists are kept: a pass reads one show after another.
_TRANSLATED_MAX = 4


class TranslatedLists:
    """The episode lists in the client's language read lately, one per show.

    TVDB's translated list ignores the season asked and answers the whole show: a pass that reads a show season by
    season would read every page of it again for each.
    """

    def __init__(self) -> None:
        """Start empty."""
        self._kept: OrderedDict[int, tuple[list[dict[str, Any]], float]] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, series_id: int) -> list[dict[str, Any]] | None:
        """Return a show's list, when it was read lately.

        Args:
            series_id: TVDB series ID.

        Returns:
            Its episodes, not to be changed; ``None`` when they are to be read.
        """
        with self._lock:
            entry = self._kept.get(series_id)
            return entry[0] if entry is not None and entry[1] > time.monotonic() else None

    def put(self, series_id: int, episodes: list[dict[str, Any]]) -> None:
        """Keep a show's list, dropping the oldest one past :data:`_TRANSLATED_MAX`.

        Args:
            series_id: TVDB series ID.
            episodes: Every episode of the show.
        """
        with self._lock:
            self._kept[series_id] = (episodes, time.monotonic() + _TRANSLATED_TTL_S)
            self._kept.move_to_end(series_id)
            while len(self._kept) > _TRANSLATED_MAX:
                self._kept.popitem(last=False)
