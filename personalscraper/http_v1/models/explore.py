"""The exploration pages' bodies: a person, a studio, their titles, and a saga's."""

from __future__ import annotations

from datetime import date
from typing import Literal

from personalscraper.app.library.explore import (
    ExploreTitle,
    PersonTitles,
    PersonView,
    SagaTitles,
    StudioTitles,
    StudioView,
    Tally,
)
from personalscraper.http_v1.contract import ContractModel
from personalscraper.http_v1.models.media import ProviderIdValue

__all__ = ["ExplorePersonModel", "ExploreStudioModel", "PersonTitlesModel", "SagaTitlesModel", "StudioTitlesModel"]

type TitleKind = Literal["movie", "show"]
type PersonJob = Literal["acting", "directing", "writing", "producing"]
type PersonSectionName = Literal["released", "upcoming", "undated", "self", "minor"]
type StudioSectionName = Literal["released", "upcoming", "undated"]
type CompanyOf = Literal["studio", "network"]


class PossessionTallyModel(ContractModel):
    """The contract's ``PossessionTally``, over every page of a section.

    Attributes:
        held: Held, whole or in part.
        followed: Not held, followed by the account.
        missing: Neither held nor followed.
    """

    held: int
    followed: int
    missing: int

    @classmethod
    def from_tally(cls, tally: Tally) -> PossessionTallyModel:
        """Map the counts.

        Args:
            tally: The service's.

        Returns:
            The body.
        """
        return cls(held=tally.held, followed=tally.followed, missing=tally.missing)


class ExploreTitleModel(ContractModel):
    """The contract's ``ExploreTitle``: one title of a list, and where it stands.

    Attributes:
        kind: ``movie`` or ``show``.
        tmdb_id: Its TMDB id.
        title: Its title.
        year: Its year, or ``None`` when undated.
        release_date: Its release (or first air) date, or ``None``.
        poster: Its poster's address, or ``None``.
        roles: The characters played or the jobs done; empty in a studio's list.
        group: ``main``, ``self`` or ``minor``; ``main`` in a studio's list.
        upcoming: Dated after today.
        state: ``held``, ``partial``, ``followed``, ``none`` or ``unknown``.
        followed: The account follows it.
        followed_by_others: Unassigned for an account that may not see others' asks.
        refused: The account refused it.
        ids: The ids its sheet opens by.
        held_seasons: A show held in part: unassigned otherwise.
        total_seasons: Likewise.
        estimated_bytes: A film not held; unassigned otherwise.
    """

    kind: TitleKind
    tmdb_id: int
    title: str
    year: int | None
    release_date: str | None
    poster: str | None
    roles: list[str]
    group: Literal["main", "self", "minor"]
    upcoming: bool
    state: Literal["held", "partial", "followed", "none", "unknown"]
    followed: bool
    followed_by_others: bool | None = None
    refused: bool
    ids: dict[str, ProviderIdValue]
    held_seasons: int | None = None
    total_seasons: int | None = None
    estimated_bytes: int | None = None

    @classmethod
    def from_title(cls, one: ExploreTitle) -> ExploreTitleModel:
        """Map one title.

        Args:
            one: The service's title.

        Returns:
            The body.
        """
        head = (one.release_date or "")[:4]
        optional = {
            name: value
            for name, value in (
                ("followed_by_others", one.mark.followed_by_others),
                ("held_seasons", one.mark.held_seasons),
                ("total_seasons", one.mark.total_seasons),
                ("estimated_bytes", one.mark.estimated_bytes),
            )
            if value is not None
        }
        return cls(
            kind=one.kind,
            tmdb_id=one.tmdb_id,
            title=one.title,
            year=int(head) if head.isdigit() else None,
            release_date=one.release_date,
            poster=one.poster,
            roles=list(one.roles),
            group=one.group,
            upcoming=one.upcoming,
            state=one.mark.state,
            followed=one.mark.followed,
            refused=one.mark.refused,
            ids=dict(one.mark.ids),
            **optional,  # type: ignore[arg-type]
        )


