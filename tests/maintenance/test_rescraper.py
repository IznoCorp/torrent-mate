"""Tests for personalscraper.maintenance.rescraper — targeted API repairs."""

import errno
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, create_autospec, patch

import pytest

from personalscraper.api.metadata._base import EpisodeInfo, MediaDetails
from personalscraper.api.metadata.registry import ProviderRegistry
from personalscraper.api.metadata.tmdb import TMDBClient
from personalscraper.api.metadata.tvdb import TVDBClient
from personalscraper.conf.models.categories import CategoryConfig
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.disks import DiskConfig
from personalscraper.conf.models.paths import PathConfig
from personalscraper.conf.models.scraper import ScraperConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.core.unread import Unread, UnreadReason
from personalscraper.reports.reasons import StepReason, StepReasonCode
from tests._images import jpeg
from tests.fixtures.config import CANONICAL_STAGING_DIRS


def _mock_registry(tmdb=None, tvdb=None):
    """Build a MagicMock ProviderRegistry that returns the given clients from get()."""
    registry = MagicMock(spec=ProviderRegistry)
    clients = {}
    if tmdb is not None:
        clients["tmdb"] = tmdb
    if tvdb is not None:
        clients["tvdb"] = tvdb
    registry.get.side_effect = lambda name: clients[name]
    return registry


class TestDetectNeeds:
    """Tests for _detect_needs — what needs repair per item."""

    def test_missing_nfo_needs_nfo(self, tmp_path: Path) -> None:
        """Item without NFO should need NFO regeneration."""
        from personalscraper.maintenance.rescraper import _detect_needs

        movie = tmp_path / "Movie (2024)"
        movie.mkdir()
        (movie / "Movie.mkv").write_bytes(b"\x00" * 1000)

        needs_nfo, needs_artwork, needs_episodes = _detect_needs(movie, "movie", None)
        assert needs_nfo is True

    def test_missing_poster_needs_artwork(self, tmp_path: Path) -> None:
        """Item with valid NFO but no poster should need artwork."""
        from personalscraper.maintenance.rescraper import _detect_needs

        movie = tmp_path / "Movie (2024)"
        movie.mkdir()
        (movie / "Movie.mkv").write_bytes(b"\x00" * 1000)
        (movie / "Movie.nfo").write_text('<movie><uniqueid type="tmdb">1</uniqueid></movie>')

        needs_nfo, needs_artwork, needs_episodes = _detect_needs(movie, "movie", None)
        assert needs_nfo is False
        assert needs_artwork is True

    def test_complete_movie_needs_nothing(self, tmp_path: Path) -> None:
        """Complete movie should need nothing."""
        from personalscraper.maintenance.rescraper import _detect_needs

        movie = tmp_path / "Movie (2024)"
        movie.mkdir()
        (movie / "Movie.mkv").write_bytes(b"\x00" * 1000)
        (movie / "Movie.nfo").write_text('<movie><uniqueid type="tmdb">1</uniqueid></movie>')
        (movie / "Movie-poster.jpg").write_bytes(jpeg())
        (movie / "Movie-fanart.jpg").write_bytes(jpeg())

        needs_nfo, needs_artwork, needs_episodes = _detect_needs(movie, "movie", None)
        assert needs_nfo is False
        assert needs_artwork is False

    def test_only_filter_restricts(self, tmp_path: Path) -> None:
        """--only artwork should only flag artwork needs."""
        from personalscraper.maintenance.rescraper import _detect_needs

        movie = tmp_path / "Movie (2024)"
        movie.mkdir()
        (movie / "Movie.mkv").write_bytes(b"\x00" * 1000)
        # No NFO, no poster — but only=artwork

        needs_nfo, needs_artwork, needs_episodes = _detect_needs(movie, "movie", "artwork")
        assert needs_nfo is False  # Filtered out
        assert needs_artwork is True


class TestResolveId:
    """Tests for _resolve_tmdb_id — ID extraction and matching."""

    def test_id_from_valid_nfo(self, tmp_path: Path) -> None:
        """Should extract TMDB ID from valid NFO without API calls."""
        from personalscraper.maintenance.rescraper import _resolve_tmdb_id

        movie = tmp_path / "Movie (2024)"
        movie.mkdir()
        (movie / "Movie.nfo").write_text('<movie><uniqueid type="tmdb">12345</uniqueid></movie>')

        tmdb_id, id_source, confidence, _source = _resolve_tmdb_id(
            movie,
            "movie",
            "Movie",
            2024,
            registry=_mock_registry(tmdb=MagicMock(), tvdb=MagicMock()),
            interactive=False,
        )

        assert tmdb_id == "12345"
        assert id_source == "nfo"
        assert confidence is None

    def test_rematch_when_no_nfo(self, tmp_path: Path) -> None:
        """Should re-match via API when no NFO exists."""
        from personalscraper.maintenance.rescraper import _resolve_tmdb_id
        from personalscraper.scraper.confidence import MatchResult

        movie = tmp_path / "Movie (2024)"
        movie.mkdir()

        mock_match = MatchResult(api_id=999, api_title="Movie", api_year=2024, confidence=0.95, source="tmdb")

        with patch("personalscraper.maintenance.rescraper.match_movie", return_value=mock_match):
            tmdb_id, id_source, confidence, _source = _resolve_tmdb_id(
                movie,
                "movie",
                "Movie",
                2024,
                registry=_mock_registry(tmdb=MagicMock(), tvdb=MagicMock()),
                interactive=False,
            )

        assert tmdb_id == "999"
        assert id_source == "api_match"
        assert confidence == 0.95

    def test_low_confidence_skipped(self, tmp_path: Path) -> None:
        """Low confidence match without --interactive should return None."""
        from personalscraper.maintenance.rescraper import _resolve_tmdb_id
        from personalscraper.scraper.confidence import MatchResult

        movie = tmp_path / "Movie (2024)"
        movie.mkdir()

        mock_match = MatchResult(api_id=999, api_title="Movie?", api_year=2024, confidence=0.4, source="tmdb")

        with patch("personalscraper.maintenance.rescraper.match_movie", return_value=mock_match):
            tmdb_id, id_source, confidence, _source = _resolve_tmdb_id(
                movie,
                "movie",
                "Movie",
                2024,
                registry=_mock_registry(tmdb=MagicMock(), tvdb=MagicMock()),
                interactive=False,
            )

        assert tmdb_id is None

    def test_no_match_returns_none(self, tmp_path: Path) -> None:
        """No API match should return None."""
        from personalscraper.maintenance.rescraper import _resolve_tmdb_id

        movie = tmp_path / "Movie (2024)"
        movie.mkdir()

        with patch("personalscraper.maintenance.rescraper.match_movie", return_value=None):
            tmdb_id, id_source, confidence, _source = _resolve_tmdb_id(
                movie,
                "movie",
                "Movie",
                2024,
                registry=_mock_registry(tmdb=MagicMock(), tvdb=MagicMock()),
                interactive=False,
            )

        assert tmdb_id is None
        assert confidence is None


class TestRescrapeItem:
    """Tests for _rescrape_item — single item orchestrator."""

    def test_already_ok_returns_none(self, tmp_path: Path) -> None:
        """Item needing nothing should return None."""
        from personalscraper.maintenance.rescraper import _rescrape_item
        from personalscraper.naming_patterns import NamingPatterns

        movie = tmp_path / "Movie (2024)"
        movie.mkdir()
        (movie / "Movie.mkv").write_bytes(b"\x00" * 1000)
        (movie / "Movie.nfo").write_text('<movie><uniqueid type="tmdb">1</uniqueid></movie>')
        (movie / "Movie-poster.jpg").write_bytes(jpeg())
        (movie / "Movie-fanart.jpg").write_bytes(jpeg())

        result = _rescrape_item(
            media_dir=movie,
            media_type="movie",
            disk="Disk1",
            category="films",
            title="Movie",
            year=2024,
            registry=_mock_registry(tmdb=MagicMock(), tvdb=MagicMock()),
            nfo_gen=MagicMock(),
            artwork_dl=MagicMock(),
            patterns=NamingPatterns(),
            only=None,
            interactive=False,
            dry_run=True,
        )

        assert result is None

    def test_no_match_returns_skipped(self, tmp_path: Path) -> None:
        """Item with no API match should be skipped."""
        from personalscraper.maintenance.rescraper import _rescrape_item
        from personalscraper.naming_patterns import NamingPatterns

        movie = tmp_path / "Movie (2024)"
        movie.mkdir()
        (movie / "Movie.mkv").write_bytes(b"\x00" * 1000)
        # No NFO, no poster — needs repair but no match possible

        with patch("personalscraper.maintenance.rescraper.match_movie", return_value=None):
            result = _rescrape_item(
                media_dir=movie,
                media_type="movie",
                disk="Disk1",
                category="films",
                title="Movie",
                year=2024,
                registry=_mock_registry(tmdb=MagicMock(), tvdb=MagicMock()),
                nfo_gen=MagicMock(),
                artwork_dl=MagicMock(),
                patterns=NamingPatterns(),
                only=None,
                interactive=False,
                dry_run=True,
            )

        assert result is not None
        from personalscraper.maintenance.rescraper import SKIP_NO_MATCH

        assert SKIP_NO_MATCH in result.actions_skipped
        assert result.tmdb_id is None

    def test_nfo_regenerated_in_dry_run(self, tmp_path: Path) -> None:
        """Dry-run should report NFO regeneration without writing."""
        from personalscraper.maintenance.rescraper import _rescrape_item
        from personalscraper.naming_patterns import NamingPatterns

        movie = tmp_path / "Movie (2024)"
        movie.mkdir()
        (movie / "Movie.mkv").write_bytes(b"\x00" * 1000)
        (movie / "Movie.nfo").write_text('<movie><uniqueid type="tmdb">123</uniqueid></movie>')
        # Has NFO (valid) but no poster — needs artwork
        tmdb = create_autospec(TMDBClient, instance=True)
        tmdb.get_movie.return_value = {"id": 123, "title": "Movie", "release_date": "2024-01-01"}

        mock_artwork = MagicMock()
        result = _rescrape_item(
            media_dir=movie,
            media_type="movie",
            disk="Disk1",
            category="films",
            title="Movie",
            year=2024,
            registry=_mock_registry(tmdb=tmdb, tvdb=MagicMock()),
            nfo_gen=MagicMock(),
            artwork_dl=mock_artwork,
            patterns=NamingPatterns(),
            only=None,
            interactive=False,
            dry_run=True,
        )

        assert result is not None
        from personalscraper.maintenance.rescraper import ACTION_ARTWORK_DOWNLOADED

        assert ACTION_ARTWORK_DOWNLOADED in result.actions_taken
        assert result.tmdb_id == "123"
        assert result.id_source == "nfo"
        # Dry-run: artwork_dl methods should NOT have been called
        mock_artwork.download_movie_artwork.assert_not_called()

    def test_tvdb_only_show_scrapes_via_tvdb_not_tmdb(self, tmp_path: Path) -> None:
        """A TVDB-matched show fetches from TVDB, never ``tmdb.get_tv(tvdb_id)``.

        Regression: the rescraper resolved the TVDB match id but fed it to
        ``tmdb.get_tv`` → 404 → the whole item aborted (Hey Arnold!, Tintin,
        Famille Pirate — old TVDB-only French / classic shows). It must route
        through TVDB, the SAME source-of-match discipline as the initial
        ``tv_service`` scrape (now both via the shared ``fetch_show_data``).
        """
        from personalscraper.api._contracts import ApiError
        from personalscraper.maintenance.rescraper import (
            ACTION_NFO_REGENERATED,
            _rescrape_item,
        )
        from personalscraper.naming_patterns import NamingPatterns
        from personalscraper.scraper.confidence import MatchResult

        show = tmp_path / "Hey Arnold ! (1996)"
        (show / "Saison 01").mkdir(parents=True)
        (show / "Saison 01" / "S01E01 - Ep.mkv").write_bytes(b"\x00" * 1000)
        # No tvshow.nfo → needs_nfo.

        tvdb = create_autospec(TVDBClient, instance=True)
        tvdb_series = MagicMock()
        tvdb_series.external_ids = {}  # TVDB-only: no tmdb cross-ref.
        tvdb.get_series.return_value = tvdb_series

        tmdb = create_autospec(TMDBClient, instance=True)
        # The bug surface: feeding the TVDB id to tmdb.get_tv 404s.
        tmdb.get_tv.side_effect = ApiError("tvdb", 404, 34)

        match = MatchResult(api_id=255968, api_title="Hey Arnold!", api_year=1996, confidence=0.99, source="tvdb")

        with (
            patch("personalscraper.maintenance.rescraper.match_tvshow", return_value=match),
            patch(
                "personalscraper.scraper._tvdb_convert._tvdb_series_to_show_data",
                return_value={"name": "Hey Arnold!", "genres": []},
            ),
        ):
            result = _rescrape_item(
                media_dir=show,
                media_type="tvshow",
                disk="Disk1",
                category="anime",
                title="Hey Arnold !",
                year=1996,
                registry=_mock_registry(tmdb=tmdb, tvdb=tvdb),
                nfo_gen=MagicMock(),
                artwork_dl=MagicMock(),
                patterns=NamingPatterns(),
                only="nfo",
                interactive=False,
                dry_run=True,
            )

        assert result is not None
        assert result.errors == []  # no 404 abort
        assert ACTION_NFO_REGENERATED in result.actions_taken
        tvdb.get_series.assert_called_once_with(255968)  # fetched from TVDB
        tmdb.get_tv.assert_not_called()  # never feed a TVDB id to tmdb.get_tv
        assert result.tmdb_id is None  # TVDB-only: no cross-ref tmdb

    def test_a_show_whose_title_is_served_corrupted_is_refused_with_its_reason(self, tmp_path: Path) -> None:
        """The rescrape asks TVDB strict: the show is unread, nothing written, the error names the refusal.

        A real ``TVDBClient`` over a scripted transport serves the show's title corrupted with no clean translation.

        # mutant: ``AS_SERVED`` made the default mode (the show would be rescraped under the corrupted title).
        """
        from personalscraper.maintenance.rescraper import _rescrape_item
        from personalscraper.naming_patterns import NamingPatterns
        from personalscraper.scraper.confidence import MatchResult
        from tests._tvdb_titles import UNREADABLE_ID, scripted_tvdb_client

        show = tmp_path / "Some Show (2020)"
        (show / "Saison 01").mkdir(parents=True)
        (show / "Saison 01" / "S01E01 - Ep.mkv").write_bytes(b"\x00" * 1000)
        match = MatchResult(api_id=UNREADABLE_ID, api_title="Some Show", api_year=2020, confidence=0.99, source="tvdb")
        unread: list[Unread] = []

        with patch("personalscraper.maintenance.rescraper.match_tvshow", return_value=match):
            result = _rescrape_item(
                media_dir=show,
                media_type="tvshow",
                disk="Disk1",
                category="tv_shows",
                title="Some Show",
                year=2020,
                registry=_mock_registry(tmdb=MagicMock(), tvdb=scripted_tvdb_client()),
                nfo_gen=MagicMock(),
                artwork_dl=MagicMock(),
                patterns=NamingPatterns(),
                only="nfo",
                interactive=False,
                dry_run=True,
                unread=unread,
            )

        assert result is not None
        assert result.actions_taken == []
        assert len(result.errors) == 1 and f"series/{UNREADABLE_ID} is corrupted" in result.errors[0]
        assert unread == [Unread(str(show), UnreadReason.CATALOGUE)]


class TestRescrapeLibraryConfig:
    """Tests for config-backed library rescraper wiring."""

    def test_registry_accepted_and_returns_empty(self, tmp_path: Path) -> None:
        """library-rescrape should accept a ProviderRegistry and return empty result."""
        from personalscraper.maintenance.rescraper import rescrape_library

        config = Config(
            paths=PathConfig(
                torrent_complete_dir=tmp_path / "complete",
                staging_dir=tmp_path / "staging",
                data_dir=tmp_path / ".data",
            ),
            disks=[DiskConfig(id="disk1", path=tmp_path / "disk1", categories=["movies"])],
            categories={"movies": CategoryConfig(folder_name="films")},
            staging_dirs=CANONICAL_STAGING_DIRS,
            scraper=ScraperConfig(language="fr-FR", fallback_language="en-US", prefer_local_title=True),
        )

        with (
            patch("personalscraper.maintenance.rescraper._collect_rescrape_candidates", return_value=[]),
            patch("personalscraper.scraper.nfo_generator.NFOGenerator"),
            patch("personalscraper.scraper.artwork.ArtworkDownloader"),
        ):
            result = rescrape_library(
                config,
                dry_run=True,
                event_bus=EventBus(),
                registry=_mock_registry(tmdb=MagicMock(), tvdb=MagicMock()),
            )

        assert result.items == []


# ---------------------------------------------------------------------------
# Additional coverage suite — added to lift coverage from 34% → ≥80%.
# ---------------------------------------------------------------------------


