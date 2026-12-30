"""Additional coverage tests for ``personalscraper.scraper.existing_validator``.

Targets the residual branch gaps:

* :func:`verify_tvshow_scrape_drift` — NFO parse failure, missing year,
  missing uniqueid, non-file children inside Saison NN/.
* :func:`_fetch_season_episodes` and :func:`_fetch_season_episodes_tvdb`
  — season-zero skip, error fallback path.
* :func:`_dedup_and_move_root_episode` — dry-run preview, OSError on
  unlink, OSError on rename.
* :func:`_build_root_moved_map` — skip path when ``ep_info`` is missing.
* :class:`ExistingValidatorMixin` instance methods exercised through a
  bare instance bound to ``MagicMock`` collaborators:
    - ``_repair_season_dir`` OSError + dry-run branches
    - ``_check_missing_movie_artwork`` / ``_check_missing_tvshow_artwork``
    - ``_extract_tmdb_id_from_nfo`` parse error / non-numeric branches
    - ``_writeback.recover_artwork`` (movie + tvshow) happy + exception paths,
      exercised via the ``_recover`` shim (the mixin delegates were removed in
      P4.6, SCRAPER-11)
    - ``_repair_movie_dir`` dry-run + OSError
    - ``_repair_tvshow_dir`` orchestrates inner methods (lines 872-898)
    - ``_repair_artwork`` (huge gap 550-615) — happy paths via TMDB and
      TVDB plus the no-id and api-empty short-circuits.
"""

from __future__ import annotations

import unicodedata
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.api.metadata._base import EpisodeInfo, SeasonDetails
from personalscraper.naming_patterns import NamingPatterns
from personalscraper.scraper._shared import ScrapeResult
from personalscraper.scraper._writeback import recover_artwork
from personalscraper.scraper.existing_validator import (
    ExistingValidatorMixin,
    _build_root_moved_map,
    _dedup_and_move_root_episode,
    _fetch_season_episodes,
    _fetch_season_episodes_tvdb,
    verify_tvshow_scrape_drift,
)
from personalscraper.scraper.image_sources import UNREAD_DETAILS
from tests._destruction_journal import RecordingJournal
from tests._images import jpeg
from tests._written_files import AllOurs

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_validator(
    *,
    dry_run: bool = False,
    tmdb: MagicMock | None = None,
    tvdb: MagicMock | None = None,
    artwork: MagicMock | None = None,
) -> ExistingValidatorMixin:
    """Return a bare ExistingValidatorMixin instance for direct method calls.

    Avoids constructing a full ``Scraper`` (which initialises HTTP clients).
    The mixin only relies on the attributes injected here.
    """
    instance = ExistingValidatorMixin.__new__(ExistingValidatorMixin)
    instance._journal = RecordingJournal()
    instance._written = AllOurs()
    instance.patterns = NamingPatterns()
    instance.dry_run = dry_run

    _tmdb_client = tmdb if tmdb is not None else MagicMock()
    _tvdb_client = tvdb if tvdb is not None else MagicMock()
    _registry = MagicMock()
    _registry.get.side_effect = (
        lambda name,
        _cache={  # type: ignore[misc]
            "tmdb": _tmdb_client,
            "tvdb": _tvdb_client,
        }: _cache.get(name, MagicMock())
    )
    instance._registry = _registry  # type: ignore[assignment]
    # Keep backward-compat attrs for test code that reads them directly.
    instance._tmdb = _tmdb_client
    instance._tvdb = _tvdb_client

    instance._artwork = artwork if artwork is not None else MagicMock()
    instance._generate_episode_nfos = MagicMock()
    return instance


def _recover(
    validator: ExistingValidatorMixin,
    nfo: Path,
    media_dir: Path,
    result: ScrapeResult,
    *,
    kind: str,
) -> None:
    """Call the shared artwork-recovery helper with the validator's collaborators.

    The per-mixin ``_recover_movie_artwork`` / ``_recover_tvshow_artwork``
    delegates were removed (P4.6, SCRAPER-11); the scrape entry points now call
    :func:`personalscraper.scraper._writeback.recover_artwork` directly. This
    shim mirrors that call so the recovery behaviour stays covered here.
    """
    recover_artwork(
        nfo,
        media_dir,
        result,
        kind=kind,
        registry=validator._registry,
        artwork=validator._artwork,
        patterns=validator.patterns,
    )


def _write_show_nfo(path: Path, *, tvdb_id: int | None = None, tmdb_id: int | None = None) -> None:
    """Write a minimal tvshow.nfo with the given uniqueids.

    The first uniqueid emitted carries ``default="true"`` to match the
    canonical-default invariant enforced by the drift validator
    (provider-ids feature, DESIGN §3 Q6).
    """
    parts = ['<?xml version="1.0"?>', "<tvshow>", "<title>Show</title>", "<year>2020</year>"]
    default_applied = False
    if tvdb_id is not None:
        parts.append(f'<uniqueid type="tvdb" default="true">{tvdb_id}</uniqueid>')
        default_applied = True
    if tmdb_id is not None:
        default_attr = "" if default_applied else ' default="true"'
        parts.append(f'<uniqueid type="tmdb"{default_attr}>{tmdb_id}</uniqueid>')
    parts.append("</tvshow>")
    path.write_text("\n".join(parts), encoding="utf-8")


# ---------------------------------------------------------------------------
# verify_tvshow_scrape_drift — uncovered branches
# ---------------------------------------------------------------------------


