"""reswitch Phase 4 — the reswitch_stalled actor.

A dead-stalled grabbed row must switch releases; a healthy one must be left
alone; and a vanished torrent is the reconciliation's business, not ours. The
pass is fail-soft: an unreachable client or a failed delete never crashes it and
never strands a row whose hash was not recorded.
"""

from __future__ import annotations

import dataclasses
import functools
import itertools
import logging
import sqlite3
from collections.abc import Callable, Iterator
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from personalscraper.acquire._reswitch import (
    DEFAULT_DEAD_AFTER_S,
    MAX_PASS_GAP_S,
    ReswitchSummary,
)
from personalscraper.acquire._reswitch import reswitch_stalled as _reswitch_stalled
from personalscraper.acquire._stall import DEAD_SWARM_MIN_AGE_S
from personalscraper.acquire.domain import SeedObligation, WantedItem, grab_failure_of
from personalscraper.acquire.events import GrabReswitched, SeedObligationReleased, TorrentRemoved
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api.torrent._base import TorrentErrorCode, TorrentItem
from personalscraper.api.torrent.qbittorrent import _torrent_item
from personalscraper.app.schedulers.jobs import cadence
from personalscraper.commands.acquisition_surroundings import _ReswitchJournal
from personalscraper.conf.environment import Environment
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.api_config import TorrentScope
from personalscraper.conf.models.schedules import JobId, SchedulesConfig
from personalscraper.core.app_store import ensure_app_schema
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.core.tags import SEED_PURE
from personalscraper.scheduler import next_fire
from tests._follows import follow_of
from tests.acquire._scoped_qbit import SANDBOX_CATEGORY, SANDBOX_SCOPE, raw_torrent, sandbox_client

_NOW = 2_000_000_000.0


#: Free space the readings answer by default: far more than any test torrent still has to receive.
_ROOMY = 10**15

#: These tests judge the stall rules, not what a tracker is owed (``test_reswitch_seed_hold.py``): nothing is owed.
reswitch_stalled = functools.partial(_reswitch_stalled, seed_hold=lambda _item: None)


@pytest.fixture(autouse=True)
def _positive_readings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Read every download root as a mounted volume with room to spare, unless a test says otherwise (row 717)."""
    monkeypatch.setattr("personalscraper.acquire._reswitch.is_mounted", lambda _path: True, raising=False)
    monkeypatch.setattr("personalscraper.acquire._reswitch._free_bytes", lambda _path: _ROOMY, raising=False)


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """Yield a store on a temp acquire.db and close it afterwards.

    A pass read the client connected twelve hours before ``_NOW`` (row 717, R1): every pass a test runs from
    then to ``_NOW`` is covered, and a gap pass (which switches nothing) is one a test seeds itself.
    """
    s = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    s.stall_watch.record_read_pass(int(_NOW - 12 * 3_600))
    try:
        yield s
    finally:
        s.close()


def _grab_row(store: ConcreteAcquireStore, info_hash: str, tvdb_id: int = 42) -> int:
    """Insert + grab a wanted row with *info_hash*; return its id."""
    rowid = store.wanted.add(
        WantedItem(
            media_ref=MediaRef(tvdb_id=tvdb_id),
            kind="episode",
            status="pending",
            enqueued_at=1_900_000_000,
            followed_id=follow_of(store, MediaRef(tvdb_id=tvdb_id), "episode"),
        )
    )
    assert store.wanted.claim_for_search(rowid, 1_900_000_100) is True
    store.wanted.mark_grabbed(rowid, info_hash)
    return rowid


def _torrent(
    info_hash: str,
    *,
    state: str = "stalledDL",
    progress: float = 0.0,
    swarm_seeds: int | None = 0,
    error_code: TorrentErrorCode | None = None,
    added_on_ts: float = _NOW - 900,
) -> TorrentItem:
    """A TorrentItem as the client would report it."""
    return TorrentItem(
        hash=info_hash,
        name="Show.S03E09.mkv",
        size_bytes=1,
        progress=progress,
        state=state,
        swarm_seeds=swarm_seeds,
        error_code=error_code,
        added_on=datetime.fromtimestamp(added_on_ts),
        save_path="/",  # a folder that exists, read mounted by the autouse readings (row 717)
        download_path="/",  # the folder it writes to while incomplete, stated by the client (row 717 round 2)
    )


class _FakeClient:
    """Minimal torrent client: canned get_by_hashes + a delete recorder."""

    def __init__(
        self,
        items: list[TorrentItem],
        *,
        delete_raises: bool = False,
        connection: str | BaseException = "connected",
        transfer: int | None | BaseException = 1,
    ) -> None:
        self._items = items
        self.deleted: list[str] = []
        self._delete_raises = delete_raises
        self._connection = connection
        self._transfer = transfer

    def connection_status(self) -> str:
        if isinstance(self._connection, BaseException):
            raise self._connection
        return self._connection

    def transfer_rate(self) -> int | None:
        if isinstance(self._transfer, BaseException):
            raise self._transfer
        return self._transfer

    def get_by_hashes(self, hashes: set[str]) -> list[TorrentItem]:
        return [t for t in self._items if t.hash.lower() in hashes]

    def get_all_hashes(self) -> set[str]:
        return {t.hash.lower() for t in self._items}

    def delete(self, hash: str, *, delete_files: bool = False) -> None:
        if self._delete_raises:
            raise RuntimeError("qbit hiccup")
        self.deleted.append(hash)


def _owe(store: ConcreteAcquireStore, info_hash: str) -> None:
    """Record an unmet obligation for *info_hash*: what the torrent owes is KNOWN, so its files may leave (O-3 B)."""
    store.seed.add(
        SeedObligation(
            info_hash=info_hash,
            source_tracker="c411",
            min_seed_time_s=259_200,
            min_ratio=1.0,
            added_at=int(_NOW - 900),
        )
    )


def _bus_capturing() -> tuple[EventBus, list[GrabReswitched]]:
    """An EventBus plus the list it appends every GrabReswitched to."""
    bus = EventBus()
    seen: list[GrabReswitched] = []
    bus.subscribe(GrabReswitched, seen.append)
    return bus, seen


def test_dead_swarm_reswitches_records_deletes_and_emits(store: ConcreteAcquireStore) -> None:
    """A dead-swarm grab ⇒ requeue + hash remembered + torrent deleted + event."""
    rowid = _grab_row(store, "deadbeef")
    client = _FakeClient([_torrent("deadbeef", swarm_seeds=0)])
    bus, seen = _bus_capturing()

    summary = reswitch_stalled(store, client, _NOW, event_bus=bus, scope=None)

    assert summary == ReswitchSummary(checked=1, reswitched=1)
    row = store.wanted.get(rowid)
    assert row is not None and row.status == "pending" and row.grabbed_hash is None
    assert row.tried_hashes == ("deadbeef",)
    assert grab_failure_of(store.wanted.grab_failure(rowid)) == "switched"  # its card says it
    assert client.deleted == ["deadbeef"]
    assert len(seen) == 1 and seen[0].old_hash == "deadbeef" and seen[0].reason == "dead_swarm"


def test_a_dead_download_marked_kept_for_seeding_is_not_replaced(store: ConcreteAcquireStore) -> None:
    """Row 855: the mark the triage obeys is obeyed here too — nothing deleted, the row still grabbed."""
    rowid = _grab_row(store, "deadbeef")
    marked = dataclasses.replace(_torrent("deadbeef", swarm_seeds=0), tags=[SEED_PURE])
    client = _FakeClient([marked])
    bus, seen = _bus_capturing()

    summary = reswitch_stalled(store, client, _NOW, event_bus=bus, scope=None)

    assert summary.reswitched == 0
    assert client.deleted == []
    assert store.wanted.get(rowid).status == "grabbed"  # type: ignore[union-attr]
    assert seen == []


def test_a_ratio_torrent_is_never_replaced(store: ConcreteAcquireStore) -> None:
    """RWK keeps releases few people seed: one with no source left stays, its files with it."""
    _grab_row(store, "deadbeef")
    kept = dataclasses.replace(_torrent("deadbeef", swarm_seeds=0), tags=["rwk-prod"])
    client = _FakeClient([kept])

    summary = reswitch_stalled(store, client, _NOW, event_bus=_bus_capturing()[0], scope=None)

    assert summary.reswitched == 0
    assert client.deleted == []


def test_torrent_added_seconds_ago_is_not_reswitched(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """A torrent seconds old, before its first announce, is never deleted (regression).

    qBittorrent reports ``num_complete`` 0 and an empty ``tracker`` until the
    first announce answers. The grab pass ran right after another grab read that
    0 as a dead swarm and deleted The Holy Boy with its files (2026-12-12). The
    torrent goes through the real qBittorrent mapping, as in production.
    """
    rowid = _grab_row(store, "93a19729")
    fresh = SimpleNamespace(
        hash="93a19729",
        name="The.Holy.Boy.2026.mkv",
        total_size=1,
        progress=0.0,
        state="metaDL",
        ratio=0.0,
        content_path="",
        category="movies",
        tags="",
        added_on=int(_NOW) - 5,
        save_path=str(tmp_path),  # an existing download root ([d95a32] point 2 withholds on an absent one)
        download_path=str(tmp_path),  # the incomplete folder the client states (row 717 round 2)
        completion_on=0,
        tracker="",
        num_complete=0,
        eta=8640000,
        dlspeed=0,
    )
    client = _FakeClient([_torrent_item(fresh)])  # type: ignore[arg-type]
    bus, seen = _bus_capturing()

    summary = reswitch_stalled(store, client, _NOW, event_bus=bus, scope=None)

    assert summary == ReswitchSummary(checked=1, reswitched=0)
    row = store.wanted.get(rowid)
    assert row is not None and row.status == "grabbed"
    assert client.deleted == []
    assert seen == []


def test_fresh_torrent_whose_tracker_answers_zero_is_not_reswitched(store: ConcreteAcquireStore) -> None:
    """A tracker answering ``complete=0`` for a torrent seconds old is not a dead swarm (row 452).

    The first announce HAS answered (a fresh upload whose uploader has not
    announced yet), so ``tracker`` is set and the count is a real 0. Switching
    on it deleted the torrent and its files before the swarm existed; the 0
    counts only from the grace on (:data:`DEAD_SWARM_MIN_AGE_S`).
    """
    rowid = _grab_row(store, "fresh0001")
    client = _FakeClient([_torrent("fresh0001", swarm_seeds=0, added_on_ts=_NOW - 60)])
    bus, seen = _bus_capturing()

    summary = reswitch_stalled(store, client, _NOW, event_bus=bus, scope=None)

    assert summary == ReswitchSummary(checked=1, reswitched=0)
    row = store.wanted.get(rowid)
    assert row is not None and row.status == "grabbed"
    assert client.deleted == []
    assert seen == []


def test_zero_seeds_torrent_is_reswitched_once_past_the_grace(store: ConcreteAcquireStore) -> None:
    """The same torrent, still at 0 after the grace, is switched with reason dead_swarm."""
    _grab_row(store, "fresh0001")
    client = _FakeClient([_torrent("fresh0001", swarm_seeds=0, added_on_ts=_NOW - DEAD_SWARM_MIN_AGE_S)])
    bus, seen = _bus_capturing()

    summary = reswitch_stalled(store, client, _NOW, event_bus=bus, scope=None)

    assert summary == ReswitchSummary(checked=1, reswitched=1)
    assert [e.reason for e in seen] == ["dead_swarm"]


def test_healthy_download_is_left_untouched(store: ConcreteAcquireStore) -> None:
    """A progressing torrent is never switched (no requeue, no delete, no event)."""
    rowid = _grab_row(store, "cafef00d")
    client = _FakeClient([_torrent("cafef00d", state="downloading", progress=0.3)])
    bus, seen = _bus_capturing()

    summary = reswitch_stalled(store, client, _NOW, event_bus=bus, scope=None)

    assert summary == ReswitchSummary(checked=1, reswitched=0)
    row = store.wanted.get(rowid)
    assert row is not None and row.status == "grabbed"
    assert client.deleted == []
    assert seen == []


def test_vanished_torrent_is_left_to_reconciliation(store: ConcreteAcquireStore) -> None:
    """A grabbed hash the client no longer reports is NOT a stall — skip it."""
    _grab_row(store, "deadbeef")
    client = _FakeClient([])  # client knows nothing about the hash
    bus, seen = _bus_capturing()

    summary = reswitch_stalled(store, client, _NOW, event_bus=bus, scope=None)

    assert summary == ReswitchSummary(checked=0, reswitched=0)
    assert seen == []


def test_client_unavailable_is_a_fail_soft_no_op(store: ConcreteAcquireStore) -> None:
    """get_by_hashes raising ⇒ no crash, nothing changes."""
    rowid = _grab_row(store, "deadbeef")

    class _Boom:
        def get_by_hashes(self, hashes: set[str]) -> list[TorrentItem]:
            raise RuntimeError("unreachable")

        def delete(self, hash: str, *, delete_files: bool = False) -> None:
            raise AssertionError("must not be reached")

    bus, seen = _bus_capturing()
    summary = reswitch_stalled(store, _Boom(), _NOW, event_bus=bus, scope=None)

    assert summary == ReswitchSummary(checked=0, reswitched=0, withheld="client_unavailable")
    assert store.wanted.get(rowid).status == "grabbed"  # type: ignore[union-attr]
    assert seen == []


def test_delete_failure_still_requeues_and_emits(store: ConcreteAcquireStore) -> None:
    """A delete that raises must not undo the requeue (recorded first) nor the event."""
    rowid = _grab_row(store, "deadbeef")
    client = _FakeClient([_torrent("deadbeef", swarm_seeds=0)], delete_raises=True)
    bus, seen = _bus_capturing()

    summary = reswitch_stalled(store, client, _NOW, event_bus=bus, scope=None)

    assert summary == ReswitchSummary(checked=1, reswitched=1)
    row = store.wanted.get(rowid)
    assert row is not None and row.status == "pending"
    assert row.tried_hashes == ("deadbeef",)
    assert len(seen) == 1


def test_broken_torrent_reason_is_broken(store: ConcreteAcquireStore) -> None:
    """An errored torrent switches with reason 'broken'."""
    _grab_row(store, "deadbeef")
    # Audits A2 and [d95a32] 1: a broken torrent switches once an earlier reading, longer than the deadline
    # ago, saw it broken.
    store.stall_watch.mark("deadbeef", int(_NOW - 3 * 3_600), 0.0)
    broken = _torrent(
        "deadbeef", state="error", error_code=TorrentErrorCode.CLIENT_ERROR, swarm_seeds=5, added_on_ts=_NOW - 6 * 3_600
    )
    client = _FakeClient([broken])
    bus, seen = _bus_capturing()

    reswitch_stalled(store, client, _NOW, event_bus=bus, scope=None)

    assert len(seen) == 1 and seen[0].reason == "broken"


# --- scoped client: a stored hash whose torrent sits in another category is never acted on ---

_SCOPE = TorrentScope(category="tm-dev", download_root=Path("/srv/tm-dev"))


def _filed(item: TorrentItem, category: str | None) -> TorrentItem:
    """Return *item* filed under *category* in the shared client."""
    item.category = category
    return item


def test_scoped_reswitch_never_deletes_a_torrent_of_another_category(store: ConcreteAcquireStore) -> None:
    """A stored hash held in another instance's category is not deleted, requeued nor reported."""
    rowid = _grab_row(store, "deadbeef")
    client = _FakeClient([_filed(_torrent("deadbeef", swarm_seeds=0), "prod")])
    bus, seen = _bus_capturing()

    summary = reswitch_stalled(store, client, _NOW, event_bus=bus, scope=_SCOPE)

    assert client.deleted == []
    assert summary == ReswitchSummary(checked=0, reswitched=0)
    row = store.wanted.get(rowid)
    assert row is not None and row.status == "grabbed" and row.grabbed_hash == "deadbeef"
    assert seen == []


