"""Tests for TVDB response parsers — driven by Phase 6 golden samples."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from personalscraper.api._contracts import ApiError
from personalscraper.api.metadata._base import (
    EpisodeInfo,
    SearchResult,
    SeasonDetails,
)
from personalscraper.api.metadata._tvdb_parsers import (
    map_language,
    parse_artwork,
    parse_artworks,
    parse_episode,
    parse_media_details,
    parse_search_result,
    parse_season_details,
    parse_video,
    unwrap,
)

SAMPLES = Path("docs/reference/_samples/tvdb")


def _load(name: str) -> Any:
    """Load a golden sample JSON file from the samples directory."""
    return json.loads((SAMPLES / name).read_text(encoding="utf-8"))


class TestUnwrap:
    """TVDB envelope unwrapping."""

    def test_unwrap_success(self) -> None:
        """Strips status/data envelope on success."""
        data = _load("login.json")
        result = unwrap(data)
        assert "token" in result

    def test_unwrap_search_data_is_list(self) -> None:
        """Search results unwrap to a list."""
        data = _load("search_series.json")
        result = unwrap(data)
        assert isinstance(result, list)
        assert len(result) > 0

    def test_unwrap_failure_raises_api_error(self) -> None:
        """Failure status raises ApiError."""
        with pytest.raises(ApiError):
            unwrap({"status": "failure", "message": "InvalidAPIKey: apikey invalid"})


class TestMapLanguage:
    """Language code mapping."""

    def test_fr_to_fra(self) -> None:
        """2-char fr → 3-char fra."""
        assert map_language("fr") == "fra"

    def test_en_to_eng(self) -> None:
        """2-char en → 3-char eng."""
        assert map_language("en") == "eng"

    def test_unknown_fallback(self) -> None:
        """Unknown code falls back to eng."""
        assert map_language("xx") == "eng"

    def test_locale_fr_fr_maps_to_fra(self) -> None:
        """Regression: fr-FR must map to fra, not eng."""
        assert map_language("fr-FR") == "fra"

    def test_locale_underscore_fr_fr_maps_to_fra(self) -> None:
        """fr_FR (underscore variant) → fra."""
        assert map_language("fr_FR") == "fra"

    def test_locale_mixed_case_fr_fr_maps_to_fra(self) -> None:
        """FR-fr (mixed case) → fra."""
        assert map_language("FR-fr") == "fra"

    def test_locale_pt_br_maps_to_por(self) -> None:
        """pt-BR → por."""
        assert map_language("pt-BR") == "por"

    def test_3char_passthrough(self) -> None:
        """3-char codes pass through unchanged."""
        assert map_language("fra") == "fra"

    def test_unknown_locale_falls_back_to_eng(self) -> None:
        """Unknown locale (xx-YY) still falls back to eng."""
        assert map_language("xx-YY") == "eng"


class TestParseSearchResult:
    """Search result parsing from golden samples."""

    def test_series_search(self) -> None:
        """TVDB series search → SearchResult."""
        data = _load("search_series.json")
        items = unwrap(data)
        assert isinstance(items, list)
        r = parse_search_result(items[0], "tvdb")
        assert isinstance(r, SearchResult)
        assert r.provider == "tvdb"
        assert r.provider_id == "81189"
        assert r.title == "Breaking Bad"
        assert r.media_type == "tv"
        assert r.year == 2008
        assert r.poster_url.startswith("https://artworks.thetvdb.com/")

    def test_the_grey_image_served_for_want_of_a_poster_is_no_poster(self) -> None:
        """A show without a poster says none: the screens draw their own, never TVDB's grey image."""
        raw = next(one for one in unwrap(_load("search_series.json")) if "/missing/" in one.get("image_url", ""))

        assert parse_search_result(raw, "tvdb").poster_url == ""

    def test_movie_search(self) -> None:
        """TVDB movie search → SearchResult."""
        data = _load("search_movie.json")
        items = unwrap(data)
        assert isinstance(items, list)
        r = parse_search_result(items[0], "tvdb")
        assert r.media_type == "movie"

    def test_movie_overview_in_requested_language(self) -> None:
        """A movie item carrying ``overviews[fra]`` takes it over the default overview."""
        item = unwrap(_load("search_movie.json"))[0]  # Fight Club
        assert item["name"] == "Fight Club"
        r = parse_search_result(item, "tvdb", language="fra")
        assert r.overview == item["overviews"]["fra"]
        assert r.overview != item["overview"]

    def test_series_overview_in_requested_language(self) -> None:
        """A series item carrying ``overviews[fra]`` takes it over the default overview."""
        item = unwrap(_load("search_series.json"))[0]  # Breaking Bad
        assert item["name"] == "Breaking Bad"
        r = parse_search_result(item, "tvdb", language="fra")
        assert r.overview == item["overviews"]["fra"]
        assert r.overview != item["overview"]

    def test_overview_falls_back_when_language_entry_absent(self) -> None:
        """No ``fra`` key in ``overviews`` → the default overview, as before the fix."""
        item = unwrap(_load("search_movie.json"))[1]  # Female Fight Club: eng only
        assert "fra" not in item["overviews"]
        r = parse_search_result(item, "tvdb", language="fra")
        assert r.overview == item["overview"] != ""

    def test_overview_without_language_is_the_default(self) -> None:
        """``language`` omitted keeps the raw default overview (no behaviour change for callers)."""
        item = unwrap(_load("search_movie.json"))[0]
        r = parse_search_result(item, "tvdb")
        assert r.overview == item["overview"]

    def test_display_title_is_the_language_translation(self) -> None:
        """A movie item with a ``translations[fra]`` differing from ``name`` shows it as ``display_title``."""
        item = next(i for i in unwrap(_load("search_movie.json")) if i["tvdb_id"] == "4704")  # Judgment Night
        r = parse_search_result(item, "tvdb", language="fra")
        assert r.display_title == item["translations"]["fra"]
        assert r.display_title != item["name"]

    def test_series_display_title_is_the_language_translation(self) -> None:
        """A series item takes its ``translations[fra]`` as ``display_title`` too."""
        item = next(i for i in unwrap(_load("search_series.json")) if i["tvdb_id"] == "469095")
        r = parse_search_result(item, "tvdb", language="fra")
        assert r.display_title == item["translations"]["fra"]
        assert r.display_title != item["name"]

    def test_display_title_leaves_every_matching_name_untouched(self) -> None:
        """Only ``display_title`` differs: title, original_title and aliases still feed the matching."""
        for item in unwrap(_load("search_movie.json")) + unwrap(_load("search_series.json")):
            plain = parse_search_result(item, "tvdb")
            shown = parse_search_result(item, "tvdb", language="fra")
            assert plain.display_title == ""
            assert replace(shown, display_title="") == replace(plain, overview=shown.overview)
            assert shown.title == item["name"]

    def test_display_title_is_english_when_the_language_has_no_translation(self) -> None:
        """No ``fra`` translation: the English one; neither, and the caller shows ``title``."""
        item = {
            "id": "1",
            "name": "カウボーイビバップ",
            "translations": {"eng": "Cowboy Bebop", "jpn": "カウボーイビバップ"},
        }
        assert parse_search_result(item, "tvdb", language="fra").display_title == "Cowboy Bebop"
        original = {**item, "translations": {"jpn": "カウボーイビバップ"}}
        assert parse_search_result(original, "tvdb", language="fra").display_title == ""

    def test_display_title_language_is_the_one_asked(self) -> None:
        """The language is the argument's: ``hun`` picks the Hungarian translation, not a fixed ``fra``."""
        item = unwrap(_load("search_movie.json"))[1]
        r = parse_search_result(item, "tvdb", language="hun")
        assert r.display_title == item["translations"]["hun"]

    def test_overview_language_is_the_one_asked(self) -> None:
        """The language is the argument's, not a fixed one: ``spa`` picks the Spanish entry."""
        item = unwrap(_load("search_movie.json"))[4]  # Superhero Fight Club 2.0: eng + spa
        r = parse_search_result(item, "tvdb", language="spa")
        assert r.overview == item["overviews"]["spa"]
        assert r.overview != item["overview"]

    def test_empty_search(self) -> None:
        """Empty search returns empty list."""
        data = _load("search_empty.json")
        items = unwrap(data)
        assert items == []

    def test_search_exposes_external_ids(self) -> None:
        """TVDB search items carry remote_ids — the free cross-provider key.

        The interactive TV search merges TVDB with TMDB, and this mapping is what
        makes the merge cost zero extra API calls: the TVDB item already names its
        TMDB counterpart.
        """
        data = _load("search_series.json")
        r = parse_search_result(unwrap(data)[0], "tvdb")
        assert isinstance(r.external_ids, dict)

    def test_external_ids_maps_tmdb_and_imdb(self) -> None:
        """The TheMovieDB.com / IMDB sources are normalised to short keys."""
        raw = {
            "tvdb_id": "422598",
            "name": "Monarch: Legacy of Monsters",
            "type": "series",
            "year": "2023",
            "remote_ids": [
                {"id": "tt17220216", "sourceName": "IMDB", "type": 2},
                {"id": "202411", "sourceName": "TheMovieDB.com", "type": 12},
                {"id": "60090", "sourceName": "TV Maze", "type": 19},
            ],
        }
        r = parse_search_result(raw, "tvdb")
        assert r.external_ids["tmdb"] == "202411"
        assert r.external_ids["imdb"] == "tt17220216"

    def test_missing_remote_ids_is_empty_mapping(self) -> None:
        """10 of 50 live results carry no remote_ids — that must not raise."""
        r = parse_search_result({"tvdb_id": "1", "name": "X", "type": "series"}, "tvdb")
        assert r.external_ids == {}

    def test_search_has_no_popularity_signal(self) -> None:
        """TVDB /search carries no popularity — the absence must be explicit.

        Verified against the live payload: a TVDB search item has no
        ``popularity``/``score`` key at all. ``None`` is the honest value; a
        0.0 default would make every TVDB result look measured-and-unpopular
        and would silently sink them all under any TMDB candidate.
        """
        data = _load("search_series.json")
        r = parse_search_result(unwrap(data)[0], "tvdb")
        assert r.popularity is None
        assert r.vote_count is None


