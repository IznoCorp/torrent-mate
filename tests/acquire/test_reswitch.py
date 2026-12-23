"""reswitch Phase 4 — the reswitch_stalled actor.

A dead-stalled grabbed row must switch releases; a healthy one must be left
alone; and a vanished torrent is the reconciliation's business, not ours. The
pass is fail-soft: an unreachable client or a failed delete never crashes it and
never strands a row whose hash was not recorded.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from personalscraper.acquire._reswitch import ReswitchSummary, reswitch_stalled
from personalscraper.acquire._stall import DEAD_SWARM_MIN_AGE_S
from personalscraper.acquire.domain import SeedObligation, WantedItem
from personalscraper.acquire.events import GrabReswitched, SeedObligationReleased
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api.torrent._base import TorrentErrorCode, TorrentItem
from personalscraper.api.torrent.qbittorrent import _torrent_item
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.api_config import TorrentScope
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from tests._follows import follow_of

_NOW = 2_000_000_000.0


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """Yield a store on a temp acquire.db and close it afterwards."""
    s = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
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
    )


class _FakeClient:
    """Minimal torrent client: canned get_by_hashes + a delete recorder."""

    def __init__(self, items: list[TorrentItem], *, delete_raises: bool = False) -> None:
        self._items = items
        self.deleted: list[str] = []
        self._delete_raises = delete_raises

    def get_by_hashes(self, hashes: set[str]) -> list[TorrentItem]:
        return [t for t in self._items if t.hash.lower() in hashes]

    def delete(self, hash: str, *, delete_files: bool = False) -> None:
        if self._delete_raises:
            raise RuntimeError("qbit hiccup")
        self.deleted.append(hash)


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
    assert client.deleted == ["deadbeef"]
    assert len(seen) == 1 and seen[0].old_hash == "deadbeef" and seen[0].reason == "dead_swarm"


def test_torrent_added_seconds_ago_is_not_reswitched(store: ConcreteAcquireStore) -> None:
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
        save_path="/downloads",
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

    assert summary == ReswitchSummary(checked=0, reswitched=0)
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
    # Audit A2: a broken torrent switches at its second broken reading — an earlier one marked it.
    store.stall_watch.mark("deadbeef", int(_NOW - 900), 0.0)
    client = _FakeClient([_torrent("deadbeef", state="error", error_code=TorrentErrorCode.CLIENT_ERROR, swarm_seeds=5)])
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
    """Records each destruction journaled, and the client's deletes, in one ordered trace."""

    def __init__(self, trace: list[str]) -> None:
        self._trace = trace
        self.paths: list[Path] = []

    def __call__(self, path: Path) -> None:
        self.paths.append(path)
        self._trace.append(f"journal:{path}")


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
    assert trace == ["journal:/downloads/pack0003.mkv", "delete:pack0003"]
    assert [e.reason for e in seen] == ["deadline"]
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
