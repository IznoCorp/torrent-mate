"""reswitch Phase 4 — the reswitch_stalled actor.

A dead-stalled grabbed row must switch releases; a healthy one must be left
alone; and a vanished torrent is the reconciliation's business, not ours. The
pass is fail-soft: an unreachable client or a failed delete never crashes it and
never strands a row whose hash was not recorded.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from personalscraper.acquire._reswitch import DEFAULT_DEAD_AFTER_S, ReswitchSummary, reswitch_stalled
from personalscraper.acquire._stall import DEAD_SWARM_MIN_AGE_S
from personalscraper.acquire.domain import WantedItem
from personalscraper.acquire.events import GrabReswitched
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api.torrent._base import TorrentItem
from personalscraper.api.torrent.qbittorrent import _torrent_item
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef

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
        WantedItem(media_ref=MediaRef(tvdb_id=tvdb_id), kind="episode", status="pending", enqueued_at=1_900_000_000)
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
    error_reason: str | None = None,
    added_on_ts: float = _NOW - 900,
    content_path: Path | None = None,
) -> TorrentItem:
    """A TorrentItem as the client would report it."""
    return TorrentItem(
        hash=info_hash,
        name="Show.S03E09.mkv",
        size_bytes=1,
        progress=progress,
        state=state,
        swarm_seeds=swarm_seeds,
        error_reason=error_reason,
        added_on=datetime.fromtimestamp(added_on_ts),
        content_path=content_path,
    )


class _FakeClient:
    """Minimal torrent client: canned get_by_hashes + a delete recorder."""

    def __init__(
        self,
        items: list[TorrentItem],
        *,
        delete_raises: bool = False,
        connection: str | None = "connected",
        others: list[TorrentItem] | None = None,
        listing_raises: bool = False,
    ) -> None:
        self._items = items
        self.deleted: list[str] = []
        self.files_deleted: list[str] = []
        self._delete_raises = delete_raises
        self._connection = connection
        self._others = others or []
        self._listing_raises = listing_raises

    def get_by_hashes(self, hashes: set[str]) -> list[TorrentItem]:
        return [t for t in self._items + self._others if t.hash.lower() in hashes]

    def get_all_hashes(self) -> set[str]:
        if self._listing_raises:
            raise RuntimeError("listing failed")
        return {t.hash.lower() for t in self._items + self._others}

    def connection_status(self) -> str:
        if self._connection is None:
            raise RuntimeError("transfer info unreadable")
        return self._connection

    def delete(self, hash: str, *, delete_files: bool = False) -> None:  # noqa: A002
        if self._delete_raises:
            raise RuntimeError("qbit hiccup")
        self.deleted.append(hash)
        if delete_files:
            self.files_deleted.append(hash)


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

    summary = reswitch_stalled(store, client, _NOW, event_bus=bus)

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

    summary = reswitch_stalled(store, client, _NOW, event_bus=bus)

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

    summary = reswitch_stalled(store, client, _NOW, event_bus=bus)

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

    summary = reswitch_stalled(store, client, _NOW, event_bus=bus)

    assert summary == ReswitchSummary(checked=1, reswitched=1)
    assert [e.reason for e in seen] == ["dead_swarm"]


def test_healthy_download_is_left_untouched(store: ConcreteAcquireStore) -> None:
    """A progressing torrent is never switched (no requeue, no delete, no event)."""
    rowid = _grab_row(store, "cafef00d")
    client = _FakeClient([_torrent("cafef00d", state="downloading", progress=0.3)])
    bus, seen = _bus_capturing()

    summary = reswitch_stalled(store, client, _NOW, event_bus=bus)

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

    summary = reswitch_stalled(store, client, _NOW, event_bus=bus)

    assert summary == ReswitchSummary(checked=0, reswitched=0)
    assert seen == []


def test_client_unavailable_is_a_fail_soft_no_op(store: ConcreteAcquireStore) -> None:
    """get_by_hashes raising ⇒ no crash, nothing changes."""
    rowid = _grab_row(store, "deadbeef")

    class _Boom:
        def get_by_hashes(self, hashes: set[str]) -> list[TorrentItem]:
            raise RuntimeError("unreachable")

        def get_all_hashes(self) -> set[str]:
            raise RuntimeError("unreachable")

        def delete(self, hash: str, *, delete_files: bool = False) -> None:  # noqa: A002
            raise AssertionError("must not be reached")

    bus, seen = _bus_capturing()
    summary = reswitch_stalled(store, _Boom(), _NOW, event_bus=bus)

    assert summary == ReswitchSummary(checked=0, reswitched=0)
    assert store.wanted.get(rowid).status == "grabbed"  # type: ignore[union-attr]
    assert seen == []


def test_delete_failure_still_requeues_and_emits(store: ConcreteAcquireStore) -> None:
    """A delete that raises must not undo the requeue (recorded first) nor the event."""
    rowid = _grab_row(store, "deadbeef")
    client = _FakeClient([_torrent("deadbeef", swarm_seeds=0)], delete_raises=True)
    bus, seen = _bus_capturing()

    summary = reswitch_stalled(store, client, _NOW, event_bus=bus)

    assert summary == ReswitchSummary(checked=1, reswitched=1)
    row = store.wanted.get(rowid)
    assert row is not None and row.status == "pending"
    assert row.tried_hashes == ("deadbeef",)
    assert len(seen) == 1


def test_broken_torrent_reason_is_broken(store: ConcreteAcquireStore) -> None:
    """An errored torrent, still broken a full deadline after its first reading, switches with reason 'broken'."""
    _grab_row(store, "deadbeef")
    client = _FakeClient([_torrent("deadbeef", state="error", error_reason="boom", swarm_seeds=5)])
    bus, seen = _bus_capturing()

    reswitch_stalled(store, client, _NOW, event_bus=bus)  # first reading: marked, not switched (W1)
    reswitch_stalled(store, client, _NOW + DEFAULT_DEAD_AFTER_S + 1, event_bus=bus)

    assert len(seen) == 1 and seen[0].reason == "broken"


# ---------------------------------------------------------------------------
# v0 never-lose, wave 2: nothing is replaced or deleted on a guess.
# ---------------------------------------------------------------------------


def test_lone_broken_grab_is_kept_when_the_connection_is_not_read_connected(store: ConcreteAcquireStore) -> None:
    """A lone broken grab switches only on a ``connected`` reading of that same pass; any other keeps it."""
    for connection in ("disconnected", "firewalled", "", None):
        rowid = _grab_row(store, f"b{len(str(connection))}0000", tvdb_id=100 + len(str(connection)))
        info_hash = f"b{len(str(connection))}0000"
        client = _FakeClient(
            # A dead swarm, the one grab that switches on one reading (W1): only the connection keeps it.
            [_torrent(info_hash, state="error", error_reason="boom", swarm_seeds=0)],
            connection=connection,
        )
        bus, seen = _bus_capturing()

        summary = reswitch_stalled(store, client, _NOW, event_bus=bus)

        assert summary.reswitched == 0 and summary.withheld == "client_not_connected", connection
        row = store.wanted.get(rowid)
        assert row is not None and row.status == "grabbed" and row.tried_hashes == ()
        assert client.deleted == [] and seen == []
        store.wanted.set_status(rowid, "done")  # out of the next loop's way


def test_client_without_a_connection_reading_switches_nothing(store: ConcreteAcquireStore) -> None:
    """A client that cannot say its connection (no ``connection_status``) replaces and deletes nothing."""
    rowid = _grab_row(store, "deadbeef")

    class _Mute:
        def get_by_hashes(self, hashes: set[str]) -> list[TorrentItem]:
            return [_torrent("deadbeef", swarm_seeds=0)]

        def get_all_hashes(self) -> set[str]:
            return {"deadbeef"}

        def delete(self, hash: str, *, delete_files: bool = False) -> None:  # noqa: A002
            raise AssertionError("must not be reached")

    summary = reswitch_stalled(store, _Mute(), _NOW, event_bus=EventBus())

    assert store.wanted.get(rowid).status == "grabbed"  # type: ignore[union-attr]
    assert summary.withheld == "client_not_connected"


def test_several_grabs_stalled_together_are_none_switched(store: ConcreteAcquireStore) -> None:
    """Two incomplete grabs that would all be switched together speak of a cut: none is (RS-3)."""
    first = _grab_row(store, "dead0001", tvdb_id=1)
    second = _grab_row(store, "dead0002", tvdb_id=2)
    client = _FakeClient([_torrent("dead0001", swarm_seeds=0), _torrent("dead0002", swarm_seeds=0)])
    bus, seen = _bus_capturing()

    summary = reswitch_stalled(store, client, _NOW, event_bus=bus)

    assert summary.reswitched == 0 and summary.withheld == "all_stalled"
    assert store.wanted.get(first).status == "grabbed"  # type: ignore[union-attr]
    assert store.wanted.get(second).status == "grabbed"  # type: ignore[union-attr]
    assert client.deleted == [] and seen == []


def test_one_dead_among_a_healthy_grab_is_still_switched(store: ConcreteAcquireStore) -> None:
    """One dead grab beside a progressing one keeps today's rule: it alone is switched."""
    _grab_row(store, "dead0001", tvdb_id=1)
    _grab_row(store, "live0002", tvdb_id=2)
    client = _FakeClient([_torrent("dead0001", swarm_seeds=0), _torrent("live0002", state="downloading", progress=0.4)])

    summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus())

    assert summary.reswitched == 1 and client.deleted == ["dead0001"]


