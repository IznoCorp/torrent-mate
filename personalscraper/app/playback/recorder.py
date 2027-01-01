"""Playback ticks in, viewings out. Pure: no clock, no store, no server.

A tick is what ``/status/sessions`` said at one instant. A session seen for the first time opens a viewing; a
new item in it closes that one and opens another; a session gone closes it. Time watched grows only while it
plays, by the clock between two ticks, :data:`GAP_S` at most.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from typing import Final

from personalscraper.api.plex_playback import PlexSession

__all__ = ["GAP_S", "RECORDED_KINDS", "SAVE_S", "Live", "Recorder", "Tick"]

#: The most a gap between two ticks adds to the time watched, in seconds.
GAP_S: Final = 30.0
#: How long a viewing goes unsaved at most, in seconds.
SAVE_S: Final = 60.0
#: A move of the position this far from where the clock put it is a jump, in seconds.
_JUMP_S: Final = 15.0
#: What is recorded: neither trailers, music nor live television.
RECORDED_KINDS: Final = frozenset({"movie", "episode"})
#: The server's own default, when it did not say.
_THRESHOLD_PCT: Final = 90


@dataclass(eq=False)
class Live:
    """One playback being recorded.

    Attributes:
        session: What was last heard of it.
        started_at: When it was first heard.
        ticked_at: When it was last heard.
        saved_at: When it was last to be saved.
        watched_s: Seconds watched.
        finished: Whether it reached the threshold.
        viewing_id: Its row, once written.
    """

    session: PlexSession
    started_at: float
    ticked_at: float
    saved_at: float
    watched_s: float = 0.0
    finished: bool = False
    viewing_id: int | None = None


@dataclass
class Tick:
    """What one tick did.

    Attributes:
        opened: Viewings to write.
        saved: Viewings to update, those opened left out.
        closed: Viewings that ended; ``ticked_at`` is when.
        changed: Whether anything a page shows moved otherwise than by the clock.
    """

    opened: list[Live] = field(default_factory=list)
    saved: list[Live] = field(default_factory=list)
    closed: list[Live] = field(default_factory=list)
    changed: bool = False


class Recorder:
    """The playbacks being recorded, by session."""

    def __init__(self, threshold_pct: int | None = None) -> None:
        """Start with nothing playing.

        Args:
            threshold_pct: The server's percentage at which a video is watched.
        """
        self.threshold_pct = threshold_pct or _THRESHOLD_PCT
        self.live: dict[str, Live] = {}

    def snapshot(self) -> dict[str, Live]:
        """Copy what is being recorded, to come back to it if what a tick says cannot be written.

        Returns:
            The playbacks by session, each a copy.
        """
        return {key: replace(live) for key, live in self.live.items()}

    def restore(self, snapshot: dict[str, Live]) -> None:
        """Forget what was taken in since a :meth:`snapshot`.

        Args:
            snapshot: What it returned.
        """
        self.live = snapshot

    def tick(self, now: float, sessions: Sequence[PlexSession]) -> Tick:
        """Take in what plays at an instant.

        Args:
            now: Epoch seconds.
            sessions: What the server says plays.

        Returns:
            What is to be written.
        """
        done = Tick()
        heard = {one.session_key: one for one in sessions if one.kind in RECORDED_KINDS and one.account_id is not None}
        for key, live in list(self.live.items()):
            found = heard.get(key)
            if found is None or found.rating_key != live.session.rating_key:
                done.closed.append(self.live.pop(key))
        for key, session in heard.items():
            current = self.live.get(key)
            if current is None:
                opened = Live(session=session, started_at=now, ticked_at=now, saved_at=now)
                opened.finished = self._reached(session)
                self.live[key] = opened
                done.opened.append(opened)
            else:
                self._advance(current, session, now, done)
        done.changed = done.changed or bool(done.opened or done.closed)
        return done

    def _advance(self, live: Live, session: PlexSession, now: float, done: Tick) -> None:
        """Move one viewing on.

        Args:
            live: The viewing.
            session: What is heard of it now.
            now: Epoch seconds.
            done: What the tick did, completed here.
        """
        before = live.session
        gap = max(0.0, now - live.ticked_at)
        if before.state == "playing":
            live.watched_s += min(gap, GAP_S)
        expected = before.position_ms / 1000 + (gap if before.state == "playing" else 0.0)
        moved = abs(session.position_ms / 1000 - expected) > _JUMP_S
        turned = (session.state, session.delivery) != (before.state, before.delivery)
        live.session, live.ticked_at = session, now
        live.finished = live.finished or self._reached(session)
        if moved or turned:
            done.changed = True
        if turned or now - live.saved_at >= SAVE_S:
            live.saved_at = now
            done.saved.append(live)

    def _reached(self, session: PlexSession) -> bool:
        """Say whether a position is past the threshold.

        Args:
            session: The playback.

        Returns:
            Whether it is; ``False`` for an item of unknown length.
        """
        return (
            bool(session.duration_ms) and session.position_ms * 100 >= (session.duration_ms or 0) * self.threshold_pct
        )
