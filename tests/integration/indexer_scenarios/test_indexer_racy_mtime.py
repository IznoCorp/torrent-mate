"""Future and pre-epoch mtimes are clamped (DESIGN §15.5 + §17.1).

A file whose ``mtime_ns`` is in the future is clamped to ``now_ns`` and the
``indexer.fs.invalid_mtime`` structured-log event is emitted.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path

import pytest

from personalscraper.indexer.drift import clamp_mtime_ns

# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_future_mtime_clamped_and_logged(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """A file with mtime in the future is clamped and ``indexer.fs.invalid_mtime`` logged.

    We call ``clamp_mtime_ns`` directly with a future value and verify:
    1. The returned value equals ``now_ns``.
    2. A WARNING structlog event with key ``indexer.fs.invalid_mtime`` is emitted.
    """
    now_ns = time.time_ns()
    future_mtime = now_ns + 10 * 60 * 1_000_000_000  # 10 minutes in the future

    with caplog.at_level(logging.WARNING):
        clamped = clamp_mtime_ns(future_mtime, now_ns)

    assert clamped == now_ns, f"Future mtime must be clamped to now_ns; got {clamped}"

    # structlog by default writes to the stdlib logger — check the log records.
    # The event key appears in the structlog output; check the logger name or message.
    event_logged = any("invalid_mtime" in (r.message or "") or "invalid_mtime" in str(r.args) for r in caplog.records)
    # Also accept if it was captured via the structlog logger directly.
    if not event_logged:
        # structlog may format differently; check the raw record list.
        event_logged = any("invalid_mtime" in str(r.__dict__) for r in caplog.records)

    assert event_logged, (
        f"Expected 'indexer.fs.invalid_mtime' warning to be logged for future mtime; "
        f"captured records: {[r.__dict__ for r in caplog.records]}"
    )


def test_pre_epoch_mtime_clamped(tmp_path: Path) -> None:
    """A file with mtime before 1970 is clamped to 0 (Unix epoch).

    Exercises the lower-bound branch of ``clamp_mtime_ns``.
    """
    now_ns = time.time_ns()
    pre_epoch_mtime = -(100 * 365 * 24 * 3600 * 1_000_000_000)  # 100 years before epoch

    clamped = clamp_mtime_ns(pre_epoch_mtime, now_ns)

    assert clamped == 0, f"Pre-epoch mtime must be clamped to 0; got {clamped}"
