"""PlexRemote's bodies: what plays now, the history, and who saw a medium."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field

from personalscraper.app.playback.model import (
    Circle,
    Device,
    DeviceKind,
    MediumPerson,
    Person,
    Playback,
    Played,
    Viewing,
)
from personalscraper.http_v1.contract import ContractModel
from personalscraper.http_v1.models.library import MediaRefModel

_Epoch = Annotated[float, Field(description="epoch seconds")]
ViewingKind = Literal["movie", "episode"]
PlayState = Literal["playing", "paused", "buffering"]
Delivery = Literal["direct", "copy", "converted"]
ConversionReason = Literal["video_format", "audio_format", "subtitles_burned", "bitrate", "unknown"]


class PersonModel(ContractModel):
    """One who watches.

    Attributes:
        id: TorrentMate's number.
        name: The name.
        avatar: Their picture, when an account here is linked to them.
        circle: Who they are to the Plex server.
        me: Whether they are the reader.
    """

    id: int
    name: str
    avatar: str | None = None
    circle: Circle
    me: bool

    @classmethod
    def of(cls, person: Person) -> PersonModel:
        """Say a person.

        Args:
            person: Them.

        Returns:
            The model.
        """
        return cls(id=person.id, name=person.name, avatar=person.avatar, circle=person.circle, me=person.me)


class PlaybackDeviceModel(ContractModel):
    """One device something was watched on.

    Attributes:
        id: TorrentMate's number.
        name: Its name.
        kind: What it is.
    """

    id: int
    name: str
    kind: DeviceKind

    @classmethod
    def of(cls, device: Device) -> PlaybackDeviceModel:
        """Say a device.

        Args:
            device: It.

        Returns:
            The model.
        """
        return cls(id=device.id, name=device.name, kind=device.kind)


class MediumPlayedModel(ContractModel):
    """What was or is watched.

    Attributes:
        medium: The film or the show; absent when no longer known.
        kind: ``movie`` or ``episode``.
        title: The film's or the episode's; absent when Plex lost it.
        show_title: The show's.
        season: Season number.
        episode: Episode number.
        year: Year.
        poster: An address of TorrentMate's, never Plex's.
        still: An episode's picture, idem.
    """

    medium: MediaRefModel | None = None
    kind: ViewingKind
    title: str | None = None
    show_title: str | None = None
    season: int | None = None
    episode: int | None = None
    year: int | None = None
    poster: str | None = None
    still: str | None = None

    @classmethod
    def of(cls, played: Played) -> MediumPlayedModel:
        """Say what is watched.

        Args:
            played: It.

        Returns:
            The model.
        """
        medium = None
        if played.provider is not None and played.provider_id is not None:
            medium = MediaRefModel.model_validate({"provider": played.provider, "providerId": played.provider_id})
        return cls(
            medium=medium,
            kind="episode" if played.kind == "episode" else "movie",
            title=played.title,
            show_title=played.show_title,
            season=played.season,
            episode=played.episode,
            year=played.year,
            poster=played.poster,
            still=played.still,
        )


class PlaybackModel(ContractModel):
    """One playback now.

    Attributes:
        play_id: Names the playback while it lasts.
        person: Who.
        device: On what.
        played: What.
        state: Playing, paused or buffering.
        position_ms: Where it was at ``position_at``.
        position_at: When.
        duration_ms: How long the item is.
        started_at: When the viewing started.
        at_home: Whether the device is on the home's network.
        delivery: Sent as it is, copied or converted.
        resolution_from: The file's resolution.
        resolution_to: The resolution sent, when the video is converted.
        kbps: The rate sent.
        reason: Why it is converted.
        commandable: Whether the reader may command the device.
        stoppable: Whether the reader may end the playback.
    """

    play_id: str
    person: PersonModel
    device: PlaybackDeviceModel | None = None
    played: MediumPlayedModel
    state: PlayState
    position_ms: int
    position_at: _Epoch
    duration_ms: int | None = None
    started_at: _Epoch | None = None
    at_home: bool | None = None
    delivery: Delivery
    resolution_from: str | None = None
    resolution_to: str | None = None
    kbps: int | None = None
    reason: ConversionReason | None = None
    commandable: bool
    stoppable: bool

    @classmethod
    def of(cls, playback: Playback) -> PlaybackModel:
        """Say a playback.

        Args:
            playback: It.

        Returns:
            The model.
        """
        now, row = playback.now, playback.now.viewing
        return cls.model_validate(
            {
                "play_id": now.play_id,
                "person": PersonModel.of(playback.person),
                "device": None if playback.device is None else PlaybackDeviceModel.of(playback.device),
                "played": MediumPlayedModel.of(playback.played),
                "state": now.state,
                "position_ms": now.position_ms,
                "position_at": now.position_at,
                "duration_ms": None if row.duration_s is None else row.duration_s * 1000,
                "started_at": row.started_at,
                "at_home": row.at_home,
                "delivery": row.delivery or "direct",
                "resolution_from": row.resolution_from,
                "resolution_to": row.resolution_to,
                "kbps": now.kbps,
                "reason": now.reason,
                "commandable": playback.commandable,
                "stoppable": playback.stoppable,
            }
        )


class PlaybacksAnswer(ContractModel):
    """What plays now.

    Attributes:
        heard_at: When the Plex server was last heard; absent when it never was.
        plex: ``away`` when it is not heard: nothing is listed then.
        playbacks: The playbacks the reader may see.
    """

    heard_at: _Epoch | None = None
    plex: Literal["heard", "away"]
    playbacks: list[PlaybackModel]


class ViewingModel(ContractModel):
    """One viewing.

    Attributes:
        id: The viewing.
        person: Who.
        device: On what.
        played: What.
        started_at: When it started; absent for one known by Plex's history alone.
        ended_at: When it ended; absent while it plays.
        watched_seconds: Time watched; absent for one known by Plex's history alone.
        duration_seconds: How long the item is.
        finished: Whether it was watched to the server's threshold.
        marked: Marked as watched by hand, not watched.
        at_home: Whether the device was on the home's network.
        delivery: Sent as it is, copied or converted.
        resolution_from: The file's resolution.
        resolution_to: The resolution sent.
        mean_kbps: The mean rate sent.
    """

    id: int
    person: PersonModel
    device: PlaybackDeviceModel | None = None
    played: MediumPlayedModel
    started_at: _Epoch | None = None
    ended_at: _Epoch | None = None
    watched_seconds: int | None = None
    duration_seconds: int | None = None
    finished: bool
    marked: bool
    at_home: bool | None = None
    delivery: Delivery | None = None
    resolution_from: str | None = None
    resolution_to: str | None = None
    mean_kbps: int | None = None

    @classmethod
    def of(cls, viewing: Viewing) -> ViewingModel:
        """Say a viewing.

        Args:
            viewing: It.

        Returns:
            The model.
        """
        row = viewing.row
        return cls.model_validate(
            {
                "id": row.id,
                "person": PersonModel.of(viewing.person),
                "device": None if viewing.device is None else PlaybackDeviceModel.of(viewing.device),
                "played": MediumPlayedModel.of(viewing.played),
                "started_at": row.started_at,
                "ended_at": row.ended_at,
                "watched_seconds": row.watched_s,
                "duration_seconds": row.duration_s,
                "finished": row.finished,
                "marked": row.marked,
                "at_home": row.at_home,
                "delivery": row.delivery,
                "resolution_from": row.resolution_from,
                "resolution_to": row.resolution_to,
                "mean_kbps": row.mean_kbps,
            }
        )


class ViewingsAnswer(ContractModel):
    """A page of the history.

    Attributes:
        total: How many viewings match.
        viewings: The page's, newest first.
    """

    total: int
    viewings: list[ViewingModel]


class ViewingChoicesAnswer(ContractModel):
    """What the history's filters may offer this reader.

    Attributes:
        people: The people it may filter by.
        devices: The devices.
        since: The first viewing's instant; absent when there is none.
    """

    people: list[PersonModel]
    devices: list[PlaybackDeviceModel]
    since: _Epoch | None = None


class MediumPersonModel(ContractModel):
    """What one person saw of a film or a show.

    Attributes:
        person: Who.
        finished: Whether they finished the film, or an episode.
        episodes: How many distinct episodes they finished; absent for a film.
        last_at: When they last watched.
        last_season: The season of the last episode watched.
        last_episode: Its number.
        playing: Whether they are watching it now.
    """

    person: PersonModel
    finished: bool
    episodes: int | None = None
    last_at: _Epoch
    last_season: int | None = None
    last_episode: int | None = None
    playing: bool

    @classmethod
    def of(cls, one: MediumPerson) -> MediumPersonModel:
        """Say what one person saw.

        Args:
            one: It.

        Returns:
            The model.
        """
        return cls(
            person=PersonModel.of(one.person),
            finished=one.finished,
            episodes=one.episodes,
            last_at=one.last_at,
            last_season=one.last_season,
            last_episode=one.last_episode,
            playing=one.playing,
        )


class MediumViewingsAnswer(ContractModel):
    """Who saw a film or a show.

    Attributes:
        people: Those the reader may see, the latest first.
        episodes: How many episodes of the show have aired; absent for a film, or where it is not known.
    """

    people: list[MediumPersonModel]
    episodes: int | None = None
