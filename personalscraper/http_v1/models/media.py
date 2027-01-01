"""The ``media`` tag's bodies, written from the contract's ``MediaSheet``, the seasons answer and ``RescrapeQueued``.

A property the contract leaves out of its required set and does not make nullable
(the show-only ``episodes``, ``seasons`` and ``tmdbTelevisionId``; an episode's
``duration``) is never assigned on a film, and the routes serialise with
``response_model_exclude_unset``: a film's sheet carries no show block at all,
while every required property, null included, is always assigned.
"""

from __future__ import annotations

from datetime import date
from typing import Annotated, Literal

from pydantic import Field, WithJsonSchema

from personalscraper.app.errors import RefusalCode
from personalscraper.app.library.copies import AudioTrack, SubtitleTrack, VideoTracks
from personalscraper.app.library.facts import (
    CastFact,
    EpisodeFact,
    GenreId,
    MediaSheetFacts,
    MediaStatus,
    SeasonSummaryFact,
)
from personalscraper.app.library.files import MediumFiles, VideoFile
from personalscraper.app.library.poster import poster_of_medium
from personalscraper.app.library.reads import SeasonFacts, SeasonsFacts
from personalscraper.app.library.rescrape import RescrapeAccepted
from personalscraper.app.owed.model import Cause, OwedKindId
from personalscraper.app.owed.reads import OwedThing
from personalscraper.http_v1.contract import ContractModel
from personalscraper.http_v1.models.reason import StepReason

#: One provider id: an integer (TVDB, TMDB) or a string (IMDb). The contract's ``ProviderIds``
#: writes the union as a ``oneOf`` — the two are disjoint — where pydantic writes an ``anyOf``.
ProviderIdValue = Annotated[int | str, WithJsonSchema({"oneOf": [{"type": "integer"}, {"type": "string"}]})]

#: Why a provider gave nothing of a medium the library holds: the only refusals its read raises.
ProviderSilence = Literal[
    RefusalCode.PROVIDER_UNAVAILABLE, RefusalCode.PROVIDER_KEY_REFUSED, RefusalCode.MEDIA_NOT_FOUND
]


class CastMemberModel(ContractModel):
    """The contract's ``CastMember``.

    Attributes:
        name: The actor's name.
        role: The character played.
        person_id: The person's TMDB id; unassigned when nothing says it.
    """

    name: str
    role: str
    person_id: int | None = None

    @classmethod
    def from_fact(cls, fact: CastFact) -> CastMemberModel:
        """Map one cast fact.

        Args:
            fact: The service's fact.

        Returns:
            The body.
        """
        if fact.person_id is None:
            return cls(name=fact.name, role=fact.role)
        return cls(name=fact.name, role=fact.role, person_id=fact.person_id)


class SheetPersonModel(ContractModel):
    """The contract's ``SheetPerson``: a person a page can be opened for.

    Attributes:
        id: Their TMDB id.
        name: Their name.
    """

    id: int
    name: str


class SheetCompanyModel(ContractModel):
    """The contract's ``SheetCompany``: a studio or a network.

    Attributes:
        id: Its TMDB id, a studio's and a network's being numbered apart.
        name: Its name.
        logo: Its logo's address, or ``None``.
    """

    id: int
    name: str
    logo: str | None


class SagaRefModel(ContractModel):
    """The contract's ``SagaRef``.

    Attributes:
        id: The saga's TMDB id.
        name: Its name.
    """

    id: int
    name: str


class TrailerModel(ContractModel):
    """The contract's ``Trailer``: a trailer's key beside its name.

    Attributes:
        key: The YouTube key.
        name: The trailer's title.
        language: Its language code, as the provider gives it.
    """

    key: str
    name: str
    language: str


class EpisodeModel(ContractModel):
    """The contract's ``Episode``: one catalogued episode.

    Attributes:
        number: The episode number.
        title: Its title; ``None`` when the catalogue gives none.
        air_date: Its air date, or ``None``.
        duration: Minutes, where known; never assigned (the catalogue holds none).
        still: The episode's picture, for a reader of the playback while the remote is on.
    """

    number: int
    title: str | None
    air_date: date | None = None
    duration: int | None = None
    still: str | None = None

    @classmethod
    def from_fact(cls, fact: EpisodeFact) -> EpisodeModel:
        """Map one episode fact.

        Args:
            fact: The service's fact.

        Returns:
            The body.
        """
        return cls(number=fact.number, title=fact.title, air_date=fact.air_date)


