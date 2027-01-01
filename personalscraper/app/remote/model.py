"""What a reader is told of the devices that may be commanded. Nothing here is a name of Plex's."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Literal

from personalscraper.app.playback.model import Device, Played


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
    """One device of the remote's list. It names nobody.

    Attributes:
        device: It.
        state: ``ready`` when Plex lists it as controllable now, ``seen`` when it has been and is not now,
            ``outdated`` when its application is too old to take commands.
        playing: What it plays.
        seen_at: When it was last heard of.
        version: Its application's version, for ``outdated``.
        required_version: The first version that takes commands, for ``outdated``.
        playing_state: Whether what it plays runs or stands still; ``None`` when it plays nothing.
    """

    device: Device
    state: Literal["ready", "seen", "outdated"]
    playing: Played | None
    seen_at: float
    version: str | None = None
    required_version: str | None = None
    playing_state: Literal["playing", "paused"] | None = None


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
        stop_after: Whether the playback stops after the item playing.
        editable: Whether the device follows a change of it.
    """

    version: int
    items: tuple[QueueEntry, ...]
    shuffled: bool
    may_shuffle: bool
    stop_after: bool = False
    editable: bool = False


@dataclass(frozen=True, slots=True)
class LastAct:
    """The last command a device took. It names nobody.

    Attributes:
        verb: What was done: a :class:`Verb`, or ``queue``.
        mine: Whether the reader gave it.
        at: When.
    """

    verb: str
    mine: bool
    at: float


@dataclass(frozen=True, slots=True)
class Chapter:
    """A chapter of what plays.

    Attributes:
        title: Its title, if any.
        start_ms: Where it starts.
    """

    title: str | None
    start_ms: int


@dataclass(frozen=True, slots=True)
class Marker:
    """The opening or end credits of what plays.

    Attributes:
        kind: ``intro`` or ``credits``.
        start_ms: Where it starts.
        end_ms: Where it ends.
    """

    kind: str
    start_ms: int
    end_ms: int


@dataclass(frozen=True, slots=True)
class Resume:
    """What « continue » would start. It names nobody.

    Attributes:
        season: Season number, for a show.
        episode: Episode number.
        position_ms: Where it was left, if unfinished.
    """

    season: int | None = None
    episode: int | None = None
    position_ms: int | None = None


@dataclass(frozen=True, slots=True)
class Remote:
    """One device's remote.

    Attributes:
        device: It.
        state: ``ready`` when listed and answering, ``outdated`` when its application is too old, else ``silent``.
        played: What is on it, with nobody named.
        now: What the device says it plays.
        controls: What it takes now.
        audio: The audio tracks.
        subtitles: The subtitle tracks.
        volume: 0 to 100, when it says.
        queue: Its queue.
        last_act: The last command taken.
        chapters: The chapters of what plays.
        markers: Its credits.
        version: The application's version, for ``outdated``.
        required_version: The first version that takes commands, for ``outdated``.
    """

    device: Device
    state: Literal["ready", "silent", "outdated"]
    played: Played | None
    now: NowPlaying | None
    controls: tuple[Verb, ...]
    audio: tuple[Track, ...]
    subtitles: tuple[Track, ...]
    volume: int | None
    queue: Queue | None
    last_act: LastAct | None
    chapters: tuple[Chapter, ...] = ()
    markers: tuple[Marker, ...] = ()
    version: str | None = None
    required_version: str | None = None
