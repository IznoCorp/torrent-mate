"""Fail-soft card-metadata enricher for the acquire lobe (acq-states phase 7).

Resolves the three card fields a followed item needs to be *shown* — poster,
overview, year — from the metadata providers, by **provider ID**, and only for
the fields that are still missing.

Why it exists: the poster used to come exclusively from the search candidate
posted by the client, so every add path that does not carry one (the manual
by-ID form, the CLI, a script, a future third-party call) produced a
permanently posterless card even though the provider exposed the artwork.  The
server is responsible, not the client — so the resolution lives here, once, and
every add path inherits it.

Source order (plan §7 « Ordre des sources »):
1. The values already at hand (``existing``) — a client candidate comes from a
   search the operator validated visually; re-querying would waste an API call
   and risk a different answer (search vs by-id are different endpoints).
2. The provider, looked up **by its own ID**, respecting the strict provider
   separation (TVDB primary for shows, TMDB primary for movies, the other one
   only as a complement and only with ITS OWN id — never cross-contaminated).

Fail-soft contract: a provider outage, a missing method, a malformed payload —
all yield ``None`` for the field and a WARNING log.  The caller's own operation
(creating a follow, backfilling a row) must never fail because a nicety could
not be fetched.

Import direction: ``acquire/`` imports ``api/`` + ``core/`` + stdlib only.
Never ``web/``, never ``commands/`` — both are callers, so importing either
would invert the dependency.

Logging: ``personalscraper.logger.get_logger`` (NEVER ``structlog.get_logger``).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from personalscraper.api._contracts import ApiError, CircuitOpenError
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.core.identity import MediaRef

log = get_logger("acquire.metadata_enrich")

#: Chooses a medium's poster: the provider's client, its details, ``"movie"`` or ``"show"``; the address, or ``None``.
PosterChoice = Callable[[Any, Any, str], str | None]

#: A single provider lookup: (client, method name, provider id).
_Source = tuple[object, str, int]


@dataclass(frozen=True)
class FollowMetadata:
    """The three card fields a followed item shows before anything is acquired.

    Attributes:
        poster_url: Absolute URL of the poster artwork, or ``None``.
        overview: Plot summary, or ``None``.  Empty strings are normalised to
            ``None`` (``MediaDetails.overview`` defaults to ``""``).
        year: Release/first-air year, or ``None``.
        title: The provider's display title, or ``None``.
    """

    poster_url: str | None = None
    overview: str | None = None
    year: int | None = None
    #: The provider's display title. Filled by the enrichment so a client that
    #: knows only an ID never creates a NAMELESS follow (the add-by-ID form
    #: sent no title and the row showed as blank everywhere — operator report
    #: 2026-08-08). Never overwrites a title the client did send.
    title: str | None = None
    #: The provider's ORIGINAL-language title (#435). Captured opportunistically
    #: from the same by-id details the card fields come from, so the movie
    #: identity filter can match a release named in the original language
    #: (« Avant d'aller dormir » vs `Before.I.Go.To.Sleep.2014...`).
    #: Deliberately NOT part of :attr:`is_complete`: a client posting a full
    #: card must keep making zero provider calls — a row that misses only this
    #: field is healed by the detect-pass backfill instead.
    original_title: str | None = None
    #: The medium's original language, folded to its two letter code (row 857): the
    #: acquisition takes an untagged release only when it is ``fr``. Like the original
    #: title, NOT part of :attr:`is_complete`; a row that misses it is healed by the
    #: detect-pass backfill.
    original_language: str | None = None

    @property
    def is_complete(self) -> bool:
        """Whether every card field is populated.

        Returns:
            ``True`` when no field is ``None`` — nothing left to fetch.
        """
        return (
            self.poster_url is not None
            and self.overview is not None
            and self.year is not None
            and self.title is not None
        )

    @property
    def is_empty(self) -> bool:
        """Whether every field is still missing.

        Covers ALL fields, titles included: the web write path returns early on
        an empty snapshot, and a snapshot carrying only the titles (a movie
        with no poster, no overview, no parseable release date) must still
        reach the store — dropping it would lose the original title at the one
        point the capture was designed for (#435).

        Returns:
            ``True`` when every field is ``None`` (nothing to persist).
        """
        return (
            self.poster_url is None
            and self.overview is None
            and self.year is None
            and self.title is None
            and self.original_title is None
            and self.original_language is None
        )

    def fill_from(self, other: FollowMetadata) -> FollowMetadata:
        """Return a copy where each missing field is taken from *other*.

        Never overwrites a value already present — the first source to answer
        for a field wins (plan §7 source order).

        Args:
            other: The candidate values to fill the gaps with.

        Returns:
            A new :class:`FollowMetadata`.
        """
        return replace(
            self,
            poster_url=self.poster_url if self.poster_url is not None else other.poster_url,
            overview=self.overview if self.overview is not None else other.overview,
            year=self.year if self.year is not None else other.year,
            title=self.title if self.title is not None else other.title,
            original_title=self.original_title if self.original_title is not None else other.original_title,
            original_language=(
                self.original_language if self.original_language is not None else other.original_language
            ),
        )


def enrich_follow_metadata(
    media_ref: MediaRef,
    kind: str,
    *,
    tmdb_client: object | None,
    tvdb_client: object | None,
    existing: FollowMetadata | None = None,
    localize_show: bool = False,
    unanswered: list[str] | None = None,
    poster_of: PosterChoice | None = None,
) -> FollowMetadata:
    """Fill the missing card fields of a follow from the metadata providers.

    Makes ZERO provider calls when *existing* is already complete, and stops as
    soon as every field is filled — a show whose TVDB record answers all three
    never touches TMDB.

    With *localize_show*, a TVDB-keyed show first makes ONE by-id TVDB call
    whatever *existing* holds: the TVDB search card carries the series
    ``name`` and overview in the ORIGINAL language (« ワンパンマン » for One
    Punch Man), while releases are named after the localized title. The
    configured-language title and overview win, and the card's name is kept
    as the original title — a follow stored under the original-language name
    alone queried trackers in that language, and its season guard dropped
    every real release.

    Args:
        media_ref: The follow's provider IDs.  Each provider is queried with
            its OWN id only (no cross-contamination).
        kind: ``"movie"`` or ``"show"`` — selects which provider is primary.
        tmdb_client: The TMDB client, or ``None`` when unavailable.
        tvdb_client: The TVDB client, or ``None`` when unavailable.
        existing: Values already known (client candidate, DB row).  They win
            over the provider, except a localized show's title and overview.
        localize_show: Localize a TVDB-keyed show's title and overview (the
            web add-by-search path, whose card is in the original language).
        unanswered: Told of each provider that failed, in its own words: what is still missing may exist there. One
            that answers it does not know the medium did answer.
        poster_of: Chooses the poster as the scrape files it, which may ask the provider once more; ``None`` takes
            the first one of the details.

    Returns:
        A :class:`FollowMetadata` carrying *existing* plus whatever the
        providers could add.  Never raises.
    """
    resolved = existing if existing is not None else FollowMetadata()
    localized = localize_show and kind == "show" and tvdb_client is not None and media_ref.tvdb_id is not None
    if localized:
        assert media_ref.tvdb_id is not None  # checked just above; narrows for mypy
        details = _fetch_details(tvdb_client, "get_series", media_ref.tvdb_id, unanswered)
        if details is not None:
            resolved = _prefer_localized(resolved, _extract(details, tvdb_client, kind, poster_of))
    if resolved.is_complete:
        return resolved

    for client, method_name, provider_id in _sources(media_ref, kind, tmdb_client, tvdb_client):
        if localized and client is tvdb_client:
            continue  # already asked once above — a failed call is not retried here
        details = _fetch_details(client, method_name, provider_id, unanswered)
        if details is None:
            continue
        wanted = poster_of if resolved.poster_url is None else None
        resolved = resolved.fill_from(_extract(details, client, kind, wanted))
        if resolved.is_complete:
            break
    return resolved


def _prefer_localized(card: FollowMetadata, localized: FollowMetadata) -> FollowMetadata:
    """Merge a show's configured-language details over its search card.

    The localized title and overview win when the provider has them; the card's
    title becomes the original title when it differs from the localized one
    (the card's is the original-language ``name``). Every other field keeps the
    card-first rule of :meth:`FollowMetadata.fill_from`.

    Args:
        card: The values the client posted (the TVDB search card).
        localized: The by-id details in the configured language.

    Returns:
        The merged :class:`FollowMetadata`.
    """
    title = localized.title if localized.title is not None else card.title
    original_title = card.original_title
    if original_title is None and card.title is not None and card.title != title:
        original_title = card.title
    return replace(
        card.fill_from(localized),
        title=title,
        overview=localized.overview if localized.overview is not None else card.overview,
        original_title=original_title if original_title is not None else localized.original_title,
    )


def _sources(
    media_ref: MediaRef,
    kind: str,
    tmdb_client: object | None,
    tvdb_client: object | None,
) -> list[_Source]:
    """Build the ordered provider lookups for a follow, primary source first.

    Enforces the strict multi-provider separation: TVDB is primary for shows,
    TMDB for movies, and each client is only ever handed the id that belongs to
    it.  A missing client or a missing id simply drops that source.

    Args:
        media_ref: The follow's provider IDs.
        kind: ``"movie"`` or ``"show"``.
        tmdb_client: The TMDB client, or ``None``.
        tvdb_client: The TVDB client, or ``None``.

    Returns:
        The ordered ``(client, method_name, provider_id)`` lookups.
    """
    tvdb_id = media_ref.tvdb_id
    tmdb_id = media_ref.tmdb_id
    sources: list[_Source] = []
    if kind == "movie":
        # Movies: TMDB is the primary catalogue; TVDB only completes the gaps.
        if tmdb_client is not None and tmdb_id is not None:
            sources.append((tmdb_client, "get_movie", tmdb_id))
        if tvdb_client is not None and tvdb_id is not None:
            sources.append((tvdb_client, "get_movie", tvdb_id))
        return sources
    # Shows: TVDB is primary (``get_series`` is its by-id series endpoint);
    # TMDB completes with ``get_tv`` and its own id.
    if tvdb_client is not None and tvdb_id is not None:
        sources.append((tvdb_client, "get_series", tvdb_id))
    if tmdb_client is not None and tmdb_id is not None:
        sources.append((tmdb_client, "get_tv", tmdb_id))
    return sources


def _fetch_details(
    client: object, method_name: str, provider_id: int, unanswered: list[str] | None = None
) -> Any | None:
    """Call one provider by ID, swallowing every failure.

    Args:
        client: The provider client object.
        method_name: The by-id details method to call (e.g. ``"get_series"``).
        provider_id: The id belonging to THAT provider.
        unanswered: Told of a failure; a provider that does not know the id did answer.

    Returns:
        The provider's details object, or ``None`` on any failure.
    """
    method = getattr(client, method_name, None)
    if not callable(method):
        log.warning(
            "acquire.metadata_enrich.method_missing",
            method=method_name,
            client=type(client).__name__,
        )
        return None
    try:
        return method(provider_id)
    except (ApiError, CircuitOpenError) as exc:
        if unanswered is not None and getattr(exc, "http_status", None) != 404:
            unanswered.append(str(exc))
        log.warning(
            "acquire.metadata_enrich.provider_error",
            method=method_name,
            provider_id=provider_id,
            error=str(exc),
        )
    except Exception as exc:  # noqa: BLE001 — fail-soft: a nicety must never block the caller
        if unanswered is not None:
            unanswered.append(f"{type(exc).__name__}: {exc}")
        log.warning(
            "acquire.metadata_enrich.unexpected_error",
            method=method_name,
            provider_id=provider_id,
            error=str(exc),
        )
    return None


def _extract(details: Any, client: object, kind: str, poster_of: PosterChoice | None) -> FollowMetadata:
    """Map a provider details object to the three card fields.

    Reads by ``getattr`` rather than by attribute so a partial stand-in (or a
    provider whose payload lost a field) degrades to ``None`` instead of
    raising.  ``MediaDetails.overview`` defaults to ``""``, so empty strings are
    normalised to ``None`` — an empty overview is an absent overview, and
    storing ``""`` would make the row look enriched forever.

    Args:
        details: A :class:`~personalscraper.api.metadata._base.MediaDetails`
            (or any object exposing ``year`` / ``overview`` / ``images``).
        client: The provider's client that gave them.
        kind: ``"movie"`` or ``"show"``.
        poster_of: Chooses the poster; ``None`` takes the first one.

    Returns:
        The extracted :class:`FollowMetadata`.
    """
    year = getattr(details, "year", None)
    overview = getattr(details, "overview", None)
    title = getattr(details, "title", None)
    original_title = getattr(details, "original_title", None)
    original_language = getattr(details, "original_language", None)
    return FollowMetadata(
        poster_url=first_poster_url(details) if poster_of is None else poster_of(client, details, kind),
        overview=str(overview) if isinstance(overview, str) and overview.strip() else None,
        year=int(year) if isinstance(year, int) else None,
        title=str(title) if isinstance(title, str) and title.strip() else None,
        original_title=(str(original_title) if isinstance(original_title, str) and original_title.strip() else None),
        original_language=original_language if isinstance(original_language, str) and original_language else None,
    )


def first_poster_url(details: Any) -> str | None:
    """Return the first poster URL among a details object's artwork.

    Args:
        details: A provider details object exposing an ``images`` sequence of
            items with ``type`` / ``url`` attributes.

    Returns:
        The poster URL, or ``None`` when the provider exposed none.
    """
    images = getattr(details, "images", None)
    if not isinstance(images, (list, tuple)):
        return None
    for image in images:
        if getattr(image, "type", None) != "poster":
            continue
        url = getattr(image, "url", None)
        if isinstance(url, str) and url.strip():
            return url
    return None


__all__ = ["FollowMetadata", "PosterChoice", "enrich_follow_metadata", "first_poster_url"]
