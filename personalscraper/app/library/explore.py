"""``Exploration``: a person's titles, a studio's and a saga's, crossed with the library and the account's follows.

The lists are the provider's, read once for a page and kept five minutes in memory; the marks
(:mod:`~personalscraper.app.library.explore_marks`) are read fresh at each display. The last list read of each page is
kept thirty days in ``acquire.db`` and served with its date when the provider does not answer.

An account that may not ask for a title (``acquisition.request``) receives only what the library holds, and no count
that would say what is missing.

Calls to TMDB per page opened: a person, one for the header and every list of it. A studio, three (its record, its
films' count, its shows'), then one for each page of twenty titles; a network, two; a saga, one. A studio of at most
:data:`WHOLE_TITLES` titles is also read whole for its header's counts, ten pages at most. For an account that may only
read the library, a studio's titles are read up to :data:`SCAN_PAGES` pages, once, then kept.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any, Final, Literal, Protocol

import requests

from personalscraper.acquire.errors import AcquireLockError
from personalscraper.acquire.provider_title import ProviderTitle
from personalscraper.app.accounts.authorise import requires
from personalscraper.app.accounts.rights import Right
from personalscraper.app.errors import AppNotFound, RefusalCode, provider_refusal
from personalscraper.core import ApiError, CircuitOpenError, MediaType
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.api.metadata._tmdb_catalogue import CatalogueTitle, CreditGroup, CreditJob
    from personalscraper.api.metadata._tmdb_explore import CompanyKind, CompanyPage, CompanyRecord, PersonRecord
    from personalscraper.app.accounts.actor import Actor
    from personalscraper.app.library.explore_marks import Marked, Marker

log = get_logger("app.library.explore")

#: What a call raises when the provider or the way to it fails; anything else is a defect of ours.
_TRANSPORT_FAILURES: Final = (ApiError, CircuitOpenError, requests.RequestException)

__all__ = [
    "PAGE_SIZE",
    "SCAN_PAGES",
    "Exploration",
    "ExploreCatalogue",
    "ExploreTitle",
    "PersonTitles",
    "PersonView",
    "SagaTitles",
    "StudioTitles",
    "StudioView",
]

type Kind = Literal["movie", "show"]
type PersonSection = Literal["released", "upcoming", "undated", "self", "minor"]
type StudioSection = Literal["released", "upcoming", "undated"]

#: Titles a page of a list holds, as a page of TMDB does.
PAGE_SIZE: Final[int] = 20
#: Pages of each kind read of a studio for an account that receives only what is held.
SCAN_PAGES: Final[int] = 15
#: The most films and shows, together, a studio may count for its header to say how they stand: ten pages.
WHOLE_TITLES: Final[int] = 200
#: Pages read from the end of a studio's list to find its undated titles, which TMDB lays last.
_UNDATED_PAGES: Final[int] = 5

_CACHE_TTL_S: Final[float] = 300.0
_CACHE_ENTRIES: Final[int] = 64
_READERS: Final[int] = 5

_JOBS: Final[tuple[CreditJob, ...]] = ("acting", "directing", "writing", "producing")
_DEPARTMENTS: Final[Mapping[str, CreditJob]] = {
    "Acting": "acting",
    "Directing": "directing",
    "Writing": "writing",
    "Production": "producing",
}
_PROVIDER: Final = "tmdb"


class ExploreCatalogue(Protocol):
    """The provider's reads behind these pages (``TmdbExploreReads``)."""

    def person_record(self, person_id: int) -> PersonRecord:
        """Read a person and their titles."""
        ...

    def saga_films(self, saga_id: int) -> tuple[CatalogueTitle, ...]:
        """Read the films of a saga."""
        ...

    def company_record(self, of: CompanyKind, company_id: int) -> CompanyRecord:
        """Read a studio's or a network's record."""
        ...

    def company_page(
        self,
        of: CompanyKind,
        company_id: int,
        media_type: MediaType,
        *,
        page: int = 1,
        ascending: bool = False,
        popular: bool = False,
        released_from: str | None = None,
        released_to: str | None = None,
        year: int | None = None,
        known_only: bool = False,
    ) -> CompanyPage:
        """Read one page of a company's titles."""
        ...


