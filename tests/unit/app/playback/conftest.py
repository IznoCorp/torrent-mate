"""A fresh ``app.db`` and a Plex server of the test's own."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.app.store.store import AppStore
from tests._doubles.plex_server import FakePlex, fake_plex


@pytest.fixture
def store(tmp_path: Path) -> Iterator[AppStore]:
    """The environment's ``app.db``."""
    (tmp_path / "data").mkdir()
    one = AppStore(tmp_path / "data" / "app.db")
    yield one
    one.close()


@pytest.fixture
def plex() -> Iterator[FakePlex]:
    """A Plex server of the test's own."""
    with fake_plex() as fake:
        yield fake