def test_scoped_reswitch_still_switches_an_in_scope_torrent(store: ConcreteAcquireStore) -> None:
    """A stored hash in the scope's own category is switched as without a scope."""
    _grab_row(store, "deadbeef")
    client = _FakeClient([_filed(_torrent("deadbeef", swarm_seeds=0), "tm-dev")])
    bus, seen = _bus_capturing()

    summary = reswitch_stalled(store, client, _NOW, event_bus=bus, scope=_SCOPE)

    assert summary == ReswitchSummary(checked=1, reswitched=1)
    assert client.deleted == ["deadbeef"]


def test_unscoped_reswitch_ignores_the_category(store: ConcreteAcquireStore) -> None:
    """Without a scope the category of the torrent plays no part."""
    _grab_row(store, "deadbeef")
    client = _FakeClient([_filed(_torrent("deadbeef", swarm_seeds=0), "prod")])
    bus, _ = _bus_capturing()

    summary = reswitch_stalled(store, client, _NOW, event_bus=bus, scope=None)

    assert summary == ReswitchSummary(checked=1, reswitched=1)
    assert client.deleted == ["deadbeef"]


# --- audit A2: a switch needs a stall that LASTED with no progress, not an age since the grab ---------------------

_HOUR = 3_600.0


class _Journal:
    """Records each destruction journaled (its intent, then its closing row), and the client's deletes, in one trace."""

    def __init__(self, trace: list[str], *, answers: bool = True, intent_raises: bool = False) -> None:
        self._trace = trace
        self._answers = answers
        self._intent_raises = intent_raises
        self.paths: list[Path] = []
        self.closings: list[str] = []

    def reachable(self) -> bool:
        return self._answers

    def intent(self, path: Path) -> None:
        if self._intent_raises:
            raise OSError("the intent row could not be written")
        self.paths.append(path)
        self._trace.append(f"journal:{path}")

    def close(self, path: Path, *, unknown: bool) -> None:
        self.closings.append("unknown" if unknown else "done")
        self._trace.append(f"close:{self.closings[-1]}")


class _TracingClient(_FakeClient):
    """A fake client whose deletes join the journal's trace."""

    def __init__(self, items: list[TorrentItem], trace: list[str]) -> None:
        super().__init__(items)
        self._trace = trace

    def delete(self, hash: str, *, delete_files: bool = False) -> None:
        super().delete(hash, delete_files=delete_files)
        self._trace.append(f"delete:{hash}")


def _stalled(info_hash: str, *, progress: float, added_on_ts: float) -> TorrentItem:
    """A stalled download with a live swarm (never the dead-swarm early switch)."""
    item = _torrent(info_hash, progress=progress, swarm_seeds=5, added_on_ts=added_on_ts)
    item.content_path = Path("/downloads") / f"{info_hash}.mkv"
    return item


def test_a_torrent_read_stalled_once_hours_after_its_grab_is_not_switched(store: ConcreteAcquireStore) -> None:
    """(a) Added 3 h ago, downloading until this reading, read stalled ONCE: kept, its files kept."""
    rowid = _grab_row(store, "pack0001")
    client = _FakeClient([_stalled("pack0001", progress=0.8, added_on_ts=_NOW - 3 * _HOUR)])
    bus, seen = _bus_capturing()

    summary = reswitch_stalled(store, client, _NOW, event_bus=bus, scope=None, journal=_Journal([]))

    assert summary == ReswitchSummary(checked=1, reswitched=0)
    assert store.wanted.get(rowid).status == "grabbed"  # type: ignore[union-attr]
    assert client.deleted == []
    assert seen == []


def test_a_torrent_that_progressed_between_two_stalled_readings_is_not_switched(store: ConcreteAcquireStore) -> None:
    """(b) Stalled at two readings 3 h apart, progress gained between them: kept."""
    rowid = _grab_row(store, "pack0002")
    added = _NOW - 6 * _HOUR
    bus, seen = _bus_capturing()

    first = _FakeClient([_stalled("pack0002", progress=0.1, added_on_ts=added)])
    reswitch_stalled(store, first, _NOW - 3 * _HOUR, event_bus=bus, scope=None, journal=_Journal([]))
    second = _FakeClient([_stalled("pack0002", progress=0.95, added_on_ts=added)])
    summary = reswitch_stalled(store, second, _NOW, event_bus=bus, scope=None, journal=_Journal([]))

    assert summary == ReswitchSummary(checked=1, reswitched=0)
    assert store.wanted.get(rowid).status == "grabbed"  # type: ignore[union-attr]
    assert first.deleted == [] and second.deleted == []
    assert seen == []


def test_a_stall_that_lasted_past_the_deadline_with_no_progress_is_switched_journaled_first(
    store: ConcreteAcquireStore,
) -> None:
    """(c) Stalled at two readings more than the deadline apart, no progress: switched, journaled BEFORE the delete."""
    rowid = _grab_row(store, "pack0003")
    _owe(store, "pack0003")
    added = _NOW - 6 * _HOUR
    bus, seen = _bus_capturing()
    trace: list[str] = []

    first = _TracingClient([_stalled("pack0003", progress=0.4, added_on_ts=added)], trace)
    assert reswitch_stalled(store, first, _NOW - 3 * _HOUR, event_bus=bus, scope=None, journal=_Journal(trace)) == (
        ReswitchSummary(checked=1, reswitched=0)
    )
    second = _TracingClient([_stalled("pack0003", progress=0.4, added_on_ts=added)], trace)
    journal = _Journal(trace)
    summary = reswitch_stalled(store, second, _NOW, event_bus=bus, scope=None, journal=journal)

    assert summary == ReswitchSummary(checked=1, reswitched=1)
    assert store.wanted.get(rowid).status == "pending"  # type: ignore[union-attr]
    assert trace == ["journal:/downloads/pack0003.mkv", "delete:pack0003", "close:done"]
    assert [e.reason for e in seen] == ["deadline"]
    # The mark stays through its own pass (production's shape, row 932); the following pass prunes it.
    assert store.stall_watch.get("pack0003") is not None
    reswitch_stalled(store, second, _NOW + 60, event_bus=bus, scope=None, journal=_Journal(trace))
    assert store.stall_watch.get("pack0003") is None


def test_a_torrent_read_broken_once_is_not_switched(store: ConcreteAcquireStore) -> None:
    """(d) One reading of an I/O state (error / missingFiles) on a partial download: kept, its files kept."""
    rowid = _grab_row(store, "pack0004")
    item = _torrent("pack0004", state="missingFiles", progress=0.6, error_code=TorrentErrorCode.MISSING_FILES)
    client = _FakeClient([item])
    bus, seen = _bus_capturing()

    summary = reswitch_stalled(store, client, _NOW, event_bus=bus, scope=None, journal=_Journal([]))

    assert summary == ReswitchSummary(checked=1, reswitched=0)
    assert store.wanted.get(rowid).status == "grabbed"  # type: ignore[union-attr]
    assert client.deleted == []
    assert seen == []


def test_a_mark_older_than_the_torrent_is_void(store: ConcreteAcquireStore) -> None:
    """(e) A mark a previous torrent of the same hash left, older than this one's add time, counts for nothing."""
    rowid = _grab_row(store, "pack0005")
    store.stall_watch.mark("pack0005", int(_NOW - 10 * _HOUR), 0.4)
    client = _FakeClient([_stalled("pack0005", progress=0.4, added_on_ts=_NOW - 3 * _HOUR)])
    bus, seen = _bus_capturing()

    summary = reswitch_stalled(store, client, _NOW, event_bus=bus, scope=None, journal=_Journal([]))

    assert summary == ReswitchSummary(checked=1, reswitched=0)
    assert store.wanted.get(rowid).status == "grabbed"  # type: ignore[union-attr]
    assert client.deleted == []
    mark = store.stall_watch.get("pack0005")
    assert mark is not None and mark.stalled_since == int(_NOW)


# --- audit A3: the switch's file deletion is journaled and releases the obligation at the gesture ------------------


def test_a_switch_journals_the_destruction_and_releases_the_obligation_at_the_gesture(
    store: ConcreteAcquireStore,
) -> None:
    """A dead-swarm switch deletes files: one journal line, the obligation released « removedHere », announced."""
    _grab_row(store, "deadbeef")
    store.seed.add(
        SeedObligation(
            info_hash="deadbeef",
            source_tracker="c411",
            min_seed_time_s=259_200,
            min_ratio=1.0,
            added_at=int(_NOW - 900),
            dispatched_path=None,
        )
    )
    item = _torrent("deadbeef", swarm_seeds=0)
    item.content_path = Path("/downloads/deadbeef")
    client = _FakeClient([item])
    bus, _ = _bus_capturing()
    released: list[SeedObligationReleased] = []
    bus.subscribe(SeedObligationReleased, released.append)
    journal = _Journal([])

    reswitch_stalled(store, client, _NOW, event_bus=bus, scope=None, journal=journal)

    assert client.deleted == ["deadbeef"]
    assert journal.paths == [Path("/downloads/deadbeef")]
    assert store.seed.find_active_by_hash("deadbeef") is None
    [record] = [r for r in store.seed.list_records() if r.obligation.info_hash == "deadbeef"]
    assert record.released_by == "removedHere"
    assert [(e.info_hash, e.released_by) for e in released] == [("deadbeef", "removedHere")]


# --- correction round 1 (auditor [d95a32] points 1, 2, 3, 9, 10; review finding 3) --------------------------------

#: An add time long before every reading of these tests, so no mark is void for being older than its torrent.
_OLD = _NOW - 6 * _HOUR


class _ListingClient(_FakeClient):
    """A fake client that lists every torrent it holds and removes files on a delete with files."""

    def __init__(
        self,
        items: list[TorrentItem],
        *,
        lookup_raises: bool = False,
        connection: str | BaseException = "connected",
        transfer: int | None | BaseException = 1,
    ) -> None:
        super().__init__(items, connection=connection, transfer=transfer)
        self.deleted_with_files: list[tuple[str, bool]] = []
        self._lookup_raises = lookup_raises

    def get_by_hashes(self, hashes: set[str]) -> list[TorrentItem]:
        if self._lookup_raises:
            raise RuntimeError("client down")
        return super().get_by_hashes({h.lower() for h in hashes})

    def delete(self, hash: str, *, delete_files: bool = False) -> None:
        super().delete(hash, delete_files=delete_files)
        self.deleted_with_files.append((hash, delete_files))
        if delete_files:
            for item in self._items:
                if item.hash == hash and item.content_path is not None and item.content_path.exists():
                    item.content_path.unlink()


def _downloading(info_hash: str) -> TorrentItem:
    """A healthy download in progress (keeps a pass from reading every incomplete grab as broken)."""
    return _torrent(info_hash, state="downloading", progress=0.3, swarm_seeds=5)


def test_a_stall_mark_then_one_broken_reading_switches_nothing(store: ConcreteAcquireStore) -> None:
    """Auditor 1: a stalled reading marked 5 min ago, then ONE broken reading: nothing switched, files kept."""
    rowid = _grab_row(store, "pack0100")
    _grab_row(store, "live0100", tvdb_id=43)
    store.stall_watch.mark("pack0100", int(_NOW - 300), 0.6)
    broken = _torrent("pack0100", state="missingFiles", progress=0.6, error_code=TorrentErrorCode.MISSING_FILES)
    client = _FakeClient([broken, _downloading("live0100")])
    bus, seen = _bus_capturing()

    summary = reswitch_stalled(store, client, _NOW, event_bus=bus, scope=None, journal=_Journal([]))

    assert summary.reswitched == 0
    assert client.deleted == []
    assert store.wanted.get(rowid).status == "grabbed"  # type: ignore[union-attr]
    assert seen == []


def test_a_broken_torrent_switches_at_a_second_broken_reading_past_the_deadline(store: ConcreteAcquireStore) -> None:
    """Two passes 3 h apart, broken with no progress, another grab healthy: the first marks, the second switches."""
    _grab_row(store, "pack0101")
    _grab_row(store, "live0101", tvdb_id=43)
    broken = _torrent(
        "pack0101", state="missingFiles", progress=0.6, error_code=TorrentErrorCode.MISSING_FILES, added_on_ts=_OLD
    )
    bus, seen = _bus_capturing()

    first = _FakeClient([broken, _downloading("live0101")])
    assert (
        reswitch_stalled(store, first, _NOW - 3 * _HOUR, event_bus=bus, scope=None, journal=_Journal([])).reswitched
        == 0
    )
    second = _FakeClient([broken, _downloading("live0101")])
    summary = reswitch_stalled(store, second, _NOW, event_bus=bus, scope=None, journal=_Journal([]))

    assert summary.reswitched == 1
    assert second.deleted == ["pack0101"]
    assert [e.reason for e in seen] == ["broken"]


def test_every_incomplete_grab_read_broken_switches_nothing_and_burns_no_hash(store: ConcreteAcquireStore) -> None:
    """Auditor 2 (row 658): all N incomplete grabs broken at two readings 3 h apart: 0 switched, 0 hash tried."""
    hashes = ["root0001", "root0002", "root0003"]
    rows = [_grab_row(store, h, tvdb_id=50 + i) for i, h in enumerate(hashes)]
    items = [
        _torrent(h, state="missingFiles", progress=0.5, error_code=TorrentErrorCode.MISSING_FILES, added_on_ts=_OLD)
        for h in hashes
    ]
    bus, seen = _bus_capturing()

    reswitch_stalled(store, _FakeClient(items), _NOW - 3 * _HOUR, event_bus=bus, scope=None, journal=_Journal([]))
    client = _FakeClient(items)
    summary = reswitch_stalled(store, client, _NOW, event_bus=bus, scope=None, journal=_Journal([]))

    assert summary.reswitched == 0
    assert client.deleted == []
    assert seen == []
    assert [store.wanted.get(r).tried_hashes for r in rows] == [(), (), ()]  # type: ignore[union-attr]
    assert summary.withheld == "all_broken"
    assert all(store.stall_watch.get(h) is None for h in hashes)


