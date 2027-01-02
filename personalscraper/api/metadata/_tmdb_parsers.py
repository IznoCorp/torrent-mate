"""TMDB response → typed model parsers.

Pure functions, no HTTP — testable against golden samples from
docs/reference/_samples/tmdb/. Every parser maps raw TMDB JSON
fields to the typed models defined in api/metadata/_base.py.

Field shapes were confirmed against live TMDB API responses on 2026-05-04
and are pinned by the golden samples in docs/reference/_samples/tmdb/.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from personalscraper.api._contracts import MediaType
from personalscraper.api.metadata._base import (
    ArtworkItem,
    CastMember,
    EpisodeInfo,
    MediaDetails,
    NamedRef,
    Recommendation,
    SearchResult,
    SeasonDetails,
    SeasonInfo,
    TitleCard,
    TrailerRef,
    Video,
    names_in_order,
)
from personalscraper.api.metadata._base import original_language_of as _original_language

IMAGE_BASE = "https://image.tmdb.org/t/p/"
# TMDB serves profiles only at w45 / w185 / h632 / original (not the posters' w780).
PROFILE_SIZE = "w185"
# The poster size a search result and a suggestion card take.
POSTER_SIZE = "w500"
# A company's or a network's logo.
LOGO_SIZE = "w185"


def _optional_float(value: Any) -> float | None:
    """Coerce a raw JSON value to float, or None when it is absent/malformed.

    Defensive on purpose: this parser sits on the scrape path, so a provider
    returning an unexpected shape must degrade to "unknown" rather than raise
    and break an identification that never needed the field.

    Args:
        value: Raw value from the provider payload.

    Returns:
        The value as a float, or None when absent or not numeric.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _optional_int(value: Any) -> int | None:
    """Coerce a raw JSON value to int, or None when it is absent/malformed.

    Args:
        value: Raw value from the provider payload.

    Returns:
        The value as an int, or None when absent or not numeric.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _build_image_url(path: str | None, size: str) -> str:
    """Build a full TMDB image URL from a file_path and size.

    Args:
        path: Image file_path from TMDB (e.g. "/abc.jpg").
        size: Width code (e.g. "w500", "w780", "original").

    Returns:
        Full URL, or empty string if path is None/empty.
    """
    if not path:
        return ""
    return f"{IMAGE_BASE}{size}{path}"


def _optional_text(value: Any) -> str | None:
    """Return a non-empty string as is, anything else as None.

    Args:
        value: Raw value from the provider payload.

    Returns:
        The string, or None when absent, empty or not a string.
    """
    return value if isinstance(value, str) and value else None


def _entries(value: Any) -> list[dict[str, Any]]:
    """Return a payload list's objects, an absent or malformed list having none.

    Args:
        value: Raw value from the provider payload.

    Returns:
        Its objects.
    """
    return [one for one in value if isinstance(one, dict)] if isinstance(value, list) else []


def _credits(raw: dict[str, Any]) -> dict[str, Any]:
    """Return a details response's credits, a movie's or a show's.

    Args:
        raw: Full movie or TV details response.

    Returns:
        The credits; empty when the response carries none.
    """
    credits = raw.get("credits") or raw.get("aggregate_credits")
    return credits if isinstance(credits, dict) else {}


def _directing(raw: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the crew members who directed.

    Args:
        raw: Full movie details response.

    Returns:
        Them, in the provider's order.
    """
    return [one for one in _entries(_credits(raw).get("crew")) if one.get("job") == "Director"]


def _created_by(raw: dict[str, Any]) -> list[dict[str, Any]]:
    """Return a show's creators.

    Args:
        raw: Full TV details response.

    Returns:
        Them, in the provider's order.
    """
    return _entries(raw.get("created_by"))


def _people(raw: dict[str, Any]) -> list[dict[str, Any]]:
    """Return everyone a sheet names: the cast, the directors and the creators.

    Args:
        raw: Full movie or TV details response.

    Returns:
        Them, the payload's own objects.
    """
    return [*_entries(_credits(raw).get("cast")), *_directing(raw), *_created_by(raw)]


