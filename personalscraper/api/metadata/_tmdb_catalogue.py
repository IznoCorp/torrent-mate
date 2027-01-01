"""TMDB's catalogue read by criterion: a studio's titles, a director's films, a collection, a title's words, an IMDb id.

What the follow rules (``acquire/follow_rules.py``) are matched against. A mixin of
:class:`~personalscraper.api.metadata.tmdb.TMDBClient`, so its calls go through that client's one transport
(rate limit, retries, circuit breaker). None of them is fail-soft: a rule tells « nothing matches » from an
outage by what these raise.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final, Literal

from personalscraper.api._contracts import ApiError, MediaType
from personalscraper.api.metadata._tmdb_parsers import POSTER_SIZE, _build_image_url, parse_external_ids

if TYPE_CHECKING:
    from personalscraper.api.transport._http import HttpTransport

__all__ = [
    "CatalogueTitle",
    "CatalogueTitles",
    "Credit",
    "CreditGroup",
    "CreditJob",
    "FilmFacts",
    "NamedSubject",
    "ShowFacts",
    "TmdbCatalogueReads",
    "person_credits",
]

#: What a person did on a title.
type CreditJob = Literal["acting", "directing", "writing", "producing"]
#: Where a credit stands: a role, an appearance as oneself, or a small part or a voice.
type CreditGroup = Literal["main", "self", "minor"]

#: A cast member playing themselves (« Self », « Self - Guest », « Himself »).
_OWN_ROLE: Final = re.compile(r"\b(self|himself|herself|themselves)\b", re.IGNORECASE)
#: TMDB's genres a person appears in as themselves: news, reality, talk.
_OWN_ROLE_GENRES: Final[frozenset[int]] = frozenset({10763, 10764, 10767})
_ANIMATION_GENRE: Final[int] = 16
#: A film's cast past this place plays a small part.
_MAIN_ORDER_MAX: Final[int] = 20


@dataclass(frozen=True)
class CatalogueTitle:
    """One film or show of TMDB's catalogue.

    Attributes:
        tmdb_id: Its TMDB id.
        media_type: ``"movie"`` or ``"tv"``.
        title: Its title in the client's language.
        original_title: Its original title.
        release_date: Its release (or first air) date, ISO ``YYYY-MM-DD``; ``None`` when TMDB gives none.
        poster: Its poster's address, or ``None``.
        popularity: TMDB's popularity, 0 when none is given.
    """

    tmdb_id: int
    media_type: MediaType
    title: str
    original_title: str = ""
    release_date: str | None = None
    poster: str | None = None
    popularity: float = 0.0


@dataclass(frozen=True)
class CatalogueTitles:
    """What one bounded read of the catalogue gave.

    Attributes:
        titles: The titles read.
        total: How many TMDB says there are, read or not.
    """

    titles: tuple[CatalogueTitle, ...]
    total: int


@dataclass(frozen=True)
class NamedSubject:
    """A studio, a person or a collection found by its name.

    Attributes:
        subject_id: Its TMDB id.
        name: Its name.
        detail: What tells it from its namesakes: a studio's country, a person's best-known titles.
        image: Its logo, portrait or poster, or ``None``.
    """

    subject_id: int
    name: str
    detail: str = ""
    image: str | None = None


@dataclass(frozen=True)
class FilmFacts:
    """What a film's own record says as it stands: a list read before may hold a date withdrawn since.

    Attributes:
        external_ids: ``"tvdb"`` / ``"imdb"`` → the id as text, for those TMDB knows.
        release_date: Its release date, ISO ``YYYY-MM-DD``; ``None`` when TMDB gives none.
        runtime_minutes: Its length; ``None`` when TMDB gives none.
    """

    external_ids: dict[str, str] = field(default_factory=dict)
    release_date: str | None = None
    runtime_minutes: int | None = None


@dataclass(frozen=True)
class ShowFacts:
    """What a show's own record says that a list of titles does not.

    Attributes:
        external_ids: ``"tvdb"`` / ``"imdb"`` → the id as text, for those TMDB knows.
        episodes: How many episodes it counts, ``None`` when TMDB gives no number.
    """

    external_ids: dict[str, str] = field(default_factory=dict)
    episodes: int | None = None


def _text(value: object) -> str:
    """Read a text field.

    Args:
        value: The raw field.

    Returns:
        The text, trimmed; empty for anything else.
    """
    return value.strip() if isinstance(value, str) else ""


def _title_of(raw: object, media_type: MediaType) -> CatalogueTitle | None:
    """Map one item of a list of titles.

    Args:
        raw: The raw item.
        media_type: Its type: a film's title is ``title``, a show's ``name``.

    Returns:
        The title; ``None`` for an item with no id or no title, and for an adult one.
    """
    if not isinstance(raw, dict) or not isinstance(raw.get("id"), int) or raw.get("adult") is True:
        return None
    is_tv = media_type == MediaType.TV
    title = _text(raw.get("name" if is_tv else "title"))
    if not title:
        return None
    popularity = raw.get("popularity")
    return CatalogueTitle(
        tmdb_id=raw["id"],
        media_type=media_type,
        title=title,
        original_title=_text(raw.get("original_name" if is_tv else "original_title")),
        release_date=_text(raw.get("first_air_date" if is_tv else "release_date")) or None,
        poster=_build_image_url(raw.get("poster_path"), POSTER_SIZE) or None,
        popularity=float(popularity) if isinstance(popularity, int | float) else 0.0,
    )


def _titles_of(rows: object, media_type: MediaType) -> list[CatalogueTitle]:
    """Map a list of titles, each kept once.

    Args:
        rows: The raw list.
        media_type: The titles' type.

    Returns:
        The titles, in the order given.
    """
    kept: dict[int, CatalogueTitle] = {}
    for raw in rows if isinstance(rows, list) else []:
        title = _title_of(raw, media_type)
        if title is not None:
            kept.setdefault(title.tmdb_id, title)
    return list(kept.values())


@dataclass(frozen=True)
class Credit:
    """One title a person worked on, once whatever the number of their parts in it.

    Attributes:
        title: The title.
        roles: The characters played, or the jobs done, in the provider's order.
        group: Where it stands.
    """

    title: CatalogueTitle
    roles: tuple[str, ...]
    group: CreditGroup


def _job_entries(credits: Mapping[str, Any], job: CreditJob) -> list[dict[str, Any]]:
    """Keep the credits of one job.

    Args:
        credits: A person's credits, ``cast`` and ``crew``.
        job: The job.

    Returns:
        The entries.
    """
    rows = credits.get("cast" if job == "acting" else "crew")
    entries = [one for one in (rows if isinstance(rows, list) else []) if isinstance(one, dict)]
    if job == "acting":
        return entries
    if job == "directing":
        return [one for one in entries if one.get("job") == "Director"]
    department = "Writing" if job == "writing" else "Production"
    return [one for one in entries if one.get("department") == department]


def _role_group(entry: Mapping[str, Any], media_type: MediaType) -> CreditGroup:
    """Say where one cast entry stands.

    A voice in an animated title is a real part; elsewhere it is set apart, as is a film's part past the twentieth
    name and a show's part of one episode.

    Args:
        entry: The raw cast entry.
        media_type: Its title's type.

    Returns:
        The group.
    """
    genres = set(entry.get("genre_ids") or ())
    character = _text(entry.get("character"))
    if genres & _OWN_ROLE_GENRES or _OWN_ROLE.search(character):
        return "self"
    if "(voice)" in character.casefold() and _ANIMATION_GENRE not in genres:
        return "minor"
    if media_type == MediaType.TV:
        return "minor" if entry.get("episode_count") == 1 else "main"
    order = entry.get("order")
    return "minor" if isinstance(order, int) and order > _MAIN_ORDER_MAX else "main"


def person_credits(credits: Mapping[str, Any], job: CreditJob, *, media_type: MediaType | None = None) -> list[Credit]:
    """Read the titles a person worked on, by job: the one reading the explore pages and the follow rules share.

    A title repeated across credits is kept once, its parts joined; the best of its parts says where it stands.
    Adult titles and those TMDB marks as videos are left out.

    Args:
        credits: A person's ``cast`` and ``crew``, as ``combined_credits`` or ``movie_credits`` answers them.
        job: The job.
        media_type: The type of every entry, for an answer whose entries do not say it (``movie_credits``).

    Returns:
        The titles, in the order first met.
    """
    order: tuple[CreditGroup, ...] = ("main", "minor", "self")
    kept: dict[tuple[MediaType, int], Credit] = {}
    for entry in _job_entries(credits, job):
        named = media_type or {"movie": MediaType.MOVIE, "tv": MediaType.TV}.get(str(entry.get("media_type")))
        if named is None or entry.get("video") is True:
            continue
        title = _title_of(entry, named)
        if title is None:
            continue
        group = _role_group(entry, named) if job == "acting" else "main"
        role = _text(entry.get("character" if job == "acting" else "job"))
        before = kept.get((named, title.tmdb_id))
        if before is None:
            kept[(named, title.tmdb_id)] = Credit(title, (role,) if role else (), group)
            continue
        roles = before.roles if not role or role in before.roles else (*before.roles, role)
        best = min(before.group, group, key=order.index)
        kept[(named, title.tmdb_id)] = Credit(before.title, roles, best)
    return list(kept.values())


class TmdbCatalogueReads:
    """The catalogue's reads by criterion, over the client's own transport and language."""

    _transport: HttpTransport
    _language: str

    def _object(self, path: str, params: Mapping[str, object] | None = None) -> dict[str, Any]:
        """Ask TMDB for one JSON object.

        Args:
            path: The endpoint.
            params: Its parameters.

        Returns:
            The object.

        Raises:
            ApiError: The call failed (from the transport), or TMDB answered something else than an object.
        """
        raw = self._transport.get(path, params=dict(params or {}))
        if not isinstance(raw, dict):
            raise ApiError(provider="tmdb", http_status=0, message=f"Expected JSON object, got {type(raw).__name__}")
        return raw

    def _pages(self, path: str, params: Mapping[str, object], media_type: MediaType, max_pages: int) -> CatalogueTitles:
        """Read the first pages of a list of titles.

        Args:
            path: The endpoint.
            params: Its parameters, without the page.
            media_type: The titles' type.
            max_pages: The most pages read, one call each.

        Returns:
            The titles read and how many TMDB counts.

        Raises:
            ApiError: A call failed, or answered no list of titles: taken for the end, it would lose the ones after it.
        """
        rows: list[object] = []
        total = 0
        whole = True
        for page in range(1, max_pages + 1):
            raw = self._object(path, {**params, "language": self._language, "page": page})
            results, pages = raw.get("results"), raw.get("total_pages")
            if not isinstance(results, list) or not isinstance(pages, int):
                raise ApiError(provider="tmdb", http_status=0, message=f"Page {page} of {path} is no list of titles")
            rows.extend(results)
            counted = raw.get("total_results")
            total = counted if isinstance(counted, int) else len(rows)
            if page >= pages:
                break
            # AN EMPTY PAGE BEFORE THE LAST is a gap, not the end: the count then says what is missing.
            whole = whole and bool(results) and page < max_pages
        titles = tuple(_titles_of(rows, media_type))
        # READ TO THE END, WHAT WAS READ IS ALL THERE IS: an entry left out (no title, adult) is not one unread.
        return CatalogueTitles(titles, len(titles) if whole else total)

    def studio_titles(
        self,
        company_id: int,
        media_type: MediaType,
        *,
        released_from: str | None = None,
        released_to: str | None = None,
        max_pages: int = 1,
    ) -> CatalogueTitles:
        """Read a studio's titles, the most popular first.

        Args:
            company_id: The studio's TMDB id.
            media_type: Films or shows.
            released_from: Only titles released on this ISO date or after.
            released_to: Only titles released on this ISO date or before.
            max_pages: The most pages read (20 titles each).

        Returns:
            The titles.

        Raises:
            ApiError: A call failed.
        """
        day = "first_air_date" if media_type == MediaType.TV else "primary_release_date"
        params: dict[str, object] = {
            "with_companies": company_id,
            "sort_by": "popularity.desc",
            "include_adult": "false",
        }
        if released_from is not None:
            params[f"{day}.gte"] = released_from
        if released_to is not None:
            params[f"{day}.lte"] = released_to
        return self._pages(f"/discover/{media_type}", params, media_type, max_pages)

    def named_titles(self, words: str, media_type: MediaType, *, max_pages: int = 1) -> CatalogueTitles:
        """Read the titles TMDB finds for some words, its best first.

        Args:
            words: The words.
            media_type: Films or shows.
            max_pages: The most pages read (20 titles each).

        Returns:
            The titles.

        Raises:
            ApiError: A call failed.
        """
        query = unicodedata.normalize("NFC", words)
        return self._pages(f"/search/{media_type}", {"query": query, "include_adult": "false"}, media_type, max_pages)

    def directed_films(self, person_id: int) -> CatalogueTitles:
        """Read the films a person directed, announced ones included, in one call.

        Args:
            person_id: The person's TMDB id.

        Returns:
            The films.

        Raises:
            ApiError: The call failed.
        """
        raw = self._object(f"/person/{person_id}/movie_credits", {"language": self._language})
        titles = tuple(one.title for one in person_credits(raw, "directing", media_type=MediaType.MOVIE))
        return CatalogueTitles(titles, len(titles))

    def acted_titles(self, person_id: int, media_type: MediaType) -> CatalogueTitles:
        """Read the films or shows a person plays a part in, in one call; appearances and small parts left out.

        Args:
            person_id: The person's TMDB id.
            media_type: Films or shows.

        Returns:
            The titles.

        Raises:
            ApiError: The call failed.
        """
        raw = self._object(f"/person/{person_id}/combined_credits", {"language": self._language})
        titles = tuple(
            one.title
            for one in person_credits(raw, "acting")
            if one.group == "main" and one.title.media_type == media_type
        )
        return CatalogueTitles(titles, len(titles))

    def collection_films(self, collection_id: int) -> CatalogueTitles:
        """Read the films of a collection, announced ones included, in one call.

        Args:
            collection_id: The collection's TMDB id.

        Returns:
            The films.

        Raises:
            ApiError: The call failed.
        """
        raw = self._object(f"/collection/{collection_id}", {"language": self._language})
        titles = tuple(_titles_of(raw.get("parts"), MediaType.MOVIE))
        return CatalogueTitles(titles, len(titles))

    def titles_by_imdb(self, imdb_id: str) -> CatalogueTitles:
        """Read the film or show an IMDb id numbers.

        Args:
            imdb_id: The id (``tt…``).

        Returns:
            The title, or none when TMDB knows no title under it yet.

        Raises:
            ApiError: The call failed.
        """
        raw = self._object(f"/find/{imdb_id}", {"external_source": "imdb_id", "language": self._language})
        titles = (
            *_titles_of(raw.get("movie_results"), MediaType.MOVIE)[:1],
            *_titles_of(raw.get("tv_results"), MediaType.TV)[:1],
        )
        return CatalogueTitles(titles, len(titles))

    def film_facts(self, movie_id: int) -> FilmFacts:
        """Read a film's ids at the other providers, its release date and its length, in one call.

        Args:
            movie_id: The film's TMDB id.

        Returns:
            The facts.

        Raises:
            ApiError: The call failed.
        """
        raw = self._object(f"/movie/{movie_id}", {"append_to_response": "external_ids"})
        appended = raw.get("external_ids")
        return FilmFacts(
            external_ids=parse_external_ids(appended) if isinstance(appended, dict) else {},
            release_date=_text(raw.get("release_date")) or None,
            runtime_minutes=runtime if isinstance(runtime := raw.get("runtime"), int) and runtime > 0 else None,
        )

    def show_facts(self, tv_id: int) -> ShowFacts:
        """Read a show's other ids and its number of episodes, in one call.

        Args:
            tv_id: The show's TMDB id.

        Returns:
            The facts.

        Raises:
            ApiError: The call failed.
        """
        raw = self._object(f"/tv/{tv_id}", {"language": self._language, "append_to_response": "external_ids"})
        appended = raw.get("external_ids")
        episodes = raw.get("number_of_episodes")
        return ShowFacts(
            external_ids=parse_external_ids(appended) if isinstance(appended, dict) else {},
            episodes=episodes if isinstance(episodes, int) and episodes > 0 else None,
        )

    def show_seasons(self, tv_id: int) -> list[tuple[str | None, int]]:
        """Read a show's seasons, the specials left out, in one call.

        Args:
            tv_id: The show's TMDB id.

        Returns:
            Each season's first air date (``None`` when it has none) and number of episodes.

        Raises:
            ApiError: The call failed.
        """
        raw = self._object(f"/tv/{tv_id}", {"language": self._language})
        seasons = raw.get("seasons")
        return [
            (_text(one.get("air_date")) or None, count if isinstance(count := one.get("episode_count"), int) else 0)
            for one in (seasons if isinstance(seasons, list) else [])
            if isinstance(one, dict) and isinstance(one.get("season_number"), int) and one["season_number"] > 0
        ]

    def find_studios(self, name: str) -> list[NamedSubject]:
        """Find studios by name, one page.

        Args:
            name: The name typed.

        Returns:
            The studios, each told by its country.

        Raises:
            ApiError: The call failed.
        """
        return self._subjects(
            "/search/company", name, image="logo_path", detail=lambda one: _text(one.get("origin_country"))
        )

    def find_directors(self, name: str) -> list[NamedSubject]:
        """Find people by name, one page, the ones known for directing first.

        Args:
            name: The name typed.

        Returns:
            The people, each told by the titles it is best known for.

        Raises:
            ApiError: The call failed.
        """
        return self._people(name, "Directing")

    def _people(self, name: str, department: str) -> list[NamedSubject]:
        """Find people by name, one page, the ones known for one department first.

        Args:
            name: The name typed.
            department: TMDB's ``known_for_department`` laid before the others.

        Returns:
            The people.

        Raises:
            ApiError: The call failed.
        """

        def known_for(one: Mapping[str, Any]) -> str:
            """Name what a person is best known for.

            Args:
                one: The raw person.

            Returns:
                Its best-known titles.
            """
            works = one.get("known_for")
            names = [
                _text(work.get("title")) or _text(work.get("name"))
                for work in (works if isinstance(works, list) else [])
                if isinstance(work, dict)
            ]
            return " · ".join([name for name in names if name][:2])

        return self._subjects(
            "/search/person",
            name,
            image="profile_path",
            detail=known_for,
            first=lambda one: one.get("known_for_department") == department,
        )

    def find_actors(self, name: str) -> list[NamedSubject]:
        """Find people by name, one page, the ones known for acting first.

        Args:
            name: The name typed.

        Returns:
            The people, each told by the titles it is best known for.

        Raises:
            ApiError: The call failed.
        """
        return self._people(name, "Acting")

    def find_collections(self, name: str) -> list[NamedSubject]:
        """Find collections by name, one page.

        Args:
            name: The name typed.

        Returns:
            The collections.

        Raises:
            ApiError: The call failed.
        """
        return self._subjects("/search/collection", name, image="poster_path", detail=lambda one: "")

    def _subjects(
        self,
        path: str,
        name: str,
        *,
        image: str,
        detail: Callable[[Mapping[str, Any]], str],
        first: Callable[[Mapping[str, Any]], bool] | None = None,
    ) -> list[NamedSubject]:
        """Read one page of named subjects.

        Args:
            path: The search endpoint.
            name: The name typed.
            image: The field its picture's path is in.
            detail: Reads what tells a subject from its namesakes.
            first: Tells the subjects laid before the others; ``None`` keeps TMDB's order.

        Returns:
            The subjects.

        Raises:
            ApiError: The call failed.
        """
        query = unicodedata.normalize("NFC", name)
        raw = self._object(path, {"query": query, "language": self._language, "include_adult": "false", "page": 1})
        results = raw.get("results")
        rows: list[Mapping[str, Any]] = [
            one
            for one in (results if isinstance(results, list) else [])
            if isinstance(one, dict) and isinstance(one.get("id"), int) and _text(one.get("name"))
        ]
        if first is not None:
            rows = sorted(rows, key=lambda one: not first(one))
        return [
            NamedSubject(
                subject_id=one["id"],
                name=_text(one.get("name")),
                detail=detail(one),
                image=_build_image_url(one.get(image), "w185") or None,
            )
            for one in rows
        ]
