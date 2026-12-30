"""The domain event of what the filed media still miss: one try was made.

Ids and codes only, no text (E9). Registered by being imported, which ``personalscraper.app.services`` does.
"""

from __future__ import annotations

from dataclasses import dataclass

from personalscraper.core.event_bus import Event


@dataclass(frozen=True, kw_only=True)
class OwedTried(Event):
    """The retry asked again for one thing a filed medium misses, and what it gave is recorded.

    Attributes:
        medium: The medium's key, ``"<movie|tvshow>:<provider>:<id>"``.
        kind: What was asked for (``trailer``, ``poster``…).
        outcome: What the try gave.
    """

    medium: str
    kind: str
    outcome: str


__all__ = ["OwedTried"]