@dataclass(frozen=True)
class ExploreTitle:
    """One title of a list, as its account reads it.

    Attributes:
        kind: ``"movie"`` or ``"show"``.
        tmdb_id: Its TMDB id.
        title: Its title in the metadata language.
        release_date: Its release (or first air) date, ISO, or ``None``.
        poster: Its poster's address, or ``None``.
        roles: The characters played or the jobs done; empty in a studio's list.
        group: The part's weight: a real one, an appearance as oneself, a small part or voice. ``main`` in a studio's
            list.
        upcoming: It is dated after today.
        mark: Where it stands.
    """

    kind: Kind
    tmdb_id: int
    title: str
    release_date: str | None
    poster: str | None
    roles: tuple[str, ...]
    group: CreditGroup
    upcoming: bool
    mark: Marked


@dataclass(frozen=True)
class JobCount:
    """How many titles a person has in one job.

    Attributes:
        job: The job.
        movies: Films.
        shows: Shows.
    """

    job: CreditJob
    movies: int
    shows: int


@dataclass(frozen=True)
class PersonView:
    """A person's page header.

    Attributes:
        id: Their TMDB id.
        name: Their name.
        portrait: Their portrait, or ``None``.
        birth_date: ISO, or ``None``.
        death_date: ISO, or ``None``.
        default_job: The job the page opens on.
        jobs: The jobs with at least one title the account is served.
        totals: How every title of the person stands, each counted once; ``None`` for an account that is served only
            what is held.
        kept_from: The date of the kept list served because the provider did not answer, else ``None``.
        gender: ``"female"``, ``"male"`` or ``None``.
    """

    id: int
    name: str
    portrait: str | None
    birth_date: str | None
    death_date: str | None
    default_job: CreditJob
    jobs: tuple[JobCount, ...]
    totals: Tally | None
    kept_from: date | None
    gender: str | None = None


@dataclass(frozen=True)
class Tally:
    """How some titles stand, each in one group at most.

    Attributes:
        held: Held, whole or in part.
        followed: Not held, followed by the account.
        missing: Neither held nor followed.
    """

    held: int
    followed: int
    missing: int


@dataclass(frozen=True)
class PersonTitles:
    """One page of one section of a person's titles.

    Attributes:
        kind: Films or shows.
        job: The job.
        section: The section.
        items: The titles: newest first, the upcoming ones nearest first, the undated ones by title.
        page: The page, from 1.
        page_count: How many pages the section has.
        total: How many titles it has.
        sections: How many titles each section of this kind and job has.
        movies: Films of this job, every section.
        shows: Shows of it.
        tally: How the whole section stands; ``None`` for an account that is served only what is held.
        possession_unknown: The library could not be read whole.
        kept_from: As :attr:`PersonView.kept_from`.
    """

    kind: Kind
    job: CreditJob
    section: PersonSection
    items: tuple[ExploreTitle, ...]
    page: int
    page_count: int
    total: int
    sections: Mapping[PersonSection, int]
    movies: int
    shows: int
    tally: Tally | None
    possession_unknown: bool
    kept_from: date | None


@dataclass(frozen=True)
class StudioView:
    """A studio's or a network's page header.

    Attributes:
        id: Its TMDB id.
        of: A studio or a network.
        name: Its name.
        logo: Its logo, or ``None``.
        country: Its country code, possibly empty.
        headquarters: Where it sits, possibly empty.
        parent_id: The company that owns it, or ``None``.
        parent_name: Its name, possibly empty.
        movies: How many films TMDB counts for it, every one of them; ``None`` for an account that is served only
            what is held.
        shows: Its shows, likewise.
        totals: How its released titles stand, for a studio small enough to be read whole
            (:data:`WHOLE_TITLES`); ``None`` for a larger one and for an account served only what is held.
        kept_from: As :attr:`PersonView.kept_from`.
    """

    id: int
    of: CompanyKind
    name: str
    logo: str | None
    country: str
    headquarters: str
    parent_id: int | None
    parent_name: str
    movies: int | None
    shows: int | None
    totals: Tally | None
    kept_from: date | None


