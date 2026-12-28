"""Media directory checker for pre-dispatch validation.

Verifies that movie and TV show directories meet quality standards
before being dispatched to storage disks. Checks cover file presence,
naming conventions, NFO validity, artwork, streamdetails, and
genre categorization.

Each check produces a CheckResult with severity (ERROR blocks dispatch,
WARNING is informational) and a fixable flag indicating whether the
issue can be auto-corrected by ``apply_fixes`` (the check's ``fix()`` method).
"""

from pathlib import Path

from personalscraper.conf.models.config import Config
from personalscraper.logger import get_logger
from personalscraper.naming_patterns import NamingPatterns
from personalscraper.verify.checks import registry
from personalscraper.verify.checks.base import CheckContext, CheckResult, CheckStage

log = get_logger("verify.checker")


class MediaChecker:
    """Verify media directories meet quality standards.

    Checks naming, NFO validity, artwork presence, streamdetails,
    and genre categorization against NamingPatterns and Config
    (for classifier-backed category resolution).

    Attributes:
        patterns: MediaElch naming patterns reference.
        config: Config used to resolve category IDs from NFO metadata.
    """

    def __init__(self, patterns: NamingPatterns, config: Config):
        """Initialize the checker.

        Args:
            patterns: Naming patterns for file verification.
            config: Config providing category IDs and classifier rules.
        """
        self.patterns = patterns
        self.config = config

    def check_movie(self, movie_dir: Path, only: frozenset[str] | None = None) -> list[CheckResult]:
        """Run all quality checks on a movie directory.

        Checks: video_present, not_sample, dir_naming, nfo_present,
        nfo_valid, nfo_ids, poster_present, artwork_landscape,
        streamdetails, no_empty_dirs, category, no_duplicate_videos.

        Args:
            movie_dir: Path to the movie directory.
            only: Optional allow-set of check names to restrict the run to.
                ``None`` (default) runs every DISPATCH-stage movie check —
                byte-identical to the pre-filter behavior.

        Returns:
            List of CheckResult for each criterion.
        """
        ctx = CheckContext(
            media_dir=movie_dir,
            media_type="movie",
            stage=CheckStage.DISPATCH,
            config=self.config,
            patterns=self.patterns,
        )
        return [r for check in registry.checks_for_filtered(CheckStage.DISPATCH, "movie", only) for r in check.run(ctx)]

    def check_tvshow(self, show_dir: Path, only: frozenset[str] | None = None) -> list[CheckResult]:
        """Run all quality checks on a TV show directory.

        Checks: video_present, dir_naming, nfo_present, nfo_valid,
        nfo_ids, poster_present, artwork_landscape, season_structure,
        season_posters, episode_renamed, episode_nfo, no_empty_dirs,
        category.

        Args:
            show_dir: Path to the TV show directory.
            only: Optional allow-set of check names to restrict the run to.
                ``None`` (default) runs every DISPATCH-stage tvshow check —
                byte-identical to the pre-filter behavior.

        Returns:
            List of CheckResult for each criterion.
        """
        ctx = CheckContext(
            media_dir=show_dir,
            media_type="tvshow",
            stage=CheckStage.DISPATCH,
            config=self.config,
            patterns=self.patterns,
        )
        return [
            r for check in registry.checks_for_filtered(CheckStage.DISPATCH, "tvshow", only) for r in check.run(ctx)
        ]

    # --- provider-ids per-episode uniqueid checks (phase 9) -----------

    # --- NTFS safety helpers ---

    # --- NFO parsing helpers ---
