"""The last lists read: kept thirty days, bounded in number and size."""

from __future__ import annotations

from pathlib import Path

import pytest

from personalscraper.acquire import _explore_store
from personalscraper.acquire.store import build_acquire_store
from personalscraper.conf.models.acquire import AcquireConfig

_DAY = 86_400


def test_a_list_is_read_back_for_thirty_days(tmp_path: Path) -> None:
    """With its date; past the thirtieth day it is gone."""
    store = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    store.explore.put("person:1", "{}", now=100)
    assert store.explore.get("person:1", now=100 + 30 * _DAY - 1) == ("{}", 100)
    assert store.explore.get("person:1", now=100 + 30 * _DAY) is None
    store.close()


def test_the_lists_kept_are_bounded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Too large a list is not kept; beyond the count the oldest leave."""
    monkeypatch.setattr(_explore_store, "KEPT_MAX", 2)
    monkeypatch.setattr(_explore_store, "KEPT_BYTES_MAX", 10)
    store = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    store.explore.put("large", "x" * 11, now=1)
    for number in (1, 2, 3):
        store.explore.put(str(number), "{}", now=number)
    assert [store.explore.get(key, now=4) is not None for key in ("large", "1", "2", "3")] == [False, False, True, True]
    store.close()