@dataclass(frozen=True)
class StudioTitles:
    """One page of a studio's or a network's titles.

    Attributes:
        kind: Films or shows.
        section: Released (newest first), upcoming (nearest first) or undated.
        everything: The released list holds every title; otherwise only the known ones (some votes, and for a film a
            feature's length).
        year: The year asked, or ``None``.
        items: The titles.
        page: The page, from 1.
        page_count: How many pages there are.
        total: How many titles answer what was asked.
        complete: ``False`` when the list stops short of what the studio has: a held title may be missing from it.
        possession_unknown: The library could not be read whole.
        kept_from: As :attr:`PersonView.kept_from`.
    """

    kind: Kind
    section: StudioSection
    everything: bool
    year: int | None
    items: tuple[ExploreTitle, ...]
    page: int
    page_count: int
    total: int
    complete: bool
    possession_unknown: bool
    kept_from: date | None


@dataclass(frozen=True)
class SagaTitles:
    """A saga's films, every one of them.

    Attributes:
        items: The films: newest first, the undated ones last, by title.
        possession_unknown: The library could not be read whole.
        kept_from: As :attr:`PersonView.kept_from`.
    """

    items: tuple[ExploreTitle, ...]
    possession_unknown: bool
    kept_from: date | None


def _row(title: CatalogueTitle, group: CreditGroup = "main", roles: Sequence[str] = ()) -> dict[str, Any]:
    """The facts of one title, as they are cached and kept."""
    return {
        "kind": "show" if title.media_type == MediaType.TV else "movie",
        "id": title.tmdb_id,
        "title": title.title,
        "original": title.original_title,
        "date": title.release_date,
        "poster": title.poster,
        "popularity": title.popularity,
        "group": group,
        "roles": list(roles),
    }


def _match(row: Mapping[str, Any]) -> ProviderTitle:
    """The title as the library, the follows and the refusals are asked about it."""
    return ProviderTitle(
        kind=row["kind"],
        tmdb_id=row["id"],
        title=row["title"],
        original_title=row["original"],
        release_date=row["date"],
    )


def _section_of(row: Mapping[str, Any], today: str) -> PersonSection:
    """Where a person's title is listed."""
    if row["group"] != "main":
        return "self" if row["group"] == "self" else "minor"
    if row["date"] is None:
        return "undated"
    return "upcoming" if row["date"] > today else "released"


def _ordered(rows: list[dict[str, Any]], section: str) -> list[dict[str, Any]]:
    """Order a section's titles: newest first, the upcoming ones nearest first, the undated ones last, by title."""
    if section == "upcoming":
        return sorted(rows, key=lambda row: (row["date"], -row["popularity"]))
    dated = sorted((row for row in rows if row["date"]), key=lambda row: (row["date"], row["popularity"]), reverse=True)
    return dated + sorted((row for row in rows if not row["date"]), key=lambda row: row["title"].casefold())


def _is_held(mark: Marked) -> bool:
    """Whether the library holds the title, whole or in part."""
    return mark.possession in ("held", "partial")


def _tally(states: Sequence[Marked]) -> Tally:
    """How some titles stand, in three groups that never overlap; one in doubt is in none."""
    return Tally(
        held=sum(_is_held(one) for one in states),
        followed=sum(one.followed and not _is_held(one) for one in states),
        missing=sum(one.possession == "missing" and not one.followed for one in states),
    )


