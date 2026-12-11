"""The verify step counts what it blocked apart from the other skips.

A blocked medium is a ``skip_count`` like any other, so a reader of the step could not tell how
many media wait for manual attention. ``counts["blocked"]`` says it.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

from personalscraper.core.event_bus import EventBus
from personalscraper.models import StepReport
from personalscraper.verify.run import run_verify
from personalscraper.verify.verifier import VerifyResult


def _run_verify_over(tmp_path: Path, *statuses: str) -> StepReport:
    """Run the verify step over fake movie results of the given statuses.

    Args:
        tmp_path: Directory standing for the staging tree.
        *statuses: One verify status per fake medium (``valid``, ``fixed``, ``blocked``).

    Returns:
        The step report of the run.
    """
    results = [
        VerifyResult(media_path=tmp_path / f"film-{index}", media_type="movie", status=status)
        for index, status in enumerate(statuses)
    ]
    config = MagicMock()
    config.paths.staging_dir = tmp_path
    with (
        patch("personalscraper.verify.run.Verifier") as verifier,
        patch("personalscraper.verify.run._has_items_to_verify", return_value=True),
        patch("personalscraper.verify.run.find_by_file_type"),
        patch("personalscraper.verify.run.folder_name", return_value="movies"),
    ):
        (tmp_path / "movies").mkdir()
        verifier.return_value.verify_all_movies.return_value = results
        verifier.return_value.verify_all_tvshows.return_value = []
        verifier.get_dispatchable.return_value = []
        report, _ = run_verify(MagicMock(), config, dry_run=True, event_bus=EventBus())
    return report


def test_blocked_media_are_counted_and_stay_skips(tmp_path: Path) -> None:
    """Two blocked and one fixed give ``counts == {"blocked": 2}``; ``skip_count`` is still 2."""
    report = _run_verify_over(tmp_path, "blocked", "fixed", "blocked")

    assert report.counts == {"blocked": 2}
    assert report.skip_count == 2
    assert report.success_count == 1


def test_a_run_that_blocks_nothing_counts_nothing(tmp_path: Path) -> None:
    """With no blocked medium the report carries no ``blocked`` key at all."""
    report = _run_verify_over(tmp_path, "valid", "fixed")

    assert report.counts == {}