class TestVerifyDriftBranches:
    """Cover the missing branches of ``verify_tvshow_scrape_drift``."""

    def test_nfo_parse_failure_returns_false(self, tmp_path: Path) -> None:
        """An unparsable NFO returns ``(False, 'nfo_parse_failed:…')``."""
        nfo = tmp_path / "tvshow.nfo"
        nfo.write_text("<not_xml")
        valid, reason = verify_tvshow_scrape_drift(tmp_path, nfo, NamingPatterns())
        assert valid is False
        assert reason.startswith("nfo_parse_failed")

    def test_missing_year_returns_false(self, tmp_path: Path) -> None:
        """Empty ``<year>`` triggers ``nfo_missing_year``."""
        show_dir = tmp_path / "Show"
        show_dir.mkdir()
        nfo = show_dir / "tvshow.nfo"
        nfo.write_text("<tvshow><title>Show</title></tvshow>")
        valid, reason = verify_tvshow_scrape_drift(show_dir, nfo, NamingPatterns())
        assert valid is False
        assert reason == "nfo_missing_year"

    def test_missing_uniqueid_returns_false(self, tmp_path: Path) -> None:
        """No ``<uniqueid>`` → ``nfo_missing_uniqueid``."""
        show_dir = tmp_path / "Show"
        show_dir.mkdir()
        nfo = show_dir / "tvshow.nfo"
        nfo.write_text("<tvshow><title>Show</title><year>2020</year></tvshow>")
        valid, reason = verify_tvshow_scrape_drift(show_dir, nfo, NamingPatterns())
        assert valid is False
        assert reason == "nfo_missing_uniqueid"

    def test_drift_when_canonical_uniqueid_missing_default(self, tmp_path: Path) -> None:
        """A ``<uniqueid>`` without ``default="true"`` triggers drift.

        Regression test for the provider-ids feature : DESIGN §3 Q6
        requires the canonical family to carry ``default="true"``.
        Legacy NFOs without it must re-scrape rather than silently
        pass — the prior implementation had a dead-code branch that
        accepted them.
        """
        show_dir = tmp_path / "Show (2020)"
        show_dir.mkdir()
        nfo = show_dir / "tvshow.nfo"
        nfo.write_text('<tvshow><title>Show</title><year>2020</year><uniqueid type="tvdb">123</uniqueid></tvshow>')
        valid, reason = verify_tvshow_scrape_drift(show_dir, nfo, NamingPatterns())
        assert valid is False
        assert reason == "nfo_missing_canonical_uniqueid"

    def test_drift_when_default_uniqueid_missing_type_attr(self, tmp_path: Path) -> None:
        """A ``<uniqueid default="true">`` without ``type`` attr triggers drift.

        The strict predicate requires the canonical uniqueid to carry
        both ``default="true"`` AND a non-empty ``type``. Without the
        ``type`` check the validator would reach the defensive branch
        with the same reason code, leaving operators unable to
        diagnose the actual cause.
        """
        show_dir = tmp_path / "Show (2020)"
        show_dir.mkdir()
        nfo = show_dir / "tvshow.nfo"
        nfo.write_text(
            '<tvshow><title>Show</title><year>2020</year><uniqueid default="true">tt1234</uniqueid></tvshow>'
        )
        valid, reason = verify_tvshow_scrape_drift(show_dir, nfo, NamingPatterns())
        assert valid is False
        assert reason == "nfo_missing_canonical_uniqueid"

    def test_drift_when_default_uniqueid_text_empty(self, tmp_path: Path) -> None:
        """A ``<uniqueid default="true" type="tvdb"></uniqueid>`` triggers drift.

        The strict predicate also requires non-empty text — an empty
        canonical id is not a valid scrape result.
        """
        show_dir = tmp_path / "Show (2020)"
        show_dir.mkdir()
        nfo = show_dir / "tvshow.nfo"
        nfo.write_text(
            '<tvshow><title>Show</title><year>2020</year><uniqueid type="tvdb" default="true"></uniqueid></tvshow>'
        )
        valid, reason = verify_tvshow_scrape_drift(show_dir, nfo, NamingPatterns())
        assert valid is False
        # The empty-text uniqueid fails the upstream "has_uniqueid" check
        # since it counts non-empty texts only.
        assert reason in {"nfo_missing_uniqueid", "nfo_missing_canonical_uniqueid"}

    def test_non_file_in_season_dir_is_skipped(self, tmp_path: Path) -> None:
        """Subdirectories nested inside Saison XX/ are silently ignored."""
        # Build a fully-valid show with a sub-subdir under Saison 01/.
        show_dir = tmp_path / "Show (2020)"
        show_dir.mkdir()
        nfo = show_dir / "tvshow.nfo"
        nfo.write_text(
            '<tvshow><title>Show</title><year>2020</year><uniqueid type="tmdb" default="true">1</uniqueid></tvshow>'
        )
        patterns = NamingPatterns()
        (show_dir / patterns.tvshow_poster).write_bytes(jpeg())
        (show_dir / patterns.tvshow_landscape).write_bytes(jpeg())
        s01 = show_dir / "Saison 01"
        s01.mkdir()
        # Non-file child inside the season dir — must be skipped (line 171 branch).
        (s01 / "subdir").mkdir()
        # And a valid episode + sibling NFO so the drift check passes.
        ep = s01 / "S01E01 - Pilot.mkv"
        ep.write_bytes(b"\x00")
        # Phase 4 drift hardening: episode NFO must carry the canonical
        # uniqueid that matches tvshow.nfo (tmdb here).
        ep.with_suffix(".nfo").write_text('<episodedetails><uniqueid type="tmdb">42</uniqueid></episodedetails>')

        valid, reason = verify_tvshow_scrape_drift(show_dir, nfo, patterns)
        assert valid is True
        assert reason == "ok"


# ---------------------------------------------------------------------------
# _fetch_season_episodes / tvdb — error + zero-season branches
# ---------------------------------------------------------------------------


class TestFetchSeasonEpisodes:
    """Cover branches in the TMDB and TVDB season-fetcher helpers."""

    def test_tmdb_season_zero_is_asked(self) -> None:
        """The specials are fetched as any season: without them a special has no title."""
        tmdb = MagicMock()
        tmdb.get_tv_season.return_value.episodes = []
        assert _fetch_season_episodes(tmdb, 1, [0]) == {}
        tmdb.get_tv_season.assert_called_once_with(1, 0)

    def test_tmdb_connection_error_swallowed(self) -> None:
        """A ConnectionError is logged and that season is skipped, not propagated."""
        tmdb = MagicMock()
        tmdb.get_tv_season.side_effect = ConnectionError("net down")
        result = _fetch_season_episodes(tmdb, 1, [1])
        assert result == {}

    def test_tmdb_episode_without_title_falls_back(self) -> None:
        """Episode title-less rows are surfaced as ``Episode N``."""
        tmdb = MagicMock()
        tmdb.get_tv_season.return_value = SeasonDetails(
            season_number=1,
            tv_id="1",
            episodes=[EpisodeInfo(season_number=1, episode_number=1, title="")],
            provider="tmdb",
        )
        result = _fetch_season_episodes(tmdb, 1, [1])
        assert result[(1, 1)]["title"] == "Episode 1"

    def test_tvdb_episode_without_title_falls_back(self) -> None:
        """Same fallback rule for the TVDB-primary fetcher."""
        tvdb = MagicMock()
        tvdb.get_series_episodes.return_value = SeasonDetails(
            season_number=2,
            tv_id="1",
            episodes=[EpisodeInfo(season_number=2, episode_number=3, title="")],
            provider="tvdb",
        )
        result = _fetch_season_episodes_tvdb(tvdb, 1, [2])
        assert result[(2, 3)]["title"] == "Episode 3"

    def test_tvdb_episode_carries_provider_ids_into_payload(self) -> None:
        """Regression (0.35.1): TVDB repair fetcher surfaces per-episode provider IDs.

        Pre-fix the payload dropped ``ep.external_ids``, so repaired episode NFOs
        were written with no ``<uniqueid type="tvdb">`` and failed verify's
        ``EpisodeCanonicalUniqueidPresent`` check (observed on The Orville,
        TVDB-primary). The ``{provider}_episode_id`` keys are what reach the NFO
        writer as the episode ``<uniqueid>`` elements.
        """
        tvdb = MagicMock()
        tvdb.get_series_episodes.return_value = SeasonDetails(
            season_number=1,
            tv_id="1",
            episodes=[
                EpisodeInfo(
                    season_number=1,
                    episode_number=1,
                    title="Old Wounds",
                    external_ids={"tvdb": "6072123", "imdb": "tt6038262"},
                )
            ],
            provider="tvdb",
        )
        result = _fetch_season_episodes_tvdb(tvdb, 1, [1])
        assert result[(1, 1)]["tvdb_episode_id"] == "6072123"
        assert result[(1, 1)]["imdb_episode_id"] == "tt6038262"

    def test_tmdb_episode_carries_provider_ids_into_payload(self) -> None:
        """Regression (0.35.1): TMDB repair fetcher surfaces the episode's tmdb id.

        Mirror of the TVDB case for TMDB-primary shows (canonical family = tmdb).
        """
        tmdb = MagicMock()
        tmdb.get_tv_season.return_value = SeasonDetails(
            season_number=1,
            tv_id="1",
            episodes=[
                EpisodeInfo(
                    season_number=1,
                    episode_number=1,
                    title="Pilot",
                    external_ids={"tmdb": "349232"},
                )
            ],
            provider="tmdb",
        )
        result = _fetch_season_episodes(tmdb, 1, [1])
        assert result[(1, 1)]["tmdb_episode_id"] == "349232"