def _in_another_script(name: Any) -> bool:
    """Say whether a name holds letters and none of them is Latin.

    Args:
        name: Raw name from the provider payload.

    Returns:
        ``True`` for « 于仁泰 »; ``False`` for « Éric », and for what holds no letter.
    """
    letters = [char for char in name if char.isalpha()] if isinstance(name, str) else []
    return bool(letters) and not any(unicodedata.name(char, "").startswith("LATIN") for char in letters)


def lacks_latin_names(raw: dict[str, Any]) -> bool:
    """Say whether a sheet would name someone in a script its reader may not read.

    Args:
        raw: Full movie or TV details response.

    Returns:
        ``True`` when one of the people named has no Latin letter in their name.
    """
    return any(_in_another_script(person.get("name")) for person in _people(raw))


def spell_in_latin(raw: dict[str, Any], english: dict[str, Any]) -> None:
    """Give each person named in another script the name TMDB's English answer has for the same person.

    A name the English answer does not spell in Latin letters either stays as it was.

    Args:
        raw: Full movie or TV details response, changed in place.
        english: The same medium's response, asked in English.
    """
    spelt = {one.get("id"): one.get("name") for one in _people(english) if not _in_another_script(one.get("name"))}
    for person in _people(raw):
        if _in_another_script(person.get("name")):
            person["name"] = spelt.get(person.get("id")) or person["name"]


def _ref_id(value: Any) -> int | None:
    """Read a provider id.

    Args:
        value: Raw value from the provider payload.

    Returns:
        The id, or ``None`` for anything but a positive integer.
    """
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def _refs(entries: Any, *, logo: bool = False) -> list[NamedRef]:
    """Map a list of named entries that carry a provider id, each id once, in the provider's order.

    Args:
        entries: Raw list from the provider payload.
        logo: Whether each entry's logo is read.

    Returns:
        The references; an entry without an id or a name is left out.
    """
    kept: dict[int, NamedRef] = {}
    for one in _entries(entries):
        ref_id, name = _ref_id(one.get("id")), _optional_text(one.get("name"))
        if ref_id is None or name is None:
            continue
        image = _build_image_url(one.get("logo_path"), LOGO_SIZE) or None if logo else None
        kept.setdefault(ref_id, NamedRef(ref_id, name, image))
    return list(kept.values())


def _people_refs(entries: list[dict[str, Any]]) -> list[NamedRef]:
    """Map people onto their references, in the order the sheet names them in (:func:`names_in_order`).

    Args:
        entries: Raw people.

    Returns:
        Each person once.
    """
    refs = _refs(entries)
    order = {name: place for place, name in enumerate(names_in_order(ref.name for ref in refs))}
    return sorted(refs, key=lambda ref: order[ref.name])


def parse_cast(raw: dict[str, Any]) -> list[CastMember]:
    """Map a details response's cast → list[CastMember], in TMDB's ``order``.

    Movies carry ``credits.cast[*].character``; shows (fetched with
    ``aggregate_credits``) carry ``aggregate_credits.cast[*].roles[*].character``,
    of which the first role is kept. The sort is stable, so members TMDB gives
    no ``order`` keep their payload position after the ordered ones.

    Args:
        raw: Full movie or TV details response.

    Returns:
        The cast; members without a name are left out. Empty when TMDB lists none.
    """
    ranked: list[tuple[float, CastMember]] = []
    for person in _entries(_credits(raw).get("cast")):
        name = _optional_text(person.get("name"))
        if name is None:
            continue
        role = person.get("character")
        if role is None:
            roles = person.get("roles") or []
            first = roles[0] if isinstance(roles, list) and roles else None
            role = first.get("character") if isinstance(first, dict) else None
        order = person.get("order")
        rank = float(order) if isinstance(order, int) and not isinstance(order, bool) else float("inf")
        ranked.append(
            (
                rank,
                CastMember(
                    name=name,
                    role=role if isinstance(role, str) else "",
                    portrait_url=_build_image_url(person.get("profile_path"), PROFILE_SIZE) or None,
                    person_id=_ref_id(person.get("id")),
                ),
            )
        )
    ranked.sort(key=lambda entry: entry[0])
    return [member for _, member in ranked]