class TestDetectNeedsAdditional:
    """Cover the remaining branches of _detect_needs."""

    def test_tvshow_missing_nfo_and_poster(self, tmp_path: Path) -> None:
        """TV show directory: missing tvshow.nfo and poster.jpg should both flag."""
        from personalscraper.maintenance.rescraper import _detect_needs

        show = tmp_path / "Show (2024)"
        show.mkdir()
        (show / "Show.mkv").write_bytes(b"\x00" * 100)

        needs_nfo, needs_artwork, needs_episodes = _detect_needs(show, "tvshow", None)
        assert needs_nfo is True
        assert needs_artwork is True

    def test_tvshow_with_unmatched_episode_filename(self, tmp_path: Path) -> None:
        """A video file without SxxExx pattern should set needs_episodes=True."""
        from personalscraper.maintenance.rescraper import _detect_needs

        show = tmp_path / "Show (2024)"
        show.mkdir()
        season = show / "Saison 01"
        season.mkdir()
        # Video file without S01E01-style numbering
        (season / "random_episode.mkv").write_bytes(b"\x00" * 100)

        _, _, needs_episodes = _detect_needs(show, "tvshow", None)
        assert needs_episodes is True

    @pytest.mark.parametrize(
        "extra",
        [
            "Show (2024)-trailer.mp4",
            "Trailers/Official clip.mp4",
            "trailers/Official Trailer.mkv",
            "Saison 01/Sample/show.sample.mkv",
            "Saison 01/._unnamed clip.mkv",
        ],
    )
    def test_a_trailer_does_not_ask_for_the_episode_pass(self, tmp_path: Path, extra: str) -> None:
        """A trailer, a sample or an AppleDouble twin beside named episodes is no episode to rename.

        Before: any video without ``SxxEyy`` set ``needs_episodes``, so a show with its trailer went
        through the episode pass, and its overwrites, on every rescrape.
        """
        from personalscraper.maintenance.rescraper import _detect_needs

        show = tmp_path / "Show (2024)"
        (show / "Saison 01").mkdir(parents=True)
        (show / "Saison 01" / "Show S01E01 - Pilot.mkv").write_bytes(b"\x00" * 100)
        (show / extra).parent.mkdir(parents=True, exist_ok=True)
        (show / extra).write_bytes(b"\x00" * 100)

        _, _, needs_episodes = _detect_needs(show, "tvshow", None)

        assert needs_episodes is False

    def test_a_full_size_video_named_as_a_sample_is_an_episode(self, tmp_path: Path) -> None:
        """A name alone makes no sample: at the threshold or over, the video is an unrenamed episode."""
        from personalscraper.maintenance import rescraper

        show = tmp_path / "Show (2024)"
        (show / "Saison 01").mkdir(parents=True)
        (show / "Saison 01" / "Show.The.Sample.mkv").write_bytes(b"\x00" * 100)

        with patch.object(rescraper, "SAMPLE_MAX_BYTES", 100):
            _, _, needs_episodes = rescraper._detect_needs(show, "tvshow", None)

        assert needs_episodes is True

    def test_tvshow_with_named_episodes_no_rename(self, tmp_path: Path) -> None:
        """Files matching SxxExx don't trigger needs_episodes."""
        from personalscraper.maintenance.rescraper import _detect_needs

        show = tmp_path / "Show (2024)"
        show.mkdir()
        season = show / "Saison 01"
        season.mkdir()
        (season / "Show S01E01 - Pilot.mkv").write_bytes(b"\x00" * 100)
        (show / "tvshow.nfo").write_text('<tvshow><uniqueid type="tmdb">10</uniqueid></tvshow>')
        (show / "poster.jpg").write_bytes(jpeg())
        (show / "fanart.jpg").write_bytes(jpeg())
        (show / "season01-poster.jpg").write_bytes(jpeg())
        (season / "Show S01E01 - Pilot-thumb.jpg").write_bytes(jpeg())

        needs_nfo, needs_artwork, needs_episodes = _detect_needs(show, "tvshow", None)
        assert needs_nfo is False
        assert needs_artwork is False
        assert needs_episodes is False

    def test_only_filter_nfo(self, tmp_path: Path) -> None:
        """--only nfo should suppress artwork and episodes flags."""
        from personalscraper.maintenance.rescraper import _detect_needs

        movie = tmp_path / "Movie (2024)"
        movie.mkdir()  # no NFO, no poster

        needs_nfo, needs_artwork, needs_episodes = _detect_needs(movie, "movie", "nfo")
        assert needs_nfo is True
        assert needs_artwork is False
        assert needs_episodes is False

    def test_only_filter_episodes(self, tmp_path: Path) -> None:
        """--only episodes should isolate episode flag."""
        from personalscraper.maintenance.rescraper import _detect_needs

        show = tmp_path / "Show (2024)"
        show.mkdir()
        season = show / "Saison 01"
        season.mkdir()
        (season / "no_pattern.mkv").write_bytes(b"\x00" * 50)

        needs_nfo, needs_artwork, needs_episodes = _detect_needs(show, "tvshow", "episodes")
        assert needs_nfo is False
        assert needs_artwork is False
        assert needs_episodes is True


class TestResolveIdAdditional:
    """Extra coverage for _resolve_tmdb_id branches."""

    def test_match_exception_returns_none(self, tmp_path: Path) -> None:
        """Exception raised by match_movie should be swallowed and return all-None."""
        from personalscraper.maintenance.rescraper import _resolve_tmdb_id

        movie = tmp_path / "Movie (2024)"
        movie.mkdir()

        with patch(
            "personalscraper.maintenance.rescraper.match_movie",
            side_effect=RuntimeError("API down"),
        ):
            tmdb_id, id_source, confidence, _source = _resolve_tmdb_id(
                movie,
                "movie",
                "Movie",
                2024,
                registry=_mock_registry(tmdb=MagicMock(), tvdb=MagicMock()),
                interactive=False,
            )

        assert tmdb_id is None
        assert id_source is None
        assert confidence is None

    def test_tvshow_match_path(self, tmp_path: Path) -> None:
        """TV show resolution should call match_tvshow and return api_match source."""
        from personalscraper.maintenance.rescraper import _resolve_tmdb_id
        from personalscraper.scraper.confidence import MatchResult

        show = tmp_path / "Show (2024)"
        show.mkdir()

        mock_match = MatchResult(api_id=4242, api_title="Show", api_year=2024, confidence=0.99, source="tmdb")
        with patch("personalscraper.maintenance.rescraper.match_tvshow", return_value=mock_match) as mtv:
            tmdb_id, id_source, confidence, _source = _resolve_tmdb_id(
                show,
                "tvshow",
                "Show",
                2024,
                registry=_mock_registry(tmdb=MagicMock(), tvdb=MagicMock()),
                interactive=False,
            )
        assert tmdb_id == "4242"
        assert id_source == "api_match"
        assert confidence == 0.99
        mtv.assert_called_once()

    def test_low_confidence_interactive_accept(self, tmp_path: Path) -> None:
        """Interactive 'y' answer accepts low-confidence match."""
        from personalscraper.maintenance.rescraper import _resolve_tmdb_id
        from personalscraper.scraper.confidence import MatchResult

        movie = tmp_path / "Movie (2024)"
        movie.mkdir()
        mock_match = MatchResult(api_id=7, api_title="Movie?", api_year=2024, confidence=0.5, source="tmdb")

        with (
            patch("personalscraper.maintenance.rescraper.match_movie", return_value=mock_match),
            patch("builtins.input", return_value="y"),
        ):
            tmdb_id, id_source, confidence, _source = _resolve_tmdb_id(
                movie,
                "movie",
                "Movie",
                2024,
                registry=_mock_registry(tmdb=MagicMock(), tvdb=MagicMock()),
                interactive=True,
            )

        assert tmdb_id == "7"
        assert id_source == "api_match"
        assert confidence == 0.5

    def test_low_confidence_interactive_reject(self, tmp_path: Path) -> None:
        """Interactive 'n' answer rejects low-confidence match."""
        from personalscraper.maintenance.rescraper import _resolve_tmdb_id
        from personalscraper.scraper.confidence import MatchResult

        movie = tmp_path / "Movie (2024)"
        movie.mkdir()
        mock_match = MatchResult(api_id=7, api_title="Movie?", api_year=2024, confidence=0.5, source="tmdb")

        with (
            patch("personalscraper.maintenance.rescraper.match_movie", return_value=mock_match),
            patch("builtins.input", return_value="n"),
        ):
            tmdb_id, id_source, confidence, _source = _resolve_tmdb_id(
                movie,
                "movie",
                "Movie",
                2024,
                registry=_mock_registry(tmdb=MagicMock(), tvdb=MagicMock()),
                interactive=True,
            )

        assert tmdb_id is None
        assert id_source is None
        assert confidence == 0.5

    def test_invalid_nfo_falls_back_to_api(self, tmp_path: Path) -> None:
        """An NFO without a valid uniqueid should fall through to API match."""
        from personalscraper.maintenance.rescraper import _resolve_tmdb_id
        from personalscraper.scraper.confidence import MatchResult

        movie = tmp_path / "Movie (2024)"
        movie.mkdir()
        # NFO present but no uniqueid → extract_nfo_ids returns (None, None)
        (movie / "Movie.nfo").write_text("<movie><title>Movie</title></movie>")

        mock_match = MatchResult(api_id=33, api_title="Movie", api_year=2024, confidence=0.95, source="tmdb")
        with patch("personalscraper.maintenance.rescraper.match_movie", return_value=mock_match):
            tmdb_id, id_source, confidence, _source = _resolve_tmdb_id(
                movie,
                "movie",
                "Movie",
                2024,
                registry=_mock_registry(tmdb=MagicMock(), tvdb=MagicMock()),
                interactive=False,
            )
        assert tmdb_id == "33"
        assert id_source == "api_match"


class TestFindLargestVideo:
    """Tests for _find_largest_video helper."""

    def test_returns_largest_among_multiple(self, tmp_path: Path) -> None:
        """Should return the largest video file by size."""
        from personalscraper.maintenance.rescraper import _find_largest_video

        d = tmp_path / "Movie (2024)"
        d.mkdir()
        (d / "small.mkv").write_bytes(b"\x00" * 100)
        (d / "big.mp4").write_bytes(b"\x00" * 5000)
        (d / "ignore.txt").write_bytes(b"\x00" * 9999)

        result = _find_largest_video(d)
        assert result is not None
        assert result.name == "big.mp4"

    def test_skips_macos_dotfiles(self, tmp_path: Path) -> None:
        """Should skip ._-prefixed AppleDouble files."""
        from personalscraper.maintenance.rescraper import _find_largest_video

        d = tmp_path / "Movie"
        d.mkdir()
        (d / "._huge.mkv").write_bytes(b"\x00" * 99999)
        (d / "real.mkv").write_bytes(b"\x00" * 200)

        result = _find_largest_video(d)
        assert result is not None
        assert result.name == "real.mkv"

    def test_returns_none_when_no_videos(self, tmp_path: Path) -> None:
        """Should return None when no video files exist."""
        from personalscraper.maintenance.rescraper import _find_largest_video

        d = tmp_path / "Empty"
        d.mkdir()
        (d / "readme.txt").write_text("nothing here")

        assert _find_largest_video(d) is None

    def test_handles_oserror_on_stat(self, tmp_path: Path) -> None:
        """OSError during stat() should skip the file rather than crash."""
        from personalscraper.maintenance.rescraper import _find_largest_video

        d = tmp_path / "Movie"
        d.mkdir()
        # Create a broken symlink that points nowhere — .stat() will raise OSError.
        broken_link = d / "broken.mkv"
        broken_link.symlink_to(tmp_path / "nonexistent_target.mkv")
        (d / "good.mkv").write_bytes(b"\x00" * 50)

        result = _find_largest_video(d)
        assert result is not None
        assert result.name == "good.mkv"


class TestRescrapeItemErrors:
    """Cover _rescrape_item NFO/artwork/API failure branches."""

    def _movie_dir(self, tmp_path: Path) -> Path:
        """Create a movie dir with a video, valid NFO (for ID), no poster.

        Args:
            tmp_path: pytest tmp_path fixture.

        Returns:
            Path to the prepared movie directory.
        """
        movie = tmp_path / "Movie (2024)"
        movie.mkdir()
        (movie / "Movie.mkv").write_bytes(b"\x00" * 1000)
        (movie / "Movie.nfo").write_text('<movie><uniqueid type="tmdb">42</uniqueid></movie>')
        return movie

    def test_api_error_records_error(self, tmp_path: Path) -> None:
        """tmdb.get_movie raising should produce an errors entry, not crash."""
        from personalscraper.maintenance.rescraper import _rescrape_item
        from personalscraper.naming_patterns import NamingPatterns

        movie = self._movie_dir(tmp_path)
        tmdb = create_autospec(TMDBClient, instance=True)
        tmdb.get_movie.side_effect = RuntimeError("boom")

        result = _rescrape_item(
            media_dir=movie,
            media_type="movie",
            disk="Disk1",
            category="films",
            title="Movie",
            year=2024,
            registry=_mock_registry(tmdb=tmdb, tvdb=MagicMock()),
            nfo_gen=MagicMock(),
            artwork_dl=MagicMock(),
            patterns=NamingPatterns(),
            only=None,
            interactive=False,
            dry_run=True,
        )

        assert result is not None
        assert any("API error" in e for e in result.errors)
        assert result.failures == [
            StepReason(StepReasonCode.SCRAPE_DETAILS_FAILED, {"name": "Movie", "errorClass": "RuntimeError"})
        ]
        assert result.actions_taken == []

    def test_nfo_generation_error_is_captured(self, tmp_path: Path) -> None:
        """Errors raised by nfo_gen should be appended to errors list."""
        from personalscraper.maintenance.rescraper import _rescrape_item
        from personalscraper.naming_patterns import NamingPatterns

        # Movie missing both NFO and poster — needs both
        movie = tmp_path / "Movie (2024)"
        movie.mkdir()
        (movie / "Movie.mkv").write_bytes(b"\x00" * 1000)

        tmdb = create_autospec(TMDBClient, instance=True)
        tmdb.get_movie.return_value = {"id": 42, "title": "Movie", "release_date": "2024-01-01"}
        nfo_gen = MagicMock()
        nfo_gen.generate_movie_nfo.side_effect = ValueError("bad nfo")

        from personalscraper.scraper.confidence import MatchResult

        match = MatchResult(api_id=42, api_title="Movie", api_year=2024, confidence=0.95, source="tmdb")
        with (
            patch("personalscraper.maintenance.rescraper.match_movie", return_value=match),
            patch(
                "personalscraper.scraper.mediainfo.extract_stream_info",
                return_value=None,
            ),
        ):
            result = _rescrape_item(
                media_dir=movie,
                media_type="movie",
                disk="Disk1",
                category="films",
                title="Movie",
                year=2024,
                registry=_mock_registry(tmdb=tmdb, tvdb=MagicMock()),
                nfo_gen=nfo_gen,
                artwork_dl=MagicMock(),
                patterns=NamingPatterns(),
                only="nfo",
                interactive=False,
                dry_run=True,
            )

        assert result is not None
        assert any("NFO generation failed" in e for e in result.errors)
        assert result.failures == [
            StepReason(
                StepReasonCode.SCRAPE_NFO_FAILED, {"name": "Movie", "errorClass": "ValueError", "cause": "content"}
            )
        ]

    def test_artwork_download_error_is_captured(self, tmp_path: Path) -> None:
        """Errors raised by artwork_dl should be appended to errors list."""
        from personalscraper.maintenance.rescraper import _rescrape_item
        from personalscraper.naming_patterns import NamingPatterns

        movie = self._movie_dir(tmp_path)  # has valid NFO, no poster

        tmdb = create_autospec(TMDBClient, instance=True)
        tmdb.get_movie.return_value = {"id": 42, "title": "Movie", "release_date": "2024-01-01"}
        artwork_dl = MagicMock()
        artwork_dl.download_movie_artwork.side_effect = OSError("disk full")

        result = _rescrape_item(
            media_dir=movie,
            media_type="movie",
            disk="Disk1",
            category="films",
            title="Movie",
            year=2024,
            registry=_mock_registry(tmdb=tmdb, tvdb=MagicMock()),
            nfo_gen=MagicMock(),
            artwork_dl=artwork_dl,
            patterns=NamingPatterns(),
            only=None,
            interactive=False,
            dry_run=False,  # so the artwork branch actually invokes download
        )

        assert result is not None
        assert any("Artwork download failed" in e for e in result.errors)
        assert result.failures == [
            StepReason(StepReasonCode.SCRAPE_ARTWORK_FAILED, {"name": "Movie", "errorClass": "OSError"})
        ]

    def test_artwork_download_dry_run_skips_call(self, tmp_path: Path) -> None:
        """In dry-run mode, artwork_dl.download_* must not be called even when needed."""
        from personalscraper.maintenance.rescraper import _rescrape_item
        from personalscraper.naming_patterns import NamingPatterns

        movie = self._movie_dir(tmp_path)
        tmdb = create_autospec(TMDBClient, instance=True)
        tmdb.get_movie.return_value = {"id": 42, "title": "Movie", "release_date": "2024-01-01"}
        artwork_dl = MagicMock()

        from personalscraper.maintenance.rescraper import ACTION_ARTWORK_DOWNLOADED

        result = _rescrape_item(
            media_dir=movie,
            media_type="movie",
            disk="Disk1",
            category="films",
            title="Movie",
            year=2024,
            registry=_mock_registry(tmdb=tmdb, tvdb=MagicMock()),
            nfo_gen=MagicMock(),
            artwork_dl=artwork_dl,
            patterns=NamingPatterns(),
            only=None,
            interactive=False,
            dry_run=True,
        )

        assert result is not None
        assert ACTION_ARTWORK_DOWNLOADED in result.actions_taken
        artwork_dl.download_movie_artwork.assert_not_called()

    def test_tvshow_artwork_branch(self, tmp_path: Path) -> None:
        """TV show needing artwork should call download_tvshow_artwork (apply mode)."""
        from personalscraper.maintenance.rescraper import ACTION_ARTWORK_DOWNLOADED, _rescrape_item
        from personalscraper.naming_patterns import NamingPatterns

        show = tmp_path / "Show (2024)"
        show.mkdir()
        # Valid tvshow.nfo so we don't need NFO regen, but no poster.jpg
        (show / "tvshow.nfo").write_text('<tvshow><uniqueid type="tmdb">42</uniqueid></tvshow>')
        # Add an episode that already follows SxxExx so episodes branch is False
        season = show / "Saison 01"
        season.mkdir()
        (season / "Show S01E01 - Pilot.mkv").write_bytes(b"\x00" * 100)

        tmdb = create_autospec(TMDBClient, instance=True)
        tmdb.get_tv.return_value = {"id": 42, "name": "Show", "first_air_date": "2024-01-01"}
        artwork_dl = MagicMock()
        artwork_dl.download_tvshow_artwork.return_value = [show / "poster.jpg"]

        result = _rescrape_item(
            media_dir=show,
            media_type="tvshow",
            disk="Disk1",
            category="series",
            title="Show",
            year=2024,
            registry=_mock_registry(tmdb=tmdb, tvdb=MagicMock()),
            nfo_gen=MagicMock(),
            artwork_dl=artwork_dl,
            patterns=NamingPatterns(),
            only=None,
            interactive=False,
            dry_run=False,
        )

        assert result is not None
        assert ACTION_ARTWORK_DOWNLOADED in result.actions_taken
        artwork_dl.download_tvshow_artwork.assert_called_once()


