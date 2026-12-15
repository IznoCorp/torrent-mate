"""A paused follow is neither searched nor grabbed (operator, 2026-12-12).

Only the operator stops a request, by pausing or removing its follow. Removing
deletes the open rows; pausing only flips ``followed_series.active``, so the
passes themselves must skip the rows of an inactive follow — otherwise a paused
request is searched and grabbed forever, now that no cutoff ends it. A wanted
row with no follow keeps running, and reactivating the follow resumes its rows.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from personalscraper.acquire.domain import FollowedSeries, WantedItem
from personalscraper.acquire.orchestrator import GrabOutcome, SearchVerdict
from personalscraper.acquire.service import AcquisitionService
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core.identity import MediaRef
from tests._follows import follow_of


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """Yield a store on a temp acquire.db and close it afterwards."""
    s = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield s
    finally:
        s.close()


def _service(store: ConcreteAcquireStore) -> tuple[AcquisitionService, MagicMock]:
    """Build a service over a real store and a scripted orchestrator."""
    config = MagicMock()
    config.acquire = AcquireConfig()
    orchestrator = MagicMock()
    orchestrator.search.return_value = SearchVerdict(disposition="not_found", outcome="no_candidates", found=0)
    orchestrator.grab.return_value = GrabOutcome(disposition="success", info_hash="h1")
    service = AcquisitionService(store=store, orchestrator=orchestrator, event_bus=MagicMock(), config=config)
    return service, orchestrator


def _paused_follow_with_rows(store: ConcreteAcquireStore) -> tuple[int, int, int]:
    """A paused movie follow holding one pending and one available row."""
    fid = store.follow.add(
        FollowedSeries(media_ref=MediaRef(tmdb_id=1), title="Paused", added_at=int(time.time()), kind="movie")
    )
    store.follow.set_active(fid, False)
    now = int(time.time())
    pending = store.wanted.add(
        WantedItem(media_ref=MediaRef(tmdb_id=1), kind="movie", status="pending", enqueued_at=now, followed_id=fid)
    )
    available = store.wanted.add(
        WantedItem(
            media_ref=MediaRef(tmdb_id=1),
            kind="movie",
            status="available",
            enqueued_at=now,
            followed_id=fid,
            last_search_outcome="available",
            last_search_found=1,
        )
    )
    return fid, pending, available


def test_paused_follow_is_neither_searched_nor_grabbed(store: ConcreteAcquireStore) -> None:
    """Neither pass touches the rows of an inactive follow; they keep their status."""
    _fid, pending, available = _paused_follow_with_rows(store)
    service, orchestrator = _service(store)

    service.run_search()
    service.run()

    assert orchestrator.search.call_count == 0
    assert orchestrator.grab.call_count == 0
    pending_row = store.wanted.get(pending)
    available_row = store.wanted.get(available)
    assert pending_row is not None and pending_row.status == "pending"
    assert pending_row.attempts == 0
    assert available_row is not None and available_row.status == "available"


def test_reactivated_follow_is_searched_and_grabbed_again(store: ConcreteAcquireStore) -> None:
    """Pausing is not dropping: once the follow is active again both rows run."""
    fid, _pending, available = _paused_follow_with_rows(store)
    service, orchestrator = _service(store)
    store.follow.set_active(fid, True)

    service.run_search()
    service.run()

    assert orchestrator.search.call_count == 1
    assert orchestrator.grab.call_count == 1
    available_row = store.wanted.get(available)
    assert available_row is not None and available_row.status == "grabbed"


def test_row_without_follow_keeps_running(store: ConcreteAcquireStore) -> None:
    """A wanted row bound to no follow is still searched (today's behaviour)."""
    store.wanted.add(
        WantedItem(
            media_ref=MediaRef(tmdb_id=2),
            kind="movie",
            status="pending",
            enqueued_at=int(time.time()),
            followed_id=follow_of(store, MediaRef(tmdb_id=2), "movie"),
        )
    )
    service, orchestrator = _service(store)

    service.run_search()

    assert orchestrator.search.call_count == 1