class Exploration:
    """The exploration pages' reads."""

    def __init__(
        self,
        *,
        catalogue: Callable[[], ExploreCatalogue | None],
        open_store: Callable[[], AcquireStore],
        marker: Marker,
        clock: Callable[[], float] = time.time,
    ) -> None:
        """Hold the seams; nothing is opened and no provider asked yet.

        Args:
            catalogue: The provider's client, ``None`` when it is not built (no key).
            open_store: Opens the acquire store for one call (closed after it), where the last lists are kept.
            marker: Says where each title stands.
            clock: Epoch seconds.
        """
        self._catalogue = catalogue
        self._open_store = open_store
        self._marker = marker
        self._clock = clock
        self._cache: OrderedDict[str, tuple[float, Any]] = OrderedDict()
        self._lock = threading.Lock()
        self._flights: dict[str, threading.Lock] = {}

    # ── a person ─────────────────────────────────────────────────────────

    @requires("readPerson")
    def read_person(self, actor: Actor, person_id: int) -> PersonView:
        """Read a person's page header.

        Args:
            actor: Who reads.
            person_id: Their TMDB id.

        Returns:
            The header, its jobs counted over the titles the account is served.

        Raises:
            AppNotFound: ``media.not_found`` when TMDB knows nobody under the id.
            AppUnavailable: ``provider.unavailable`` or ``provider.key_refused`` with no list kept; for an account
                served only what is held, ``library.unavailable`` never empties it: it reads as nothing held.
        """
        record, kept_from = self._person(person_id)
        counts = self._jobs(actor, record)
        totals = None
        if actor.holds(Right.ACQUISITION_REQUEST):
            everything = {(row["kind"], row["id"]): row for rows in record["credits"].values() for row in rows}
            marks, _ = self._marker.mark(actor, [_match(row) for row in everything.values()])
            totals = _tally(list(marks.values()))
        return PersonView(
            id=person_id,
            name=record["name"],
            portrait=record["portrait"],
            birth_date=record["birthday"],
            death_date=record["deathday"],
            default_job=_default_job(record["department"], [one.job for one in counts]),
            jobs=counts,
            totals=totals,
            kept_from=kept_from,
            gender=record.get("gender"),
        )

    @requires("readPersonTitles")
    def person_titles(
        self,
        actor: Actor,
        person_id: int,
        *,
        kind: Kind | None = None,
        job: CreditJob | None = None,
        section: PersonSection = "released",
        page: int = 1,
    ) -> PersonTitles:
        """Read one page of one section of a person's titles.

        Args:
            actor: Who reads.
            person_id: Their TMDB id.
            kind: Films or shows; films when none is said and there are some.
            job: The job; the one the person is known for when none is said.
            section: The section.
            page: The page, from 1.

        Returns:
            The page, with the counts of every section.

        Raises:
            AppNotFound: ``media.not_found`` when TMDB knows nobody under the id.
            AppUnavailable: As :meth:`read_person`.
        """
        record, kept_from = self._person(person_id)
        if job is None:
            job = _default_job(record["department"], [one for one in _JOBS if record["credits"].get(one)])
        rows: list[dict[str, Any]] = record["credits"].get(job, [])
        marks, unknown = self._marker.mark(actor, [_match(row) for row in rows])
        full = actor.holds(Right.ACQUISITION_REQUEST)
        if not full:
            rows = [row for row in rows if _is_held(marks[(row["kind"], row["id"])])]
        movies = sum(row["kind"] == "movie" for row in rows)
        shows = len(rows) - movies
        if kind is None:
            kind = "show" if shows and not movies else "movie"
        today = self._today().isoformat()
        sections: dict[PersonSection, int] = dict.fromkeys(("released", "upcoming", "undated", "self", "minor"), 0)
        picked: list[dict[str, Any]] = []
        for row in rows:
            if row["kind"] != kind:
                continue
            where = _section_of(row, today)
            sections[where] += 1
            if where == section:
                picked.append(row)
        picked = _ordered(picked, section)
        tally = _tally([marks[(row["kind"], row["id"])] for row in picked]) if full else None
        return PersonTitles(
            kind=kind,
            job=job,
            section=section,
            items=self._titles(picked[(page - 1) * PAGE_SIZE : page * PAGE_SIZE], marks, today),
            page=page,
            page_count=-(-len(picked) // PAGE_SIZE),
            total=len(picked),
            sections=sections,
            movies=movies,
            shows=shows,
            tally=tally,
            possession_unknown=unknown,
            kept_from=kept_from,
        )

    # ── a studio or a network ────────────────────────────────────────────

    @requires("readStudio")
    def read_studio(self, actor: Actor, studio_id: int, of: CompanyKind = "studio") -> StudioView:
        """Read a studio's or a network's page header.

        Args:
            actor: Who reads.
            studio_id: Its TMDB id.
            of: A studio or a network.

        Returns:
            The header, with how many titles TMDB counts for an account that may ask for one.

        Raises:
            AppNotFound: ``media.not_found`` when TMDB knows none under the id.
            AppUnavailable: ``provider.unavailable`` or ``provider.key_refused`` with nothing kept.
        """
        record, kept_from = self._read(
            f"company:{of}:{studio_id}", lambda client: asdict(client.company_record(of, studio_id))
        )
        totals: dict[str, int | None] = {"movie": None, "show": None}
        if actor.holds(Right.ACQUISITION_REQUEST):
            for kind, media_type in (("movie", MediaType.MOVIE), ("show", MediaType.TV)):
                if of == "network" and kind == "movie":
                    totals[kind] = 0
                    continue
                counted, since = self._read(
                    f"count:{of}:{studio_id}:{kind}",
                    lambda client, media_type=media_type: {  # type: ignore[misc]
                        "total": client.company_page(of, studio_id, media_type).total
                    },
                )
                totals[kind] = counted["total"]
                kept_from = kept_from or since
        movies, shows = totals["movie"], totals["show"]
        tally = None
        if movies is not None and shows is not None and 0 < movies + shows <= WHOLE_TITLES:
            tally, since = self._studio_tally(actor, of, studio_id)
            kept_from = kept_from or since
        return StudioView(
            id=studio_id,
            of=of,
            name=record["name"],
            logo=record["logo"],
            country=record["country"],
            headquarters=record["headquarters"],
            parent_id=record["parent_id"],
            parent_name=record["parent_name"],
            movies=movies,
            shows=shows,
            totals=tally,
            kept_from=kept_from,
        )

    @requires("readStudioTitles")
    def studio_titles(
        self,
        actor: Actor,
        studio_id: int,
        *,
        of: CompanyKind = "studio",
        kind: Kind | None = None,
        section: StudioSection = "released",
        everything: bool = False,
        year: int | None = None,
        page: int = 1,
    ) -> StudioTitles:
        """Read one page of a studio's or a network's titles.

        Args:
            actor: Who reads.
            studio_id: Its TMDB id.
            of: A studio or a network.
            kind: Films or shows; films for a studio, shows for a network when none is said.
            section: Released, upcoming or undated.
            everything: Lift the released list's two floors (votes, and a film's length).
            year: Only that year's titles (released and upcoming).
            page: The page, from 1.

        Returns:
            The page.

        Raises:
            AppNotFound: ``media.not_found`` when TMDB knows none under the id.
            AppUnavailable: ``provider.unavailable`` or ``provider.key_refused`` with no list kept.
        """
        kind = kind or ("show" if of == "network" else "movie")
        full = actor.holds(Right.ACQUISITION_REQUEST)
        today = self._today()
        found: dict[str, Any] = {"rows": [], "page_count": 0, "total": 0, "complete": True}
        kept_from = None
        if not (of == "network" and kind == "movie"):
            if not full:
                found, kept_from = self._read(
                    f"scan:{of}:{studio_id}:{kind}:{section}:{everything}:{year}",
                    lambda client: _scan(client, of, studio_id, kind, section, everything, year, today),
                )
            elif section == "undated":
                found, kept_from = self._read(
                    f"undated:{of}:{studio_id}:{kind}", lambda client: _undated(client, of, studio_id, kind)
                )
            else:
                found, kept_from = self._read(
                    f"titles:{of}:{studio_id}:{kind}:{section}:{everything}:{year}:{page}",
                    lambda client: _page(client, of, studio_id, kind, section, everything, year, page, today),
                )
        rows: list[dict[str, Any]] = found["rows"]
        marks, unknown = self._marker.mark(actor, [_match(row) for row in rows])
        total, page_count = found["total"], found["page_count"]
        if not full:
            rows = _ordered([row for row in rows if _is_held(marks[(row["kind"], row["id"])])], section)
        if not full or section == "undated":
            total, page_count = len(rows), -(-len(rows) // PAGE_SIZE)
            rows = rows[(page - 1) * PAGE_SIZE : page * PAGE_SIZE]
        return StudioTitles(
            kind=kind,
            section=section,
            everything=everything,
            year=year,
            items=self._titles(rows, marks, today.isoformat()),
            page=page,
            page_count=page_count,
            total=total,
            complete=found["complete"],
            possession_unknown=unknown,
            kept_from=kept_from,
        )

    def _studio_tally(self, actor: Actor, of: CompanyKind, studio_id: int) -> tuple[Tally, date | None]:
        """How every released title of a small studio stands, read once and kept as its lists are.

        Args:
            actor: The reader.
            of: A studio or a network.
            studio_id: Its TMDB id.

        Returns:
            The counts, and the date of a kept list when the provider did not answer.
        """
        rows: list[dict[str, Any]] = []
        kept_from = None
        kinds: tuple[Kind, ...] = ("show",) if of == "network" else ("movie", "show")
        for kind in kinds:
            found, since = self._read(
                f"scan:{of}:{studio_id}:{kind}:released:True:None",
                lambda client, kind=kind: _scan(  # type: ignore[misc]
                    client, of, studio_id, kind, "released", True, None, self._today()
                ),
            )
            rows.extend(found["rows"])
            kept_from = kept_from or since
        marks, _ = self._marker.mark(actor, [_match(row) for row in rows])
        return _tally(list(marks.values())), kept_from

    # ── a saga ───────────────────────────────────────────────────────────

    @requires("readSagaTitles")
    def saga_titles(self, actor: Actor, saga_id: int) -> SagaTitles:
        """Read a saga's films, released, announced and undated together.

        Args:
            actor: Who reads; needs ``acquisition.request``, the page listing what the library lacks.
            saga_id: The saga's TMDB id.

        Returns:
            The films, each where it stands.

        Raises:
            AppNotFound: ``media.not_found`` when TMDB knows no saga under the id.
            AppUnavailable: ``provider.unavailable`` or ``provider.key_refused`` with no list kept.
        """
        found, kept_from = self._read(
            f"saga:{saga_id}", lambda client: {"rows": [_row(one) for one in client.saga_films(saga_id)]}
        )
        rows = _ordered(found["rows"], "released")
        marks, unknown = self._marker.mark(actor, [_match(row) for row in rows])
        return SagaTitles(self._titles(rows, marks, self._today().isoformat()), unknown, kept_from)

    # ── inside ───────────────────────────────────────────────────────────

    def _today(self) -> date:
        """Today's date."""
        return datetime.fromtimestamp(self._clock()).date()

    @staticmethod
    def _titles(
        rows: Sequence[Mapping[str, Any]], marks: Mapping[tuple[str, int], Marked], today: str
    ) -> tuple[ExploreTitle, ...]:
        """The titles of a page, each with its mark."""
        return tuple(
            ExploreTitle(
                kind=row["kind"],
                tmdb_id=row["id"],
                title=row["title"],
                release_date=row["date"],
                poster=row["poster"],
                roles=tuple(row["roles"]),
                group=row["group"],
                upcoming=row["date"] is not None and row["date"] > today,
                mark=marks[(row["kind"], row["id"])],
            )
            for row in rows
        )

    def _person(self, person_id: int) -> tuple[dict[str, Any], date | None]:
        """Read a person's record, one call for the header and every list.

        Args:
            person_id: Their TMDB id.

        Returns:
            The record, and the date of the kept one when the provider did not answer.
        """

        def load(client: ExploreCatalogue) -> dict[str, Any]:
            """Ask the provider and keep the facts the pages show."""
            record = client.person_record(person_id)
            return {
                "name": record.name,
                "portrait": record.portrait,
                "birthday": record.birthday,
                "deathday": record.deathday,
                "department": record.department,
                "gender": record.gender,
                "credits": {
                    job: [_row(one.title, one.group, one.roles) for one in credits]
                    for job, credits in record.credits.items()
                },
            }

        return self._read(f"person:{person_id}", load)

    def _jobs(self, actor: Actor, record: Mapping[str, Any]) -> tuple[JobCount, ...]:
        """Count a person's titles by job, over those the account is served.

        Args:
            actor: The reader.
            record: The person's record.

        Returns:
            The jobs that have a title.
        """
        credits: dict[str, list[dict[str, Any]]] = record["credits"]
        if not actor.holds(Right.ACQUISITION_REQUEST):
            everything = {(row["kind"], row["id"]): row for rows in credits.values() for row in rows}
            marks, _ = self._marker.mark(actor, [_match(row) for row in everything.values()])
            credits = {
                job: [row for row in rows if _is_held(marks[(row["kind"], row["id"])])] for job, rows in credits.items()
            }
        counted = []
        for job in _JOBS:
            rows = credits.get(job, [])
            if rows:
                movies = sum(row["kind"] == "movie" for row in rows)
                counted.append(JobCount(job, movies, len(rows) - movies))
        return tuple(counted)

    def _read(self, key: str, load: Callable[[ExploreCatalogue], dict[str, Any]]) -> tuple[dict[str, Any], date | None]:
        """Read a list: from memory, else from the provider, else the one kept.

        One request at a time asks the provider for a key, so the header and the first list of a page opened
        together cost one call.

        Args:
            key: What is read.
            load: Asks the provider.

        Returns:
            The list, and the date it was kept on when the provider did not answer.

        Raises:
            AppNotFound: ``media.not_found`` when the provider knows nothing under the id.
            AppUnavailable: ``provider.unavailable`` or ``provider.key_refused``, with nothing kept.
        """
        with self._lock:
            flight = self._flights.setdefault(key, threading.Lock())
        try:
            with flight:
                with self._lock:
                    held = self._cache.get(key)
                    if held is not None and held[0] > self._clock():
                        self._cache.move_to_end(key)
                        return held[1], None
                client = self._catalogue()
                failure: BaseException = LookupError("no client configured")
                if client is not None:
                    try:
                        value = load(client)
                    except _TRANSPORT_FAILURES as exc:
                        if getattr(exc, "http_status", None) == 404:
                            raise AppNotFound(
                                "TMDB knows nothing under this id.",
                                code=RefusalCode.MEDIA_NOT_FOUND,
                                params={"provider": _PROVIDER},
                            ) from exc
                        failure = exc
                    else:
                        self._remember(key, value)
                        return value, None
                log.warning("app.library.explore.provider_unavailable", key=key, error=str(failure))
                kept = self._kept(key)
                if kept is None:
                    raise provider_refusal(_PROVIDER, failure) from failure
                return kept
        finally:
            with self._lock:
                self._flights.pop(key, None)

    def _remember(self, key: str, value: dict[str, Any]) -> None:
        """Keep a list just read: in memory for a while, and on disk for when the provider is down."""
        with self._lock:
            self._cache[key] = (self._clock() + _CACHE_TTL_S, value)
            self._cache.move_to_end(key)
            while len(self._cache) > _CACHE_ENTRIES:
                self._cache.popitem(last=False)
        try:
            with closing(self._open_store()) as store:
                store.explore.put(key, json.dumps(value, ensure_ascii=False), now=int(self._clock()))
        except (sqlite3.Error, AcquireLockError, OSError) as exc:  # a list not kept is still served
            log.warning("app.library.explore.not_kept", key=key, error=str(exc))

    def _kept(self, key: str) -> tuple[dict[str, Any], date] | None:
        """Read the list kept for a page, ``None`` when none is or it cannot be read."""
        try:
            with closing(self._open_store()) as store:
                kept = store.explore.get(key, now=int(self._clock()))
            if kept is None:
                return None
            return json.loads(kept[0]), datetime.fromtimestamp(kept[1]).date()
        except (sqlite3.Error, AcquireLockError, OSError, ValueError) as exc:
            log.warning("app.library.explore.kept_unread", key=key, error=str(exc))
            return None


def _default_job(department: str, jobs: Sequence[CreditJob]) -> CreditJob:
    """The job a person's page opens on: the one they are known for, else the first with a title."""
    known = _DEPARTMENTS.get(department)
    if known is not None and known in jobs:
        return known
    return jobs[0] if jobs else known or "acting"


def _bounds(section: StudioSection, everything: bool, today: date) -> dict[str, Any]:
    """What a section asks TMDB for; only the released list is held to the two floors."""
    if section == "upcoming":
        return {"released_from": (today + timedelta(days=1)).isoformat(), "ascending": True}
    return {"released_to": today.isoformat(), "known_only": not everything}


def _media(kind: Kind) -> MediaType:
    """The kind in the provider's words."""
    return MediaType.MOVIE if kind == "movie" else MediaType.TV


def _page(
    client: ExploreCatalogue,
    of: CompanyKind,
    studio_id: int,
    kind: Kind,
    section: StudioSection,
    everything: bool,
    year: int | None,
    page: int,
    today: date,
) -> dict[str, Any]:
    """Read one page of a section, one call."""
    read = client.company_page(of, studio_id, _media(kind), page=page, year=year, **_bounds(section, everything, today))
    return {
        "rows": [_row(one) for one in read.titles],
        "page_count": read.page_count,
        "total": read.total,
        "complete": True,
    }


def _scan(
    client: ExploreCatalogue,
    of: CompanyKind,
    studio_id: int,
    kind: Kind,
    section: StudioSection,
    everything: bool,
    year: int | None,
    today: date,
) -> dict[str, Any]:
    """Read a section's most popular titles up to :data:`SCAN_PAGES` pages, for what is held to be picked out.

    The library records no studio, so what it holds of one is found in the studio's own list. Nothing undated or
    upcoming is held, and neither is read.
    """
    if section != "released":
        return {"rows": [], "page_count": 0, "total": 0, "complete": True}

    def one(page: int) -> CompanyPage:
        """Read one page."""
        bounds = _bounds(section, everything, today)
        return client.company_page(of, studio_id, _media(kind), page=page, year=year, popular=True, **bounds)

    first = one(1)
    last = min(first.page_count, SCAN_PAGES)
    with ThreadPoolExecutor(max_workers=_READERS) as readers:
        pages = [first, *readers.map(one, range(2, last + 1))]
    rows = {title.tmdb_id: _row(title) for read in pages for title in read.titles}
    return {"rows": list(rows.values()), "page_count": 0, "total": 0, "complete": first.page_count <= SCAN_PAGES}


def _undated(client: ExploreCatalogue, of: CompanyKind, studio_id: int, kind: Kind) -> dict[str, Any]:
    """Read the undated titles, which TMDB lays after every dated one: the list's last pages."""
    first = client.company_page(of, studio_id, _media(kind))
    found: dict[int, dict[str, Any]] = {}
    complete = False
    for back, page in enumerate(range(first.page_count, 0, -1)):
        if back == _UNDATED_PAGES:
            break
        read = first if page == 1 else client.company_page(of, studio_id, _media(kind), page=page)
        found.update({one.tmdb_id: _row(one) for one in read.titles if one.release_date is None})
        if any(one.release_date is not None for one in read.titles):
            complete = True
            break
    else:
        complete = True
    rows = sorted(found.values(), key=lambda row: row["title"].casefold())
    return {"rows": rows, "page_count": 0, "total": 0, "complete": complete}
