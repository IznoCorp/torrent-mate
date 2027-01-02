"""A request whose stored criteria cannot be read: left in the queue, said once an hour, repaired by an ask."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import pytest
from structlog.testing import capture_logs

from personalscraper.acquire.desired import HeldCopy, source_criteria_from_json
from personalscraper.acquire.domain import WantedItem
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.acquire.stored_criteria import repair, unreadable
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core.identity import MediaRef
from tests._follows import follow_of, seeded
from tests.acquire.test_service import _service, _success_orch

_NOW = 1_700_003_600

#: The ways a stored text no longer decodes: no JSON, no object, a value of no known word.
_DAMAGED = ["{not json", "[1, 2]", '{"preferred_resolution": "no such size"}', '{"required_audio": 4}']


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """Yield a store on a temp acquire.db and close it afterwards."""
    s = seeded(build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db")))
    try:
        yield s
    finally:
        s.close()


def _damaged_row(store: ConcreteAcquireStore, blob: str, *, status: str = "available") -> int:
    ref = MediaRef(tvdb_id=1)
    return store.wanted.add(
        WantedItem(
            media_ref=ref,
            kind="movie",
            status=status,
            enqueued_at=1_700_000_000,
            criteria_json=blob,
            followed_id=follow_of(store, ref, "movie"),
        )
    )


def _passes(store: ConcreteAcquireStore, at: int) -> list[str]:
    """Run a grab pass at an instant and return what it logged of damaged rows."""
    with patch("personalscraper.acquire.service.time.time", return_value=at), capture_logs() as logs:
        _service(store, _success_orch(info_hash="ok")).run(limit=10)
    return [one["event"] for one in logs if one["event"] == "acquire.service.item_bad_criteria_json"]


@pytest.mark.parametrize("blob", _DAMAGED)
def test_a_damaged_row_stays_in_the_queue(store: ConcreteAcquireStore, blob: str) -> None:
    """A pass leaves the row waiting, whatever the damage."""
    row = _damaged_row(store, blob)

    assert _passes(store, _NOW)

    item = store.wanted.get(row)
    assert item is not None and item.status == "pending"
    assert unreadable(item, store.follow.get(item.followed_id))


def test_the_log_says_a_row_once_an_hour(store: ConcreteAcquireStore) -> None:
    """A pass in ten minutes says nothing; the next hour says it again."""
    row = _damaged_row(store, _DAMAGED[0])

    assert len(_passes(store, _NOW)) == 1
    store.wanted.set_status_from(row, "available", expected="pending")
    assert _passes(store, _NOW + 600) == []
    store.wanted.set_status_from(row, "available", expected="pending")
    assert len(_passes(store, _NOW + 3600)) == 1


def test_a_damaged_profile_holds_the_request_too(store: ConcreteAcquireStore) -> None:
    """A follow's damaged profile stops its requests as their own criteria do."""
    row = _damaged_row(store, "{}")
    item = store.wanted.get(row)
    assert item is not None
    follow = store.follow.get(item.followed_id)
    assert follow is not None

    assert unreadable(item, replace(follow, quality_profile_json="{broken"))
    assert not unreadable(item, follow)


@pytest.mark.parametrize("blob", _DAMAGED)
def test_repair_writes_criteria_that_read(store: ConcreteAcquireStore, blob: str) -> None:
    """Once repaired, a pass searches the row again."""
    row = _damaged_row(store, blob, status="pending")
    item = store.wanted.get(row)
    assert item is not None

    repair(store, item.followed_id)

    item = store.wanted.get(row)
    assert item is not None and not unreadable(item, store.follow.get(item.followed_id))
    assert _passes(store, _NOW) == []


def test_repair_keeps_the_copy_a_replacement_must_beat(store: ConcreteAcquireStore) -> None:
    """The copy in place is still the floor of a replacement."""
    blob = '{"preferred_resolution": "no such size", "held_copy": {"resolution": "1080p"}}'
    row = _damaged_row(store, blob, status="pending")
    item = store.wanted.get(row)
    assert item is not None

    repair(store, item.followed_id)

    item = store.wanted.get(row)
    assert item is not None
    assert source_criteria_from_json(item.criteria_json).held_copy == HeldCopy(resolution="1080p")