class PersonJobModel(ContractModel):
    """The contract's ``PersonJob``.

    Attributes:
        job: The job.
        movies: Films.
        shows: Shows.
    """

    job: PersonJob
    movies: int
    shows: int


class ExplorePersonModel(ContractModel):
    """The contract's ``ExplorePerson``: a person's page header.

    Attributes:
        id: Their TMDB id.
        name: Their name.
        portrait: Their portrait, or ``None``.
        birth_date: Or ``None``.
        death_date: Or ``None``.
        default_job: The job the page opens on.
        jobs: The jobs with a title.
        totals: Every title of the person, each once; unassigned for an account served only what is held.
        gender: Unassigned when TMDB says neither.
        kept_from: Assigned when the provider did not answer: the date of the list served.
    """

    id: int
    name: str
    portrait: str | None
    birth_date: str | None
    death_date: str | None
    default_job: PersonJob
    jobs: list[PersonJobModel]
    totals: PossessionTallyModel | None = None
    gender: Literal["female", "male"] | None = None
    kept_from: date | None = None

    @classmethod
    def from_view(cls, view: PersonView) -> ExplorePersonModel:
        """Map a header.

        Args:
            view: The service's view.

        Returns:
            The body.
        """
        kept: dict[str, object] = {} if view.kept_from is None else {"kept_from": view.kept_from}
        if view.totals is not None:
            kept["totals"] = PossessionTallyModel.from_tally(view.totals)
        if view.gender is not None:
            kept["gender"] = view.gender
        return cls(
            id=view.id,
            name=view.name,
            portrait=view.portrait,
            birth_date=view.birth_date,
            death_date=view.death_date,
            default_job=view.default_job,
            jobs=[PersonJobModel(job=one.job, movies=one.movies, shows=one.shows) for one in view.jobs],
            **kept,  # type: ignore[arg-type]
        )


class SectionCountsModel(ContractModel):
    """The contract's ``SectionCounts``.

    Attributes:
        released: Out, newest first.
        upcoming: Dated after today.
        undated: With no date.
        self: Appearances as oneself, talk, news and reality shows.
        minor: Small parts and voices.
    """

    released: int
    upcoming: int
    undated: int
    self: int
    minor: int


class CatalogueKindsModel(ContractModel):
    """The contract's ``CatalogueKinds``: how many titles of each kind.

    Attributes:
        movies: Films.
        shows: Shows.
    """

    movies: int
    shows: int


class PersonTitlesModel(ContractModel):
    """The contract's ``PersonTitles``: one page of one section.

    Attributes:
        kind: Films or shows.
        job: The job.
        section: The section.
        items: The titles.
        page: From 1.
        page_count: Pages of the section.
        total: Titles of the section.
        sections: The counts of every section of this kind and job.
        kinds: The films and shows of this job.
        tally: Unassigned for an account served only what is held.
        possession_unknown: The library could not be read whole.
        kept_from: As on the header.
    """

    kind: TitleKind
    job: PersonJob
    section: PersonSectionName
    items: list[ExploreTitleModel]
    page: int
    page_count: int
    total: int
    sections: SectionCountsModel
    kinds: CatalogueKindsModel
    tally: PossessionTallyModel | None = None
    possession_unknown: bool
    kept_from: date | None = None

    @classmethod
    def from_read(cls, read: PersonTitles) -> PersonTitlesModel:
        """Map a page.

        Args:
            read: The service's page.

        Returns:
            The body.
        """
        more: dict[str, object] = {}
        if read.tally is not None:
            more["tally"] = PossessionTallyModel.from_tally(read.tally)
        if read.kept_from is not None:
            more["kept_from"] = read.kept_from
        return cls(
            kind=read.kind,
            job=read.job,
            section=read.section,
            items=[ExploreTitleModel.from_title(one) for one in read.items],
            page=read.page,
            page_count=read.page_count,
            total=read.total,
            sections=SectionCountsModel.model_validate(read.sections),
            kinds=CatalogueKindsModel(movies=read.movies, shows=read.shows),
            possession_unknown=read.possession_unknown,
            **more,  # type: ignore[arg-type]
        )