def test_a_download_root_absent_switches_nothing(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """Auditor 2: the folder the incomplete grabs are saved under is gone: no mark, no switch."""
    rowid = _grab_row(store, "gone0001")
    store.stall_watch.mark("gone0001", int(_NOW - 3 * _HOUR), 0.4)
    item = _stalled("gone0001", progress=0.4, added_on_ts=_NOW - 6 * _HOUR)
    item.save_path = str(tmp_path / "unmounted")
    item.download_path = item.save_path  # written where it is saved (row 717 round 2)
    client = _FakeClient([item])
    bus, seen = _bus_capturing()

    summary = reswitch_stalled(store, client, _NOW, event_bus=bus, scope=None, journal=_Journal([]))

    assert summary.reswitched == 0
    assert client.deleted == []
    assert store.wanted.get(rowid).tried_hashes == ()  # type: ignore[union-attr]
    assert summary.withheld == "download_root_absent"


def test_a_switch_keeps_the_files_another_torrent_seeds(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """Auditor 3: dead H2 shares its content path with complete, seeding H1: H2 leaves, H1's files stay."""
    shared = tmp_path / "Show.S01E01.mkv"
    shared.write_bytes(b"\x00")
    _grab_row(store, "h2000001")
    _owe(store, "h2000001")
    h1 = _torrent("h1000001", state="uploading", progress=1.0, swarm_seeds=10)
    h1.content_path = shared
    h2 = _torrent("h2000001", swarm_seeds=0)
    h2.content_path = shared
    client = _ListingClient([h1, h2])
    journal = _Journal([])

    summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus(), scope=None, journal=journal)

    assert summary.reswitched == 1
    assert shared.exists()
    assert client.deleted_with_files == [("h2000001", False)]
    assert journal.paths == []


def test_a_switch_keeps_the_files_of_a_running_cross_seed(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """Auditor 3: the dead torrent is the origin of a running cross-seed pair: removed without its files."""
    payload = tmp_path / "Show.S01E02.mkv"
    payload.write_bytes(b"\x00")
    _grab_row(store, "orig0001")
    store.cross_seed_pairs.write_outcome("orig0001", "v3x", state="active", at=1_800_000_000, entry_hash="entr0001")
    item = _torrent("orig0001", swarm_seeds=0)
    item.content_path = payload
    client = _ListingClient([item])

    reswitch_stalled(store, client, _NOW, event_bus=EventBus(), scope=None, journal=_Journal([]))

    assert payload.exists()
    assert client.deleted_with_files == [("orig0001", False)]


def test_a_healthy_reading_clears_the_mark(store: ConcreteAcquireStore) -> None:
    """Review 3 (M13): a torrent read downloading again loses its stall mark."""
    _grab_row(store, "heal0001")
    store.stall_watch.mark("heal0001", int(_NOW - 600), 0.2)

    reswitch_stalled(
        store, _FakeClient([_downloading("heal0001")]), _NOW, event_bus=EventBus(), scope=None, journal=None
    )

    assert store.stall_watch.get("heal0001") is None


def test_a_hash_no_longer_grabbed_loses_its_mark(store: ConcreteAcquireStore) -> None:
    """Review 3 (M14): a pass prunes the mark of a hash no grabbed row carries."""
    _grab_row(store, "kept0001")
    store.stall_watch.mark("left0001", int(_NOW - 600), 0.2)

    reswitch_stalled(
        store, _FakeClient([_downloading("kept0001")]), _NOW, event_bus=EventBus(), scope=None, journal=None
    )

    assert store.stall_watch.get("left0001") is None


def test_an_unreadable_client_writes_and_deletes_no_mark(store: ConcreteAcquireStore) -> None:
    """Review 3 (M10): the client lookup raises: every mark stays as it was, a grabbed one and a stale one."""
    _grab_row(store, "mark0001")
    store.stall_watch.mark("mark0001", int(_NOW - 600), 0.2)
    store.stall_watch.mark("left0002", int(_NOW - 600), 0.2)

    reswitch_stalled(
        store, _ListingClient([], lookup_raises=True), _NOW, event_bus=EventBus(), scope=None, journal=None
    )

    assert store.stall_watch.get("mark0001") is not None
    assert store.stall_watch.get("left0002") is not None


def test_a_switch_settles_its_removal_as_the_operators_removal_does(store: ConcreteAcquireStore) -> None:
    """Auditor 10, corrected: after a delete that did not raise, the one settlement of an application removal.

    Obligation released « removedHere », the pair it was the cross-seed of stopped, its gone mark claimed
    (the reconcile does not announce it again as « goneFromClient »), ``TorrentRemoved`` emitted.
    """
    _grab_row(store, "deadbeef")
    store.seed.add(
        SeedObligation(
            info_hash="deadbeef",
            source_tracker="c411",
            min_seed_time_s=259_200,
            min_ratio=1.0,
            added_at=int(_NOW - 900),
        )
    )
    store.cross_seed_pairs.write_outcome("srce0001", "v3x", state="active", at=1_800_000_000, entry_hash="deadbeef")
    store.download_marks.upsert("deadbeef", started=True)
    bus = EventBus()
    removed: list[TorrentRemoved] = []
    bus.subscribe(TorrentRemoved, removed.append)

    reswitch_stalled(store, _FakeClient([_torrent("deadbeef", swarm_seeds=0)]), _NOW, event_bus=bus, scope=None)

    [record] = [r for r in store.seed.list_records() if r.obligation.info_hash == "deadbeef"]
    assert record.released_by == "removedHere"
    pair = store.cross_seed_pairs.get("srce0001", "v3x")
    assert pair is not None and pair.state == "stopped"
    assert store.download_marks.try_mark_gone("deadbeef") is False
    assert [(e.info_hash, e.tracker, e.by) for e in removed] == [("deadbeef", "c411", "removedHere")]


def test_a_failed_delete_settles_nothing(store: ConcreteAcquireStore) -> None:
    """Auditor 10, corrected, review 3 (M9): a delete that raised leaves the obligation active, announces nothing."""
    _grab_row(store, "deadbeef")
    store.seed.add(
        SeedObligation(
            info_hash="deadbeef",
            source_tracker="c411",
            min_seed_time_s=259_200,
            min_ratio=1.0,
            added_at=int(_NOW - 900),
        )
    )
    bus = EventBus()
    events: list[object] = []
    bus.subscribe(SeedObligationReleased, events.append)
    bus.subscribe(TorrentRemoved, events.append)
    client = _FakeClient([_torrent("deadbeef", swarm_seeds=0)], delete_raises=True)

    reswitch_stalled(store, client, _NOW, event_bus=bus, scope=None)

    assert store.seed.find_active_by_hash("deadbeef") is not None
    assert events == []


def test_a_mark_older_than_the_grab_is_void_when_the_client_gives_no_add_time(store: ConcreteAcquireStore) -> None:
    """Auditor 9: no added_on: a mark older than the row's grab time counts for nothing."""
    rowid = _grab_row(store, "trns0001")
    store.stall_watch.mark("trns0001", 1_800_000_000, 0.4)
    item = _stalled("trns0001", progress=0.4, added_on_ts=_NOW - 6 * _HOUR)
    item.added_on = None
    client = _FakeClient([item])

    summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus(), scope=None, journal=None)

    assert summary.reswitched == 0
    assert client.deleted == []
    assert store.wanted.get(rowid).status == "grabbed"  # type: ignore[union-attr]


def test_a_lone_broken_grab_is_switched_once_its_mark_passed_the_deadline(
    store: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """Auditor 2, precised: one incomplete grab read broken is no shared cause; root present, mark past the deadline."""
    rowid = _grab_row(store, "lone0001")
    store.stall_watch.mark("lone0001", int(_NOW - 3 * _HOUR), 0.5)
    item = _torrent(
        "lone0001", state="missingFiles", progress=0.5, error_code=TorrentErrorCode.MISSING_FILES, added_on_ts=_OLD
    )
    item.save_path = str(tmp_path)
    item.download_path = item.save_path  # written where it is saved (row 717 round 2)
    client = _FakeClient([item])

    summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus(), scope=None, journal=None)

    assert summary == ReswitchSummary(checked=1, reswitched=1)
    assert client.deleted == ["lone0001"]
    assert store.wanted.get(rowid).tried_hashes == ("lone0001",)  # type: ignore[union-attr]


def test_a_client_that_cannot_list_its_entries_keeps_the_files(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """Auditor 3: unsure keeps — a client listing that fails removes the dead torrent without its files."""
    payload = tmp_path / "Show.S01E03.mkv"
    payload.write_bytes(b"\x00")
    _grab_row(store, "nols0001")
    _owe(store, "nols0001")
    item = _torrent("nols0001", swarm_seeds=0)
    item.content_path = payload
    client = _ListingClient([item])

    def _refused() -> set[str]:
        raise RuntimeError("listing refused")

    client.get_all_hashes = _refused  # type: ignore[method-assign]
    journal = _Journal([])

    reswitch_stalled(store, client, _NOW, event_bus=EventBus(), scope=None, journal=journal)

    assert payload.exists()
    assert client.deleted_with_files == [("nols0001", False)]
    assert journal.paths == []


# --- bounded correction (auditor [9b3b65] point A; control review finding 1, mutant X12) ------------------------


def test_a_withheld_pass_restarts_the_stall_clock(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """Auditor A: time a pass could not judge is not stall time — a withheld pass deletes every mark.

    A mark older than the deadline; one pass withheld (save folder absent); the folder back, the lone incomplete
    grab reads broken: nothing switched, and a fresh mark dated at that reading.
    """
    rowid = _grab_row(store, "volm0001")
    store.stall_watch.mark("volm0001", int(_NOW - 24 * _HOUR), 0.5)
    folder = tmp_path / "downloads"
    item = _torrent(
        "volm0001",
        state="missingFiles",
        progress=0.5,
        error_code=TorrentErrorCode.MISSING_FILES,
        added_on_ts=_NOW - 48 * _HOUR,
    )
    item.save_path = str(folder)
    item.download_path = item.save_path  # written where it is saved (row 717 round 2)
    client = _FakeClient([item])

    withheld = reswitch_stalled(store, client, _NOW - 12 * _HOUR, event_bus=EventBus(), scope=None, journal=None)
    folder.mkdir()
    summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus(), scope=None, journal=None)

    assert withheld.withheld == "download_root_absent"
    assert summary.reswitched == 0
    assert client.deleted == []
    assert store.wanted.get(rowid).status == "grabbed"  # type: ignore[union-attr]
    mark = store.stall_watch.get("volm0001")
    assert mark is not None and mark.stalled_since == int(_NOW)


@pytest.mark.parametrize("middle", ["stalled", "broken"])
def test_an_intermediate_reading_keeps_the_first_mark(store: ConcreteAcquireStore, middle: str) -> None:
    """Review finding 1 (X12): T0 marks, T0+1 h keeps the T0 mark and switches nothing, T0+deadline+1 switches."""
    _grab_row(store, "slow0001")
    _grab_row(store, "live0002", tvdb_id=43)
    stalled = _stalled("slow0001", progress=0.4, added_on_ts=_OLD - 6 * _HOUR)
    broken = _torrent(
        "slow0001",
        state="missingFiles",
        progress=0.4,
        error_code=TorrentErrorCode.MISSING_FILES,
        added_on_ts=_OLD - 6 * _HOUR,
    )
    live = _downloading("live0002")
    t0 = _NOW - DEFAULT_DEAD_AFTER_S - 1
    bus, seen = _bus_capturing()

    first = reswitch_stalled(store, _FakeClient([stalled, live]), t0, event_bus=bus, scope=None, journal=None)
    second_client = _FakeClient([stalled if middle == "stalled" else broken, live])
    second = reswitch_stalled(store, second_client, t0 + _HOUR, event_bus=bus, scope=None, journal=None)
    mark = store.stall_watch.get("slow0001")
    third_client = _FakeClient([stalled, live])
    third = reswitch_stalled(store, third_client, _NOW, event_bus=bus, scope=None, journal=None)

    assert (first.reswitched, second.reswitched) == (0, 0)
    assert mark is not None and mark.stalled_since == int(t0)
    assert third.reswitched == 1
    assert third_client.deleted == ["slow0001"]


# --- audit 12 (row 702): the reswitch never destroys on a guess ---------------------------------------------------


def _stalled_alive(info_hash: str, *, progress: float = 0.4) -> TorrentItem:
    """A stalled download with a live swarm, saved under a folder that exists, with a content path of its own."""
    item = _stalled(info_hash, progress=progress, added_on_ts=_OLD)
    item.save_path = "/"
    item.download_path = item.save_path  # written where it is saved (row 717 round 2)
    return item


@pytest.mark.parametrize("beside_a_progressing_grab", [True, False])
def test_several_grabs_stalled_past_the_deadline_beside_a_transferring_client_all_switch(
    store: ConcreteAcquireStore, beside_a_progressing_grab: bool
) -> None:
    """Row 717 (doubt d), row 932: grabs stalled past the deadline together switch only beside one that progresses.

    A client that transfers proves nothing about the swarm of the downloads that stall: another incomplete grab
    that is NOT judged dead does. With none, every incomplete grab is judged dead and the pass switches nothing
    (``all_stalled``, production's wave-2 rule); a client transferring nothing is withheld too
    (:func:`test_a_client_that_transfers_nothing_replaces_nothing`).
    """
    hashes = ["lost0001", "lost0002", "lost0003"]
    rows = [_grab_row(store, h, tvdb_id=60 + i) for i, h in enumerate(hashes)]
    for h in hashes:
        _owe(store, h)
        store.stall_watch.mark(h, int(_NOW - 3 * _HOUR), 0.4)
    items = [_stalled_alive(h) for h in hashes]
    if beside_a_progressing_grab:
        _grab_row(store, "live0060", tvdb_id=69)
        items.append(_downloading("live0060"))
    client = _ListingClient(items)
    bus, seen = _bus_capturing()

    summary = reswitch_stalled(store, client, _NOW, event_bus=bus, scope=None, journal=_Journal([]))

    if beside_a_progressing_grab:
        assert summary == ReswitchSummary(checked=4, reswitched=3)
        assert sorted(client.deleted) == hashes and len(seen) == 3
        assert [store.wanted.get(r).tried_hashes for r in rows] == [(h,) for h in hashes]  # type: ignore[union-attr]
    else:
        assert summary == ReswitchSummary(checked=3, reswitched=0, withheld="all_stalled")
        assert client.deleted == [] and seen == []
        assert [store.wanted.get(r).tried_hashes for r in rows] == [(), (), ()]  # type: ignore[union-attr]


def test_a_stalled_grab_past_the_deadline_beside_a_downloading_one_is_still_switched(
    store: ConcreteAcquireStore,
) -> None:
    """RS-3: a connection that works moves the other download: the stalled one alone keeps today's rule."""
    _grab_row(store, "slow0003")
    _grab_row(store, "live0003", tvdb_id=43)
    _owe(store, "slow0003")
    store.stall_watch.mark("slow0003", int(_NOW - 3 * _HOUR), 0.4)
    client = _ListingClient([_stalled_alive("slow0003"), _downloading("live0003")])

    summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus(), scope=None, journal=_Journal([]))

    assert summary.reswitched == 1 and summary.withheld is None
    assert client.deleted == ["slow0003"]


def test_a_grab_that_wrote_nothing_yet_beside_a_broken_one_is_judged_on_positive_readings(
    store: ConcreteAcquireStore,
) -> None:
    """RS-4 (c), row 717 (doubt b): root mounted and roomy, client transferring: both past their deadline are dead."""
    _grab_row(store, "meta0001")
    _grab_row(store, "brok0001", tvdb_id=43)
    _owe(store, "brok0001")
    store.stall_watch.mark("meta0001", int(_NOW - 3 * _HOUR), 0.0)
    store.stall_watch.mark("brok0001", int(_NOW - 3 * _HOUR), 0.5)
    fresh = _torrent("meta0001", state="metaDL", progress=0.0, swarm_seeds=None, added_on_ts=_OLD)
    broken = _torrent(
        "brok0001", state="missingFiles", progress=0.5, error_code=TorrentErrorCode.MISSING_FILES, added_on_ts=_OLD
    )
    broken.save_path = "/"
    broken.download_path = broken.save_path  # written where it is saved (row 717 round 2)
    # A third incomplete grab that progresses: without it both dead ones would be every incomplete grab, and the
    # pass would switch nothing (row 932, ``all_stalled``).
    _grab_row(store, "live0985", tvdb_id=44)
    client = _ListingClient([fresh, broken, _downloading("live0985")])

    summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus(), scope=None, journal=_Journal([]))

    assert summary.reswitched == 2 and summary.withheld is None
    assert sorted(client.deleted) == ["brok0001", "meta0001"]