def _deadline_torrent(info_hash: str) -> TorrentItem:
    """A torrent stalled with a live swarm, grabbed long past the deadline (only the deadline could switch it)."""
    return _torrent(info_hash, swarm_seeds=3, progress=0.2, added_on_ts=_NOW - 10 * DEFAULT_DEAD_AFTER_S)


def test_end_of_a_cut_deletes_nothing(store: ConcreteAcquireStore) -> None:
    """A grab read stalled for the first time, however old, is not switched: the stall has not lasted.

    The first connected pass after a cut reads every torrent stalled; on origin/prod the age since the grab
    switched it at once, with its files.
    """
    rowid = _grab_row(store, "cut00001")
    client = _FakeClient([_deadline_torrent("cut00001")])

    summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus())

    assert summary.reswitched == 0 and client.deleted == []
    assert store.wanted.get(rowid).status == "grabbed"  # type: ignore[union-attr]


def test_a_stall_that_lasted_a_full_deadline_is_switched(store: ConcreteAcquireStore) -> None:
    """The same grab still stalled, with no progress, a full deadline after its first stalled reading switches."""
    _grab_row(store, "cut00001")
    client = _FakeClient([_deadline_torrent("cut00001")])

    reswitch_stalled(store, client, _NOW, event_bus=EventBus())
    early = reswitch_stalled(store, client, _NOW + DEFAULT_DEAD_AFTER_S - 1, event_bus=EventBus())
    late = reswitch_stalled(store, client, _NOW + DEFAULT_DEAD_AFTER_S + 1, event_bus=EventBus())

    assert (early.reswitched, late.reswitched) == (0, 1)
    assert client.deleted == ["cut00001"]


