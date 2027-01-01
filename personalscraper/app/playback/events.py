"""The domain events of the playback: they say that something moved, and carry nothing of what.

A page reads again what it may see. Registered by being imported, which ``personalscraper.app.services`` does.
"""

from __future__ import annotations

from dataclasses import dataclass

from personalscraper.core.event_bus import Event


@dataclass(frozen=True, kw_only=True)
class PlaybackChanged(Event):
    """A playback started, ended, paused, resumed, changed item or delivery, or jumped."""


@dataclass(frozen=True, kw_only=True)
class ViewingRecorded(Event):
    """A viewing was closed, or the history's catch-up wrote some."""


__all__ = ["PlaybackChanged", "RemoteMoved", "ViewingRecorded"]


@dataclass(frozen=True, kw_only=True)
class RemoteMoved(Event):
    """A device was listed or went, a command was taken, or a queue changed."""
