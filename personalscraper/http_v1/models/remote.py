"""PlexRemote's remote: its devices, one device's controls, and what is asked of it."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field

from personalscraper.app.remote.model import Remote, RemoteDevice, Verb
from personalscraper.http_v1.contract import SQLITE_MAX_INTEGER, ContractModel
from personalscraper.http_v1.models.library import MediaRefModel
from personalscraper.http_v1.models.playback import (
    MediumPlayedModel,
    PersonModel,
    PlaybackDeviceModel,
    PlaybackModel,
    PlayState,
)

_Name = Annotated[str, Field(min_length=1, max_length=64)]
_Count = Annotated[int, Field(ge=0, le=SQLITE_MAX_INTEGER)]


class RemoteDeviceModel(ContractModel):
    """One device of the remote's list.

    Attributes:
        device: It.
        state: ``ready`` when it can be commanded now, ``seen`` when only heard of.
        profile: Who last watched on it.
        playing: What it plays.
        seen_at: When it was last heard of, epoch seconds.
    """

    device: PlaybackDeviceModel
    state: Literal["ready", "seen"]
    profile: PersonModel | None = None
    playing: MediumPlayedModel | None = None
    seen_at: float

    @classmethod
    def of(cls, one: RemoteDevice) -> RemoteDeviceModel:
        """Say a device of the list.

        Args:
            one: It.

        Returns:
            The model.
        """
        return cls(
            device=PlaybackDeviceModel.of(one.device),
            state=one.state,
            profile=None if one.profile is None else PersonModel.of(one.profile),
            playing=None if one.playing is None else MediumPlayedModel.of(one.playing),
            seen_at=one.seen_at,
        )


class RemoteDevicesAnswer(ContractModel):
    """The devices that may be commanded here.

    Attributes:
        devices: The ready ones first, Apple TVs before the others.
    """

    devices: list[RemoteDeviceModel]


class RemoteTrackModel(ContractModel):
    """An audio or subtitle track.

    Attributes:
        id: Its number, from 1; 0 asks for no subtitle.
        label: As Plex words it.
        selected: Whether it plays.
    """

    id: int
    label: str
    selected: bool


class RemoteNowModel(ContractModel):
    """What the device says it plays: what a command expects.

    Attributes:
        item: Names the item, for ``expects``.
        state: Playing, paused or buffering.
        position_ms: Where it is.
        duration_ms: How long it is.
    """

    item: str
    state: PlayState
    position_ms: int
    duration_ms: int | None = None


class RemoteQueueItemModel(ContractModel):
    """One item of the queue.

    Attributes:
        item: Names its place, for ``jump``, ``remove`` and ``move``.
        played: What it is.
        duration_ms: How long it is.
    """

    item: str
    played: MediumPlayedModel
    duration_ms: int | None = None


class RemoteQueueModel(ContractModel):
    """The device's queue.

    Attributes:
        version: Moves with each change.
        items: In the order played.
        shuffled: Whether it is shuffled.
        may_shuffle: Whether it may be.
    """

    version: int
    items: list[RemoteQueueItemModel]
    shuffled: bool
    may_shuffle: bool


class RemoteLastActModel(ContractModel):
    """The last command the device took.

    Attributes:
        verb: A command, or ``queue``.
        by: The account's name.
        at: When, epoch seconds.
    """

    verb: Verb | Literal["queue"]
    by: str | None = None
    at: float


class RemoteAnswer(ContractModel):
    """One device's remote.

    Attributes:
        device: It.
        state: ``ready`` when listed and answering, ``silent`` otherwise.
        playback: What the server says plays on it.
        now: What the device says it plays.
        controls: The commands that may be offered, and no other.
        audio: The audio tracks.
        subtitles: The subtitle tracks.
        volume: 0 to 100.
        queue: Its queue.
        last_act: The last command taken.
    """

    device: PlaybackDeviceModel
    state: Literal["ready", "silent"]
    playback: PlaybackModel | None = None
    now: RemoteNowModel | None = None
    controls: list[Verb]
    audio: list[RemoteTrackModel]
    subtitles: list[RemoteTrackModel]
    volume: int | None = None
    queue: RemoteQueueModel | None = None
    last_act: RemoteLastActModel | None = None

    @classmethod
    def of(cls, remote: Remote) -> RemoteAnswer:
        """Say a remote.

        Args:
            remote: It.

        Returns:
            The model.
        """
        now, queue, act = remote.now, remote.queue, remote.last_act
        return cls.model_validate(
            {
                "device": PlaybackDeviceModel.of(remote.device),
                "state": remote.state,
                "playback": None if remote.playback is None else PlaybackModel.of(remote.playback),
                "now": None
                if now is None
                else RemoteNowModel.model_validate(
                    {
                        "item": now.item,
                        "state": now.state,
                        "position_ms": now.position_ms,
                        "duration_ms": now.duration_ms,
                    }
                ),
                "controls": list(remote.controls),
                "audio": [RemoteTrackModel(id=one.id, label=one.label, selected=one.selected) for one in remote.audio],
                "subtitles": [
                    RemoteTrackModel(id=one.id, label=one.label, selected=one.selected) for one in remote.subtitles
                ],
                "volume": remote.volume,
                "queue": None
                if queue is None
                else RemoteQueueModel(
                    version=queue.version,
                    items=[
                        RemoteQueueItemModel(
                            item=one.item, played=MediumPlayedModel.of(one.played), duration_ms=one.duration_ms
                        )
                        for one in queue.items
                    ],
                    shuffled=queue.shuffled,
                    may_shuffle=queue.may_shuffle,
                ),
                "last_act": None
                if act is None
                else RemoteLastActModel.model_validate({"verb": act.verb, "by": act.by, "at": act.at}),
            }
        )


class RemoteExpectsModel(ContractModel):
    """What the person was looking at; both absent for a device that plays nothing.

    Attributes:
        item: ``now.item``.
        state: ``now.state``.
    """

    item: _Name | None = None
    state: PlayState | None = None


class RemoteCommandRequest(ContractModel):
    """One command.

    Attributes:
        verb: The command.
        value: The position in milliseconds, the volume, or the track's number.
        item: The queue's place to jump to.
        expects: What the person was looking at.
    """

    verb: Verb
    value: _Count | None = None
    item: _Name | None = None
    expects: RemoteExpectsModel


class RemotePlayRequest(ContractModel):
    """What to start on a device.

    Attributes:
        medium: The film or the show.
        kind: Which of the two.
        scope: What of it: the film, the next episode to watch, the show, a season or an episode.
        season: For a season or an episode.
        episode: For an episode.
        order: As aired, or at random.
        replaces: ``now.item`` of the device, when it already plays something.
    """

    medium: MediaRefModel
    kind: Literal["movie", "show"]
    scope: Literal["film", "next", "show", "season", "episode"]
    season: _Count | None = None
    episode: _Count | None = None
    order: Literal["aired", "random"] = "aired"
    replaces: _Name | None = None


class RemoteQueueRequest(ContractModel):
    """One change of a queue.

    Attributes:
        act: Add, remove, move or shuffle.
        item: The place removed or moved.
        after: The place it goes behind; absent for the head.
        medium: What is added: a film, or with a season and an episode, an episode.
        season: Its season.
        episode: Its number.
        expects_version: ``queue.version`` the person was looking at.
    """

    act: Literal["add", "remove", "move", "shuffle"]
    item: _Name | None = None
    after: _Name | None = None
    medium: MediaRefModel | None = None
    season: _Count | None = None
    episode: _Count | None = None
    expects_version: _Count


class StopPlaybackRequest(ContractModel):
    """The word shown on the screen whose playback is ended.

    Attributes:
        message: It.
    """

    message: Annotated[str, Field(min_length=1, max_length=200)]


class RemoteTaken(ContractModel):
    """Plex took the act; the device's state says what came of it.

    Attributes:
        taken: Always true.
    """

    taken: Literal[True] = True