class TestParseArtwork:
    """Artwork type mapping."""

    def test_poster_type(self) -> None:
        """Type ID 2 (Poster) → ArtworkItem(type='poster')."""
        item = parse_artwork({"type": 2, "image": "https://example.com/poster.jpg"})
        assert item is not None
        assert item.type == "poster"

    def test_backdrop_type(self) -> None:
        """Type ID 3 (Background) → ArtworkItem(type='backdrop')."""
        item = parse_artwork({"type": 3, "image": "https://example.com/bg.jpg"})
        assert item is not None
        assert item.type == "backdrop"

    def test_clearlogo_type(self) -> None:
        """Type ID 23 (ClearLogo) → ArtworkItem(type='landscape')."""
        item = parse_artwork({"type": 23, "image": "https://example.com/logo.png"})
        assert item is not None
        assert item.type == "landscape"

    def test_season_poster(self) -> None:
        """Poster with season → season_poster."""
        item = parse_artwork({"type": 2, "image": "https://example.com/s1.jpg"}, season=1)
        assert item is not None
        assert item.type == "season_poster"
        assert item.season == 1

    def test_banner_ignored(self) -> None:
        """Type ID 1 (Banner) → None (skip)."""
        assert parse_artwork({"type": 1, "image": "https://example.com/banner.jpg"}) is None

    def test_parse_artworks_filters(self) -> None:
        """parse_artworks skips irrelevant types."""
        raws = [
            {"type": 2, "image": "https://example.com/p.jpg"},
            {"type": 1, "image": "https://example.com/b.jpg"},  # Banner → skip
            {"type": 3, "image": "https://example.com/bg.jpg"},
        ]
        result = parse_artworks(raws)
        assert len(result) == 2