def parse_search_result(raw: dict[str, Any], provider: str) -> SearchResult:
    """Map a single TMDB search result → SearchResult.

    Handles both movie (``title``, ``release_date``) and TV
    (``name``, ``first_air_date``) field naming.

    Args:
        raw: A single item from ``results[]``.
        provider: Provider name (always "tmdb").

    Returns:
        Populated SearchResult.
    """
    is_tv = "name" in raw and "title" not in raw
    title = raw.get("name" if is_tv else "title", "")
    original_title = raw.get("original_name" if is_tv else "original_title", "")
    date_str = raw.get("first_air_date" if is_tv else "release_date", "")

    year: int | None = None
    if date_str:
        try:
            year = int(date_str[:4])
        except (ValueError, TypeError):
            year = None

    return SearchResult(
        provider=provider,
        provider_id=str(raw["id"]),
        title=title or "",
        year=year,
        media_type=MediaType.TV if is_tv else MediaType.MOVIE,
        overview=raw.get("overview", "") or "",
        poster_url=_build_image_url(raw.get("poster_path"), "w500"),
        original_title=original_title or "",
        popularity=_optional_float(raw.get("popularity")),
        vote_count=_optional_int(raw.get("vote_count")),
        released=date_str or "",
    )


def parse_titles(raw: dict[str, Any]) -> tuple[str, ...]:
    """Read every title of a TMDB details answer carrying its translations and alternative titles.

    A translation TMDB holds without a title of its own (an empty string) names nothing. A film's alternative
    titles are under ``titles``, a show's under ``results``.

    Args:
        raw: The details answer.

    Returns:
        The titles, each once, the English translation's first when there is one.
    """
    translations = (raw.get("translations") or {}).get("translations") or []
    translated = [
        (one.get("iso_639_1"), (one.get("data") or {}).get("title") or (one.get("data") or {}).get("name"))
        for one in translations
    ]
    alternative = raw.get("alternative_titles") or {}
    named = [
        *(title for language, title in translated if language == "en"),
        *(raw.get(key) for key in ("title", "name", "original_title", "original_name")),
        *(title for _language, title in translated),
        *(one.get("title") for one in alternative.get("titles") or alternative.get("results") or []),
    ]
    return tuple(dict.fromkeys(title for title in named if isinstance(title, str) and title.strip()))


def parse_artwork(images_raw: dict[str, Any], *, season: int | None = None) -> list[ArtworkItem]:
    """Merge TMDB backdrops + posters + logos → list[ArtworkItem].

    Mapping:
    - ``backdrops[*]`` → ``ArtworkItem(type="backdrop")`` at w1280
    - ``posters[*]``  → ``ArtworkItem(type="poster")`` at w780
    - ``logos[*]``    → ``ArtworkItem(type="landscape")`` at w500
    - When ``season`` is provided, ``type="season_poster"`` for posters.

    Args:
        images_raw: The ``images`` sub-object from a details response.
        season: Season number for season-poster context (None for movie/main).

    Returns:
        Merged list of ArtworkItem, ordered backdrops → posters → logos.
    """
    items: list[ArtworkItem] = []

    for img in images_raw.get("backdrops", []) or []:
        items.append(
            ArtworkItem(
                type="backdrop",
                url=_build_image_url(img.get("file_path"), "w1280"),
                language=img.get("iso_639_1") or "",
                vote_average=float(img.get("vote_average") or 0.0),
            )
        )

    poster_type = "season_poster" if season is not None else "poster"
    for img in images_raw.get("posters", []) or []:
        items.append(
            ArtworkItem(
                type=poster_type,  # type: ignore[arg-type]
                url=_build_image_url(img.get("file_path"), "w780"),
                language=img.get("iso_639_1") or "",
                season=season,
                vote_average=float(img.get("vote_average") or 0.0),
            )
        )

    for img in images_raw.get("logos", []) or []:
        items.append(
            ArtworkItem(
                type="landscape",
                url=_build_image_url(img.get("file_path"), "w500"),
                language=img.get("iso_639_1") or "",
                vote_average=float(img.get("vote_average") or 0.0),
            )
        )

    return items