class TestRescrapeEpisodes:
    """Tests for _rescrape_episodes.

    Historically the production regex ``SEASON_DIR_RE`` had no capturing
    group while ``_rescrape_episodes`` called ``m.group(1)`` on it —
    raising ``IndexError`` on any real ``Saison NN/`` directory. The
    regex now exposes the season number via ``group(1)`` (see
    ``tests/test_naming_patterns.py::TestSeasonDirRegex
    ::test_capture_group_yields_season_number``); the legacy tests below
    keep the explicit ``_CAPTURING_RE`` patch for historical reasons —
    it is now equivalent to the production regex but documents the
    contract relied upon by this code path.
    """

    _CAPTURING_RE = __import__("re").compile(r"^Saison (\d+)$")

    def test_real_season_dir_re_does_not_raise_indexerror(self, tmp_path: Path) -> None:
        """Regression: real ``Saison NN/`` dirs no longer raise IndexError.

        Before fix: ``int(m.group(1))`` on ``SEASON_DIR_RE`` raised
        ``IndexError: no such group`` because the production regex had
        no capturing group. This test exercises the iteration without
        patching the regex, proving the fix is end-to-end.
        """
        from personalscraper.maintenance.rescraper import _rescrape_episodes
        from personalscraper.naming_patterns import NamingPatterns

        show = tmp_path / "Show (2024)"
        show.mkdir()
        (show / "Saison 01").mkdir()
        (show / "Saison 02").mkdir()
        (show / "Extras").mkdir()  # Non-season dir, must be ignored.

        tmdb = create_autospec(TMDBClient, instance=True)
        empty_season = MagicMock()
        empty_season.episodes = []
        tmdb.get_tv_season.return_value = empty_season

        # No patch on SEASON_DIR_RE — uses production regex.
        _rescrape_episodes(
            show, {"id": 1}, "tmdb", 1, _mock_registry(tmdb=tmdb, tvdb=MagicMock()), NamingPatterns(), dry_run=True
        )

        # Both real season dirs were discovered (no IndexError from the production
        # regex) and passed through to the shared episode fetcher.
        assert tmdb.get_tv_season.call_count == 2

    def test_no_seasons_returns_early(self, tmp_path: Path) -> None:
        """When no Saison NN dirs exist, function returns without API calls."""
        from personalscraper.maintenance.rescraper import _rescrape_episodes
        from personalscraper.naming_patterns import NamingPatterns

        show = tmp_path / "Show (2024)"
        show.mkdir()
        tmdb = create_autospec(TMDBClient, instance=True)

        with patch("personalscraper.naming_patterns.SEASON_DIR_RE", self._CAPTURING_RE):
            _rescrape_episodes(
                show, {"id": 1}, "tmdb", 1, _mock_registry(tmdb=tmdb, tvdb=MagicMock()), NamingPatterns(), dry_run=True
            )
        tmdb.get_tv_season.assert_not_called()

    def test_season_fetch_failure_continues(self, tmp_path: Path) -> None:
        """Per-season exceptions should be logged and not propagate."""
        from personalscraper.maintenance.rescraper import _rescrape_episodes
        from personalscraper.naming_patterns import NamingPatterns

        show = tmp_path / "Show (2024)"
        show.mkdir()
        season = show / "Saison 01"
        season.mkdir()
        (season / "ep.mkv").write_bytes(b"\x00" * 50)

        tmdb = create_autospec(TMDBClient, instance=True)
        tmdb.get_tv_season.side_effect = RuntimeError("api fail")

        with patch("personalscraper.naming_patterns.SEASON_DIR_RE", self._CAPTURING_RE):
            _rescrape_episodes(
                show, {"id": 1}, "tmdb", 1, _mock_registry(tmdb=tmdb, tvdb=MagicMock()), NamingPatterns(), dry_run=True
            )
        tmdb.get_tv_season.assert_called()

    def test_dry_run_renames_when_matched(self, tmp_path: Path) -> None:
        """Successful season + episode match should call create_season_dirs + rename_episodes."""
        from personalscraper.maintenance.rescraper import _rescrape_episodes
        from personalscraper.naming_patterns import NamingPatterns

        show = tmp_path / "Show (2024)"
        show.mkdir()
        season = show / "Saison 01"
        season.mkdir()
        (season / "Show.S01E01.mkv").write_bytes(b"\x00" * 100)

        tmdb = create_autospec(TMDBClient, instance=True)
        ep = MagicMock()
        ep.episode_number = 1
        ep.title = "Pilot"
        ep.original_title = ""
        season_data = MagicMock()
        season_data.episodes = [ep]
        tmdb.get_tv_season.return_value = season_data

        with (
            patch("personalscraper.naming_patterns.SEASON_DIR_RE", self._CAPTURING_RE),
            patch("personalscraper.scraper.episode_manager.create_season_dirs") as csd,
            patch("personalscraper.scraper.episode_manager.rename_episodes") as ren,
        ):
            _rescrape_episodes(
                show, {"id": 1}, "tmdb", 1, _mock_registry(tmdb=tmdb, tvdb=MagicMock()), NamingPatterns(), dry_run=True
            )

        csd.assert_called_once()
        ren.assert_called_once()

    def test_a_trailer_named_like_an_episode_is_not_handed_to_the_renames(self, tmp_path: Path) -> None:
        """A trailer under ``Trailers/`` named with an episode marker is no episode the pass files.

        Before: every video of the show went to the match, so ``Trailers/Show.S01E02.Trailer.mp4`` was
        renamed into ``Saison 01/`` as the episode it advertises.
        """
        from personalscraper.maintenance.rescraper import _rescrape_episodes
        from personalscraper.naming_patterns import NamingPatterns

        show = tmp_path / "Show (2024)"
        (show / "Saison 01").mkdir(parents=True)
        (show / "Trailers").mkdir()
        episode = show / "Saison 01" / "Show.S01E01.mkv"
        episode.write_bytes(b"\x00" * 100)
        (show / "Trailers" / "Show.S01E02.Trailer.mp4").write_bytes(b"\x00" * 100)
        (show / "Show.S01E02-trailer.mp4").write_bytes(b"\x00" * 100)

        tmdb = create_autospec(TMDBClient, instance=True)
        episodes = []
        for number in (1, 2):
            ep = MagicMock()
            ep.episode_number = number
            ep.title = f"Invented {number}"
            ep.original_title = ""
            episodes.append(ep)
        season_data = MagicMock()
        season_data.episodes = episodes
        tmdb.get_tv_season.return_value = season_data

        with (
            patch("personalscraper.scraper.episode_manager.create_season_dirs"),
            patch("personalscraper.scraper.episode_manager.rename_episodes") as ren,
        ):
            _rescrape_episodes(
                show, {"id": 1}, "tmdb", 1, _mock_registry(tmdb=tmdb, tvdb=MagicMock()), NamingPatterns(), dry_run=True
            )

        assert list(ren.call_args.args[0]) == [episode]

    def test_no_matched_episodes_skips_rename(self, tmp_path: Path) -> None:
        """If match_episode_files returns empty, rename_episodes is NOT called."""
        from personalscraper.maintenance.rescraper import _rescrape_episodes
        from personalscraper.naming_patterns import NamingPatterns

        show = tmp_path / "Show (2024)"
        show.mkdir()
        season = show / "Saison 01"
        season.mkdir()
        (season / "weird-name.mkv").write_bytes(b"\x00" * 100)

        tmdb = create_autospec(TMDBClient, instance=True)
        ep = MagicMock()
        ep.episode_number = 1
        ep.title = None  # exercises default-name branch
        season_data = MagicMock()
        season_data.episodes = [ep]
        tmdb.get_tv_season.return_value = season_data

        with (
            patch("personalscraper.naming_patterns.SEASON_DIR_RE", self._CAPTURING_RE),
            patch(
                "personalscraper.scraper.episode_manager.match_episode_files",
                return_value={},
            ),
            patch("personalscraper.scraper.episode_manager.create_season_dirs") as csd,
            patch("personalscraper.scraper.episode_manager.rename_episodes") as ren,
        ):
            _rescrape_episodes(
                show, {"id": 1}, "tmdb", 1, _mock_registry(tmdb=tmdb, tvdb=MagicMock()), NamingPatterns(), dry_run=True
            )

        csd.assert_not_called()
        ren.assert_not_called()

    def test_no_episodes_returned_returns_early(self, tmp_path: Path) -> None:
        """All seasons fetch returning empty episodes should short-circuit before walk."""
        from personalscraper.maintenance.rescraper import _rescrape_episodes
        from personalscraper.naming_patterns import NamingPatterns

        show = tmp_path / "Show (2024)"
        show.mkdir()
        season = show / "Saison 01"
        season.mkdir()
        (season / "ep.mkv").write_bytes(b"\x00" * 50)

        tmdb = create_autospec(TMDBClient, instance=True)
        season_data = MagicMock()
        season_data.episodes = []
        tmdb.get_tv_season.return_value = season_data

        with (
            patch("personalscraper.naming_patterns.SEASON_DIR_RE", self._CAPTURING_RE),
            patch("personalscraper.scraper.episode_manager.match_episode_files") as mef,
        ):
            _rescrape_episodes(
                show, {"id": 1}, "tmdb", 1, _mock_registry(tmdb=tmdb, tvdb=MagicMock()), NamingPatterns(), dry_run=True
            )
        mef.assert_not_called()


def _season_catalogue(episodes_by_season: dict[int, dict[int, str]]) -> MagicMock:
    """Build a TMDB client double whose seasons hold the given ``{episode: title}``.

    Args:
        episodes_by_season: The catalogue, by season number.

    Returns:
        A client whose ``get_tv_season`` answers each season with its own episodes.
    """
    from types import SimpleNamespace

    def season(_show_id: int, number: int) -> SimpleNamespace:
        return SimpleNamespace(
            episodes=[
                EpisodeInfo(episode_number=episode, title=title)
                for episode, title in episodes_by_season.get(number, {}).items()
            ]
        )

    tmdb = create_autospec(TMDBClient, instance=True)
    tmdb.get_tv_season.side_effect = season
    return tmdb


class TestRescrapeNeverInventsAnEpisode:
    """The library rescrape leaves a file the catalogue has no episode for as it is (X-2).

    The permanent library is never given a made-up identity: no "Episode N" title, no remap of
    a season the catalogue does not list onto its last one. Each test runs the real match and the
    real renames on a real tree.
    """

    def test_an_episode_the_catalogue_does_not_list_keeps_its_name_and_sidecars(self, tmp_path: Path) -> None:
        """A raw-named S01E14 the catalogue does not list is not renamed ``S01E14 - Episode 14``.

        Before: the match ran with its synthetic fallback, so the video was renamed to a made-up
        title and its NFO and thumbnail were deleted.
        """
        from personalscraper.maintenance.rescraper import _rescrape_episodes
        from personalscraper.naming_patterns import NamingPatterns

        show = tmp_path / "Show (2024)"
        season = show / "Saison 01"
        season.mkdir(parents=True)
        listed = season / "Show.S01E01.1080p.mkv"
        listed.write_bytes(b"\x00" * 100)
        video = season / "Show.S01E14.1080p.mkv"
        video.write_bytes(b"\x00" * 100)
        nfo = season / "Show.S01E14.1080p.nfo"
        nfo.write_text("<episodedetails/>")
        thumb = season / "Show.S01E14.1080p-thumb.jpg"
        thumb.write_bytes(b"\xff\xd8")

        kept: list[Path] = []
        _rescrape_episodes(
            show,
            {"id": 1, "seasons": [{"season_number": 1}]},
            "tmdb",
            1,
            _mock_registry(tmdb=_season_catalogue({1: {1: "Pilot", 2: "Second"}}), tvdb=MagicMock()),
            NamingPatterns(),
            dry_run=False,
            kept=kept,
        )

        assert sorted(p.name for p in season.iterdir()) == [
            "S01E01 - Pilot.mkv",
            "Show.S01E14.1080p-thumb.jpg",
            "Show.S01E14.1080p.mkv",
            "Show.S01E14.1080p.nfo",
        ]
        assert kept == [video]

    def test_a_special_is_not_renamed_as_an_episode_of_the_last_season(self, tmp_path: Path) -> None:
        """A special (S00E06) is not remapped onto S03E06 of the catalogue's last season.

        Before: season 0 is never a season the catalogue lists, so the special was taken for a
        phantom season, renamed ``Saison 03/S03E06 - <that episode's title>`` and its NFO and
        thumbnail deleted; the index then held an episode the library does not have.
        """
        from personalscraper.maintenance.rescraper import _rescrape_episodes
        from personalscraper.naming_patterns import NamingPatterns

        show = tmp_path / "Show (2024)"
        specials = show / "Saison 00"
        specials.mkdir(parents=True)
        (show / "Saison 03").mkdir()
        video = specials / "S00E06 - Special.mkv"
        video.write_bytes(b"\x00" * 100)
        nfo = specials / "S00E06 - Special.nfo"
        nfo.write_text("<episodedetails/>")
        thumb = specials / "S00E06 - Special-thumb.jpg"
        thumb.write_bytes(b"\xff\xd8")

        kept: list[Path] = []
        _rescrape_episodes(
            show,
            {"id": 1, "seasons": [{"season_number": n} for n in (1, 2, 3)]},
            "tmdb",
            1,
            _mock_registry(tmdb=_season_catalogue({3: {5: "Fifth", 6: "Sixth"}}), tvdb=MagicMock()),
            NamingPatterns(),
            dry_run=False,
            kept=kept,
        )

        assert sorted(p.name for p in specials.iterdir()) == [
            "S00E06 - Special-thumb.jpg",
            "S00E06 - Special.mkv",
            "S00E06 - Special.nfo",
        ]
        assert list((show / "Saison 03").iterdir()) == []
        assert kept == [video]

    def test_a_trial_names_no_sidecar_of_a_file_the_catalogue_does_not_list(self, tmp_path: Path) -> None:
        """A dry run promises no deletion for a file the real run leaves alone."""
        from personalscraper.maintenance.rescraper import _rescrape_episodes
        from personalscraper.naming_patterns import NamingPatterns

        show = tmp_path / "Show (2024)"
        season = show / "Saison 01"
        season.mkdir(parents=True)
        (season / "Show.S01E14.1080p.mkv").write_bytes(b"\x00" * 100)
        (season / "Show.S01E14.1080p.nfo").write_text("<episodedetails/>")

        doomed: list[Path] = []
        _rescrape_episodes(
            show,
            {"id": 1, "seasons": [{"season_number": 1}]},
            "tmdb",
            1,
            _mock_registry(tmdb=_season_catalogue({1: {1: "Pilot"}}), tvdb=MagicMock()),
            NamingPatterns(),
            dry_run=True,
            doomed=doomed,
        )

        assert doomed == []

    def test_the_item_result_names_the_files_left_as_they_are(self, tmp_path: Path) -> None:
        """The item's action lists each file left as named, and the command words one line for it."""
        from personalscraper.maintenance.rescraper import _rescrape_item, episodes_kept_lines
        from personalscraper.naming_patterns import NamingPatterns
        from personalscraper.scraper.confidence import MatchResult

        show = tmp_path / "Show (2024)"
        season = show / "Saison 01"
        season.mkdir(parents=True)
        (season / "Show.S01E01.1080p.mkv").write_bytes(b"\x00" * 100)
        (season / "Show.S01E14.1080p.mkv").write_bytes(b"\x00" * 100)
        # A video with no episode marker is what makes the run take the episode pass.
        (season / "interview.mkv").write_bytes(b"\x00" * 100)

        match = MatchResult(api_id=1, api_title="Show", api_year=2024, confidence=0.99, source="tmdb")
        with (
            patch("personalscraper.maintenance.rescraper.match_tvshow", return_value=match),
            patch(
                "personalscraper.scraper._tvdb_convert.fetch_show_data",
                return_value=({"id": 1, "name": "Show", "seasons": [{"season_number": 1}]}, None),
            ),
        ):
            action = _rescrape_item(
                media_dir=show,
                media_type="tvshow",
                disk="Disk1",
                category="tv_shows",
                title="Show",
                year=2024,
                registry=_mock_registry(tmdb=_season_catalogue({1: {1: "Pilot"}}), tvdb=MagicMock()),
                nfo_gen=MagicMock(),
                artwork_dl=MagicMock(),
                patterns=NamingPatterns(),
                only="episodes",
                interactive=False,
                dry_run=False,
            )

        assert action is not None
        assert action.errors == []
        assert action.episodes_kept == ["Saison 01/Show.S01E14.1080p.mkv", "Saison 01/interview.mkv"]
        assert (season / "Show.S01E14.1080p.mkv").is_file()
        lines = episodes_kept_lines([action])
        assert len(lines) == 1
        assert "Show.S01E14.1080p.mkv" in lines[0] and "interview.mkv" in lines[0]