class CompanyRefModel(ContractModel):
    """The contract's ``CompanyRef``: the company that owns a studio.

    Attributes:
        id: Its TMDB id.
        name: Its name.
    """

    id: int
    name: str


class ExploreStudioModel(ContractModel):
    """The contract's ``ExploreStudio``: a studio's or a network's page header.

    Attributes:
        id: Its TMDB id.
        of: ``studio`` or ``network``.
        name: Its name.
        logo: Or ``None``.
        country: Its country code, possibly empty.
        headquarters: Possibly empty.
        parent: The owner, or ``None``.
        movies: Every film TMDB counts; unassigned for an account served only what is held.
        shows: Every show, likewise.
        totals: How the released titles stand, for a studio of at most two hundred; unassigned otherwise.
        kept_from: As on a person's header.
    """

    id: int
    of: CompanyOf
    name: str
    logo: str | None
    country: str
    headquarters: str
    parent: CompanyRefModel | None
    movies: int | None = None
    shows: int | None = None
    totals: PossessionTallyModel | None = None
    kept_from: date | None = None

    @classmethod
    def from_view(cls, view: StudioView) -> ExploreStudioModel:
        """Map a header.

        Args:
            view: The service's view.

        Returns:
            The body.
        """
        more: dict[str, object] = {
            name: value
            for name, value in (("movies", view.movies), ("shows", view.shows), ("kept_from", view.kept_from))
            if value is not None
        }
        if view.totals is not None:
            more["totals"] = PossessionTallyModel.from_tally(view.totals)
        parent = None if view.parent_id is None else CompanyRefModel(id=view.parent_id, name=view.parent_name)
        return cls(
            id=view.id,
            of=view.of,
            name=view.name,
            logo=view.logo,
            country=view.country,
            headquarters=view.headquarters,
            parent=parent,
            **more,  # type: ignore[arg-type]
        )


class StudioTitlesModel(ContractModel):
    """The contract's ``StudioTitles``: one page of a studio's or a network's titles.

    Attributes:
        kind: Films or shows.
        section: Released, upcoming or undated.
        all: The released list is not held to its two floors.
        year: The year asked, or ``None``.
        items: The titles.
        page: From 1.
        page_count: Pages.
        total: Titles answering what was asked.
        complete: ``False`` when the list stops short of what the studio has.
        possession_unknown: The library could not be read whole.
        kept_from: As on a person's header.
    """

    kind: TitleKind
    section: StudioSectionName
    all: bool
    year: int | None
    items: list[ExploreTitleModel]
    page: int
    page_count: int
    total: int
    complete: bool
    possession_unknown: bool
    kept_from: date | None = None

    @classmethod
    def from_read(cls, read: StudioTitles) -> StudioTitlesModel:
        """Map a page.

        Args:
            read: The service's page.

        Returns:
            The body.
        """
        kept = {} if read.kept_from is None else {"kept_from": read.kept_from}
        return cls(
            kind=read.kind,
            section=read.section,
            all=read.everything,
            year=read.year,
            items=[ExploreTitleModel.from_title(one) for one in read.items],
            page=read.page,
            page_count=read.page_count,
            total=read.total,
            complete=read.complete,
            possession_unknown=read.possession_unknown,
            **kept,
        )


class SagaTitlesModel(ContractModel):
    """The contract's ``SagaTitles``: every film of a saga.

    Attributes:
        items: The films.
        possession_unknown: The library could not be read whole.
        kept_from: As on a person's header.
    """

    items: list[ExploreTitleModel]
    possession_unknown: bool
    kept_from: date | None = None

    @classmethod
    def from_read(cls, read: SagaTitles) -> SagaTitlesModel:
        """Map the list.

        Args:
            read: The service's.

        Returns:
            The body.
        """
        kept = {} if read.kept_from is None else {"kept_from": read.kept_from}
        return cls(
            items=[ExploreTitleModel.from_title(one) for one in read.items],
            possession_unknown=read.possession_unknown,
            **kept,
        )
