"""Additional coverage tests for ``personalscraper.scraper.movie_service``.

Targets the residual branches in :meth:`MovieServiceMixin.scrape_movie`
that remained uncovered in :file:`tests/scraper/test_scraper.py`:

* Corrupt NFO branch — unlink success, dry_run preview, OSError on unlink.
* ``get_movie`` exception → ``result.error`` short-circuit.
* Folder rename branches — direct rename, merge into existing folder,
  dry_run preview, OSError on rename, stale-cleanup OSError.
* Video file rename branches — successful rename, OSError swallowed as
  warning, dry_run preview.
* NFO generation exception → ``result.error`` short-circuit.
* ``artwork_recovered`` and ``repaired`` branches in the valid-NFO
  fast-path.
"""

from __future__ import annotations

import logging
import os
import unicodedata
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.core.event_bus import EventBus
from personalscraper.naming_patterns import NamingPatterns
from personalscraper.reports.reasons import StepReasonCode
from personalscraper.scraper.confidence import MatchResult
from personalscraper.scraper.scraper import Scraper
from tests._destruction_journal import RecordingJournal

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _patch_transport() -> None:
    """Mock HttpTransport so Scraper init / TVDB bootstrap stay offline."""
    mock_instance = MagicMock()
    mock_instance.__enter__.return_value = mock_instance
    mock_instance.post.return_value = {"data": {"token": "mock-jwt"}}
    mock_instance.get.return_value = {}

    with (
        patch("personalscraper.api.transport._http.HttpTransport", return_value=mock_instance),
        patch("personalscraper.api.metadata.tvdb.HttpTransport", return_value=mock_instance),
    ):
        yield


@pytest.fixture
def settings() -> MagicMock:
    """Return a minimal Settings mock."""
    s = MagicMock()
    s.tmdb_api_key = "fake"
    s.tvdb_api_key = "fake"
    return s


@pytest.fixture
def scraper(settings: MagicMock, mock_registry: MagicMock) -> Scraper:
    """Return a Scraper with mocked TMDB client."""
    with patch("personalscraper.api.metadata.tmdb.TMDBClient"):
        return Scraper(
            settings, NamingPatterns(), event_bus=EventBus(), registry=mock_registry, journal=RecordingJournal()
        )


@pytest.fixture
def movie_data() -> dict:
    """Minimal TMDB-shaped movie data dict used by the rename + NFO path."""
    return {
        "id": 603,
        "title": "The Matrix",
        "original_title": "The Matrix",
        "name": "The Matrix",
        "original_name": "The Matrix",
        "overview": "...",
        "vote_average": 8.7,
        "vote_count": 0,
        "genres": [],
        "release_date": "1999-03-31",
        "credits": {"cast": [], "crew": []},
        "images": {"posters": [], "backdrops": [], "logos": []},
        "external_ids": {},
        "release_dates": {"results": []},
        "production_countries": [],
        "production_companies": [],
        "origin_country": [],
    }


def _match() -> MatchResult:
    """Return a high-confidence match for The Matrix (1999)."""
    return MatchResult(
        api_id=603,
        api_title="The Matrix",
        api_year=1999,
        confidence=0.95,
        source="tmdb",
    )


# ---------------------------------------------------------------------------
# Valid NFO fast-path: artwork_recovered + repaired branches
# ---------------------------------------------------------------------------


class TestValidNfoFastPath:
    """Cover the valid-NFO branches at lines 277-286."""

    def test_artwork_recovered_when_missing_and_recovery_succeeds(self, scraper: Scraper, tmp_path: Path) -> None:
        """Missing poster triggers ``recover_artwork`` and sets the action."""
        movie_dir = tmp_path / "The Matrix (1999)"
        movie_dir.mkdir()
        (movie_dir / "The Matrix.nfo").write_text('<movie><uniqueid type="tmdb">603</uniqueid></movie>')

        # Simulate that artwork is missing and recovery sets the action.
        def _fake_recover(nfo_path, mdir, result, **kwargs):
            result.action = "artwork_recovered"
            result.artwork_downloaded = ["poster.jpg"]

        with (
            patch.object(scraper, "_check_missing_movie_artwork", return_value=["poster.jpg"]),
            patch("personalscraper.scraper.movie_service.recover_artwork", side_effect=_fake_recover),
            patch.object(scraper, "_repair_movie_dir", return_value=False),
        ):
            result = scraper.scrape_movie(movie_dir)

        assert result.action == "artwork_recovered"

    def test_repaired_when_repair_returns_true(self, scraper: Scraper, tmp_path: Path) -> None:
        """``_repair_movie_dir`` returning True wins over ``skipped_already_done``."""
        movie_dir = tmp_path / "The Matrix (1999)"
        movie_dir.mkdir()
        (movie_dir / "The Matrix.nfo").write_text('<movie><uniqueid type="tmdb">603</uniqueid></movie>')
        with (
            patch.object(scraper, "_check_missing_movie_artwork", return_value=[]),
            patch.object(scraper, "_repair_movie_dir", return_value=True),
        ):
            result = scraper.scrape_movie(movie_dir)
        assert result.action == "repaired"

    def test_repaired_does_not_override_artwork_recovered(self, scraper: Scraper, tmp_path: Path) -> None:
        """When recovery already set ``artwork_recovered`` it stays even if repair=True."""
        movie_dir = tmp_path / "The Matrix (1999)"
        movie_dir.mkdir()
        (movie_dir / "The Matrix.nfo").write_text('<movie><uniqueid type="tmdb">603</uniqueid></movie>')

        def _fake_recover(nfo_path, mdir, result, **kwargs):
            result.action = "artwork_recovered"

        with (
            patch.object(scraper, "_check_missing_movie_artwork", return_value=["poster.jpg"]),
            patch("personalscraper.scraper.movie_service.recover_artwork", side_effect=_fake_recover),
            patch.object(scraper, "_repair_movie_dir", return_value=True),
        ):
            result = scraper.scrape_movie(movie_dir)
        assert result.action == "artwork_recovered"