class TestCollectRescrapeCandidates:
    """Tests for _collect_rescrape_candidates (filesystem walk + DB path)."""

    def _make_config(self, tmp_path: Path) -> Config:
        """Build a minimal Config with one disk/category for walk testing.

        Args:
            tmp_path: pytest tmp_path fixture.

        Returns:
            A populated Config instance.
        """
        return Config(
            paths=PathConfig(
                torrent_complete_dir=tmp_path / "complete",
                staging_dir=tmp_path / "staging",
                data_dir=tmp_path / ".data",
            ),
            disks=[DiskConfig(id="disk1", path=tmp_path / "disk1", categories=["movies"])],
            categories={"movies": CategoryConfig(folder_name="films")},
            staging_dirs=CANONICAL_STAGING_DIRS,
            scraper=ScraperConfig(),
        )

    def test_walk_disk_not_mounted_logs_and_skips(self, tmp_path: Path) -> None:
        """Disk path missing on filesystem should be skipped without errors."""
        from personalscraper.maintenance.rescraper import _collect_rescrape_candidates

        config = self._make_config(tmp_path)
        # Don't create disk1 dir
        candidates = _collect_rescrape_candidates(config, None, None, None)
        assert candidates == []

    def test_walk_category_dir_missing(self, tmp_path: Path) -> None:
        """Category dir missing on disk should be skipped quietly."""
        from personalscraper.maintenance.rescraper import _collect_rescrape_candidates

        config = self._make_config(tmp_path)
        (tmp_path / "disk1").mkdir()
        # No "films" subdir
        candidates = _collect_rescrape_candidates(config, None, None, None)
        assert candidates == []

    def test_walk_returns_movie_dirs(self, tmp_path: Path) -> None:
        """Filesystem walk should return discovered media directories."""
        from personalscraper.maintenance.rescraper import _collect_rescrape_candidates

        config = self._make_config(tmp_path)
        category_dir = tmp_path / "disk1" / "films"
        category_dir.mkdir(parents=True)
        (category_dir / "Movie A (2024)").mkdir()
        (category_dir / "Movie B (2023)").mkdir()
        # Hidden dir should be skipped
        (category_dir / ".hidden").mkdir()
        # File at category root (not a dir) should be skipped
        (category_dir / "stray.txt").write_text("x")

        candidates = _collect_rescrape_candidates(config, None, None, None)
        names = sorted(p.name for p, *_ in candidates)
        assert names == ["Movie A (2024)", "Movie B (2023)"]
        for _path, media_type, disk_id, cat_id, _eids in candidates:
            assert media_type == "movie"
            assert disk_id == "disk1"
            assert cat_id == "movies"

    def test_walk_disk_filter_excludes(self, tmp_path: Path) -> None:
        """disk_filter not matching any disk yields empty list."""
        from personalscraper.maintenance.rescraper import _collect_rescrape_candidates

        config = self._make_config(tmp_path)
        category_dir = tmp_path / "disk1" / "films"
        category_dir.mkdir(parents=True)
        (category_dir / "Movie (2024)").mkdir()

        result = _collect_rescrape_candidates(config, None, "other-disk", None)
        assert result == []

    def test_walk_category_filter_excludes(self, tmp_path: Path) -> None:
        """category_filter not matching skips iteration."""
        from personalscraper.maintenance.rescraper import _collect_rescrape_candidates

        config = self._make_config(tmp_path)
        category_dir = tmp_path / "disk1" / "films"
        category_dir.mkdir(parents=True)
        (category_dir / "Movie (2024)").mkdir()

        result = _collect_rescrape_candidates(config, None, None, "tv_shows")
        assert result == []

    def test_db_path_skips_missing_mount(self, tmp_path: Path) -> None:
        """DB results lacking mount_path/rel_path should be filtered."""
        from personalscraper.maintenance.rescraper import _collect_rescrape_candidates

        config = self._make_config(tmp_path)
        item_row = MagicMock()
        item_row.kind = "movie"
        item_row.category_id = "movies"

        with patch(
            "personalscraper.indexer.repos.item_repo.find_items_needing_rescrape",
            return_value=[(item_row, "", "")],
        ):
            result = _collect_rescrape_candidates(config, MagicMock(), None, None)
        assert result == []

    def test_db_path_skips_nonexistent_dir(self, tmp_path: Path) -> None:
        """DB hit pointing to non-existent dir is filtered out."""
        from personalscraper.maintenance.rescraper import _collect_rescrape_candidates

        config = self._make_config(tmp_path)
        item_row = MagicMock()
        item_row.kind = "movie"
        item_row.category_id = "movies"

        with patch(
            "personalscraper.indexer.repos.item_repo.find_items_needing_rescrape",
            return_value=[(item_row, str(tmp_path / "nope"), "Movie (2024)")],
        ):
            result = _collect_rescrape_candidates(config, MagicMock(), None, None)
        assert result == []

    def test_db_path_returns_show_with_disk_id(self, tmp_path: Path) -> None:
        """Valid DB row should resolve to a (Path, 'tvshow', disk_id, category) tuple."""
        from personalscraper.maintenance.rescraper import _collect_rescrape_candidates

        cfg = Config(
            paths=PathConfig(
                torrent_complete_dir=tmp_path / "complete",
                staging_dir=tmp_path / "staging",
                data_dir=tmp_path / ".data",
            ),
            disks=[DiskConfig(id="disk1", path=tmp_path / "disk1", categories=["tv_shows"])],
            categories={"tv_shows": CategoryConfig(folder_name="series")},
            staging_dirs=CANONICAL_STAGING_DIRS,
            scraper=ScraperConfig(),
        )
        media_dir = tmp_path / "disk1" / "series" / "Show (2024)"
        media_dir.mkdir(parents=True)

        item_row = MagicMock()
        item_row.kind = "show"
        item_row.category_id = "tv_shows"

        with patch(
            "personalscraper.indexer.repos.item_repo.find_items_needing_rescrape",
            return_value=[(item_row, str(tmp_path / "disk1"), "series/Show (2024)")],
        ):
            result = _collect_rescrape_candidates(cfg, MagicMock(), None, None)

        assert len(result) == 1
        path, media_type, disk_id, cat_id, _eids = result[0]
        assert path == media_dir
        assert media_type == "tvshow"
        assert disk_id == "disk1"
        assert cat_id == "tv_shows"

    def test_db_path_no_matching_disk_filtered(self, tmp_path: Path) -> None:
        """When item.category_id is not in any disk's categories, row is dropped."""
        from personalscraper.maintenance.rescraper import _collect_rescrape_candidates

        config = self._make_config(tmp_path)
        media_dir = tmp_path / "disk1" / "films" / "Movie (2024)"
        media_dir.mkdir(parents=True)
        item_row = MagicMock()
        item_row.kind = "movie"
        item_row.category_id = "unknown_category"

        with patch(
            "personalscraper.indexer.repos.item_repo.find_items_needing_rescrape",
            return_value=[(item_row, str(tmp_path / "disk1"), "films/Movie (2024)")],
        ):
            result = _collect_rescrape_candidates(config, MagicMock(), None, None)
        assert result == []

    def test_db_path_category_filter_drops(self, tmp_path: Path) -> None:
        """Category filter mismatch should drop the candidate."""
        from personalscraper.maintenance.rescraper import _collect_rescrape_candidates

        config = self._make_config(tmp_path)
        media_dir = tmp_path / "disk1" / "films" / "Movie (2024)"
        media_dir.mkdir(parents=True)

        item_row = MagicMock()
        item_row.kind = "movie"
        item_row.category_id = "movies"

        with patch(
            "personalscraper.indexer.repos.item_repo.find_items_needing_rescrape",
            return_value=[(item_row, str(tmp_path / "disk1"), "films/Movie (2024)")],
        ):
            result = _collect_rescrape_candidates(config, MagicMock(), None, "other_cat")
        assert result == []

    @staticmethod
    def _frozen_disk_config(tmp_path: Path) -> Config:
        """Build a two-disk Config whose second disk is frozen to audiobooks.

        The second disk takes no new media but still holds series whose new
        episodes land there, as Medias2 does in production.

        Args:
            tmp_path: pytest tmp_path fixture.

        Returns:
            A populated Config instance.
        """
        return Config(
            paths=PathConfig(
                torrent_complete_dir=tmp_path / "complete",
                staging_dir=tmp_path / "staging",
                data_dir=tmp_path / ".data",
            ),
            disks=[
                DiskConfig(id="medias1", path=tmp_path / "medias1", categories=["tv_shows"]),
                DiskConfig(id="medias2", path=tmp_path / "medias2", categories=["audiobooks"]),
            ],
            categories={
                "tv_shows": CategoryConfig(folder_name="series"),
                "audiobooks": CategoryConfig(folder_name="audiobooks"),
            },
            staging_dirs=CANONICAL_STAGING_DIRS,
            scraper=ScraperConfig(),
        )

    def test_db_path_takes_the_disk_from_the_dispatch_attribute(self, tmp_path: Path) -> None:
        """A show on the frozen disk is labelled with that disk and kept by its --disk filter.

        Mapping the disk by category put it on the first disk accepting its
        category: a plain run mislabelled it and ``--disk medias2`` dropped it.
        """
        from personalscraper.indexer.schema import ItemAttributeRow
        from personalscraper.maintenance.rescraper import _collect_rescrape_candidates

        config = self._frozen_disk_config(tmp_path)
        media_dir = tmp_path / "medias2" / "series" / "Show (2020)"
        media_dir.mkdir(parents=True)
        item_row = MagicMock()
        item_row.id = 7
        item_row.kind = "show"
        item_row.category_id = "tv_shows"

        with (
            patch(
                "personalscraper.indexer.repos.item_repo.find_items_needing_rescrape",
                return_value=[(item_row, str(tmp_path / "medias2"), "series/Show (2020)")],
            ),
            patch(
                "personalscraper.indexer.repos.item_repo.get_attr",
                return_value=ItemAttributeRow(item_id=7, key="dispatch_disk", value="medias2"),
            ),
        ):
            plain = _collect_rescrape_candidates(config, MagicMock(), None, None)
            filtered = _collect_rescrape_candidates(config, MagicMock(), "medias2", None)
            other = _collect_rescrape_candidates(config, MagicMock(), "medias1", None)

        assert [(path, disk_id) for path, _t, disk_id, _c, _e in plain] == [(media_dir, "medias2")]
        assert [(path, disk_id) for path, _t, disk_id, _c, _e in filtered] == [(media_dir, "medias2")]
        assert other == []

    def test_walk_reaches_a_category_folder_the_disk_does_not_accept(self, tmp_path: Path) -> None:
        """The filesystem walk finds the series of a disk frozen to audiobooks."""
        from personalscraper.maintenance.rescraper import _collect_rescrape_candidates

        config = self._frozen_disk_config(tmp_path)
        (tmp_path / "medias1").mkdir()
        (tmp_path / "medias2" / "series" / "Show (2020)").mkdir(parents=True)
        (tmp_path / "medias2" / "audiobooks" / "Book").mkdir(parents=True)

        candidates = _collect_rescrape_candidates(config, None, "medias2", None)

        assert [(path.name, media_type, disk_id, cat_id) for path, media_type, disk_id, cat_id, _e in candidates] == [
            ("Show (2020)", "tvshow", "medias2", "tv_shows")
        ]


class TestRescrapeLibraryOrchestrator:
    """End-to-end orchestrator tests for rescrape_library, using mocked components."""

    def _config(self, tmp_path: Path) -> Config:
        """Build a Config used across orchestrator tests."""
        return Config(
            paths=PathConfig(
                torrent_complete_dir=tmp_path / "complete",
                staging_dir=tmp_path / "staging",
                data_dir=tmp_path / ".data",
            ),
            disks=[DiskConfig(id="disk1", path=tmp_path / "disk1", categories=["movies"])],
            categories={"movies": CategoryConfig(folder_name="films")},
            staging_dirs=CANONICAL_STAGING_DIRS,
            scraper=ScraperConfig(),
        )

    def test_max_items_caps_processing(self, tmp_path: Path) -> None:
        """max_items should stop the loop after N candidates."""
        from personalscraper.maintenance.rescraper import rescrape_library

        movie1 = tmp_path / "Movie A (2024)"
        movie1.mkdir()
        movie2 = tmp_path / "Movie B (2024)"
        movie2.mkdir()

        cands = [
            (movie1, "movie", "disk1", "movies", None),
            (movie2, "movie", "disk1", "movies", None),
        ]

        with (
            patch(
                "personalscraper.maintenance.rescraper._collect_rescrape_candidates",
                return_value=cands,
            ),
            patch("personalscraper.maintenance.rescraper._rescrape_item", return_value=None) as ri,
            patch("personalscraper.scraper.nfo_generator.NFOGenerator"),
            patch("personalscraper.scraper.artwork.ArtworkDownloader"),
        ):
            result = rescrape_library(
                self._config(tmp_path),
                max_items=1,
                dry_run=True,
                event_bus=EventBus(),
                registry=_mock_registry(tmdb=MagicMock(), tvdb=MagicMock()),
            )

        assert ri.call_count == 1
        assert result.fixed_count == 0  # all None → not tracked

    def test_action_with_errors_increments_error_count(self, tmp_path: Path) -> None:
        """RescrapeAction with non-empty errors should bump error_count."""
        from personalscraper.maintenance.rescraper import RescrapeAction, rescrape_library

        movie = tmp_path / "Movie (2024)"
        movie.mkdir()
        cands = [(movie, "movie", "disk1", "movies", None)]
        action = RescrapeAction(
            path=str(movie),
            title="Movie",
            media_type="movie",
            disk="disk1",
            category="movies",
            actions_taken=[],
            actions_skipped=[],
            errors=["NFO generation failed"],
            tmdb_id="42",
            id_source="api_match",
            match_confidence=0.9,
            rescraped_at="2024-01-01T00:00:00+00:00",
        )

        with (
            patch(
                "personalscraper.maintenance.rescraper._collect_rescrape_candidates",
                return_value=cands,
            ),
            patch("personalscraper.maintenance.rescraper._rescrape_item", return_value=action),
            patch("personalscraper.scraper.nfo_generator.NFOGenerator"),
            patch("personalscraper.scraper.artwork.ArtworkDownloader"),
        ):
            result = rescrape_library(
                self._config(tmp_path),
                dry_run=True,
                event_bus=EventBus(),
                registry=_mock_registry(tmdb=MagicMock(), tvdb=MagicMock()),
            )

        assert result.error_count == 1
        assert result.fixed_count == 0

    def test_action_with_skipped_increments_skipped_count(self, tmp_path: Path) -> None:
        """RescrapeAction with actions_skipped should bump skipped_count."""
        from personalscraper.maintenance.rescraper import SKIP_NO_MATCH, RescrapeAction, rescrape_library

        movie = tmp_path / "Movie (2024)"
        movie.mkdir()
        cands = [(movie, "movie", "disk1", "movies", None)]
        action = RescrapeAction(
            path=str(movie),
            title="Movie",
            media_type="movie",
            disk="disk1",
            category="movies",
            actions_taken=[],
            actions_skipped=[SKIP_NO_MATCH],
            errors=[],
            tmdb_id=None,
            id_source=None,
            match_confidence=None,
            rescraped_at="2024-01-01T00:00:00+00:00",
        )

        with (
            patch(
                "personalscraper.maintenance.rescraper._collect_rescrape_candidates",
                return_value=cands,
            ),
            patch("personalscraper.maintenance.rescraper._rescrape_item", return_value=action),
            patch("personalscraper.scraper.nfo_generator.NFOGenerator"),
            patch("personalscraper.scraper.artwork.ArtworkDownloader"),
        ):
            result = rescrape_library(
                self._config(tmp_path),
                dry_run=True,
                event_bus=EventBus(),
                registry=_mock_registry(tmdb=MagicMock(), tvdb=MagicMock()),
            )

        assert result.skipped_count == 1

    def test_action_success_increments_fixed_count(self, tmp_path: Path) -> None:
        """RescrapeAction with actions_taken and no errors bumps fixed_count."""
        from personalscraper.maintenance.rescraper import ACTION_NFO_REGENERATED, RescrapeAction, rescrape_library

        movie = tmp_path / "Movie (2024)"
        movie.mkdir()
        cands = [(movie, "movie", "disk1", "movies", None)]
        action = RescrapeAction(
            path=str(movie),
            title="Movie",
            media_type="movie",
            disk="disk1",
            category="movies",
            actions_taken=[ACTION_NFO_REGENERATED],
            actions_skipped=[],
            errors=[],
            tmdb_id="42",
            id_source="api_match",
            match_confidence=0.9,
            rescraped_at="2024-01-01T00:00:00+00:00",
        )

        with (
            patch(
                "personalscraper.maintenance.rescraper._collect_rescrape_candidates",
                return_value=cands,
            ),
            patch("personalscraper.maintenance.rescraper._rescrape_item", return_value=action),
            patch("personalscraper.scraper.nfo_generator.NFOGenerator"),
            patch("personalscraper.scraper.artwork.ArtworkDownloader"),
        ):
            result = rescrape_library(
                self._config(tmp_path),
                dry_run=True,
                event_bus=EventBus(),
                registry=_mock_registry(tmdb=MagicMock(), tvdb=MagicMock()),
            )

        assert result.fixed_count == 1
        assert result.error_count == 0
        assert result.skipped_count == 0
        assert len(result.items) == 1

    def test_unhandled_exception_recorded_as_error(self, tmp_path: Path) -> None:
        """An exception inside _rescrape_item should be caught and recorded."""
        from personalscraper.maintenance.rescraper import rescrape_library

        movie = tmp_path / "Movie (2024)"
        movie.mkdir()
        cands = [(movie, "movie", "disk1", "movies", None)]

        with (
            patch(
                "personalscraper.maintenance.rescraper._collect_rescrape_candidates",
                return_value=cands,
            ),
            patch(
                "personalscraper.maintenance.rescraper._rescrape_item",
                side_effect=RuntimeError("crash"),
            ),
            patch("personalscraper.scraper.nfo_generator.NFOGenerator"),
            patch("personalscraper.scraper.artwork.ArtworkDownloader"),
        ):
            result = rescrape_library(
                self._config(tmp_path),
                dry_run=True,
                event_bus=EventBus(),
                registry=_mock_registry(tmdb=MagicMock(), tvdb=MagicMock()),
            )

        assert result.error_count == 1
        assert len(result.items) == 1
        assert "crash" in result.items[0].errors[0]

    def test_action_none_not_tracked(self, tmp_path: Path) -> None:
        """When _rescrape_item returns None (already OK), nothing is appended."""
        from personalscraper.maintenance.rescraper import rescrape_library

        movie = tmp_path / "Movie (2024)"
        movie.mkdir()
        cands = [(movie, "movie", "disk1", "movies", None)]

        with (
            patch(
                "personalscraper.maintenance.rescraper._collect_rescrape_candidates",
                return_value=cands,
            ),
            patch("personalscraper.maintenance.rescraper._rescrape_item", return_value=None),
            patch("personalscraper.scraper.nfo_generator.NFOGenerator"),
            patch("personalscraper.scraper.artwork.ArtworkDownloader"),
        ):
            result = rescrape_library(
                self._config(tmp_path),
                dry_run=True,
                event_bus=EventBus(),
                registry=_mock_registry(tmdb=MagicMock(), tvdb=MagicMock()),
            )

        assert result.fixed_count == 0
        assert result.skipped_count == 0
        assert result.error_count == 0
        assert result.items == []


