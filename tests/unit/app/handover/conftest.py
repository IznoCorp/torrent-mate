"""The disks a filing meets, and the index maintenance it asks for, as the tests play them."""

from __future__ import annotations

import pytest

from personalscraper.app.handover import carry
from tests.unit.app.handover.world import index_videos


@pytest.fixture(autouse=True)
def maintenance(monkeypatch: pytest.MonkeyPatch) -> None:
    """The real maintenance scans with the configuration the environment names, which a test has not."""
    monkeypatch.setattr(carry, "maybe_run_post_dispatch_maintenance", index_videos)


@pytest.fixture(autouse=True)
def linking_disks(monkeypatch: pytest.MonkeyPatch) -> None:
    """The operator's disks, on any machine: a CI runner's is not one a folder is linked on."""
    monkeypatch.setattr(carry, "filesystem_type", lambda _path: "apfs")