def parse_media_details(raw: dict[str, Any], provider: str) -> MediaDetails:
    """Map TMDB movie or TV details → MediaDetails.

    Handles both movie-specific fields (``title``, ``release_date``, ``runtime``,
    ``imdb_id``) and TV-specific fields (``name``, ``first_air_date``,
    ``episode_run_time``, ``external_ids.tvdb_id``).

    ``runtime_minutes``: for movies → ``raw["runtime"]`` (may be null);
    for TV → ``max(raw["episode_run_time"])`` if array is non-empty, else None.

    Args:
        raw: Full movie or TV details response.
        provider: Provider name ("tmdb").

    Returns:
        Populated MediaDetails.
    """
    is_tv = "name" in raw and "title" not in raw

    # Runtime
    runtime_minutes: int | None = None
    if is_tv:
        runtimes = raw.get("episode_run_time") or []
        runtime_minutes = max(runtimes) if runtimes else None
    else:
        runtime_minutes = raw.get("runtime") or None

    # Genres (names + IDs in parallel — classifier rules consume IDs).
    raw_genres = raw.get("genres", []) or []
    genres = [g["name"] for g in raw_genres if isinstance(g, dict) and g.get("name")]
    genre_ids = [int(g["id"]) for g in raw_genres if isinstance(g, dict) and isinstance(g.get("id"), int)]

    # Images (curated artwork list)
    images = parse_artwork(raw.get("images", {}) or {})

    # Primary backdrop URL fallback (top-level ``backdrop_path`` is the
    # provider's editor-pick; consumers fall back to it when ``images``
    # carries no ``backdrop`` entries).
    primary_backdrop_url = _build_image_url(raw.get("backdrop_path"), "w1280")

    # Country lists. Movies: ``production_countries[*].iso_3166_1``.
    # TV: ``origin_country: [<code>, ...]`` (top-level) and optionally
    # ``production_countries`` too (newer TMDB responses include both).
    origin_countries: list[str] = []
    raw_origin = raw.get("origin_country") or []
    if isinstance(raw_origin, list):
        origin_countries = [c for c in raw_origin if isinstance(c, str)]
    production_countries: list[str] = []
    country_names: list[str] = []
    for pc in raw.get("production_countries", []) or []:
        if isinstance(pc, dict):
            code = pc.get("iso_3166_1")
            if isinstance(code, str):
                production_countries.append(code)
                country_names.append(str(pc.get("name") or ""))

    # Seasons (TV only). Provider responses give a ``seasons[*]`` block on
    # ``/tv/{id}`` with ``season_number``, ``episode_count``, ``overview``,
    # ``poster_path``. Empty for movies.
    seasons: list[SeasonInfo] = []
    for s in raw.get("seasons", []) or []:
        if not isinstance(s, dict):
            continue
        s_num = s.get("season_number")
        if not isinstance(s_num, int):
            continue
        seasons.append(
            SeasonInfo(
                season_number=s_num,
                episode_count=int(s.get("episode_count") or 0),
                overview=s.get("overview") or "",
                poster_url=_build_image_url(s.get("poster_path"), "w500"),
            )
        )

    # External IDs
    external_ids: dict[str, str] = {}
    imdb = raw.get("imdb_id")
    if imdb:
        external_ids["imdb"] = imdb
    ext = raw.get("external_ids")
    if ext and isinstance(ext, dict):
        for src in ("tvdb_id", "imdb_id", "wikidata_id", "facebook_id", "instagram_id", "twitter_id"):
            v = ext.get(src)
            if v and isinstance(v, str):
                key = src.replace("_id", "")
                if key not in external_ids:
                    external_ids[key] = v

    # Year
    date_str = raw.get("first_air_date" if is_tv else "release_date", "")
    year: int | None = None
    if date_str:
        try:
            year = int(date_str[:4])
        except (ValueError, TypeError):
            year = None

    # -- Media-sheet fields (DESIGN D4/D9) ----------------------------------
    # A show names its creators, never a director (operator arbitration 2026-08-04); a movie its directors.
    creators = names_in_order(one.get("name") for one in _created_by(raw)) if is_tv else []
    directors = [] if is_tv else names_in_order(one.get("name") for one in _directing(raw))

    # Series status: TV only; movie stays None.
    series_status: str | None = None
    # A film's release (row 813): its date and its status, as TMDB names them; a show keeps None.
    release_date: str | None = None
    release_status: str | None = None
    raw_status = raw.get("status")
    if is_tv:
        if isinstance(raw_status, str) and raw_status:
            series_status = raw_status
    else:
        if isinstance(date_str, str) and date_str:
            release_date = date_str
        if isinstance(raw_status, str) and raw_status:
            release_status = raw_status

    # Episode count: TV only; movie stays None.
    episode_count: int | None = None
    if is_tv:
        raw_episodes = raw.get("number_of_episodes")
        if isinstance(raw_episodes, int):
            episode_count = raw_episodes

    # The YouTube trailers of videos.results, in their order: the first is the medium's, the others follow it.
    videos_raw = raw.get("videos") or {}
    trailers = [
        TrailerRef(
            url=f"https://www.youtube.com/watch?v={video['key']}",
            name=_optional_text(video.get("name")),
            language=_optional_text(video.get("iso_639_1")),
        )
        for video in videos_raw.get("results") or []
        if isinstance(video, dict)
        and video.get("type") == "Trailer"
        and video.get("site") == "YouTube"
        and video.get("key")
    ]
    first = trailers[0] if trailers else None

    return MediaDetails(
        provider=provider,
        provider_id=str(raw["id"]),
        title=raw.get("name" if is_tv else "title", "") or "",
        original_title=raw.get("original_name" if is_tv else "original_title", "") or "",
        original_language=_original_language(raw.get("original_language")),
        year=year,
        overview=raw.get("overview", "") or "",
        overview_localized=bool(raw.get("overview")),
        genres=genres,
        runtime_minutes=runtime_minutes,
        # TMDB answers 0 for a title nobody voted on: unknown, never a score of 0.
        rating=raw.get("vote_average") or None,
        vote_count=_optional_int(raw.get("vote_count")) or None,
        images=images,
        external_ids=external_ids,
        seasons=seasons,
        genre_ids=genre_ids,
        origin_countries=origin_countries,
        production_countries=production_countries,
        production_country_names=country_names,
        primary_backdrop_url=primary_backdrop_url,
        directors=directors,
        series_status=series_status,
        episode_count=episode_count,
        trailer_url=first.url if first is not None else None,
        creators=creators,
        cast=parse_cast(raw),
        trailer_name=first.name if first is not None else None,
        trailer_language=first.language if first is not None else None,
        next_trailers=trailers[1:],
        release_date=release_date,
        release_status=release_status,
        director_refs=[] if is_tv else _people_refs(_directing(raw)),
        creator_refs=_people_refs(_created_by(raw)) if is_tv else [],
        studios=_refs(raw.get("production_companies"), logo=True),
        networks=_refs(raw.get("networks"), logo=True) if is_tv else [],
        collection=next(iter(_refs([raw.get("belongs_to_collection")])), None),
    )


