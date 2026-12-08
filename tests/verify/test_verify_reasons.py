"""Every text the verify step writes comes with its code, one test per code."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

from personalscraper.core.event_bus import EventBus
from personalscraper.models import StepReport
from personalscraper.naming_patterns import PATTERNS
from personalscraper.reports.reasons import StepReason, StepReasonCode
from personalscraper.verify.checks.base import CheckResult, Severity
from personalscraper.verify.run import _record_verify_terminal
from personalscraper.verify.verifier import Verifier, VerifyResult


def _report(result: VerifyResult) -> StepReport:
    """Record one verify result into a fresh report.

    Args:
        result: The medium's result.

    Returns:
        The step's report.
    """
    report = StepReport(name="verify")
    _record_verify_terminal(report, EventBus(), result)
    return report


def test_a_valid_medium_names_its_category() -> None:
    """A valid folder."""
    result = VerifyResult(media_path=Path("Film"), media_type="movie", status="valid", category="movies")

    assert _report(result).reasons == [StepReason(StepReasonCode.VERIFY_VALID, {"name": "Film", "category": "movies"})]


def test_a_fixed_medium_names_the_checks_fixed(test_config: object, tmp_path: Path) -> None:
    """The names are the checks whose fix did something, not their descriptions."""
    movie = tmp_path / "Film (2025)"
    movie.mkdir()
    (movie / "empty").mkdir()
    verifier = Verifier(MagicMock(), PATTERNS, test_config, only=frozenset({"no_empty_dirs"}))  # type: ignore[arg-type]

    result = verifier.verify_movie(movie)

    assert result.status == "fixed"
    assert _report(result).reasons == [
        StepReason(StepReasonCode.VERIFY_FIXED, {"name": movie.name, "category": "", "checks": ["no_empty_dirs"]})
    ]


def test_a_fixed_show_names_the_checks_fixed(test_config: object, tmp_path: Path) -> None:
    """The TV path records them too."""
    show = tmp_path / "Show (2025)"
    show.mkdir()
    (show / "empty").mkdir()
    verifier = Verifier(MagicMock(), PATTERNS, test_config, only=frozenset({"no_empty_dirs"}))  # type: ignore[arg-type]

    result = verifier.verify_tvshow(show)

    assert result.fixed_checks == ["no_empty_dirs"]


def test_a_blocked_medium_names_the_failed_checks_once(test_config: object, tmp_path: Path) -> None:
    """Two errors of one check name it once."""
    verifier = Verifier(MagicMock(), PATTERNS, test_config)  # type: ignore[arg-type]
    failed = [CheckResult(name, False, Severity.ERROR, f"{name} failed") for name in ("video", "video", "nfo")]
    result = VerifyResult(media_path=tmp_path, media_type="movie")
    verifier._classify(result, failed, tmp_path, "movie", verifier._new_ctx(tmp_path, "movie"))

    report = _report(result)

    assert report.reasons == [
        StepReason(StepReasonCode.VERIFY_BLOCKED, {"name": tmp_path.name, "checks": ["video", "nfo"]})
    ]
    assert report.warnings == [f"{tmp_path.name}: video failed; video failed; nfo failed"]
