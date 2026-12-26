"""A failed grab hands its row back only while the row is still the claim's (row 986)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.acquire.domain import WantedItem
from personalscraper.acquire.orchestrator import GrabOrchestrator, GrabOutcome
from personalscraper.acquire.service import AcquisitionService
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core.identity import MediaRef
from tests._follows import seeded

_NOW = 1_700_003_600


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """Yield a store on a temp acquire.db and close it afterwards."""
    opened = seeded(build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db")))
    try:
        yield opened
    finally:
        opened.close()


@pytest.fixture(autouse=True)
def _pin_service_clock() -> Iterator[None]:
    """Pin the service clock so the row stays due."""
    with patch("personalscraper.acquire.service.time.time", return_value=_NOW):
        yield


def _available(store: ConcreteAcquireStore) -> int:
    """A row the search pass found takeable."""
    rowid = store.wanted.add(
        WantedItem(
            media_ref=MediaRef(tvdb_id=990099),
            kind="movie",
            status="pending",
            enqueued_at=1_700_000_000,
            followed_id=1,
        )
    )
    store.wanted.claim_for_search(rowid, _NOW)
    store.wanted.record_search_outcome(rowid, "available", 5)
    store.wanted.set_status(rowid, "available")
    return rowid


@pytest.mark.parametrize(
    "outcome",
    [
        GrabOutcome(disposition="not_found", reason="no_candidates", found=0),
        GrabOutcome(disposition="retryable", reason="add_failed", found=0),
        GrabOutcome(disposition="terminal", reason="tracker_auth", found=0),
    ],
    ids=["not-found", "retryable", "terminal"],
)
def test_a_failed_grab_never_reopens_a_row_closed_meanwhile(store: ConcreteAcquireStore, outcome: GrabOutcome) -> None:
    """A row another writer closed during the grab's I/O keeps that writer's status.

    The grab pass put the row back to ``pending`` or ``available`` with an unguarded write: a row a
    season want absorbed, or a person abandoned, while the trackers were read came back to the queue.
    """
    rowid = _available(store)

    def _grab(item: WantedItem, profile: object, **_kwargs: object) -> GrabOutcome:
        store.wanted.set_status(rowid, "abandoned")  # another writer, during the grab's own I/O
        return outcome

    orchestrator = MagicMock(spec=GrabOrchestrator)
    orchestrator.grab.side_effect = _grab
    config = MagicMock()
    config.acquire = AcquireConfig()
    service = AcquisitionService(store=store, orchestrator=orchestrator, event_bus=MagicMock(), config=config)

    service.run()

    row = store.wanted.get(rowid)
    assert row is not None
    assert row.status == "abandoned"


def test_a_failed_grab_still_hands_back_its_own_row(store: ConcreteAcquireStore) -> None:
    """The row nobody touched goes back to the queue as before."""
    rowid = _available(store)
    orchestrator = MagicMock(spec=GrabOrchestrator)
    orchestrator.grab.return_value = GrabOutcome(disposition="retryable", reason="add_failed", found=0)
    config = MagicMock()
    config.acquire = AcquireConfig()

    AcquisitionService(store=store, orchestrator=orchestrator, event_bus=MagicMock(), config=config).run()

    row = store.wanted.get(rowid)
    assert row is not None
    assert row.status == "available"


def test_a_release_with_no_hash_at_all_is_remembered_by_its_tracker_and_id(store: ConcreteAcquireStore) -> None:
    """[reading of torrent-mate#1527] ``hash_underivable`` leaves a memory: the next pass skips that release."""
    from personalscraper.acquire.desired import QualityProfile
    from personalscraper.acquire.domain import unhashable_token
    from personalscraper.acquire.orchestrator import rank_candidates
    from personalscraper.api.tracker._base import TrackerResult
    from personalscraper.api.tracker._ranking import RankingConfig
    from personalscraper.core.units import ByteSize

    def _release(tracker_id: str) -> TrackerResult:
        return TrackerResult(
            provider="digitalcore",
            tracker_id=tracker_id,
            title=f"Invented.Film.2020.FRENCH.1080p.WEB.H264-{tracker_id}",
            size=ByteSize(10_000_000_000),
            seeders=50,
            leechers=0,
            resolution="1080p",
            info_hash=None,
            download_url="https://tracker.test/torrent/1",
        )

    rowid = _available(store)
    orchestrator = MagicMock(spec=GrabOrchestrator)
    orchestrator.grab.return_value = GrabOutcome(
        disposition="retryable", reason="hash_underivable", chosen=_release("T77"), found=None
    )
    config = MagicMock()
    config.acquire = AcquireConfig()

    AcquisitionService(store=store, orchestrator=orchestrator, event_bus=MagicMock(), config=config).run()

    tried = frozenset(store.wanted.list_tried_hashes(rowid))
    assert tried == {unhashable_token("digitalcore", "T77")}
    _kept, ranked = rank_candidates(
        [_release("T77"), _release("T78")],
        QualityProfile(),
        MediaRef(tvdb_id=990099),
        RankingConfig(min_seeders=0),
        exclude_hashes=tried,
    )
    assert [result.tracker_id for result, _score in ranked] == ["T78"]