class TestRescrapeAction:
    """Tests for RescrapeAction model."""

    def test_valid_action(self) -> None:
        """Action with valid fields should work."""
        from personalscraper.maintenance.rescraper import ACTION_NFO_REGENERATED, RescrapeAction

        action = RescrapeAction(
            path="/tmp/Movie (2024)",
            title="Movie",
            media_type="movie",
            disk="Disk1",
            category="films",
            actions_taken=[ACTION_NFO_REGENERATED],
            actions_skipped=[],
            errors=[],
            tmdb_id="123",
            id_source="nfo",
            match_confidence=None,
            rescraped_at="2026-04-17T12:00:00",
        )
        assert action.tmdb_id == "123"
        assert action.id_source == "nfo"

    def test_invalid_media_type_raises(self) -> None:
        """Invalid media_type should raise ValueError."""
        import pytest

        from personalscraper.maintenance.rescraper import RescrapeAction

        with pytest.raises(ValueError, match="media_type"):
            RescrapeAction(
                path="/tmp/X",
                title="X",
                media_type="audiobook",
                disk="Disk1",
                category="films",
                actions_taken=["test"],
                actions_skipped=[],
                errors=[],
                tmdb_id=None,
                id_source=None,
                match_confidence=None,
            )

    def test_confidence_out_of_range_raises(self) -> None:
        """Confidence > 1.0 should raise ValueError."""
        import pytest

        from personalscraper.maintenance.rescraper import RescrapeAction

        with pytest.raises(ValueError, match="match_confidence"):
            RescrapeAction(
                path="/tmp/X",
                title="X",
                media_type="movie",
                disk="Disk1",
                category="films",
                actions_taken=["test"],
                actions_skipped=[],
                errors=[],
                tmdb_id="1",
                id_source="api_match",
                match_confidence=95.0,
            )

    def test_no_tmdb_clears_confidence(self) -> None:
        """If tmdb_id is None, confidence should be cleared."""
        from personalscraper.maintenance.rescraper import SKIP_NO_MATCH, RescrapeAction

        action = RescrapeAction(
            path="/tmp/X",
            title="X",
            media_type="movie",
            disk="Disk1",
            category="films",
            actions_taken=[],
            actions_skipped=[SKIP_NO_MATCH],
            errors=[],
            tmdb_id=None,
            id_source=None,
            match_confidence=0.5,
        )
        assert action.match_confidence is None

    def test_artwork_action_constant(self) -> None:
        """ACTION_ARTWORK_DOWNLOADED and ACTION_EPISODES_RENAMED should be usable."""
        from personalscraper.maintenance.rescraper import (
            ACTION_ARTWORK_DOWNLOADED,
            ACTION_EPISODES_RENAMED,
            RescrapeAction,
        )

        action = RescrapeAction(
            path="/tmp/X",
            title="X",
            media_type="tvshow",
            disk="Disk1",
            category="series",
            actions_taken=[ACTION_ARTWORK_DOWNLOADED, ACTION_EPISODES_RENAMED],
            actions_skipped=[],
            errors=[],
            tmdb_id="1",
            id_source="nfo",
            match_confidence=None,
        )
        assert ACTION_ARTWORK_DOWNLOADED in action.actions_taken
        assert ACTION_EPISODES_RENAMED in action.actions_taken

    def test_invalid_id_source_raises(self) -> None:
        """Invalid id_source should raise ValueError."""
        import pytest

        from personalscraper.maintenance.rescraper import RescrapeAction

        with pytest.raises(ValueError, match="id_source"):
            RescrapeAction(
                path="/tmp/X",
                title="X",
                media_type="movie",
                disk="Disk1",
                category="films",
                actions_taken=[],
                actions_skipped=[],
                errors=[],
                tmdb_id="1",
                id_source="api",
                match_confidence=0.9,
            )

    def test_none_id_source_accepted(self) -> None:
        """id_source=None should be accepted."""
        from personalscraper.maintenance.rescraper import SKIP_NO_MATCH, RescrapeAction

        action = RescrapeAction(
            path="/tmp/X",
            title="X",
            media_type="movie",
            disk="Disk1",
            category="films",
            actions_taken=[],
            actions_skipped=[SKIP_NO_MATCH],
            errors=[],
            tmdb_id=None,
            id_source=None,
            match_confidence=None,
        )
        assert action.id_source is None


class TestLibraryRescrapeResult:
    """Tests for LibraryRescrapeResult container."""

    def test_valid_result(self) -> None:
        """Result with valid fields."""
        from personalscraper.maintenance.rescraper import LibraryRescrapeResult

        result = LibraryRescrapeResult(
            rescraped_at="2026-04-17T12:00:00",
            disk_filter=None,
            category_filter=None,
            only_filter=None,
            dry_run=True,
            fixed_count=0,
            skipped_count=0,
            error_count=0,
        )
        assert result.dry_run is True

    def test_invalid_only_filter_raises(self) -> None:
        """Invalid only_filter should raise ValueError."""
        import pytest

        from personalscraper.maintenance.rescraper import LibraryRescrapeResult

        with pytest.raises(ValueError, match="only_filter"):
            LibraryRescrapeResult(
                rescraped_at="2026-04-17T12:00:00",
                disk_filter=None,
                category_filter=None,
                only_filter="invalid",
                dry_run=True,
                fixed_count=0,
                skipped_count=0,
                error_count=0,
            )

    def test_valid_only_filters(self) -> None:
        """Valid only_filter values should be accepted."""
        from personalscraper.maintenance.rescraper import LibraryRescrapeResult

        for val in ("nfo", "artwork", "episodes"):
            result = LibraryRescrapeResult(
                rescraped_at="2026-04-17T12:00:00",
                disk_filter=None,
                category_filter=None,
                only_filter=val,
                dry_run=False,
                fixed_count=0,
                skipped_count=0,
                error_count=0,
            )
            assert result.only_filter == val


class TestCollectRescrapeCandidatesItemId:
    """Tests for the item_id fast-path in _collect_rescrape_candidates."""

    def _make_config(self, tmp_path: Path) -> Config:
        """Build a minimal Config with one disk/category.

        Args:
            tmp_path: pytest tmp_path fixture.

        Returns:
            A populated Config instance.
        """
        return Config(
            paths=PathConfig(
                torrent_complete_dir=tmp_path / "complete",
                staging_dir=tmp_path / "staging",
                data_dir=tmp_path / ".data",
            ),
            disks=[DiskConfig(id="disk1", path=tmp_path / "disk1", categories=["movies"])],
            categories={"movies": CategoryConfig(folder_name="films")},
            staging_dirs=CANONICAL_STAGING_DIRS,
            scraper=ScraperConfig(),
        )

    def test_collect_candidates_item_id_returns_single_candidate(self, tmp_path: Path) -> None:
        """item_id fast-path returns exactly one candidate and bypasses find_items_needing_rescrape.

        A valid item with nfo_status='valid' must still be returned when item_id
        is supplied — the predicate is bypassed entirely so force-rescrape works.
        find_items_needing_rescrape must NOT be called.
        """
        from personalscraper.maintenance.rescraper import _collect_rescrape_candidates

        config = self._make_config(tmp_path)
        media_dir = tmp_path / "disk1" / "films" / "Movie (2024)"
        media_dir.mkdir(parents=True)

        item_row = MagicMock()
        item_row.kind = "movie"
        item_row.category_id = "movies"
        item_row.nfo_status = "valid"

        attr_disk = MagicMock()
        attr_disk.value = "disk1"

        attr_path = MagicMock()
        attr_path.value = str(media_dir)

        def _get_attr_side_effect(conn, item_id, key):
            if key == "dispatch_disk":
                return attr_disk
            if key == "dispatch_path":
                return attr_path
            return None

        with (
            patch(
                "personalscraper.indexer.repos.item_repo.get_by_id",
                return_value=item_row,
            ) as mock_get_by_id,
            patch(
                "personalscraper.indexer.repos.item_repo.get_attr",
                side_effect=_get_attr_side_effect,
            ),
            patch(
                "personalscraper.indexer.repos.item_repo.find_items_needing_rescrape",
            ) as mock_find,
        ):
            result = _collect_rescrape_candidates(config, MagicMock(), None, None, item_id=42)

        assert len(result) == 1
        path, media_type, disk_id, cat_id, _eids = result[0]
        assert path == media_dir
        assert media_type == "movie"
        assert disk_id == "disk1"
        assert cat_id == "movies"
        mock_get_by_id.assert_called_once()
        mock_find.assert_not_called()

    def test_collect_candidates_item_id_missing_item(self, tmp_path: Path) -> None:
        """When get_by_id returns None, the fast-path returns an empty list.

        A warning must be logged; no exception must propagate.
        """
        from personalscraper.maintenance.rescraper import _collect_rescrape_candidates

        config = self._make_config(tmp_path)

        with patch(
            "personalscraper.indexer.repos.item_repo.get_by_id",
            return_value=None,
        ):
            result = _collect_rescrape_candidates(config, MagicMock(), None, None, item_id=99)

        assert result == []

    def test_collect_candidates_item_id_mutual_exclusion(self, tmp_path: Path) -> None:
        """Combining item_id with disk_filter must raise ValueError immediately."""
        import pytest

        from personalscraper.maintenance.rescraper import _collect_rescrape_candidates

        config = self._make_config(tmp_path)

        with pytest.raises(ValueError, match="item_id"):
            _collect_rescrape_candidates(config, MagicMock(), "disk1", None, item_id=42)


class TestRescrapeLibraryItemIdThreading:
    """Tests that rescrape_library properly threads item_id through to _collect_rescrape_candidates."""

    def _config(self, tmp_path: Path) -> Config:
        """Build a minimal Config for threading tests.

        Args:
            tmp_path: pytest tmp_path fixture.

        Returns:
            A populated Config instance.
        """
        return Config(
            paths=PathConfig(
                torrent_complete_dir=tmp_path / "complete",
                staging_dir=tmp_path / "staging",
                data_dir=tmp_path / ".data",
            ),
            disks=[DiskConfig(id="disk1", path=tmp_path / "disk1", categories=["movies"])],
            categories={"movies": CategoryConfig(folder_name="films")},
            staging_dirs=CANONICAL_STAGING_DIRS,
            scraper=ScraperConfig(),
        )

    def test_rescrape_library_item_id_threads_through(self, tmp_path: Path) -> None:
        """rescrape_library must forward item_id to _collect_rescrape_candidates.

        Spy on _collect_rescrape_candidates and assert it is called with
        item_id=42.  The spy returns an empty list so the processing loop is a
        no-op — the assertion is solely about argument forwarding.
        """
        from personalscraper.maintenance.rescraper import rescrape_library

        with (
            patch(
                "personalscraper.maintenance.rescraper._collect_rescrape_candidates",
                return_value=[],
            ) as mock_collect,
            patch("personalscraper.scraper.nfo_generator.NFOGenerator"),
            patch("personalscraper.scraper.artwork.ArtworkDownloader"),
        ):
            rescrape_library(
                self._config(tmp_path),
                item_id=42,
                dry_run=True,
                event_bus=EventBus(),
                registry=_mock_registry(tmdb=MagicMock(), tvdb=MagicMock()),
            )

        mock_collect.assert_called_once()
        _call_kwargs = mock_collect.call_args
        # item_id must have been forwarded — check keyword or positional
        assert _call_kwargs.kwargs.get("item_id") == 42 or (len(_call_kwargs.args) >= 5 and _call_kwargs.args[4] == 42)

    def _conforming_movie(self, tmp_path: Path) -> Path:
        """Create a movie folder the detectors find whole: video, complete NFO and images.

        Args:
            tmp_path: pytest tmp_path fixture.

        Returns:
            Path to the prepared movie directory.
        """
        movie = tmp_path / "Movie (2024)"
        movie.mkdir()
        (movie / "Movie.mkv").write_bytes(b"\x00" * 1000)
        (movie / "Movie.nfo").write_text('<movie><uniqueid type="tmdb">42</uniqueid></movie>')
        (movie / "Movie-poster.jpg").write_bytes(jpeg())
        (movie / "Movie-fanart.jpg").write_bytes(jpeg())
        return movie

    def _run_item(
        self, tmp_path: Path, movie: Path, *, only: str | None, item_id: int | None = 1
    ) -> tuple[object, MagicMock]:
        """Rescrape *movie* live as one targeted item, its NFO writer and TMDB mocked.

        Args:
            tmp_path: pytest tmp_path fixture.
            movie: The movie folder the item resolves to.
            only: The ``only`` filter forwarded to ``rescrape_library``.
            item_id: The targeted item, or ``None`` for a library-wide run.

        Returns:
            The run's result and the mocked NFO generator instance.
        """
        from personalscraper.maintenance.rescraper import rescrape_library

        tmdb = create_autospec(TMDBClient, instance=True)
        tmdb.get_movie.return_value = {"id": 42, "title": "Movie", "release_date": "2024-01-01"}
        with (
            patch(
                "personalscraper.maintenance.rescraper._collect_rescrape_candidates",
                return_value=[(movie, "movie", "disk1", "movies", None)],
            ),
            patch("personalscraper.scraper.nfo_generator.NFOGenerator") as nfo_cls,
            patch("personalscraper.scraper.artwork.ArtworkDownloader"),
            patch("personalscraper.scraper.mediainfo.extract_stream_info", return_value=None),
        ):
            nfo_cls.return_value.generate_movie_nfo.return_value = "<movie/>"
            result = rescrape_library(
                self._config(tmp_path),
                item_id=item_id,
                only=only,
                dry_run=False,
                event_bus=EventBus(),
                registry=_mock_registry(tmdb=tmdb, tvdb=MagicMock()),
            )
        return result, nfo_cls.return_value

    def test_item_id_regenerates_a_conforming_nfo(self, tmp_path: Path) -> None:
        """A targeted item is rescraped even when its folder already conforms.

        The item-id path asks the providers again: the NFO is rewritten and the item
        counted fixed. Before, the folder detectors found nothing to repair, the item
        was dropped as « already OK » and the run reported success with total 0.
        """
        from personalscraper.maintenance.rescraper import ACTION_NFO_REGENERATED

        result, nfo_gen = self._run_item(tmp_path, self._conforming_movie(tmp_path), only=None)

        assert (result.fixed_count, result.skipped_count, result.error_count) == (1, 0, 0)
        assert result.items[0].actions_taken == [ACTION_NFO_REGENERATED]
        nfo_gen.write_nfo.assert_called_once()

    def test_item_id_with_nothing_to_do_is_counted_skipped(self, tmp_path: Path) -> None:
        """A targeted item the ``only`` filter leaves nothing to do is named, never dropped.

        ``only="artwork"`` keeps the image detector, and every image is there: the item
        is reported skipped as already conforming, so the run's total is never 0 for
        the one item it was given.
        """
        from personalscraper.maintenance.rescraper import SKIP_ALREADY_OK

        result, nfo_gen = self._run_item(tmp_path, self._conforming_movie(tmp_path), only="artwork")

        assert (result.fixed_count, result.skipped_count, result.error_count) == (0, 1, 0)
        assert result.items[0].actions_skipped == [SKIP_ALREADY_OK]
        nfo_gen.write_nfo.assert_not_called()

    def test_library_wide_run_skips_a_conforming_movie(self, tmp_path: Path) -> None:
        """Without ``item_id`` a conforming folder is left alone, its NFO never rewritten.

        Only the targeted path forces a rescrape; a library-wide run that forced every
        folder would rewrite each conforming NFO.
        """
        result, nfo_gen = self._run_item(tmp_path, self._conforming_movie(tmp_path), only=None, item_id=None)

        assert result.fixed_count == 0
        nfo_gen.write_nfo.assert_not_called()