def test_the_reason_is_the_rule_that_decided_not_a_second_reading_of_the_torrent(store: ConcreteAcquireStore) -> None:
    """RS-7: a 0 %, 0-seed torrent killed by the DEADLINE is announced « deadline », not « dead_swarm »."""
    _grab_row(store, "late0001")
    store.stall_watch.mark("late0001", int(_NOW - 3 * _HOUR), 0.0)
    item = _torrent("late0001", state="stalledDL", progress=0.0, swarm_seeds=0, added_on_ts=_OLD)
    bus, seen = _bus_capturing()

    # The dead-swarm rule does not hold (the torrent is younger than its minimum age): only the deadline does.
    reswitch_stalled(store, _FakeClient([item]), _NOW, event_bus=bus, scope=None, dead_swarm_min_age_s=30 * 24 * _HOUR)

    assert [e.reason for e in seen] == ["deadline"]


def test_an_obligation_nobody_recorded_keeps_the_files(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """DA-18 / RS-1: no row says what the torrent owes (O-3 B): it leaves the client, its files stay, untraced."""
    payload = tmp_path / "Show.S01E04.mkv"
    payload.write_bytes(b"\x00")
    _grab_row(store, "norow001")
    item = _torrent("norow001", swarm_seeds=0)
    item.content_path = payload
    client = _ListingClient([item])
    journal = _Journal([])

    summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus(), scope=None, journal=journal)

    assert summary.reswitched == 1 and summary.kept == ("obligation_unknown",)
    assert client.deleted_with_files == [("norow001", False)]
    assert payload.exists() and journal.paths == []


def test_an_obligation_the_store_cannot_read_keeps_the_files(
    store: ConcreteAcquireStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """DA-18 / RS-1: the seed lookup raised: unreadable is not « nothing owed », the files stay."""
    payload = tmp_path / "Show.S01E05.mkv"
    payload.write_bytes(b"\x00")
    _grab_row(store, "bad00001")
    _owe(store, "bad00001")
    monkeypatch.setattr(store.seed, "list_active_by_hash", lambda _hash: (_ for _ in ()).throw(RuntimeError("locked")))
    item = _torrent("bad00001", swarm_seeds=0)
    item.content_path = payload
    client = _ListingClient([item])

    summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus(), scope=None, journal=_Journal([]))

    assert summary.kept == ("obligation_unknown",)
    assert client.deleted_with_files == [("bad00001", False)]


def test_an_unmet_obligation_on_an_incomplete_download_still_lets_the_files_go(store: ConcreteAcquireStore) -> None:
    """DA-18: the OWED case stays as the test of the gesture pins it: nothing was seeded, the partial files leave."""
    _grab_row(store, "owed0001")
    _owe(store, "owed0001")
    item = _torrent("owed0001", swarm_seeds=0)
    item.content_path = Path("/downloads/owed0001")
    client = _ListingClient([item])

    summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus(), scope=None, journal=_Journal([]))

    assert summary.kept == ()
    assert client.deleted_with_files == [("owed0001", True)]


def test_the_intent_precedes_the_delete_and_the_act_row_closes_it(store: ConcreteAcquireStore) -> None:
    """RS-5: intent, delete, then the act's row."""
    _grab_row(store, "act00001")
    _owe(store, "act00001")
    trace: list[str] = []
    item = _torrent("act00001", swarm_seeds=0)
    item.content_path = Path("/downloads/act00001")
    journal = _Journal(trace)

    reswitch_stalled(store, _TracingClient([item], trace), _NOW, event_bus=EventBus(), scope=None, journal=journal)

    assert trace == ["journal:/downloads/act00001", "delete:act00001", "close:done"]
    assert journal.closings == ["done"]


def test_a_delete_that_raised_closes_its_intent_unknown(store: ConcreteAcquireStore) -> None:
    """RS-5, row 717 R3: the delete raised: the intent is closed ``unknown``, its torrent and error named."""
    _grab_row(store, "fail0001")
    _owe(store, "fail0001")
    item = _torrent("fail0001", swarm_seeds=0)
    item.content_path = Path("/downloads/fail0001")
    journal = _Journal([])

    summary = reswitch_stalled(
        store, _FakeClient([item], delete_raises=True), _NOW, event_bus=EventBus(), scope=None, journal=journal
    )

    assert journal.paths == [Path("/downloads/fail0001")]
    assert journal.closings == ["unknown"]
    assert summary.delete_raised == (("Show.S03E09.mkv", "RuntimeError"),)


@pytest.mark.parametrize("case", ["no_journal", "journal_down", "no_content_path"])
def test_a_destruction_that_cannot_be_traced_keeps_the_files(
    store: ConcreteAcquireStore, tmp_path: Path, case: str
) -> None:
    """RS-6: no journal, a journal that does not answer, or no content path to name: nothing is removed untraced."""
    payload = tmp_path / "Show.S01E06.mkv"
    payload.write_bytes(b"\x00")
    _grab_row(store, "untr0001")
    _owe(store, "untr0001")
    item = _torrent("untr0001", swarm_seeds=0)
    item.content_path = None if case == "no_content_path" else payload
    client = _ListingClient([item])
    journal = None if case == "no_journal" else _Journal([], answers=case != "journal_down")

    summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus(), scope=None, journal=journal)

    assert summary.kept == (
        {"no_journal": "journal_unavailable", "journal_down": "journal_unavailable"}.get(case, case),
    )
    assert client.deleted_with_files == [("untr0001", False)]
    assert payload.exists()


def test_a_foreign_entry_on_the_same_files_keeps_them_though_the_scoped_client_does_not_list_it(
    store: ConcreteAcquireStore,
) -> None:
    """RS-2: the sandbox's client lists its own torrents alone; production's entry on the same path still holds them."""
    shared = "/downloads/Show.S01E07.mkv"
    _grab_row(store, "mine0001")
    _owe(store, "mine0001")
    client, qbit = sandbox_client(
        [
            raw_torrent("mine0001", SANDBOX_CATEGORY, content_path=shared, state="stalledDL", progress=0.0),
            raw_torrent("prod0001", "", content_path=shared),
        ]
    )

    summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus(), scope=SANDBOX_SCOPE, journal=_Journal([]))

    assert summary.reswitched == 1 and summary.kept == ("held_elsewhere",)
    qbit.torrents_delete.assert_called_once_with(torrent_hashes="mine0001", delete_files=False)


def test_an_unmet_obligation_beside_a_running_cross_seed_keeps_the_files(
    store: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """Audit 12 C: the unmet obligation answered OWED without reading the cross-seed that holds the same files."""
    payload = tmp_path / "Show.S01E08.mkv"
    payload.write_bytes(b"\x00")
    _grab_row(store, "both0001")
    _owe(store, "both0001")
    store.cross_seed_pairs.write_outcome("both0001", "v3x", state="active", at=1_800_000_000, entry_hash="entr0002")
    item = _torrent("both0001", swarm_seeds=0)
    item.content_path = payload
    client = _ListingClient([item])

    summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus(), scope=None, journal=_Journal([]))

    assert summary.kept == ("shared",)
    assert client.deleted_with_files == [("both0001", False)]
    assert payload.exists()


def test_an_intent_that_cannot_be_written_keeps_the_files(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """RS-5/RS-6: the journal answers its probe but the intent row raises: the torrent leaves, the files stay."""
    payload = tmp_path / "Show.S01E09.mkv"
    payload.write_bytes(b"\x00")
    _grab_row(store, "intr0001")
    _owe(store, "intr0001")
    item = _torrent("intr0001", swarm_seeds=0)
    item.content_path = payload
    client = _ListingClient([item])
    journal = _Journal([], intent_raises=True)

    summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus(), scope=None, journal=journal)

    assert summary.kept == ("journal_unavailable",)
    assert client.deleted_with_files == [("intr0001", False)]
    assert payload.exists()
    assert journal.closings == []  # nothing was traced, so there is nothing to close


def _stalled_pair(store: ConcreteAcquireStore, *hashes: str) -> list[TorrentItem]:
    """Grab and owe *hashes*, each a stalled download that read stalled 3 h ago with no progress since."""
    items = []
    for i, h in enumerate(hashes):
        _grab_row(store, h, tvdb_id=70 + i)
        _owe(store, h)
        store.stall_watch.mark(h, int(_NOW - 3 * _HOUR), 0.4)
        items.append(_stalled_alive(h))
    return items


def test_a_dead_grab_beside_one_that_only_now_reads_stalled_is_switched(store: ConcreteAcquireStore) -> None:
    """RS-3 (review): « all stalled » counts grabs stalled WITHOUT progress past the deadline, not one reading."""
    dead, fresh = _stalled_pair(store, "dead0001", "dead0002")
    store.stall_watch.clear("dead0002")  # this one reads stalledDL for the first time at this pass
    client = _ListingClient([dead, fresh])

    summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus(), scope=None, journal=_Journal([]))

    assert summary.withheld is None and summary.reswitched == 1
    assert [h for h, _ in client.deleted_with_files] == ["dead0001"]
    assert store.stall_watch.get("dead0002") is not None  # its own clock starts now


def test_two_grabs_past_the_deadline_are_both_switched_at_the_first_pass(store: ConcreteAcquireStore) -> None:
    """Row 717 (doubt d): two dead grabs beside one that progresses are not restamped pass after pass: both go at once.

    The progressing grab is what proves the swarm (row 932): without it the pass reads ``all_stalled``.
    """
    first, second = _stalled_pair(store, "pair0001", "pair0002")
    _grab_row(store, "live1209", tvdb_id=79)
    client = _ListingClient([first, second, _downloading("live1209")])

    summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus(), scope=None, journal=_Journal([]))

    assert summary.withheld is None and summary.reswitched == 2
    assert sorted(client.deleted) == ["pair0001", "pair0002"]
    # The marks stay through their own pass (production's shape, row 932); the following pass prunes them.
    reswitch_stalled(store, client, _NOW + 60, event_bus=EventBus(), scope=None, journal=_Journal([]))
    assert [store.stall_watch.get(h) for h in ("pair0001", "pair0002")] == [None, None]


@pytest.mark.parametrize(
    ("connection", "code"),
    [
        ("disconnected", "client_disconnected"),
        (" Disconnected ", "client_disconnected"),
        (RuntimeError("transfer info down"), "connection_unreadable"),
        ("somethingelse", "connection_unknown"),
        ("", "connection_unknown"),
    ],
    ids=["disconnected", "disconnected-spaced", "raising", "unknown-value", "no-value"],
)
def test_a_connection_not_read_up_switches_nothing(
    store: ConcreteAcquireStore, connection: str | BaseException, code: str
) -> None:
    """Ruling B: the deadline rule runs only on a POSITIVE reading of the client's connection."""
    (lone,) = _stalled_pair(store, "conn0001")
    client = _ListingClient([lone], connection=connection)
    bus, seen = _bus_capturing()

    summary = reswitch_stalled(store, client, _NOW, event_bus=bus, scope=None, journal=_Journal([]))

    assert summary == ReswitchSummary(checked=1, reswitched=0, withheld=code)  # type: ignore[arg-type]
    assert client.deleted == [] and seen == []
    mark = store.stall_watch.get("conn0001")
    assert mark is not None and mark.stalled_since == int(_NOW)


@pytest.mark.parametrize("connection", ["connected", "firewalled"])
def test_a_connection_read_up_lets_the_deadline_rule_run(store: ConcreteAcquireStore, connection: str) -> None:
    """Ruling B: ``connected`` and ``firewalled`` are the two readings that let a stall be judged."""
    (lone,) = _stalled_pair(store, "conn0002")
    client = _ListingClient([lone], connection=connection)

    summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus(), scope=None, journal=_Journal([]))

    assert summary.withheld is None and summary.reswitched == 1