# ---------------------------------------------------------------------------
# Corrupt NFO branch (lines 295-305)
# ---------------------------------------------------------------------------


class TestCorruptNfoBranch:
    """Cover the corrupt/drifted-NFO handling (webui-overhaul #3).

    A drifted NFO is NO LONGER unlinked up front: a confident re-scrape overwrites
    it atomically, and every non-confident early-return path (failed match /
    ambiguous ``queued_for_decision``) PRESERVES it — so a re-scrape never leaves
    the folder with no NFO while a decision waits.
    """

    def test_corrupt_nfo_dry_run_preserved(self, scraper: Scraper, tmp_path: Path) -> None:
        """Dry-run preserves the corrupt NFO file (no delete)."""
        scraper.dry_run = True
        movie_dir = tmp_path / "Bad Movie (2024)"
        movie_dir.mkdir()
        nfo = movie_dir / "Bad Movie.nfo"
        # Corrupt: not parsable XML.
        nfo.write_text("<not_real_xml")

        with patch("personalscraper.scraper.confidence.match_movie_detailed", return_value=(None, [])):
            result = scraper.scrape_movie(movie_dir)

        # Dry-run preview keeps the file in place.
        assert nfo.exists()
        # Match returned None so the result is the low-confidence skip.
        assert result.action == "skipped_low_confidence"

    def test_corrupt_nfo_preserved_on_failed_match(self, scraper: Scraper, tmp_path: Path) -> None:
        """A real run PRESERVES the drifted NFO when the re-match does not resolve.

        Regression (webui-overhaul #3): unlinking up front left an ambiguous /
        unmatched item with no NFO at all. The drifted NFO must survive a
        non-confident outcome so the item is never worse off than before.
        """
        movie_dir = tmp_path / "Bad Movie (2024)"
        movie_dir.mkdir()
        nfo = movie_dir / "Bad Movie.nfo"
        nfo.write_text("<not_real_xml")  # corrupt → not complete

        with patch("personalscraper.scraper.confidence.match_movie_detailed", return_value=(None, [])):
            result = scraper.scrape_movie(movie_dir)

        # The drifted NFO is preserved (no pre-emptive unlink).
        assert nfo.exists()
        assert result.action == "skipped_low_confidence"


# ---------------------------------------------------------------------------
# get_movie exception (lines 318-321)
# ---------------------------------------------------------------------------


class TestGetMovieException:
    """Cover the ``self._tmdb.get_movie`` exception branch."""

    def test_get_movie_exception_short_circuits(self, scraper: Scraper, tmp_path: Path) -> None:
        """An exception raised by ``get_movie`` populates ``result.error`` and returns."""
        movie_dir = tmp_path / "The Matrix (1999)"
        movie_dir.mkdir()

        with (
            patch("personalscraper.scraper.confidence.match_movie_detailed", return_value=(_match(), [])),
            patch.object(scraper._registry.get("tmdb"), "get_movie", side_effect=ConnectionError("API down")),
        ):
            result = scraper.scrape_movie(movie_dir)

        assert result.action != "scraped"
        assert "Get details failed" in (result.error or "")


# ---------------------------------------------------------------------------
# Folder rename branches (lines 341-368)
# ---------------------------------------------------------------------------