class SeasonSummaryModel(ContractModel):
    """The contract's ``SeasonSummary``: a season as the provider knows it.

    Attributes:
        number: The season number.
        episodes: How many episodes the provider counts, or ``None``.
        air_date: The season's first air date, or ``None``.
    """

    number: int
    episodes: int | None = None
    air_date: date | None = None

    @classmethod
    def from_fact(cls, fact: SeasonSummaryFact) -> SeasonSummaryModel:
        """Map one season summary.

        Args:
            fact: The service's fact.

        Returns:
            The body.
        """
        return cls(number=fact.number, episodes=fact.episodes, air_date=fact.air_date)


_CauseOrNone = Annotated[
    Cause | None,
    WithJsonSchema({"type": ["string", "null"], "enum": [*(cause.value for cause in Cause), None]}),
]
_EpochOrNone = Annotated[float | None, Field(description="epoch seconds")]


class OwedThingModel(ContractModel):
    """One thing a filed medium misses.

    Attributes:
        kind: What.
        cause: Why the last try gave nothing: it exists nowhere today, it did not come, or another act was asked to
            do it; null before the first try.
        next_try_at: When it is tried again; null when it is tried no more.
    """

    kind: OwedKindId
    cause: _CauseOrNone
    next_try_at: _EpochOrNone

    @classmethod
    def of(cls, thing: OwedThing) -> OwedThingModel:
        """Map a thing.

        Args:
            thing: The service's.

        Returns:
            The body.
        """
        return cls(kind=thing.kind, cause=thing.cause, next_try_at=thing.next_try_at)


def _exploration_links(facts: MediaSheetFacts) -> dict[str, object]:
    """The people, studios, networks and saga a sheet links to; each left out when none is known."""
    links: dict[str, object] = {}
    for name, people in (("director_people", facts.director_people), ("creator_people", facts.creator_people)):
        if people:
            links[name] = [SheetPersonModel(id=one.id, name=one.name) for one in people]
    for name, companies in (("studios", facts.studios), ("networks", facts.networks)):
        if companies:
            links[name] = [SheetCompanyModel(id=one.id, name=one.name, logo=one.image_url) for one in companies]
    if facts.saga is not None:
        links["saga"] = SagaRefModel(id=facts.saga.id, name=facts.saga.name)
    return links