def test_the_end_of_an_outage_switches_nothing_until_a_full_deadline_later(store: ConcreteAcquireStore) -> None:
    """Ruling D: marks kept and dated at each withheld pass; the end of an outage deletes nothing."""
    lost, moving = _stalled_pair(store, "outg0001", "outg0002")
    bus, seen = _bus_capturing()
    for hours in (0, 1, 2, 3):  # three hours of passes the client's lost connection withheld
        down = _ListingClient([lost, moving], connection="disconnected")
        out = reswitch_stalled(store, down, _NOW + hours * _HOUR, event_bus=bus, scope=None, journal=_Journal([]))
        assert out.withheld == "client_disconnected"
    back = _NOW + 3 * _HOUR + 60
    resumed = _ListingClient([lost, _downloading("outg0002")])  # one grab moves again, the other is still stalled

    first = reswitch_stalled(store, resumed, back, event_bus=bus, scope=None, journal=_Journal([]))
    just_short = reswitch_stalled(
        store, resumed, back + DEFAULT_DEAD_AFTER_S - 120, event_bus=bus, scope=None, journal=_Journal([])
    )
    full = reswitch_stalled(
        store, resumed, back + DEFAULT_DEAD_AFTER_S + 60, event_bus=bus, scope=None, journal=_Journal([])
    )

    assert first.reswitched == 0 and just_short.reswitched == 0
    assert full.reswitched == 1
    assert [h for h, _ in resumed.deleted_with_files] == ["outg0001"]
    assert [e.reason for e in seen] == ["deadline"]


def _journal_rows(app_db: Path) -> list[tuple[str, str, str, str]]:
    """Every ``destructive_op`` row of *app_db*, in the order written: (op, path, actor, detail)."""
    conn = sqlite3.connect(app_db)
    try:
        return conn.execute("SELECT op, path, actor, detail FROM destructive_op ORDER BY rowid").fetchall()
    finally:
        conn.close()


@pytest.mark.parametrize("unknown", [False, True], ids=["done", "unknown"])
def test_the_real_journal_writes_the_intent_then_the_closing_row(tmp_path: Path, unknown: bool) -> None:
    """RS-5, row 717 R3: an ``intent:`` row, then the act's row or ``unknown:``, never ``failed:``."""
    app_db = tmp_path / "app.db"
    ensure_app_schema(app_db)
    journal = _ReswitchJournal(app_db)
    path = Path("/downloads/Show.S01E10.mkv")

    assert journal.reachable() is True
    journal.intent(path)
    journal.close(path, unknown=unknown)

    rows = _journal_rows(app_db)
    assert [(op, p, actor) for op, p, actor, _ in rows] == [("delete", str(path), "reswitch")] * 2
    intent, closing = rows[0][3], rows[1][3]
    assert intent.startswith("intent: ")
    assert closing.startswith("unknown: ") is unknown
    assert not closing.startswith(("intent: ", "failed: "))
    assert intent.removeprefix("intent: ") == closing.removeprefix("unknown: " if unknown else "")


def test_a_pass_whose_real_intent_cannot_be_written_keeps_the_files(
    store: ConcreteAcquireStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RS-5/RS-6: the probe reads fine, the write is refused (a locked store): no row, and the files stay."""
    app_db = tmp_path / "app.db"
    ensure_app_schema(app_db)
    payload = tmp_path / "Show.S01E11.mkv"
    payload.write_bytes(b"\x00")
    _grab_row(store, "lock0001")
    _owe(store, "lock0001")
    item = _torrent("lock0001", swarm_seeds=0)
    item.content_path = payload
    client = _ListingClient([item])

    def _locked(db_path: Path) -> sqlite3.Connection:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr("personalscraper.indexer.destructive_journal.connect_for_write", _locked)

    summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus(), scope=None, journal=_ReswitchJournal(app_db))

    assert summary.kept == ("journal_unavailable",)
    assert client.deleted_with_files == [("lock0001", False)]
    assert payload.exists()
    assert _journal_rows(app_db) == []


def test_two_confirmed_dead_swarms_alone_switch_nothing(store: ConcreteAcquireStore) -> None:
    """Row 932: two confirmed dead swarms ALONE wait; one beside a grab that progresses is switched as today.

    One tracker answering 0 complete copies for everything is a shared cause: switching would burn every grab's
    hash, requeue, and burn the next release too (production's wave-2 rule, ``all_stalled``).
    """
    hashes = ["swrm0001", "swrm0002"]
    items = []
    for i, h in enumerate(hashes):
        _grab_row(store, h, tvdb_id=80 + i)
        _owe(store, h)
        item = _torrent(h, swarm_seeds=0, added_on_ts=_OLD)
        item.save_path = "/"
        item.download_path = item.save_path  # written where it is saved (row 717 round 2)
        item.content_path = Path("/downloads") / f"{h}.mkv"
        items.append(item)
    client = _ListingClient(items)

    summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus(), scope=None, journal=_Journal([]))

    assert summary.withheld == "all_stalled" and summary.reswitched == 0
    assert client.deleted == []


# --- row 717: a download is replaced only on POSITIVE readings (RS-4 a b, R1 to R5) -------------------------------


def _lone_broken_past_deadline(store: ConcreteAcquireStore, info_hash: str) -> tuple[int, TorrentItem]:
    """Grab and owe one download read in ``error``, its mark past the deadline with no progress."""
    rowid = _grab_row(store, info_hash)
    _owe(store, info_hash)
    store.stall_watch.mark(info_hash, int(_NOW - 3 * _HOUR), 0.5)
    item = _torrent(info_hash, state="error", progress=0.5, error_code=TorrentErrorCode.CLIENT_ERROR, added_on_ts=_OLD)
    item.size_bytes = 10_000
    item.content_path = Path("/downloads") / f"{info_hash}.mkv"
    return rowid, item


def test_a_lone_grab_in_error_on_a_full_disk_is_not_replaced(
    store: ConcreteAcquireStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RS-4 (a): the disk has less room than the torrent still has to receive: nothing replaced, no release burnt."""
    rowid, item = _lone_broken_past_deadline(store, "full0001")
    monkeypatch.setattr("personalscraper.acquire._reswitch._free_bytes", lambda _path: 4_999, raising=False)
    client = _ListingClient([item])
    bus, seen = _bus_capturing()

    summary = reswitch_stalled(store, client, _NOW, event_bus=bus, scope=None, journal=_Journal([]))

    assert summary.withheld == "disk_full" and summary.reswitched == 0
    assert client.deleted == [] and seen == []
    assert store.wanted.get(rowid).tried_hashes == ()  # type: ignore[union-attr]


def test_a_volume_unmounted_under_an_existing_folder_replaces_nothing(
    store: ConcreteAcquireStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RS-4 (b): the save folder exists but sits on no mounted volume (the system disk under /Volumes): withheld."""
    rowid, item = _lone_broken_past_deadline(store, "umnt0001")
    monkeypatch.setattr("personalscraper.acquire._reswitch.is_mounted", lambda _path: False, raising=False)
    monkeypatch.setattr("personalscraper.acquire._reswitch.names_a_volume", lambda _path: True)
    client = _ListingClient([item])

    summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus(), scope=None, journal=_Journal([]))

    assert summary.withheld == "download_root_unmounted" and summary.reswitched == 0
    assert client.deleted == []
    assert store.wanted.get(rowid).tried_hashes == ()  # type: ignore[union-attr]


def test_free_space_that_cannot_be_read_replaces_nothing(
    store: ConcreteAcquireStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A free-space reading that fails is no reading: withheld, said."""
    rowid, item = _lone_broken_past_deadline(store, "fsro0001")

    def _refused(_path: str) -> int:
        raise PermissionError("statfs refused")

    monkeypatch.setattr("personalscraper.acquire._reswitch._free_bytes", _refused, raising=False)
    client = _ListingClient([item])

    summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus(), scope=None, journal=_Journal([]))

    assert summary.withheld == "free_space_unreadable" and summary.reswitched == 0
    assert client.deleted == []
    assert store.wanted.get(rowid).tried_hashes == ()  # type: ignore[union-attr]


def test_an_incomplete_grab_with_no_save_folder_replaces_nothing(store: ConcreteAcquireStore) -> None:
    """A torrent whose save folder the client does not say cannot be read mounted nor roomy: withheld."""
    rowid, item = _lone_broken_past_deadline(store, "nosv0001")
    item.save_path = ""
    client = _ListingClient([item])

    summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus(), scope=None, journal=_Journal([]))

    assert summary.withheld == "download_root_unknown" and summary.reswitched == 0
    assert client.deleted == []
    assert store.wanted.get(rowid).tried_hashes == ()  # type: ignore[union-attr]


@pytest.mark.parametrize(
    ("transfer", "code"),
    [
        (0, "client_idle"),
        (None, "transfer_unreadable"),
        (RuntimeError("transfer info down"), "transfer_unreadable"),
        (True, "transfer_unreadable"),
        (-1, "transfer_unreadable"),
        (1.5, "transfer_unreadable"),
    ],
    ids=["idle", "not-served", "raising", "bool", "negative", "not-whole"],
)
def test_a_client_that_transfers_nothing_replaces_nothing(
    store: ConcreteAcquireStore, transfer: object, code: str
) -> None:
    """Doubt (d): a client read transferring nothing, or not read at all, gives no network to judge a stall by."""
    first, second = _stalled_pair(store, "idle0001", "idle0002")
    client = _ListingClient([first, second], transfer=transfer)  # type: ignore[arg-type]

    summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus(), scope=None, journal=_Journal([]))

    assert summary == ReswitchSummary(checked=2, reswitched=0, withheld=code)  # type: ignore[arg-type]
    assert client.deleted == []
    # The time it could not judge is no stall time: the marks are dated at this pass.
    assert [getattr(store.stall_watch.get(h), "stalled_since", None) for h in ("idle0001", "idle0002")] == [
        int(_NOW)
    ] * 2


def test_a_pass_with_nothing_incomplete_withholds_nothing(store: ConcreteAcquireStore) -> None:
    """Doubt (e): no incomplete grab, nothing to judge: no withheld line, whatever the connection reads."""
    _grab_row(store, "done0001")
    store.stall_watch.mark("done0001", int(_NOW - 3 * _HOUR), 0.9)
    done = _torrent("done0001", state="uploading", progress=1.0, swarm_seeds=5)
    client = _ListingClient([done], connection="disconnected", transfer=0)

    summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus(), scope=None, journal=_Journal([]))

    assert summary == ReswitchSummary(checked=1, reswitched=0)
    assert store.stall_watch.get("done0001") is None


def test_a_client_unreadable_for_three_hours_then_one_stalled_grab_is_not_switched(store: ConcreteAcquireStore) -> None:
    """R1: the hours the client could not be read are no stall time: the first readable pass switches nothing."""
    rowid = _grab_row(store, "unrd0001")
    _owe(store, "unrd0001")
    store.stall_watch.record_read_pass(int(_NOW - 3 * _HOUR))
    store.stall_watch.mark("unrd0001", int(_NOW - 3 * _HOUR), 0.4)
    item = _stalled_alive("unrd0001")
    for hours in (2, 1):
        down = _ListingClient([item], lookup_raises=True)
        out = reswitch_stalled(store, down, _NOW - hours * _HOUR, event_bus=EventBus(), scope=None, journal=None)
        assert out.withheld == "client_unavailable"
    client = _ListingClient([item])

    summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus(), scope=None, journal=_Journal([]))

    assert summary.reswitched == 0
    assert client.deleted == []
    assert store.wanted.get(rowid).status == "grabbed"  # type: ignore[union-attr]


def test_the_first_pass_after_a_long_gap_switches_nothing(store: ConcreteAcquireStore) -> None:
    """R1: no pass at all for longer than the bound: the mark's age is not stall time; the clock restarts."""
    rowid = _grab_row(store, "gap00001")
    _owe(store, "gap00001")
    store.stall_watch.record_read_pass(int(_NOW - 14 * _HOUR))
    # A mark the torrent's own life holds (added 6 h ago), older than the deadline, never re-read since.
    store.stall_watch.mark("gap00001", int(_NOW - 5 * _HOUR), 0.4)
    client = _ListingClient([_stalled_alive("gap00001")])

    summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus(), scope=None, journal=_Journal([]))

    assert summary.reswitched == 0
    assert client.deleted == []
    assert store.wanted.get(rowid).status == "grabbed"  # type: ignore[union-attr]
    mark = store.stall_watch.get("gap00001")
    assert mark is not None and mark.stalled_since == int(_NOW)


def test_a_pass_with_no_read_pass_recorded_counts_as_a_gap(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """R1 (ii): no record of the last pass that read the client (a fresh store): the marks' age is not stall time."""
    fresh = build_acquire_store(AcquireConfig(db_path=tmp_path / "fresh.db"))
    try:
        _grab_row(fresh, "norc0001")
        _owe(fresh, "norc0001")
        fresh.stall_watch.mark("norc0001", int(_NOW - 3 * _HOUR), 0.4)
        client = _ListingClient([_stalled_alive("norc0001")])

        summary = reswitch_stalled(fresh, client, _NOW, event_bus=EventBus(), scope=None, journal=_Journal([]))

        assert summary.reswitched == 0 and client.deleted == []
        assert fresh.stall_watch.read_pass() == int(_NOW)
    finally:
        fresh.close()


@pytest.mark.parametrize("environment", list(Environment))
def test_the_gap_bound_exceeds_the_grab_schedules_largest_interval(environment: Environment) -> None:
    """R1 (i): the bound is the grab pass's cadence plus an hour; it falls when the schedule's interval reaches it."""
    cron = cadence(JobId.GRAB, environment, SchedulesConfig()).cron
    fires = [next_fire(cron, datetime(2026, 12, 1))]
    for _ in range(60):
        fires.append(next_fire(cron, fires[-1]))
    largest = max((later - earlier).total_seconds() for earlier, later in itertools.pairwise(fires))

    assert largest < MAX_PASS_GAP_S
    assert MAX_PASS_GAP_S - largest <= _HOUR  # never a free literal far above the cadence


@pytest.mark.parametrize("listed", [set(), {"othr0001"}], ids=["empty", "another-torrent-only"])
def test_a_whole_listing_without_the_torrent_keeps_the_files(
    store: ConcreteAcquireStore, tmp_path: Path, listed: set[str]
) -> None:
    """R2: the whole listing does not hold the torrent the pass just read: it is a failed listing, the files stay."""
    payload = tmp_path / "Show.S01E12.mkv"
    payload.write_bytes(b"\x00")
    _grab_row(store, "part0001")
    _owe(store, "part0001")
    item = _torrent("part0001", swarm_seeds=0)
    item.content_path = payload
    other = _torrent("othr0001", state="uploading", progress=1.0, swarm_seeds=5)
    other.content_path = tmp_path / "Other.Show.S02E01.mkv"
    client = _ListingClient([item, other])
    client.get_all_hashes = lambda: set(listed)  # type: ignore[method-assign]
    journal = _Journal([])

    summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus(), scope=None, journal=journal)

    assert summary.kept == ("listing_failed",)
    assert client.deleted_with_files == [("part0001", False)]
    assert payload.exists() and journal.paths == []