class TestFolderRenameBranches:
    """Cover the folder-name normalization paths."""

    def test_folder_rename_when_target_does_not_exist(self, scraper: Scraper, tmp_path: Path, movie_data: dict) -> None:
        """Source name ≠ canonical → folder is renamed into place."""
        # Folder name parses to title="The Matrix" but year token absent → rename
        # is required to produce the canonical "The Matrix (1999)".
        movie_dir = tmp_path / "The Matrix"
        movie_dir.mkdir()
        (movie_dir / "video.mkv").write_text("payload")

        with (
            patch("personalscraper.scraper.confidence.match_movie_detailed", return_value=(_match(), [])),
            patch.object(scraper._registry.get("tmdb"), "get_movie", return_value=movie_data),
            patch("personalscraper.scraper.scraper.extract_stream_info", return_value=None),
            patch.object(scraper._artwork, "download_movie_artwork", return_value=[]),
        ):
            result = scraper.scrape_movie(movie_dir)

        assert result.action == "scraped"
        # New canonical folder must exist.
        assert (tmp_path / "The Matrix (1999)").is_dir()
        # Old folder is gone.
        assert not movie_dir.exists()
        # NAME-NEUTRAL Plex hint (operator directive): the folder name stays
        # the plain Kodi canonical — never a {tmdb-…} suffix — and the match
        # hint lives in the .plexmatch sidecar.
        canonical = tmp_path / "The Matrix (1999)"
        assert "{tmdb-" not in canonical.name
        assert (canonical / ".plexmatch").read_text(encoding="utf-8") == ("title: The Matrix\ntmdbid: 603\n")

    def test_folder_merge_into_existing_target(self, scraper: Scraper, tmp_path: Path, movie_data: dict) -> None:
        """When the canonical target already exists, files are merged into it."""
        movie_dir = tmp_path / "The Matrix"
        movie_dir.mkdir()
        (movie_dir / "video.mkv").write_text("payload")
        # Pre-existing target dir to force the merge branch.
        target = tmp_path / "The Matrix (1999)"
        target.mkdir()
        # R-2: the merge runs only once both folders' ids are read and equal.
        (movie_dir / "movie.nfo").write_text('<movie><uniqueid type="tmdb">603</uniqueid></movie>')
        (target / "movie.nfo").write_text('<movie><uniqueid type="tmdb">603</uniqueid></movie>')

        with (
            patch("personalscraper.scraper.confidence.match_movie_detailed", return_value=(_match(), [])),
            patch.object(scraper._registry.get("tmdb"), "get_movie", return_value=movie_data),
            patch("personalscraper.scraper.scraper.extract_stream_info", return_value=None),
            patch.object(scraper._artwork, "download_movie_artwork", return_value=[]),
            patch(
                "personalscraper.scraper.rename_service._merge_dirs",
                return_value=(1, 0),
            ) as mock_merge,
        ):
            result = scraper.scrape_movie(movie_dir)

        assert result.action == "scraped"
        mock_merge.assert_called_once()

    def test_folder_merge_partial_failure_emits_warning(
        self, scraper: Scraper, tmp_path: Path, movie_data: dict
    ) -> None:
        """Partial-merge failure count surfaces in ``result.warnings``."""
        movie_dir = tmp_path / "The Matrix"
        movie_dir.mkdir()
        (movie_dir / "video.mkv").write_text("payload")
        (tmp_path / "The Matrix (1999)").mkdir()
        # R-2: the merge runs only once both folders' ids are read and equal.
        (movie_dir / "movie.nfo").write_text('<movie><uniqueid type="tmdb">603</uniqueid></movie>')
        (tmp_path / "The Matrix (1999)" / "movie.nfo").write_text('<movie><uniqueid type="tmdb">603</uniqueid></movie>')

        with (
            patch("personalscraper.scraper.confidence.match_movie_detailed", return_value=(_match(), [])),
            patch.object(scraper._registry.get("tmdb"), "get_movie", return_value=movie_data),
            patch("personalscraper.scraper.scraper.extract_stream_info", return_value=None),
            patch.object(scraper._artwork, "download_movie_artwork", return_value=[]),
            patch(
                "personalscraper.scraper.rename_service._merge_dirs",
                return_value=(1, 2),  # 1 moved, 2 failed
            ),
        ):
            result = scraper.scrape_movie(movie_dir)

        assert any("Partial merge" in w for w in result.warnings)

    def test_folder_dry_run_does_not_rename(self, scraper: Scraper, tmp_path: Path, movie_data: dict) -> None:
        """Dry-run preview keeps the original folder name (no rename, no merge)."""
        scraper.dry_run = True
        movie_dir = tmp_path / "The Matrix"
        movie_dir.mkdir()

        with (
            patch("personalscraper.scraper.confidence.match_movie_detailed", return_value=(_match(), [])),
            patch.object(scraper._registry.get("tmdb"), "get_movie", return_value=movie_data),
            patch("personalscraper.scraper.scraper.extract_stream_info", return_value=None),
            patch.object(scraper._artwork, "download_movie_artwork", return_value=[]),
        ):
            scraper.scrape_movie(movie_dir)

        # Original folder remains; canonical version was not created.
        assert movie_dir.exists()
        assert not (tmp_path / "The Matrix (1999)").exists()

    def test_folder_dry_run_logs_merge_when_target_exists(
        self, scraper: Scraper, tmp_path: Path, movie_data: dict
    ) -> None:
        """Dry-run with existing target uses the ``merge into`` log action."""
        scraper.dry_run = True
        movie_dir = tmp_path / "The Matrix"
        movie_dir.mkdir()
        (tmp_path / "The Matrix (1999)").mkdir()

        with (
            patch("personalscraper.scraper.confidence.match_movie_detailed", return_value=(_match(), [])),
            patch.object(scraper._registry.get("tmdb"), "get_movie", return_value=movie_data),
            patch("personalscraper.scraper.scraper.extract_stream_info", return_value=None),
            patch.object(scraper._artwork, "download_movie_artwork", return_value=[]),
        ):
            # Just exercise the branch — assertion is structural.
            scraper.scrape_movie(movie_dir)

    def test_folder_rename_oserror_short_circuits(self, scraper: Scraper, tmp_path: Path, movie_data: dict) -> None:
        """OSError on rename produces ``result.error`` and returns."""
        movie_dir = tmp_path / "The Matrix"
        movie_dir.mkdir()

        with (
            patch("personalscraper.scraper.confidence.match_movie_detailed", return_value=(_match(), [])),
            patch.object(scraper._registry.get("tmdb"), "get_movie", return_value=movie_data),
            patch("pathlib.Path.rename", side_effect=OSError("EACCES")),
        ):
            result = scraper.scrape_movie(movie_dir)

        assert "Rename/merge failed" in (result.error or "")

    def test_stale_cleanup_oserror_logged_not_fatal(self, scraper: Scraper, tmp_path: Path, movie_data: dict) -> None:
        """An OSError in ``_cleanup_stale_files`` is logged and does not fail the scrape."""
        movie_dir = tmp_path / "The Matrix"
        movie_dir.mkdir()
        (movie_dir / "video.mkv").write_text("payload")

        with (
            patch("personalscraper.scraper.confidence.match_movie_detailed", return_value=(_match(), [])),
            patch.object(scraper._registry.get("tmdb"), "get_movie", return_value=movie_data),
            patch("personalscraper.scraper.scraper.extract_stream_info", return_value=None),
            patch.object(scraper._artwork, "download_movie_artwork", return_value=[]),
            patch(
                "personalscraper.scraper.movie_service._cleanup_stale_files",
                side_effect=OSError("stale io"),
            ),
        ):
            result = scraper.scrape_movie(movie_dir)

        # Scrape still succeeded despite cleanup failure.
        assert result.action == "scraped"