class MediaSheet(ContractModel):
    """The contract's ``MediaSheet``: one medium's sheet, film or show.

    Attributes:
        title: The title the sheet is filed under.
        kind: ``movie`` or ``show``.
        year: The year, or ``None``.
        rating: The provider's average, or ``None``.
        genres: The genre tokens, in the provider's order.
        runtime: Minutes, or ``None``.
        overview: The synopsis, or ``None``.
        directors: Every director, in alphabetical order; empty when unknown.
        creators: Every creator of a show, likewise.
        cast: The cast, in the provider's order.
        cast_portraits: The cast's portrait URLs, keyed by name.
        trailer: The trailer's title (the provider's first trailer), or ``None``.
        trailer_video: The trailer's key and name, or ``None`` unless all three are known.
        ids: Every provider id known.
        status: Where the medium stands at its provider, or ``None``.
        owned: Whether the library holds it.
        episodes: A show's catalogue by season number; unassigned on a film.
        seasons: A show's seasons as the provider knows them; unassigned on a film.
        tmdb_television_id: A show's TMDB id; unassigned on a film and on a show without one.
        poster: The poster's provider URL, or ``None``.
        poster_high_definition: The poster at gallery definition, or ``None``.
        hero: The wide visual's URL, or ``None``.
        metadata_refreshed_at: The date the library last read the provider data, or ``None``.
        trailer_filed: Whether the library folder holds a trailer while no provider trailer
            is served; unassigned when it holds none.
        provider_refusal: Why the provider gave nothing of a medium the library holds; unassigned
            when it answered.
        owed: What the filed medium still misses; unassigned when nothing.
        lacks: What the library folder still lacks, or holds for want of better; unassigned when nothing lacks.
        folder_being_read: Whether the library folder is still being read, so ``lacks`` is not known yet; unassigned
            once it is.
        answered_by: The film this film's request brought in its place; unassigned otherwise.
        director_people: The directors TMDB numbers; unassigned when none.
        creator_people: A show's creators, likewise.
        studios: The production companies; unassigned when none is known.
        networks: A show's networks; unassigned on a film and when none is known.
        saga: The saga a film belongs to; unassigned otherwise.
    """

    title: str
    kind: str
    year: int | None
    rating: float | None
    genres: list[GenreId]
    runtime: int | None
    overview: str | None
    directors: list[str]
    creators: list[str]
    cast: list[CastMemberModel]
    cast_portraits: dict[str, str] = Field(default_factory=dict)
    trailer: str | None
    trailer_video: TrailerModel | None = None
    ids: dict[str, ProviderIdValue]
    status: MediaStatus | None
    owned: bool
    episodes: dict[int, list[EpisodeModel]] | None = None
    seasons: list[SeasonSummaryModel] | None = None
    tmdb_television_id: str | None = None
    poster: str | None = None
    poster_high_definition: str | None = None
    hero: str | None = None
    metadata_refreshed_at: date | None = None
    trailer_filed: bool = False
    provider_refusal: ProviderSilence | None = None
    owed: list[OwedThingModel] | None = None
    lacks: list[StepReason] | None = None
    folder_being_read: bool = False
    answered_by: str | None = None
    director_people: list[SheetPersonModel] | None = None
    creator_people: list[SheetPersonModel] | None = None
    studios: list[SheetCompanyModel] | None = None
    networks: list[SheetCompanyModel] | None = None
    saga: SagaRefModel | None = None

    def draw_stills(self, base: str) -> None:
        """Give each catalogued episode the address of its picture.

        Args:
            base: The address the season and the episode are written after.
        """
        listed = self.episodes or {}
        # The bodies are frozen: each episode is copied with its address, in the sheet's own table.
        for season, episodes in list(listed.items()):
            listed[season] = [
                one.model_copy(update={"still": f"{base}/{season}/{one.number}/still"}) for one in episodes
            ]

    @classmethod
    def from_facts(cls, facts: MediaSheetFacts) -> MediaSheet:
        """Map a sheet's facts; a film's sheet leaves the show-only properties unassigned.

        A poster the library folder holds (``local_poster``) is served by ``readMediaPoster``:
        ``poster`` is that route's URL, derived as the library's tile derives it
        (:func:`poster_of_medium`). ``posterHighDefinition`` stays the provider's alone.

        Args:
            facts: The service's facts.

        Returns:
            The body.
        """
        has_trailer = facts.trailer_key is not None and facts.trailer_name is not None
        has_trailer = has_trailer and facts.trailer_language is not None
        trailer_video = (
            TrailerModel(key=facts.trailer_key, name=facts.trailer_name, language=facts.trailer_language)  # type: ignore[arg-type]
            if has_trailer
            else None
        )
        show_block: dict[str, object] = {}
        if facts.episodes is not None:
            show_block["episodes"] = {
                season: [EpisodeModel.from_fact(episode) for episode in episodes]
                for season, episodes in facts.episodes.items()
            }
        if facts.seasons is not None:
            show_block["seasons"] = [SeasonSummaryModel.from_fact(season) for season in facts.seasons]
        if facts.tmdb_television_id is not None:
            show_block["tmdb_television_id"] = facts.tmdb_television_id
        # ASSIGNED ONLY WHEN TRUE: the route drops unassigned properties, and a sheet
        # whose folder holds no trailer says nothing of one.
        if facts.trailer_filed:
            show_block["trailer_filed"] = True
        if facts.provider_refusal is not None:
            show_block["provider_refusal"] = facts.provider_refusal
        if facts.answered_by is not None:
            show_block["answered_by"] = facts.answered_by
        if facts.owed:
            show_block["owed"] = [OwedThingModel.of(thing) for thing in facts.owed]
        if facts.folder_being_read:
            show_block["folder_being_read"] = True
        if facts.lacks:
            show_block["lacks"] = [StepReason(code=one.code, params=one.params) for one in facts.lacks]
        show_block.update(_exploration_links(facts))
        return cls(
            title=facts.title,
            kind=facts.kind,
            year=facts.year,
            rating=facts.rating,
            genres=list(facts.genres),
            runtime=facts.runtime,
            overview=facts.overview,
            directors=list(facts.directors),
            creators=list(facts.creators),
            cast=[CastMemberModel.from_fact(member) for member in facts.cast],
            cast_portraits=dict(facts.cast_portraits),
            trailer=facts.trailer_name,
            trailer_video=trailer_video,
            ids=dict(facts.ids),
            status=facts.status,
            owned=facts.owned,
            poster=poster_of_medium(
                facts.kind,
                facts.held_ids or facts.ids,
                facts.local_poster,
                facts.poster_url,
                facts.language_poster_url,
            ),
            poster_high_definition=facts.poster_high_definition_url,
            hero=facts.hero_url,
            metadata_refreshed_at=facts.metadata_refreshed_at,
            **show_block,  # type: ignore[arg-type]
        )


