"""TVDB response → typed model parsers.

Pure functions, no HTTP — testable against golden samples from
docs/reference/_samples/tvdb/. Handles TVDB envelope unwrapping,
3-char language codes, numeric artwork type IDs, and the
first_release object format.

Field shapes were confirmed against live TVDB v4 API responses on 2026-05-04
and are pinned by the golden samples in docs/reference/_samples/tvdb/.
"""

from __future__ import annotations

from collections.abc import Collection
from typing import Any

from personalscraper.api._contracts import ApiError
from personalscraper.api.metadata._base import (
    ArtworkItem,
    CastMember,
    EpisodeInfo,
    MediaDetails,
    SearchResult,
    SeasonDetails,
    SeasonInfo,
    Video,
    names_in_order,
)
from personalscraper.api.metadata._base import original_language_of as _original_language

# -- Artwork type mapping (confirmed from /artwork/types live call) -----------

_ARTWORK_POSTER = frozenset({2, 7, 14, 27})
#: What the address of the image TVDB serves for want of one holds.
_MISSING_PICTURE = "/images/missing/"
_ARTWORK_BACKDROP = frozenset({3, 8, 15})
_ARTWORK_CLEARLOGO = frozenset({23, 25})

# -- Language mapping (2-char pipeline → 3-char TVDB) ------------------------

_LANG_MAP: dict[str, str] = {
    "fr": "fra",
    "en": "eng",
    "es": "spa",
    "de": "deu",
    "it": "ita",
    "ja": "jpn",
    "ko": "kor",
    "pt": "por",
    "ru": "rus",
    "zh": "zho",
    "ar": "ara",
    "nl": "nld",
}


# -- Country mapping (TVDB's ISO 3166-1 alpha-3 → the pipeline's alpha-2) -------

# The countries that actually appear in TVDB releases: a full mapping is excessive.
_COUNTRY_MAP: dict[str, str] = {
    "usa": "US",
    "fra": "FR",
    "gbr": "GB",
    "deu": "DE",
    "ita": "IT",
    "esp": "ES",
    "jpn": "JP",
    "kor": "KR",
    "chn": "CN",
    "rus": "RU",
    "can": "CA",
    "aus": "AU",
    "bel": "BE",
    "nld": "NL",
    "swe": "SE",
    "nor": "NO",
    "dnk": "DK",
    "fin": "FI",
    "pol": "PL",
    "tur": "TR",
}


def parse_origin_countries(raw: dict[str, Any]) -> list[str]:
    """Read the country a TVDB record comes from.

    Args:
        raw: The unwrapped extended record; its ``originalCountry`` is a single 3-letter code.

    Returns:
        Its 2-letter code, alone in the list; empty when TVDB names none.
    """
    origin = raw.get("originalCountry") or raw.get("country")
    if not isinstance(origin, str) or not origin:
        return []
    return [_COUNTRY_MAP.get(origin.lower(), origin.upper()[:2])]


def map_language(pipeline_code: str) -> str:
    """Map a pipeline language code to a 3-char TVDB code.

    3-char codes pass through unchanged.  Locale strings (``"fr-FR"``,
    ``"fr_FR"``) are normalised to their primary subtag before lookup
    so that ``"fr-FR"`` → ``"fra"`` instead of falling through to
    ``"eng"`` — a silent regression that affected every caller passing
    a locale (the web sheet endpoint, the scraper factory, and every
    NFO written since the media-sheet shipped).

    Args:
        pipeline_code: 2-char ISO code (e.g. ``"fr"``, ``"en"``),
            3-char code (e.g. ``"fra"``), or locale (e.g. ``"fr-FR"``).

    Returns:
        3-char TVDB code, falling back to ``"eng"`` for unknown codes.
    """
    if len(pipeline_code) == 3:
        return pipeline_code
    # Normalise locale strings: "fr-FR", "fr_FR", "FR-fr" → "fr"
    primary = pipeline_code.lower().replace("_", "-").split("-")[0]
    return _LANG_MAP.get(primary, "eng")