class TestArtworkTruthfulness:
    """`artwork_downloaded` must reflect files actually written (2026-07-15).

    Live incident: a legacy NFO carried a wrong tmdb id (New Girl → Rabe Rudi,
    a show with zero artwork on TMDB). The downloader returned an empty list,
    yet the rescraper still recorded ``artwork_downloaded`` and the report
    claimed ``Fixed: 1`` — a silent false success that poisons the §2
    « Posters récupérés » maintenance counter.
    """

    def _run_live(self, tmp_path: Path, downloaded: list[Path]):
        """Run a live (non-dry) needs-artwork rescrape with a stubbed downloader."""
        from personalscraper.maintenance.rescraper import _rescrape_item
        from personalscraper.naming_patterns import NamingPatterns

        movie = tmp_path / "Movie (2024)"
        movie.mkdir()
        (movie / "Movie.mkv").write_bytes(b"\x00" * 1000)
        (movie / "Movie.nfo").write_text('<movie><uniqueid type="tmdb">123</uniqueid></movie>')
        # Valid NFO, no poster → needs_artwork only.

        mock_artwork = MagicMock()
        mock_artwork.download_movie_artwork.return_value = downloaded

        with patch(
            "personalscraper.scraper._movie_convert._coerce_to_movie_data",
            return_value={"title": "Movie", "release_date": "2024-01-01"},
        ):
            return _rescrape_item(
                media_dir=movie,
                media_type="movie",
                disk="Disk1",
                category="films",
                title="Movie",
                year=2024,
                registry=_mock_registry(tmdb=MagicMock(), tvdb=MagicMock()),
                nfo_gen=MagicMock(),
                artwork_dl=mock_artwork,
                patterns=NamingPatterns(),
                only="artwork",
                interactive=False,
                dry_run=False,
            )

    def test_empty_download_is_not_a_success(self, tmp_path: Path) -> None:
        """Downloader wrote nothing → no artwork_downloaded action, an error instead."""
        from personalscraper.maintenance.rescraper import ACTION_ARTWORK_DOWNLOADED

        result = self._run_live(tmp_path, downloaded=[])

        assert result is not None
        assert ACTION_ARTWORK_DOWNLOADED not in result.actions_taken, (
            "an empty download must not be reported as artwork_downloaded"
        )
        assert result.errors, "the report must surface WHY no artwork landed"

    def test_real_download_still_counts(self, tmp_path: Path) -> None:
        """Downloader wrote a poster → artwork_downloaded recorded, no error."""
        from personalscraper.maintenance.rescraper import ACTION_ARTWORK_DOWNLOADED

        result = self._run_live(tmp_path, downloaded=[tmp_path / "Movie (2024)" / "Movie-poster.jpg"])

        assert result is not None
        assert ACTION_ARTWORK_DOWNLOADED in result.actions_taken
        assert result.errors == []


# ---------------------------------------------------------------------------
# Regression — indexer id families honoured when the NFO is absent
# (live incident 2026-07-17: item 3279 « Gone Girls » regenerated its
# tvshow.nfo WITHOUT the tvdb uniqueid because _resolve_tmdb_id fell back
# to an API title-match while the DB row carried the full id family.)
# ---------------------------------------------------------------------------


class TestResolveFromDbExternalIds:
    """_resolve_tmdb_id consults media_item.external_ids_json before the API."""

    _EIDS = (
        '{"tvdb": {"series_id": "459609", "episode_id": null},'
        ' "tmdb": {"series_id": "285084", "episode_id": null},'
        ' "imdb": {"series_id": "tt35629774", "episode_id": null}}'
    )

    def test_tvshow_prefers_db_tvdb_id_when_nfo_absent(self, tmp_path: Path) -> None:
        """No NFO on disk + DB ids → tvdb id with the ``db`` source, no API call."""
        from personalscraper.maintenance.rescraper import _resolve_tmdb_id

        registry = MagicMock()
        provider_id, id_source, confidence, source = _resolve_tmdb_id(
            tmp_path,
            "tvshow",
            "Gone Girls The Long Island Serial Killer",
            2025,
            registry,
            False,
            external_ids_json=self._EIDS,
        )
        assert (provider_id, id_source, source) == ("459609", "db", "tvdb")
        assert confidence is None
        registry.get.return_value.search.assert_not_called()

    def test_movie_uses_db_tmdb_id_when_nfo_absent(self, tmp_path: Path) -> None:
        """Movies read the tmdb family from the DB ids."""
        from personalscraper.maintenance.rescraper import _resolve_tmdb_id

        registry = MagicMock()
        provider_id, id_source, _confidence, source = _resolve_tmdb_id(
            tmp_path,
            "movie",
            "Some Movie",
            2024,
            registry,
            False,
            external_ids_json=self._EIDS,
        )
        assert (provider_id, id_source, source) == ("285084", "db", "tmdb")

    def test_malformed_json_falls_through_to_api(self, tmp_path: Path) -> None:
        """A corrupt external_ids_json never crashes — API title-match runs."""
        from personalscraper.maintenance.rescraper import _resolve_tmdb_id

        registry = MagicMock()
        registry.get.return_value = MagicMock()
        with patch(
            "personalscraper.maintenance.rescraper.match_movie",
            return_value=None,
        ):
            provider_id, _source, _conf, _prov = _resolve_tmdb_id(
                tmp_path,
                "movie",
                "Broken",
                2024,
                registry,
                False,
                external_ids_json="{not json",
            )
        assert provider_id is None


class TestInjectDbExternalIds:
    """_inject_db_external_ids merges DB families into the NFO data dict."""

    _EIDS = TestResolveFromDbExternalIds._EIDS

    def test_injects_missing_tvdb_and_imdb(self) -> None:
        """API data without tvdb/imdb gains both; existing keys are kept."""
        from personalscraper.maintenance.rescraper import _inject_db_external_ids

        data: dict = {"id": 285084, "external_ids": {}}
        _inject_db_external_ids(data, self._EIDS)
        assert data["external_ids"]["tvdb_id"] == "459609"
        assert data["external_ids"]["imdb_id"] == "tt35629774"

    def test_api_families_win_over_db(self) -> None:
        """A family already present in the API data is never overwritten."""
        from personalscraper.maintenance.rescraper import _inject_db_external_ids

        data: dict = {"external_ids": {"tvdb_id": "111"}}
        _inject_db_external_ids(data, self._EIDS)
        assert data["external_ids"]["tvdb_id"] == "111"

    def test_malformed_json_is_a_noop(self) -> None:
        """Corrupt JSON leaves the dict untouched (fail-soft)."""
        from personalscraper.maintenance.rescraper import _inject_db_external_ids

        data: dict = {"external_ids": {}}
        _inject_db_external_ids(data, "{broken")
        assert data["external_ids"] == {}

    def test_regenerated_tvshow_nfo_carries_all_families(self) -> None:
        """End-to-end: injected dict → generate_tvshow_nfo → tvdb default + all ids."""
        from personalscraper.maintenance.rescraper import _inject_db_external_ids
        from personalscraper.scraper.nfo_generator import NFOGenerator

        show: dict = {
            "id": 285084,
            "name": "Disparues : Le tueur de Long Island",
            "overview": "",
            "external_ids": {},
        }
        _inject_db_external_ids(show, self._EIDS)
        xml = NFOGenerator().generate_tvshow_nfo(show)
        # Attribute order follows the shared _write_uniqueids writer
        # (SCRAPER-05): type first, then the default flag.
        assert '<uniqueid type="tvdb" default="true">459609</uniqueid>' in xml
        assert 'type="tmdb">285084</uniqueid>' in xml
        assert 'type="imdb">tt35629774</uniqueid>' in xml


def test_episodes_needing_nfo_leaves_specials_out(tmp_path: Path) -> None:
    """Season 0 videos are never repaired (no season is fetched for them): not listed to repair."""
    from personalscraper.maintenance.rescraper import _episodes_needing_nfo
    from personalscraper.naming_patterns import PATTERNS

    show = tmp_path / "Show (2008)"
    specials_dir = show / PATTERNS.format("season_dir", Season=0)
    season_dir = show / PATTERNS.format("season_dir", Season=1)
    specials_dir.mkdir(parents=True)
    season_dir.mkdir()
    special = specials_dir / "Show - S00E01 - Special.mkv"
    regular = season_dir / "Show - S01E01 - One.mkv"
    special.write_bytes(b"x")
    regular.write_bytes(b"x")

    assert _episodes_needing_nfo(show) == [regular]


class TestRescrapeKeepsTheEpisodeNfoItWrites:
    """An episode renamed by the rescrape keeps the NFO the same rescrape writes for it."""

    def test_renamed_episode_ends_with_its_nfo(self, tmp_path: Path) -> None:
        """A drifted ``Show.S01E01.mkv`` is renamed, and its NFO sits beside the renamed file."""
        from personalscraper.maintenance.rescraper import _rescrape_item
        from personalscraper.naming_patterns import NamingPatterns

        show = tmp_path / "Show (2024)"
        season = show / "Saison 01"
        season.mkdir(parents=True)
        (season / "Show.S01E01.1080p.mkv").write_bytes(b"\x00" * 1000)
        # A file with no episode marker: the rescrape renames the season's episodes.
        (season / "Show.Bonus.mkv").write_bytes(b"\x00" * 500)
        (show / "tvshow.nfo").write_text("<tvshow/>")
        (show / "poster.jpg").write_bytes(jpeg())

        nfo_gen = MagicMock()
        nfo_gen.generate_episode_nfo.return_value = "<episodedetails><title>Pilot</title></episodedetails>"
        nfo_gen.write_nfo.side_effect = lambda xml, path: Path(path).write_text(xml)
        nfo_gen._extract_fr_rating.return_value = ""
        nfo_gen.generate_tvshow_nfo.return_value = "<tvshow/>"

        with (
            patch(
                "personalscraper.maintenance.rescraper._resolve_tmdb_id",
                return_value=("42", "nfo", 1.0, "tmdb"),
            ),
            patch(
                "personalscraper.scraper._tvdb_convert.fetch_show_data",
                return_value=({"name": "Show", "first_air_date": "2024-01-01", "networks": []}, None),
            ),
            patch(
                "personalscraper.maintenance.rescraper._fetch_episodes",
                return_value={(1, 1): {"title": "Pilot", "still_path": ""}},
            ),
            patch("personalscraper.scraper.mediainfo.extract_stream_info", return_value=None),
        ):
            result = _rescrape_item(
                media_dir=show,
                media_type="tvshow",
                disk="Disk1",
                category="tv_shows",
                title="Show",
                year=2024,
                registry=_mock_registry(tmdb=MagicMock(), tvdb=MagicMock()),
                nfo_gen=nfo_gen,
                artwork_dl=MagicMock(),
                patterns=NamingPatterns(),
                only=None,
                interactive=False,
                dry_run=False,
            )

        assert result is not None
        assert result.errors == []
        assert (season / "S01E01 - Pilot.mkv").exists()
        assert (season / "S01E01 - Pilot.nfo").read_text() == "<episodedetails><title>Pilot</title></episodedetails>"

    def test_renamed_episode_keeps_what_its_nfo_held(self, tmp_path: Path) -> None:
        """The rename deleted the old sidecars, and the new NFO knew no synopsis, air date nor watched state."""
        from personalscraper.maintenance.rescraper import _rescrape_item
        from personalscraper.naming_patterns import NamingPatterns
        from personalscraper.scraper.nfo_generator import NFOGenerator
        from tests._destruction_journal import RecordingJournal

        show = tmp_path / "Show (2024)"
        season = show / "Saison 01"
        season.mkdir(parents=True)
        (season / "Show.S01E01.1080p.mkv").write_bytes(b"\x00" * 1000)
        (season / "Show.S01E01.1080p.nfo").write_text(
            "<episodedetails><title>Old</title><season>1</season><episode>1</episode><plot>Held.</plot>"
            "<aired>2024-01-05</aired><watched>true</watched></episodedetails>"
        )
        (season / "Show.S01E01.1080p-thumb.jpg").write_bytes(b"still")
        (season / "Show.Bonus.mkv").write_bytes(b"\x00" * 500)
        (show / "tvshow.nfo").write_text("<tvshow/>")
        (show / "poster.jpg").write_bytes(jpeg())
        journal = RecordingJournal()

        with (
            patch("personalscraper.maintenance.rescraper._resolve_tmdb_id", return_value=("42", "nfo", 1.0, "tmdb")),
            patch(
                "personalscraper.scraper._tvdb_convert.fetch_show_data",
                return_value=({"name": "Show", "first_air_date": "2024-01-01", "networks": []}, None),
            ),
            patch(
                "personalscraper.maintenance.rescraper._fetch_episodes",
                return_value={(1, 1): {"title": "Pilot", "still_path": ""}},
            ),
            patch("personalscraper.scraper.mediainfo.extract_stream_info", return_value=None),
        ):
            result = _rescrape_item(
                media_dir=show,
                media_type="tvshow",
                disk="Disk1",
                category="tv_shows",
                title="Show",
                year=2024,
                registry=_mock_registry(tmdb=MagicMock(), tvdb=MagicMock()),
                nfo_gen=NFOGenerator(),
                artwork_dl=MagicMock(),
                patterns=NamingPatterns(),
                only=None,
                interactive=False,
                dry_run=False,
                journal=journal,
            )

        assert result is not None
        assert result.errors == []
        written = ET.parse(season / "S01E01 - Pilot.nfo").getroot()
        said = {tag: written.findtext(tag) for tag in ("title", "plot", "aired", "watched")}
        assert said == {"title": "Pilot", "plot": "Held.", "aired": "2024-01-05", "watched": "true"}
        assert (season / "S01E01 - Pilot-thumb.jpg").read_bytes() == b"still"
        assert not (season / "Show.S01E01.1080p.nfo").exists()

    def test_an_episode_whose_nfo_cannot_be_copied_stays_whole(self, tmp_path: Path) -> None:
        """The video moved first: its subtitles and its NFO were left behind, and the next episode was not renamed."""
        from personalscraper.maintenance.rescraper import _rescrape_episodes
        from personalscraper.naming_patterns import NamingPatterns

        show = tmp_path / "Show (2024)"
        season = show / "Saison 01"
        season.mkdir(parents=True)
        for number in (1, 2):
            (season / f"Show.S01E0{number}.mkv").write_bytes(b"\x00" * 1000)
            (season / f"Show.S01E0{number}.fr.srt").write_text("subtitles")
            (season / f"Show.S01E0{number}.nfo").write_text(f"<episodedetails><plot>{number}</plot></episodedetails>")
        (season / "Show.S01E01-thumb.jpg").write_bytes(b"still")

        def copy(source: Path, dest: Path) -> None:
            """Copy as ``shutil`` does; the first episode's thumbnail is cut on the way."""
            dest.write_bytes(source.read_bytes()[:2])
            if source.name == "Show.S01E01-thumb.jpg":
                raise OSError(5, "Input/output error", str(source))
            dest.write_bytes(source.read_bytes())

        errors: list[str] = []
        unread: list[Unread] = []
        renamed: list[Path] = []
        with (
            patch("personalscraper.maintenance.rescraper.shutil.copyfile", side_effect=copy),
            patch(
                "personalscraper.maintenance.rescraper._fetch_episodes",
                return_value={(1, 1): {"title": "One"}, (1, 2): {"title": "Two"}},
            ),
        ):
            _rescrape_episodes(
                show,
                {"name": "Show"},
                "tvdb",
                42,
                _mock_registry(tmdb=MagicMock(), tvdb=MagicMock()),
                NamingPatterns(),
                False,
                unread=unread,
                renamed=renamed,
                errors=errors,
            )

        assert sorted(p.name for p in season.iterdir()) == [
            "S01E02 - Two.fr.srt",
            "S01E02 - Two.mkv",
            "S01E02 - Two.nfo",
            "Show.S01E01-thumb.jpg",
            "Show.S01E01.fr.srt",
            "Show.S01E01.mkv",
            "Show.S01E01.nfo",
        ]
        assert renamed == [season / "S01E02 - Two.mkv"]
        assert len(errors) == 1
        assert unread == [Unread(str(season / "Show.S01E01.mkv"), UnreadReason.FAILED)]


def _tvdb_seasons(empty: frozenset[int] = frozenset()) -> MagicMock:
    """Build a TVDB stub listing seasons 1 and 2, each with eight distinctly titled episodes.

    Args:
        empty: Seasons the stub answers with no episode at all (a season the provider
            lists but whose retrieval brought nothing back).

    Returns:
        A ``MagicMock`` whose ``get_series_episodes(series_id, season)`` answers with
        ``"S<season> title <n>"`` titles for episodes 1 to 8.
    """
    from personalscraper.api.metadata._base import EpisodeInfo, SeasonDetails

    tvdb = create_autospec(TVDBClient, instance=True)

    def _season(_series_id: int, season: int) -> SeasonDetails:
        """Answer one season request of the stub."""
        episodes = (
            []
            if season in empty
            else [EpisodeInfo(episode_number=e, title=f"S{season} title {e}") for e in range(1, 9)]
        )
        return SeasonDetails(provider="tvdb", tv_id="451177", season_number=season, episodes=episodes)

    tvdb.get_series_episodes.side_effect = _season
    return tvdb


def _merged_show(tmp_path: Path) -> tuple[Path, Path, list[Path]]:
    """Build the prod layout: ``Saison 02/`` with S02E01 plus a release subfolder with S01E01-E08.

    Args:
        tmp_path: Pytest temporary directory the show folder is created in.

    Returns:
        ``(show_dir, the real S02E01 file, the eight pack files)``.
    """
    show = tmp_path / "Show (2025)"
    (show / "Saison 02").mkdir(parents=True)
    real_s02e01 = show / "Saison 02" / "S02E01 - S2 title 1.mkv"
    real_s02e01.write_text("the real S02E01")
    pack = show / "Show.S01.MULTi.1080p.pack"
    pack.mkdir()
    pack_files = []
    for e in range(1, 9):
        f = pack / f"Show.S01E{e:02d}.MULTi.1080p.mkv"
        f.write_text(f"pack episode {e}")
        pack_files.append(f)
    return show, real_s02e01, pack_files


_TWO_SEASONS = {"name": "Show", "seasons": [{"season_number": 1}, {"season_number": 2}]}