def test_a_footprint_reading_that_raises_requeues_and_burns_nothing(
    store: ConcreteAcquireStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R4: the reading of who else holds the files raised: the row stays grabbed, the hash unburnt, the torrent kept."""
    rowid = _grab_row(store, "rais0001")
    _owe(store, "rais0001")
    item = _torrent("rais0001", swarm_seeds=0)
    item.content_path = Path("/downloads/rais0001.mkv")
    client = _ListingClient([item])

    def _raises(*_args: object, **_kwargs: object) -> bool:
        raise OSError("file listing refused")

    monkeypatch.setattr("personalscraper.acquire.file_footprint.FileFootprints.held_elsewhere", _raises)

    # The pass stops on the raise and says what it did (row 932): nothing.
    summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus(), scope=None, journal=_Journal([]))

    assert summary.reswitched == 0
    row = store.wanted.get(rowid)
    assert row is not None and row.status == "grabbed" and row.tried_hashes == ()
    assert client.deleted == []


def test_an_owed_obligation_whose_sharing_cannot_be_read_keeps_the_files(
    store: ConcreteAcquireStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R5: unmet obligation, but whether a cross-seed shares the files could not be read: the files stay."""
    payload = tmp_path / "Show.S01E13.mkv"
    payload.write_bytes(b"\x00")
    _grab_row(store, "owun0001")
    _owe(store, "owun0001")
    monkeypatch.setattr(
        store.cross_seed_pairs, "of_source", lambda _hash: (_ for _ in ()).throw(RuntimeError("locked"))
    )
    item = _torrent("owun0001", swarm_seeds=0)
    item.content_path = payload
    client = _ListingClient([item])

    summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus(), scope=None, journal=_Journal([]))

    assert summary.kept == ("obligation_unknown",)
    assert client.deleted_with_files == [("owun0001", False)]
    assert payload.exists()


@pytest.mark.parametrize("last_read_pass", [None, int(_NOW - 14 * _HOUR)], ids=["no-record", "gap"])
def test_the_first_pass_after_a_gap_switches_not_even_a_dead_swarm(tmp_path: Path, last_read_pass: int | None) -> None:
    """R1, round 1 finding 1: a gap pass restamps and switches NOTHING, a single-reading dead swarm included."""
    gapped = build_acquire_store(AcquireConfig(db_path=tmp_path / "gapped.db"))
    try:
        if last_read_pass is not None:
            gapped.stall_watch.record_read_pass(last_read_pass)
        rowid = _grab_row(gapped, "gpds0001")
        _owe(gapped, "gpds0001")
        item = _torrent("gpds0001", swarm_seeds=0, added_on_ts=_OLD)
        item.content_path = Path("/downloads/gpds0001.mkv")
        client = _ListingClient([item])

        summary = reswitch_stalled(gapped, client, _NOW, event_bus=EventBus(), scope=None, journal=_Journal([]))

        assert summary == ReswitchSummary(checked=1, reswitched=0, withheld="pass_gap")  # type: ignore[arg-type]
        assert client.deleted == []
        assert gapped.wanted.get(rowid).tried_hashes == ()  # type: ignore[union-attr]
        assert gapped.stall_watch.read_pass() == int(_NOW)
    finally:
        gapped.close()


def test_an_incomplete_grab_of_unknown_size_is_not_switched_and_the_others_are_judged(
    store: ConcreteAcquireStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Round 1 finding 2: a size the client does not say is no reading of room: that grab stays, said; others go on."""
    unsized_row, unsized = _lone_broken_past_deadline(store, "nosz0001")
    unsized.size_bytes = 0
    _grab_row(store, "dead0001", tvdb_id=43)
    _owe(store, "dead0001")
    store.stall_watch.mark("dead0001", int(_NOW - 3 * _HOUR), 0.4)
    judged = _stalled_alive("dead0001")
    judged.content_path = Path("/downloads/dead0001.mkv")
    monkeypatch.setattr("personalscraper.acquire._reswitch._free_bytes", lambda _path: 1)
    # A third incomplete grab that progresses: the unsized one counts as judged dead (row 932), so without it the
    # pass would read ``all_stalled``.
    _grab_row(store, "live1639", tvdb_id=44)
    client = _ListingClient([unsized, judged, _downloading("live1639")])

    summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus(), scope=None, journal=_Journal([]))

    assert summary.withheld is None and summary.reswitched == 1
    assert client.deleted == ["dead0001"]
    assert summary.size_unknown == ("Show.S03E09.mkv",)
    assert store.wanted.get(unsized_row).tried_hashes == ()  # type: ignore[union-attr]
    # Rows 994-998: the grab left in place is said where the screens read it, with its own cause.
    assert store.stall_watch.withheld(["nosz0001"])["nosz0001"].reason == "size_unknown"
    # Both keep their stall mark through the pass (production's shape, row 932): the switched one's goes later.
    assert store.stall_watch.get("nosz0001") is not None and store.stall_watch.get("dead0001") is not None


def test_a_store_error_after_the_connection_is_read_leaves_the_next_pass_uncovered(
    store: ConcreteAcquireStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Round 1 finding 3: a pass that failed on the store is no read pass: the next one still reads the gap."""
    rowid = _grab_row(store, "ster0001")
    _owe(store, "ster0001")
    store.stall_watch.record_read_pass(int(_NOW - 20 * _HOUR))
    store.stall_watch.mark("ster0001", int(_NOW - 5 * _HOUR), 0.4)  # after the add (_OLD), never re-read since
    item = _stalled_alive("ster0001")
    restamp_all = store.stall_watch.restamp_all

    def _locked(_stalled_since: int) -> None:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(store.stall_watch, "restamp_all", _locked)
    # A mark that cannot be written is no reading (row 932): the pass says so instead of raising.
    failed = reswitch_stalled(
        store, _ListingClient([item]), _NOW - 4 * _HOUR, event_bus=EventBus(), scope=None, journal=None
    )
    assert failed.withheld == "marks_unreadable"
    monkeypatch.setattr(store.stall_watch, "restamp_all", restamp_all)
    client = _ListingClient([item])

    summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus(), scope=None, journal=_Journal([]))

    assert summary.reswitched == 0 and client.deleted == []
    assert store.wanted.get(rowid).status == "grabbed"  # type: ignore[union-attr]


def test_a_pass_that_judged_is_a_read_pass_for_the_next(store: ConcreteAcquireStore) -> None:
    """R1: a pass that read the client connected and judged is recorded once its writes went through."""
    rowid = _grab_row(store, "judg0001")
    _owe(store, "judg0001")
    item = _stalled_alive("judg0001")
    item.content_path = Path("/downloads/judg0001.mkv")

    first = reswitch_stalled(
        store, _ListingClient([item]), _NOW - 3 * _HOUR, event_bus=EventBus(), scope=None, journal=None
    )
    assert first == ReswitchSummary(checked=1, reswitched=0)
    assert store.stall_watch.read_pass() == int(_NOW - 3 * _HOUR)
    # 14 h after the fixture's read pass, 5 h after this one: covered, and the stall it marked has lasted.
    client = _ListingClient([item])
    summary = reswitch_stalled(store, client, _NOW + 2 * _HOUR, event_bus=EventBus(), scope=None, journal=_Journal([]))

    assert summary.reswitched == 1 and client.deleted == ["judg0001"]
    assert store.wanted.get(rowid).status == "pending"  # type: ignore[union-attr]


def test_a_raise_inside_the_judging_loop_records_no_read_pass(
    store: ConcreteAcquireStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Round 2 finding 1: the read pass is recorded AFTER the loop: a raise inside it leaves the record unchanged."""
    _grab_row(store, "loop0001")
    _owe(store, "loop0001")
    item = _torrent("loop0001", swarm_seeds=0)
    item.content_path = Path("/downloads/loop0001.mkv")
    before = store.stall_watch.read_pass()

    def _raises(*_args: object, **_kwargs: object) -> bool:
        raise OSError("file listing refused")

    monkeypatch.setattr("personalscraper.acquire.file_footprint.FileFootprints.held_elsewhere", _raises)

    # The pass stops on the raise and returns instead of raising (row 932); it is still no read pass.
    summary = reswitch_stalled(
        store, _ListingClient([item]), _NOW, event_bus=EventBus(), scope=None, journal=_Journal([])
    )

    assert summary.reswitched == 0
    assert before == int(_NOW - 12 * _HOUR)
    assert store.stall_watch.read_pass() == before


def _written_apart(tmp_path: Path, info_hash: str) -> tuple[TorrentItem, str]:
    """An incomplete download in error, past its deadline, saved to one folder and written to another."""
    complete, incomplete = tmp_path / "complete", tmp_path / "incomplete"
    complete.mkdir()
    incomplete.mkdir()
    item = _torrent(info_hash, state="error", progress=0.5, error_code=TorrentErrorCode.CLIENT_ERROR, added_on_ts=_OLD)
    item.size_bytes = 10_000
    item.content_path = incomplete / f"{info_hash}.mkv"
    item.save_path = str(complete)
    item.download_path = str(incomplete)
    return item, str(incomplete)


def test_an_incomplete_download_written_to_a_full_volume_is_not_replaced(
    store: ConcreteAcquireStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Round 2 (a), auditor ruling 2: the room read is the volume the torrent WRITES to, not its save folder's."""
    rowid = _grab_row(store, "dlfl0001")
    _owe(store, "dlfl0001")
    store.stall_watch.mark("dlfl0001", int(_NOW - 3 * _HOUR), 0.5)
    item, written = _written_apart(tmp_path, "dlfl0001")
    monkeypatch.setattr("personalscraper.acquire._reswitch._free_bytes", lambda path: 0 if path == written else 10**15)
    client = _ListingClient([item])

    summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus(), scope=None, journal=_Journal([]))

    assert summary.withheld == "disk_full" and summary.reswitched == 0
    assert client.deleted == []
    assert store.wanted.get(rowid).tried_hashes == ()  # type: ignore[union-attr]


def test_an_incomplete_download_written_to_an_unmounted_volume_is_not_replaced(
    store: ConcreteAcquireStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Round 2 (b), auditor ruling 2: the mount read is the volume the torrent WRITES to, not its save folder's."""
    rowid = _grab_row(store, "dlum0001")
    _owe(store, "dlum0001")
    store.stall_watch.mark("dlum0001", int(_NOW - 3 * _HOUR), 0.5)
    item, written = _written_apart(tmp_path, "dlum0001")
    monkeypatch.setattr("personalscraper.acquire._reswitch.is_mounted", lambda path: path != written)
    monkeypatch.setattr("personalscraper.acquire._reswitch.names_a_volume", lambda _path: True)
    client = _ListingClient([item])

    summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus(), scope=None, journal=_Journal([]))

    assert summary.withheld == "download_root_unmounted" and summary.reswitched == 0
    assert client.deleted == []
    assert store.wanted.get(rowid).tried_hashes == ()  # type: ignore[union-attr]


def test_an_incomplete_grab_whose_download_path_is_not_stated_is_not_switched_and_the_others_are_judged(
    store: ConcreteAcquireStore,
) -> None:
    """Round 2, auditor ruling 2: no stated download path is no reading of the volume written to; others go on."""
    unstated_row, unstated = _lone_broken_past_deadline(store, "nodl0001")
    unstated.download_path = ""
    _grab_row(store, "dead0002", tvdb_id=43)
    _owe(store, "dead0002")
    store.stall_watch.mark("dead0002", int(_NOW - 3 * _HOUR), 0.4)
    judged = _stalled_alive("dead0002")
    judged.content_path = Path("/downloads/dead0002.mkv")
    judged.download_path = "/"
    # A third incomplete grab that progresses: the unstated one counts as judged dead (row 932).
    _grab_row(store, "live1780", tvdb_id=44)
    client = _ListingClient([unstated, judged, _downloading("live1780")])

    summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus(), scope=None, journal=_Journal([]))

    assert summary.withheld is None and summary.reswitched == 1
    assert client.deleted == ["dead0002"]
    assert summary.download_path_unknown == ("Show.S03E09.mkv",)
    assert store.wanted.get(unstated_row).tried_hashes == ()  # type: ignore[union-attr]
    # Rows 994-998: said where the screens read it, and gone once the client states the folder again.
    assert store.stall_watch.withheld(["nodl0001"])["nodl0001"].reason == "download_path_unknown"


# --- row 932: production's wave-2 reswitch guards, under their production names -----------------------------------


@pytest.mark.parametrize("state", ["stalledDL", "metaDL"])
def test_a_complete_grab_in_a_stalled_state_is_never_switched(store: ConcreteAcquireStore, state: str) -> None:
    """A grab read complete is healthy whatever its state: a full deadline later, nothing deleted nor burnt (F1)."""
    rowid = _grab_row(store, "d0ne0001")
    _owe(store, "d0ne0001")
    complete = _torrent(
        "d0ne0001", state=state, swarm_seeds=0, progress=1.0, added_on_ts=_NOW - 10 * DEFAULT_DEAD_AFTER_S
    )
    complete.content_path = Path("/downloads/d0ne0001.mkv")
    client = _ListingClient([complete])

    first = reswitch_stalled(store, client, _NOW, event_bus=EventBus(), scope=None, journal=_Journal([]))
    later = reswitch_stalled(
        store, client, _NOW + DEFAULT_DEAD_AFTER_S + 1, event_bus=EventBus(), scope=None, journal=_Journal([])
    )

    assert (first.reswitched, later.reswitched) == (0, 0)
    assert client.deleted == [] and client.deleted_with_files == []
    row = store.wanted.get(rowid)
    assert row is not None and row.status == "grabbed" and row.tried_hashes == ()
    assert store.stall_watch.get("d0ne0001") is None


def _dead_swarm(store: ConcreteAcquireStore, info_hash: str, tvdb_id: int) -> tuple[int, TorrentItem]:
    """Grab and owe *info_hash*, a confirmed dead swarm old enough to switch on one reading."""
    rowid = _grab_row(store, info_hash, tvdb_id=tvdb_id)
    _owe(store, info_hash)
    item = _torrent(info_hash, swarm_seeds=0, added_on_ts=_OLD)
    item.content_path = Path("/downloads") / f"{info_hash}.mkv"
    return rowid, item


def test_several_grabs_stalled_together_are_none_switched(store: ConcreteAcquireStore) -> None:
    """Two incomplete grabs that would all be switched together speak of a cut: none is (RS-3, row 932).

    The marks are kept and dated now, as the connection's withholding does (ruling D), and the pass is a read
    pass: the client was read connected.
    """
    first, first_item = _dead_swarm(store, "dead0001", 1)
    second, second_item = _dead_swarm(store, "dead0002", 2)
    client = _ListingClient([first_item, second_item])
    bus, seen = _bus_capturing()

    summary = reswitch_stalled(store, client, _NOW, event_bus=bus, scope=None, journal=_Journal([]))

    assert summary.reswitched == 0 and summary.withheld == "all_stalled"
    assert store.wanted.get(first).status == "grabbed"  # type: ignore[union-attr]
    assert store.wanted.get(second).status == "grabbed"  # type: ignore[union-attr]
    assert client.deleted == [] and seen == []
    marks = [store.stall_watch.get(h) for h in ("dead0001", "dead0002")]
    assert [mark.stalled_since if mark is not None else None for mark in marks] == [int(_NOW)] * 2
    assert store.stall_watch.read_pass() == int(_NOW)