def knows_language(pipeline_code: str) -> bool:
    """Whether :func:`map_language` reads a code as itself, and not as its English default.

    Args:
        pipeline_code: A code or a locale.

    Returns:
        Whether it is a 3-letter code, or a language the map names.
    """
    primary = pipeline_code.lower().replace("_", "-").split("-")[0]
    return len(pipeline_code) == 3 or primary in _LANG_MAP


# -- Envelope handling -------------------------------------------------------


def unwrap(data: dict[str, Any]) -> dict[str, Any] | list[Any]:
    """Strip the TVDB response envelope.

    All TVDB responses are wrapped in ``{"status": "success", "data": ...}``.
    On ``"failure"`` status, an ``ApiError`` is raised.

    Args:
        data: Full TVDB response dict.

    Returns:
        The unwrapped ``data`` payload (dict or list).

    Raises:
        ApiError: When ``status`` is ``"failure"``.
    """
    if data.get("status") == "failure":
        raise ApiError(
            provider="tvdb",
            http_status=0,
            provider_code=0,
            message=data.get("message", "Unknown TVDB error"),
        )
    return data.get("data", data)  # type: ignore[no-any-return]


# -- Search result parser ----------------------------------------------------

#: TVDB ``remote_ids[].sourceName`` values worth keeping, mapped to the short
#: provider keys used across this codebase. Other sources (TV Maze, Wikidata,
#: Official Website…) are dropped — nothing here consumes them.
_REMOTE_SOURCE_KEYS: dict[str, str] = {
    "themoviedb.com": "tmdb",
    "imdb": "imdb",
}


def _parse_remote_ids(raw_remote_ids: Any) -> dict[str, str]:
    """Map a TVDB ``remote_ids`` array to short-keyed cross-provider ids.

    Roughly a fifth of live TVDB search rows carry no ``remote_ids`` at all, so an
    empty mapping is a normal outcome, not a parse failure.

    Args:
        raw_remote_ids: The ``remote_ids`` value from a TVDB search item.

    Returns:
        Mapping such as ``{"tmdb": "202411", "imdb": "tt17220216"}``; empty when
        absent or malformed.
    """
    if not isinstance(raw_remote_ids, list):
        return {}
    mapped: dict[str, str] = {}
    for entry in raw_remote_ids:
        if not isinstance(entry, dict):
            continue
        source = str(entry.get("sourceName", "")).strip().lower()
        key = _REMOTE_SOURCE_KEYS.get(source)
        value = entry.get("id")
        if key and value and key not in mapped:
            mapped[key] = str(value)
    return mapped


def _picture(url: Any) -> str:
    """Read a picture's address, TVDB's grey « missing » image being no picture.

    Args:
        url: The address as TVDB says it, or nothing.

    Returns:
        The address, empty when there is none.
    """
    return url if isinstance(url, str) and _MISSING_PICTURE not in url else ""


def _localized_overview(raw: dict[str, Any], language: str | None) -> str:
    """Pick the synopsis of a search item in the client's language.

    A TVDB ``/search`` item carries ``overview`` in the entry's DEFAULT language (English for
    most entries) next to ``overviews``, a dict keyed by 3-letter language. The language's entry
    wins when it holds text; otherwise the default ``overview`` is kept, as before.

    Args:
        raw: A single item from the search ``data[]`` array.
        language: The client's 3-letter TVDB language (``"fra"``), or ``None`` to keep the default.

    Returns:
        The language's synopsis when non-empty, else the default ``overview`` (``""`` when absent).
    """
    overviews = raw.get("overviews")
    if language and isinstance(overviews, dict):
        localized = overviews.get(language)
        if isinstance(localized, str) and localized.strip():
            return localized
    return raw.get("overview", "") or ""


def _display_title(raw: dict[str, Any], language: str | None) -> str:
    """Pick the title a search item is shown by: the client's language, else English.

    The matching title stays ``name`` (it feeds the scraper's scoring and its dedup keys): this
    one is what the screens offer, TVDB's ``name`` being in the show's own language and script.

    Args:
        raw: A single item from the search ``data[]`` array.
        language: The client's 3-letter TVDB language (``"fra"``), or ``None`` for no display title.

    Returns:
        The first of ``translations[language]`` and ``translations["eng"]`` that holds text;
        ``""`` when neither does, or when ``translations`` is no dict.
    """
    translations = raw.get("translations")
    if language and isinstance(translations, dict):
        for one in (language, "eng"):
            translated = translations.get(one)
            if isinstance(translated, str) and translated.strip():
                return translated
    return ""