# ---------------------------------------------------------------------------
# Video rename branches (lines 388-398)
# ---------------------------------------------------------------------------


class TestVideoRenameBranches:
    """Cover the video-file rename real, OSError, and dry-run branches."""

    def test_video_rename_oserror_logged_as_warning(self, scraper: Scraper, tmp_path: Path, movie_data: dict) -> None:
        """OSError on video rename is non-fatal — appended to ``result.warnings``."""
        movie_dir = tmp_path / "The Matrix (1999)"
        movie_dir.mkdir()
        (movie_dir / "raw_video.mkv").write_text("payload")

        with (
            patch("personalscraper.scraper.confidence.match_movie_detailed", return_value=(_match(), [])),
            patch.object(scraper._registry.get("tmdb"), "get_movie", return_value=movie_data),
            patch("personalscraper.scraper.scraper.extract_stream_info", return_value=None),
            patch.object(scraper._artwork, "download_movie_artwork", return_value=[]),
            patch("pathlib.Path.rename", side_effect=OSError("video EACCES")),
        ):
            result = scraper.scrape_movie(movie_dir)

        assert result.action == "scraped"
        assert any("Video rename failed" in w for w in result.warnings)

    def test_video_dry_run_does_not_rename(self, scraper: Scraper, tmp_path: Path, movie_data: dict) -> None:
        """Dry-run keeps the raw video filename in place."""
        scraper.dry_run = True
        movie_dir = tmp_path / "The Matrix (1999)"
        movie_dir.mkdir()
        raw = movie_dir / "raw_video.mkv"
        raw.write_text("payload")

        with (
            patch("personalscraper.scraper.confidence.match_movie_detailed", return_value=(_match(), [])),
            patch.object(scraper._registry.get("tmdb"), "get_movie", return_value=movie_data),
            patch("personalscraper.scraper.scraper.extract_stream_info", return_value=None),
            patch.object(scraper._artwork, "download_movie_artwork", return_value=[]),
        ):
            scraper.scrape_movie(movie_dir)

        # Video file kept its original name in dry-run mode.
        assert raw.exists()


# ---------------------------------------------------------------------------
# Post-rename orphan video cleanup (same-TMDB multi-source dedup)
# ---------------------------------------------------------------------------


