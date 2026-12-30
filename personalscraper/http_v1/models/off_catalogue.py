"""The bodies of the episodes the provider's catalogue does not know: the queue, a correction and its undo."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, WithJsonSchema

from personalscraper.app.library.episode_correction import (
    CorrectionBlock,
    CorrectionDone,
    CorrectionPreview,
    CorrectionState,
    CorrectionView,
    EpisodeTarget,
)
from personalscraper.app.library.identity import Provider
from personalscraper.app.library.off_catalogue import (
    AcceptedEpisode,
    CatalogueEpisode,
    OffCatalogueFile,
    OffCatalogueQueue,
    OffCatalogueShow,
    ShownFile,
    UnplacedShow,
)
from personalscraper.http_v1.contract import ContractModel
from personalscraper.http_v1.models.library import MediaRefModel

BlockOrNone = Annotated[
    CorrectionBlock | None,
    WithJsonSchema({"type": ["string", "null"], "enum": [*(block.value for block in CorrectionBlock), None]}),
]
_Epoch = Annotated[float, Field(description="epoch seconds")]
_Number = Annotated[int, Field(ge=0, le=9999)]

#: How many episodes one answer takes: a whole show, and more than any season.
MAX_ACCEPTED = 2000


class CatalogueSeasonModel(ContractModel):
    """What the catalogue holds of one season.

    Attributes:
        season: Its number, 0 for the specials.
        episodes: How many episodes.
        last: The last one's number.
    """

    season: int
    episodes: int
    last: int


class CatalogueEpisodeModel(ContractModel):
    """One episode of the catalogue.

    Attributes:
        season: Its season.
        episode: Its number.
        title: Its title, ``None`` when the catalogue has none.
        air_date: Its date, ``YYYY-MM-DD``, ``None`` when the catalogue has none.
    """

    season: int
    episode: int
    title: str | None
    air_date: str | None

    @classmethod
    def of(cls, one: CatalogueEpisode) -> CatalogueEpisodeModel:
        """Map an episode.

        Args:
            one: The catalogue's.

        Returns:
            The body.
        """
        aired = None if one.air_date is None else one.air_date.isoformat()
        return cls(season=one.season, episode=one.episode, title=one.title, air_date=aired)


class OffCatalogueFileModel(ContractModel):
    """One file of the library the catalogue does not know.

    Attributes:
        id: What a correction names.
        name: Its name.
        folder: Its folder below the disk's root.
        disk: Its disk.
        size_bytes: Its size.
        season: The season it is filed under, 0 for a special.
        episode: Its number there, the first one when it holds several.
        last_episode: The last one, ``episode`` itself for a single one.
        nearby: The catalogued episodes nearest to its number.
    """

    id: int
    name: str
    folder: str
    disk: str
    size_bytes: int
    season: int
    episode: int
    last_episode: int
    nearby: list[CatalogueEpisodeModel]

    @classmethod
    def of(cls, one: OffCatalogueFile) -> OffCatalogueFileModel:
        """Map a file.

        Args:
            one: The service's.

        Returns:
            The body.
        """
        file = one.file
        return cls(
            id=file.file_id,
            name=file.name,
            folder=file.directory.strip("/"),
            disk=file.disk,
            size_bytes=file.size_bytes,
            season=file.season,
            episode=file.first,
            last_episode=file.last,
            nearby=[CatalogueEpisodeModel.of(near) for near in one.nearby],
        )


class OffCatalogueShowModel(ContractModel):
    """A show and its files the catalogue does not know.

    Attributes:
        ref: Whose catalogue it is, and its id there.
        title: Its title.
        year: Its year.
        seasons: What the catalogue holds.
        files: The files, by season then episode.
        catalogue_read_at: When the catalogue was last read at its provider: an episode listed since is not known yet.
    """

    ref: MediaRefModel
    title: str
    year: int | None
    seasons: list[CatalogueSeasonModel]
    files: list[OffCatalogueFileModel]
    catalogue_read_at: _Epoch | None

    @classmethod
    def of(cls, show: OffCatalogueShow) -> OffCatalogueShowModel:
        """Map a show.

        Args:
            show: The service's.

        Returns:
            The body.
        """
        return cls(
            ref=MediaRefModel(provider=Provider(show.provider), provider_id=show.provider_id),
            title=show.title,
            year=show.year,
            seasons=[CatalogueSeasonModel.model_validate(_fields(one)) for one in show.seasons],
            files=[OffCatalogueFileModel.of(one) for one in show.files],
            catalogue_read_at=show.read_at,
        )


class EpisodeCorrectionModel(ContractModel):
    """A correction made lately that stands, as its files were read on the disk.

    Attributes:
        id: What its undo names.
        seen: Which act it is: an undo or a closing gives it back.
        title: The show.
        before: The video's name before.
        after: Its name once corrected.
        at: When.
        state: ``under_way``, ``corrected``, or ``stopped`` when it or its undo stopped on the way.
        block: Why it cannot be undone now, ``None`` when it can.
        closable: Whether it may be closed as it is: its undo will not go by itself.
        former_nfo: Whether it keeps the text of the former NFO, which closing it drops.
        ref: The show, by its catalogue; ``None`` when it has none, or is not known.
        stays: On ``stopped``, where each of its files is now, below the disk's root; ``None`` when that cannot be read.
        leaves: The NFO that came after the correction: an undo leaves it where it is.
        taken_by: On ``name_taken``, the file that bears one of the old names, when it is known.
    """

    id: int
    seen: str
    title: str
    before: str
    after: str
    at: _Epoch
    state: CorrectionState
    block: BlockOrNone
    closable: bool
    former_nfo: bool
    ref: MediaRefModel | None
    stays: list[str] | None
    leaves: list[str]
    taken_by: str | None

    @classmethod
    def of(cls, one: CorrectionView) -> EpisodeCorrectionModel:
        """Map a correction.

        Args:
            one: The service's.

        Returns:
            The body.
        """
        ref = None if one.show is None else MediaRefModel(provider=Provider(one.show[0]), provider_id=one.show[1])
        return cls(
            id=one.id,
            seen=one.seen,
            title=one.title,
            before=one.before,
            after=one.after,
            at=one.at,
            state=one.state,
            block=one.block,
            closable=one.closable,
            former_nfo=one.former_nfo,
            ref=ref,
            stays=None if one.stays is None else list(one.stays),
            leaves=list(one.leaves),
            taken_by=one.taken_by,
        )


class UnplacedFileModel(ContractModel):
    """One video of a show that no episode holds.

    Attributes:
        id: What tells it from the others of the answer.
        name: Its name.
        folder: Its folder below the disk's root.
        disk: Its disk.
        size_bytes: Its size.
    """

    id: int
    name: str
    folder: str
    disk: str
    size_bytes: int


class UnplacedShowModel(ContractModel):
    """A show and its videos that no episode holds.

    Attributes:
        ref: What its sheet is addressed by; ``None`` when it carries no provider id.
        title: Its title.
        year: Its year.
        files: The videos, by folder then name.
    """

    ref: MediaRefModel | None
    title: str
    year: int | None
    files: list[UnplacedFileModel]

    @classmethod
    def of(cls, show: UnplacedShow) -> UnplacedShowModel:
        """Map a show.

        Args:
            show: The service's.

        Returns:
            The body.
        """
        return cls(
            ref=None if show.key is None else MediaRefModel(provider=Provider(show.key[0]), provider_id=show.key[1]),
            title=show.title,
            year=show.year,
            files=[
                UnplacedFileModel(
                    id=one.file_id,
                    name=one.name,
                    folder=one.directory.strip("/"),
                    disk=one.disk,
                    size_bytes=one.size_bytes,
                )
                for one in show.files
            ],
        )


class OffCatalogueAnswer(ContractModel):
    """``readOffCatalogue``'s answer.

    Attributes:
        shows: The shows with a file nobody answered.
        accepted: The shows with a file somebody said is right, and those files.
        compared: How many shows with files were compared with their catalogue; none, and an empty queue says nothing.
        uncompared: How many shows have no provider id, or no catalogue read or filled: none of their files is listed.
        unplaced: The shows with a video no episode holds.
        corrections: The corrections made lately that stand: those that stopped, then the latest first.
    """

    shows: list[OffCatalogueShowModel]
    accepted: list[OffCatalogueShowModel]
    compared: int
    uncompared: int
    unplaced: list[UnplacedShowModel]
    corrections: list[EpisodeCorrectionModel]

    @classmethod
    def of(cls, queue: OffCatalogueQueue, corrections: tuple[CorrectionView, ...]) -> OffCatalogueAnswer:
        """Map the queue.

        Args:
            queue: The queue.
            corrections: The corrections.

        Returns:
            The body.
        """
        return cls(
            shows=[OffCatalogueShowModel.of(show) for show in queue.shows],
            accepted=[OffCatalogueShowModel.of(show) for show in queue.accepted],
            compared=queue.compared,
            uncompared=queue.uncompared,
            unplaced=[UnplacedShowModel.of(show) for show in queue.unplaced],
            corrections=[EpisodeCorrectionModel.of(one) for one in corrections],
        )


class OffCatalogueEpisode(ContractModel):
    """A file of the queue as it was shown: its show, its numbers, its name and its size.

    Attributes:
        ref: Whose catalogue it is, and the show's id there.
        season: Its season.
        episode: Its first number.
        last_episode: Its last one.
        name: Its name.
        size_bytes: Its size.
    """

    ref: MediaRefModel
    season: _Number
    episode: _Number
    last_episode: _Number
    name: Annotated[str, Field(max_length=1000)]
    size_bytes: Annotated[int, Field(ge=0)]

    def shown(self) -> ShownFile:
        """The service's name for it.

        Returns:
            The file, as it was shown.
        """
        ref = self.ref
        episodes = AcceptedEpisode(ref.provider.value, ref.provider_id, self.season, self.episode, self.last_episode)
        return ShownFile(episodes, self.name, self.size_bytes)


class AcceptOffCatalogueBody(ContractModel):
    """``acceptOffCatalogue``'s request.

    Attributes:
        episodes: The files answered, every one shown under their numbers.
        accepted: ``true`` when they are right as they are; ``false`` takes that back.
    """

    episodes: Annotated[list[OffCatalogueEpisode], Field(min_length=1, max_length=MAX_ACCEPTED)]
    accepted: bool


class AcceptedOffCatalogue(ContractModel):
    """``acceptOffCatalogue``'s answer.

    Attributes:
        episodes: How many files were taken: all of those named.
    """

    episodes: int


class EpisodeRename(ContractModel):
    """One file a correction renames.

    Attributes:
        before: Its name.
        after: Its name once corrected.
    """

    before: str
    after: str


class EpisodeCorrectionPreview(ContractModel):
    """``previewEpisodeCorrection``'s answer.

    Attributes:
        title: The show.
        episodes: The title of each episode it is said to be, ``None`` where the catalogue has none.
        folder: The folder it goes to, below the disk's root; empty when it cannot be done.
        renames: Every file renamed, the video first; empty when it cannot be done.
        left: The files of its episode that keep their name, since whose they are cannot be told.
        rewrites_nfo: Whether its NFO is written again.
        block: Why it cannot be done, ``None`` when it can.
        taken_by: On ``name_taken``, the file that bears one of the names, when it is known.
        replaces_nfo: The NFO an earlier correction wrote under the new name, which this one's replaces.
        seen: What ``correctEpisode`` gives back; empty when it cannot be done.
        holds: On ``episode_held``, the files that stand at that episode already.
        copies_to: The disk the files are copied to when it is not theirs; ``None`` otherwise.
        new_folder: The folder made for a show the library does not hold; ``None`` when the folder is there.
        new_folder_disk: The disk it is made on.
    """

    title: str
    episodes: list[str | None]
    folder: str
    renames: list[EpisodeRename]
    left: list[str]
    rewrites_nfo: bool
    block: BlockOrNone
    taken_by: str | None
    replaces_nfo: str | None
    seen: str
    holds: list[str]
    copies_to: str | None
    new_folder: str | None
    new_folder_disk: str | None

    @classmethod
    def of(cls, preview: CorrectionPreview) -> EpisodeCorrectionPreview:
        """Map a preview.

        Args:
            preview: The service's.

        Returns:
            The body.
        """
        return cls(
            title=preview.title,
            episodes=list(preview.episodes),
            folder=preview.folder,
            renames=[EpisodeRename(before=before, after=after) for before, after in preview.renames],
            left=list(preview.left),
            rewrites_nfo=preview.rewrites_nfo,
            block=preview.block,
            taken_by=preview.taken_by,
            replaces_nfo=preview.replaces_nfo,
            seen=preview.seen,
            holds=list(preview.holds),
            copies_to=preview.copies_to,
            new_folder=preview.new_folder,
            new_folder_disk=preview.new_folder_disk,
        )


class CorrectEpisodeBody(ContractModel):
    """``correctEpisode``'s request: what the file is, and the preview confirmed.

    Attributes:
        season: The season, 0 for a special.
        episode: Its first episode.
        last_episode: Its last one.
        seen: The preview's.
        to: The show the file belongs to, when it is not the one it is filed under.
    """

    season: _Number
    episode: _Number
    last_episode: _Number
    seen: str
    to: MediaRefModel | None = None

    def target(self) -> EpisodeTarget:
        """The service's name for it.

        Returns:
            The target.
        """
        show = None if self.to is None else (self.to.provider.value, self.to.provider_id)
        return EpisodeTarget(self.season, self.episode, self.last_episode, show)


class CorrectionBody(ContractModel):
    """``undoEpisodeCorrection``'s and ``dismissEpisodeCorrection``'s request.

    Attributes:
        seen: The ``seen`` the correction was shown with: its number alone does not say of what file it is.
    """

    seen: str


class EpisodeCorrected(ContractModel):
    """``correctEpisode``'s and ``undoEpisodeCorrection``'s answer.

    Attributes:
        status: ``done``, or ``queued`` when something holds the folders: the act waits its turn.
        act: On ``queued``, the act; ``None`` otherwise.
        correction: On ``done``, what an undo names; ``None`` otherwise.
        title: On ``done``, the show.
        name: On ``done``, its name now.
        files: On ``done``, how many files were renamed.
        leaves: On ``done``, the NFO that came after the correction, which its undo left where it is.
    """

    status: Literal["done", "queued"]
    act: str | None
    correction: int | None
    title: str | None
    name: str | None
    files: int
    leaves: list[str]

    @classmethod
    def of(cls, answer: CorrectionDone | str) -> EpisodeCorrected:
        """Map what became of the act.

        Args:
            answer: What was done, or the uid of the act that waits.

        Returns:
            The body.
        """
        if isinstance(answer, str):
            return cls(status="queued", act=answer, correction=None, title=None, name=None, files=0, leaves=[])
        return cls(
            status="done",
            act=None,
            correction=answer.id,
            title=answer.title,
            name=answer.name,
            files=answer.files,
            leaves=list(answer.left),
        )


class CorrectionClosed(ContractModel):
    """``dismissEpisodeCorrection``'s answer.

    Attributes:
        status: ``done``, or ``queued`` while something writes the index: the act waits its turn.
        act: On ``queued``, the act; ``None`` otherwise.
        correction: What is closed.
    """

    status: Literal["done", "queued"]
    act: str | None
    correction: int


def _fields(one: object) -> dict[str, object]:
    """The fields of a slotted dataclass, for a body of the same names.

    Args:
        one: The dataclass.

    Returns:
        Its fields.
    """
    return {name: getattr(one, name) for name in one.__dataclass_fields__}  # type: ignore[attr-defined]
