"""The index maintenance a filing asks for, played on the test's own stores."""

from __future__ import annotations

import pytest

from personalscraper.app.handover import carry
from tests.unit.app.handover.world import index_videos


@pytest.fixture(autouse=True)
def maintenance(monkeypatch: pytest.MonkeyPatch) -> None:
    """The real maintenance scans with the configuration the environment names, which a test has not."""
    monkeypatch.setattr(carry, "maybe_run_post_dispatch_maintenance", index_videos)
