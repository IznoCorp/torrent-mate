"""Unit tests for TrailersCache — TMDB video and YouTube search result caching."""

import json
import threading
from pathlib import Path

import pytest

from personalscraper.api.metadata._base import Video
from personalscraper.trailers.discovery.trailers_cache import TrailersCache, _yt_key
from personalscraper.trailers.discovery.upload_judge import Upload


@pytest.fixture()
def cache(tmp_path: Path) -> TrailersCache:
    """A fresh TrailersCache backed by a temp directory."""
    return TrailersCache(tmp_path / "trailers_cache.json")


_VIDEO = Video(
    id="abc",
    site="YouTube",
    key="XYZ123",
    type="Trailer",
    official=True,
    size=1080,
    iso_639_1="en",
)


class TestTmdbVideosCache:
    """Tests for TMDB video list caching behaviour."""

    def test_miss_returns_none(self, cache: TrailersCache) -> None:
        """get_tmdb_videos() returns None when the key is absent."""
        assert cache.get_tmdb_videos(550, "movie", "en-US") is None

    def test_set_then_get_returns_list(self, cache: TrailersCache) -> None:
        """get_tmdb_videos() returns the stored list after set_tmdb_videos()."""
        cache.set_tmdb_videos(550, "movie", "en-US", [_VIDEO])
        result = cache.get_tmdb_videos(550, "movie", "en-US")
        assert result is not None
        assert len(result) == 1
        assert result[0].key == "XYZ123"

    def test_different_languages_are_independent(self, cache: TrailersCache) -> None:
        """Entries for different languages do not collide."""
        cache.set_tmdb_videos(550, "movie", "en-US", [_VIDEO])
        assert cache.get_tmdb_videos(550, "movie", "fr-FR") is None

    def test_different_media_types_are_independent(self, cache: TrailersCache) -> None:
        """Entries for 'movie' and 'tv' do not collide."""
        cache.set_tmdb_videos(550, "movie", "en-US", [_VIDEO])
        assert cache.get_tmdb_videos(550, "tv", "en-US") is None


_UPLOADS = [Upload(id="AAA", title="Fight Club - Trailer", duration_s=120.0), Upload("BBB", "Other", None)]


class TestYoutubeSearchCache:
    """What a search answered is kept a week."""

    def test_miss_returns_none(self, cache: TrailersCache) -> None:
        """A search never asked is a miss."""
        assert cache.get_search("Fight Club", 1999) is None

    def test_the_uploads_come_back(self, cache: TrailersCache) -> None:
        """The uploads are read back whole, an unknown length included."""
        cache.set_search("Fight Club", 1999, _UPLOADS)
        assert cache.get_search("Fight Club", 1999) == _UPLOADS

    def test_an_empty_answer_is_not_a_miss(self, cache: TrailersCache) -> None:
        """A search that found nothing is not asked again."""
        cache.set_search("Obscure Movie", 2020, [])
        assert cache.get_search("Obscure Movie", 2020) == []

    def test_an_expired_entry_is_a_miss(self, tmp_path: Path) -> None:
        """An entry older than a week is asked again."""
        path = tmp_path / "trailers_cache.json"
        entry = {"value": [], "cached_at": "2020-01-01T00:00:00+00:00", "ttl_seconds": 7 * 24 * 3600}
        path.write_text(json.dumps({_yt_key("Stale Movie", 2010): entry}), encoding="utf-8")
        assert TrailersCache(path).get_search("Stale Movie", 2010) is None

    def test_an_unreadable_entry_is_a_miss(self, tmp_path: Path) -> None:
        """An entry of another shape is asked again, never raised."""
        path = tmp_path / "trailers_cache.json"
        entry = {"value": [{"odd": 1}], "cached_at": "2126-01-01T00:00:00+00:00", "ttl_seconds": 7 * 24 * 3600}
        path.write_text(json.dumps({_yt_key("Odd", 2010): entry}), encoding="utf-8")
        assert TrailersCache(path).get_search("Odd", 2010) is None

    def test_concurrent_writes_are_all_kept(self, tmp_path: Path) -> None:
        """Two writers of the same file lose nothing of each other."""
        path = tmp_path / "concurrent.json"
        writers = [
            threading.Thread(target=TrailersCache(path).set_search, args=(title, 2000, _UPLOADS)) for title in "AB"
        ]
        for writer in writers:
            writer.start()
        for writer in writers:
            writer.join()
        assert [TrailersCache(path).get_search(title, 2000) for title in "AB"] == [_UPLOADS, _UPLOADS]


class TestOriginalCache:
    """The original language and title of a medium."""

    def test_unknown_is_kept_apart_from_a_miss(self, cache: TrailersCache) -> None:
        """TMDB naming neither is an answer; nothing asked is a miss."""
        assert cache.get_original(550, "movie") is None
        cache.set_original(550, "movie", None, None)
        assert cache.get_original(550, "movie") == (None, None)
        cache.set_original(551, "movie", "ko", "Title")
        assert cache.get_original(551, "movie") == ("ko", "Title")