def parse_recommendations(raw: dict[str, Any], provider: str, media_type: MediaType) -> list[Recommendation]:
    """Map a TMDB ``/{type}/{id}/recommendations`` page → Recommendation list.

    TMDB recommends titles of the seed's own type (a film's are films, a show's are shows), so every item
    takes ``media_type``. TMDB gives its own id alone: no IMDb nor TVDB id comes beside it, so
    ``external_ids`` stays empty. An item without an id is left out: the deck addresses a card by it.

    Args:
        raw: The response body (``results[]``, ``page``, ``total_pages``).
        provider: Provider name (always "tmdb").
        media_type: The seed's type, which the recommended titles share.

    Returns:
        The recommendations, in TMDB's order; empty when the page holds none.
    """
    is_tv = media_type == MediaType.TV
    results: list[Recommendation] = []
    for item in raw.get("results") or []:
        if not isinstance(item, dict) or item.get("id") is None:
            continue
        date_str = item.get("first_air_date" if is_tv else "release_date") or ""
        results.append(
            Recommendation(
                provider=provider,
                provider_id=str(item["id"]),
                title=item.get("name" if is_tv else "title") or "",
                year=_optional_int(date_str[:4]) if isinstance(date_str, str) and date_str else None,
                media_type=MediaType.TV if is_tv else MediaType.MOVIE,
                poster=_build_image_url(item.get("poster_path"), POSTER_SIZE) or None,
            )
        )
    return results


