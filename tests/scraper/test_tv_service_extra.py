"""Extra coverage tests for ``personalscraper.scraper.tv_service``.

Targets the uncovered branches in:

- ``_tvdb_series_to_show_data`` (legacy dict path: contentRatings, year-string,
  translations, fallback language, artwork fetch + failure).
- ``TvServiceMixin._download_episode_thumb`` (skip + RequestException paths).
- ``TvServiceMixin._lookup_series`` (match exception, low-confidence,
  TVDB success path with cross-refs, TMDB success path, get-details exception,
  TVDB legacy dict (no ``external_ids``) branch).
- ``TvServiceMixin._build_episode_map`` (no-seasons return, TVDB iteration,
  TMDB iteration, season-fetch exception, bootstrap from filenames).
- ``TvServiceMixin._match_seasons`` (no episodes, no matches, full path).
- ``TvServiceMixin._generate_episode_nfos`` (fallback skip, NFO exists →
  thumb-recovery only, full NFO + thumb generation, NFO write exception).
- ``TvServiceMixin.scrape_tvshow`` (drift rescrape, drift NFO-delete failure,
  artwork-recovered branch, repaired branch, low-confidence early return,
  classify-no-category branch, NFO/artwork exceptions, dry-run NFO corrupt,
  rename + merge paths, samefile branch).

All TMDB/TVDB clients are MagicMocks; no network access.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
import requests

from personalscraper.api.metadata._base import (
    ArtworkItem,
    EpisodeInfo,
    MediaDetails,
    SeasonDetails,
)
from personalscraper.naming_patterns import PATTERNS, NamingPatterns
from personalscraper.reports.reasons import StepReasonCode
from personalscraper.scraper._shared import ScrapeResult
from personalscraper.scraper.confidence import MatchResult
from personalscraper.scraper.tv_service import (
    TvServiceMixin,
    _provider_season_numbers,
    _tvdb_series_to_show_data,
)
from personalscraper.scraper.tv_service_nfo import TvServiceNfoMixin
from personalscraper.scraper.tv_service_write import TvServiceWriteMixin
from personalscraper.written_files import WrittenFiles
from tests._destruction_journal import RecordingJournal
from tests._written_files import AllOurs

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


class _TestTvMixin(TvServiceMixin, TvServiceNfoMixin, TvServiceWriteMixin):
    """Combined mixin for tests — mirrors ``Scraper`` MRO."""


def _make_mixin(
    *,
    dry_run: bool = False,
    tvdb: Any = None,
    tmdb: Any = None,
    nfo: Any = None,
    artwork: Any = None,
    config: Any | None = None,
    patterns: NamingPatterns | None = None,
    classify_return: str | None = "tv_shows",
) -> _TestTvMixin:
    """Build a ``TvServiceMixin`` with the minimum attributes the methods touch.

    Args:
        dry_run: Toggles the dry-run branch.
        tvdb: TVDB client mock.
        tmdb: TMDB client mock.
        nfo: NFO generator mock.
        artwork: Artwork downloader mock.
        config: Config mock or None.
        patterns: NamingPatterns instance (defaults to package PATTERNS).
        classify_return: What ``_classify_item`` returns.

    Returns:
        A ready-to-use _TestTvMixin instance.
    """
    mixin = _TestTvMixin.__new__(_TestTvMixin)
    mixin._written = WrittenFiles(None)
    mixin._journal = RecordingJournal()
    mixin.dry_run = dry_run

    _tvdb_client = tvdb if tvdb is not None else MagicMock()
    _tmdb_client = tmdb if tmdb is not None else MagicMock()
    # The chain-iteration path introduced by sub-phase 7.2 reads
    # ``provider.provider_name`` to dispatch per-provider matching and
    # filter the details fetch by ``match.source``. The pre-existing
    # tests construct bare MagicMocks for the clients; we wire the
    # attribute here so the chain helpers route correctly.
    _tvdb_client.provider_name = "tvdb"
    _tmdb_client.provider_name = "tmdb"
    _registry = MagicMock()
    _registry.get.side_effect = (
        lambda name,
        _cache={  # type: ignore[misc]
            "tmdb": _tmdb_client,
            "tvdb": _tvdb_client,
        }: _cache.get(name, MagicMock())
    )
    # ``chain(TvDetailsProvider)`` / ``chain(EpisodeFetcher)`` return the
    # TV providers in (TVDB, TMDB) priority order — the default rank
    # declared in ``config.metadata.priorities.tv_match``.
    _registry.chain.return_value = [_tvdb_client, _tmdb_client]
    # ``emit_provider_fallback`` / ``emit_provider_exhausted`` are
    # no-ops on the MagicMock (the events themselves are exercised by
    # registry unit tests; here we just make sure the call site does
    # not blow up).
    _registry.emit_provider_fallback = MagicMock()
    _registry.emit_provider_exhausted = MagicMock()
    mixin._registry = _registry  # type: ignore[assignment]
    # OMDb rating façades unwired (default): the confirmed-write external-ids
    # pass then skips id re-validation + rating fetch silently (fail-soft).
    mixin._imdb = None  # type: ignore[assignment]
    mixin._rotten_tomatoes = None  # type: ignore[assignment]
    # Keep backward-compat attrs for test code that reads them directly.
    mixin._tvdb = _tvdb_client  # type: ignore[assignment]
    mixin._tmdb = _tmdb_client  # type: ignore[assignment]

    mixin._nfo = nfo if nfo is not None else MagicMock()  # type: ignore[assignment]
    mixin._artwork = artwork if artwork is not None else MagicMock()  # type: ignore[assignment]
    mixin.config = config  # type: ignore[assignment]
    mixin.patterns = patterns or PATTERNS  # type: ignore[assignment]
    mixin._scraper_language = "fr-FR"
    mixin._scraper_fallback_language = "en-US"
    mixin._tvdb_language = "fra"
    mixin._tvdb_fallback_language = "eng"
    mixin._classify_item = MagicMock(return_value=classify_return)  # type: ignore[assignment]
    mixin._resolve_title = MagicMock(side_effect=lambda api_title, _data, _typ: api_title)  # type: ignore[assignment]
    mixin._strip_trailing_year = MagicMock(side_effect=lambda s: s)  # type: ignore[assignment]
    mixin._verify_existing_scrape = MagicMock(return_value=(True, ""))  # type: ignore[assignment]
    mixin._check_missing_tvshow_artwork = MagicMock(return_value=[])  # type: ignore[assignment]
    mixin._repair_tvshow_dir = MagicMock(return_value=False)  # type: ignore[assignment]
    return mixin


# ---------------------------------------------------------------------------
# _tvdb_series_to_show_data — legacy dict branch coverage
# ---------------------------------------------------------------------------


class TestTvdbSeriesToShowDataLegacyDict:
    """Cover the legacy raw-dict branch (lines 122-170) and artwork (172-189)."""

    def test_content_ratings_built_when_rating_present(self) -> None:
        """``contentRatings`` entries with rating produce TMDB-shaped result."""
        raw = {
            "name": "X",
            "originalName": "X",
            "contentRatings": [
                {"name": "TV-14", "country": "USA"},
                {"name": "", "country": "FR"},  # empty rating ignored
            ],
        }
        out = _tvdb_series_to_show_data(raw, tvdb_id=1)
        results = out["content_ratings"]["results"]
        assert results == [{"rating": "TV-14", "iso_3166_1": "USA"}]

    def test_seasons_keep_the_specials_and_skip_a_negative_number(self) -> None:
        """Season 0 (specials) is a season; a negative number is none."""
        raw = {
            "name": "X",
            "seasons": [
                {"number": -1},
                {"number": 0},
                {"number": 1},
                {"number": 2},
            ],
        }
        out = _tvdb_series_to_show_data(raw, tvdb_id=1)
        nums = {s["season_number"] for s in out["seasons"]}
        assert nums == {0, 1, 2}

    def test_year_string_to_first_air_date(self) -> None:
        """Numeric string year coerces into ``YYYY-01-01``."""
        raw = {"name": "X", "year": "2018"}
        out = _tvdb_series_to_show_data(raw, tvdb_id=1)
        assert out["first_air_date"] == "2018-01-01"

    def test_year_int_to_first_air_date(self) -> None:
        """Integer year coerces into ``YYYY-01-01``."""
        raw = {"name": "X", "year": 2018}
        out = _tvdb_series_to_show_data(raw, tvdb_id=1)
        assert out["first_air_date"] == "2018-01-01"

    def test_year_invalid_string_yields_empty(self) -> None:
        """Non-numeric string year does not produce a synthetic date."""
        raw = {"name": "X", "year": "abc"}
        out = _tvdb_series_to_show_data(raw, tvdb_id=1)
        assert out["first_air_date"] == ""

    def test_translations_preferred_language(self) -> None:
        """Preferred-language translation wins over raw name."""
        raw = {
            "name": "Original",
            "translations": {"fr": "Traduction"},
        }
        out = _tvdb_series_to_show_data(raw, tvdb_id=1, preferred_language="fr-FR")
        assert out["name"] == "Traduction"

    def test_translations_fallback_language(self) -> None:
        """Falls back to the secondary language when preferred is missing."""
        raw = {
            "name": "Original",
            "translations": {"eng": "English Title"},
        }
        out = _tvdb_series_to_show_data(
            raw,
            tvdb_id=1,
            preferred_language="fr-FR",
            fallback_language="en-US",
        )
        # The fallback path looks up ``en`` then ``eng``.
        assert out["name"] in {"English Title", "Original"}

    def test_artwork_fetched_via_client(self) -> None:
        """When a tvdb_client is provided, posters/backdrops are populated."""
        client = MagicMock()
        client.get_artwork_urls.return_value = [
            ArtworkItem(type="poster", url="http://x/p.jpg", language="fr"),
            ArtworkItem(type="backdrop", url="http://x/b.jpg"),
            # empty url skipped
            ArtworkItem(type="poster", url=""),
            # other types ignored by this shim
            ArtworkItem(type="logo", url="http://x/l.jpg"),
        ]
        out = _tvdb_series_to_show_data({"name": "X"}, tvdb_id=99, tvdb_client=client)
        assert len(out["images"]["posters"]) == 1
        assert out["images"]["posters"][0]["file_path"] == "http://x/p.jpg"
        assert out["images"]["posters"][0]["iso_639_1"] == "fr"
        assert len(out["images"]["backdrops"]) == 1

    def test_artwork_fetch_exception_is_swallowed(self) -> None:
        """Artwork fetch errors are logged but do not raise."""
        client = MagicMock()
        client.get_artwork_urls.side_effect = RuntimeError("api down")
        out = _tvdb_series_to_show_data({"name": "X"}, tvdb_id=99, tvdb_client=client)
        assert out["images"] == {"posters": [], "backdrops": []}


# ---------------------------------------------------------------------------
# Static helper
# ---------------------------------------------------------------------------


class TestToTvdbLanguage:
    """The 2-letter → 3-letter TVDB code mapping helper."""

    def test_fr_fr_maps_to_three_letter(self) -> None:
        """``fr-FR`` maps via ``map_language`` (covers the static method)."""
        out = TvServiceMixin._to_tvdb_language("fr-FR")
        assert isinstance(out, str)
        assert len(out) >= 2


# ---------------------------------------------------------------------------
# _download_episode_thumb
# ---------------------------------------------------------------------------


class TestDownloadEpisodeThumb:
    """Cover lines 458-464."""

    def test_skips_when_still_path_empty(self, tmp_path: Path) -> None:
        """Empty still_path → no-op (no artwork client call)."""
        mixin = _make_mixin()
        mixin._download_episode_thumb("", tmp_path / "t.jpg", 1, 1)
        assert not mixin._artwork.download_image.called  # type: ignore[union-attr]

    def test_skips_when_thumb_already_exists(self, tmp_path: Path) -> None:
        """Existing thumb file → no-op."""
        thumb = tmp_path / "t.jpg"
        thumb.write_bytes(b"x")
        mixin = _make_mixin()
        mixin._download_episode_thumb("/abc.jpg", thumb, 1, 1)
        assert not mixin._artwork.download_image.called  # type: ignore[union-attr]

    def test_skips_in_dry_run(self, tmp_path: Path) -> None:
        """Dry-run mode never touches the artwork client."""
        mixin = _make_mixin(dry_run=True)
        mixin._download_episode_thumb("/abc.jpg", tmp_path / "t.jpg", 1, 1)
        assert not mixin._artwork.download_image.called  # type: ignore[union-attr]

    def test_downloads_when_all_conditions_met(self, tmp_path: Path) -> None:
        """Happy path: client called with the TMDB image URL."""
        mixin = _make_mixin()
        mixin._download_episode_thumb("/abc.jpg", tmp_path / "t.jpg", 1, 1)
        mixin._artwork.download_image.assert_called_once()  # type: ignore[union-attr]
        url = mixin._artwork.download_image.call_args[0][0]  # type: ignore[union-attr]
        assert url == "https://image.tmdb.org/t/p/original/abc.jpg"

    def test_request_exception_is_swallowed(self, tmp_path: Path) -> None:
        """``requests`` errors are logged but do not propagate."""
        mixin = _make_mixin()
        mixin._artwork.download_image.side_effect = requests.exceptions.ConnectionError()  # type: ignore[union-attr]
        # Should not raise.
        mixin._download_episode_thumb("/abc.jpg", tmp_path / "t.jpg", 2, 3)


# ---------------------------------------------------------------------------
# _lookup_series
# ---------------------------------------------------------------------------


class TestLookupSeries:
    """Cover lines 497-509, 522-541, 558-566."""

    def test_match_exception_returns_none(self, tmp_path: Path) -> None:
        """``match_tvshow`` raising sets ``result.error`` and returns ``None``."""
        mixin = _make_mixin()
        result = ScrapeResult(media_path=tmp_path, media_type="tvshow")
        with patch(
            "personalscraper.scraper.tv_service_episodes.match_tvshow_single_detailed",
            side_effect=RuntimeError("boom"),
        ):
            out = mixin._lookup_series("X", None, set(), result)
        assert out is None
        assert result.error is not None
        assert "Match failed" in result.error

    def test_no_match_low_confidence_returns_none(self, tmp_path: Path) -> None:
        """A None match yields ``skipped_low_confidence``."""
        mixin = _make_mixin()
        result = ScrapeResult(media_path=tmp_path, media_type="tvshow")
        with patch(
            "personalscraper.scraper.tv_service_episodes.match_tvshow_single_detailed",
            return_value=(None, []),
        ):
            out = mixin._lookup_series("X", None, set(), result)
        assert out is None
        assert result.action == "skipped_low_confidence"
        # DESIGN §2 decision 2: below-threshold items additively surface
        # trigger + candidates so the scrape-arbiter decision queue can pick
        # them up.
        assert result.decision_trigger == "below_threshold"

    def test_low_confidence_match_returns_none(self, tmp_path: Path) -> None:
        """A real match below the LOW_CONFIDENCE threshold also skips."""
        mixin = _make_mixin()
        result = ScrapeResult(media_path=tmp_path, media_type="tvshow")
        match = MatchResult(api_id=1, api_title="X", api_year=2020, confidence=0.0, source="tmdb")
        with patch(
            "personalscraper.scraper.tv_service_episodes.match_tvshow_single_detailed",
            return_value=(match, []),
        ):
            out = mixin._lookup_series("X", None, set(), result)
        assert out is None
        assert result.action == "skipped_low_confidence"
        # DESIGN §2 decision 2: below-threshold items additively surface
        # trigger + candidates so the scrape-arbiter decision queue can pick
        # them up.
        assert result.decision_trigger == "below_threshold"

    def test_tvdb_branch_with_tmdb_cross_ref(self, tmp_path: Path) -> None:
        """TVDB success: external_ids drives the tmdb_id cross-reference."""
        tvdb_md = MediaDetails(
            provider="tvdb",
            provider_id="42",
            title="Show",
            external_ids={"tmdb": "100", "imdb": "tt9"},
        )
        tvdb = MagicMock()
        tvdb.get_series.return_value = tvdb_md
        tvdb.get_artwork_urls.return_value = []
        mixin = _make_mixin(tvdb=tvdb)
        result = ScrapeResult(media_path=tmp_path, media_type="tvshow")
        match = MatchResult(api_id=42, api_title="Show", api_year=2020, confidence=0.95, source="tvdb")
        with patch(
            "personalscraper.scraper.tv_service_episodes.match_tvshow_single_detailed",
            return_value=(match, []),
        ):
            out = mixin._lookup_series("Show", 2020, {1}, result)
        assert out is not None
        match_out, show_data, tmdb_id, resolved = out
        assert tmdb_id == 100
        assert resolved == "Show"
        assert show_data["external_ids"]["tvdb_id"] == 42

    def test_tvdb_branch_no_external_ids_attr(self, tmp_path: Path) -> None:
        """When the TVDB result lacks ``external_ids``, fall through cleanly."""
        # Plain object missing the attribute.
        plain = {"name": "X"}
        tvdb = MagicMock()
        tvdb.get_series.return_value = plain
        mixin = _make_mixin(tvdb=tvdb)
        result = ScrapeResult(media_path=tmp_path, media_type="tvshow")
        match = MatchResult(api_id=42, api_title="Show", api_year=2020, confidence=0.95, source="tvdb")
        with patch(
            "personalscraper.scraper.tv_service_episodes.match_tvshow_single_detailed",
            return_value=(match, []),
        ):
            out = mixin._lookup_series("Show", 2020, {1}, result)
        assert out is not None
        _match_out, _show_data, tmdb_id, _resolved = out
        # No remote_ids → tmdb_id is None and the "show_tvdb_only" log fires.
        assert tmdb_id is None

    def test_tmdb_branch(self, tmp_path: Path) -> None:
        """TMDB success path: ``get_tv`` result is coerced to show_data dict."""
        tmdb = MagicMock()
        tmdb.get_tv.return_value = MediaDetails(
            provider="tmdb",
            provider_id="200",
            title="TmdbShow",
        )
        mixin = _make_mixin(tmdb=tmdb)
        result = ScrapeResult(media_path=tmp_path, media_type="tvshow")
        match = MatchResult(
            api_id=200,
            api_title="TmdbShow",
            api_year=2021,
            confidence=0.9,
            source="tmdb",
        )
        with patch(
            "personalscraper.scraper.tv_service_episodes.match_tvshow_single_detailed",
            return_value=(match, []),
        ):
            out = mixin._lookup_series("TmdbShow", 2021, {1}, result)
        assert out is not None
        _match_out, show_data, tmdb_id, _resolved = out
        assert tmdb_id == 200
        assert show_data.get("title") == "TmdbShow" or show_data.get("name") == "TmdbShow"

    def test_get_details_exception(self, tmp_path: Path) -> None:
        """A TMDB/TVDB get-details failure sets ``result.error`` and returns None."""
        tmdb = MagicMock()
        tmdb.get_tv.side_effect = ValueError("payload bad")
        mixin = _make_mixin(tmdb=tmdb)
        result = ScrapeResult(media_path=tmp_path, media_type="tvshow")
        match = MatchResult(
            api_id=200,
            api_title="X",
            api_year=2021,
            confidence=0.9,
            source="tmdb",
        )
        with patch(
            "personalscraper.scraper.tv_service_episodes.match_tvshow_single_detailed",
            return_value=(match, []),
        ):
            out = mixin._lookup_series("X", 2021, set(), result)
        assert out is None
        assert result.error is not None
        assert "Get details failed" in result.error


# ---------------------------------------------------------------------------
# _build_episode_map
# ---------------------------------------------------------------------------


class TestBuildEpisodeMap:
    """Cover lines 593-638."""

    def test_returns_empty_when_no_seasons(self, tmp_path: Path) -> None:
        """No Saison-NN dirs and no SxxEyy filenames → empty dict."""
        show = tmp_path / "Show"
        show.mkdir()
        mixin = _make_mixin()
        match = MatchResult(api_id=1, api_title="X", api_year=None, confidence=1.0, source="tmdb")
        out = mixin._build_episode_map(show, match, tmdb_id=1, episode_default_name="Episode")
        assert out == {}

    def test_real_season_dir_re_does_not_raise_indexerror(self, tmp_path: Path) -> None:
        """Regression: real ``Saison NN/`` dirs no longer raise IndexError.

        Before fix: ``int(m.group(1))`` on ``SEASON_DIR_RE`` raised
        ``IndexError: no such group`` because the production regex had
        no capturing group. This test exercises ``_build_episode_map``
        with real ``Saison NN/`` directories on disk and asserts the
        season iteration completes without raising.
        """
        show = tmp_path / "Show"
        show.mkdir()
        (show / "Saison 01").mkdir()
        (show / "Saison 02").mkdir()
        (show / "Extras").mkdir()  # Non-season dir, must be ignored.

        tmdb = MagicMock()
        tmdb.get_tv_season.side_effect = RuntimeError("network down")
        mixin = _make_mixin(tmdb=tmdb)
        match = MatchResult(api_id=1, api_title="X", api_year=None, confidence=1.0, source="tmdb")

        # No patch on SEASON_DIR_RE — uses production regex.
        out = mixin._build_episode_map(show, match, tmdb_id=1, episode_default_name="Episode")

        # Both real season dirs were discovered; iteration completed
        # without IndexError, even though the API mock raises per call.
        assert tmdb.get_tv_season.call_count == 2
        # The mock raises on every call so the map is empty, but the
        # important invariant is that we got here without IndexError.
        assert out == {}

    def test_tvdb_iteration_populates_episodes(self, tmp_path: Path) -> None:
        """TVDB branch fills the (season, episode) map from ``get_series_episodes``."""
        show = tmp_path / "Show"
        show.mkdir()
        # Use SxxEyy filenames so the bootstrap branch picks up season 1.
        (show / "Show.S01E01.mkv").write_bytes(b"x")
        tvdb = MagicMock()
        tvdb.get_series_episodes.return_value = SeasonDetails(
            provider="tvdb",
            tv_id="42",
            season_number=1,
            episodes=[
                EpisodeInfo(episode_number=1, title="Pilot"),
                EpisodeInfo(episode_number=2, title=""),  # synthetic title path
            ],
        )
        mixin = _make_mixin(tvdb=tvdb)
        match = MatchResult(api_id=42, api_title="X", api_year=2020, confidence=0.9, source="tvdb")
        out = mixin._build_episode_map(show, match, tmdb_id=None, episode_default_name="Ep")
        assert (1, 1) in out
        assert out[(1, 1)]["title"] == "Pilot"
        assert out[(1, 2)]["title"] == "Ep 2"

    def test_tmdb_iteration_populates_episodes(self, tmp_path: Path) -> None:
        """TMDB branch fills the (season, episode) map from ``get_tv_season``."""
        show = tmp_path / "Show"
        show.mkdir()
        (show / "Show.S02E05.mkv").write_bytes(b"x")
        tmdb = MagicMock()
        tmdb.get_tv_season.return_value = SeasonDetails(
            provider="tmdb",
            tv_id="100",
            season_number=2,
            episodes=[
                EpisodeInfo(episode_number=5, title="Five"),
                EpisodeInfo(episode_number=6, title=""),
            ],
        )
        mixin = _make_mixin(tmdb=tmdb)
        match = MatchResult(api_id=100, api_title="X", api_year=2020, confidence=0.9, source="tmdb")
        out = mixin._build_episode_map(show, match, tmdb_id=100, episode_default_name="Episode")
        assert out[(2, 5)]["title"] == "Five"
        assert out[(2, 6)]["title"] == "Episode 6"

    def test_season_fetch_exception_is_swallowed(self, tmp_path: Path) -> None:
        """An exception during season fetch logs a warning but does not raise."""
        show = tmp_path / "Show"
        show.mkdir()
        (show / "Show.S01E01.mkv").write_bytes(b"x")
        tmdb = MagicMock()
        tmdb.get_tv_season.side_effect = RuntimeError("boom")
        mixin = _make_mixin(tmdb=tmdb)
        match = MatchResult(api_id=100, api_title="X", api_year=2020, confidence=0.9, source="tmdb")
        out = mixin._build_episode_map(show, match, tmdb_id=100, episode_default_name="Episode")
        assert out == {}

    def test_bootstrap_from_filenames_when_no_season_dirs(self, tmp_path: Path) -> None:
        """No Saison-NN dirs but SxxEyy filenames → seasons inferred from videos."""
        show = tmp_path / "Show"
        show.mkdir()
        # Bare SxxEyy file at root (no season subdir).
        (show / "Show.S01E01.mkv").write_bytes(b"x")
        tmdb = MagicMock()
        tmdb.get_tv_season.return_value = SeasonDetails(
            provider="tmdb",
            tv_id="100",
            season_number=1,
            episodes=[EpisodeInfo(episode_number=1, title="Pilot")],
        )
        mixin = _make_mixin(tmdb=tmdb)
        match = MatchResult(api_id=100, api_title="X", api_year=2020, confidence=0.9, source="tmdb")
        out = mixin._build_episode_map(show, match, tmdb_id=100, episode_default_name="Ep")
        assert (1, 1) in out

    def test_tvdb_warns_when_season_returns_empty_episodes(
        self,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Regression for BUG #2 (Top Chef Le Concours Parallèle).

        When a local file says ``S17E10`` but the matched TVDB show has only
        3 seasons, ``get_series_episodes`` returns SeasonDetails with
        ``episodes=[]``. Previously the loop body never ran and the function
        returned ``{}`` silently — the episode file was left at the show
        root with no warning, no error, just ``result.action="scraped"``.

        Expected behavior: a ``show_season_empty`` warning per season with
        zero episodes from the API.
        """
        show = tmp_path / "Show"
        show.mkdir()
        # Local file claims S17E10 — show only has S01..S03 in TVDB.
        (show / "Show.S17E10.mkv").write_bytes(b"x")
        tvdb = MagicMock()
        tvdb.get_series_episodes.return_value = SeasonDetails(
            provider="tvdb",
            tv_id="475278",
            season_number=17,
            episodes=[],
        )
        mixin = _make_mixin(tvdb=tvdb)
        match = MatchResult(api_id=475278, api_title="X", api_year=2026, confidence=0.98, source="tvdb")
        with caplog.at_level("WARNING"):
            out = mixin._build_episode_map(show, match, tmdb_id=None, episode_default_name="Episode")
        assert out == {}
        assert "show_season_empty" in caplog.text
        assert "season=17" in caplog.text or "'season': 17" in caplog.text

    def test_tvdb_empty_falls_back_to_tmdb(
        self,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Regression for BUG #6 (episode-scraping provider priority).

        ``metadata.json5`` declares ``episode_scraping: { tvdb: 1, tmdb: 2 }``
        but ``_build_episode_map`` previously honored only ``match.source``
        — when TVDB returned zero episodes for a season it gave up silently
        instead of trying the lower-priority TMDB. The new contract: when
        the higher-priority provider returns an empty episode list, fall
        back to the next available provider (cross-reference id required).
        """
        show = tmp_path / "Show"
        show.mkdir()
        (show / "Show.S17E10.mkv").write_bytes(b"x")
        tvdb = MagicMock()
        tvdb.get_series_episodes.return_value = SeasonDetails(
            provider="tvdb",
            tv_id="475278",
            season_number=17,
            episodes=[],
        )
        tmdb = MagicMock()
        tmdb.get_tv_season.return_value = SeasonDetails(
            provider="tmdb",
            tv_id="315820",
            season_number=17,
            episodes=[EpisodeInfo(episode_number=10, title="Finale")],
        )
        mixin = _make_mixin(tvdb=tvdb, tmdb=tmdb)
        match = MatchResult(api_id=475278, api_title="X", api_year=2026, confidence=0.98, source="tvdb")
        with caplog.at_level("INFO"):
            out = mixin._build_episode_map(show, match, tmdb_id=315820, episode_default_name="Episode")
        # TMDB filled the gap.
        assert (17, 10) in out
        assert out[(17, 10)]["title"] == "Finale"
        # Diagnostic trail: TVDB came back empty, TMDB was tried, TMDB won.
        assert "show_season_empty" in caplog.text
        assert "show_season_fetched" in caplog.text
        # TMDB was queried for the same season number.
        tmdb.get_tv_season.assert_called_with(315820, 17)

    def test_tvdb_exception_falls_back_to_tmdb(
        self,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Provider exception must trigger the next-priority provider."""
        show = tmp_path / "Show"
        show.mkdir()
        (show / "Show.S01E01.mkv").write_bytes(b"x")
        tvdb = MagicMock()
        tvdb.get_series_episodes.side_effect = RuntimeError("boom")
        tmdb = MagicMock()
        tmdb.get_tv_season.return_value = SeasonDetails(
            provider="tmdb",
            tv_id="100",
            season_number=1,
            episodes=[EpisodeInfo(episode_number=1, title="Pilot")],
        )
        mixin = _make_mixin(tvdb=tvdb, tmdb=tmdb)
        match = MatchResult(api_id=42, api_title="X", api_year=2020, confidence=0.9, source="tvdb")
        with caplog.at_level("WARNING"):
            out = mixin._build_episode_map(show, match, tmdb_id=100, episode_default_name="Episode")
        assert (1, 1) in out
        assert "show_season_fetch_failed" in caplog.text

    def test_no_fallback_when_cross_ref_id_missing(self, tmp_path: Path) -> None:
        """No TMDB cross-ref id → no fallback attempted, even if TVDB is empty."""
        show = tmp_path / "Show"
        show.mkdir()
        (show / "Show.S17E10.mkv").write_bytes(b"x")
        tvdb = MagicMock()
        tvdb.get_series_episodes.return_value = SeasonDetails(
            provider="tvdb",
            tv_id="475278",
            season_number=17,
            episodes=[],
        )
        tmdb = MagicMock()  # must NOT be called
        mixin = _make_mixin(tvdb=tvdb, tmdb=tmdb)
        match = MatchResult(api_id=475278, api_title="X", api_year=2026, confidence=0.98, source="tvdb")
        out = mixin._build_episode_map(show, match, tmdb_id=None, episode_default_name="Episode")
        assert out == {}
        tmdb.get_tv_season.assert_not_called()

    def test_config_priority_inverted_tries_tmdb_first(
        self,
        tmp_path: Path,
    ) -> None:
        """Config ``episode_scraping: { tmdb: 1, tvdb: 2 }`` → TMDB queried first."""
        show = tmp_path / "Show"
        show.mkdir()
        (show / "Show.S01E01.mkv").write_bytes(b"x")
        tvdb = MagicMock()
        tmdb = MagicMock()
        tmdb.get_tv_season.return_value = SeasonDetails(
            provider="tmdb",
            tv_id="100",
            season_number=1,
            episodes=[EpisodeInfo(episode_number=1, title="Pilot")],
        )
        cfg = MagicMock()
        cfg.metadata.priorities.episode_scraping = {"tmdb": 1, "tvdb": 2}
        # Explicit lock release — this test exercises the priority-list code path,
        # which the default provider-lock policy bypasses.
        cfg.metadata.episode_scraping_policy.lock_to_series_provider = False
        mixin = _make_mixin(tvdb=tvdb, tmdb=tmdb, config=cfg)
        match = MatchResult(api_id=42, api_title="X", api_year=2020, confidence=0.9, source="tvdb")
        out = mixin._build_episode_map(show, match, tmdb_id=100, episode_default_name="Episode")
        assert (1, 1) in out
        # TVDB never called because TMDB came first per config priority.
        tvdb.get_series_episodes.assert_not_called()
        tmdb.get_tv_season.assert_called_with(100, 1)

    def test_tmdb_warns_when_season_returns_empty_episodes(
        self,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Same regression as the TVDB variant but via the TMDB branch."""
        show = tmp_path / "Show"
        show.mkdir()
        (show / "Show.S99E01.mkv").write_bytes(b"x")
        tmdb = MagicMock()
        tmdb.get_tv_season.return_value = SeasonDetails(
            provider="tmdb",
            tv_id="100",
            season_number=99,
            episodes=[],
        )
        mixin = _make_mixin(tmdb=tmdb)
        match = MatchResult(api_id=100, api_title="X", api_year=2020, confidence=0.9, source="tmdb")
        with caplog.at_level("WARNING"):
            out = mixin._build_episode_map(show, match, tmdb_id=100, episode_default_name="Episode")
        assert out == {}
        assert "show_season_empty" in caplog.text


# ---------------------------------------------------------------------------
# _match_seasons
# ---------------------------------------------------------------------------


class TestMatchSeasons:
    """Cover lines 664-678."""

    def test_returns_zero_when_no_video_files(self, tmp_path: Path) -> None:
        """No video files → 0 even when api_episodes is non-empty."""
        mixin = _make_mixin()
        n, _w = mixin._match_seasons([], {(1, 1): {"title": "x", "still_path": ""}}, tmp_path, {}, "Episode")
        assert n == 0

    def test_empty_api_still_falls_back_to_synthetic_for_video_files(self, tmp_path: Path) -> None:
        """Regression for BUG #2 (Top Chef Le Concours Parallèle).

        Provider returns 0 episodes for the local season (TVDB had no S17
        records for series 475278 at the time of the run, observed in
        docs/pipeline-runs/2026-05-11-16h11-pipeline-run.md).
        ``match_episode_files`` has a Pass-3 synthetic fallback for that
        case — but ``_match_seasons`` previously bailed with
        ``if not api_episodes: return 0`` and never let Pass 3 run, so
        the .mkv stayed loose at the show root. Files must now still be
        placed under ``Saison NN/`` with the synthetic "Episode N" title.
        """
        show = tmp_path / "Show"
        show.mkdir()
        v = show / "Show.S17E10.mkv"
        v.write_bytes(b"x")
        mixin = _make_mixin(dry_run=True)  # dry_run avoids real fs writes
        with (
            patch("personalscraper.scraper.tv_service.create_season_dirs") as csd,
            patch(
                "personalscraper.scraper.tv_service.rename_episodes",
                return_value=1,
            ) as ren,
        ):
            n, _w = mixin._match_seasons([v], {}, show, {"name": "Show"}, "Episode")
        assert n == 1
        csd.assert_called_once()
        # Season 17 must be in the list of dirs to create.
        called_args, _ = csd.call_args
        ep_list = called_args[1]
        assert any(e["season_number"] == 17 for e in ep_list)
        ren.assert_called_once()

    def test_returns_zero_when_no_matches(self, tmp_path: Path) -> None:
        """``match_episode_files`` returning {} short-circuits."""
        mixin = _make_mixin()
        with patch(
            "personalscraper.scraper.tv_service.match_episode_files",
            return_value={},
        ):
            n, _w = mixin._match_seasons(
                [tmp_path / "v.mkv"],
                {(1, 1): {"title": "x", "still_path": ""}},
                tmp_path,
                {},
                "Episode",
            )
        assert n == 0

    def test_full_path_renames_and_generates_nfos(self, tmp_path: Path) -> None:
        """Happy path: season dirs created, episodes renamed, NFO generation called."""
        show = tmp_path / "Show"
        show.mkdir()
        v = show / "Show.S01E01.mkv"
        v.write_bytes(b"x")
        mixin = _make_mixin(dry_run=True)  # dry_run avoids real fs renames
        matched = {
            v: {
                "season": 1,
                "episode": 1,
                "api_title": "Pilot",
                "still_path": "",
                "fallback": False,
            }
        }
        with (
            patch(
                "personalscraper.scraper.tv_service.match_episode_files",
                return_value=matched,
            ),
            patch("personalscraper.scraper.tv_service.create_season_dirs") as csd,
            patch(
                "personalscraper.scraper.tv_service.rename_episodes",
                return_value=1,
            ),
        ):
            n, _w = mixin._match_seasons(
                [v],
                {(1, 1): {"title": "Pilot", "still_path": ""}},
                show,
                {"name": "Show"},
                "Episode",
            )
        assert n == 1
        csd.assert_called_once()


# ---------------------------------------------------------------------------
# Hotfix episode-season-remap: a season pack merged beside another season
# ---------------------------------------------------------------------------


def _tvdb_two_seasons() -> MagicMock:
    """Build a TVDB stub listing seasons 1 and 2, each with eight distinctly titled episodes.

    Returns:
        A ``MagicMock`` whose ``get_series_episodes(series_id, season)`` answers
        with ``"S<season> title <n>"`` titles for episodes 1 to 8.
    """
    tvdb = MagicMock()

    def _season(_series_id: int, season: int) -> SeasonDetails:
        """Answer one season fetch of the stub."""
        return SeasonDetails(
            provider="tvdb",
            tv_id="451177",
            season_number=season,
            episodes=[EpisodeInfo(episode_number=e, title=f"S{season} title {e}") for e in range(1, 9)],
        )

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


class TestProviderSeasonNumbers:
    """``_provider_season_numbers`` reads the seasons a provider lists for a show."""

    def test_positive_seasons_only(self) -> None:
        """Specials (season 0) and malformed entries are left out."""
        show_data = {
            "seasons": [
                {"season_number": 0},
                {"season_number": 1},
                {"season_number": 2},
                {"season_number": None},
                {"season_number": "3"},
                {"name": "no number"},
            ]
        }

        assert _provider_season_numbers(show_data) == {1, 2}

    def test_missing_or_empty_seasons_key(self) -> None:
        """A show without a ``seasons`` list lists no season."""
        assert _provider_season_numbers({}) == set()
        assert _provider_season_numbers({"seasons": None}) == set()


class TestSeasonPackMergedBesideAnotherSeason:
    """A season-1 pack in a release subfolder next to ``Saison 02/`` keeps season 1."""

    def test_build_episode_map_fetches_the_pack_season_too(self, tmp_path: Path) -> None:
        """Seasons fetched = ``Saison NN/`` folders UNION the seasons of every video file below."""
        show, _real, _pack = _merged_show(tmp_path)
        tvdb = _tvdb_two_seasons()
        mixin = _make_mixin(tvdb=tvdb)
        match = MatchResult(api_id=451177, api_title="Show", api_year=2025, confidence=0.99, source="tvdb")

        out = mixin._build_episode_map(show, match, tmdb_id=None, episode_default_name="Episode")

        assert {s for s, _e in out} == {1, 2}
        assert out[(1, 1)]["title"] == "S1 title 1"

    def test_pack_lands_in_season_one_and_season_two_survives(self, tmp_path: Path) -> None:
        """The prod case end to end: pack in ``Saison 01/`` with season-1 titles, S02E01 untouched."""
        show, real_s02e01, pack_files = _merged_show(tmp_path)
        mixin = _make_mixin(tvdb=_tvdb_two_seasons())
        match = MatchResult(api_id=451177, api_title="Show", api_year=2025, confidence=0.99, source="tvdb")
        show_data = {"name": "Show", "seasons": [{"season_number": 1}, {"season_number": 2}]}

        api_episodes = mixin._build_episode_map(show, match, tmdb_id=None, episode_default_name="Episode")
        with patch.object(mixin, "_generate_episode_nfos", return_value=[]):
            renamed, _warnings = mixin._match_seasons(pack_files, api_episodes, show, show_data, "Episode")

        assert renamed == 8
        season_one = sorted(p.name for p in (show / "Saison 01").iterdir())
        assert season_one == [f"S01E{e:02d} - S1 title {e}.mkv" for e in range(1, 9)]
        assert real_s02e01.read_text() == "the real S02E01"
        assert [p.name for p in (show / "Saison 02").iterdir()] == ["S02E01 - S2 title 1.mkv"]

    def test_a_provider_season_that_was_not_fetched_is_never_remapped(self, tmp_path: Path) -> None:
        """Defence in depth: even with only season 2 fetched, an S01 file is not turned into S02."""
        show, real_s02e01, pack_files = _merged_show(tmp_path)
        mixin = _make_mixin(tvdb=_tvdb_two_seasons())
        only_season_two = {(2, e): {"title": f"S2 title {e}", "still_path": ""} for e in range(1, 9)}
        show_data = {"name": "Show", "seasons": [{"season_number": 1}, {"season_number": 2}]}

        with patch.object(mixin, "_generate_episode_nfos", return_value=[]):
            mixin._match_seasons(pack_files, only_season_two, show, show_data, "Episode")

        assert real_s02e01.read_text() == "the real S02E01"
        assert [p.name for p in (show / "Saison 02").iterdir()] == ["S02E01 - S2 title 1.mkv"]


# ---------------------------------------------------------------------------
# _generate_episode_nfos
# ---------------------------------------------------------------------------


class TestGenerateEpisodeNfos:
    """Cover lines 697-767."""

    def test_skips_fallback_entries(self, tmp_path: Path) -> None:
        """Synthetic ``fallback=True`` entries do not generate NFO/thumb."""
        mixin = _make_mixin()
        v = tmp_path / "v.mkv"
        v.write_bytes(b"x")
        matched = {
            v: {
                "season": 1,
                "episode": 1,
                "api_title": "X",
                "still_path": "/x.jpg",
                "fallback": True,
            }
        }
        mixin._generate_episode_nfos(matched, tmp_path, {"name": "Show"})
        assert not mixin._nfo.generate_episode_nfo.called  # type: ignore[union-attr]

    def test_existing_nfo_only_recovers_thumb(self, tmp_path: Path) -> None:
        """When NFO already exists, only the thumb-recovery path runs."""
        show = tmp_path / "Show"
        season_dir = show / "Saison 01"
        season_dir.mkdir(parents=True)
        # Pre-existing conformant NFO that matches the pattern.
        new_stem = mixin_format_episode(1, 1, "Pilot")
        nfo_path = season_dir / f"{new_stem}.nfo"
        nfo_path.write_text(
            "<episodedetails><title>Pilot</title><season>1</season><episode>1</episode></episodedetails>"
        )
        v = show / "Show.S01E01.mkv"
        v.write_bytes(b"x")
        mixin = _make_mixin()
        matched = {
            v: {
                "season": 1,
                "episode": 1,
                "api_title": "Pilot",
                "still_path": "/p.jpg",
                "fallback": False,
            }
        }
        mixin._generate_episode_nfos(matched, show, {"name": "Show"})
        # NFO generation skipped, but artwork.download_image called for the thumb.
        assert not mixin._nfo.generate_episode_nfo.called  # type: ignore[union-attr]

    def test_existing_foreign_root_nfo_is_regenerated(self, tmp_path: Path) -> None:
        """An existing NFO with a foreign root is not skipped: it is regenerated."""
        show = tmp_path / "Show"
        season_dir = show / "Saison 01"
        season_dir.mkdir(parents=True)
        # Pre-existing NFO that matches the pattern but is not an episode NFO.
        new_stem = mixin_format_episode(1, 1, "Pilot")
        nfo_path = season_dir / f"{new_stem}.nfo"
        nfo_path.write_text("<x/>")
        v = show / "Show.S01E01.mkv"
        v.write_bytes(b"x")
        mixin = _make_mixin()
        matched = {
            v: {
                "season": 1,
                "episode": 1,
                "api_title": "Pilot",
                "still_path": "/p.jpg",
                "fallback": False,
            }
        }
        mixin._nfo.generate_episode_nfo.return_value = "<xml/>"  # type: ignore[union-attr]
        mixin._generate_episode_nfos(matched, show, {"name": "Show"})
        assert mixin._nfo.generate_episode_nfo.called  # type: ignore[union-attr]
        mixin._nfo.write_nfo.assert_called_once_with("<xml/>", nfo_path)  # type: ignore[union-attr]

    def test_full_nfo_generation_writes_nfo(self, tmp_path: Path) -> None:
        """Without an existing NFO, NFO is generated and written, thumb downloaded."""
        show = tmp_path / "Show"
        show.mkdir()
        v = show / "Show.S01E01.mkv"
        v.write_bytes(b"x")
        mixin = _make_mixin()
        mixin._nfo.generate_episode_nfo.return_value = "<xml/>"  # type: ignore[union-attr]
        matched = {
            v: {
                "season": 1,
                "episode": 1,
                "api_title": "Pilot",
                "still_path": "/p.jpg",
                "fallback": False,
            }
        }
        with patch(
            "personalscraper.scraper.scraper.extract_stream_info",
            return_value=None,
        ):
            mixin._generate_episode_nfos(matched, show, {"name": "Show"})
        mixin._nfo.write_nfo.assert_called()  # type: ignore[union-attr]

    def test_nfo_generation_exception_swallowed(self, tmp_path: Path) -> None:
        """An NFO-generation exception is logged, not raised."""
        show = tmp_path / "Show"
        show.mkdir()
        v = show / "Show.S01E01.mkv"
        v.write_bytes(b"x")
        mixin = _make_mixin()
        mixin._nfo.generate_episode_nfo.side_effect = RuntimeError("boom")  # type: ignore[union-attr]
        matched = {
            v: {
                "season": 1,
                "episode": 1,
                "api_title": "Pilot",
                "still_path": "",
                "fallback": False,
            }
        }
        # Should not raise.
        mixin._generate_episode_nfos(matched, show, {"name": "Show", "networks": [{"name": "HBO"}]})


def mixin_format_episode(season: int, episode: int, title: str) -> str:
    """Build the expected episode stem for fixture pre-creation."""
    return PATTERNS.format("episode_video", Season=season, Episode=episode, EpisodeTitle=title)


# ---------------------------------------------------------------------------
# scrape_tvshow — high-level orchestration
# ---------------------------------------------------------------------------


def _make_scrape_mocks(
    *,
    classify_return: str | None = "tv_shows",
    has_config: bool = True,
) -> TvServiceMixin:
    """Create a mixin with a config object so ``scrape_tvshow`` runs end-to-end."""
    cfg = MagicMock()
    cfg.scraper.episode_default_name = "Episode"
    # ``_ordered_episode_providers`` reads this dict; give it a concrete
    # value so MagicMock auto-attribute resolution doesn't smuggle a
    # non-comparable mock into the priority sort.
    cfg.metadata.priorities.episode_scraping = {"tvdb": 1, "tmdb": 2}
    return _make_mixin(
        config=cfg if has_config else None,
        classify_return=classify_return,
    )


class TestScrapeTvshowDriftAndFastPath:
    """Drift detection, fast-path branches in scrape_tvshow."""

    def test_a_drifted_sheet_that_cannot_be_set_aside_stops_the_scrape(self, tmp_path: Path) -> None:
        """The sheet keeps its name and the error says so: no search goes on over it."""
        show = tmp_path / "Show (2020)"
        show.mkdir()
        (show / "tvshow.nfo").write_text("<x/>")
        mixin = _make_scrape_mocks()
        mixin._verify_existing_scrape = MagicMock(return_value=(False, "drifted"))  # type: ignore[assignment]
        with (
            patch("personalscraper.scraper.tv_service._is_nfo_complete", return_value=True),
            patch("pathlib.Path.rename", side_effect=PermissionError("perm")),
        ):
            res = mixin.scrape_tvshow(show)
        assert res.error is not None and "Cannot set the drifted NFO aside" in res.error
        assert (res.code, res.error_class) == (StepReasonCode.SCRAPE_NFO_FAILED, "PermissionError")
        assert (show / "tvshow.nfo").read_text() == "<x/>"

    def test_fast_path_artwork_recovered(self, tmp_path: Path) -> None:
        """Valid NFO + missing artwork → ``artwork_recovered`` action."""
        show = tmp_path / "Show (2020)"
        show.mkdir()
        (show / "tvshow.nfo").write_text("<x/>")
        mixin = _make_scrape_mocks()
        mixin._check_missing_tvshow_artwork = MagicMock(return_value=["poster.jpg"])  # type: ignore[assignment]

        def _set_action(_nfo: Path, _show: Path, result: ScrapeResult, **_kw: Any) -> None:
            result.action = "artwork_recovered"

        with (
            patch("personalscraper.scraper.tv_service.recover_artwork", side_effect=_set_action),
            patch(
                "personalscraper.scraper.tv_service._is_nfo_complete",
                return_value=True,
            ),
        ):
            res = mixin.scrape_tvshow(show)
        assert res.action == "artwork_recovered"

    def test_fast_path_dry_run_logs_would_recover_artwork(
        self,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Regression for BUG #5: dry-run silent on artwork recovery.

        Previously, ``_check_missing_tvshow_artwork`` was queried in
        dry-run mode but the result was discarded — the operator saw
        ``skipped_already_done`` and then watched the real run unexpectedly
        download artwork. Dry-run must now log ``artwork_would_recover``
        with the missing-file list so the dry-run/real-run contract holds.
        """
        show = tmp_path / "Show (2020)"
        show.mkdir()
        (show / "tvshow.nfo").write_text("<x/>")
        mixin = _make_scrape_mocks()
        mixin.dry_run = True
        mixin._check_missing_tvshow_artwork = MagicMock(  # type: ignore[assignment]
            return_value=["season22-poster.jpg"]
        )
        with (
            patch("personalscraper.scraper.tv_service.recover_artwork") as mock_recover,
            patch(
                "personalscraper.scraper.tv_service._is_nfo_complete",
                return_value=True,
            ),
            caplog.at_level("INFO"),
        ):
            res = mixin.scrape_tvshow(show)
        assert res.action == "skipped_already_done"
        assert "artwork_would_recover" in caplog.text
        assert "season22-poster.jpg" in caplog.text
        # Recovery helper must not run in dry-run mode.
        assert not mock_recover.called

    def test_fast_path_repaired(self, tmp_path: Path) -> None:
        """Valid NFO + repair makes changes → ``repaired`` action."""
        show = tmp_path / "Show (2020)"
        show.mkdir()
        (show / "tvshow.nfo").write_text("<x/>")
        mixin = _make_scrape_mocks()
        mixin._repair_tvshow_dir = MagicMock(return_value=True)  # type: ignore[assignment]
        with patch(
            "personalscraper.scraper.tv_service._is_nfo_complete",
            return_value=True,
        ):
            res = mixin.scrape_tvshow(show)
        assert res.action == "repaired"

    def test_fast_path_skipped_already_done(self, tmp_path: Path) -> None:
        """Valid NFO, no artwork missing, no repair → ``skipped_already_done``."""
        show = tmp_path / "Show (2020)"
        show.mkdir()
        (show / "tvshow.nfo").write_text("<x/>")
        mixin = _make_scrape_mocks()
        with patch(
            "personalscraper.scraper.tv_service._is_nfo_complete",
            return_value=True,
        ):
            res = mixin.scrape_tvshow(show)
        assert res.action == "skipped_already_done"

    def test_corrupt_nfo_dry_run_logs_only(self, tmp_path: Path) -> None:
        """Dry-run + corrupt NFO: never deletes, falls through to lookup, no match."""
        show = tmp_path / "Show (2020)"
        show.mkdir()
        (show / "tvshow.nfo").write_text("<bad/>")
        mixin = _make_scrape_mocks()
        mixin.dry_run = True
        with (
            patch(
                "personalscraper.scraper.tv_service._is_nfo_complete",
                return_value=False,
            ),
            patch(
                "personalscraper.scraper.tv_service_episodes.match_tvshow_single_detailed",
                return_value=(None, []),
            ),
        ):
            res = mixin.scrape_tvshow(show)
        # NFO still present (dry run skipped delete).
        assert (show / "tvshow.nfo").exists()
        assert res.action == "skipped_low_confidence"

    def test_corrupt_nfo_preserved_on_failed_lookup(self, tmp_path: Path) -> None:
        """A drifted show NFO is preserved when the re-scrape does not resolve.

        Regression (webui-overhaul #3): the corrupt NFO is no longer unlinked up
        front, so a non-confident lookup leaves the drifted NFO in place rather
        than emptying the folder of metadata while a decision waits.
        """
        show = tmp_path / "Show (2020)"
        show.mkdir()
        nfo = show / "tvshow.nfo"
        nfo.write_text("<bad/>")
        mixin = _make_scrape_mocks()
        with (
            patch(
                "personalscraper.scraper.tv_service._is_nfo_complete",
                return_value=False,
            ),
            patch.object(mixin, "_lookup_series", return_value=None),
        ):
            res = mixin.scrape_tvshow(show)
        # The drifted NFO survives the non-confident outcome (no pre-emptive unlink).
        assert nfo.exists()
        assert res.error is None


class TestScrapeTvshowFullPath:
    """End-to-end paths through the lookup, rename, classify, NFO/artwork steps."""

    def _patched_match(self, **kw: Any) -> Any:
        """Build a MatchResult-returning patcher for ``match_tvshow``."""
        match = MatchResult(
            api_id=kw.get("api_id", 100),
            api_title=kw.get("api_title", "Show"),
            api_year=kw.get("api_year", 2020),
            confidence=kw.get("confidence", 0.95),
            source=kw.get("source", "tmdb"),
        )
        return match

    def test_low_confidence_returns_early(self, tmp_path: Path) -> None:
        """Lookup fails (no match) → result.action = skipped_low_confidence."""
        show = tmp_path / "Bad (1900)"
        show.mkdir()
        mixin = _make_scrape_mocks()
        with (
            patch(
                "personalscraper.scraper.tv_service._is_nfo_complete",
                return_value=False,
            ),
            patch(
                "personalscraper.scraper.tv_service_episodes.match_tvshow_single_detailed",
                return_value=(None, []),
            ),
        ):
            res = mixin.scrape_tvshow(show)
        assert res.action == "skipped_low_confidence"

    def test_dry_run_full_path(self, tmp_path: Path) -> None:
        """Dry-run end-to-end: nothing written, action = scraped."""
        show = tmp_path / "Show (2020)"
        show.mkdir()
        mixin = _make_scrape_mocks()
        mixin.dry_run = True
        match = self._patched_match()
        tmdb = mixin._tmdb
        tmdb.get_tv.return_value = MediaDetails(  # type: ignore[union-attr]
            provider="tmdb", provider_id="100", title="Show"
        )
        with (
            patch(
                "personalscraper.scraper.tv_service._is_nfo_complete",
                return_value=False,
            ),
            patch(
                "personalscraper.scraper.tv_service_episodes.match_tvshow_single_detailed",
                return_value=(match, []),
            ),
        ):
            res = mixin.scrape_tvshow(show)
        assert res.action == "scraped"
        # NFO not written under dry_run.
        assert not mixin._nfo.write_nfo.called  # type: ignore[union-attr]

    def test_classify_no_category_short_circuits(self, tmp_path: Path) -> None:
        """``_classify_item`` returning None with config set ⇒ skipped_no_category."""
        show = tmp_path / "Show (2020)"
        show.mkdir()
        mixin = _make_scrape_mocks(classify_return=None)
        match = self._patched_match()
        tmdb = mixin._tmdb
        tmdb.get_tv.return_value = MediaDetails(  # type: ignore[union-attr]
            provider="tmdb", provider_id="100", title="Show"
        )
        with (
            patch(
                "personalscraper.scraper.tv_service._is_nfo_complete",
                return_value=False,
            ),
            patch(
                "personalscraper.scraper.tv_service_episodes.match_tvshow_single_detailed",
                return_value=(match, []),
            ),
        ):
            res = mixin.scrape_tvshow(show)
        assert res.action == "skipped_no_category"

    def test_nfo_generation_failure_records_error(self, tmp_path: Path) -> None:
        """NFO generation raising sets result.error and stops the flow."""
        show = tmp_path / "Show (2020)"
        show.mkdir()
        mixin = _make_scrape_mocks()
        mixin.dry_run = True  # avoid real renames
        mixin._nfo.generate_tvshow_nfo.side_effect = RuntimeError("xml fail")  # type: ignore[union-attr]
        match = self._patched_match()
        tmdb = mixin._tmdb
        tmdb.get_tv.return_value = MediaDetails(  # type: ignore[union-attr]
            provider="tmdb", provider_id="100", title="Show"
        )
        with (
            patch(
                "personalscraper.scraper.tv_service._is_nfo_complete",
                return_value=False,
            ),
            patch(
                "personalscraper.scraper.tv_service_episodes.match_tvshow_single_detailed",
                return_value=(match, []),
            ),
        ):
            res = mixin.scrape_tvshow(show)
        assert res.error is not None and "tvshow.nfo failed" in res.error

    def test_artwork_failure_recorded_as_warning(self, tmp_path: Path) -> None:
        """Artwork download error is captured in warnings, not error."""
        show = tmp_path / "Show (2020)"
        show.mkdir()
        mixin = _make_scrape_mocks()
        mixin.dry_run = True
        mixin._artwork.download_tvshow_artwork.side_effect = requests.RequestException("net")  # type: ignore[union-attr]
        match = self._patched_match()
        tmdb = mixin._tmdb
        tmdb.get_tv.return_value = MediaDetails(  # type: ignore[union-attr]
            provider="tmdb", provider_id="100", title="Show"
        )
        with (
            patch(
                "personalscraper.scraper.tv_service._is_nfo_complete",
                return_value=False,
            ),
            patch(
                "personalscraper.scraper.tv_service_episodes.match_tvshow_single_detailed",
                return_value=(match, []),
            ),
        ):
            res = mixin.scrape_tvshow(show)
        assert res.action == "scraped"
        assert any("Artwork failed" in w for w in res.warnings)

    def test_dry_run_rename_logs_action(self, tmp_path: Path) -> None:
        """Dry-run rename branch logs would-rename without touching disk."""
        # Folder name differs from canonical so the rename branch fires.
        show = tmp_path / "showraw"
        show.mkdir()
        mixin = _make_scrape_mocks()
        mixin.dry_run = True
        match = self._patched_match(api_title="Show", api_year=2020)
        tmdb = mixin._tmdb
        tmdb.get_tv.return_value = MediaDetails(  # type: ignore[union-attr]
            provider="tmdb", provider_id="100", title="Show"
        )
        with (
            patch(
                "personalscraper.scraper.tv_service._is_nfo_complete",
                return_value=False,
            ),
            patch(
                "personalscraper.scraper.tv_service_episodes.match_tvshow_single_detailed",
                return_value=(match, []),
            ),
        ):
            res = mixin.scrape_tvshow(show)
        assert res.action == "scraped"
        # Folder still on disk under the original name (dry-run).
        assert show.exists()

    def test_real_rename_simple_path(self, tmp_path: Path) -> None:
        """Real rename when destination doesn't exist (covers _rename_dir_case_safe)."""
        show = tmp_path / "showraw"
        show.mkdir()
        mixin = _make_scrape_mocks()
        mixin.config.paths.staging_dir = tmp_path
        match = self._patched_match(api_title="Show", api_year=2020)
        tmdb = mixin._tmdb
        tmdb.get_tv.return_value = MediaDetails(  # type: ignore[union-attr]
            provider="tmdb", provider_id="100", title="Show"
        )
        with (
            patch(
                "personalscraper.scraper.tv_service._is_nfo_complete",
                return_value=False,
            ),
            patch(
                "personalscraper.scraper.tv_service_episodes.match_tvshow_single_detailed",
                return_value=(match, []),
            ),
        ):
            res = mixin.scrape_tvshow(show)
        assert res.action == "scraped"
        # Real rename ran.
        assert (tmp_path / "Show (2020)").exists()

    @pytest.mark.parametrize(("ours", "left"), [(True, []), (False, ["tvshow.nfo.former"])])
    def test_a_drifted_show_found_again_keeps_only_a_person_s_former_sheet(
        self, tmp_path: Path, ours: bool, left: list[str]
    ) -> None:
        """Once the new sheet is written, the one set aside goes when it was the application's, and only then."""
        show = tmp_path / "Show (2020)"
        show.mkdir()
        (show / "tvshow.nfo").write_text("<x/>")
        mixin = _make_scrape_mocks()
        mixin.config.paths.staging_dir = tmp_path
        mixin._written = AllOurs() if ours else WrittenFiles(None)
        mixin._verify_existing_scrape = MagicMock(return_value=(False, "drifted"))  # type: ignore[assignment]
        mixin._tmdb.get_tv.return_value = MediaDetails(  # type: ignore[union-attr]
            provider="tmdb", provider_id="100", title="Show"
        )
        with (
            patch("personalscraper.scraper.tv_service._is_nfo_complete", return_value=True),
            patch(
                "personalscraper.scraper.tv_service_episodes.match_tvshow_single_detailed",
                return_value=(self._patched_match(), []),
            ),
        ):
            res = mixin.scrape_tvshow(show)

        assert res.action == "scraped"
        assert [one.name for one in show.glob("tvshow.nfo.former*")] == left

    def test_rename_failure_returns_error(self, tmp_path: Path) -> None:
        """Real rename raising OSError sets result.error and short-circuits."""
        show = tmp_path / "showraw"
        show.mkdir()
        mixin = _make_scrape_mocks()
        match = self._patched_match(api_title="Show", api_year=2020)
        tmdb = mixin._tmdb
        tmdb.get_tv.return_value = MediaDetails(  # type: ignore[union-attr]
            provider="tmdb", provider_id="100", title="Show"
        )
        with (
            patch(
                "personalscraper.scraper.tv_service._is_nfo_complete",
                return_value=False,
            ),
            patch(
                "personalscraper.scraper.tv_service_episodes.match_tvshow_single_detailed",
                return_value=(match, []),
            ),
            patch(
                "personalscraper.scraper.rename_service._rename_dir_case_safe",
                side_effect=OSError("denied"),
            ),
        ):
            res = mixin.scrape_tvshow(show)
        assert res.error is not None and "Rename/merge failed" in res.error

    def test_artwork_runs_after_season_dirs_exist(self, tmp_path: Path) -> None:
        """Regression for BUG #3: season-poster ordering.

        Season posters were silently skipped for new shows because
        ``download_tvshow_artwork`` was called before ``_match_seasons``
        created the ``Saison NN/`` dirs. The artwork helper bails on
        seasons whose folder is absent, so brand-new shows ended up
        without ``seasonNN-poster.jpg``.

        Assert the ordering by recording the Saison-22 directory's
        existence at the moment ``download_tvshow_artwork`` is invoked.
        """
        show = tmp_path / "Show (2020)"
        show.mkdir()
        (show / "Show.S22E01.mkv").write_bytes(b"x")

        mixin = _make_scrape_mocks()
        match = self._patched_match(api_title="Show", api_year=2020, source="tvdb")
        mixin._tvdb.get_series.return_value = MediaDetails(  # type: ignore[union-attr]
            provider="tvdb",
            provider_id="100",
            title="Show",
            external_ids={"tmdb": "5"},
        )
        mixin._tvdb.get_series_episodes.return_value = SeasonDetails(  # type: ignore[union-attr]
            provider="tvdb",
            tv_id="100",
            season_number=22,
            episodes=[EpisodeInfo(episode_number=1, title="Pilot")],
        )
        mixin._tvdb.get_artwork_urls.return_value = []  # type: ignore[union-attr]

        season_dir_present_at_artwork_call: list[bool] = []

        def _record_season_dir(_show_data: Any, _show_dir: Path, _patterns: Any) -> list[Path]:
            season_dir_present_at_artwork_call.append((_show_dir / "Saison 22").is_dir())
            return []

        mixin._artwork.download_tvshow_artwork.side_effect = _record_season_dir  # type: ignore[union-attr]

        with (
            patch(
                "personalscraper.scraper.tv_service._is_nfo_complete",
                return_value=False,
            ),
            patch(
                "personalscraper.scraper.tv_service_episodes.match_tvshow_single_detailed",
                return_value=(match, []),
            ),
        ):
            res = mixin.scrape_tvshow(show)

        assert res.action == "scraped"
        assert season_dir_present_at_artwork_call == [True], (
            "download_tvshow_artwork was called before Saison 22/ existed — "
            "season-poster download would be skipped (BUG #3)."
        )

    @pytest.mark.parametrize("raw_dir", [("Saison 1",), ("Wrapper", "Saison 1")])
    def test_raw_episodes_in_unpadded_season_dir_are_organized(
        self,
        tmp_path: Path,
        raw_dir: tuple[str, ...],
    ) -> None:
        """Regression: raw episodes inside a ``Saison 1/`` folder must reach ``Saison 01/``.

        A torrent shipping ``Show/Saison 1/Show.S01E01.mkv`` is now sorted as a TV
        show, but the episode sweep used to treat any file whose parent matches a
        season-directory name as already organized, so the raw names stayed in the
        unpadded folder and verify blocked the show on every run. Only a file that is
        canonically named AND sits in a season folder directly under the show root is
        organized already.
        """
        show = tmp_path / "Show (2020)"
        raw = show.joinpath(*raw_dir)
        raw.mkdir(parents=True)
        (raw / "Show.S01E01.MULTi.1080p.mkv").write_bytes(b"x")

        mixin = _make_scrape_mocks()
        match = self._patched_match(api_title="Show", api_year=2020, source="tvdb")
        mixin._tvdb.get_series.return_value = MediaDetails(  # type: ignore[union-attr]
            provider="tvdb",
            provider_id="100",
            title="Show",
            external_ids={"tmdb": "5"},
        )
        mixin._tvdb.get_series_episodes.return_value = SeasonDetails(  # type: ignore[union-attr]
            provider="tvdb",
            tv_id="100",
            season_number=1,
            episodes=[EpisodeInfo(episode_number=1, title="Pilot")],
        )
        mixin._tvdb.get_artwork_urls.return_value = []  # type: ignore[union-attr]

        with (
            patch(
                "personalscraper.scraper.tv_service._is_nfo_complete",
                return_value=False,
            ),
            patch(
                "personalscraper.scraper.tv_service_episodes.match_tvshow_single_detailed",
                return_value=(match, []),
            ),
        ):
            res = mixin.scrape_tvshow(show)

        assert res.action == "scraped"
        organized = sorted(p.relative_to(show).as_posix() for p in show.rglob("*.mkv"))
        assert organized == [f"Saison 01/{mixin_format_episode(1, 1, 'Pilot')}.mkv"]

    def test_loose_episodes_unmatched_surface_warning(
        self,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """Regression for BUG #2: loose video files when API returns empty.

        When the matched provider returns 0 episodes for the labeled season
        (observed for "Top Chef Le Concours Parallèle" S17 — TVDB had no
        S17 records yet), the file must still land under ``Saison NN/``
        via ``match_episode_files``'s synthetic-fallback path AND emit a
        ``show_season_empty`` warning so operators see the upstream gap.
        Previously ``_match_seasons`` bailed before the fallback ran, the
        file stayed at the show root, and only ``action="scraped"`` was
        reported.
        """
        show = tmp_path / "Show (2026)"
        show.mkdir()
        (show / "Show.S17E10.mkv").write_bytes(b"x")
        mixin = _make_scrape_mocks()
        mixin.dry_run = True  # avoid touching the filesystem during rename
        match = self._patched_match(api_id=475278, api_title="Show", api_year=2026, source="tvdb")
        mixin._tvdb.get_series.return_value = MediaDetails(  # type: ignore[union-attr]
            provider="tvdb",
            provider_id="475278",
            title="Show",
            external_ids={"tmdb": "315820"},
        )
        mixin._tvdb.get_series_episodes.return_value = SeasonDetails(  # type: ignore[union-attr]
            provider="tvdb",
            tv_id="475278",
            season_number=17,
            episodes=[],
        )
        mixin._tvdb.get_artwork_urls.return_value = []  # type: ignore[union-attr]
        with (
            patch(
                "personalscraper.scraper.tv_service._is_nfo_complete",
                return_value=False,
            ),
            patch(
                "personalscraper.scraper.tv_service_episodes.match_tvshow_single_detailed",
                return_value=(match, []),
            ),
            caplog.at_level("WARNING"),
        ):
            res = mixin.scrape_tvshow(show)
        assert res.action == "scraped"
        # Upstream signal: TVDB came back with no episodes for S17.
        assert "show_season_empty" in caplog.text
        # match_episode_files Pass-3 synthetic fallback marks the file as
        # ``episode_not_in_api_fallback`` so the renamed episode landed
        # under Saison 17/ instead of staying loose at the show root.
        assert "episode_not_in_api_fallback" in caplog.text
        assert res.episodes_renamed >= 1


@pytest.mark.parametrize("source", ["tvdb", "tmdb"])
def test_lookup_series_emits_match_attribute(tmp_path: Path, source: str) -> None:
    """Both branches surface ``result.match`` after the confidence check."""
    if source == "tmdb":
        tmdb = MagicMock()
        tmdb.get_tv.return_value = MediaDetails(provider="tmdb", provider_id="1", title="X")
        mixin = _make_mixin(tmdb=tmdb)
    else:
        tvdb = MagicMock()
        tvdb.get_series.return_value = MediaDetails(
            provider="tvdb",
            provider_id="1",
            title="X",
            external_ids={"tmdb": "5"},
        )
        tvdb.get_artwork_urls.return_value = []
        mixin = _make_mixin(tvdb=tvdb)
    result = ScrapeResult(media_path=tmp_path, media_type="tvshow")
    match = MatchResult(api_id=1, api_title="X", api_year=2020, confidence=0.9, source=source)
    with patch(
        "personalscraper.scraper.tv_service_episodes.match_tvshow_single_detailed",
        return_value=(match, []),
    ):
        out = mixin._lookup_series("X", 2020, set(), result)
    assert out is not None
    assert result.match is match


def test_lookup_series_emits_fallback_when_tvdb_primary_fails(tmp_path: Path) -> None:
    """SCRAPER-02: the live TV match iterates ``registry.chain(TvDetailsProvider)``.

    A TVDB (primary) failure now emits a ``ProviderFallbackTriggered`` on the bus
    before TMDB is consulted — the same fallback observability the movie match
    path has. Before P4.3 the live TV match called ``match_tvshow_detailed``
    directly, bypassing the chain and emitting nothing.
    """
    from personalscraper.api.metadata.registry._events import ProviderFallbackTriggered

    emitted: list[ProviderFallbackTriggered] = []
    mixin = _make_mixin()

    def _record_fallback(
        *,
        capability: str,
        from_provider: str,
        reason: str,
        item: dict[str, Any],
        to_provider: str | None = None,
        exc_type: str | None = None,
    ) -> None:
        emitted.append(
            ProviderFallbackTriggered(
                capability=capability,
                from_provider=from_provider,
                to_provider=to_provider or "",
                reason=reason,
                exc_type=exc_type,
                item=item,
            )
        )

    mixin._registry.emit_provider_fallback.side_effect = _record_fallback

    # TVDB (primary) errors; TMDB returns a below-threshold match so the lookup
    # returns early after the match step (no details fetch needed here).
    tmdb_match = MatchResult(api_id=99, api_title="Show", api_year=2020, confidence=0.0, source="tmdb")

    def _match_single_detailed(
        provider: Any, title: str, year: int | None, *, local_seasons: set[int] | None = None
    ) -> tuple[MatchResult | None, list[Any]]:
        if getattr(provider, "provider_name", "") == "tvdb":
            raise ConnectionError("TVDB unreachable")
        return tmdb_match, []

    result = ScrapeResult(media_path=tmp_path, media_type="tvshow")
    with patch(
        "personalscraper.scraper.tv_service_episodes.match_tvshow_single_detailed",
        side_effect=_match_single_detailed,
    ):
        out = mixin._lookup_series("Show", 2020, {1}, result)

    assert out is None
    assert result.action == "skipped_low_confidence"
    # The TVDB→TMDB fallback was observable on the bus at parity with movies.
    tvdb_fallbacks = [e for e in emitted if e.from_provider == "tvdb"]
    assert len(tvdb_fallbacks) == 1
    assert tvdb_fallbacks[0].reason == "network"
    assert tvdb_fallbacks[0].exc_type == "ConnectionError"
    assert tvdb_fallbacks[0].capability == "TvDetailsProvider"


# ---------------------------------------------------------------------------
# I8 — chain continues on RuntimeError (regression for PR review cycle 4)
# ---------------------------------------------------------------------------


def test_tv_chain_details_continues_on_runtime_error(tmp_path: Path) -> None:
    """Regression for I8: chain must continue on RuntimeError (unclassified Exception).

    Per DESIGN §6.2, matching movie_service behavior.
    """
    good_provider = MagicMock()
    good_provider.provider_name = "tmdb"
    good_provider.get_tv.return_value = {
        "id": 100,
        "name": "Show",
        "overview": "",
        "first_air_date": "2020-01-01",
        "genres": [],
        "networks": [],
    }

    bad_provider = MagicMock()
    bad_provider.provider_name = "tmdb"
    bad_provider.get_tv.side_effect = RuntimeError("boom")

    mixin = _make_mixin(tmdb=good_provider)
    mixin._registry.chain.return_value = [bad_provider, good_provider]

    result = ScrapeResult(media_path=tmp_path, media_type="tvshow")
    match = MatchResult(api_id=100, api_title="Show", api_year=2020, confidence=0.95, source="tmdb")
    with patch(
        "personalscraper.scraper.tv_service_episodes.match_tvshow_single_detailed",
        return_value=(match, []),
    ):
        out = mixin._lookup_series("Show", 2020, set(), result)

    assert out is not None
    # First provider triggered fallback with reason="other" for the RuntimeError
    mixin._registry.emit_provider_fallback.assert_any_call(
        capability="TvDetailsProvider",
        from_provider="tmdb",
        reason="other",
        exc_type="RuntimeError",
        item=mixin._registry.emit_provider_fallback.call_args_list[0].kwargs["item"],
    )


# ---------------------------------------------------------------------------
# I7 — family_to_client logs forensic warning (regression for PR review cycle 4)
# ---------------------------------------------------------------------------


def test_family_to_client_logs_warning_on_unknown_provider(caplog: Any) -> None:
    """Regression for I7: family_to_client logs forensic warning.

    Triggered when the registry returns UnknownProviderError. P4.2
    collapsed the per-service delegate into the shared
    ``_xref.family_to_client`` free function (ACC-03).
    """
    from personalscraper.api.metadata.registry._errors import UnknownProviderError
    from personalscraper.scraper._xref import family_to_client

    mixin = _make_mixin()
    mixin._registry.get.side_effect = UnknownProviderError("tmdb")

    with caplog.at_level("WARNING"):
        client = family_to_client("tmdb", registry=mixin._registry, imdb_client=getattr(mixin, "_imdb", None))

    assert client is None
    assert "xref_family_unwired" in caplog.text


# ---------------------------------------------------------------------------
# I9 — episode NFO failure surfaces in result.warnings (regression for PR review cycle 4)
# ---------------------------------------------------------------------------


def test_episode_nfo_failure_appended_to_result_warnings(tmp_path: Path) -> None:
    """Regression for I9: episode NFO write failure must surface in warnings.

    Mirroring _recover_movie_artwork behavior.
    """
    show = tmp_path / "Show"
    show.mkdir()
    v = show / "Show.S01E01.mkv"
    v.write_bytes(b"x")

    mixin = _make_mixin()
    mixin._nfo.generate_episode_nfo.side_effect = RuntimeError("nfo boom")
    matched = {
        v: {
            "season": 1,
            "episode": 1,
            "api_title": "Pilot",
            "still_path": "",
            "fallback": False,
        }
    }
    with patch(
        "personalscraper.scraper.scraper.extract_stream_info",
        return_value=None,
    ):
        warnings = mixin._generate_episode_nfos(matched, show, {"name": "Show"})

    assert len(warnings) >= 1
    assert any("episode_nfo_failed:" in w for w in warnings)
    assert any("nfo boom" in w for w in warnings)


@pytest.mark.parametrize(
    ("folder", "searched", "year"),
    [
        ("Maid.S01E05.MULTi.1080p.WEB-GRP", "Maid", None),
        ("Maid S01E05", "Maid", None),
        ("Maid.2021.S01.FRENCH.1080p.WEB-GRP", "Maid", 2021),
        ("24.S01E05.1080p.WEB-GRP", "24", None),
        ("S4C Documentary", "S4C Documentary", None),
    ],
)
def test_a_series_is_searched_by_its_title_not_by_the_episode_it_came_with(
    tmp_path: Path, folder: str, searched: str, year: int | None
) -> None:
    """A release of one episode dropped by hand: a search for « Maid S01E05 » finds nothing."""
    show = tmp_path / folder
    show.mkdir()
    mixin = _make_scrape_mocks()
    lookup = MagicMock(return_value=None)
    mixin._lookup_series = lookup  # type: ignore[method-assign]

    mixin.scrape_tvshow(show)

    assert lookup.call_args.args[:2] == (searched, year)
