"""Metadata family base — typed models and MetadataClient.

Implements DESIGN SS4.1-S4.3: SearchResult, MediaDetails, ArtworkItem,
Notations, Recommendation, Video, EpisodeInfo, SeasonDetails models,
and the MetadataClient base class with NotImplementedError-raising
defaults for optional capabilities. The former monolithic MetadataProvider
Protocol was dropped in 0.16.0 (MUST-14, CF-B) — use the atomic capability
Protocols in ``personalscraper.api.metadata._contracts`` instead.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, ClassVar, Literal

from personalscraper.api._contracts import MediaType
from personalscraper.core.languages import language_code
from personalscraper.core.title_search import folded

if TYPE_CHECKING:
    from personalscraper.api.transport._http import HttpTransport

# -- Typed response models (DESIGN S4.2) ------------------------------------


@dataclass(frozen=True)
class SearchResult:
    """A single search result from a metadata provider.

    Attributes:
        provider: Provider name (e.g. "tmdb", "tvdb").
        provider_id: Provider-specific media identifier.
        title: Display title.
        year: Release year, if known.
        media_type: "movie" or "tv".
        overview: Short plot summary.
        poster_url: URL to poster image, if available.
        original_title: Original-language title (for matching localised
            releases against their original-name folders, e.g. matching
            'The Butterfly Effect' against 'L'Effet papillon').
        aliases: Alternate/translated titles for the same media (TVDB
            ``aliases[]`` + translation values), used so a folder named with a
            translated title (e.g. 'Murder Mindfully' for the German-primary
            'Achtsam Morden') still matches. Empty for providers that do not
            surface alternates.
        popularity: Provider-side popularity metric, or None when the provider
            does not expose one. Semantics differ per provider and the values
            are NOT comparable across providers — TMDB returns an unbounded
            float spanning three orders of magnitude, while TVDB's ``/search``
            carries no popularity at all (hence None for every TVDB result).
            Consumed only by the interactive search ranking
            (:mod:`personalscraper.scraper.search_ranking`); the scrape matcher
            ignores it. None means "not measured" — never "measured as zero".
        vote_count: Number of provider-side votes backing the popularity, or
            None when unavailable. Same provider caveats as ``popularity``.
        external_ids: Cross-provider identifiers this result names, keyed by short
            provider name (``{"tmdb": "202411", "imdb": "tt17220216"}``). TVDB's
            search response carries these inline, which lets the interactive TV
            search correlate a TVDB row with its TMDB counterpart at zero extra
            API cost. Empty for providers (and rows) that name none.
        display_title: The title the screens offer (the add screen, the candidates of a decision) when
            the provider holds a translation in the client's language, else in English (TVDB
            ``translations``); empty when it holds neither, and ``title`` is shown.
            No scrape matcher reads it: it stays on ``title``, ``original_title`` and ``aliases``. The
            interactive search does, what is read on the screen being what is typed.
        released: The day it came out or first aired, ISO; empty when the provider gives none. Two entries of one
            show at one provider are told by it.
    """

    provider: str
    provider_id: str
    title: str
    year: int | None = None
    media_type: MediaType = MediaType.MOVIE
    overview: str = ""
    poster_url: str = ""
    original_title: str = ""
    aliases: tuple[str, ...] = ()
    popularity: float | None = None
    vote_count: int | None = None
    # Mapping is mutable, so a default_factory is required on a frozen dataclass.
    external_ids: dict[str, str] = field(default_factory=dict)
    display_title: str = ""
    released: str = ""


@dataclass(frozen=True)
class ArtworkItem:
    """An artwork image associated with a media item.

    Attributes:
        type: Artwork category ("poster", "landscape", "season_poster", "backdrop").
        url: Full URL to the image.
        language: ISO 639-1 language code, if known.
        season: Season number (only for season_poster type).
        vote_average: Provider-side popularity / quality score (0.0-10.0
            range, semantics differ per provider). Used by ArtworkSelector
            as a tie-breaker when multiple candidates share the top
            language priority.
    """

    type: Literal["poster", "landscape", "season_poster", "backdrop"]
    url: str
    language: str = ""
    season: int | None = None
    vote_average: float = 0.0


@dataclass(frozen=True)
class SeasonInfo:
    """Summary of a single season in a TV show catalog.

    Lightweight per-season summary attached to MediaDetails for content-
    aware operations that need the season list without paying for the
    full episode breakdown — e.g. the matching-stage candidate veto
    (rejecting a candidate whose catalog does not cover the locally
    present seasons) and season-poster selection.

    Episode-level details still come from :class:`SeasonDetails` via the
    provider-specific season fetchers (``get_tv_season`` / ``get_series_episodes``)
    or the :class:`~personalscraper.api.metadata._contracts.EpisodeFetcher`
    capability (``get_episodes``).

    Attributes:
        season_number: Season number (1-based; 0 for specials).
        episode_count: Number of episodes in this season, when known.
        overview: Per-season summary, when provided.
        poster_url: Pre-resolved season poster URL, when provided.
    """

    season_number: int
    episode_count: int = 0
    overview: str = ""
    poster_url: str = ""


@dataclass(frozen=True)
class TrailerRef:
    """One trailer a provider lists for a medium.

    Attributes:
        url: Its YouTube address.
        name: Its title, ``None`` when the provider names it not.
        language: Its language code as the provider gives it, or ``None``.
    """

    url: str
    name: str | None = None
    language: str | None = None


@dataclass(frozen=True)
class NamedRef:
    """A person, a studio, a network or a collection, as the provider numbers it.

    Attributes:
        id: Its id at the provider.
        name: Its name.
        image_url: Full URL of its logo, ``None`` when it has none.
    """

    id: int
    name: str
    image_url: str | None = None


@dataclass(frozen=True)
class CastMember:
    """One member of a media item's cast, as the provider lists it.

    Attributes:
        name: The person's name.
        role: The character played; empty when the provider names none.
        portrait_url: Full URL of the person's portrait, or ``None`` when the
            provider has none — never an empty string.
        person_id: The person's TMDB id, ``None`` when the provider does not give one.
    """

    name: str
    role: str = ""
    portrait_url: str | None = None
    person_id: int | None = None


@dataclass(frozen=True)
class MediaDetails:
    """Full details for a media item.

    Attributes:
        provider: Provider name.
        provider_id: Provider-specific media identifier.
        title: Display title.
        original_title: Title in original language.
        year: Release year.
        overview: Full plot summary.
        genres: List of genre names.
        runtime_minutes: Runtime in minutes.
        rating: Average rating (0-10 scale), ``None`` when nobody rated it: never 0.
        images: List of associated artwork items.
        external_ids: External identifiers keyed by source (e.g. "imdb" → "tt1234567").
        seasons: For TV shows, the season catalog summary (season number,
            episode count, optional poster). Empty for movies.
        genre_ids: Provider-specific genre identifiers (TMDB IDs). Used by
            classifier rules that match on numeric genre IDs rather than
            localised genre names.
        origin_countries: ISO 3166-1 alpha-2 codes from the production
            origin (typically TMDB's ``origin_country`` for TV, single-
            element list for movies). Used by classifier country-rules
            (e.g. anime detection).
        production_countries: ISO 3166-1 alpha-2 codes for production
            countries (TMDB's ``production_countries`` block, broader
            than origin_countries on movies).
        primary_backdrop_url: Provider's top-level backdrop URL, used as
            a last-resort fallback when ``images`` contains no
            ``backdrop`` entries.
        series_status: For TV shows, the production status string
            (e.g. ``"Ended"``, ``"Returning Series"``, ``"Canceled"``).
            ``None`` for movies or when unknown.
        episode_count: Total episode count for a TV series.
            ``None`` for movies or when unknown.
        trailer_url: YouTube URL of the first official trailer
            (``"https://www.youtube.com/watch?v=<key>"``).
            ``None`` when no trailer is available.
        creators: Everyone the provider names as the show's creator (TMDB ``created_by``), in
            :func:`names_in_order`'s order. Empty for a movie, and when the provider names none (TVDB
            never does: the sheet crosses TMDB, operator arbitration 2026-08-04).
        cast: The cast in the provider's order (TMDB ``order``, TVDB ``sort``).
            Empty when the provider lists none. The sheet written beside the medium holds the first ones.
        trailer_name: The title of the trailer ``trailer_url`` points to, or
            ``None`` when there is no trailer or the provider names it not.
        trailer_language: That trailer's language code as the provider gives it
            (TMDB ISO 639-1), or ``None``.
        next_trailers: The trailers that come after it, in the order they are preferred: a video is removed
            from YouTube while its provider still lists it.
        original_language: The medium's original language, folded to its two letter
            code by :func:`personalscraper.core.languages.language_code` (TMDB
            ``original_language``, TVDB ``originalLanguage``), or ``None`` when the
            provider names none. The acquisition takes an untagged release only when
            it is ``fr`` (row 857).
        release_date: A film's release date as the provider gives it (TMDB ``release_date``,
            ``YYYY-MM-DD``), or ``None`` for a show or when the provider names none. The
            acquisition reads it to tell a film not released yet (row 813).
        release_status: A film's release status as the provider names it (TMDB ``status``:
            « Released », « Post Production »…), or ``None`` for a show or when unknown.
        default_title: The provider's DEFAULT-language name of the medium, read before the
            configured-language translation replaces ``title`` (TVDB ``name``); empty when the
            provider has no such distinction. A show's sheet says it as its original title, and the
            acquisition heal reads it to keep the name releases may carry.
        directors: Everyone the provider names as its director, in :func:`names_in_order`'s order; empty for a
            show TMDB answers, which names its creators only (``creators``).
        director_refs: The directors again, each with its provider id (TMDB only), in ``directors``' order.
        creator_refs: The creators, likewise.
        studios: The production companies (TMDB only), in the provider's order.
        networks: A show's networks (TMDB only); empty for a movie.
        collection: The saga a movie belongs to (TMDB only), or ``None``.
        production_country_names: The names of ``production_countries``, one each, as the provider spells them (TMDB:
            in English whatever the language asked); empty when it gives none.
        overview_localized: Whether ``overview`` is in the configured language: TMDB answers that
            language or nothing, TVDB only where it holds the translation (else its default-language
            text stands in, usually English).
    """

    provider: str
    provider_id: str
    title: str = ""
    original_title: str = ""
    year: int | None = None
    overview: str = ""
    genres: list[str] = field(default_factory=list)
    runtime_minutes: int | None = None
    rating: float | None = None
    images: list[ArtworkItem] = field(default_factory=list)
    external_ids: dict[str, str] = field(default_factory=dict)
    seasons: list[SeasonInfo] = field(default_factory=list)
    genre_ids: list[int] = field(default_factory=list)
    origin_countries: list[str] = field(default_factory=list)
    production_countries: list[str] = field(default_factory=list)
    primary_backdrop_url: str = ""
    series_status: str | None = None
    episode_count: int | None = None
    trailer_url: str | None = None
    cast: list[CastMember] = field(default_factory=list)
    trailer_name: str | None = None
    trailer_language: str | None = None
    original_language: str | None = None
    default_title: str = ""
    release_date: str | None = None
    release_status: str | None = None
    overview_localized: bool = False
    directors: list[str] = field(default_factory=list)
    creators: list[str] = field(default_factory=list)
    production_country_names: list[str] = field(default_factory=list)
    #: How many votes stand behind ``rating``, ``None`` when the provider says none: never 0.
    vote_count: int | None = None
    director_refs: list[NamedRef] = field(default_factory=list)
    creator_refs: list[NamedRef] = field(default_factory=list)
    studios: list[NamedRef] = field(default_factory=list)
    networks: list[NamedRef] = field(default_factory=list)
    collection: NamedRef | None = None
    next_trailers: list[TrailerRef] = field(default_factory=list)


def names_in_order(names: Iterable[object]) -> list[str]:
    """Put the people a provider names in an order of ours: it returns the same ones in another from day to day.

    Args:
        names: Their names, as the provider gives them; what is no name is left out.

    Returns:
        Each name once, in alphabetical order, case and accents ignored.
    """
    return sorted({name for name in names if isinstance(name, str) and name}, key=lambda name: (folded(name), name))


def original_language_of(value: object) -> str | None:
    """Fold a provider's original-language field onto its two letter code.

    Args:
        value: TMDB's ``original_language`` (ISO 639-1) or TVDB's ``originalLanguage``
            (ISO 639-2), whatever its type.

    Returns:
        The language's code (``"fr"`` for ``"fra"``), or ``None`` when the field is
        absent, not a string, or names no language (``und``).
    """
    return language_code(value) if isinstance(value, str) else None


@dataclass(frozen=True)
class Notations:
    """Ratings/notations from a review source.

    Attributes:
        provider: Metadata provider that supplied this rating.
        source: Rating source ("imdb", "rotten_tomatoes", "trakt", "tmdb", "metacritic").
        score: Numerical score.
        votes_count: Number of votes, if known.
    """

    provider: str
    source: Literal["imdb", "rotten_tomatoes", "trakt", "tmdb", "metacritic"]
    score: float
    votes_count: int | None = None


@dataclass(frozen=True)
class Recommendation:
    """A content recommendation from a metadata provider.

    Attributes:
        provider: Provider that generated this recommendation.
        provider_id: Provider-specific identifier for the recommended item.
        title: Display title.
        year: Release year.
        media_type: "movie" or "tv".
        reason: Human-readable reason for the recommendation.
        external_ids: The other ids the provider gave the title beside ``provider_id``, keyed by
            source (``"imdb"``, ``"tmdb"``, ``"tvdb"``): a provider whose ``provider_id`` is a slug
            names the title by these in the library's and the follows' numbering. Empty when the
            provider gives none.
        poster: The poster's address, ``None`` when the provider gives none (Trakt gives none).
    """

    provider: str
    provider_id: str
    title: str
    year: int | None = None
    media_type: MediaType = MediaType.MOVIE
    reason: str = ""
    external_ids: dict[str, str] = field(default_factory=dict)
    poster: str | None = None


@dataclass(frozen=True)
class TitleCard:
    """What a suggestion card shows of a title, read by its TMDB id (rows 941, 942).

    Attributes:
        title: The title in the client's language, empty when TMDB gives none.
        poster: The poster's address, ``None`` when TMDB has none.
        external_ids: ``"tvdb"`` / ``"imdb"`` → the id as text, for those TMDB knows (asked for a show only).
    """

    title: str
    poster: str | None = None
    external_ids: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Video:
    """A video (trailer, teaser, clip) associated with a media item.

    Attributes:
        id: Provider-specific video identifier.
        site: Hosting site ("youtube" or "vimeo").
        key: Video key for constructing embed URLs.
        type: Video type ("trailer", "teaser", "clip"; "other" for a featurette and the rest).
        official: Whether this is an official video.
        size: Video resolution (e.g. 1080).
        iso_639_1: ISO 639-1 language code.
        name: Its title, or ``""``.
    """

    id: str
    site: Literal["youtube", "vimeo"]
    key: str
    type: Literal["trailer", "teaser", "clip", "other"] = "trailer"
    official: bool = False
    size: int | None = None
    iso_639_1: str = ""
    name: str = ""


@dataclass(frozen=True)
class EpisodeInfo:
    """A single episode within a TV season.

    Attributes:
        episode_number: Episode number within the season.
        title: Episode title.
        overview: Episode plot summary.
        air_date: Original air date as ISO-8601 string.
        runtime_minutes: Episode runtime in minutes.
        season_number: Season this episode belongs to (1-based; 0 for
            specials). Mirrors the parent ``SeasonDetails.season_number``
            but is duplicated here so callers that flatten episodes from
            multiple seasons still know each episode's season without
            tracking the source separately.
        still_url: Pre-resolved still-frame image URL for the episode,
            when provided. Used by the NFO writer to embed an
            ``<thumb>`` tag.
        external_ids: Mapping of provider name (``"tvdb"`` / ``"tmdb"`` /
            ``"imdb"``) to the per-episode provider identifier. Populated
            by the provider parser when the upstream payload carries the
            ID and propagated all the way to NFO generation so that
            ``<uniqueid>`` tags can be written without round-tripping
            through the show-level identifiers (DEV #2 of the
            ``provider-ids`` feature).
        title_fallback: ``True`` when *title* is not in the client's language: taken from
            the provider's default language because the client's has none, a placeholder
            (« Episode N »), or empty. An already filed episode is never renamed to such a
            title.
        title_unread: ``True`` when *title* is a fallback only because the list in the client's language
            did not answer: that language may name the episode, and is to be asked again.
        original_title: Its name in the provider's default language; empty when it gives one list only (TMDB).
    """

    episode_number: int
    title: str = ""
    overview: str = ""
    air_date: str = ""
    runtime_minutes: int | None = None
    season_number: int = 0
    still_url: str = ""
    external_ids: dict[str, str] = field(default_factory=dict)
    title_fallback: bool = False
    title_unread: bool = False
    original_title: str = ""


@dataclass(frozen=True)
class SeasonDetails:
    """Full details for a TV season.

    Attributes:
        provider: Provider name.
        tv_id: Provider-specific TV show identifier.
        season_number: Season number.
        episodes: List of episodes in this season.
    """

    provider: str
    tv_id: str
    season_number: int
    episodes: list[EpisodeInfo] = field(default_factory=list)


# -- MetadataClient base (DESIGN S4.1) ---------------------------------------


class MetadataClient:
    """Base class for metadata providers.

    Subclasses MUST declare an explicit ``provider_name`` ClassVar — the
    base value is empty and ``__init_subclass__`` raises ``TypeError`` at
    class-definition time when a concrete subclass omits it. This prevents
    silent fallback to the lowercase class name (which would break on a
    rename like ``TMDbClient``) and surfaces the error before any instance
    is constructed, even when a subclass overrides ``__init__`` without
    calling ``super().__init__()``.

    Capabilities are composed structurally through the atomic
    ``@runtime_checkable`` protocols in ``_contracts.py``: a client
    exposes a capability method (``get_artwork_urls``, ``get_keywords``,
    …) **only** when it actually implements it. The base class ships no
    stub methods, so ``isinstance(client, ArtworkProvider)`` is honest —
    a provider lacking a capability is simply absent from that
    capability's chain (registry eligibility, DESIGN §6).
    """

    REQUIRED_CREDS: ClassVar[list[str]] = []
    provider_name: ClassVar[str] = ""

    def __init_subclass__(cls, **kwargs: object) -> None:
        """Enforce that every subclass declares an explicit ``provider_name``.

        We err on the strict side: the moment a class inherits from
        ``MetadataClient`` and does not set a non-empty ``provider_name``
        ClassVar, this raises. There are no abstract intermediate bases
        in this family — concrete clients are the only valid subclasses,
        and surfacing the misconfiguration at class-definition time
        prevents silent fallback to an empty provider identifier in
        error messages and logs.

        Args:
            **kwargs: Forwarded to ``object.__init_subclass__``.

        Raises:
            TypeError: Subclass declares no (or empty) ``provider_name``.
        """
        super().__init_subclass__(**kwargs)
        if not cls.provider_name:
            raise TypeError(
                f"{cls.__name__} must declare an explicit provider_name ClassVar — "
                "see MetadataClient base class docstring."
            )

    def __init__(self, transport: HttpTransport, language: str = "fr-FR") -> None:
        self._transport = transport
        self._language = language