def parse_search_result(raw: dict[str, Any], provider: str, *, language: str | None = None) -> SearchResult:
    """Map a TVDB search item → SearchResult.

    Handles both series (``name``, ``first_air_time``, ``type=series``)
    and movie (``name``, ``type=movie``) search results.

    Args:
        raw: A single item from the search ``data[]`` array.
        provider: Provider name ("tvdb").
        language: The client's 3-letter TVDB language (``"fra"``): the synopsis is read from
            ``overviews[language]`` when it holds text. ``None`` keeps the default-language
            ``overview``. ``title`` is not localized here, it feeds the scraper's matching: the
            translation of the title goes to ``display_title``.

    Returns:
        Populated SearchResult.
    """
    media_type = "tv" if raw.get("type") == "series" else "movie"
    year_str = raw.get("year", "")
    year: int | None = None
    if year_str:
        try:
            year = int(str(year_str)[:4])
        except (ValueError, TypeError):
            year = None

    # TVDB exposes alternate titles two ways in the live /search response:
    # ``translations`` is a DICT keyed by ISO-639-3 language
    # ({"eng": "Murder Mindfully", "deu": "Achtsam Morden", ...}) and
    # ``aliases`` is a flat list[str]. The canonical (often non-English) title
    # is in ``name``. We surface the English translation as ``original_title``
    # and ALL alternate titles (every translation value + every alias) as
    # ``aliases`` so a folder named with any translated title still matches
    # (DEV #2). A legacy list-of-dicts ``translations`` shape is still handled
    # defensively.
    name = raw.get("name", "") or ""
    original = ""
    alt_titles: list[str] = []
    translations = raw.get("translations") or {}
    if isinstance(translations, dict):
        original = translations.get("eng", "") or ""
        alt_titles.extend(v for v in translations.values() if isinstance(v, str) and v)
    elif isinstance(translations, list):
        for t in translations:
            if isinstance(t, dict) and t.get("name"):
                if t.get("language") == "eng" and not original:
                    original = t["name"]
                alt_titles.append(t["name"])
    raw_aliases = raw.get("aliases") or []
    if isinstance(raw_aliases, list):
        alt_titles.extend(a for a in raw_aliases if isinstance(a, str) and a)

    # Dedup (preserve order), dropping the primary title and empties.
    seen: set[str] = set()
    aliases: list[str] = []
    for alt in alt_titles:
        if alt and alt != name and alt not in seen:
            seen.add(alt)
            aliases.append(alt)

    return SearchResult(
        provider=provider,
        provider_id=str(raw.get("tvdb_id", raw.get("id", ""))),
        title=name,
        year=year,
        media_type=media_type,  # type: ignore[arg-type]
        overview=_localized_overview(raw, language),
        poster_url=_picture(raw.get("image_url")),
        original_title=original,
        aliases=tuple(aliases),
        external_ids=_parse_remote_ids(raw.get("remote_ids")),
        display_title=_display_title(raw, language),
        released=raw.get("first_air_time") or "",
    )


# -- Artwork parser ----------------------------------------------------------