class SeasonModel(ContractModel):
    """The contract's ``Season``: one season, as the catalogue and the library know it.

    Attributes:
        number: The season number.
        episodes: How many episodes the catalogue lists, or ``None``.
        air_date: The season's first air date, or ``None``.
        off_catalogue: The held episode numbers the catalogue does not list, ascending.
    """

    number: int
    episodes: int | None
    air_date: date | None = None
    off_catalogue: list[int]

    @classmethod
    def from_fact(cls, fact: SeasonFacts) -> SeasonModel:
        """Map one season's facts.

        Args:
            fact: The service's fact.

        Returns:
            The body.
        """
        return cls(
            number=fact.number, episodes=fact.episodes, air_date=fact.air_date, off_catalogue=list(fact.off_catalogue)
        )


class ShowTallyModel(ContractModel):
    """The contract's ``ShowTally``: a show's aired episodes and, of those, the held ones.

    The figure the « Incomplets » row prints, served by the same ``completeness()``.

    Attributes:
        aired: The episodes aired (specials excluded).
        owned: Of those, the episodes held.
    """

    aired: int
    owned: int


class MediaSeasons(ContractModel):
    """``readMediaSeasons``'s answer: the seasons, the held episodes, the aired counts and the tally.

    Attributes:
        seasons: The catalogued and held seasons, by number.
        owned: The held episode numbers, keyed by season number.
        aired: How many episodes of each season have aired, keyed by season number.
        tally: The show's aired episodes and the held ones among them, or ``None`` when never catalogued.
        held_aired: How many of each season's aired episodes are held, keyed by season number; ``None``
            where ``aired`` is.
        missing: The numbers of each season's aired episodes not held, ascending, keyed by season number.
        on_its_way: Of those, the ones something brings, keyed by season number; a season with none is absent.
        only_asked: Of those, the ones no release is taken for yet, keyed by season number.
        asked: The seasons asked whole whose request stands, no release taken yet.
        searching: The seasons a search or a take waits or runs for now, whole or for one of their episodes.
    """

    seasons: list[SeasonModel]
    owned: dict[int, list[int]]
    aired: dict[int, int | None]
    tally: ShowTallyModel | None
    held_aired: dict[int, int | None]
    missing: dict[int, list[int]]
    on_its_way: dict[int, list[int]] = {}
    only_asked: dict[int, list[int]] = {}
    asked: list[int] = []
    searching: list[int] = []

    @classmethod
    def from_facts(cls, facts: SeasonsFacts) -> MediaSeasons:
        """Map a show's seasons facts.

        Args:
            facts: The service's facts.

        Returns:
            The body.
        """
        return cls(
            seasons=[SeasonModel.from_fact(season) for season in facts.seasons],
            owned={season: list(numbers) for season, numbers in facts.owned.items()},
            aired=dict(facts.aired),
            tally=(
                ShowTallyModel(aired=facts.tally.aired, owned=facts.tally.owned) if facts.tally is not None else None
            ),
            held_aired=dict(facts.held_aired),
            missing={season: list(numbers) for season, numbers in facts.missing.items()},
            on_its_way={season: list(numbers) for season, numbers in facts.on_its_way.items()},
            only_asked={season: list(numbers) for season, numbers in facts.only_asked.items()},
            asked=list(facts.asked),
            searching=list(facts.searching),
        )


class AudioTrackModel(ContractModel):
    """The contract's ``AudioTrack``: one audio track of a video.

    Attributes:
        language: Its language's code; ``None`` when the file names none.
        codec: Its codec.
        channels: How many channels it has.
        atmos: Whether it carries Dolby Atmos.
        original: Whether its file says it is the original version without saying in which language.
    """

    language: str | None
    codec: str | None
    channels: int | None
    atmos: bool
    original: bool

    @classmethod
    def from_track(cls, track: AudioTrack) -> AudioTrackModel:
        """Map one track.

        Args:
            track: The service's track.

        Returns:
            The body.
        """
        return cls(
            language=track.language,
            codec=track.codec,
            channels=track.channels,
            atmos=track.atmos,
            original=track.original,
        )