@pytest.mark.parametrize("state", ["stalledDL", "metaDL"])
def test_a_complete_grab_in_a_stalled_state_is_never_switched(store: ConcreteAcquireStore, state: str) -> None:
    """A grab read complete is healthy whatever its state: a full deadline later, nothing deleted nor burnt (F1)."""
    rowid = _grab_row(store, "d0ne0001")
    complete = _torrent(
        "d0ne0001", state=state, swarm_seeds=0, progress=1.0, added_on_ts=_NOW - 10 * DEFAULT_DEAD_AFTER_S
    )
    client = _FakeClient([complete])

    first = reswitch_stalled(store, client, _NOW, event_bus=EventBus())
    later = reswitch_stalled(store, client, _NOW + DEFAULT_DEAD_AFTER_S + 1, event_bus=EventBus())

    assert (first.reswitched, later.reswitched) == (0, 0)
    assert client.deleted == [] and client.files_deleted == []
    row = store.wanted.get(rowid)
    assert row is not None and row.status == "grabbed" and row.tried_hashes == ()


def test_a_withheld_pass_restarts_the_stall_clock(store: ConcreteAcquireStore) -> None:
    """A pass withheld for the connection dates the mark again: the deadline counts from it (ruling D)."""
    _grab_row(store, "cut00001")
    reswitch_stalled(store, _FakeClient([_deadline_torrent("cut00001")]), _NOW, event_bus=EventBus())
    cut = _NOW + DEFAULT_DEAD_AFTER_S + 1
    withheld = reswitch_stalled(
        store, _FakeClient([_deadline_torrent("cut00001")], connection="disconnected"), cut, event_bus=EventBus()
    )
    client = _FakeClient([_deadline_torrent("cut00001")])

    back = reswitch_stalled(store, client, cut + 60, event_bus=EventBus())
    later = reswitch_stalled(store, client, cut + DEFAULT_DEAD_AFTER_S + 1, event_bus=EventBus())

    assert (back.reswitched, later.reswitched) == (0, 1)
    assert withheld.withheld == "client_not_connected"


