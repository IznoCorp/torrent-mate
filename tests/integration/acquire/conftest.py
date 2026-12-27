"""Shared fixtures of the acquisition integration tests."""

from __future__ import annotations

import time
from collections.abc import Iterator
from datetime import UTC, datetime

import pytest


@pytest.fixture
def far_from_midnight() -> Iterator[None]:
    """Run the test at local noon: the cross-seed quota is counted by LOCAL calendar day.

    A test that counts searches while the day changes finds the counter back at zero, which is the right
    behaviour and a red run. Only the zone moves, by whole hours: every clock stays the real one. Asked by the
    modules that count on the real day; a module with a day of its own keeps its zone.

    Yields:
        Nothing.
    """
    ahead = 12 - datetime.now(UTC).hour
    with pytest.MonkeyPatch.context() as patch:
        # POSIX writes the offset the other way round: « NOON-2 » is two hours ahead of UTC.
        patch.setenv("TZ", f"NOON{-ahead:+d}")
        time.tzset()
        yield
    time.tzset()
