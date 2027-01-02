"""PlexRemote's remote: its devices, one device's controls, and what is asked of it."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field

from personalscraper.app.remote.model import Remote, RemoteDevice, Verb
from personalscraper.http_v1.contract import SQLITE_MAX_INTEGER, ContractModel
from personalscraper.http_v1.models.library import MediaRefModel
from personalscraper.http_v1.models.playback import MediumPlayedModel, PlaybackDeviceModel, PlayState
from personalscraper.http_v1.models.text import SearchText

_Name = Annotated[str, Field(min_length=1, max_length=64)]
_Count = Annotated[int, Field(ge=0, le=SQLITE_MAX_INTEGER)]


class RemoteDeviceModel(ContractModel):
    """One device of the remote's list. It names nobody.

    Attributes:
        device: It.
        state: ``ready``, ``seen`` when it has been and is not now.
        playing: What it plays.
        seen_at: When it was last heard of, epoch seconds.
        playing_state: Whether what it plays runs or is paused.
    """

    device: PlaybackDeviceModel
    state: Literal["ready", "seen"]
    playing: MediumPlayedModel | None = None
    seen_at: float
    playing_state: Literal["playing", "paused"] | None = None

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
            playing=None if one.playing is None else MediumPlayedModel.of(one.playing),
            seen_at=one.seen_at,
            playing_state=one.playing_state,
        )


class RemoteDevicesAnswer(ContractModel):
    """The televisions that may be commanded here.

    Attributes:
        devices: The ready ones first.
        ever_ready: Whether any television has ever taken commands here.
    """

    devices: list[RemoteDeviceModel]
    ever_ready: bool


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


class RemoteChapterModel(ContractModel):
    """One chapter of what plays.

    Attributes:
        title: Its title.
        start_ms: Where it starts.
    """

    title: str | None = None
    start_ms: int


class RemoteMarkerModel(ContractModel):
    """The opening or end credits of what plays.

    Attributes:
        kind: ``intro`` or ``credits``.
        start_ms: Where it starts.
        end_ms: Where it ends.
    """

    kind: Literal["intro", "credits"]
    start_ms: int
    end_ms: int


class RemoteResumeAnswer(ContractModel):
    """Where « continue » would start. It names nobody; empty when nothing is known.

    Attributes:
        season: Season number.
        episode: Episode number.
        position_ms: Where it was left, if unfinished.
    """

    season: int | None = None
    episode: int | None = None
    position_ms: int | None = None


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
        stop_after: Whether the playback stops after the item playing.
        editable: Whether the queue may be changed.
    """

    version: int
    items: list[RemoteQueueItemModel]
    shuffled: bool
    may_shuffle: bool
    stop_after: bool
    editable: bool


class RemoteLastActModel(ContractModel):
    """The last command the device took. It names nobody.

    Attributes:
        verb: A command, or ``queue``.
        mine: Whether the reader gave it.
        at: When, epoch seconds.
    """

    verb: Verb | Literal["queue"]
    mine: bool
    at: float


