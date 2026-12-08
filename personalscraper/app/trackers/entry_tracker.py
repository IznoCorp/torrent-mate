"""The tracker a client entry runs on, as ``app/`` reads it.

The resolver and its tables are the acquisition engine's
(:mod:`personalscraper.acquire.entry_tracker`), which reads an origin torrent's tracker by the same rule.
"""

from __future__ import annotations

from personalscraper.acquire.entry_tracker import TRACKER_BASE_URLS, EntryTracker

__all__ = ["TRACKER_BASE_URLS", "EntryTracker"]