def parse_external_ids(raw: dict[str, Any]) -> dict[str, str]:
    """Map a TMDB ``external_ids`` object → the ids the library and the follows number titles by.

    Args:
        raw: The ``/tv/{id}/external_ids`` body, or the ``external_ids`` appended to a details body.

    Returns:
        ``"tvdb"`` → the TVDB id as text (TMDB serves an integer), ``"imdb"`` → the IMDb id (``tt…``), for those
        TMDB knows; an absent, null, zero or malformed id is left out.
    """
    ids: dict[str, str] = {}
    tvdb_id = raw.get("tvdb_id")
    if isinstance(tvdb_id, int) and not isinstance(tvdb_id, bool) and tvdb_id > 0:
        ids["tvdb"] = str(tvdb_id)
    imdb_id = raw.get("imdb_id")
    if isinstance(imdb_id, str) and imdb_id.startswith("tt"):
        ids["imdb"] = imdb_id
    return ids


def parse_title_card(raw: dict[str, Any], media_type: MediaType) -> TitleCard:
    """Map a TMDB details body → what a suggestion card shows (rows 941, 942).

    Args:
        raw: The ``/movie/{id}`` or ``/tv/{id}`` body, asked in the configured language (a show's with
            ``external_ids`` appended).
        media_type: The title's type: a film's title is ``title``, a show's ``name``.

    Returns:
        The card's title (empty when TMDB gives none), poster and, for a show, its ids.
    """
    is_tv = media_type == MediaType.TV
    title = raw.get("name" if is_tv else "title")
    appended = raw.get("external_ids")
    return TitleCard(
        title=title if isinstance(title, str) else "",
        poster=_build_image_url(raw.get("poster_path"), POSTER_SIZE) or None,
        external_ids=parse_external_ids(appended) if isinstance(appended, dict) else {},
    )


def parse_video(raw: dict[str, Any]) -> Video | None:
    """Map a single TMDB video object → Video.

    Args:
        raw: A single item from ``videos.results[]``.

    Returns:
        Populated Video, or ``None`` on a site whose key makes no address here.
    """
    site = raw.get("site", "").lower()
    if site not in ("youtube", "vimeo"):
        return None

    vtype = raw.get("type", "").lower()
    if vtype not in ("trailer", "teaser", "clip"):
        vtype = "other"

    return Video(
        id=str(raw.get("id", "")),
        site=site,
        key=raw.get("key", ""),
        type=vtype,
        official=bool(raw.get("official", False)),
        size=raw.get("size"),
        iso_639_1=raw.get("iso_639_1", "") or "",
        name=_optional_text(raw.get("name")) or "",
    )