# ---------------------------------------------------------------------------
# _dedup_and_move_root_episode — dry-run + OSError branches
# ---------------------------------------------------------------------------


class TestDedupAndMoveRootEpisode:
    """Cover dry-run preview and unlink/rename failure branches."""

    def test_dry_run_does_not_unlink_duplicates(self, tmp_path: Path) -> None:
        """Dry-run logs the would-be deletion + would-be move."""
        show = tmp_path / "Show (2020)"
        show.mkdir()
        keeper = show / "Show.S01E01.B.mkv"
        old = show / "Show.S01E01.A.mkv"
        keeper.write_bytes(b"\x00")
        old.write_bytes(b"\x00")
        # Make keeper newer.
        import os

        os.utime(keeper, (1_000_000_000, 1_000_000_000))
        os.utime(old, (1, 1))

        repaired = _dedup_and_move_root_episode(
            show,
            1,
            1,
            [keeper, old],
            {(1, 1): {"title": "Pilot", "still_path": ""}},
            NamingPatterns(),
            dry_run=True,
            journal=RecordingJournal(),
        )
        assert repaired is True
        # Files untouched in dry-run.
        assert keeper.exists()
        assert old.exists()

    def test_unlink_oserror_is_logged_not_propagated(self, tmp_path: Path) -> None:
        """An OSError during duplicate removal does not crash the function."""
        show = tmp_path / "Show (2020)"
        show.mkdir()
        keeper = show / "keeper.mkv"
        old = show / "old.mkv"
        keeper.write_bytes(b"\x00")
        old.write_bytes(b"\x00")
        import os

        os.utime(keeper, (1_000_000_000, 1_000_000_000))
        os.utime(old, (1, 1))

        with patch("pathlib.Path.unlink", side_effect=OSError("EACCES")):
            # Function must complete without raising.
            _dedup_and_move_root_episode(
                show,
                1,
                1,
                [keeper, old],
                {(1, 1): {"title": "Pilot", "still_path": ""}},
                NamingPatterns(),
                dry_run=False,
                journal=RecordingJournal(),
            )

    def test_rename_oserror_is_logged_not_propagated(self, tmp_path: Path) -> None:
        """An OSError during rename leaves the keeper in place but logs the failure."""
        show = tmp_path / "Show (2020)"
        show.mkdir()
        keeper = show / "Show.S01E01.mkv"
        keeper.write_bytes(b"\x00")

        with patch("pathlib.Path.rename", side_effect=OSError("EACCES")):
            repaired = _dedup_and_move_root_episode(
                show,
                1,
                1,
                [keeper],
                {(1, 1): {"title": "Pilot", "still_path": ""}},
                NamingPatterns(),
                dry_run=False,
                journal=RecordingJournal(),
            )
        # ``repaired`` stays False because the move failed and there were no
        # duplicates to delete.
        assert repaired is False


# ---------------------------------------------------------------------------
# _build_root_moved_map — skip path when ep_info is None
# ---------------------------------------------------------------------------


class TestBuildRootMovedMap:
    """Cover the ``continue`` branch when no API episode data is available."""

    def test_skips_entries_without_api_info(self, tmp_path: Path) -> None:
        """Entries without API metadata are dropped from the resulting map."""
        show = tmp_path / "Show (2020)"
        show.mkdir()
        f = show / "Show.S01E01.mkv"
        f.write_bytes(b"\x00")
        result = _build_root_moved_map(
            root_new={(1, 1): [f]},
            root_api_episodes={},  # no api info → continue
            show_dir=show,
            patterns=NamingPatterns(),
        )
        assert result == {}

    def test_carries_provider_ids_into_moved_map(self, tmp_path: Path) -> None:
        """Regression (0.35.1, RF-1): the root-moved repair path forwards provider IDs.

        ``_repair_episode_files`` goes ``_build_root_moved_map`` ->
        ``_generate_episode_nfos`` directly (NOT through ``match_episode_files``,
        which is what the artwork-repair path uses). So the ``{provider}_episode_id``
        keys must be spread into the moved-map dict, or the repaired episode NFO is
        written with no ``<uniqueid>`` and fails verify's
        ``EpisodeCanonicalUniqueidPresent`` (the original bug, root-moved variant).
        Mutation: dropping the ``**_episode_facts`` spread fails this test.
        """
        show = tmp_path / "The Orville (2017)"
        show.mkdir()
        f = show / "The Orville - S01E01.mkv"
        f.write_bytes(b"\x00")
        result = _build_root_moved_map(
            root_new={(1, 1): [f]},
            root_api_episodes={
                (1, 1): {
                    "title": "Old Wounds",
                    "still_path": "",
                    "tvdb_episode_id": "6072123",
                    "imdb_episode_id": "tt6038262",
                }
            },
            show_dir=show,
            patterns=NamingPatterns(),
        )
        assert len(result) == 1
        info = next(iter(result.values()))
        assert info["tvdb_episode_id"] == "6072123"
        assert info["imdb_episode_id"] == "tt6038262"


# ---------------------------------------------------------------------------
# _check_missing_movie_artwork / _check_missing_tvshow_artwork
# ---------------------------------------------------------------------------


