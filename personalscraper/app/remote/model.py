"""What a reader is told of the devices that may be commanded. Nothing here is a name of Plex's."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Literal

from personalscraper.app.playback.model import Device, Person, Playback, Played


class Verb(StrEnum):
    """A command a person gives a device."""

    PLAY = "play"
    PAUSE = "pause"
    STOP = "stop"
    SEEK = "seek"
    NEXT = "next"
    PREVIOUS = "previous"
    JUMP = "jump"
    AUDIO = "audio"
    SUBTITLES = "subtitles"
    VOLUME = "volume"


@dataclass(frozen=True, slots=True)
class RemoteDevice:
    """One device of the remote's list.

    Attributes:
        device: It.
        ready: Plex lists it as controllable now.
        profile: Who last watched on it, when the reader may know.
        playing: What it plays, when the reader may see it.
        seen_at: When it was last heard of.
    """

    device: Device
    ready: bool
    profile: Person | None
    playing: Played | None
    seen_at: float

    @property
    def state(self) -> Literal["ready", "seen"]:
        """``ready`` when it can be commanded now, ``seen`` when only heard of."""
        return "ready" if self.ready else "seen"


@dataclass(frozen=True, slots=True)
class Track:
    """An audio or subtitle track of what plays.

    Attributes:
        id: Its number in this list, from 1; 0 asks for no subtitle.
        label: As Plex words it.
        selected: Whether it is the one played.
    """

    id: int
    label: str
    selected: bool


@dataclass(frozen=True, slots=True)
class NowPlaying:
    """What the device itself says it plays: what a command expects.

    Attributes:
        item: Names the item played, for ``expects``.
        state: ``playing``, ``paused`` or ``buffering``.
        position_ms: Where it is.
        duration_ms: How long it is.
    """

    item: str
    state: str
    position_ms: int
    duration_ms: int | None


@dataclass(frozen=True, slots=True)
class QueueEntry:
    """One item of a device's queue.

    Attributes:
        item: Names its place, for ``jump``, ``remove`` and ``move``.
        played: What it is.
        duration_ms: How long it is.
    """

    item: str
    played: Played
    duration_ms: int | None


@dataclass(frozen=True, slots=True)
class Queue:
    """A device's queue.

    Attributes:
        version: Moves with each change.
        items: In the order played.
        shuffled: Whether it is shuffled.
        may_shuffle: Whether it may be.
    """

    version: int
    items: tuple[QueueEntry, ...]
    shuffled: bool
    may_shuffle: bool


@dataclass(frozen=True, slots=True)
class LastAct:
    """The last command a device took.

    Attributes:
        verb: What was done: a :class:`Verb`, or ``queue``.
        by: The account's name; ``None`` when it is gone.
        at: When.
    """

    verb: str
    by: str | None
    at: float


@dataclass(frozen=True, slots=True)
class Remote:
    """One device's remote.

    Attributes:
        device: It.
        ready: It is listed and answers.
        playback: What the server says plays on it.
        now: What the device says it plays.
        controls: What it takes now.
        audio: The audio tracks.
        subtitles: The subtitle tracks.
        volume: 0 to 100, when it says.
        queue: Its queue.
        last_act: The last command taken.
    """

    device: Device
    ready: bool
    playback: Playback | None
    now: NowPlaying | None
    controls: tuple[Verb, ...]
    audio: tuple[Track, ...]
    subtitles: tuple[Track, ...]
    volume: int | None
    queue: Queue | None
    last_act: LastAct | None

    @property
    def state(self) -> Literal["ready", "silent"]:
        """``ready`` when it is listed and answers, ``silent`` otherwise."""
        return "ready" if self.ready else "silent"