def parse_artwork(raw: dict[str, Any], *, season: int | None = None) -> ArtworkItem | None:
    """Map a single TVDB artwork object → ArtworkItem.

    Numeric ``type`` IDs are mapped to string types:
    - Posters (2, 7, 14, 27) → ``"poster"`` or ``"season_poster"`` when season is set
    - Backgrounds (3, 8, 15) → ``"backdrop"``
    - ClearLogos (23, 25) → ``"landscape"``
    - All other types → ``None`` (skip)

    Image URLs are full URLs — used directly.

    Args:
        raw: A single artwork object from an ``artworks[]`` array.
        season: If provided, poster type becomes ``"season_poster"``.

    Returns:
        An ArtworkItem, or ``None`` if the artwork type is not pipeline-relevant.
    """
    type_id = raw.get("type", 0)
    # TVDB exposes a popularity score on artworks (``score`` field).
    # Surface it via ArtworkItem.vote_average so the unified selector
    # (artwork.order_images) can use the same tie-breaker for
    # both providers.
    score_raw = raw.get("score")
    try:
        vote = float(score_raw) if score_raw is not None else 0.0
    except (TypeError, ValueError):
        vote = 0.0

    if type_id in _ARTWORK_POSTER:
        artwork_type = "season_poster" if season is not None else "poster"
        return ArtworkItem(
            type=artwork_type,  # type: ignore[arg-type]
            url=raw.get("image", "") or "",
            language=raw.get("language", "") or "",
            season=season,
            vote_average=vote,
        )
    if type_id in _ARTWORK_BACKDROP:
        return ArtworkItem(
            type="backdrop",
            url=raw.get("image", "") or "",
            language=raw.get("language", "") or "",
            vote_average=vote,
        )
    if type_id in _ARTWORK_CLEARLOGO:
        return ArtworkItem(
            type="landscape",
            url=raw.get("image", "") or "",
            language=raw.get("language", "") or "",
            vote_average=vote,
        )
    return None


def parse_artworks(artworks: list[dict[str, Any]], *, season: int | None = None) -> list[ArtworkItem]:
    """Parse a list of TVDB artwork objects into ArtworkItems, skipping irrelevant types.

    Args:
        artworks: Raw ``artworks[]`` array from a TVDB entity response.
        season: If provided, poster types become ``"season_poster"``.

    Returns:
        List of ArtworkItem (irrelevant types filtered out).
    """
    items: list[ArtworkItem] = []
    for a in artworks or []:
        item = parse_artwork(a, season=season)
        if item is not None:
            items.append(item)
    return items


# -- Cast parser -------------------------------------------------------------


def parse_cast(characters: Any) -> list[CastMember]:
    """Map TVDB ``characters[]`` → list[CastMember], in TVDB's ``sort``.

    Only ``peopleType == "Actor"`` records are cast (directors and writers
    share the array). The portrait is the record's ``image``, else the
    person's ``personImgURL``: the character image is empty for some actors
    whose photo TVDB still serves. The sort is stable, so ties keep the
    payload's position and records with no ``sort`` follow the sorted ones.

    Args:
        characters: Raw ``characters`` value of a series/movie extended response.

    Returns:
        The cast; actors without a ``personName`` are left out. Empty when TVDB
        lists none.
    """
    if not isinstance(characters, list):
        return []
    ranked: list[tuple[float, CastMember]] = []
    for char in characters:
        if not isinstance(char, dict):
            continue
        person_type = char.get("peopleType") or char.get("personType") or ""
        if not isinstance(person_type, str) or person_type.lower() != "actor":
            continue
        name = char.get("personName")
        if not isinstance(name, str) or not name:
            continue
        role = char.get("name")
        portrait = char.get("image") or char.get("personImgURL")
        sort = char.get("sort")
        rank = float(sort) if isinstance(sort, int) and not isinstance(sort, bool) else float("inf")
        ranked.append(
            (
                rank,
                CastMember(
                    name=name,
                    role=role if isinstance(role, str) else "",
                    portrait_url=portrait if isinstance(portrait, str) and portrait else None,
                ),
            )
        )
    ranked.sort(key=lambda entry: entry[0])
    return [member for _, member in ranked]


# -- Media details parser ----------------------------------------------------