def test_progress_restarts_the_stall_clock(store: ConcreteAcquireStore) -> None:
    """A grab that progressed between two stalled readings has not stalled since the first one."""
    _grab_row(store, "slow0001")
    reswitch_stalled(store, _FakeClient([_deadline_torrent("slow0001")]), _NOW, event_bus=EventBus())
    moved = _torrent("slow0001", swarm_seeds=3, progress=0.3, added_on_ts=_NOW - 10 * DEFAULT_DEAD_AFTER_S)
    client = _FakeClient([moved])

    summary = reswitch_stalled(store, client, _NOW + DEFAULT_DEAD_AFTER_S + 1, event_bus=EventBus())

    assert summary.reswitched == 0 and client.deleted == []


@pytest.mark.parametrize("theirs", ["Show/Show.S03E09.mkv", "Show", "Show/Show.S03E09.mkv/inner"])
def test_files_another_entry_holds_are_kept(tmp_path: Path, store: ConcreteAcquireStore, theirs: str) -> None:
    """A foreign entry of the whole client on the same content, around it or inside it keeps the files (row 667)."""
    _grab_row(store, "deadbeef")
    client = _FakeClient(
        [_torrent("deadbeef", swarm_seeds=0, content_path=tmp_path / "Show/Show.S03E09.mkv")],
        others=[
            _torrent("f0reign1", state="uploading", progress=1.0, content_path=tmp_path / theirs),
        ],
    )

    summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus())

    assert summary.reswitched == 1
    assert client.deleted == ["deadbeef"] and client.files_deleted == []


def test_files_are_kept_when_another_entry_has_no_content_path(tmp_path: Path, store: ConcreteAcquireStore) -> None:
    """Another entry with no content path may sit on the same files: its sharing is unread, the files are kept."""
    _grab_row(store, "deadbeef")
    client = _FakeClient(
        [_torrent("deadbeef", swarm_seeds=0, content_path=tmp_path / "Show/Show.S03E09.mkv")],
        others=[_torrent("n0path00", state="uploading", progress=1.0)],
    )

    summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus())

    assert summary.reswitched == 1
    assert client.deleted == ["deadbeef"] and client.files_deleted == []


@pytest.mark.parametrize("theirs", ["show/show.s03e09.mkv", "SHOW", "show/SHOW.S03E09.MKV/inner"])
def test_files_are_kept_when_another_entry_differs_only_by_case(
    tmp_path: Path, store: ConcreteAcquireStore, theirs: str
) -> None:
    """The disks are case-insensitive: a path differing only by case is the same file, so the files are kept."""
    _grab_row(store, "deadbeef")
    client = _FakeClient(
        [_torrent("deadbeef", swarm_seeds=0, content_path=tmp_path / "Show/Show.S03E09.mkv")],
        others=[_torrent("f0reign1", state="uploading", progress=1.0, content_path=tmp_path / theirs)],
    )

    summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus())

    assert summary.reswitched == 1
    assert client.deleted == ["deadbeef"] and client.files_deleted == []


def test_files_no_other_entry_holds_go_with_the_dead_torrent(tmp_path: Path, store: ConcreteAcquireStore) -> None:
    """With the whole client read and nothing else on its content, the dead torrent's files go (today's rule)."""
    _grab_row(store, "deadbeef")
    client = _FakeClient(
        [_torrent("deadbeef", swarm_seeds=0, content_path=tmp_path / "a.mkv")],
        others=[_torrent("f0reign1", state="uploading", progress=1.0, content_path=tmp_path / "b.mkv")],
    )

    reswitch_stalled(store, client, _NOW, event_bus=EventBus())

    assert client.files_deleted == ["deadbeef"]