def test_one_dead_among_a_healthy_grab_is_still_switched(store: ConcreteAcquireStore) -> None:
    """One dead grab beside a progressing one keeps today's rule: it alone is switched."""
    _rowid, dead = _dead_swarm(store, "dead0001", 1)
    _grab_row(store, "live0002", tvdb_id=2)
    client = _ListingClient([dead, _torrent("live0002", state="downloading", progress=0.4)])

    summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus(), scope=None, journal=_Journal([]))

    assert summary.reswitched == 1 and client.deleted == ["dead0001"]


def test_a_dead_grab_of_unknown_size_counts_toward_every_grab_stalled(store: ConcreteAcquireStore) -> None:
    """Row 932: the count is of the verdicts, not of the switches: a dead grab left for its size still counts."""
    _rowid, dead = _dead_swarm(store, "dead0001", 1)
    _rowid, unsized = _dead_swarm(store, "nosz0002", 2)
    unsized.size_bytes = 0
    client = _ListingClient([dead, unsized])

    summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus(), scope=None, journal=_Journal([]))

    assert summary.withheld == "all_stalled" and client.deleted == []


def test_a_complete_grab_spares_no_dead_pair(store: ConcreteAcquireStore) -> None:
    """Row 932: only an incomplete grab that progresses proves the swarm; a complete one beside two dead does not."""
    _rowid, first = _dead_swarm(store, "dead0001", 1)
    _rowid, second = _dead_swarm(store, "dead0002", 2)
    _grab_row(store, "d0ne0003", tvdb_id=3)
    client = _ListingClient([first, second, _torrent("d0ne0003", state="uploading", progress=1.0)])

    summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus(), scope=None, journal=_Journal([]))

    assert summary.withheld == "all_stalled" and client.deleted == []


def test_unreadable_stall_marks_switch_nothing(store: ConcreteAcquireStore, monkeypatch: pytest.MonkeyPatch) -> None:
    """A stall mark that cannot be read is no reading: nothing is requeued or deleted (condition ii)."""
    rowid, item = _dead_swarm(store, "deadbeef", 42)

    def _boom(_info_hash: str) -> None:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(store.stall_watch, "get", _boom)
    client = _ListingClient([item])

    summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus(), scope=None, journal=_Journal([]))

    assert store.wanted.get(rowid).status == "grabbed"  # type: ignore[union-attr]
    assert client.deleted == [] and summary.withheld == "marks_unreadable"


def test_unwritable_stall_marks_switch_nothing(store: ConcreteAcquireStore, monkeypatch: pytest.MonkeyPatch) -> None:
    """A mark that cannot be written is no reading either: nothing is requeued or deleted (condition ii).

    Every mark of the pass is written before its first switch: the dead swarm's first stall mark is written first,
    so a store that refuses the write leaves the torrent and its row as they were.
    """
    rowid, item = _dead_swarm(store, "deadbeef", 42)

    def _boom(*_args: object) -> None:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(store.stall_watch, "mark", _boom)
    monkeypatch.setattr(store.stall_watch, "clear", _boom)
    client = _ListingClient([item])

    summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus(), scope=None, journal=_Journal([]))

    assert store.wanted.get(rowid).status == "grabbed"  # type: ignore[union-attr]
    assert client.deleted == [] and summary.withheld == "marks_unreadable"


def _two_dead_beside_a_live_one(store: ConcreteAcquireStore) -> tuple[list[int], _ListingClient]:
    """Two dead swarms and one progressing grab: both dead ones are switched, in that order."""
    rows = []
    items = []
    for tvdb_id, info_hash in enumerate(("dead0001", "dead0002"), start=1):
        rowid, item = _dead_swarm(store, info_hash, tvdb_id)
        rows.append(rowid)
        items.append(item)
    _grab_row(store, "live0003", tvdb_id=3)
    items.append(_downloading("live0003"))
    return rows, _ListingClient(items)