def aired_seasons(raw: dict[str, Any]) -> dict[int, dict[str, Any]]:
    """Read the seasons of a series, one record a number.

    TVDB v4 lists one season record per (number × order type): official (aired), dvd, absolute, alternate… Keeping
    them all duplicated every season number, which downstream multiplied whole seasons of episodes (the §5
    completeness « double voire triple » bug) and doubled the per-season API calls. The official order is kept when
    present, and the first record of a number wins regardless.

    Args:
        raw: Unwrapped ``data`` of a series' extended response.

    Returns:
        Each season's record by its number, in the response's order; empty for a movie.
    """

    def order_type(entry: dict[str, Any]) -> str | None:
        """Read the order a record belongs to."""
        entry_type = entry.get("type")
        return entry_type.get("type") if isinstance(entry_type, dict) else None

    listed = [s for s in raw.get("seasons") or [] if isinstance(s, dict)]
    seasons: dict[int, dict[str, Any]] = {}
    for one in [s for s in listed if order_type(s) == "official"] or listed:
        if isinstance(one.get("number"), int):
            seasons.setdefault(one["number"], one)
    return seasons


def parse_media_details(raw: dict[str, Any], provider: str) -> MediaDetails:
    """Map TVDB series or movie extended → MediaDetails.

    Handles field differences between series and movies:
    - Series: ``firstAired`` (string), ``averageRuntime`` (int)
    - Movies: ``first_release`` (object), ``runtime`` (int)

    Args:
        raw: Unwrapped ``data`` from series/movie extended response.
        provider: Provider name ("tvdb").

    Returns:
        Populated MediaDetails.
    """
    is_movie = "first_release" in raw

    # Year
    year: int | None = None
    if is_movie:
        fr = raw.get("first_release")
        if isinstance(fr, dict):
            date_str = fr.get("date", "")
            try:
                year = int(date_str[:4])
            except (ValueError, TypeError):
                year = None
    else:
        date_str = raw.get("firstAired", "")
        try:
            year = int(date_str[:4])
        except (ValueError, TypeError):
            year = None

    # Runtime
    runtime_minutes: int | None = None
    if is_movie:
        runtime_minutes = raw.get("runtime") or None
    else:
        runtime_minutes = raw.get("averageRuntime") or None

    # Genres (TVDB returns array of {id, name} dicts; surface both names
    # and numeric IDs in parallel so consumers can rule-match either).
    raw_genres = raw.get("genres", []) or []
    genres: list[str] = [g["name"] for g in raw_genres if isinstance(g, dict) and g.get("name")]
    genre_ids: list[int] = [int(g["id"]) for g in raw_genres if isinstance(g, dict) and isinstance(g.get("id"), int)]

    # Artworks
    images = parse_artworks(raw.get("artworks", []) or [])

    # Primary backdrop URL: TVDB returns a top-level ``image`` field
    # which is the editor-pick poster, not a backdrop. Use the first
    # ``backdrop`` artwork as the primary fallback for landscape
    # selection, mirroring TMDB semantics.
    primary_backdrop_url = ""
    for a in images:
        if a.type == "backdrop" and a.url:
            primary_backdrop_url = a.url
            break

    # ``companies`` may carry production-country hints but is too noisy to rely on, so
    # production_countries stays empty for TVDB.
    origin_countries = parse_origin_countries(raw)

    # Seasons summary (TVDB extended series response has ``seasons[*]``
    # with ``number`` and ``image``, but NO ``episodeCount`` — the
    # media-sheet shipped with every season showing 0 because the parser
    # was reading a key that does not exist). For movies this field is
    # absent; the loop below produces an empty list.
    #
    # Derive per-season counts from the ``episodes`` array (same response),
    # grouping on ``seasonNumber``.  When the array is absent (trimmed
    # golden fixture, edge-case series), leave counts at 0 so the UI can
    # say « inconnu » honestly.
    #
    raw_episodes = raw.get("episodes") or []

    # Group episodes by season number to derive per-season counts.
    episode_counts_by_season: dict[int, int] = {}
    if isinstance(raw_episodes, list):
        for ep in raw_episodes:
            if not isinstance(ep, dict):
                continue
            sn = ep.get("seasonNumber")
            if isinstance(sn, int):
                episode_counts_by_season[sn] = episode_counts_by_season.get(sn, 0) + 1

    seasons: list[SeasonInfo] = []
    for s_num, s in aired_seasons(raw).items():
        # Episode count per season: prefer the count derived from the
        # root ``episodes`` array (real-world path — the live API does
        # NOT send ``episodeCount`` on season objects). Fall back to
        # the season's own ``episodeCount`` when the episodes array is
        # absent AND the season carries that key (legacy fixtures,
        # other API shapes). Otherwise 0 (honest unknown).
        ep_count = 0
        derived = episode_counts_by_season.get(s_num)
        if derived is not None:
            ep_count = derived
        else:
            sc = s.get("episodeCount")
            if isinstance(sc, int) and sc > 0:
                ep_count = sc
        seasons.append(
            SeasonInfo(
                season_number=s_num,
                episode_count=ep_count,
                overview=s.get("overview") or "",
                poster_url=_picture(s.get("image")),
            )
        )

    # External IDs
    external_ids: dict[str, str] = {}
    for rid in raw.get("remoteIds", []) or []:
        if not isinstance(rid, dict):
            continue
        source = rid.get("sourceName", "")
        rid_id = rid.get("id", "")
        if source == "IMDB":
            external_ids["imdb"] = rid_id
        elif source == "TheMovieDB.com" or source == "TheMovieDB":
            external_ids["tmdb"] = rid_id
        elif source == "TVDB":
            external_ids["tvdb"] = rid_id

    title = raw.get("name", "") or ""

    # -- Media-sheet fields (DESIGN D4/D9) ----------------------------------
    # Series status: TVDB status.name for series; None for movies.
    series_status: str | None = None
    if not is_movie:
        raw_status = raw.get("status")
        if isinstance(raw_status, dict):
            status_name = raw_status.get("name")
            if isinstance(status_name, str) and status_name:
                series_status = status_name

    # Director: TVDB series extended response may include a ``characters``
    # array: every person with a director-type role is kept.
    # TVDB v4 character records vary in shape across API revisions — the
    # ``personType`` / ``peopleType`` field naming has changed. We try both
    # known keys and name nobody rather than guess (D4/D9).
    directors: list[str] = []
    characters = raw.get("characters") or []
    if isinstance(characters, list):
        for char in characters:
            if not isinstance(char, dict):
                continue
            person_type = char.get("peopleType") or char.get("personType") or ""
            if isinstance(person_type, str) and person_type.lower() == "director":
                person_name = char.get("personName") or char.get("name") or ""
                directors.append(person_name)

    # Episode count: derived from the episodes array (not a single top-level
    # field — TVDB extended does not carry ``number_of_episodes``).  When the
    # episodes array is absent, stay None so the UI can say « inconnu ».
    episode_count: int | None = None
    if episode_counts_by_season:
        episode_count = sum(episode_counts_by_season.values())

    # Trailer URL: TVDB does not provide YouTube trailers in a structured
    # form compatible with the media-sheet. Leave ``None``.
    trailer_url: str | None = None

    return MediaDetails(
        provider=provider,
        provider_id=str(raw.get("id", "")),
        title=title,
        original_title="",
        original_language=_original_language(raw.get("originalLanguage")),
        year=year,
        overview=raw.get("overview", "") or "",
        genres=genres,
        runtime_minutes=runtime_minutes,
        rating=None,  # TVDB score is a popularity rank, not a rating
        images=images,
        external_ids=external_ids,
        seasons=seasons,
        genre_ids=genre_ids,
        origin_countries=origin_countries,
        production_countries=[],
        primary_backdrop_url=primary_backdrop_url,
        directors=names_in_order(directors),
        series_status=series_status,
        episode_count=episode_count,
        trailer_url=trailer_url,
        creators=[],  # TVDB has no created_by — the sheet endpoint crosses TMDB
        cast=parse_cast(characters),
        overview_localized=raw.get("overviewLocalized") is True,
    )