class SubtitleTrackModel(ContractModel):
    """The contract's ``SubtitleTrack``: one subtitle of a video.

    Attributes:
        language: Its language's code; ``None`` when nothing names it.
        forced: Whether it holds the forced lines only.
        external: Whether it is a file beside the video.
        original: Whether its file says it is in the original language without saying which.
    """

    language: str | None
    forced: bool
    external: bool
    original: bool

    @classmethod
    def from_track(cls, track: SubtitleTrack) -> SubtitleTrackModel:
        """Map one subtitle.

        Args:
            track: The service's subtitle.

        Returns:
            The body.
        """
        return cls(language=track.language, forced=track.forced, external=track.external, original=track.original)


class VideoTracksModel(ContractModel):
    """The contract's ``VideoTracks``: what a video holds, read from the file itself.

    Attributes:
        resolution: Its resolution.
        codec: Its video codec.
        audio: Its audio tracks.
        subtitles: Its subtitles.
    """

    resolution: str | None
    codec: str | None
    audio: list[AudioTrackModel]
    subtitles: list[SubtitleTrackModel]

    @classmethod
    def from_tracks(cls, tracks: VideoTracks) -> VideoTracksModel:
        """Map a video's tracks.

        Args:
            tracks: The service's tracks.

        Returns:
            The body.
        """
        return cls(
            resolution=tracks.resolution,
            codec=tracks.codec,
            audio=[AudioTrackModel.from_track(one) for one in tracks.audio],
            subtitles=[SubtitleTrackModel.from_track(one) for one in tracks.subtitles],
        )


class VideoFileModel(ContractModel):
    """The contract's ``VideoFile``: one video of a medium, as it is filed.

    Attributes:
        name: The file's own name.
        size_bytes: Its size, in bytes.
        tracks: Its quality, its audio and its subtitles; ``None`` while no pass has read it.
    """

    name: str
    size_bytes: int
    tracks: VideoTracksModel | None

    @classmethod
    def from_video(cls, video: VideoFile) -> VideoFileModel:
        """Map one video.

        Args:
            video: The service's video.

        Returns:
            The body.
        """
        return cls(
            name=video.name,
            size_bytes=video.size_bytes,
            tracks=VideoTracksModel.from_tracks(video.tracks) if video.tracks is not None else None,
        )


class MediaFiles(ContractModel):
    """``readMediaFiles``'s answer: what a deletion of the medium would remove, as the disk holds it.

    Attributes:
        videos: Its videos by name and size, an episode each for a show.
        trailer_files: How many trailers its media folders hold.
        trailer_bytes: Their size together, in bytes.
        side_files: How many other files its media folders hold.
        side_bytes: Their size together, in bytes.
        unread: How many of its media folders could not be measured; the figures leave them out.
        unplaced_subtitles: The subtitle files of a show that no episode is known to go with.
        unplaced_videos: The names of a show's videos that are no known episode's, counted nowhere.
    """

    videos: list[VideoFileModel]
    trailer_files: int
    trailer_bytes: int
    side_files: int
    side_bytes: int
    unread: int
    unplaced_subtitles: list[SubtitleTrackModel]
    unplaced_videos: list[str]

    @classmethod
    def from_files(cls, files: MediumFiles) -> MediaFiles:
        """Map a medium's files.

        Args:
            files: The service's files.

        Returns:
            The body.
        """
        return cls(
            videos=[VideoFileModel.from_video(video) for video in files.videos],
            trailer_files=files.trailer_files,
            trailer_bytes=files.trailer_bytes,
            side_files=files.side_files,
            side_bytes=files.side_bytes,
            unread=files.unread,
            unplaced_subtitles=[SubtitleTrackModel.from_track(one) for one in files.unplaced_subtitles],
            unplaced_videos=list(files.unplaced_videos),
        )


class RescrapeQueued(ContractModel):
    """``rescrapeMedia``'s 202: the ask accepted, running or visibly in file.

    Attributes:
        provider: The provider the medium was named at.
        provider_id: Its id there.
        queued: Whether the ask waits for something (another run, a tunnel, a command that writes, the
            pipeline's pause, a supervisor that does not answer).
        run_uid: The uid of the request answering the ask (the run to follow once admitted); always set.
    """

    provider: str
    provider_id: str
    queued: bool
    run_uid: str | None

    @classmethod
    def from_acceptance(cls, accepted: RescrapeAccepted) -> RescrapeQueued:
        """Map the service's acceptance.

        Args:
            accepted: The acceptance.

        Returns:
            The body.
        """
        return cls(
            provider=accepted.provider.value,
            provider_id=accepted.provider_id,
            queued=accepted.queued,
            run_uid=accepted.run_uid,
        )