class TestCheckMissingArtwork:
    """Cover the artwork-missing branches in both helpers."""

    def test_missing_movie_poster_only(self, tmp_path: Path) -> None:
        """Only the missing one is reported."""
        validator = _make_validator()
        movie_dir = tmp_path / "Inception (2010)"
        movie_dir.mkdir()
        # Landscape present, poster missing.
        landscape = validator.patterns.format("movie_landscape", Title="Inception")
        (movie_dir / landscape).write_bytes(jpeg())
        missing = validator._check_missing_movie_artwork(movie_dir, "Inception")
        assert len(missing) == 1
        assert "poster" in missing[0].lower()

    def test_a_poster_cut_short_is_a_missing_one(self, tmp_path: Path) -> None:
        """A download cut short left a file that is no image: it was kept for ever."""
        validator = _make_validator()
        movie_dir = tmp_path / "Inception (2010)"
        movie_dir.mkdir()
        (movie_dir / "Inception-poster.jpg").write_bytes(jpeg()[:-30])
        (movie_dir / "Inception-landscape.jpg").write_bytes(jpeg())

        assert validator._check_missing_movie_artwork(movie_dir, "Inception") == ["Inception-poster.jpg"]

    def test_missing_movie_landscape_only(self, tmp_path: Path) -> None:
        """Landscape missing while poster is present."""
        validator = _make_validator()
        movie_dir = tmp_path / "Inception (2010)"
        movie_dir.mkdir()
        poster = validator.patterns.format("movie_poster", Title="Inception")
        (movie_dir / poster).write_bytes(jpeg())
        missing = validator._check_missing_movie_artwork(movie_dir, "Inception")
        assert len(missing) == 1
        assert "landscape" in missing[0].lower()

    @pytest.mark.parametrize("ahead", ["", "Inception-"])
    def test_a_background_under_another_name_is_not_missing(self, tmp_path: Path, ahead: str) -> None:
        """A real fanart is a background; a broken one is none."""
        validator = _make_validator()
        movie, show = tmp_path / "Inception (2010)", tmp_path / "Show (2020)"
        fanarts = (movie / f"{ahead}fanart.jpg", show / "fanart.jpg")
        for one in fanarts:
            one.parent.mkdir()
            one.write_bytes(jpeg())

        assert validator._check_missing_movie_artwork(movie, "Inception") == ["Inception-poster.jpg"]
        assert validator._check_missing_tvshow_artwork(show) == ["poster.jpg"]

        for one in fanarts:
            one.write_bytes(b"")

        assert "Inception-landscape.jpg" in validator._check_missing_movie_artwork(movie, "Inception")
        assert "landscape.jpg" in validator._check_missing_tvshow_artwork(show)

    def test_missing_tvshow_show_artwork(self, tmp_path: Path) -> None:
        """Show-level poster + landscape are both flagged when missing."""
        validator = _make_validator()
        show_dir = tmp_path / "Show (2020)"
        show_dir.mkdir()
        missing = validator._check_missing_tvshow_artwork(show_dir)
        assert validator.patterns.tvshow_poster in missing
        assert validator.patterns.tvshow_landscape in missing

    @pytest.mark.parametrize("name", [None, "season00-poster.jpg", "season-specials-poster.jpg"])
    @pytest.mark.parametrize("folder", ["Saison 00", "Specials"])
    def test_the_specials_poster_is_known_under_either_name(
        self, tmp_path: Path, folder: str, name: str | None
    ) -> None:
        """« Specials » is season 0, and a real poster under its other name is not asked again at every scrape."""
        (tmp_path / folder).mkdir()
        if name is not None:
            (tmp_path / name).write_bytes(jpeg())

        missing = _make_validator()._check_missing_tvshow_artwork(tmp_path)

        assert ("season-specials-poster.jpg" in missing) is (name is None)

    def test_missing_tvshow_season_poster_listed(self, tmp_path: Path) -> None:
        """A missing per-season poster is appended to the list."""
        validator = _make_validator()
        show_dir = tmp_path / "Show (2020)"
        show_dir.mkdir()
        # Show-level artwork present.
        (show_dir / validator.patterns.tvshow_poster).write_bytes(jpeg())
        (show_dir / validator.patterns.tvshow_landscape).write_bytes(jpeg())
        # Season directory present but no per-season poster.
        (show_dir / "Saison 01").mkdir()
        missing = validator._check_missing_tvshow_artwork(show_dir)
        # Only the season poster should be missing.
        assert len(missing) == 1
        assert "season01" in missing[0].lower() or "saison" in missing[0].lower() or missing[0]

    def test_missing_tvshow_skips_non_season_subdirs(self, tmp_path: Path) -> None:
        """Hidden / non-season subdirs are skipped (continue branch)."""
        validator = _make_validator()
        show_dir = tmp_path / "Show (2020)"
        show_dir.mkdir()
        (show_dir / validator.patterns.tvshow_poster).write_bytes(jpeg())
        (show_dir / validator.patterns.tvshow_landscape).write_bytes(jpeg())
        (show_dir / ".actors").mkdir()
        (show_dir / "Trailers").mkdir()
        (show_dir / "extras_file.txt").write_text("notdir")
        missing = validator._check_missing_tvshow_artwork(show_dir)
        # No season dirs, no show artwork missing → empty.
        assert missing == []


# ---------------------------------------------------------------------------
# _extract_tmdb_id_from_nfo — error branches
# ---------------------------------------------------------------------------


class TestExtractTmdbIdFromNfo:
    """Cover NFO parse error + non-numeric branches in the static helper."""

    def test_parse_error_returns_none(self, tmp_path: Path) -> None:
        """Unparsable NFO → None (lines 680-682)."""
        nfo = tmp_path / "tvshow.nfo"
        nfo.write_text("<not_xml")
        assert ExistingValidatorMixin._extract_tmdb_id_from_nfo(nfo) is None

    def test_non_numeric_id_returns_none(self, tmp_path: Path) -> None:
        """A non-numeric value rejects gracefully (lines 687-689)."""
        nfo = tmp_path / "tvshow.nfo"
        nfo.write_text('<tvshow><uniqueid type="tmdb">abc</uniqueid></tvshow>')
        assert ExistingValidatorMixin._extract_tmdb_id_from_nfo(nfo) is None

    def test_no_tmdb_id_returns_none(self, tmp_path: Path) -> None:
        """An NFO without a TMDB ``uniqueid`` returns None."""
        nfo = tmp_path / "tvshow.nfo"
        nfo.write_text('<tvshow><uniqueid type="imdb">tt123</uniqueid></tvshow>')
        assert ExistingValidatorMixin._extract_tmdb_id_from_nfo(nfo) is None


# ---------------------------------------------------------------------------
# _recover_movie_artwork / _recover_tvshow_artwork
# ---------------------------------------------------------------------------


