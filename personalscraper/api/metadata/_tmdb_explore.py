"""TMDB's reads behind the exploration pages: a person and their titles, a studio or a network and theirs.

A mixin of :class:`~personalscraper.api.metadata.tmdb.TMDBClient` over the catalogue reads, so the calls go through
that client's one transport (rate limit, retries, circuit breaker). None is fail-soft: the pages tell « nothing »
from an outage by what these raise. A person is one call; a page of a company's titles is one call.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final, Literal, get_args

from personalscraper.api._contracts import ApiError, MediaType
from personalscraper.api.metadata._base import Recommendation
from personalscraper.api.metadata._tmdb_catalogue import (
    CatalogueTitle,
    Credit,
    CreditJob,
    TmdbCatalogueReads,
    _text,
    _titles_of,
    person_credits,
)
from personalscraper.api.metadata._tmdb_parsers import (
    LOGO_SIZE,
    PROFILE_SIZE,
    _build_image_url,
    parse_recommendations,
)

__all__ = ["CompanyKind", "CompanyPage", "CompanyRecord", "PersonRecord", "TmdbExploreReads"]

#: A production company and a broadcaster are numbered apart at TMDB, and are never one another.
type CompanyKind = Literal["studio", "network"]

#: The fewest votes, and the shortest length in minutes, of a film a studio's default list holds.
_KNOWN_VOTES: Final[int] = 10
_KNOWN_RUNTIME: Final[int] = 60

#: TMDB's show genres that are programmes rather than series to follow: news, reality, soap and talk.
_NON_SERIES_GENRES: Final[str] = "10763,10764,10766,10767"

#: The fewest votes of a title offered as popular: a burst of interest in an unknown one is not enough.
_POPULAR_VOTES: Final[int] = 200


@dataclass(frozen=True)
class PersonRecord:
    """A person and everything they worked on.

    Attributes:
        name: Their name.
        portrait: Their portrait's address, or ``None``.
        birthday: ISO date, or ``None``.
        deathday: ISO date, or ``None``.
        department: What TMDB says they are known for (``"Acting"``, ``"Directing"``…), possibly empty.
        credits: Their titles, by job; a job with none is left out.
        gender: ``"female"``, ``"male"``, or ``None`` when TMDB says neither.
    """

    name: str
    portrait: str | None
    birthday: str | None
    deathday: str | None
    department: str
    credits: Mapping[CreditJob, tuple[Credit, ...]]
    gender: str | None = None


@dataclass(frozen=True)
class CompanyRecord:
    """A studio or a network.

    Attributes:
        name: Its name.
        logo: Its logo's address, or ``None``.
        country: Its country code, possibly empty.
        headquarters: Where it sits, possibly empty.
        parent_id: The company that owns it, or ``None``.
        parent_name: That company's name, possibly empty.
    """

    name: str
    logo: str | None
    country: str
    headquarters: str
    parent_id: int | None
    parent_name: str


@dataclass(frozen=True)
class CompanyPage:
    """One page of a company's titles.

    Attributes:
        titles: Up to twenty titles, in the order asked.
        page_count: How many pages there are.
        total: How many titles TMDB counts for what was asked.
    """

    titles: tuple[CatalogueTitle, ...]
    page_count: int
    total: int


class TmdbExploreReads(TmdbCatalogueReads):
    """The exploration pages' reads, over the client's own transport and language."""

    def person_record(self, person_id: int) -> PersonRecord:
        """Read a person and their titles, films and shows, in one call.

        Args:
            person_id: Their TMDB id.

        Returns:
            The record.

        Raises:
            ApiError: The call failed (``http_status`` 404 for an unknown person), or answered no person.
        """
        raw = self._object(
            f"/person/{person_id}", {"language": self._language, "append_to_response": "combined_credits"}
        )
        credits = raw.get("combined_credits")
        if not _text(raw.get("name")) or not isinstance(credits, dict):
            raise ApiError(provider="tmdb", http_status=0, message=f"/person/{person_id} is no person")
        by_job = {job: tuple(person_credits(credits, job)) for job in get_args(CreditJob.__value__)}
        return PersonRecord(
            name=_text(raw.get("name")),
            portrait=_build_image_url(raw.get("profile_path"), PROFILE_SIZE) or None,
            birthday=_text(raw.get("birthday")) or None,
            deathday=_text(raw.get("deathday")) or None,
            department=_text(raw.get("known_for_department")),
            credits={job: titles for job, titles in by_job.items() if titles},
            gender={1: "female", 2: "male"}.get(raw.get("gender") or 0),
        )

    def saga_films(self, saga_id: int) -> tuple[CatalogueTitle, ...]:
        """Read the films of a saga (a TMDB collection), announced ones included, in one call.

        Args:
            saga_id: Its TMDB id.

        Returns:
            The films.

        Raises:
            ApiError: The call failed (``http_status`` 404 for an unknown one), or answered no list of films.
        """
        raw = self._object(f"/collection/{saga_id}", {"language": self._language})
        if not isinstance(raw.get("parts"), list):
            raise ApiError(provider="tmdb", http_status=0, message=f"/collection/{saga_id} is no saga")
        return tuple(_titles_of(raw["parts"], MediaType.MOVIE))

    def company_record(self, of: CompanyKind, company_id: int) -> CompanyRecord:
        """Read a studio's or a network's own record.

        Args:
            of: Which.
            company_id: Its TMDB id.

        Returns:
            The record.

        Raises:
            ApiError: The call failed (``http_status`` 404 for an unknown one).
        """
        raw = self._object(f"/{'company' if of == 'studio' else 'network'}/{company_id}", {})
        parent = raw.get("parent_company")
        parent = parent if isinstance(parent, dict) else {}
        if not _text(raw.get("name")):
            raise ApiError(provider="tmdb", http_status=0, message=f"No {of} under {company_id}")
        return CompanyRecord(
            name=_text(raw.get("name")),
            logo=_build_image_url(raw.get("logo_path"), LOGO_SIZE) or None,
            country=_text(raw.get("origin_country")),
            headquarters=_text(raw.get("headquarters")),
            parent_id=parent.get("id") if isinstance(parent.get("id"), int) else None,
            parent_name=_text(parent.get("name")),
        )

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
        """Read one page of a studio's or a network's titles, by release date.

        Args:
            of: A studio or a network; a network has shows only.
            company_id: Its TMDB id.
            media_type: Films or shows.
            page: The page, from 1.
            ascending: The oldest first; the newest first otherwise. Undated titles come last either way.
            popular: The most popular first instead of by date.
            released_from: Only titles released on this ISO date or after.
            released_to: Only titles released on this ISO date or before.
            year: Only titles of this year.
            known_only: Only titles with some votes, and for a film of a feature's length.

        Returns:
            The page.

        Raises:
            ApiError: The call failed, or answered no list.
        """
        is_tv = media_type == MediaType.TV
        day = "first_air_date" if is_tv else "primary_release_date"
        params: dict[str, object] = {
            "with_companies" if of == "studio" else "with_networks": company_id,
            "sort_by": "popularity.desc" if popular else f"{day}.{'asc' if ascending else 'desc'}",
            "include_adult": "false",
            "language": self._language,
            "page": page,
        }
        if released_from is not None:
            params[f"{day}.gte"] = released_from
        if released_to is not None:
            params[f"{day}.lte"] = released_to
        if year is not None:
            params["first_air_date_year" if is_tv else "primary_release_year"] = year
        if known_only:
            params["vote_count.gte"] = _KNOWN_VOTES
            if not is_tv:
                params["with_runtime.gte"] = _KNOWN_RUNTIME
        path = f"/discover/{media_type}"
        raw = self._object(path, params)
        results, pages, total = raw.get("results"), raw.get("total_pages"), raw.get("total_results")
        if not isinstance(results, list) or not isinstance(pages, int) or not isinstance(total, int):
            raise ApiError(provider="tmdb", http_status=0, message=f"Page {page} of {path} is no list of titles")
        rows: list[Any] = [one for one in results if not (isinstance(one, dict) and one.get("video") is True)]
        return CompanyPage(tuple(_titles_of(rows, media_type)), pages, total)

    def get_popular(self, media_type: MediaType, page: int) -> list[Recommendation]:
        """Read one page of the films, or of the series, popular now: known ones, no programme.

        Args:
            media_type: Films or shows.
            page: The page, from 1.

        Returns:
            The titles, the most popular first, in the client's language; empty past the last page.

        Raises:
            ApiError: The call failed, or answered no object.
        """
        params: dict[str, object] = {
            "sort_by": "popularity.desc",
            "include_adult": "false",
            "language": self._language,
            "page": page,
            "vote_count.gte": _POPULAR_VOTES,
        }
        if media_type == MediaType.TV:
            params["without_genres"] = _NON_SERIES_GENRES
        else:
            params["with_runtime.gte"] = _KNOWN_RUNTIME
        return parse_recommendations(self._object(f"/discover/{media_type}", params), "tmdb", media_type)
