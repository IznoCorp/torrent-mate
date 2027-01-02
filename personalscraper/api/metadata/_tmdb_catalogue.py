"""TMDB's titles as its lists give them, a person's credits, and what a film's own record says.

:class:`TmdbCatalogueReads` is a mixin of :class:`~personalscraper.api.metadata.tmdb.TMDBClient`, so its calls go
through that client's one transport (rate limit, retries, circuit breaker). None of them is fail-soft: a caller tells
« nothing » from an outage by what these raise.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final, Literal

from personalscraper.api._contracts import ApiError, MediaType
from personalscraper.api.metadata._tmdb_parsers import POSTER_SIZE, _build_image_url, parse_external_ids

if TYPE_CHECKING:
    from personalscraper.api.transport._http import HttpTransport

__all__ = [
    "CatalogueTitle",
    "Credit",
    "CreditGroup",
    "CreditJob",
    "FilmFacts",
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
    """Read the titles a person worked on, by job: the one reading the explore pages make.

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
    """The catalogue's reads, over the client's own transport and language."""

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