class TestParseMediaDetails:
    """MediaDetails from golden samples."""

    def test_series_extended(self) -> None:
        """Breaking Bad extended → MediaDetails."""
        data = _load("series_extended.json")
        raw = unwrap(data)
        assert isinstance(raw, dict)
        md = parse_media_details(raw, "tvdb")
        assert md.provider == "tvdb"
        assert md.title == "Breaking Bad"
        assert md.year == 2008
        assert md.runtime_minutes == 48
        assert md.rating is None  # score is popularity rank
        assert "imdb" in md.external_ids
        assert md.external_ids["imdb"] == "tt0903747"

    def test_movie_extended(self) -> None:
        """Movie extended → MediaDetails with first_release object."""
        data = _load("movie_extended.json")
        raw = unwrap(data)
        assert isinstance(raw, dict)
        md = parse_media_details(raw, "tvdb")
        assert md.provider == "tvdb"
        assert md.runtime_minutes == 100
        assert md.rating is None

    def test_series_extended_phase27_fields(self) -> None:
        """Phase 27: seasons + genre_ids + origin_countries + primary_backdrop_url."""
        data = _load("series_extended.json")
        raw = unwrap(data)
        assert isinstance(raw, dict)
        md = parse_media_details(raw, "tvdb")
        # Genres come as {id, name} dicts on TVDB; both lists are filled.
        if raw.get("genres"):
            assert len(md.genre_ids) <= len(md.genres)  # only int IDs make it
            assert all(isinstance(gid, int) for gid in md.genre_ids)
        # Seasons summary (lightweight per-season catalog)
        if raw.get("seasons"):
            assert all(s.season_number >= 0 for s in md.seasons)
            assert all(isinstance(s.episode_count, int) for s in md.seasons)
        # primary_backdrop_url is the first backdrop ArtworkItem.url, when any
        backdrops = [a for a in md.images if a.type == "backdrop"]
        if backdrops:
            assert md.primary_backdrop_url == backdrops[0].url
        # origin_countries normalised to 2-char ISO codes when known
        if raw.get("originalCountry") or raw.get("country"):
            assert all(len(c) == 2 for c in md.origin_countries)

    def test_seasons_deduped_by_order_type(self) -> None:
        """B.1 regression: one SeasonInfo per season NUMBER, official order only.

        The golden ``series_extended.json`` carries 13 ``seasons[*]`` entries
        for 6 real seasons (one record per number × order type: official, dvd,
        …). The old parser kept them all, so the detection fetched every
        season twice and the §5 completeness matrix showed every episode
        « en double voire triple » (operator report, session 3).
        """
        data = _load("series_extended.json")
        raw = unwrap(data)
        assert isinstance(raw, dict)
        raw_entries = [s for s in raw.get("seasons", []) if isinstance(s, dict)]
        distinct_numbers = {s["number"] for s in raw_entries if isinstance(s.get("number"), int)}
        # The sample genuinely duplicates numbers across order types — the
        # precondition that made the bug visible.
        assert len(raw_entries) > len(distinct_numbers)

        md = parse_media_details(raw, "tvdb")
        numbers = [s.season_number for s in md.seasons]
        assert len(numbers) == len(set(numbers)), f"duplicated season numbers: {numbers}"
        assert set(numbers) == distinct_numbers

    def test_seasons_without_type_field_still_deduped(self) -> None:
        """A response with no order-type info dedupes by number (first wins).

        NOTE: ``episodeCount`` on a season object is NOT what the live TVDB
        API returns — the real payload omits that key (live dump confirmed
        keys: companies, id, image, imageType, lastUpdated, nameTranslations,
        number, overviewTranslations, seriesId, type). This fixture is an
        older/invented shape. The real-world path uses the counts derived
        from the root ``episodes`` array (see the golden fixture captured
        with ``meta=episodes`` at SAMPLES/series_extended.json).
        """
        raw = {
            "id": 1,
            "name": "X",
            "seasons": [
                {"number": 1, "episodeCount": 10},
                {"number": 1, "episodeCount": 12},
                {"number": 2, "episodeCount": 8},
            ],
        }
        md = parse_media_details(raw, "tvdb")
        assert [(s.season_number, s.episode_count) for s in md.seasons] == [(1, 10), (2, 8)]