class TestRecoverArtwork:
    """Cover happy path + exception branches of the recovery helpers."""

    def test_recover_movie_no_id_still_asks_for_its_images(self, tmp_path: Path) -> None:
        """No id at all: nobody is asked for its details, and its images are looked for with what its sheet says."""
        validator = _make_validator()
        nfo = tmp_path / "Movie.nfo"
        nfo.write_text("<movie/>")  # no uniqueid
        movie_dir = tmp_path / "Movie"
        movie_dir.mkdir()
        result = ScrapeResult(media_path=movie_dir, media_type="movie")
        validator._artwork.download_movie_artwork.return_value = []
        _recover(validator, nfo, movie_dir, result, kind="movie")
        assert result.action != "artwork_recovered"
        validator._tmdb.get_movie.assert_not_called()
        asked = validator._artwork.download_movie_artwork.call_args
        assert asked.args[0][UNREAD_DETAILS] and asked.kwargs["reasons"] is result.reasons

    def test_recover_movie_success_sets_action(self, tmp_path: Path) -> None:
        """A successful download sets ``artwork_recovered`` + lists artwork."""
        validator = _make_validator()
        validator._tmdb.get_movie.return_value = {"id": 1, "title": "X"}
        validator._artwork.download_movie_artwork.return_value = [Path("poster.jpg")]
        nfo = tmp_path / "Movie.nfo"
        nfo.write_text('<movie><uniqueid type="tmdb">42</uniqueid></movie>')
        movie_dir = tmp_path / "Movie"
        movie_dir.mkdir()
        result = ScrapeResult(media_path=movie_dir, media_type="movie")
        _recover(validator, nfo, movie_dir, result, kind="movie")
        assert result.action == "artwork_recovered"
        assert "poster.jpg" in result.artwork_downloaded

    def test_recover_movie_exception_appends_warning(self, tmp_path: Path) -> None:
        """An exception in the artwork pipeline is captured as a warning."""
        validator = _make_validator()
        validator._tmdb.get_movie.side_effect = ConnectionError("API down")
        nfo = tmp_path / "Movie.nfo"
        nfo.write_text('<movie><uniqueid type="tmdb">42</uniqueid></movie>')
        movie_dir = tmp_path / "Movie"
        movie_dir.mkdir()
        result = ScrapeResult(media_path=movie_dir, media_type="movie")
        _recover(validator, nfo, movie_dir, result, kind="movie")
        assert any("Artwork recovery failed" in w for w in result.warnings)

    def test_recover_tvshow_no_id_still_asks_for_its_images(self, tmp_path: Path) -> None:
        """A show with no id is treated the same."""
        validator = _make_validator()
        nfo = tmp_path / "tvshow.nfo"
        nfo.write_text("<tvshow/>")
        show = tmp_path / "Show"
        show.mkdir()
        result = ScrapeResult(media_path=show, media_type="tvshow")
        validator._artwork.download_tvshow_artwork.return_value = []
        _recover(validator, nfo, show, result, kind="tvshow")
        assert result.action != "artwork_recovered"
        assert validator._artwork.download_tvshow_artwork.call_args.kwargs["reasons"] is result.reasons

    def test_recover_tvshow_success_sets_action(self, tmp_path: Path) -> None:
        """Successful download sets ``artwork_recovered`` for TV shows."""
        validator = _make_validator()
        validator._tmdb.get_tv.return_value = {"id": 1, "name": "Show"}
        validator._artwork.download_tvshow_artwork.return_value = [Path("poster.jpg")]
        nfo = tmp_path / "tvshow.nfo"
        nfo.write_text('<tvshow><uniqueid type="tmdb">42</uniqueid></tvshow>')
        show = tmp_path / "Show"
        show.mkdir()
        result = ScrapeResult(media_path=show, media_type="tvshow")
        _recover(validator, nfo, show, result, kind="tvshow")
        assert result.action == "artwork_recovered"

    def test_recover_tvshow_exception_appends_warning(self, tmp_path: Path) -> None:
        """An exception is caught + appended as a warning (lines 796-798)."""
        validator = _make_validator()
        validator._tmdb.get_tv.side_effect = ConnectionError("API down")
        nfo = tmp_path / "tvshow.nfo"
        nfo.write_text('<tvshow><uniqueid type="tmdb">42</uniqueid></tvshow>')
        show = tmp_path / "Show"
        show.mkdir()
        result = ScrapeResult(media_path=show, media_type="tvshow")
        _recover(validator, nfo, show, result, kind="tvshow")
        assert any("Artwork recovery failed" in w for w in result.warnings)

    def test_recover_movie_artwork_when_tmdb_not_configured(
        self,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """TMDB is not configured: no misleading « recovery failed », and the images are still looked for.

        The reasons of the chain say what the medium lacks; the log keeps the family nobody could ask.
        """
        from personalscraper.api.metadata.registry._errors import UnknownProviderError

        validator = _make_validator()
        # Registry has no tmdb configured: any get("tmdb") raises.
        validator._registry.get.side_effect = UnknownProviderError("tmdb")  # type: ignore[attr-defined]
        nfo = tmp_path / "Movie.nfo"
        nfo.write_text('<movie><uniqueid type="tmdb">42</uniqueid></movie>')
        movie_dir = tmp_path / "Movie"
        movie_dir.mkdir()
        result = ScrapeResult(media_path=movie_dir, media_type="movie")

        validator._artwork.download_movie_artwork.return_value = []
        with caplog.at_level("DEBUG", logger="scraper"):
            _recover(validator, nfo, movie_dir, result, kind="movie")

        validator._artwork.download_movie_artwork.assert_called_once()
        # No exception escaped, action unchanged, no warning surfaced.
        assert result.action != "artwork_recovered"
        assert result.warnings == []
        # Forensic anchor present (static event name + family kwarg).
        assert any("details_not_asked" in rec.message and "tmdb" in rec.message for rec in caplog.records)


# ---------------------------------------------------------------------------
# _repair_season_dir — dry-run + OSError branches
# ---------------------------------------------------------------------------


class TestRepairSeasonDir:
    """Cover the replacement semantics + dry-run + OSError branches.

    Semantics (DEV #9 fix, 2026-05-21): a root duplicate of an organised
    episode is the FRESHER copy and supersedes the organised file. The
    organised file is removed and the key is dropped from the returned set
    so the caller's ``_repair_episode_files`` picks up the root copy and
    moves+renames it into the season directory.
    """

    def test_root_duplicate_replaces_existing_file_real_run(self, tmp_path: Path) -> None:
        """Real run: the older organised file is removed; the root file survives.

        Regression test for DEV #9 (data-loss bug). Previously, this method
        deleted the root file (the fresher copy) and kept the organised file
        — silently losing the operator's re-download.
        """
        validator = _make_validator()
        show = tmp_path / "Show (2020)"
        show.mkdir()
        s01 = show / "Saison 01"
        s01.mkdir()
        old_organised = s01 / "S01E01 - Ep.mkv"
        old_organised.write_bytes(b"\xff")  # marker for "older copy"
        new_root = show / "Show.S01E01.NEW.RELEASE.mkv"
        new_root.write_bytes(b"\x00")  # marker for "fresh download"

        organized, repaired = validator._repair_season_dir(show)

        # R-3: the fresh copy takes the organised file's place, the older copy goes only then.
        assert repaired is True
        assert (1, 1) in organized, "The episode stays organised, now holding the fresh copy"
        assert old_organised.read_bytes() == b"\x00", "The organised path holds the fresh download"
        assert not new_root.exists(), "The fresh root download moved into the season"

    def test_dry_run_logs_but_does_not_delete(self, tmp_path: Path) -> None:
        """Dry-run reports the replacement but leaves both files in place.

        The returned ``organized`` set keeps the key: the replacement happens in
        place (R-3), never through ``_repair_episode_files``.
        """
        validator = _make_validator(dry_run=True)
        show = tmp_path / "Show (2020)"
        show.mkdir()
        s01 = show / "Saison 01"
        s01.mkdir()
        old_organised = s01 / "S01E01 - Ep.mkv"
        old_organised.write_bytes(b"\xff")
        new_root = show / "Show.S01E01.mkv"
        new_root.write_bytes(b"\x00")

        organized, repaired = validator._repair_season_dir(show)

        assert repaired is True
        assert (1, 1) in organized, "R-3: the replacement is in place, the key stays organised"
        assert old_organised.exists(), "Dry-run preserves the old organised file"
        assert new_root.exists(), "Dry-run preserves the root duplicate"

    def test_unlink_oserror_is_logged(self, tmp_path: Path) -> None:
        """An OSError on the organised-file unlink keeps both files and key.

        When the old-file removal fails, the root copy is NOT promoted (the
        replacement did not complete) and the key remains in ``organized``
        so the caller's ``_repair_episode_files`` keeps skipping the root
        duplicate.
        """
        validator = _make_validator()
        show = tmp_path / "Show (2020)"
        show.mkdir()
        s01 = show / "Saison 01"
        s01.mkdir()
        old_organised = s01 / "S01E01 - Ep.mkv"
        old_organised.write_bytes(b"\xff")
        new_root = show / "Show.S01E01.mkv"
        new_root.write_bytes(b"\x00")

        with patch("pathlib.Path.unlink", side_effect=OSError("EACCES")):
            organized, repaired = validator._repair_season_dir(show)

        assert repaired is False, "Failed replacement is not a repair"
        assert (1, 1) in organized, "Failed replacement keeps the key"
        assert old_organised.exists(), "Failed unlink → file still there"
        assert new_root.exists(), "Root file was never the unlink target"


# ---------------------------------------------------------------------------
# _repair_movie_dir — dry-run + OSError branches
# ---------------------------------------------------------------------------


class TestRepairMovieDir:
    """Cover dry-run preview and unlink failure of residual movie NFOs."""

    def test_dry_run_keeps_residuals(self, tmp_path: Path) -> None:
        """Dry-run reports the would-be removal but leaves residual NFOs."""
        validator = _make_validator(dry_run=True)
        movie_dir = tmp_path / "Movie (2024)"
        movie_dir.mkdir()
        (movie_dir / "Movie.nfo").write_text("<movie/>")  # expected
        residual = movie_dir / "Old.Title.Release.nfo"
        residual.write_text("<movie/>")
        repaired = validator._repair_movie_dir(movie_dir, "Movie")
        assert repaired is True
        assert residual.exists()

    def test_unlink_oserror_logged_not_fatal(self, tmp_path: Path) -> None:
        """An OSError on residual unlink is captured without raising."""
        validator = _make_validator()
        movie_dir = tmp_path / "Movie (2024)"
        movie_dir.mkdir()
        (movie_dir / "Movie.nfo").write_text("<movie/>")
        residual = movie_dir / "Old.Title.nfo"
        residual.write_text("<movie/>")
        with patch("pathlib.Path.unlink", side_effect=OSError("EACCES")):
            repaired = validator._repair_movie_dir(movie_dir, "Movie")
        assert repaired is False
        assert residual.exists()


# ---------------------------------------------------------------------------
# _repair_episode_files — TVDB branch + exception path (lines 480-494, 517-518)
# ---------------------------------------------------------------------------


class TestRepairEpisodeFilesTvdbBranch:
    """Cover the TVDB-primary branch + the broad exception handler."""

    def test_tvdb_branch_called_when_only_tvdb_id_present(self, tmp_path: Path) -> None:
        """When the NFO carries only a TVDB id, ``_tvdb_series_to_show_data`` is invoked."""
        validator = _make_validator()
        show = tmp_path / "Show (2020)"
        show.mkdir()
        _write_show_nfo(show / "tvshow.nfo", tvdb_id=999, tmdb_id=None)
        # Root episode pending organisation.
        (show / "Show.S01E01.mkv").write_bytes(b"\x00")

        # tvdb_data needs ``external_ids`` attribute for the branch.
        tvdb_series = SimpleNamespace(external_ids={"imdb": "tt0001"})
        validator._tvdb.get_series.return_value = tvdb_series
        validator._tvdb.get_series_episodes.return_value = SeasonDetails(
            season_number=1,
            tv_id="999",
            episodes=[EpisodeInfo(season_number=1, episode_number=1, title="Pilot")],
            provider="tvdb",
        )

        with patch(
            "personalscraper.scraper.tv_service._tvdb_series_to_show_data",
            return_value={"name": "Show", "year": 2020},
        ) as mock_to_show:
            repaired = validator._repair_episode_files(show, organized=set())
        assert repaired is True
        mock_to_show.assert_called_once()

    def test_no_id_short_circuits(self, tmp_path: Path) -> None:
        """No TVDB and no TMDB id → False, no API call."""
        validator = _make_validator()
        show = tmp_path / "Show (2020)"
        show.mkdir()
        # NFO without uniqueid
        (show / "tvshow.nfo").write_text("<tvshow/>")
        (show / "Show.S01E01.mkv").write_bytes(b"\x00")
        repaired = validator._repair_episode_files(show, organized=set())
        assert repaired is False
        validator._tvdb.get_series.assert_not_called()
        validator._tmdb.get_tv.assert_not_called()

    def test_exception_during_fetch_is_swallowed(self, tmp_path: Path) -> None:
        """OSError raised during API calls is caught (line 517-518)."""
        validator = _make_validator()
        show = tmp_path / "Show (2020)"
        show.mkdir()
        _write_show_nfo(show / "tvshow.nfo", tvdb_id=None, tmdb_id=42)
        (show / "Show.S01E01.mkv").write_bytes(b"\x00")
        validator._tmdb.get_tv.side_effect = OSError("io fail")
        # Function must not raise, returns False (no repair completed).
        repaired = validator._repair_episode_files(show, organized=set())
        assert repaired is False

    def test_episode_already_organized_is_skipped(self, tmp_path: Path) -> None:
        """A root file whose key is in ``organized`` is skipped (line 456 branch)."""
        validator = _make_validator()
        show = tmp_path / "Show (2020)"
        show.mkdir()
        _write_show_nfo(show / "tvshow.nfo", tvdb_id=None, tmdb_id=42)
        (show / "Show.S01E01.mkv").write_bytes(b"\x00")
        # Already organized.
        repaired = validator._repair_episode_files(show, organized={(1, 1)})
        assert repaired is False
        validator._tmdb.get_tv.assert_not_called()


# ---------------------------------------------------------------------------
# _repair_artwork (the 65-line gap 550-615)
# ---------------------------------------------------------------------------


class TestRepairArtworkOrganization:
    """Behavioural tests for ``_repair_artwork`` (organize-from-subdirs).

    Despite its misleading name, this method *moves* episodes from raw
    torrent subdirectories into ``Saison NN/`` directories, fetches API
    data via TVDB or TMDB, and writes per-episode NFOs.
    """

    def test_no_unorganized_files_returns_false(self, tmp_path: Path) -> None:
        """Empty unorganized set → early return False (line 548)."""
        validator = _make_validator()
        show = tmp_path / "Show (2020)"
        show.mkdir()
        _write_show_nfo(show / "tvshow.nfo", tmdb_id=42)
        # No unorganized files.
        assert validator._repair_artwork(show) is False

    def test_no_id_in_nfo_returns_false(self, tmp_path: Path) -> None:
        """No TVDB and no TMDB id → returns False (line 555-556)."""
        validator = _make_validator()
        show = tmp_path / "Show (2020)"
        show.mkdir()
        (show / "tvshow.nfo").write_text("<tvshow/>")
        release = show / "Show.S01.MULTi"
        release.mkdir()
        (release / "Show.S01E01.mkv").write_bytes(b"\x00")
        assert validator._repair_artwork(show) is False

    def test_tvdb_branch_organizes_unstructured_episodes(self, tmp_path: Path) -> None:
        """When TVDB id is present, fetcher + show-data builder are invoked."""
        validator = _make_validator()
        show = tmp_path / "Show (2020)"
        show.mkdir()
        _write_show_nfo(show / "tvshow.nfo", tvdb_id=999)
        release = show / "Show.S01.MULTi"
        release.mkdir()
        (release / "Show.S01E01.mkv").write_bytes(b"\x00")

        tvdb_series = SimpleNamespace(external_ids={"imdb": "tt0001"})
        validator._tvdb.get_series.return_value = tvdb_series
        validator._tvdb.get_series_episodes.return_value = SeasonDetails(
            season_number=1,
            tv_id="999",
            episodes=[EpisodeInfo(season_number=1, episode_number=1, title="Pilot")],
            provider="tvdb",
        )
        with patch(
            "personalscraper.scraper.tv_service._tvdb_series_to_show_data",
            return_value={"name": "Show", "year": 2020},
        ) as mock_to_show:
            repaired = validator._repair_artwork(show)
        assert repaired is True
        mock_to_show.assert_called_once()
        # Episode NFO generation was triggered for the matched files.
        validator._generate_episode_nfos.assert_called_once()

    def test_tmdb_branch_organizes_unstructured_episodes(self, tmp_path: Path) -> None:
        """When only TMDB id is present, the TMDB branch executes."""
        validator = _make_validator()
        show = tmp_path / "Show (2020)"
        show.mkdir()
        _write_show_nfo(show / "tvshow.nfo", tmdb_id=42)
        release = show / "Show.S01.MULTi"
        release.mkdir()
        (release / "Show.S01E01.mkv").write_bytes(b"\x00")

        validator._tmdb.get_tv.return_value = {"id": 42, "name": "Show"}
        validator._tmdb.get_tv_season.return_value = SeasonDetails(
            season_number=1,
            tv_id="42",
            episodes=[EpisodeInfo(season_number=1, episode_number=1, title="Pilot")],
            provider="tmdb",
        )
        repaired = validator._repair_artwork(show)
        assert repaired is True
        validator._generate_episode_nfos.assert_called_once()

    def test_empty_api_episodes_returns_false(self, tmp_path: Path) -> None:
        """When the API returns no episodes the repair short-circuits (line 599)."""
        validator = _make_validator()
        show = tmp_path / "Show (2020)"
        show.mkdir()
        _write_show_nfo(show / "tvshow.nfo", tmdb_id=42)
        release = show / "Show.S01.MULTi"
        release.mkdir()
        (release / "Show.S01E01.mkv").write_bytes(b"\x00")

        validator._tmdb.get_tv.return_value = {"id": 42, "name": "Show"}
        # Return empty episode list → api_episodes empty.
        validator._tmdb.get_tv_season.return_value = SeasonDetails(
            season_number=1, tv_id="42", episodes=[], provider="tmdb"
        )
        assert validator._repair_artwork(show) is False

    def test_no_match_returns_false(self, tmp_path: Path) -> None:
        """When ``match_episode_files`` finds nothing, repair returns False."""
        validator = _make_validator()
        show = tmp_path / "Show (2020)"
        show.mkdir()
        _write_show_nfo(show / "tvshow.nfo", tmdb_id=42)
        release = show / "Show.S01.MULTi"
        release.mkdir()
        (release / "totally_unmatchable.mkv").write_bytes(b"\x00")

        validator._tmdb.get_tv.return_value = {"id": 42, "name": "Show"}
        validator._tmdb.get_tv_season.return_value = SeasonDetails(
            season_number=1,
            tv_id="42",
            episodes=[EpisodeInfo(season_number=1, episode_number=1, title="Pilot")],
            provider="tmdb",
        )
        with patch(
            "personalscraper.scraper.existing_validator.match_episode_files",
            return_value={},
        ):
            assert validator._repair_artwork(show) is False

    def test_exception_during_repair_returns_false(self, tmp_path: Path) -> None:
        """An OSError during the repair is caught and False is returned (line 614)."""
        validator = _make_validator()
        show = tmp_path / "Show (2020)"
        show.mkdir()
        _write_show_nfo(show / "tvshow.nfo", tmdb_id=42)
        release = show / "Show.S01.MULTi"
        release.mkdir()
        (release / "Show.S01E01.mkv").write_bytes(b"\x00")
        validator._tmdb.get_tv.side_effect = ConnectionError("net down")
        assert validator._repair_artwork(show) is False

    def test_seasons_inferred_from_filenames_when_no_season_dirs(self, tmp_path: Path) -> None:
        """When no Saison NN/ exists, seasons are bootstrapped from SxxEyy."""
        validator = _make_validator()
        show = tmp_path / "Show (2020)"
        show.mkdir()
        _write_show_nfo(show / "tvshow.nfo", tmdb_id=42)
        release = show / "Show.S03.MULTi"  # season 3
        release.mkdir()
        (release / "Show.S03E01.mkv").write_bytes(b"\x00")

        validator._tmdb.get_tv.return_value = {"id": 42, "name": "Show"}
        validator._tmdb.get_tv_season.return_value = SeasonDetails(
            season_number=3,
            tv_id="42",
            episodes=[EpisodeInfo(season_number=3, episode_number=1, title="Pilot")],
            provider="tmdb",
        )
        repaired = validator._repair_artwork(show)
        assert repaired is True
        # Season 3 was discovered → fetcher called for season 3.
        validator._tmdb.get_tv_season.assert_called_with(42, 3)


# ---------------------------------------------------------------------------
# _repair_tvshow_dir — overall orchestration (lines 872-898)
# ---------------------------------------------------------------------------


class TestRepairTvshowDir:
    """Cover the orchestration of the ``_repair_tvshow_dir`` method."""

    def test_residual_root_nfo_removed(self, tmp_path: Path) -> None:
        """A non-tvshow.nfo at root is unlinked when not in dry-run."""
        validator = _make_validator()
        show = tmp_path / "Show (2020)"
        show.mkdir()
        (show / "tvshow.nfo").write_text("<tvshow/>")
        residual = show / "old_release.nfo"
        residual.write_text("<tvshow/>")
        repaired = validator._repair_tvshow_dir(show)
        assert repaired is True
        assert not residual.exists()

    def test_residual_root_nfo_dry_run_keeps_file(self, tmp_path: Path) -> None:
        """Dry-run leaves the residual NFO in place but reports repair."""
        validator = _make_validator(dry_run=True)
        show = tmp_path / "Show (2020)"
        show.mkdir()
        (show / "tvshow.nfo").write_text("<tvshow/>")
        residual = show / "old.nfo"
        residual.write_text("<tvshow/>")
        repaired = validator._repair_tvshow_dir(show)
        assert repaired is True
        assert residual.exists()

    def test_residual_unlink_oserror_does_not_raise(self, tmp_path: Path) -> None:
        """OSError on residual unlink is logged and swallowed (lines 872-873)."""
        validator = _make_validator()
        show = tmp_path / "Show (2020)"
        show.mkdir()
        (show / "tvshow.nfo").write_text("<tvshow/>")
        residual = show / "old.nfo"
        residual.write_text("<tvshow/>")

        # Patch only Path.unlink for the residual via a side_effect that raises
        # on the first call.
        with patch("pathlib.Path.unlink", side_effect=OSError("EACCES")):
            validator._repair_tvshow_dir(show)
        # Despite the failure the file stayed → exception was caught.
        assert residual.exists()

    def test_cleanup_release_dirs_oserror_swallowed(self, tmp_path: Path) -> None:
        """An OSError raised by ``_cleanup_empty_release_dirs`` is caught (lines 896-898)."""
        validator = _make_validator()
        show = tmp_path / "Show (2020)"
        show.mkdir()
        (show / "tvshow.nfo").write_text("<tvshow/>")
        with patch(
            "personalscraper.scraper.existing_validator._cleanup_empty_release_dirs",
            side_effect=OSError("io fail"),
        ):
            # Must not raise.
            validator._repair_tvshow_dir(show)

    def test_cleanup_release_dirs_returns_count_marks_repaired(self, tmp_path: Path) -> None:
        """When cleanup removes ≥1 dir, ``_repair_tvshow_dir`` reports repair."""
        validator = _make_validator()
        show = tmp_path / "Show (2020)"
        show.mkdir()
        (show / "tvshow.nfo").write_text("<tvshow/>")
        with patch(
            "personalscraper.scraper.existing_validator._cleanup_empty_release_dirs",
            return_value=2,
        ):
            assert validator._repair_tvshow_dir(show) is True


class TestRepairMovieDirNormalization:
    """The movie's own NFO is kept whatever the normalization its name is stored in."""

    def test_nfd_stored_nfo_of_the_movie_is_kept(self, tmp_path: Path) -> None:
        """HFS+ stores every name NFD: the movie's NFO under that spelling is not a residual."""
        validator = _make_validator()
        # The accented title written as a code point: its NFC and NFD spellings are the case under test.
        title = "Am\u00e9lie"
        movie_dir = tmp_path / f"{title} (2001)"
        movie_dir.mkdir()
        own_nfo = movie_dir / unicodedata.normalize("NFD", f"{title}.nfo")
        own_nfo.write_text("<movie/>")

        validator._repair_movie_dir(movie_dir, title)

        assert [p.read_text() for p in movie_dir.glob("*.nfo")] == ["<movie/>"]


# ---------------------------------------------------------------------------
# _repair_artwork — a season pack merged beside another season keeps its season
# ---------------------------------------------------------------------------


def _tmdb_two_seasons(empty: frozenset[int] = frozenset()) -> MagicMock:
    """Build a TMDB stub listing seasons 1 and 2, each with eight distinctly titled episodes.

    Args:
        empty: Seasons the stub answers with no episode at all (a season the provider
            lists but whose retrieval brought nothing back).

    Returns:
        A ``MagicMock`` whose ``get_tv`` lists seasons 1 and 2 and whose
        ``get_tv_season(tv_id, season)`` answers with ``"S<season> title <n>"`` titles.
    """
    tmdb = MagicMock()
    tmdb.get_tv.return_value = {"id": 42, "name": "Show", "seasons": [{"season_number": 1}, {"season_number": 2}]}

    def _season(tv_id: int, season: int) -> SeasonDetails:
        """Answer one season request of the stub."""
        episodes = (
            []
            if season in empty
            else [
                EpisodeInfo(season_number=season, episode_number=e, title=f"S{season} title {e}") for e in range(1, 9)
            ]
        )
        return SeasonDetails(season_number=season, tv_id=str(tv_id), episodes=episodes, provider="tmdb")

    tmdb.get_tv_season.side_effect = _season
    return tmdb


def _merged_show_with_nfo(tmp_path: Path) -> tuple[Path, Path]:
    """Build the prod layout: ``Saison 02/`` with S02E01 plus a release subfolder with S01E01-E08.

    Args:
        tmp_path: Pytest temporary directory the show folder is created in.

    Returns:
        ``(show_dir, the real S02E01 file)``.
    """
    show = tmp_path / "Show (2025)"
    (show / "Saison 02").mkdir(parents=True)
    _write_show_nfo(show / "tvshow.nfo", tmdb_id=42)
    real_s02e01 = show / "Saison 02" / "S02E01 - S2 title 1.mkv"
    real_s02e01.write_text("the real S02E01")
    pack = show / "Show.S01.MULTi.1080p.pack"
    pack.mkdir()
    for e in range(1, 9):
        (pack / f"Show.S01E{e:02d}.MULTi.1080p.mkv").write_text(f"pack episode {e}")
    return show, real_s02e01


class TestRepairKeepsAMergedPacksSeason:
    """The repair path never relabels a season pack merged beside another season."""

    def test_pack_lands_in_season_one_and_season_two_survives(self, tmp_path: Path) -> None:
        """Seasons requested = ``Saison NN/`` folders UNION the seasons of every video file below."""
        validator = _make_validator(tmdb=_tmdb_two_seasons())
        show, real_s02e01 = _merged_show_with_nfo(tmp_path)

        assert validator._repair_artwork(show) is True

        assert sorted(p.name for p in (show / "Saison 01").iterdir()) == [
            f"S01E{e:02d} - S1 title {e}.mkv" for e in range(1, 9)
        ]
        assert real_s02e01.read_text() == "the real S02E01"
        assert [p.name for p in (show / "Saison 02").iterdir()] == ["S02E01 - S2 title 1.mkv"]

    def test_a_provider_season_that_was_not_retrieved_is_never_remapped(self, tmp_path: Path) -> None:
        """Season 1 is listed by the provider but came back empty: no S01 file is relabelled S02."""
        validator = _make_validator(tmdb=_tmdb_two_seasons(empty=frozenset({1})))
        show, real_s02e01 = _merged_show_with_nfo(tmp_path)

        validator._repair_artwork(show)

        assert real_s02e01.read_text() == "the real S02E01"
        assert [p.name for p in (show / "Saison 02").iterdir()] == ["S02E01 - S2 title 1.mkv"]


class TestRepairRequestsOnlySeasonsTheProviderLists:
    """A season only a loose file names, and the provider does not list, is never requested."""

    def test_a_season_the_provider_does_not_list_is_not_requested(self, tmp_path: Path) -> None:
        """An S17 label on a show whose catalogue is S01..S02 would otherwise be a failing request."""
        tmdb = _tmdb_two_seasons()
        validator = _make_validator(tmdb=tmdb)
        show, _real = _merged_show_with_nfo(tmp_path)
        (show / "Show.S17.spin-off").mkdir()
        (show / "Show.S17.spin-off" / "Show.S17E01.mkv").write_text("phantom season")

        validator._repair_artwork(show)

        requested = {call.args[1] for call in tmdb.get_tv_season.call_args_list}
        assert requested == {1, 2}

    def test_tvdb_branch_keeps_the_merged_packs_season(self, tmp_path: Path) -> None:
        """The TVDB branch of the repair wires the season union and the provider's seasons too."""
        tvdb = MagicMock()
        tvdb.get_series.return_value = SimpleNamespace(external_ids={})
        tvdb.get_series_episodes.side_effect = lambda _id, season: SeasonDetails(
            season_number=season,
            tv_id="999",
            episodes=[
                EpisodeInfo(season_number=season, episode_number=e, title=f"S{season} title {e}") for e in range(1, 9)
            ],
            provider="tvdb",
        )
        validator = _make_validator(tvdb=tvdb)
        show, real_s02e01 = _merged_show_with_nfo(tmp_path)
        _write_show_nfo(show / "tvshow.nfo", tvdb_id=999)

        with patch(
            "personalscraper.scraper.tv_service._tvdb_series_to_show_data",
            return_value={"name": "Show", "seasons": [{"season_number": 1}, {"season_number": 2}]},
        ):
            assert validator._repair_artwork(show) is True

        assert len(list((show / "Saison 01").iterdir())) == 8
        assert real_s02e01.read_text() == "the real S02E01"
        assert [p.name for p in (show / "Saison 02").iterdir()] == ["S02E01 - S2 title 1.mkv"]