# -- Episode parser ----------------------------------------------------------


def parse_episode(raw: dict[str, Any], *, title_fallback: bool = False, title_unread: bool = False) -> EpisodeInfo:
    """Map a TVDB episode object → EpisodeInfo.

    Populates :attr:`EpisodeInfo.external_ids` with whatever per-episode
    identifiers the TVDB payload surfaces : the canonical TVDB episode
    ID (``raw["id"]``) plus any cross-references TVDB ships in the
    ``remoteIds`` array (``IMDB`` → ``"imdb"``,
    ``TheMovieDB.com`` / ``TheMovieDB`` → ``"tmdb"``). Empty IDs are
    omitted so callers can distinguish "absent" from "blank string".

    Args:
        raw: A single episode from ``episodes[]``.
        title_fallback: ``True`` when the caller filled ``name`` from the default language;
            an episode with no name at all is a fallback too.
        title_unread: ``True`` when the client's language did not answer: its name is unknown, not absent.

    Returns:
        Populated EpisodeInfo.
    """
    external_ids: dict[str, str] = {}
    tvdb_episode_id = raw.get("id")
    if tvdb_episode_id:
        external_ids["tvdb"] = str(tvdb_episode_id)
    for rid in raw.get("remoteIds", []) or []:
        if not isinstance(rid, dict):
            continue
        source = rid.get("sourceName", "")
        rid_id = rid.get("id", "")
        if not rid_id:
            continue
        if source == "IMDB":
            external_ids["imdb"] = str(rid_id)
        elif source in ("TheMovieDB.com", "TheMovieDB"):
            external_ids["tmdb"] = str(rid_id)
    title = raw.get("name", "") or ""
    return EpisodeInfo(
        episode_number=raw.get("number", 0),
        title=title,
        overview=raw.get("overview", "") or "",
        air_date=raw.get("aired", "") or "",
        runtime_minutes=raw.get("runtime") or None,
        season_number=int(raw.get("seasonNumber") or 0),
        still_url=_picture(raw.get("image")),
        external_ids=external_ids,
        title_fallback=title_fallback or not title.strip(),
        title_unread=title_unread,
        original_title=raw.get("originalName") or "",
    )