class TestParseSearchResultPhase27Tvdb:
    """Phase 27: TVDB search result original_title from translations."""

    def test_translations_eng_becomes_original_title(self) -> None:
        """When ``translations`` contains an English entry, surface it as original."""
        result = parse_search_result(
            {
                "tvdb_id": "123",
                "name": "Le Mystère",
                "type": "series",
                "translations": [{"language": "fra", "name": "Le Mystère"}, {"language": "eng", "name": "The Mystery"}],
            },
            "tvdb",
        )
        assert result.original_title == "The Mystery"

    def test_no_eng_translation_empty_original(self) -> None:
        """Absent English translation → empty original_title (not None)."""
        result = parse_search_result(
            {
                "tvdb_id": "1",
                "name": "Show",
                "type": "series",
                "translations": [{"language": "fra", "name": "Émission"}],
            },
            "tvdb",
        )
        assert result.original_title == ""


class TestParseArtworkPhase27Tvdb:
    """Phase 27: TVDB ArtworkItem.vote_average from ``score`` field."""

    def test_score_propagates_to_vote_average(self) -> None:
        """TVDB's ``score`` ends up in vote_average (same selector contract)."""
        item = parse_artwork({"type": 2, "image": "http://example.com/p.jpg", "score": 12.5})
        assert item is not None
        assert item.vote_average == 12.5

    def test_score_invalid_falls_back_to_zero(self) -> None:
        """Non-numeric ``score`` does not crash; vote_average defaults to 0.0."""
        item = parse_artwork({"type": 2, "image": "http://x", "score": "n/a"})
        assert item is not None
        assert item.vote_average == 0.0