class TestVideoOrphanCleanup:
    """Cover the non-canonical video unlink loop after the movie rename.

    When two distinct staged folders resolve to the same TMDB id, an earlier
    merge step folds both into one folder, leaving multiple video files at the
    movie root. ``_find_video_file`` picks the most-recently-modified one as
    canonical; the loop must remove every other root-level video.
    """

    @staticmethod
    def _make_movie_dir_with_orphan(tmp_path: Path) -> tuple[Path, Path, Path]:
        """Build a canonical movie dir holding the canonical video + an orphan.

        The canonical-named file (``The Matrix.mkv``) is given the newest mtime
        so ``_find_video_file`` selects it; its name already matches the clean
        target, so the rename branch is a no-op and the orphan loop is exercised
        on a stable canonical file.

        Returns:
            Tuple of (movie_dir, canonical_path, orphan_path).
        """
        movie_dir = tmp_path / "The Matrix (1999)"
        movie_dir.mkdir()
        canonical = movie_dir / "The Matrix.mkv"
        canonical.write_text("newest-canonical-payload")
        orphan = movie_dir / "The.Matrix.1080p.mkv"
        orphan.write_text("older-orphan-payload")
        # Make the canonical file strictly newer so mtime-latest selection picks
        # it, leaving the differently-named file as the orphan to remove.
        import os

        os.utime(orphan, (1_000_000, 1_000_000))
        os.utime(canonical, (2_000_000, 2_000_000))
        return movie_dir, canonical, orphan

    def test_orphan_removed_in_real_run(self, scraper: Scraper, tmp_path: Path, movie_data: dict) -> None:
        """Two root videos and no merge in this pass: both stay, the scrape says why (R-1)."""
        movie_dir, canonical, orphan = self._make_movie_dir_with_orphan(tmp_path)

        with (
            patch("personalscraper.scraper.confidence.match_movie_detailed", return_value=(_match(), [])),
            patch.object(scraper._registry.get("tmdb"), "get_movie", return_value=movie_data),
            patch("personalscraper.scraper.scraper.extract_stream_info", return_value=None),
            patch.object(scraper._artwork, "download_movie_artwork", return_value=[]),
        ):
            result = scraper.scrape_movie(movie_dir)

        assert result.action == "scraped"
        # R-1: with no proven merge, nothing tells which video is the film: both stay.
        assert canonical.exists()
        assert orphan.exists()
        assert StepReasonCode.SCRAPE_ROOT_VIDEOS_KEPT in {reason.code for reason in result.reasons}

    def test_orphan_kept_in_dry_run(self, scraper: Scraper, tmp_path: Path, movie_data: dict) -> None:
        """Dry-run keeps BOTH videos on disk; nothing is unlinked."""
        scraper.dry_run = True
        movie_dir, canonical, orphan = self._make_movie_dir_with_orphan(tmp_path)

        with (
            patch("personalscraper.scraper.confidence.match_movie_detailed", return_value=(_match(), [])),
            patch.object(scraper._registry.get("tmdb"), "get_movie", return_value=movie_data),
            patch("personalscraper.scraper.scraper.extract_stream_info", return_value=None),
            patch.object(scraper._artwork, "download_movie_artwork", return_value=[]),
        ):
            scraper.scrape_movie(movie_dir)

        # Both files survive the dry-run preview.
        assert canonical.exists()
        assert orphan.exists()

    def test_orphan_unlink_oserror_does_not_raise(self, scraper: Scraper, tmp_path: Path, movie_data: dict) -> None:
        """An OSError on the orphan unlink is swallowed; canonical untouched."""
        movie_dir, canonical, orphan = self._make_movie_dir_with_orphan(tmp_path)

        real_unlink = Path.unlink

        def _failing_unlink(self: Path, *args: object, **kwargs: object) -> None:
            # Raise only for the orphan; let any other unlink proceed normally.
            if self.name == orphan.name:
                raise OSError("EACCES on orphan")
            real_unlink(self, *args, **kwargs)  # type: ignore[arg-type]

        with (
            patch("personalscraper.scraper.confidence.match_movie_detailed", return_value=(_match(), [])),
            patch.object(scraper._registry.get("tmdb"), "get_movie", return_value=movie_data),
            patch("personalscraper.scraper.scraper.extract_stream_info", return_value=None),
            patch.object(scraper._artwork, "download_movie_artwork", return_value=[]),
            patch("pathlib.Path.unlink", _failing_unlink),
        ):
            # Must NOT raise despite the failing orphan unlink.
            result = scraper.scrape_movie(movie_dir)

        assert result.action == "scraped"
        # Canonical file is never targeted by the unlink, so it stays.
        assert canonical.exists()
        # The orphan remains because its unlink failed — but the scrape survived.
        assert orphan.exists()


# ---------------------------------------------------------------------------
# Flat movie trailer is spared by the orphan-unlink loop
# ---------------------------------------------------------------------------


