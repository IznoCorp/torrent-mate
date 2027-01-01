"""Invented playbacks, as the Plex client reads them."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from personalscraper.api.plex_playback import PlexSession

_ONE = PlexSession(
    session_key="1",
    rating_key="901",
    session_id="abc",
    kind="episode",
    title="The second",
    show_title="A show",
    show_key="900",
    season=1,
    episode=2,
    year=2001,
    position_ms=0,
    duration_ms=1_000_000,
    state="playing",
    account_id=7,
    account_name="someone",
    player_id="tv-1",
    player_name="Living room",
    product="Plex for Apple TV",
    platform="tvOS",
    version="9.0",
    local=True,
    delivery="direct",
    reason=None,
    resolution_to=None,
    kbps=4000,
)


def session(**changed: Any) -> PlexSession:
    """One playback, with what a test changes of it."""
    return replace(_ONE, **changed)