def test_a_torrent_with_no_content_path_keeps_its_files(store: ConcreteAcquireStore) -> None:
    """No content path, nothing to compare: the torrent is switched, its files kept."""
    _grab_row(store, "deadbeef")
    client = _FakeClient([_torrent("deadbeef", swarm_seeds=0)])

    reswitch_stalled(store, client, _NOW, event_bus=EventBus())

    assert client.deleted == ["deadbeef"] and client.files_deleted == []


def test_a_whole_listing_that_fails_switches_nothing(tmp_path: Path, store: ConcreteAcquireStore) -> None:
    """The sharing cannot be read: nothing is requeued, removed or deleted (orchestrator condition ii)."""
    rowid = _grab_row(store, "deadbeef")
    client = _FakeClient([_torrent("deadbeef", swarm_seeds=0, content_path=tmp_path / "a.mkv")], listing_raises=True)

    summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus())

    assert store.wanted.get(rowid).status == "grabbed"  # type: ignore[union-attr]
    assert client.deleted == []
    assert summary.reswitched == 0 and summary.withheld == "listing_failed"


def test_unreadable_stall_marks_switch_nothing(store: ConcreteAcquireStore, monkeypatch: pytest.MonkeyPatch) -> None:
    """A ``watch_state`` that cannot be read is no reading: nothing is requeued or deleted (condition ii)."""
    rowid = _grab_row(store, "deadbeef")

    def _boom(prefix: str) -> dict[str, float]:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(store.watch, "get_marks", _boom, raising=False)
    client = _FakeClient([_torrent("deadbeef", swarm_seeds=0)])

    summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus())

    assert store.wanted.get(rowid).status == "grabbed"  # type: ignore[union-attr]
    assert client.deleted == [] and summary.withheld == "marks_unreadable"


def test_unwritable_stall_marks_switch_nothing(store: ConcreteAcquireStore, monkeypatch: pytest.MonkeyPatch) -> None:
    """A mark that cannot be written is no reading either: nothing is requeued or deleted (condition ii)."""
    rowid = _grab_row(store, "deadbeef")

    def _boom(prefix: str, values: dict[str, float], *, delete: object = frozenset()) -> None:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(store.watch, "set_marks", _boom, raising=False)
    client = _FakeClient([_torrent("deadbeef", swarm_seeds=0)])

    summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus())

    assert store.wanted.get(rowid).status == "grabbed"  # type: ignore[union-attr]
    assert client.deleted == [] and summary.withheld == "marks_unreadable"


def test_a_grab_that_moved_again_loses_its_mark(store: ConcreteAcquireStore) -> None:
    """A grab read downloading again drops its stall mark: a later stall counts from its own first reading."""
    _grab_row(store, "slow0001")
    reswitch_stalled(store, _FakeClient([_deadline_torrent("slow0001")]), _NOW, event_bus=EventBus())
    running = _torrent("slow0001", state="downloading", progress=0.2, added_on_ts=_NOW - 10 * DEFAULT_DEAD_AFTER_S)
    reswitch_stalled(store, _FakeClient([running]), _NOW + 60, event_bus=EventBus())
    client = _FakeClient([_deadline_torrent("slow0001")])

    again = reswitch_stalled(store, client, _NOW + DEFAULT_DEAD_AFTER_S + 1, event_bus=EventBus())

    assert again.reswitched == 0 and client.deleted == []


# ---------------------------------------------------------------------------
# v0 never-lose, wave 3: a broken torrent takes the stalled guard (W1); a whole listing without the dead
# torrent itself is no reading of who shares its files (W2).
# ---------------------------------------------------------------------------