class RemoteAnswer(ContractModel):
    """One device's remote.

    Attributes:
        device: It.
        state: ``ready`` when listed and answering else ``silent``.
        played: What is on it, with nobody named.
        now: What the device says it plays.
        controls: The commands that may be offered, and no other.
        audio: The audio tracks.
        subtitles: The subtitle tracks.
        volume: 0 to 100.
        queue: Its queue.
        last_act: The last command taken.
        chapters: The chapters of what plays.
        markers: Its credits.
    """

    device: PlaybackDeviceModel
    state: Literal["ready", "silent"]
    played: MediumPlayedModel | None = None
    now: RemoteNowModel | None = None
    controls: list[Verb]
    audio: list[RemoteTrackModel]
    subtitles: list[RemoteTrackModel]
    volume: int | None = None
    queue: RemoteQueueModel | None = None
    last_act: RemoteLastActModel | None = None
    chapters: list[RemoteChapterModel]
    markers: list[RemoteMarkerModel]

    @classmethod
    def of(cls, remote: Remote) -> RemoteAnswer:
        """Say a remote.

        Args:
            remote: It.

        Returns:
            The model.
        """
        now, queue, act = remote.now, remote.queue, remote.last_act
        return cls(
            device=PlaybackDeviceModel.of(remote.device),
            state=remote.state,
            played=None if remote.played is None else MediumPlayedModel.of(remote.played),
            now=None
            if now is None
            else RemoteNowModel.model_validate(
                {
                    "item": now.item,
                    "state": now.state,
                    "position_ms": now.position_ms,
                    "duration_ms": now.duration_ms,
                }
            ),
            controls=list(remote.controls),
            audio=[RemoteTrackModel(id=one.id, label=one.label, selected=one.selected) for one in remote.audio],
            subtitles=[RemoteTrackModel(id=one.id, label=one.label, selected=one.selected) for one in remote.subtitles],
            volume=remote.volume,
            queue=None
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
                stop_after=queue.stop_after,
                editable=queue.editable,
            ),
            last_act=None
            if act is None
            else RemoteLastActModel.model_validate({"verb": act.verb, "mine": act.mine, "at": act.at}),
            chapters=[RemoteChapterModel(title=one.title, start_ms=one.start_ms) for one in remote.chapters],
            markers=[
                RemoteMarkerModel.model_validate({"kind": one.kind, "start_ms": one.start_ms, "end_ms": one.end_ms})
                for one in remote.markers
            ],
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
        position_ms: Where the first item starts; absent, where the profile on the television left it.
    """

    medium: MediaRefModel
    kind: Literal["movie", "show"]
    scope: Literal["film", "next", "show", "season", "episode"]
    season: _Count | None = None
    episode: _Count | None = None
    order: Literal["aired", "random"] = "aired"
    replaces: _Name | None = None
    position_ms: _Count | None = None


class RemoteQueueRequest(ContractModel):
    """One change of a queue.

    Attributes:
        act: Add, remove, move, shuffle, stop after the item playing, or put an order back.
        item: The place removed or moved.
        after: The place it goes behind; absent, the head for a move and the end for an addition.
        medium: What is added: a film, or with a season and an episode, an episode.
        season: Its season.
        episode: Its number.
        expects_version: ``queue.version`` the person was looking at.
        items: For ``order``: what follows the item playing, in order.
        on: For ``stopAfter``: false to put back what followed.
    """

    act: Literal["add", "remove", "move", "shuffle", "stopAfter", "order"]
    item: _Name | None = None
    after: _Name | None = None
    medium: MediaRefModel | None = None
    season: _Count | None = None
    episode: _Count | None = None
    expects_version: _Count
    items: Annotated[list[_Name], Field(max_length=200)] | None = None
    on: bool | None = None


class StopPlaybackRequest(ContractModel):
    """The word shown on the screen whose playback is ended.

    Attributes:
        message: It.
    """

    message: Annotated[SearchText, Field(min_length=1, max_length=200)]


class ContinuePlaybackRequest(ContractModel):
    """What goes from one device to another.

    Attributes:
        from_device: The device that plays it.
        message: The word shown on its screen when it is ended.
        expects: ``now.item`` of that device, when the person read its remote.
        play_id: The playback the person was looking at, when they read it among what plays.
        replaces: ``now.item`` of the device it goes to, when it already plays something.
    """

    from_device: Annotated[int, Field(ge=1, le=SQLITE_MAX_INTEGER)]
    message: Annotated[SearchText, Field(min_length=1, max_length=200)]
    expects: _Name | None = None
    play_id: _Name | None = None
    replaces: _Name | None = None


class ContinuePlaybackAnswer(ContractModel):
    """What came of moving a playback.

    Attributes:
        outcome: ``moved``, or ``both`` when the first one could not be ended.
    """

    outcome: Literal["moved", "both"]


class RemoteTaken(ContractModel):
    """Plex took the act; the device's state says what came of it.

    Attributes:
        taken: Always true.
    """

    taken: Literal[True] = True