def test_a_second_switch_that_raises_keeps_the_first_switch_said(
    store: ConcreteAcquireStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Row 932, the auditor's condition: the first switch keeps its event and its place in the summary.

    The second switch of the pass raises on the store; the pass stops there and returns what it did instead of
    raising, so the operator line still says the first switch.
    """
    rows, client = _two_dead_beside_a_live_one(store)
    for item in client.get_by_hashes({"dead0001", "dead0002"}):
        item.name = f"Show.S03E0{item.hash[-1]}.mkv"  # one name per grab: the stopped one is named
    requeue = store.wanted.requeue_for_reswitch

    def _second_raises(wanted_id: int, info_hash: str, now: int) -> bool:
        if info_hash == "dead0002":
            raise sqlite3.OperationalError("database is locked")
        return requeue(wanted_id, info_hash, now)

    monkeypatch.setattr(store.wanted, "requeue_for_reswitch", _second_raises)
    bus, seen = _bus_capturing()

    summary = reswitch_stalled(store, client, _NOW, event_bus=bus, scope=None, journal=_Journal([]))

    assert summary.reswitched == 1 and summary.withheld is None
    assert summary.stopped == ("Show.S03E02.mkv", "OperationalError", "before_switch")
    assert [event.old_hash for event in seen] == ["dead0001"]
    assert client.deleted == ["dead0001"]
    assert store.wanted.get(rows[1]).status == "grabbed"  # type: ignore[union-attr]


def test_a_settlement_that_raises_still_says_its_switch_and_stops_the_pass(
    store: ConcreteAcquireStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Row 932: a switch whose settlement raises after the delete is done: its event is emitted, the rest waits."""
    rows, client = _two_dead_beside_a_live_one(store)

    def _raises(*_args: object, **_kwargs: object) -> None:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr("personalscraper.acquire._reswitch.release_entry", _raises)
    bus, seen = _bus_capturing()

    summary = reswitch_stalled(store, client, _NOW, event_bus=bus, scope=None, journal=_Journal([]))

    assert summary.reswitched == 1 and [event.old_hash for event in seen] == ["dead0001"]
    assert summary.stopped == ("Show.S03E09.mkv", "OperationalError", "after_switch")
    assert client.deleted == ["dead0001"]
    assert store.wanted.get(rows[1]).status == "grabbed"  # type: ignore[union-attr]


def test_a_read_pass_that_cannot_be_recorded_after_a_switch_keeps_the_summary(
    store: ConcreteAcquireStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Row 932 (TO RULE 5): the switch is done; an unrecorded read pass is logged, the summary returned as it is."""
    _rowid, dead = _dead_swarm(store, "dead0001", 1)
    _grab_row(store, "live0002", tvdb_id=2)
    client = _ListingClient([dead, _downloading("live0002")])

    def _locked(_at: int) -> None:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(store.stall_watch, "record_read_pass", _locked)

    summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus(), scope=None, journal=_Journal([]))

    assert summary == ReswitchSummary(checked=2, reswitched=1)
    assert summary.stopped is None
    assert client.deleted == ["dead0001"]


def test_a_raise_before_a_switch_leaves_the_grabs_after_it_for_the_next_pass(
    store: ConcreteAcquireStore, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Row 932: the second of three switches raises before its requeue: the third is not switched in this pass.

    The pass stops on the grab that raised; the log line carries the error's text beside its class.
    """
    rows = []
    items = []
    for tvdb_id, info_hash in enumerate(("dead0001", "dead0002", "dead0003"), start=1):
        rowid, item = _dead_swarm(store, info_hash, tvdb_id)
        item.name = f"Show.S03E0{tvdb_id}.mkv"
        rows.append(rowid)
        items.append(item)
    _grab_row(store, "live0004", tvdb_id=4)
    client = _ListingClient([*items, _downloading("live0004")])
    requeue = store.wanted.requeue_for_reswitch

    def _second_raises(wanted_id: int, info_hash: str, now: int) -> bool:
        if info_hash == "dead0002":
            raise sqlite3.OperationalError("database is locked")
        return requeue(wanted_id, info_hash, now)

    monkeypatch.setattr(store.wanted, "requeue_for_reswitch", _second_raises)

    with caplog.at_level(logging.WARNING):
        summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus(), scope=None, journal=_Journal([]))

    assert summary.reswitched == 1 and client.deleted == ["dead0001"]
    assert summary.stopped == ("Show.S03E02.mkv", "OperationalError", "before_switch")
    assert [store.wanted.get(r).status for r in rows] == ["pending", "grabbed", "grabbed"]  # type: ignore[union-attr]
    assert "acquire.reswitch.switch_failed" in caplog.text and "database is locked" in caplog.text


def test_a_settlement_that_raises_logs_the_error_text(
    store: ConcreteAcquireStore, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Row 932: the after-side stop logs the error's text beside its class."""
    _rows, client = _two_dead_beside_a_live_one(store)

    def _raises(*_args: object, **_kwargs: object) -> None:
        raise sqlite3.OperationalError("settlement refused")

    monkeypatch.setattr("personalscraper.acquire._reswitch.release_entry", _raises)

    with caplog.at_level(logging.WARNING):
        reswitch_stalled(store, client, _NOW, event_bus=EventBus(), scope=None, journal=_Journal([]))

    assert "acquire.reswitch.switch_failed" in caplog.text and "settlement refused" in caplog.text


@pytest.mark.parametrize("refused", ["mark", "clear"])
def test_a_refused_mark_of_another_grab_switches_nothing(
    store: ConcreteAcquireStore, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, refused: str
) -> None:
    """Row 932 (row 19): the mark of a grab that is NOT switched cannot be written: the dead one is not switched.

    ``mark``: the other grab reads stalled for the first time (its first mark). ``clear``: the other grab reads
    healthy (its mark cleared). Either write refused ends the pass on ``marks_unreadable``, nothing deleted, and
    the log line carries the error's text.
    """
    dead_row, dead = _dead_swarm(store, "dead0001", 1)
    _grab_row(store, "othr0002", tvdb_id=2)
    other = _stalled("othr0002", progress=0.3, added_on_ts=_OLD) if refused == "mark" else _downloading("othr0002")
    client = _ListingClient([dead, other])
    write = getattr(store.stall_watch, refused)

    def _refuse_the_other(info_hash: str, *args: object) -> None:
        if info_hash == "othr0002":
            raise sqlite3.OperationalError("mark refused")
        write(info_hash, *args)

    monkeypatch.setattr(store.stall_watch, refused, _refuse_the_other)

    with caplog.at_level(logging.WARNING):
        summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus(), scope=None, journal=_Journal([]))

    assert summary.withheld == "marks_unreadable" and summary.reswitched == 0
    assert client.deleted == []
    assert store.wanted.get(dead_row).status == "grabbed"  # type: ignore[union-attr]
    assert "acquire.reswitch.marks_unreadable" in caplog.text and "mark refused" in caplog.text


# --- row 932, the auditor's ruling: a dead grab keeps its mark through the pass, as production does ---------------


def _two_deadline_dead_beside_a_live_one(store: ConcreteAcquireStore) -> _ListingClient:
    """Two grabs stalled past the deadline by their marks (only the marks make them dead), and one that progresses."""
    first, second = _stalled_pair(store, "dead0001", "dead0002")
    _grab_row(store, "live0003", tvdb_id=79)
    return _ListingClient([first, second, _downloading("live0003")])


def test_a_pass_stopped_before_a_switch_leaves_that_grabs_mark_for_the_next_pass(
    store: ConcreteAcquireStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The second switch raises before its requeue: its mark stays, and the next pass switches it at once."""
    client = _two_deadline_dead_beside_a_live_one(store)
    requeue = store.wanted.requeue_for_reswitch

    def _second_raises(wanted_id: int, info_hash: str, now: int) -> bool:
        if info_hash == "dead0002":
            raise sqlite3.OperationalError("database is locked")
        return requeue(wanted_id, info_hash, now)

    monkeypatch.setattr(store.wanted, "requeue_for_reswitch", _second_raises)
    stopped = reswitch_stalled(store, client, _NOW, event_bus=EventBus(), scope=None, journal=_Journal([]))
    monkeypatch.setattr(store.wanted, "requeue_for_reswitch", requeue)

    assert stopped.reswitched == 1 and store.stall_watch.get("dead0002") is not None
    following = reswitch_stalled(store, client, _NOW + 60, event_bus=EventBus(), scope=None, journal=_Journal([]))

    assert following.reswitched == 1 and client.deleted == ["dead0001", "dead0002"]


def test_a_refused_requeue_keeps_the_mark(store: ConcreteAcquireStore, monkeypatch: pytest.MonkeyPatch) -> None:
    """A requeue that refuses (the row moved meanwhile) switches nothing and keeps that grab's stall clock."""
    client = _two_deadline_dead_beside_a_live_one(store)
    before = store.stall_watch.get("dead0002")
    requeue = store.wanted.requeue_for_reswitch

    def _second_refused(wanted_id: int, info_hash: str, now: int) -> bool:
        return False if info_hash == "dead0002" else requeue(wanted_id, info_hash, now)

    monkeypatch.setattr(store.wanted, "requeue_for_reswitch", _second_refused)

    summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus(), scope=None, journal=_Journal([]))

    assert summary.reswitched == 1 and client.deleted == ["dead0001"]
    assert store.stall_watch.get("dead0002") == before is not None


def test_a_switched_grabs_mark_is_gone_after_the_following_pass(store: ConcreteAcquireStore) -> None:
    """The switched grab keeps its mark through its own pass; the following pass prunes it, before any switch."""
    client = _two_deadline_dead_beside_a_live_one(store)

    switched = reswitch_stalled(store, client, _NOW, event_bus=EventBus(), scope=None, journal=_Journal([]))
    assert switched.reswitched == 2
    assert [store.stall_watch.get(h) is not None for h in ("dead0001", "dead0002")] == [True, True]

    reswitch_stalled(store, client, _NOW + 60, event_bus=EventBus(), scope=None, journal=_Journal([]))

    assert [store.stall_watch.get(h) for h in ("dead0001", "dead0002")] == [None, None]


# --- Row 954: the pass says which downloads it holds the replacement of back (``reswitch_withheld``) ----------------
# A pass that withholds records, AFTER its decision, the downloads judged dead it held back, the cause it read, the
# start of the unbroken run of such passes and when the cause was last read. Invented hashes and titles only.


def _pass(store_: ConcreteAcquireStore, client: _ListingClient, now: float = _NOW) -> ReswitchSummary:
    """Run one pass the way the grab does, with a journal that answers."""
    return reswitch_stalled(store_, client, now, event_bus=EventBus(), scope=None, journal=_Journal([]))


def _held(store_: ConcreteAcquireStore, *hashes: str) -> dict[str, tuple[str, int, int]]:
    """Read what the store says of *hashes*: hash → (reason, since, read_at)."""
    return {h: (r.reason, r.since, r.read_at) for h, r in store_.stall_watch.withheld(hashes).items()}


def _two_dead(store_: ConcreteAcquireStore) -> list:
    """Two grabs, each a confirmed dead swarm old enough to be judged dead on one reading."""
    return [_dead_swarm(store_, "dead0001", 1)[1], _dead_swarm(store_, "dead0002", 2)[1]]


def test_two_dead_downloads_alone_are_recorded_with_their_cause_and_since(store: ConcreteAcquireStore) -> None:
    """The case that waits for ever: both downloads are held back as ``all_stalled``, since this pass, read now."""
    client = _ListingClient(_two_dead(store))

    summary = _pass(store, client)

    assert summary.withheld == "all_stalled" and client.deleted == []
    assert _held(store, "dead0001", "dead0002") == {
        "dead0001": ("all_stalled", int(_NOW), int(_NOW)),
        "dead0002": ("all_stalled", int(_NOW), int(_NOW)),
    }


def test_since_survives_a_later_pass_whatever_its_cause(store: ConcreteAcquireStore) -> None:
    """The run of passes that held a download back is unbroken: a cause change keeps ``since``, takes the new reason."""
    items = _two_dead(store)
    _pass(store, _ListingClient(items))

    later = _NOW + 3 * _HOUR  # the marks the first pass dated are now past the deadline
    summary = _pass(store, _ListingClient(items, transfer=0), later)

    assert summary.withheld == "client_idle"
    assert _held(store, "dead0001")["dead0001"] == ("client_idle", int(_NOW), int(later))


def test_a_pass_that_does_not_hold_a_download_back_ends_its_run(store: ConcreteAcquireStore) -> None:
    """Downloads that progress leave the record; held back again later, their run starts again at that pass."""
    first, second = _two_dead(store)
    _pass(store, _ListingClient([first, second]))
    assert "dead0001" in _held(store, "dead0001")

    _pass(store, _ListingClient([_downloading("dead0001"), _downloading("dead0002")]), _NOW + 3 * _HOUR)
    assert _held(store, "dead0001", "dead0002").keys() == set(), "a download that moves is held back by nobody"

    again = _NOW + 6 * _HOUR
    _pass(store, _ListingClient([first, second]), again)
    assert _held(store, "dead0001")["dead0001"] == ("all_stalled", int(again), int(again))


def test_a_pass_that_switches_clears_the_record(store: ConcreteAcquireStore) -> None:
    """A progressing third download proves the swarm: the two dead ones are switched and nothing is held back."""
    items = _two_dead(store)
    _pass(store, _ListingClient(items))
    _grab_row(store, "live0003", tvdb_id=3)

    summary = _pass(store, _ListingClient([*items, _downloading("live0003")]), _NOW + 3 * _HOUR)

    assert summary.reswitched == 2
    assert _held(store, "dead0001", "dead0002", "live0003") == {}


def test_a_stalled_download_not_yet_judged_dead_is_not_recorded(store: ConcreteAcquireStore) -> None:
    """A client that transfers nothing holds every replacement back, but a download stalled minutes ago is not dead."""
    _grab_row(store, "slow0001")
    store.stall_watch.mark("slow0001", int(_NOW - 300), 0.4)
    client = _ListingClient([_stalled_alive("slow0001")], transfer=0)

    summary = _pass(store, client)

    assert summary.withheld == "client_idle"
    assert _held(store, "slow0001") == {}


def test_a_dead_download_is_recorded_under_a_cause_that_ends_the_pass_early(
    store: ConcreteAcquireStore, tmp_path_factory: pytest.TempPathFactory
) -> None:
    """A pass that returns before its guards (here: a download folder that is gone) still says whom it held back."""
    _rowid, dead = _dead_swarm(store, "dead0001", 1)
    dead.download_path = str(tmp_path_factory.mktemp("gone") / "not-there")
    _grab_row(store, "live0002", tvdb_id=2)

    summary = _pass(store, _ListingClient([dead, _downloading("live0002")]))

    assert summary.withheld == "download_root_absent"
    assert _held(store, "dead0001", "live0002") == {"dead0001": ("download_root_absent", int(_NOW), int(_NOW))}


def test_marks_that_cannot_be_written_record_the_dead_ones_under_their_cause(
    store: ConcreteAcquireStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``marks_unreadable``: the pass switched nothing, and it says for which download."""
    dead = _dead_swarm(store, "dead0009", 9)[1]
    _grab_row(store, "live0002", tvdb_id=2)

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(store.stall_watch, "mark", refuse)

    summary = _pass(store, _ListingClient([dead, _downloading("live0002")]))

    assert summary.withheld == "marks_unreadable"
    assert _held(store, "dead0009", "live0002") == {"dead0009": ("marks_unreadable", int(_NOW), int(_NOW))}


def test_a_client_that_does_not_answer_leaves_the_record_as_it_was(store: ConcreteAcquireStore) -> None:
    """Nothing was read of the grabs: the record is neither cleared nor dated again."""
    items = _two_dead(store)
    _pass(store, _ListingClient(items))

    summary = _pass(store, _ListingClient(items, lookup_raises=True), _NOW + 3 * _HOUR)

    assert summary.withheld == "client_unavailable"
    assert _held(store, "dead0001")["dead0001"] == ("all_stalled", int(_NOW), int(_NOW))


@pytest.mark.parametrize("a_third_progresses", [False, True])
def test_a_store_that_cannot_record_changes_nothing_of_the_pass(
    store: ConcreteAcquireStore, monkeypatch: pytest.MonkeyPatch, a_third_progresses: bool
) -> None:
    """The record is written after the decision: a store that raises there leaves the withhold or the switches as is."""
    items = _two_dead(store)
    if a_third_progresses:
        _grab_row(store, "live0003", tvdb_id=3)
        items.append(_downloading("live0003"))

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(store.stall_watch, "settle_withheld", refuse)
    client = _ListingClient(items)

    summary = _pass(store, client)

    if a_third_progresses:
        assert summary.reswitched == 2 and summary.withheld is None
        assert sorted(client.deleted) == ["dead0001", "dead0002"]
    else:
        assert summary.withheld == "all_stalled" and summary.reswitched == 0
        assert client.deleted == []


def _settle(store_: ConcreteAcquireStore, reason: str | None, progress: dict[str, float], at: float = _NOW) -> None:
    """Settle the record as a pass would: every download in *progress* stands, and is dead when a reason is given."""
    store_.stall_watch.settle_withheld(reason, progress, set(progress) if reason else set(), int(at))


def _deadline_dead(store_: ConcreteAcquireStore, info_hash: str, tvdb_id: int, *, progress: float = 0.4) -> TorrentItem:
    """Grab *info_hash*, stalled with a live swarm for longer than the deadline: dead by the clock alone."""
    _grab_row(store_, info_hash, tvdb_id=tvdb_id)
    store_.stall_watch.mark(info_hash, int(_NOW - DEFAULT_DEAD_AFTER_S - 1), progress)
    return _stalled_alive(info_hash, progress=progress)


def test_a_deadline_death_stays_recorded_while_its_cause_persists(store: ConcreteAcquireStore) -> None:
    """A withholding dates the marks again, so the next pass reads the download merely stalled: the row stays.

    One download dead by the deadline, a client that stays disconnected, three passes: the row keeps its
    ``since`` and its cause, and its ``read_at`` moves with every pass that reads the cause again.
    """
    stalled = _deadline_dead(store, "dead0001", 1)
    client = _ListingClient([stalled], connection="disconnected")

    for step in range(3):
        summary = _pass(store, client, _NOW + 60 * step)
        assert summary.withheld == "client_disconnected"
        assert _held(store, "dead0001") == {"dead0001": ("client_disconnected", int(_NOW), int(_NOW + 60 * step))}, (
            f"pass {step}"
        )


def test_a_row_stays_through_a_pass_that_judges_and_reads_it_stalled_still(store: ConcreteAcquireStore) -> None:
    """Two deadline deaths alone are withheld together, then a pass that judges switches nothing: row unchanged."""
    first = _deadline_dead(store, "dead0001", 1)
    second = _deadline_dead(store, "dead0002", 2)
    client = _ListingClient([first, second])
    assert _pass(store, client).withheld == "all_stalled"

    summary = _pass(store, client, _NOW + 60)

    assert summary.withheld is None and summary.reswitched == 0
    assert _held(store, "dead0001", "dead0002") == {
        "dead0001": ("all_stalled", int(_NOW), int(_NOW)),
        "dead0002": ("all_stalled", int(_NOW), int(_NOW)),
    }, "the cause last read stays the cause last read"


@pytest.mark.parametrize(
    ("reading", "leaves_because"),
    [
        (lambda: _torrent("dead0001", state="stalledDL", progress=0.5, swarm_seeds=5), "progress beyond what it had"),
        (lambda: _torrent("dead0001", state="downloading", progress=0.4, swarm_seeds=5), "a state that is not stalled"),
        (lambda: _torrent("dead0001", state="uploading", progress=1.0, swarm_seeds=5), "complete"),
    ],
)
def test_a_row_leaves_when_its_download_moves_or_completes(
    store: ConcreteAcquireStore, reading: Callable[[], TorrentItem], leaves_because: str
) -> None:
    """Progress beyond what it had, a state that is not stalled, or complete: the download is no longer held back."""
    stalled = _deadline_dead(store, "dead0001", 1)
    _grab_row(store, "live0002", tvdb_id=2)
    _pass(store, _ListingClient([stalled, _downloading("live0002")], connection="disconnected"))
    assert "dead0001" in _held(store, "dead0001")

    _pass(store, _ListingClient([reading(), _downloading("live0002")]), _NOW + 60)

    assert _held(store, "dead0001") == {}, leaves_because


def test_a_row_leaves_when_the_client_no_longer_reports_the_download(store: ConcreteAcquireStore) -> None:
    """A grabbed row whose torrent the client does not list is no download held back."""
    stalled = _deadline_dead(store, "dead0001", 1)
    _grab_row(store, "live0002", tvdb_id=2)
    _pass(store, _ListingClient([stalled, _downloading("live0002")], connection="disconnected"))
    assert "dead0001" in _held(store, "dead0001")

    _pass(store, _ListingClient([_downloading("live0002")]), _NOW + 60)

    assert _held(store, "dead0001") == {}


def test_the_set_is_settled_in_one_transaction(store: ConcreteAcquireStore) -> None:
    """A settlement that fails half-way rolls back: the table is never read emptied, nor half written."""
    _settle(store, "all_stalled", {"aaaa0001": 0.2, "bbbb0002": 0.2})

    with pytest.raises(sqlite3.IntegrityError):
        # aaaa0001 stands no more (its row is deleted first), then cccc0003 is written with no progress.
        store.stall_watch.settle_withheld(
            "disk_full",
            {"bbbb0002": 0.2, "cccc0003": None},
            {"cccc0003"},
            int(_NOW) + 60,  # type: ignore[dict-item]
        )

    assert _held(store, "aaaa0001", "bbbb0002", "cccc0003") == {
        "aaaa0001": ("all_stalled", int(_NOW), int(_NOW)),
        "bbbb0002": ("all_stalled", int(_NOW), int(_NOW)),
    }


def test_settling_the_set_touches_this_table_alone(store: ConcreteAcquireStore) -> None:
    """The delete of the rows that no longer stand leaves the marks, the read pass and the wanted rows untouched."""
    rowid = _grab_row(store, "dead0001")
    store.stall_watch.mark("dead0001", int(_NOW - 60), 0.2)
    _settle(store, "all_stalled", {"dead0001": 0.2, "gone0002": 0.2})

    _settle(store, None, {}, _NOW + 60)

    assert _held(store, "dead0001", "gone0002") == {}
    mark = store.stall_watch.get("dead0001")
    assert mark is not None and mark.stalled_since == int(_NOW - 60)
    assert store.stall_watch.read_pass() == int(_NOW - 12 * _HOUR)
    row = store.wanted.get(rowid)
    assert row is not None and row.status == "grabbed"


def test_a_dead_download_that_gained_progress_starts_a_new_run(store: ConcreteAcquireStore) -> None:
    """A download read dead again after it moved is a new run: its ``since`` and the progress it had restart."""
    _settle(store, "all_stalled", {"dead0001": 0.2})

    _settle(store, "client_idle", {"dead0001": 0.5}, _NOW + 60)

    assert _held(store, "dead0001") == {"dead0001": ("client_idle", int(_NOW + 60), int(_NOW + 60))}


def test_a_download_that_stands_without_being_dead_is_not_recorded_by_a_withholding(
    store: ConcreteAcquireStore,
) -> None:
    """A withholding writes a row only for a download judged dead: one merely stalled has none."""
    _settle(store, None, {"slow0001": 0.2})
    store.stall_watch.settle_withheld("client_idle", {"slow0001": 0.2}, set(), int(_NOW))

    assert _held(store, "slow0001") == {}


def test_hashes_are_read_whatever_their_letter_case(store: ConcreteAcquireStore) -> None:
    """A hash is stored lower-case, written by the pass and asked in any case."""
    _settle(store, "disk_full", {"abcd0001": 0.2})

    assert _held(store, "AbCd0001") == {"abcd0001": ("disk_full", int(_NOW), int(_NOW))}


@pytest.mark.parametrize(
    ("path", "names"),
    [
        ("/Volumes/Disk One/torrents/incomplete", True),
        ("/mnt/disk1/incomplete", True),
        ("/run/media/someone/disk/incomplete", True),
        ("/Users/someone/torrents/incomplete", False),
        ("/Volumes", False),
        ("/private/tmp/incomplete", False),
    ],
)
def test_only_a_path_under_a_volume_can_be_unmounted(path: str, names: bool) -> None:
    """A folder of the system disk names no volume: it is never read « unmounted » (row 752)."""
    from personalscraper.core.sqlite import names_a_volume  # noqa: PLC0415

    assert names_a_volume(path) is names


def test_a_download_root_on_the_system_disk_is_not_read_unmounted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Row 752: ``is_mounted`` refuses the system disk, so a root on it withheld every pass as « unmounted ».

    The mount read answers here what the real one answers for any folder of the system disk: false.
    """
    from personalscraper.acquire import _reswitch  # noqa: PLC0415 — the module under test

    monkeypatch.setattr(_reswitch, "is_mounted", lambda _path: False)
    written = tmp_path / "incomplete"
    written.mkdir()
    item = SimpleNamespace(
        hash="a" * 40, save_path=str(tmp_path), download_path=str(written), size_bytes=10, progress=0.5
    )

    assert _reswitch._root_withheld(item) is None  # type: ignore[arg-type]