def test_a_lone_broken_grab_is_not_switched_on_one_reading(store: ConcreteAcquireStore) -> None:
    """A broken incomplete grab read once, alone among the grabs, is kept: one reading is no lasting stall (W1).

    On origin/prod the mark rule applied only to the deadline reason, and the shared-cause gate needs two
    incomplete grabs: a lone broken grab switched, its files with it, on the first pass that read it.
    """
    rowid = _grab_row(store, "br0ken01")
    client = _FakeClient([_torrent("br0ken01", state="error", error_reason="boom", swarm_seeds=5, progress=0.3)])
    bus, seen = _bus_capturing()

    summary = reswitch_stalled(store, client, _NOW, event_bus=bus)

    assert summary.reswitched == 0 and client.deleted == [] and seen == []
    assert store.wanted.get(rowid).status == "grabbed"  # type: ignore[union-attr]


def test_a_broken_grab_switches_once_broken_a_full_deadline_without_progress(store: ConcreteAcquireStore) -> None:
    """The same broken grab, still broken with no progress a full deadline after its first reading, switches (W1)."""
    _grab_row(store, "br0ken01")
    client = _FakeClient([_torrent("br0ken01", state="error", error_reason="boom", swarm_seeds=5, progress=0.3)])
    bus, seen = _bus_capturing()

    first = reswitch_stalled(store, client, _NOW, event_bus=bus)
    early = reswitch_stalled(store, client, _NOW + DEFAULT_DEAD_AFTER_S - 1, event_bus=bus)
    late = reswitch_stalled(store, client, _NOW + DEFAULT_DEAD_AFTER_S + 1, event_bus=bus)

    assert (first.reswitched, early.reswitched, late.reswitched) == (0, 0, 1)
    assert client.deleted == ["br0ken01"] and [e.reason for e in seen] == ["broken"]


def test_a_dead_swarm_still_switches_on_one_reading(store: ConcreteAcquireStore) -> None:
    """Only a dead swarm (progress 0, no seed, old enough) switches on the first reading (W1)."""
    _grab_row(store, "deadbeef")
    client = _FakeClient([_torrent("deadbeef", state="error", error_reason="boom", swarm_seeds=0)])

    summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus())

    assert summary.reswitched == 1 and client.deleted == ["deadbeef"]


def test_a_whole_listing_without_the_dead_torrent_keeps_its_files(tmp_path: Path, store: ConcreteAcquireStore) -> None:
    """A whole listing that does not hold the dead torrent itself (empty included) is no reading: files kept (W2).

    On origin/prod an empty listing meant « no other entry holds them » and the files went with the torrent.
    """
    for whole in ([], [_torrent("f0reign1", state="uploading", progress=1.0, content_path=tmp_path / "b.mkv")]):
        info_hash = f"dead{len(whole):04d}"
        rowid = _grab_row(store, info_hash, tvdb_id=500 + len(whole))
        client = _FakeClient([_torrent(info_hash, swarm_seeds=0, content_path=tmp_path / "a.mkv")])
        client.list_whole = lambda whole=whole: list(whole)  # type: ignore[attr-defined]

        summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus())

        assert summary.reswitched == 1 and client.deleted == [info_hash], whole
        assert client.files_deleted == [], whole
        store.wanted.set_status(rowid, "done")  # out of the next loop's way


def test_a_broken_grab_with_progress_and_no_seed_is_not_switched_on_one_reading(store: ConcreteAcquireStore) -> None:
    """A broken grab 30 % done with no seed is no dead swarm: one reading only marks it (W1, correction 1)."""
    _grab_row(store, "br0ken30")
    client = _FakeClient([_torrent("br0ken30", state="error", error_reason="boom", swarm_seeds=0, progress=0.3)])

    summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus())

    assert summary.reswitched == 0 and client.deleted == []


def test_a_young_broken_grab_with_no_progress_nor_seed_is_not_switched_on_one_reading(
    store: ConcreteAcquireStore,
) -> None:
    """A broken 0 % grab with no seed younger than the dead-swarm grace is no dead swarm yet (W1, correction 1)."""
    _grab_row(store, "y0ung001")
    client = _FakeClient(
        [
            _torrent(
                "y0ung001",
                state="error",
                error_reason="boom",
                swarm_seeds=0,
                added_on_ts=_NOW - DEAD_SWARM_MIN_AGE_S + 60,
            )
        ]
    )

    summary = reswitch_stalled(store, client, _NOW, event_bus=EventBus())

    assert summary.reswitched == 0 and client.deleted == []