class TestParseEpisodePhase27Tvdb:
    """Phase 27: TVDB EpisodeInfo.season_number + still_url."""

    def test_episode_carries_season_number(self) -> None:
        """``seasonNumber`` from TVDB raw response is preserved."""
        ep = parse_episode({"number": 5, "seasonNumber": 3, "name": "T"})
        assert ep.season_number == 3

    def test_episode_still_url_from_image(self) -> None:
        """TVDB ``image`` field becomes ``still_url`` (already absolute URL)."""
        ep = parse_episode({"number": 1, "image": "https://artworks.thetvdb.com/x.jpg", "name": "T"})
        assert ep.still_url == "https://artworks.thetvdb.com/x.jpg"


class TestParseEpisode:
    """Episode parsing."""

    def test_episode_from_golden(self) -> None:
        """First Breaking Bad episode."""
        data = _load("episodes_default.json")
        raw = unwrap(data)
        assert isinstance(raw, dict)
        ep = parse_episode(raw["episodes"][0])
        assert isinstance(ep, EpisodeInfo)
        assert ep.episode_number == 1
        assert ep.title == "Pilot"
        assert ep.runtime_minutes == 58
        assert ep.air_date == "2008-01-20"

    def test_episode_null_runtime(self) -> None:
        """Null runtime → None."""
        ep = parse_episode({"number": 1, "runtime": None, "name": "", "aired": ""})
        assert ep.runtime_minutes is None


class TestParseSeasonDetails:
    """SeasonDetails from golden samples."""

    def test_season_details(self) -> None:
        """Breaking Bad S1 → SeasonDetails."""
        data = _load("episodes_default.json")
        raw = unwrap(data)
        assert isinstance(raw, dict)
        sd = parse_season_details(raw, "tvdb", "81189", 1)
        assert isinstance(sd, SeasonDetails)
        assert sd.provider == "tvdb"
        assert sd.tv_id == "81189"
        assert sd.season_number == 1
        assert len(sd.episodes) == 7
        assert sd.episodes[0].episode_number == 1


class TestParseVideo:
    """Video/trailer parsing."""

    def test_extract_youtube_key(self) -> None:
        """Extracts YouTube key from URL."""
        v = parse_video({"id": 1, "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ"})
        assert v is not None
        assert v.key == "dQw4w9WgXcQ"

    def test_empty_url_returns_none(self) -> None:
        """No URL → None."""
        assert parse_video({"id": 1, "url": ""}) is None


class TestParseSearchResultDictTranslationsAndAliases:
    """DEV #2: live dict-shaped translations + aliases[] surface alternate titles."""

    def test_dict_translations_eng_becomes_original(self) -> None:
        """Dict-shaped translations (the live API shape) surface eng as original."""
        result = parse_search_result(
            {
                "tvdb_id": "420001",
                "name": "Achtsam Morden",
                "type": "series",
                "year": "2024",
                "translations": {"deu": "Achtsam Morden", "eng": "Murder Mindfully"},
            },
            "tvdb",
        )
        assert result.original_title == "Murder Mindfully"
        assert "Murder Mindfully" in result.aliases

    def test_aliases_array_surfaced(self) -> None:
        """The flat ``aliases[]`` list is carried into SearchResult.aliases."""
        result = parse_search_result(
            {
                "tvdb_id": "1",
                "name": "Breaking Bad",
                "type": "series",
                "aliases": ["Ruptura Total", "Breaking Bad: Original Minisodes"],
            },
            "tvdb",
        )
        assert "Ruptura Total" in result.aliases

    def test_primary_title_excluded_from_aliases(self) -> None:
        """The primary ``name`` is never duplicated into aliases."""
        result = parse_search_result(
            {
                "tvdb_id": "1",
                "name": "Breaking Bad",
                "type": "series",
                "translations": {"eng": "Breaking Bad", "fra": "Breaking Bad"},
                "aliases": ["Breaking Bad"],
            },
            "tvdb",
        )
        assert "Breaking Bad" not in result.aliases