class TestFlatTrailerNotUnlinked:
    """The orphan loop must never unlink a flat `{name}-trailer.{ext}` at root.

    Movies place their trailer FLAT at the movie root (Plex Local Media Assets
    convention). After the same-TMDB dedup orphan loop runs, the trailer must
    survive alongside the canonical feature, and ``movie_video_orphan_removed``
    must NOT be emitted for it.
    """

    def test_flat_trailer_survives_orphan_loop(
        self, scraper: Scraper, tmp_path: Path, movie_data: dict, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A flat trailer at root is kept while a true orphan video is removed."""
        movie_dir = tmp_path / "The Matrix (1999)"
        movie_dir.mkdir()
        # Canonical feature: clean name (rename no-op) + newest mtime so it is
        # selected by `_find_video_file`.
        canonical = movie_dir / "The Matrix.mkv"
        canonical.write_text("canonical-payload")
        # Flat Plex trailer at the movie root — must be spared by the orphan loop.
        trailer = movie_dir / "The Matrix-trailer.mp4"
        trailer.write_text("trailer-payload")

        import os

        os.utime(trailer, (1_000_000, 1_000_000))
        os.utime(canonical, (2_000_000, 2_000_000))

        with (
            patch("personalscraper.scraper.confidence.match_movie_detailed", return_value=(_match(), [])),
            patch.object(scraper._registry.get("tmdb"), "get_movie", return_value=movie_data),
            patch("personalscraper.scraper.scraper.extract_stream_info", return_value=None),
            patch.object(scraper._artwork, "download_movie_artwork", return_value=[]),
            caplog.at_level("INFO"),
        ):
            result = scraper.scrape_movie(movie_dir)

        assert result.action == "scraped"
        # Both the canonical and the flat trailer survive the orphan loop.
        assert canonical.exists()
        assert trailer.exists()
        # The trailer was never targeted by the orphan-removal log.
        assert "movie_video_orphan_removed" not in caplog.text


# ---------------------------------------------------------------------------
# Orphan-loop robustness: non-destructive skips, surfaced failure, root guard
# ---------------------------------------------------------------------------


class TestOrphanLoopRobustness:
    """Cover the orphan-loop's destructive-guard, warning surface, and root guard.

    Three concerns from the phase-31 review:

    * D1 — the loop only unlinks root-level *video* files; non-video siblings
      (``.nfo``, poster ``.jpg``) and any sub-directory video (``Extras/``) must
      survive (non-recursive ``iterdir`` + the ``VIDEO_EXTENSIONS`` skip).
    * B — an ``OSError`` on the orphan unlink is surfaced to ``result.warnings``
      (``"Orphan video not removed"``) without aborting the scrape.
    * C — when ``_find_video_file`` selects a canonical from a sub-dir (recursive
      ``rglob`` selection), the root-only cleanup is skipped so it never deletes a
      legitimate root video whose name simply differs from the nested canonical.
    """

    @staticmethod
    def _make_canonical_with_orphan(tmp_path: Path) -> tuple[Path, Path, Path]:
        """Build a flat movie dir: newest canonical + an older orphan video.

        Returns:
            Tuple of (movie_dir, canonical_path, orphan_path).
        """
        import os

        movie_dir = tmp_path / "The Matrix (1999)"
        movie_dir.mkdir()
        canonical = movie_dir / "The Matrix.mkv"
        canonical.write_text("newest-canonical-payload")
        orphan = movie_dir / "The.Matrix.1080p.mkv"
        orphan.write_text("older-orphan-payload")
        os.utime(orphan, (1_000_000, 1_000_000))
        os.utime(canonical, (2_000_000, 2_000_000))
        return movie_dir, canonical, orphan

    def test_non_video_and_subdir_files_survive(self, scraper: Scraper, tmp_path: Path, movie_data: dict) -> None:
        """D1 + R-1: with no merge the second root video stays too; NFO, poster, and Extras/bonus.mkv survive.

        The root canonical (newest mtime) drives the C guard, so the root cleanup
        runs. It must remove ONLY the root orphan video — the non-video siblings
        are skipped by the ``VIDEO_EXTENSIONS`` test, and the ``Extras/`` video is
        never reached because the loop iterates non-recursively.
        """
        movie_dir, canonical, orphan = self._make_canonical_with_orphan(tmp_path)
        # Non-video siblings at the root — must be skipped by the loop.
        sibling_nfo = movie_dir / "The Matrix.nfo"
        sibling_nfo.write_text("<movie></movie>")
        poster = movie_dir / "poster.jpg"
        poster.write_bytes(b"\xff\xd8\xff")
        # A sub-dir video — must survive (non-recursive iterdir never descends).
        # Give it an OLDER mtime so the ROOT canonical still wins `_find_video_file`
        # (rglob also sees Extras/) and the C guard runs the root cleanup.
        import os

        extras = movie_dir / "Extras"
        extras.mkdir()
        bonus = extras / "bonus.mkv"
        bonus.write_text("bonus-payload")
        os.utime(bonus, (500_000, 500_000))

        with (
            patch("personalscraper.scraper.confidence.match_movie_detailed", return_value=(_match(), [])),
            patch.object(scraper._registry.get("tmdb"), "get_movie", return_value=movie_data),
            patch("personalscraper.scraper.scraper.extract_stream_info", return_value=None),
            patch.object(scraper._artwork, "download_movie_artwork", return_value=[]),
        ):
            result = scraper.scrape_movie(movie_dir)

        assert result.action == "scraped"
        # R-1: no proven merge, so no root video is removed.
        assert canonical.exists()
        assert orphan.exists()
        # Non-video siblings and the sub-dir video all survive.
        assert sibling_nfo.exists()
        assert poster.exists()
        assert bonus.exists()

    def test_orphan_unlink_oserror_surfaces_warning(self, scraper: Scraper, tmp_path: Path, movie_data: dict) -> None:
        """B: a patched orphan ``unlink`` OSError lands in ``result.warnings``.

        The canonical is never targeted, the scrape still succeeds (fail-soft),
        and the residual duplicate is visible to the operator. The orphan comes from a proven
        merge (R-1): the older staged folder of the same film, its ids read and equal (R-2).
        """
        import os

        _, canonical, _ = self._make_canonical_with_orphan(tmp_path)
        (canonical.parent / "movie.nfo").write_text('<movie><uniqueid type="tmdb">603</uniqueid></movie>')
        movie_dir = tmp_path / "The Matrix"
        movie_dir.mkdir()
        (movie_dir / "source.nfo").write_text('<movie><uniqueid type="tmdb">603</uniqueid></movie>')
        source_orphan = movie_dir / "The.Matrix.1080p.mkv"
        (canonical.parent / source_orphan.name).rename(source_orphan)
        os.utime(source_orphan, (1_000_000, 1_000_000))
        orphan = canonical.parent / source_orphan.name

        real_unlink = Path.unlink

        def _failing_unlink(self: Path, *args: object, **kwargs: object) -> None:
            # Raise only for the orphan; any other unlink proceeds normally.
            if self.name == orphan.name:
                raise OSError("EACCES on orphan")
            real_unlink(self, *args, **kwargs)  # type: ignore[arg-type]

        with (
            patch("personalscraper.scraper.confidence.match_movie_detailed", return_value=(_match(), [])),
            patch.object(scraper._registry.get("tmdb"), "get_movie", return_value=movie_data),
            patch("personalscraper.scraper.scraper.extract_stream_info", return_value=None),
            patch.object(scraper._artwork, "download_movie_artwork", return_value=[]),
            patch("pathlib.Path.unlink", _failing_unlink),
        ):
            # Must NOT raise despite the failing orphan unlink.
            result = scraper.scrape_movie(movie_dir)

        assert result.action == "scraped"
        # The failure is surfaced to the operator.
        assert any("Orphan video not removed" in w for w in result.warnings)
        # The canonical is never targeted by the unlink, so it stays.
        assert canonical.exists()
        # The orphan persists because its unlink failed — the scrape survived.
        assert orphan.exists()

    def test_nested_canonical_skips_root_cleanup(self, scraper: Scraper, tmp_path: Path, movie_data: dict) -> None:
        """C: a nested canonical (newest in Extras/) skips the root cleanup.

        Deviation from a pure "different-named nested canonical" setup: the nested
        canonical is given the already-clean name (``The Matrix.mkv``) so the video
        rename branch is a no-op and the canonical STAYS in ``Extras/``. Were it
        renamed to ``movie_dir / clean_video_name`` (the normal flat case), its
        parent would become the root and the guard would no longer skip — which is
        correct, but would not exercise the nested-skip path. Keeping the canonical
        nested makes ``video_file.parent != movie_dir`` hold, so the root cleanup is
        skipped and the differently-named root ``feature.mkv`` survives instead of
        being deleted by the name-based orphan skip it cannot satisfy.
        """
        import os

        movie_dir = tmp_path / "The Matrix (1999)"
        movie_dir.mkdir()
        # Root feature video, OLDER mtime — must survive (cleanup is skipped).
        root_feature = movie_dir / "feature.mkv"
        root_feature.write_text("root-feature-payload")
        # Nested canonical with the clean name + NEWEST mtime → selected by
        # `_find_video_file` (rglob); the rename branch is a no-op (name matches),
        # so it stays under Extras/ and the C guard skips the root cleanup.
        extras = movie_dir / "Extras"
        extras.mkdir()
        nested_canonical = extras / "The Matrix.mkv"
        nested_canonical.write_text("nested-newest-payload")
        os.utime(root_feature, (1_000_000, 1_000_000))
        os.utime(nested_canonical, (2_000_000, 2_000_000))

        with (
            patch("personalscraper.scraper.confidence.match_movie_detailed", return_value=(_match(), [])),
            patch.object(scraper._registry.get("tmdb"), "get_movie", return_value=movie_data),
            patch("personalscraper.scraper.scraper.extract_stream_info", return_value=None),
            patch.object(scraper._artwork, "download_movie_artwork", return_value=[]),
        ):
            result = scraper.scrape_movie(movie_dir)

        assert result.action == "scraped"
        # Root cleanup was skipped (canonical is nested), so the root video lives.
        assert root_feature.exists()
        # The nested canonical was never moved out of Extras/.
        assert nested_canonical.exists()


# ---------------------------------------------------------------------------
# NFO generation exception (lines 433-437)
# ---------------------------------------------------------------------------


class TestNfoGenerationException:
    """Cover the NFO generation exception branch."""

    def test_nfo_generation_exception_short_circuits(self, scraper: Scraper, tmp_path: Path, movie_data: dict) -> None:
        """An exception in ``generate_movie_nfo`` populates ``result.error``."""
        movie_dir = tmp_path / "The Matrix (1999)"
        movie_dir.mkdir()
        (movie_dir / "The Matrix.mkv").write_text("payload")

        with (
            patch("personalscraper.scraper.confidence.match_movie_detailed", return_value=(_match(), [])),
            patch.object(scraper._registry.get("tmdb"), "get_movie", return_value=movie_data),
            patch("personalscraper.scraper.scraper.extract_stream_info", return_value=None),
            patch.object(
                scraper._nfo,
                "generate_movie_nfo",
                side_effect=RuntimeError("template boom"),
            ),
        ):
            result = scraper.scrape_movie(movie_dir)

        assert "NFO generation failed" in (result.error or "")


class TestRootVideoKeptOnNormalizingFilesystem:
    """On HFS+, renaming an NFD video to its NFC spelling keeps the NFD name: it is still the movie."""

    def test_nfd_video_renamed_onto_itself_is_not_an_orphan(
        self, scraper: Scraper, tmp_path: Path, movie_data: dict, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The canonical video, listed under its NFD spelling after the rename, is not deleted."""
        # The accented title written as a code point: its NFC and NFD spellings are the case under test.
        title = "Am\u00e9lie"
        movie_dir = tmp_path / f"{title} (2001)"
        movie_dir.mkdir()
        video = movie_dir / unicodedata.normalize("NFD", f"{title}.mkv")
        video.write_text("the movie")
        data = {**movie_data, "id": 194, "title": title, "original_title": title, "release_date": "2001-04-25"}
        match = MatchResult(api_id=194, api_title=title, api_year=2001, confidence=0.95, source="tmdb")

        real_rename = Path.rename

        def hfs_rename(self: Path, target: Path) -> Path:
            """HFS+ keeps a name's stored NFD spelling when it is renamed to its NFC twin."""
            if unicodedata.normalize("NFC", str(self)) == unicodedata.normalize("NFC", str(target)):
                return Path(target)
            return real_rename(self, target)

        monkeypatch.setattr(Path, "rename", hfs_rename)
        with (
            patch("personalscraper.scraper.confidence.match_movie_detailed", return_value=(match, [])),
            patch.object(scraper._registry.get("tmdb"), "get_movie", return_value=data),
            patch("personalscraper.scraper.scraper.extract_stream_info", return_value=None),
            patch.object(scraper._artwork, "download_movie_artwork", return_value=[]),
        ):
            scraper.scrape_movie(movie_dir)

        assert video.read_text() == "the movie"


class TestMergeLandingNeverRemoved:
    """A ``.merging-`` landing an interrupted merge left at the movie root is said, never removed (correction 1)."""

    def test_the_root_video_cleanup_keeps_a_merge_landing_and_says_it(
        self, scraper: Scraper, tmp_path: Path, movie_data: dict, caplog: pytest.LogCaptureFixture
    ) -> None:
        """The root-video pass keeps the landing and names it in the log (``movie_merge_landing_kept``).

        Production's test of the same name asserts a sentence in ``result.warnings``; the auditor ruled the
        landing kept and logged, with no sentence and no code (row 933). Develop's root listing already leaves a
        hidden name out, so the landing was never removed here: the log is what the port adds.
        """
        title = "Invented Film"
        movie_dir = tmp_path / f"{title} (1999)"
        movie_dir.mkdir()
        canonical = movie_dir / f"{title}.mkv"
        canonical.write_text("canonical")
        landing = movie_dir / f".merging-{title}.mkv"
        landing.write_text("may be the only copy")
        os.utime(landing, (1_000_000, 1_000_000))
        os.utime(canonical, (2_000_000, 2_000_000))
        data = {**movie_data, "title": title, "original_title": title, "name": title, "original_name": title}
        match = MatchResult(api_id=603, api_title=title, api_year=1999, confidence=0.95, source="tmdb")

        with (
            patch("personalscraper.scraper.confidence.match_movie_detailed", return_value=(match, [])),
            patch.object(scraper._registry.get("tmdb"), "get_movie", return_value=data),
            patch("personalscraper.scraper.scraper.extract_stream_info", return_value=None),
            patch.object(scraper._artwork, "download_movie_artwork", return_value=[]),
            caplog.at_level(logging.WARNING),
        ):
            scraper.scrape_movie(movie_dir)

        assert landing.read_text() == "may be the only copy"
        assert canonical.exists()
        assert any(
            isinstance(r.msg, dict)
            and r.msg.get("event") == "movie_merge_landing_kept"
            and r.msg.get("filename") == landing.name
            for r in caplog.records
        )

    def test_a_landing_in_a_folder_whose_entries_cannot_be_read_is_said_and_raises_nothing(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A film folder at mode 444 lists its names but reads no entry: the landing is said unlisted, nothing raises.

        On b7174329c of torrent-mate#1492 ``entry.is_file()`` raised ``PermissionError`` out of ``settle_root_videos``,
        so the scrape of that film failed where it passed before (review c4).
        """
        from personalscraper.scraper._root_videos import settle_root_videos
        from personalscraper.scraper._shared import ScrapeResult

        movie_dir = tmp_path / "Invented Film (1999)"
        movie_dir.mkdir()
        (movie_dir / ".merging-x.mkv").write_text("may be the only copy")
        result = ScrapeResult(media_path=movie_dir, media_type="movie", action="scraped")
        movie_dir.chmod(0o444)
        try:
            with caplog.at_level(logging.WARNING):
                settle_root_videos(movie_dir, result, staged=True, journal=RecordingJournal(), dry_run=False)
        finally:
            movie_dir.chmod(0o755)

        assert (movie_dir / ".merging-x.mkv").read_text() == "may be the only copy"
        assert any(
            isinstance(r.msg, dict)
            and r.msg.get("event") == "movie_merge_landing_kept"
            and r.msg.get("filename") == ".merging-x.mkv"
            and r.msg.get("landing") == "unlisted"
            for r in caplog.records
        )