class TestRescrapeKeepsAMergedPacksSeason:
    """The library rescrape never relabels a season pack merged beside another season."""

    def test_pack_lands_in_season_one_and_season_two_survives(self, tmp_path: Path) -> None:
        """Seasons requested = ``Saison NN/`` folders UNION the seasons of every video file below."""
        from personalscraper.maintenance.rescraper import _rescrape_episodes
        from personalscraper.naming_patterns import NamingPatterns

        show, real_s02e01, _pack = _merged_show(tmp_path)

        _rescrape_episodes(
            show, _TWO_SEASONS, "tvdb", 451177, _mock_registry(tvdb=_tvdb_seasons()), NamingPatterns(), dry_run=False
        )

        assert sorted(p.name for p in (show / "Saison 01").iterdir()) == [
            f"S01E{e:02d} - S1 title {e}.mkv" for e in range(1, 9)
        ]
        assert real_s02e01.read_text() == "the real S02E01"
        assert [p.name for p in (show / "Saison 02").iterdir()] == ["S02E01 - S2 title 1.mkv"]

    def test_a_provider_season_that_was_not_retrieved_is_never_remapped(self, tmp_path: Path) -> None:
        """Season 1 is listed by the provider but came back empty: no S01 file is relabelled S02."""
        from personalscraper.maintenance.rescraper import _rescrape_episodes
        from personalscraper.naming_patterns import NamingPatterns

        show, real_s02e01, _pack = _merged_show(tmp_path)

        _rescrape_episodes(
            show,
            _TWO_SEASONS,
            "tvdb",
            451177,
            _mock_registry(tvdb=_tvdb_seasons(empty=frozenset({1}))),
            NamingPatterns(),
            dry_run=False,
        )

        assert real_s02e01.read_text() == "the real S02E01"
        assert [p.name for p in (show / "Saison 02").iterdir()] == ["S02E01 - S2 title 1.mkv"]

    def test_episode_nfos_of_an_empty_provider_season_are_not_written_for_another_season(self, tmp_path: Path) -> None:
        """The NFO repair does not give an S01 file the NFO of an S02 episode when season 1 came back empty."""
        from personalscraper.maintenance.rescraper import _rescrape_episode_nfos

        show = tmp_path / "Show (2025)"
        show.mkdir()
        season_one = show / "Show.S01E02.mkv"
        season_two = show / "Show.S02E02.mkv"
        season_one.write_bytes(b"x")
        season_two.write_bytes(b"x")
        actions: list[str] = []

        _rescrape_episode_nfos(
            [season_one, season_two],
            show,
            _TWO_SEASONS,
            "tvdb",
            451177,
            _mock_registry(tvdb=_tvdb_seasons(empty=frozenset({1}))),
            MagicMock(),
            dry_run=True,
            actions=actions,
            errors=[],
        )

        assert actions == ["episode_nfo_regenerated: Show.S02E02.nfo"]


def test_a_repaired_episode_nfo_has_its_plot_and_air_date(tmp_path: Path) -> None:
    """A sheet written again says all the provider knows of the episode, as the first one does."""
    from personalscraper.api.metadata._base import EpisodeInfo, SeasonDetails
    from personalscraper.maintenance.rescraper import _rescrape_episode_nfos
    from personalscraper.scraper.nfo_generator import NFOGenerator

    show = tmp_path / "Show (2025)"
    show.mkdir()
    video = show / "Show.S01E01.mkv"
    video.write_bytes(b"x")
    tvdb = create_autospec(TVDBClient, instance=True)
    known = EpisodeInfo(episode_number=1, title="Pilot", overview="A pilot crashes.", air_date="2025-01-31")
    tvdb.get_series_episodes.side_effect = lambda _series, season: SeasonDetails(
        provider="tvdb", tv_id="451177", season_number=season, episodes=[known]
    )
    errors: list[str] = []

    with patch("personalscraper.scraper.mediainfo.extract_stream_info", return_value=None):
        _rescrape_episode_nfos(
            [video],
            show,
            _TWO_SEASONS,
            "tvdb",
            451177,
            _mock_registry(tvdb=tvdb),
            NFOGenerator(),
            dry_run=False,
            actions=[],
            errors=errors,
        )

    assert errors == []
    sheet = ET.parse(video.with_suffix(".nfo")).getroot()  # noqa: S314
    assert (sheet.findtext("plot"), sheet.findtext("aired")) == ("A pilot crashes.", "2025-01-31")


class TestRescrapeRequestsOnlySeasonsTheProviderLists:
    """A season only a loose file names, and the provider does not list, is never requested."""

    def test_a_season_the_provider_does_not_list_is_not_requested(self, tmp_path: Path) -> None:
        """An S17 label on a show whose catalogue is S01..S02 would otherwise be a failing request."""
        from personalscraper.maintenance.rescraper import _rescrape_episodes
        from personalscraper.naming_patterns import NamingPatterns

        show, _real, _pack = _merged_show(tmp_path)
        (show / "Show.S17.spin-off").mkdir()
        (show / "Show.S17.spin-off" / "Show.S17E01.mkv").write_text("phantom season")
        tvdb = _tvdb_seasons()

        _rescrape_episodes(
            show, _TWO_SEASONS, "tvdb", 451177, _mock_registry(tvdb=tvdb), NamingPatterns(), dry_run=True
        )

        requested = {call.args[1] for call in tvdb.get_series_episodes.call_args_list}
        assert requested == {1, 2}


class TestStoredIdMustNameTheFolder:
    """Row 929: an id taken from the index or the folder's NFO writes nothing for another film or show.

    The rescrape trusted a stored id blindly, wrote the NFO of whatever film it fetched, and the
    dispatch's identity guard then agreed with that NFO. What the id fetched must carry the
    folder's title (sequel rule, both ways, title or original title) and its year (±1).
    """

    _DB_IDS = '{"tmdb": {"series_id": "910001"}}'

    def _rescrape_movie(
        self,
        tmp_path: Path,
        fetched: dict[str, object],
        *,
        folder: str = "Mikado (2024)",
        nfo_id: bool = False,
        known_titles: tuple[str, ...] | Exception = (),
        index_ids: str | None = None,
    ) -> tuple[object, MagicMock, MagicMock]:
        """Rescrape a movie folder with no poster whose stored id fetches *fetched*, for real (no dry run).

        Args:
            tmp_path: pytest tmp_path fixture.
            fetched: What ``tmdb.get_movie`` answers.
            folder: The folder name; its title and year are parsed from it.
            nfo_id: ``True`` to carry the id in the folder's NFO, ``False`` to take it from the index.
            known_titles: Every title TMDB knows the stored id by, or what asking them raises.
            index_ids: The index's ids beside an NFO's, ``None`` when it holds none.

        Returns:
            ``(result, nfo_gen, artwork_dl)``.
        """
        from personalscraper.maintenance.rescraper import _rescrape_item
        from personalscraper.naming_patterns import NamingPatterns
        from personalscraper.nfo_utils import parse_title_year

        title, year = parse_title_year(folder)
        movie = tmp_path / folder
        movie.mkdir(parents=True)
        (movie / f"{title}.mkv").write_bytes(b"\x00" * 1000)
        if nfo_id:
            (movie / f"{title}.nfo").write_text('<movie><uniqueid type="tmdb">910001</uniqueid></movie>')
        tmdb = create_autospec(TMDBClient, instance=True)
        tmdb.get_movie.return_value = fetched
        tmdb.titles_of.side_effect = known_titles if isinstance(known_titles, Exception) else lambda *_: known_titles
        nfo_gen = MagicMock()
        nfo_gen.generate_movie_nfo.return_value = "<movie/>"
        artwork_dl = MagicMock()
        artwork_dl.download_movie_artwork.return_value = [movie / "poster.jpg"]
        with (
            patch("personalscraper.scraper.mediainfo.extract_stream_info", return_value=None),
            patch("personalscraper.maintenance.rescraper.match_movie") as match_movie,
        ):
            result = _rescrape_item(
                media_dir=movie,
                media_type="movie",
                disk="Disk1",
                category="films",
                title=title,
                year=year,
                registry=_mock_registry(tmdb=tmdb, tvdb=MagicMock()),
                nfo_gen=nfo_gen,
                artwork_dl=artwork_dl,
                patterns=NamingPatterns(),
                only=None,
                interactive=False,
                dry_run=False,
                external_ids_json=index_ids if nfo_id else self._DB_IDS,
                force=True,
            )
        match_movie.assert_not_called()  # the stored id is used, no re-match
        return result, nfo_gen, artwork_dl

    def _assert_nothing_written(self, result: object, nfo_gen: MagicMock, artwork_dl: MagicMock) -> None:
        """Assert nothing was written and the item was skipped as ``id_mismatch``."""
        nfo_gen.write_nfo.assert_not_called()
        artwork_dl.download_movie_artwork.assert_not_called()
        assert result is not None
        assert result.actions_taken == []  # type: ignore[attr-defined]
        assert result.actions_skipped == ["id_mismatch"]  # type: ignore[attr-defined]

    @pytest.mark.parametrize(
        ("fetched_title", "folder"),
        [
            pytest.param("Mikado (2024)", "Mikado (2024)", id="fetched-title-holds-the-year"),
            pytest.param("Mikado", "Mikado (2024) (2024)", id="folder-title-holds-the-year"),
        ],
    )
    def test_the_compared_year_inside_a_title_is_left_out(
        self, tmp_path: Path, fetched_title: str, folder: str
    ) -> None:
        """The year compared apart, written inside either title, does not make another film: written."""
        fetched = {"id": 910001, "title": fetched_title, "release_date": "2024-05-01"}

        result, nfo_gen, _ = self._rescrape_movie(tmp_path, fetched, folder=folder)

        nfo_gen.write_nfo.assert_called_once()
        assert result is not None
        assert "id_mismatch" not in result.actions_skipped  # type: ignore[attr-defined]

    @pytest.mark.parametrize(
        "fetched_title",
        [
            pytest.param("Mikado (2025)", id="fetched-year-inside-the-fetched-title"),
            pytest.param("Mikado (2024)", id="folder-year-inside-the-fetched-title"),
        ],
    )
    def test_each_of_two_compared_years_inside_a_title_is_left_out(self, tmp_path: Path, fetched_title: str) -> None:
        """Folder of 2024, film of 2025 (within ±1): either compared year inside the fetched title is left out.

        Both years are compared apart, so both are droppable: the fetched one (« Mikado (2025) ») and the
        folder's one (« Mikado (2024) »). Each case falls when its year alone is left out of the set.
        """
        fetched = {"id": 910001, "title": fetched_title, "release_date": "2025-01-10"}

        result, nfo_gen, _ = self._rescrape_movie(tmp_path, fetched, folder="Mikado (2024)")

        nfo_gen.write_nfo.assert_called_once()
        assert result is not None
        assert "id_mismatch" not in result.actions_skipped  # type: ignore[attr-defined]

    def test_a_year_like_word_that_is_not_the_compared_year_writes_nothing(self, tmp_path: Path) -> None:
        """« Mikado 2049 » of 2024 is not « Mikado » of 2024: only the compared years may be left out (row 861)."""
        fetched = {"id": 910001, "title": "Mikado 2049", "release_date": "2024-05-01"}

        self._assert_nothing_written(*self._rescrape_movie(tmp_path, fetched))

    def test_db_id_of_another_film_writes_nothing(self, tmp_path: Path) -> None:
        """The index's id fetches another film (other title, other year): no NFO, no artwork."""
        fetched = {"id": 910001, "title": "Brask Harbor", "original_title": "Brask", "release_date": "2011-03-02"}

        self._assert_nothing_written(*self._rescrape_movie(tmp_path, fetched))

    def test_nfo_id_of_another_film_writes_nothing(self, tmp_path: Path) -> None:
        """The folder's own NFO carries the stale id: refused the same way."""
        fetched = {"id": 910001, "title": "Brask Harbor", "release_date": "2024-03-02"}

        self._assert_nothing_written(*self._rescrape_movie(tmp_path, fetched, nfo_id=True))

    def test_sequel_one_year_apart_writes_nothing(self, tmp_path: Path) -> None:
        """« Mikado 2 » a year after « Mikado » is another film: the year tolerance does not let it pass."""
        fetched = {"id": 910001, "title": "Mikado 2", "release_date": "2025-01-10"}

        self._assert_nothing_written(*self._rescrape_movie(tmp_path, fetched))

    def test_year_two_apart_writes_nothing(self, tmp_path: Path) -> None:
        """The right title two years away is not the folder's film (a remake)."""
        fetched = {"id": 910001, "title": "Mikado", "release_date": "2026-01-10"}

        self._assert_nothing_written(*self._rescrape_movie(tmp_path, fetched))

    def test_fetched_film_with_no_year_writes_nothing(self, tmp_path: Path) -> None:
        """The folder has a year and the provider gives none: the year cannot be checked, nothing written."""
        fetched = {"id": 910001, "title": "Mikado", "release_date": ""}

        self._assert_nothing_written(*self._rescrape_movie(tmp_path, fetched))

    def test_right_id_is_written_as_before(self, tmp_path: Path) -> None:
        """Control: the id fetches the folder's film (original title, a year off): NFO and artwork written."""
        from personalscraper.maintenance.rescraper import ACTION_ARTWORK_DOWNLOADED, ACTION_NFO_REGENERATED

        fetched = {"id": 910001, "title": "Le Mikado", "original_title": "Mikado", "release_date": "2023-12-30"}
        result, nfo_gen, _ = self._rescrape_movie(tmp_path, fetched)

        assert result is not None
        assert ACTION_NFO_REGENERATED in result.actions_taken  # type: ignore[attr-defined]
        assert ACTION_ARTWORK_DOWNLOADED in result.actions_taken  # type: ignore[attr-defined]
        nfo_gen.write_nfo.assert_called_once()

    def test_folder_with_no_year_is_judged_by_its_title(self, tmp_path: Path) -> None:
        """A folder named with no year: the title alone decides, whatever year the provider gives."""
        from personalscraper.maintenance.rescraper import ACTION_NFO_REGENERATED

        same = {"id": 910001, "title": "Mikado", "release_date": "1999-01-01"}
        result, nfo_gen, _ = self._rescrape_movie(tmp_path / "same", same, folder="Mikado")
        assert ACTION_NFO_REGENERATED in result.actions_taken  # type: ignore[attr-defined]
        nfo_gen.write_nfo.assert_called_once()

        other = {"id": 910001, "title": "Brask Harbor", "release_date": "1999-01-01"}
        self._assert_nothing_written(*self._rescrape_movie(tmp_path / "other", other, folder="Mikado"))

    @pytest.mark.parametrize("nfo_id", [True, False], ids=["sheet", "index"])
    def test_a_film_under_its_title_in_another_language_is_written(self, tmp_path: Path, nfo_id: bool) -> None:
        """A folder in English of a Japanese film TMDB answers in French: one of the film's titles, it is written."""
        fetched = {
            "id": 910001,
            "title": "Le Voyage de Mikado",
            "original_title": "ミカドの旅",
            "release_date": "2024-05-01",
        }

        result, nfo_gen, _ = self._rescrape_movie(
            tmp_path,
            fetched,
            folder="Mikado's Journey (2024)",
            nfo_id=nfo_id,
            index_ids=self._DB_IDS,
            known_titles=("Mikado's Journey", "Le Voyage de Mikado"),
        )

        nfo_gen.write_nfo.assert_called_once()
        assert result is not None
        assert "id_mismatch" not in result.actions_skipped  # type: ignore[attr-defined]

    @pytest.mark.parametrize(
        ("folder", "known_titles", "date", "index_ids"),
        [
            pytest.param("Mikado (2024)", ("Mikado 2", "Mikado Deux"), "2024-05-01", None, id="sequel"),
            pytest.param("Mikado (2024)", ("Brask Harbor", "Port-Brask"), "2024-05-01", None, id="other-film"),
            pytest.param("Mikado (2024)", ("Mikado",), "2020-05-01", None, id="year-apart"),
            pytest.param(
                "Mikado (2024)",
                ("Mikado",),
                "2024-05-01",
                '{"tmdb": {"series_id": "910002"}}',
                id="sheet-and-index-hold-two-ids",
            ),
        ],
    )
    def test_no_known_title_forgives_a_change_of_identity(
        self, tmp_path: Path, folder: str, known_titles: tuple[str, ...], date: str, index_ids: str | None
    ) -> None:
        """Another film, a sequel, another year, or two ids recorded: refused, and the refusal names its cause."""
        fetched = {"id": 910001, "title": "Le Titre", "release_date": date}

        refused = self._rescrape_movie(
            tmp_path, fetched, folder=folder, nfo_id=True, index_ids=index_ids, known_titles=known_titles
        )

        self._assert_nothing_written(*refused)
        assert (
            refused[0].failures
            == [  # type: ignore[attr-defined]
                StepReason(
                    StepReasonCode.SCRAPE_IDENTITY_MISMATCH, {"name": "Mikado", "fetched": f"Le Titre ({date[:4]})"}
                )
            ]
        )

    def test_titles_that_cannot_be_read_accuse_no_identity(self, tmp_path: Path) -> None:
        """TMDB fails when asked the film's other titles: nothing written, the failure said, no wrong id accused."""
        fetched = {"id": 910001, "title": "Le Titre", "release_date": "2024-05-01"}

        result, nfo_gen, _ = self._rescrape_movie(tmp_path, fetched, known_titles=TimeoutError("slow"))

        nfo_gen.write_nfo.assert_not_called()
        assert result is not None
        assert result.actions_skipped == []  # type: ignore[attr-defined]
        assert [one.code for one in result.failures] == [StepReasonCode.SCRAPE_DETAILS_FAILED]  # type: ignore[attr-defined]

    @pytest.mark.parametrize(
        ("confidence", "unanswered", "code"),
        [
            (None, False, StepReasonCode.SCRAPE_UNMATCHED),
            (0.5, False, StepReasonCode.SCRAPE_LOW_CONFIDENCE),
            (None, True, StepReasonCode.SCRAPE_PROVIDERS_UNAVAILABLE),
        ],
        ids=["no-match", "unsure", "nobody-answered"],
    )
    def test_a_medium_left_with_no_identity_says_why(
        self, tmp_path: Path, confidence: float | None, unanswered: bool, code: StepReasonCode
    ) -> None:
        """No id recorded and no sure match: left as it is, with its cause."""
        from personalscraper.maintenance.rescraper import _rescrape_item
        from personalscraper.naming_patterns import NamingPatterns

        movie = tmp_path / "Mikado (2024)"
        movie.mkdir()

        def resolve(media_dir: Path, *_: object, unread: list[Unread], **__: object) -> tuple[object, ...]:
            """Find no identity, as asked."""
            if unanswered:
                unread.append(Unread(str(media_dir), UnreadReason.CATALOGUE))
            return None, None, confidence, None

        with patch("personalscraper.maintenance.rescraper._resolve_tmdb_id", side_effect=resolve):
            result = _rescrape_item(
                media_dir=movie,
                media_type="movie",
                disk="Disk1",
                category="films",
                title="Mikado",
                year=2024,
                registry=MagicMock(),
                nfo_gen=MagicMock(),
                artwork_dl=MagicMock(),
                patterns=NamingPatterns(),
                only=None,
                interactive=False,
                dry_run=False,
                force=True,
            )

        assert result is not None
        assert result.errors == []
        assert result.failures == [StepReason(code, {"name": "Mikado"})]

    @pytest.mark.parametrize("written", [True, False], ids=["another-language", "another-show"])
    def test_a_show_filed_under_its_default_name_is_rescraped(self, tmp_path: Path, written: bool) -> None:
        """Dev, 2026-12-29: a folder « Planet Earth II », TVDB answering « Planète Terre II » for the id it holds."""
        from personalscraper.maintenance.rescraper import _rescrape_item
        from personalscraper.naming_patterns import NamingPatterns

        show = tmp_path / "Planet Earth II (2016)"
        show.mkdir()
        (show / "tvshow.nfo").write_text('<tvshow><uniqueid type="tvdb" default="true">777001</uniqueid></tvshow>')
        tvdb = create_autospec(TVDBClient, instance=True)
        tvdb.titles_of.return_value = ("Planet Earth II", "Planète Terre II") if written else ("Planète Terre II",)
        nfo_gen = MagicMock()
        nfo_gen.generate_tvshow_nfo.return_value = "<tvshow/>"
        # french-ok: the title TVDB gives in the reader's language
        french = {"name": "Planète Terre II", "original_name": "Planète Terre II", "first_air_date": "2016-11-06"}
        with patch("personalscraper.scraper._tvdb_convert.fetch_show_data", return_value=(french, None)):
            result = _rescrape_item(
                media_dir=show,
                media_type="tvshow",
                disk="Disk1",
                category="tv_shows",
                title="Planet Earth II",
                year=2016,
                registry=_mock_registry(tmdb=MagicMock(), tvdb=tvdb),
                nfo_gen=nfo_gen,
                artwork_dl=MagicMock(),
                patterns=NamingPatterns(),
                only="nfo",
                interactive=False,
                dry_run=False,
                external_ids_json='{"tvdb": {"series_id": "777001"}}',
                force=True,
            )

        tvdb.titles_of.assert_called_once_with("tv", 777001)
        assert nfo_gen.write_nfo.called is written
        assert result is not None
        assert result.actions_skipped == ([] if written else ["id_mismatch"])

    def test_a_sheet_told_as_another_show_is_put_right(self, tmp_path: Path) -> None:
        """Production, 2026-12-29: the right ids under the title, the year and the plot of another show.

        The sheet once named TVDB's number as TMDB's, whose show 72879 is another one: its text was written, then
        the ids alone were repaired. A rescrape asks the provider by those ids and leaves nothing of the other.
        """
        from personalscraper.maintenance.rescraper import _rescrape_item
        from personalscraper.naming_patterns import NamingPatterns
        from personalscraper.scraper.nfo_generator import NFOGenerator

        show = tmp_path / "Les Animaniacs (1993)"
        show.mkdir()
        sheet = show / "tvshow.nfo"
        sheet.write_text(
            "<tvshow><title>Demain nous appartient</title><originaltitle>Demain nous appartient</originaltitle>"
            '<uniqueid default="true" type="tmdb">82</uniqueid><uniqueid type="tvdb">72879</uniqueid>'
            "<plot>La baie de Sète.</plot><premiered>2017-01-01</premiered><year>2017</year>"
            "<genre>Soap</genre></tvshow>",
            encoding="utf-8",
        )
        tvdb = create_autospec(TVDBClient, instance=True)
        tvdb.get_series.return_value = MediaDetails(
            provider="tvdb",
            provider_id="72879",
            title="Les Animaniacs",
            original_title="Animaniacs",
            year=1993,
            overview="Yakko, Wakko et Dot.",
        )
        tvdb.get_artwork_urls.return_value = []
        tmdb = create_autospec(TMDBClient, instance=True)

        result = _rescrape_item(
            media_dir=show,
            media_type="tvshow",
            disk="Disk1",
            category="anime",
            title="Les Animaniacs",
            year=1993,
            registry=_mock_registry(tmdb=tmdb, tvdb=tvdb),
            nfo_gen=NFOGenerator(),
            artwork_dl=MagicMock(),
            patterns=NamingPatterns(),
            only="nfo",
            interactive=False,
            dry_run=False,
            external_ids_json='{"tvdb": {"series_id": "72879"}, "tmdb": {"series_id": "82"}}',
            force=True,
        )

        assert result is not None and result.errors == []
        root = ET.parse(sheet).getroot()
        assert {tag: root.findtext(tag) for tag in ("title", "originaltitle", "year", "plot")} == {
            "title": "Les Animaniacs",
            "originaltitle": "Animaniacs",
            "year": "1993",
            "plot": "Yakko, Wakko et Dot.",
        }
        assert {one.get("type"): one.text for one in root.findall("uniqueid")}["tvdb"] == "72879"
        assert "Soap" not in sheet.read_text(encoding="utf-8")
        tmdb.get_tv.assert_not_called()

    def test_a_tvdb_number_named_as_tmdbs_writes_nothing(self, tmp_path: Path) -> None:
        """The first act of that defect, refused: TMDB's show of that number is not the folder's."""
        from personalscraper.maintenance.rescraper import _rescrape_item
        from personalscraper.naming_patterns import NamingPatterns
        from personalscraper.scraper.nfo_generator import NFOGenerator

        show = tmp_path / "Les Animaniacs (1993)"
        show.mkdir()
        sheet = show / "tvshow.nfo"
        held = '<tvshow><title>Les Animaniacs</title><uniqueid type="tmdb" default="true">72879</uniqueid></tvshow>'
        sheet.write_text(held, encoding="utf-8")
        tmdb = create_autospec(TMDBClient, instance=True)
        tmdb.get_tv.return_value = MediaDetails(
            provider="tmdb",
            provider_id="72879",
            title="Demain nous appartient",
            original_title="Demain nous appartient",
            year=2017,
            overview="La baie de Sète.",
        )
        tmdb.titles_of.return_value = ("Demain nous appartient", "Tomorrow Is Ours")

        result = _rescrape_item(
            media_dir=show,
            media_type="tvshow",
            disk="Disk1",
            category="anime",
            title="Les Animaniacs",
            year=1993,
            registry=_mock_registry(tmdb=tmdb, tvdb=create_autospec(TVDBClient, instance=True)),
            nfo_gen=NFOGenerator(),
            artwork_dl=MagicMock(),
            patterns=NamingPatterns(),
            only=None,
            interactive=False,
            dry_run=False,
            external_ids_json='{"tmdb": {"series_id": "72879"}}',
            force=True,
        )

        assert result is not None and result.actions_skipped == ["id_mismatch"]
        assert sheet.read_text(encoding="utf-8") == held

    def test_db_id_of_another_show_renames_no_episode(self, tmp_path: Path) -> None:
        """A show's stored TVDB id fetching another show: no tvshow.nfo, no episode renamed, no artwork."""
        from personalscraper.maintenance.rescraper import _rescrape_item
        from personalscraper.naming_patterns import NamingPatterns

        show = tmp_path / "Brask Harbor (2010)"
        (show / "Saison 01").mkdir(parents=True)
        (show / "Saison 01" / "Brask.Harbor.S01E01.mkv").write_bytes(b"\x00" * 1000)
        nfo_gen = MagicMock()
        artwork_dl = MagicMock()
        other_show = {"name": "Kelto Ridge", "original_name": "Kelto Ridge", "first_air_date": "2015-04-01"}
        with (
            patch("personalscraper.scraper._tvdb_convert.fetch_show_data", return_value=(other_show, None)),
            patch("personalscraper.maintenance.rescraper._rescrape_episodes") as rescrape_episodes,
            patch("personalscraper.maintenance.rescraper._rescrape_episode_nfos") as episode_nfos,
        ):
            result = _rescrape_item(
                media_dir=show,
                media_type="tvshow",
                disk="Disk1",
                category="tv_shows",
                title="Brask Harbor",
                year=2010,
                registry=_mock_registry(tmdb=MagicMock(), tvdb=MagicMock()),
                nfo_gen=nfo_gen,
                artwork_dl=artwork_dl,
                patterns=NamingPatterns(),
                only=None,
                interactive=False,
                dry_run=False,
                external_ids_json='{"tvdb": {"series_id": "777001"}}',
                force=True,
            )

        nfo_gen.write_nfo.assert_not_called()
        rescrape_episodes.assert_not_called()
        episode_nfos.assert_not_called()
        artwork_dl.download_tvshow_artwork.assert_not_called()
        assert result is not None
        assert result.actions_skipped == ["id_mismatch"]