# -- Season details parser ---------------------------------------------------


def parse_season_details(
    raw: dict[str, Any],
    provider: str,
    tv_id: str,
    season_number: int,
    fallback_ids: Collection[object] = (),
    titles_unread: bool = False,
) -> SeasonDetails:
    """Map TVDB episodes response → SeasonDetails.

    Args:
        raw: Unwrapped ``data`` from the episodes endpoint (contains ``episodes[]``).
        provider: Provider name ("tvdb").
        tv_id: TVDB series ID.
        season_number: Season number.
        fallback_ids: TVDB episode ids whose name is not in the client's language (filled
            from the default language, or absent).
        titles_unread: ``True`` when the list in the client's language did not answer.

    Returns:
        Populated SeasonDetails.
    """
    episodes_raw = raw.get("episodes", []) or []
    episodes = [
        parse_episode(ep, title_fallback=ep.get("id") in fallback_ids, title_unread=titles_unread)
        for ep in episodes_raw
    ]
    return SeasonDetails(
        provider=provider,
        tv_id=tv_id,
        season_number=season_number,
        episodes=episodes,
    )


# -- Video parser ------------------------------------------------------------


def parse_video(raw: dict[str, Any]) -> Video | None:
    """Map a TVDB trailer object → Video.

    TVDB trailers are less structured than TMDB. Extracts the YouTube
    key from the URL if possible.

    Args:
        raw: A single trailer item from ``trailers[]``.

    Returns:
        A Video, or ``None`` if the trailer has no usable URL.
    """
    url = raw.get("url", "") or ""
    if not url:
        return None
    key = ""
    if "youtube.com" in url or "youtu.be" in url:
        if "v=" in url:
            key = url.split("v=")[-1].split("&")[0]
        elif "youtu.be/" in url:
            key = url.split("youtu.be/")[-1].split("?")[0]
    return Video(
        id=str(raw.get("id", "")),
        site="youtube",
        key=key,
        type="trailer",
        official=bool(raw.get("official", False)),
        iso_639_1=raw.get("language", "") or "",
    )


def parse_videos(trailers: list[dict[str, Any]]) -> list[Video]:
    """Parse a list of TVDB trailer objects into Videos.

    Args:
        trailers: Raw ``trailers[]`` array from a TVDB entity response.

    Returns:
        List of Video (unusable trailers filtered out).
    """
    videos: list[Video] = []
    for t in trailers or []:
        v = parse_video(t)
        if v is not None and v.key:
            videos.append(v)
    return videos