# TMDB answers a season with no title in the asked language with a numbered placeholder
# (« Épisode 5 » in fr-FR, « Episode 5 » in en-US): a title in no one's language.
_PLACEHOLDER_EPISODE_TITLE = re.compile(
    r"(?:é|e)pisode\s+0*(\d+)",  # french-ok: TMDB's French placeholder
    re.IGNORECASE,
)


def is_placeholder_episode_title(title: str, episode_number: int) -> bool:
    """Whether *title* is TMDB's numbered placeholder for *episode_number*, or empty.

    Args:
        title: The episode name TMDB answered.
        episode_number: The episode's number in its season.

    Returns:
        ``True`` for an empty title or « Episode N » / « Épisode N » naming this episode.
    """
    match = _PLACEHOLDER_EPISODE_TITLE.fullmatch(title.strip())
    return not title.strip() or (match is not None and int(match.group(1)) == episode_number)


def parse_episode(raw: dict[str, Any]) -> EpisodeInfo:
    """Map a single TMDB episode object → EpisodeInfo.

    Populates :attr:`EpisodeInfo.external_ids` with the canonical TMDB
    episode ID (``raw["id"]``) plus any IDs the optional
    ``external_ids`` sub-object exposes (typically ``imdb_id``,
    ``tvdb_id``) when the caller fetched a per-episode endpoint with
    ``append_to_response=external_ids``. Season-level fetches do not
    return the cross-references — the external-ids flow (``scraper._xref``)
    fills them in later.

    Args:
        raw: A single item from ``episodes[]`` in a season response.

    Returns:
        Populated EpisodeInfo.
    """
    external_ids: dict[str, str] = {}
    tmdb_episode_id = raw.get("id")
    if tmdb_episode_id:
        external_ids["tmdb"] = str(tmdb_episode_id)
    ext = raw.get("external_ids")
    if isinstance(ext, dict):
        for key in ("imdb_id", "tvdb_id"):
            value = ext.get(key)
            if not value:
                continue
            short = key.split("_id", maxsplit=1)[0]
            external_ids.setdefault(short, str(value))
    title = raw.get("name", "") or ""
    return EpisodeInfo(
        episode_number=raw["episode_number"],
        title=title,
        overview=raw.get("overview", "") or "",
        air_date=raw.get("air_date", "") or "",
        runtime_minutes=raw.get("runtime") or None,
        season_number=int(raw.get("season_number") or 0),
        still_url=_build_image_url(raw.get("still_path"), "w300"),
        external_ids=external_ids,
        title_fallback=is_placeholder_episode_title(title, raw["episode_number"]),
    )


def parse_keywords(raw_keywords: dict[str, Any], media_type: MediaType) -> list[str]:
    """Extract keyword name strings from a TMDB keywords response.

    Branches on envelope:
    - movie → ``raw_keywords["keywords"]``
    - tv    → ``raw_keywords["results"]`` (TMDB API inconsistency: the two
      endpoints return the same shape under different top-level keys).

    Args:
        raw_keywords: Response from /movie/{id}/keywords or /tv/{id}/keywords.
        media_type: "movie" or "tv".

    Returns:
        List of keyword name strings.
    """
    if media_type == "tv":
        items = raw_keywords.get("results", []) or []
    else:
        items = raw_keywords.get("keywords", []) or []
    return [kw["name"] for kw in items if kw.get("name")]


def parse_season_details(raw: dict[str, Any], provider: str) -> SeasonDetails:
    """Map TMDB season response → SeasonDetails.

    Args:
        raw: Response from /tv/{id}/season/{n}.
        provider: Provider name ("tmdb").

    Returns:
        Populated SeasonDetails with episodes parsed.
    """
    episodes = [parse_episode(ep) for ep in raw.get("episodes", []) or []]
    return SeasonDetails(
        provider=provider,
        tv_id=str(raw.get("_tv_id", raw.get("id", ""))),
        season_number=raw["season_number"],
        episodes=episodes,
    )