class _WritingGenerator:
    """An NFO writer that notes what the journal held when it wrote.

    Attributes:
        journal: The journal read at the write.
        seen: The journal's details at the moment of the write.
        fails: Whether the write raises.
    """

    def __init__(self, journal, *, fails: bool = False) -> None:
        """Keep the journal to read.

        Args:
            journal: The recording journal.
            fails: Make the write raise ``OSError``.
        """
        self.journal = journal
        self.seen: list[object] = []
        self.fails = fails

    def write_nfo(self, xml: str, path: Path) -> None:
        """Note the journal's rows, then write or fail.

        Args:
            xml: The content.
            path: The destination.

        Raises:
            OSError: When built with ``fails``.
        """
        self.seen = [row["detail"] for row in self.journal.rows]
        if self.fails:
            raise OSError("disk full")
        path.write_text(xml)


class TestWriteNfoJournaled:
    """The overwrite of an NFO is journaled around the act, its intent first."""

    _DETAIL = "library-rescrape: NFO regenerated over the previous one"

    def test_the_intent_row_is_written_before_the_overwrite(self, tmp_path: Path) -> None:
        """Before: the write came first and the only row after it, so a stopped overwrite left no trace."""
        from personalscraper.maintenance.rescraper import _write_nfo_journaled
        from tests._destruction_journal import RecordingJournal

        nfo = tmp_path / "tvshow.nfo"
        nfo.write_text("<old/>")
        journal = RecordingJournal()
        writer = _WritingGenerator(journal)

        _write_nfo_journaled(writer, "<new/>", nfo, journal, "run-1")

        assert writer.seen == [f"intent: {self._DETAIL}"]
        assert [row["detail"] for row in journal.rows] == [f"intent: {self._DETAIL}", self._DETAIL]
        assert {row["run_uid"] for row in journal.rows} == {"run-1"}
        assert nfo.read_text() == "<new/>"

    def test_a_failed_overwrite_closes_its_intent_with_a_failed_row(self, tmp_path: Path) -> None:
        """The write raises: the intent is closed « failed », and the error reaches the caller."""
        from personalscraper.maintenance.rescraper import _write_nfo_journaled
        from tests._destruction_journal import RecordingJournal

        nfo = tmp_path / "tvshow.nfo"
        nfo.write_text("<old/>")
        journal = RecordingJournal()

        with pytest.raises(OSError, match="disk full"):
            _write_nfo_journaled(_WritingGenerator(journal, fails=True), "<new/>", nfo, journal)

        assert [row["detail"] for row in journal.rows] == [f"intent: {self._DETAIL}", f"failed: {self._DETAIL}"]
        assert nfo.read_text() == "<old/>"

    def test_an_unreachable_journal_leaves_the_previous_nfo(self, tmp_path: Path) -> None:
        """An overwrite the journal cannot trace is not done."""
        from personalscraper.maintenance.rescraper import _write_nfo_journaled
        from tests._destruction_journal import RecordingJournal

        nfo = tmp_path / "tvshow.nfo"
        nfo.write_text("<old/>")
        journal = RecordingJournal(reachable=False)

        with pytest.raises(OSError, match="journal"):
            _write_nfo_journaled(_WritingGenerator(journal), "<new/>", nfo, journal)

        assert nfo.read_text() == "<old/>"
        assert journal.rows == []

    def test_a_new_nfo_is_not_journaled(self, tmp_path: Path) -> None:
        """Nothing is replaced: no row, whatever the journal answers."""
        from personalscraper.maintenance.rescraper import _write_nfo_journaled
        from tests._destruction_journal import RecordingJournal

        nfo = tmp_path / "tvshow.nfo"
        journal = RecordingJournal(reachable=False)

        _write_nfo_journaled(_WritingGenerator(journal), "<new/>", nfo, journal)

        assert nfo.read_text() == "<new/>"
        assert journal.rows == []


def test_an_episode_nfo_that_cannot_be_read_is_never_listed_to_rewrite(tmp_path: Path) -> None:
    """An episode NFO the filesystem refuses to read is left alone: unreadable is not unusable (row 799).

    It was read « unusable » and listed with the absent ones, so the repair wrote a new NFO over a file
    whose content nobody had seen.
    """
    from personalscraper.maintenance.rescraper import _episodes_needing_nfo  # noqa: PLC0415

    season = tmp_path / "Show (2020)" / "Saison 01"
    season.mkdir(parents=True)
    (season / "Show - S01E01 - Pilot.mkv").write_bytes(b"v")
    kept = season / "Show - S01E01 - Pilot.nfo"
    kept.write_text("written by hand")
    (season / "Show - S01E02 - Next.mkv").write_bytes(b"v")
    kept.chmod(0)
    try:
        needing = _episodes_needing_nfo(tmp_path / "Show (2020)")
    finally:
        kept.chmod(0o644)

    assert [video.name for video in needing] == ["Show - S01E02 - Next.mkv"]


@pytest.mark.parametrize("dry_run", [False, True])
def test_a_folder_a_killed_rescrape_left_between_two_names_is_named_back_first(tmp_path: Path, dry_run: bool) -> None:
    """The next re-scrape finds the medium where the index holds it; a preview moves nothing."""
    from personalscraper.maintenance.rescraper import rescrape_library

    left = tmp_path / "films" / "Flow (2024).case-rename-tmp"
    left.mkdir(parents=True)
    config = MagicMock()
    config.disks = [SimpleNamespace(id="disk1", path=tmp_path)]

    with (
        patch("personalscraper.maintenance.rescraper._collect_rescrape_candidates", return_value=[]),
        patch("personalscraper.scraper.nfo_generator.NFOGenerator"),
        patch("personalscraper.scraper.artwork.ArtworkDownloader"),
    ):
        rescrape_library(config, dry_run=dry_run, event_bus=EventBus(), registry=MagicMock())

    assert left.is_dir() is dry_run
    assert (tmp_path / "films" / "Flow (2024)").is_dir() is not dry_run


def test_a_sick_disk_stops_no_rescrape_and_a_folder_named_back_is_journaled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A disk answering EIO is said: the healthy one's folder is named back, on the journal, and its medium read."""
    from personalscraper.maintenance.rescraper import rescrape_library

    sick, healthy = tmp_path / "sick", tmp_path / "healthy"
    (sick / "films" / "Dune (2021)").mkdir(parents=True)
    left = healthy / "films" / "Flow (2024).case-rename-tmp"
    left.mkdir(parents=True)
    config = MagicMock()
    config.disks = [SimpleNamespace(id="disk1", path=sick), SimpleNamespace(id="disk2", path=healthy)]
    journal = MagicMock()
    is_dir = Path.is_dir

    def _answers(self: Path, **kwargs: bool) -> bool:
        if self.is_relative_to(sick):
            raise OSError(errno.EIO, "Input/output error", str(self))
        return is_dir(self, **kwargs)

    monkeypatch.setattr(Path, "is_dir", _answers)
    with (
        patch("personalscraper.maintenance.rescraper._collect_rescrape_candidates", return_value=[]) as collected,
        patch("personalscraper.scraper.nfo_generator.NFOGenerator"),
        patch("personalscraper.scraper.artwork.ArtworkDownloader"),
    ):
        rescrape_library(config, dry_run=False, event_bus=EventBus(), registry=MagicMock(), journal=journal)

    collected.assert_called_once()
    [line] = [call.kwargs for call in journal.record.call_args_list]
    assert (line["op"], line["path"]) == ("move", left)
    assert line["detail"] == f"{left} -> {healthy / 'films' / 'Flow (2024)'}"
    assert any("orphan_sweep_root_unread" in r.getMessage() and str(sick) in r.getMessage() for r in caplog.records)


def test_a_medium_whose_disk_answers_errors_is_said_and_the_others_are_rescraped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The batch goes on past a folder it cannot read, and names it."""
    from personalscraper.maintenance.rescraper import _collect_rescrape_candidates

    sick, healthy = tmp_path / "Dune (2021)", tmp_path / "Flow (2024)"
    sick.mkdir()
    healthy.mkdir()
    item = SimpleNamespace(id=1, category_id="movies", kind="movie", external_ids_json=None)
    config = MagicMock()
    config.disks = [SimpleNamespace(id="disk1", path=tmp_path, categories=["movies"])]
    is_dir = Path.is_dir

    def _answers(self: Path, **kwargs: bool) -> bool:
        if self == sick:
            raise OSError(errno.EIO, "Input/output error", str(self))
        return is_dir(self, **kwargs)

    monkeypatch.setattr(Path, "is_dir", _answers)
    unread: list[Any] = []
    with (
        patch(
            "personalscraper.indexer.repos.item_repo.find_items_needing_rescrape",
            return_value=[(item, str(tmp_path), sick.name), (item, str(tmp_path), healthy.name)],
        ),
        patch("personalscraper.indexer.repos.item_repo.get_attr", return_value=None),
    ):
        candidates = _collect_rescrape_candidates(config, MagicMock(), None, None, unread=unread)

    assert [one[0] for one in candidates] == [healthy]
    assert [one.entry for one in unread] == [str(sick)]
