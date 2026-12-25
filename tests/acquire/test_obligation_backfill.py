"""Tests for the back-fill of the seed obligations no writer recorded (row 873).

A torrent the grab could not record (its tracker's economy block written after the grab), or whose
folder the scrape renamed so the dispatch matched nothing, seeds with no ``seed_obligation`` row. Each
sweep pass writes it (:func:`~personalscraper.acquire.obligation_backfill.backfill_obligations`), and
the delete authority reads it. Fake client, real store over a tmp ``acquire.db``; invented media and
trackers only.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.acquire import obligation_backfill
from personalscraper.acquire.delete_authority import DeleteAuthority, build_delete_authority
from personalscraper.acquire.domain import SeedObligation
from personalscraper.acquire.entry_tracker import EntryTracker
from personalscraper.acquire.events import SeedObligationBreached
from personalscraper.acquire.obligation_backfill import UNRESOLVED_TRACKER
from personalscraper.acquire.obligations import DEFAULT_SEED_RULE, ObligationSweepReport, sweep_obligations
from personalscraper.acquire.service import AcquisitionService
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api.torrent._base import TorrentErrorCode, TorrentItem
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.api_config import (
    TorrentScope,
    TrackerConfig,
    TrackerEconomyConfig,
    TrackerProviderConfig,
)
from personalscraper.core.delete_permit import ALLOW
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef

_NOW = 1_800_000_000
_ADDED = datetime.fromtimestamp(_NOW - 7_200)
_FLOOR_S = 432_000
#: The tracker that declares its economy (five days of seeding).
_OWED = "nebula"
#: The tracker configured with no economy block: its rules are not written.
_BARE = "quasar"
_ECONOMY = TrackerEconomyConfig(target_ratio=1.0, min_ratio=0.8, min_seed_time=_FLOOR_S)
_ECONOMIES = {_OWED: _ECONOMY}
_CATEGORY = "mine"
_SCOPE = TorrentScope(category=_CATEGORY, download_root=Path("/srv/invented"))


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """Yield a real lazy acquire store on a temp acquire.db, closed afterwards."""
    s = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield s
    finally:
        s.close()


@pytest.fixture(autouse=True)
def _fresh_warnings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Give each test a process with no hash warned about yet."""
    monkeypatch.setattr(obligation_backfill, "_warned", set())


def _resolver() -> EntryTracker:
    """The tracker resolver of a configuration naming both trackers, only one with an economy."""
    providers = {
        _OWED: TrackerProviderConfig(enabled=True, economy=_ECONOMY),
        _BARE: TrackerProviderConfig(enabled=True),
    }
    return EntryTracker(SimpleNamespace(tracker=TrackerConfig(providers=providers)))  # type: ignore[arg-type]


def _held(
    info_hash: str,
    *,
    tags: list[str] | None = None,
    added_on: datetime | None = _ADDED,
    name: str = "Invented.Film.2031.MULTi.1080p",
    category: str | None = _CATEGORY,
) -> TorrentItem:
    """A completed torrent as the client lists it, released under a name no library folder bears."""
    return TorrentItem(
        hash=info_hash,
        name=name,
        size_bytes=1_000,
        progress=1.0,
        state="uploading",
        category=category,
        tags=[_OWED] if tags is None else tags,
        added_on=added_on,
    )


class FakeClient:
    """A torrent client answering both listings from a fixed list, either one able to raise."""

    def __init__(
        self,
        items: list[TorrentItem] | None = None,
        *,
        completed_error: Exception | None = None,
        by_hash_error: Exception | None = None,
    ) -> None:
        """Store the canned torrents and the errors to raise.

        Args:
            items: The torrents the client holds.
            completed_error: When set, ``get_completed`` raises it.
            by_hash_error: When set, ``get_by_hashes`` raises it.
        """
        self.items = items or []
        self.completed_error = completed_error
        self.by_hash_error = by_hash_error

    def get_completed(self) -> list[TorrentItem]:
        """Return the held torrents, or raise the configured error."""
        if self.completed_error is not None:
            raise self.completed_error
        return list(self.items)

    def get_by_hashes(self, hashes: set[str]) -> list[TorrentItem]:
        """Return the held torrents among *hashes*, or raise the configured error."""
        if self.by_hash_error is not None:
            raise self.by_hash_error
        return [i for i in self.items if i.hash.lower() in {h.lower() for h in hashes}]


def _sweep(store: ConcreteAcquireStore, client: FakeClient, now: int = _NOW) -> ObligationSweepReport:
    """Run one sweep pass with the back-fill on, scoped to this instance's category."""
    return sweep_obligations(
        store,  # type: ignore[arg-type]
        client,  # type: ignore[arg-type]
        now=now,
        rule=DEFAULT_SEED_RULE,
        event_bus=EventBus(),
        confirm_absent_after_s=1800,
        scope=_SCOPE,
        economies=_ECONOMIES,
        tracker_of=_resolver().of,
    )


def _filed(store: ConcreteAcquireStore, info_hash: str, folder: Path) -> None:
    """Record in the provenance a torrent grabbed, then filed into *folder*."""
    store.provenance.upsert_grab(info_hash, followed_id=None, media_ref=MediaRef(tmdb_id=1), kind="movie", grabbed_at=7)
    store.provenance.set_dispatch(info_hash, dispatch_path=str(folder), dispatched_at=9)


def _rows(store: ConcreteAcquireStore) -> list[sqlite3.Row]:
    """Read every seed_obligation row back."""
    conn = sqlite3.connect(store._db_path)
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute("SELECT * FROM seed_obligation ORDER BY id").fetchall()
    finally:
        conn.close()


def _library_folder(tmp_path: Path, title: str = "Invented Film (2031)") -> Path:
    """Create a filed library folder holding one file, and return it."""
    folder = tmp_path / "library" / title
    folder.mkdir(parents=True)
    (folder / "film.mkv").write_bytes(b"x")
    return folder


# ═══════════════════════════════════════════════════════════════════════════
# Held torrents: the row written
# ═══════════════════════════════════════════════════════════════════════════


def test_a_torrent_grabbed_before_its_trackers_economy_gets_its_row_from_the_sweep(
    store: ConcreteAcquireStore,
) -> None:
    """Cause (i): no row; the economy written since. The pass writes it from the client's facts, unmet."""
    report = _sweep(store, FakeClient([_held("aaaa1111")]))

    [row] = _rows(store)
    assert (row["info_hash"], row["source_tracker"], row["added_at"]) == ("aaaa1111", _OWED, int(_ADDED.timestamp()))
    assert (row["min_seed_time_s"], row["min_ratio"], row["seed_rule"]) == (_FLOOR_S, 0.8, "time_or_ratio")
    assert (row["dispatched_path"], row["satisfied_at"], row["released_at"]) == (None, None, None)
    assert (report.backfilled, report.written_absent, report.backfill_skipped, report.backfill_error) == (
        1,
        0,
        0,
        False,
    )


def test_a_film_renamed_by_the_scrape_gets_its_row_with_the_folder_it_was_filed_into(
    store: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """Cause (ii): the release name matched no folder; the provenance knows the hash. The row takes the folder."""
    folder = _library_folder(tmp_path)
    _filed(store, "bbbb2222", folder)

    _sweep(store, FakeClient([_held("bbbb2222")]))

    assert [row["dispatched_path"] for row in _rows(store)] == [str(folder)]
    decision = build_delete_authority(store=store, economy=_ECONOMIES, event_bus=EventBus()).may_delete(folder)
    assert decision is not ALLOW
    assert decision.owed_until == int(_ADDED.timestamp()) + _FLOOR_S  # type: ignore[union-attr]
    assert decision.state_unrecorded is False  # type: ignore[union-attr]


def test_each_pack_of_a_show_folder_gets_its_own_row_with_the_show_folder(
    store: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """Two season packs merged into one show folder: two rows, both naming the folder."""
    folder = _library_folder(tmp_path, "Invented Show (2030)")
    for info_hash in ("cccc0001", "cccc0002"):
        _filed(store, info_hash, folder)

    report = _sweep(store, FakeClient([_held("cccc0001"), _held("cccc0002")]))

    assert sorted((r["info_hash"], r["dispatched_path"]) for r in _rows(store)) == [
        ("cccc0001", str(folder)),
        ("cccc0002", str(folder)),
    ]
    assert report.backfilled == 2


def test_two_passes_write_one_row(store: ConcreteAcquireStore) -> None:
    """The second pass finds the row the first wrote: nothing more."""
    client = FakeClient([_held("dddd3333")])

    _sweep(store, client)
    second = _sweep(store, client, now=_NOW + 600)

    assert len(_rows(store)) == 1
    assert second.backfilled == 0


def test_a_tracker_with_no_economy_gets_an_unknown_row_that_keeps_the_folder_naming_it(
    store: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """Rules not written: a row whose rule is ``unknown``, which nothing meets; the permit names the tracker."""
    folder = _library_folder(tmp_path)
    _filed(store, "eeee4444", folder)

    _sweep(store, FakeClient([_held("eeee4444", tags=[_BARE])]))

    [row] = _rows(store)
    assert (row["source_tracker"], row["seed_rule"], row["min_seed_time_s"], row["min_ratio"]) == (
        _BARE,
        "unknown",
        0,
        0.0,
    )
    decision = build_delete_authority(store=store, economy=_ECONOMIES, event_bus=EventBus()).may_delete(folder)
    assert decision is not ALLOW
    assert decision.rules_unwritten_tracker == _BARE  # type: ignore[union-attr]


# ═══════════════════════════════════════════════════════════════════════════
# Held torrents: nothing written
# ═══════════════════════════════════════════════════════════════════════════


def test_a_cross_seed_entry_gets_no_row_from_the_back_fill(store: ConcreteAcquireStore) -> None:
    """Its own writer records a cross-seed entry: the back-fill leaves it."""
    store.cross_seed_pairs.write_outcome("origin01", _OWED, state="active", at=1.0, via="search", entry_hash="ffff5555")

    report = _sweep(store, FakeClient([_held("ffff5555")]))

    assert _rows(store) == []
    assert report.backfilled == 0


def test_the_torrent_of_an_open_publication_gets_no_row_from_the_back_fill(store: ConcreteAcquireStore) -> None:
    """A publication keeps its origin's files by its own rule: the back-fill leaves the origin."""
    assert store.publications.prepare(
        "abab6666", _OWED, title="Invented.Release", sheet_digest="digest", asked_by="account-1", at=1.0
    )

    _sweep(store, FakeClient([_held("abab6666")]))

    assert _rows(store) == []


@pytest.mark.parametrize(
    ("released_at", "written"),
    [(int(_ADDED.timestamp()) + 60, False), (int(_ADDED.timestamp()) - 60, True)],
    ids=["released_in_this_life", "released_in_an_earlier_life"],
)
def test_a_row_released_in_this_life_stands_for_the_torrent(
    store: ConcreteAcquireStore, released_at: int, written: bool
) -> None:
    """Released after the torrent was added: nothing more is owed. Released before: a new seed, a new row."""
    row_id = store.seed.add(
        SeedObligation(
            info_hash="acac7777", source_tracker=_OWED, min_seed_time_s=1, min_ratio=0.0, added_at=1, satisfied_at=2
        )
    )
    store.seed.release(row_id, released_at, "removedHere")

    _sweep(store, FakeClient([_held("acac7777")]))

    assert len(_rows(store)) == (2 if written else 1)


@pytest.mark.parametrize(
    ("item", "reason"),
    [(_held("adad8888", tags=[]), "tracker-unresolved"), (_held("adad8888", added_on=None), "no-added-on")],
    ids=["tracker_unresolved", "no_added_on"],
)
def test_a_torrent_with_no_row_possible_is_counted_and_warned_once(
    store: ConcreteAcquireStore, caplog: pytest.LogCaptureFixture, item: TorrentItem, reason: str
) -> None:
    """No tracker or no add time: no row, one WARNING over two passes, counted at each pass."""
    caplog.set_level(logging.WARNING)
    client = FakeClient([item])

    first = _sweep(store, client)
    second = _sweep(store, client, now=_NOW + 600)

    assert _rows(store) == []
    assert (first.backfill_skipped, second.backfill_skipped) == (1, 1)
    assert caplog.text.count("acquire.obligation_backfill.no_row") == 1
    assert reason in caplog.text


# ═══════════════════════════════════════════════════════════════════════════
# Filed torrents gone from the client: the absent row
# ═══════════════════════════════════════════════════════════════════════════


def test_a_filed_torrent_both_listings_answered_without_gets_an_absent_unknown_row(
    store: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """Filed, no row, gone: an ``unknown`` row naming no tracker, already absent; the folder kept as unrecorded."""
    folder = _library_folder(tmp_path)
    _filed(store, "aeae9999", folder)

    report = _sweep(store, FakeClient([]))

    [row] = _rows(store)
    assert (row["source_tracker"], row["seed_rule"], row["absent_since"], row["added_at"]) == (
        UNRESOLVED_TRACKER,
        "unknown",
        _NOW,
        7,
    )
    assert row["dispatched_path"] == str(folder)
    assert report.written_absent == 1
    decision = build_delete_authority(store=store, economy=_ECONOMIES, event_bus=EventBus()).may_delete(folder)
    assert decision is not ALLOW
    assert decision.state_unrecorded is True  # type: ignore[union-attr]


@pytest.mark.parametrize(
    "client",
    [
        FakeClient([], completed_error=RuntimeError("unreachable")),
        FakeClient([], by_hash_error=RuntimeError("listing failed")),
        FakeClient([_held("aeae9999", category="theirs")]),
        FakeClient([_held("aeae9999")]),
    ],
    ids=["completed_listing_failed", "by_hash_listing_failed", "held_in_another_category", "held_here"],
)
def test_no_absent_row_unless_both_listings_answered_without_the_hash(
    store: ConcreteAcquireStore, tmp_path: Path, client: FakeClient
) -> None:
    """Unanswered is not absent, and a torrent another instance holds, or this one, is not gone."""
    _filed(store, "aeae9999", _library_folder(tmp_path))

    report = _sweep(store, client)

    assert [row["absent_since"] for row in _rows(store)] in ([], [None])
    assert report.written_absent == 0


def test_an_absent_row_is_released_after_the_confirmation_window_and_the_folder_may_go(
    store: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """Gone for 1800 s: the sweep releases the absent row, and nothing holds the folder for a torrent nobody seeds."""
    folder = _library_folder(tmp_path)
    _filed(store, "afaf0000", folder)
    client = FakeClient([])
    auth = build_delete_authority(store=store, economy=_ECONOMIES, event_bus=EventBus())

    _sweep(store, client)
    assert auth.may_delete(folder) is not ALLOW
    _sweep(store, client, now=_NOW + 1_799)
    assert auth.may_delete(folder) is not ALLOW
    _sweep(store, client, now=_NOW + 1_800)

    assert auth.may_delete(folder) is ALLOW


# ═══════════════════════════════════════════════════════════════════════════
# Fail-soft, and one row per hash
# ═══════════════════════════════════════════════════════════════════════════


def test_a_back_fill_that_fails_leaves_the_sweep_marking_a_met_row(store: ConcreteAcquireStore) -> None:
    """The provenance read raises: logged and flagged, and the pass still judges the rows it holds."""
    store.seed.add(
        SeedObligation(info_hash="baba1111", source_tracker=_OWED, min_seed_time_s=_FLOOR_S, min_ratio=0.8, added_at=1)
    )
    met = _held("baba1111")
    # At its tracker's floor today, which binds (row 960): a looser written floor would be raised to it.
    met.seeding_time_s = _FLOOR_S

    with patch.object(store.seed, "unrecorded_dispatches", side_effect=sqlite3.OperationalError("database is locked")):
        report = _sweep(store, FakeClient([met]))

    assert report.backfill_error is True
    assert report.satisfied == 1
    assert _rows(store)[0]["satisfied_at"] == _NOW


def test_a_second_writer_finds_the_row_and_writes_none(store: ConcreteAcquireStore) -> None:
    """``add_if_absent`` checks and inserts under one writer lock: the second writer gets ``None``."""
    row = SeedObligation(info_hash="BCBC2222", source_tracker=_OWED, min_seed_time_s=1, min_ratio=0.0, added_at=1)

    first = store.seed.add_if_absent(row)
    second = store.seed.add_if_absent(SeedObligation(**{**row.__dict__, "info_hash": "bcbc2222"}))

    assert first is not None
    assert second is None
    assert len(_rows(store)) == 1


def test_two_connections_writing_one_hash_leave_one_active_row(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """Two processes' writers on one file: the second waits for the first's lock, then finds its row.

    The first writer is held between its check and its insert; the second, on its own connection, must
    neither see the file free nor insert: with the lock dropped it inserts at once and two rows stand.
    """
    other = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        assert other.seed.find_active_by_hash("cdcd6666") is None  # opens and migrates before the race
        checked, release = threading.Event(), threading.Event()
        real_add = store.seed.add

        def add_after_the_other_tried(obligation: SeedObligation) -> int:
            """Insert once the main thread has let the second writer try."""
            checked.set()
            assert release.wait(10)
            return real_add(obligation)

        row = SeedObligation(info_hash="cdcd6666", source_tracker=_OWED, min_seed_time_s=1, min_ratio=0.0, added_at=1)
        results: dict[str, int | None] = {}
        with patch.object(store.seed, "add", side_effect=add_after_the_other_tried):
            first = threading.Thread(target=lambda: results.update(first=store.seed.add_if_absent(row)))
            first.start()
            assert checked.wait(10)
            second = threading.Thread(target=lambda: results.update(second=other.seed.add_if_absent(row)))
            second.start()
            second.join(0.5)
            waited = second.is_alive()
            release.set()
            first.join(10)
            second.join(10)
    finally:
        other.close()

    assert waited, "the second writer went through while the first held its check"
    assert results["first"] is not None
    assert results["second"] is None
    assert len(_rows(store)) == 1


def test_the_dispatch_after_the_sweep_writes_no_second_row(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """The sweep wrote the held torrent's row; the dispatch of its folder then sets its path, adds no row."""
    item = _held("bdbd3333")
    client = FakeClient([item])
    _sweep(store, client)
    staging = tmp_path / "staging" / "Invented Film (2031)"
    staging.mkdir(parents=True)
    (staging / "film.mkv").write_bytes(b"x")
    store.provenance.upsert_grab(
        "bdbd3333", followed_id=None, media_ref=MediaRef(tmdb_id=1), kind="movie", grabbed_at=7
    )
    store.provenance.set_ingest("bdbd3333", ingest_path=str(staging), ingested_at=8)
    dest = tmp_path / "library" / "Invented Film (2031)"
    auth = DeleteAuthority(
        store=store,
        torrent_client=client,  # type: ignore[arg-type]
        economy=_ECONOMIES,
        scope=_SCOPE,
        event_bus=EventBus(),
        entry_tracker=_resolver(),
    )

    auth.record_dispatch(staging_source=staging, dispatched_dest=dest)

    assert [(r["info_hash"], r["dispatched_path"]) for r in _rows(store)] == [("bdbd3333", str(dest))]


class _SeedingClient(FakeClient):
    """A client that says every torrent it holds is seeding."""

    def is_seeding(self, item: TorrentItem) -> bool:
        """Say *item* seeds."""
        return True


def _recorded_meanwhile(store: ConcreteAcquireStore, info_hash: str) -> None:
    """Write the sweep's row for *info_hash*, then make the next writer's read miss it, as a race would."""
    store.seed.add(
        SeedObligation(info_hash=info_hash, source_tracker=_OWED, min_seed_time_s=1, min_ratio=0.0, added_at=1)
    )


def test_a_grab_that_reads_before_the_back_fill_writes_writes_no_second_row(store: ConcreteAcquireStore) -> None:
    """The grab-time writer read no row, the sweep then wrote one: the grab's insert finds it and adds none."""
    _recorded_meanwhile(store, "bebe4444")
    auth = DeleteAuthority(
        store=store,
        torrent_client=FakeClient([_held("bebe4444")]),  # type: ignore[arg-type]
        economy=_ECONOMIES,
        scope=_SCOPE,
        event_bus=EventBus(),
    )

    with patch.object(store.seed, "find_active_by_hash", return_value=None):
        assert auth.record_grab_obligation("bebe4444") is False

    assert len(_rows(store)) == 1


def test_the_grab_pass_after_the_back_fill_wrote_writes_no_second_row_and_announces_none(
    store: ConcreteAcquireStore,
) -> None:
    """A torrent complete at once: the back-fill recorded it first, the grab pass's writer adds no row, says nothing."""
    _recorded_meanwhile(store, "c0c07777")
    config = MagicMock()
    config.acquire = AcquireConfig()
    config.tracker = TrackerConfig(providers={_OWED: TrackerProviderConfig(enabled=True, economy=_ECONOMY)})
    bus = MagicMock()
    service = AcquisitionService(store=store, orchestrator=MagicMock(), event_bus=bus, config=config)

    with patch.object(store.seed, "find_active_by_hash", return_value=None):
        service._record_seed_obligation("c0c07777", _OWED)

    assert len(_rows(store)) == 1
    bus.emit.assert_not_called()


def test_a_dispatch_match_that_reads_before_the_back_fill_writes_files_the_one_row(
    store: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """The name+size match read no row, the sweep then wrote one: no second row, the one row takes the path."""
    _recorded_meanwhile(store, "bfbf5555")
    staging = tmp_path / "staging" / "Invented.Film.2031.MULTi.1080p"
    staging.mkdir(parents=True)
    (staging / "film.mkv").write_bytes(b"x" * 1_000)
    dest = tmp_path / "library" / "Invented Film (2031)"
    auth = DeleteAuthority(
        store=store,
        torrent_client=_SeedingClient([_held("bfbf5555")]),  # type: ignore[arg-type]
        economy=_ECONOMIES,
        scope=_SCOPE,
        event_bus=EventBus(),
    )

    with patch.object(store.seed, "find_active_by_hash", return_value=None):
        auth.record_dispatch(staging_source=staging, dispatched_dest=dest)

    assert [(r["info_hash"], r["dispatched_path"]) for r in _rows(store)] == [("bfbf5555", str(dest))]


# ═══════════════════════════════════════════════════════════════════════════
# The dispatch's writer: a held hash with no row
# ═══════════════════════════════════════════════════════════════════════════


def _dispatch(
    store: ConcreteAcquireStore, tmp_path: Path, items: list[TorrentItem], info_hash: str = "cdcd4444"
) -> Path:
    """Dispatch a renamed staging folder the provenance ties to *info_hash*; return its library destination."""
    staging = tmp_path / "staging" / "Invented Film (2031)"
    staging.mkdir(parents=True)
    (staging / "film.mkv").write_bytes(b"x")
    store.provenance.upsert_grab(info_hash, followed_id=None, media_ref=MediaRef(tmdb_id=1), kind="movie", grabbed_at=7)
    store.provenance.set_ingest(info_hash, ingest_path=str(staging), ingested_at=8)
    dest = tmp_path / "library" / "Invented Film (2031)"
    DeleteAuthority(
        store=store,
        torrent_client=FakeClient(items),  # type: ignore[arg-type]
        economy=_ECONOMIES,
        scope=_SCOPE,
        event_bus=EventBus(),
        entry_tracker=_resolver(),
    ).record_dispatch(staging_source=staging, dispatched_dest=dest)
    return dest


def test_the_dispatch_writes_the_row_of_a_held_torrent_no_writer_recorded(
    store: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """The name matched nothing; the provenance ties the folder to a held torrent with no row: its row, filed."""
    dest = _dispatch(store, tmp_path, [_held("cdcd4444")])

    assert [(r["info_hash"], r["source_tracker"], r["dispatched_path"]) for r in _rows(store)] == [
        ("cdcd4444", _OWED, str(dest))
    ]


@pytest.mark.parametrize(
    "items",
    [[], [_held("cdcd4444", category="theirs")], [_held("cdcd4444", tags=[])]],
    ids=["gone_from_the_client", "held_in_another_category", "tracker_unresolved"],
)
def test_the_dispatch_writes_no_row_for_a_torrent_it_cannot_read(
    store: ConcreteAcquireStore, tmp_path: Path, items: list[TorrentItem]
) -> None:
    """Gone, foreign or unresolved: no row; the provenance keeps the folder (the permit reads it unrecorded)."""
    dest = _dispatch(store, tmp_path, items)
    dest.mkdir(parents=True)

    assert _rows(store) == []
    decision = build_delete_authority(store=store, economy=_ECONOMIES, event_bus=EventBus()).may_delete(dest)
    assert decision.state_unrecorded is True  # type: ignore[union-attr]


def test_the_dispatch_writes_no_row_for_a_torrent_released_in_this_life(
    store: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """A row released after the torrent was added stands for it: the dispatch writes nothing."""
    row_id = store.seed.add(
        SeedObligation(
            info_hash="cdcd4444", source_tracker=_OWED, min_seed_time_s=1, min_ratio=0.0, added_at=1, satisfied_at=2
        )
    )
    store.seed.release(row_id, int(_ADDED.timestamp()) + 60, "removedHere")

    _dispatch(store, tmp_path, [_held("cdcd4444")])

    assert len(_rows(store)) == 1


# ═══════════════════════════════════════════════════════════════════════════
# Row 884: the supersede replaces a copy, not the seeded files
# ═══════════════════════════════════════════════════════════════════════════


class _FailingClient(FakeClient):
    """A client whose by-hash listing cannot answer."""

    def get_by_hashes(self, hashes: set[str]) -> list[TorrentItem]:
        """Raise, as an unreachable client does."""
        raise RuntimeError("unreachable")


@pytest.mark.parametrize(
    ("case", "breached"),
    [
        ("copy_replaced", False),
        ("content_inside_the_folder", True),
        ("missing_files", False),
        ("missing_files_inside_the_folder", True),
        ("client_error", False),
        ("gone_from_the_client", False),
        ("held_by_another_instance", False),
    ],
)
def test_the_supersede_breaches_only_a_row_whose_torrent_no_longer_seeds_its_own_files(
    store: ConcreteAcquireStore, tmp_path: Path, caplog: pytest.LogCaptureFixture, case: str, breached: bool
) -> None:
    """Re-filed over its own folder: only a torrent whose files the filing breaks has its row breached (row 1013).

    The library is a copy while seeding is owed. A torrent the client lists with its content in the folder,
    in error or not, is breached; one whose content is elsewhere, even in error, is not; one the client
    lists nowhere is not (the filing breaks nothing of a torrent that is not there, and one reading is no
    proof it is gone), and is logged; a client that cannot answer breaches nothing (unknown is never a breach).
    """
    folder = _library_folder(tmp_path)
    store.seed.add(
        SeedObligation(
            info_hash="cece5555",
            source_tracker=_OWED,
            min_seed_time_s=_FLOOR_S,
            min_ratio=0.8,
            added_at=_NOW,
            dispatched_path=str(folder),
        )
    )
    item = _held("cece5555")
    inside = case in {"content_inside_the_folder", "missing_files_inside_the_folder", "held_by_another_instance"}
    if case == "held_by_another_instance":
        item.category = "elsewhere"  # listed by the client, in another instance's category: not gone
    item.content_path = folder if inside else tmp_path / "downloads" / item.name
    if case.startswith("missing_files"):
        item.error_code = TorrentErrorCode.MISSING_FILES
    items = [] if case == "gone_from_the_client" else [item]
    client = _FailingClient(items) if case == "client_error" else FakeClient(items)
    auth = DeleteAuthority(
        store=store,
        torrent_client=client,  # type: ignore[arg-type]
        economy=_ECONOMIES,
        scope=_SCOPE,
        event_bus=EventBus(),
    )

    with caplog.at_level(logging.WARNING):
        auth.mark_breach(folder)

    assert (_rows(store)[0]["breached_at"] is not None) is breached
    assert ("acquire.mark_breach.torrent_unlisted" in caplog.text) is (case == "gone_from_the_client")


@pytest.mark.parametrize(
    ("client", "reason"), [("unreachable", "client-error"), ("none", "no-client"), ("store", "store-error")]
)
def test_a_client_that_does_not_answer_breaches_nothing_and_says_so(
    store: ConcreteAcquireStore, tmp_path: Path, caplog: pytest.LogCaptureFixture, client: str, reason: str
) -> None:
    """Row 1013: no answer from the client or the store read is unknown, never a breach: nothing stamped, logged."""
    folder = _library_folder(tmp_path)
    store.seed.add(
        SeedObligation(
            info_hash="cece5555",
            source_tracker=_OWED,
            min_seed_time_s=_FLOOR_S,
            min_ratio=0.8,
            added_at=_NOW,
            dispatched_path=str(folder),
        )
    )
    item = _held("cece5555")
    item.content_path = folder
    bus = EventBus()
    seen: list[SeedObligationBreached] = []
    bus.subscribe(SeedObligationBreached, seen.append)
    auth = DeleteAuthority(
        store=store,
        torrent_client={"unreachable": _FailingClient([item]), "none": None, "store": FakeClient([item])}[client],  # type: ignore[arg-type]
        economy=_ECONOMIES,
        scope=_SCOPE,
        event_bus=bus,
    )

    real_read = store.seed.find_active_under
    failing_read = {"side_effect": RuntimeError("database is locked")} if client == "store" else {"wraps": real_read}
    with caplog.at_level(logging.WARNING), patch.object(store.seed, "find_active_under", **failing_read):
        auth.mark_breach(folder)

    assert _rows(store)[0]["breached_at"] is None
    assert seen == []
    assert "acquire.mark_breach.client_unanswered" in caplog.text
    assert reason in caplog.text


def test_a_listed_torrent_with_no_content_path_is_not_breached_nor_called_a_copy(
    store: ConcreteAcquireStore, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Row 1013: the client lists the torrent with no content path: where its files lie is unknown, never a breach."""
    folder = _library_folder(tmp_path)
    store.seed.add(
        SeedObligation(
            info_hash="cece5555",
            source_tracker=_OWED,
            min_seed_time_s=_FLOOR_S,
            min_ratio=0.8,
            added_at=_NOW,
            dispatched_path=str(folder),
        )
    )
    item = _held("cece5555")
    item.content_path = None
    auth = DeleteAuthority(
        store=store,
        torrent_client=FakeClient([item]),  # type: ignore[arg-type]
        economy=_ECONOMIES,
        scope=_SCOPE,
        event_bus=EventBus(),
    )

    with caplog.at_level(logging.INFO):
        auth.mark_breach(folder, (folder,))

    assert _rows(store)[0]["breached_at"] is None
    assert "acquire.mark_breach.content_unknown" in caplog.text
    assert "acquire.supersede.copy_replaced" not in caplog.text


def test_a_film_seeding_from_its_replaced_folder_is_breached_and_announced(
    store: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """Row 1013, the true case: the torrent seeds from the film folder the replace destroys: stamped, announced."""
    folder = _library_folder(tmp_path)
    store.seed.add(
        SeedObligation(
            info_hash="cece5555",
            source_tracker=_OWED,
            min_seed_time_s=_FLOOR_S,
            min_ratio=0.8,
            added_at=_NOW,
            dispatched_path=str(folder),
        )
    )
    item = _held("cece5555")
    item.content_path = folder / "Invented Film (2031).mkv"
    bus = EventBus()
    seen: list[SeedObligationBreached] = []
    bus.subscribe(SeedObligationBreached, seen.append)
    auth = DeleteAuthority(
        store=store,
        torrent_client=FakeClient([item]),  # type: ignore[arg-type]
        economy=_ECONOMIES,
        scope=_SCOPE,
        event_bus=bus,
    )

    auth.mark_breach(folder, (folder,))

    assert _rows(store)[0]["breached_at"] is not None
    assert [(event.info_hash, event.dispatched_path) for event in seen] == [("cece5555", str(folder))]


# ═══════════════════════════════════════════════════════════════════════════
# A cross-seed entry the back-fill records before its own writer
# ═══════════════════════════════════════════════════════════════════════════

_ORIGIN = "0a0a8888"
_ENTRY = "e1e19999"


def _cross_seed_writer(store: ConcreteAcquireStore) -> SimpleNamespace:
    """The slice of :class:`CrossSeedInjection` its obligation writer and its adoption read."""
    from personalscraper.acquire._cross_seed_injection import CrossSeedInjection  # noqa: PLC0415

    providers = {_OWED: TrackerProviderConfig(enabled=True, economy=_ECONOMY)}
    writer = SimpleNamespace(
        _config=SimpleNamespace(
            tracker=TrackerConfig(providers=providers), torrent=SimpleNamespace(active_scope=lambda: None)
        ),
        _store=store,
        _entry_tracker=_resolver(),
        _same_files=lambda item, entry: True,
    )
    writer._open_obligations = lambda *args: CrossSeedInjection._open_obligations(writer, *args)  # type: ignore[arg-type]
    writer.owe = lambda *args: CrossSeedInjection.owe(writer, *args)  # type: ignore[arg-type]
    writer.held = lambda *args: CrossSeedInjection._held(writer, *args)  # type: ignore[arg-type]
    return writer


def _paused_entry() -> TorrentItem:
    """The injected entry once verified: complete, paused, in scope, its tracker resolvable."""
    item = _held(_ENTRY)
    item.state = "pausedUP"
    return item


def _origin(payload: Path) -> TorrentItem:
    """The origin torrent whose files the entry shares."""
    item = _held(_ORIGIN, name="Invented.Film.2031.MULTi.1080p.ORIGIN")
    item.save_path = str(payload.parent)
    item.content_path = payload
    return item


def _active(store: ConcreteAcquireStore, info_hash: str) -> list[sqlite3.Row]:
    """The unreleased rows of *info_hash*."""
    return [r for r in _rows(store) if r["info_hash"].lower() == info_hash and r["released_at"] is None]


def test_the_cross_seed_writer_completes_the_row_the_back_fill_wrote_between_verify_and_owe(
    store: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """The pair holds only its attempt: the back-fill records the paused entry bare, ``owe`` completes that one row."""
    payload = _library_folder(tmp_path)
    assert store.cross_seed_pairs.begin_attempt(_ORIGIN, _OWED, _ENTRY, at=1.0)
    _sweep(store, FakeClient([_paused_entry()]))
    assert [(r["dispatched_path"], r["cross_seed_of"]) for r in _active(store, _ENTRY)] == [(None, None)]

    assert _cross_seed_writer(store).owe(_ENTRY, _OWED, _ORIGIN, str(payload)) is True

    assert [
        (r["source_tracker"], r["dispatched_path"], r["cross_seed_of"], r["added_at"]) for r in _active(store, _ENTRY)
    ] == [(_OWED, str(payload), _ORIGIN, int(_ADDED.timestamp()))]
    decision = build_delete_authority(store=store, economy=_ECONOMIES, event_bus=EventBus()).may_delete(payload)
    assert decision is not ALLOW


def test_the_back_fill_after_the_cross_seed_writer_writes_nothing(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """``owe`` first: the back-fill finds the entry's row and leaves it as written."""
    payload = _library_folder(tmp_path)
    assert _cross_seed_writer(store).owe(_ENTRY, _OWED, _ORIGIN, str(payload)) is True
    before = [tuple(r) for r in _rows(store)]

    report = _sweep(store, FakeClient([_paused_entry()]))

    assert report.backfilled == 0
    assert [tuple(r) for r in _rows(store)] == before


def test_two_connections_owing_one_cross_seed_leave_one_row(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """The first writer held between its read and its insert: the second, on its own connection, waits, writes none."""
    other = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        assert other.seed.find_active_by_hash(_ENTRY) is None  # opens and migrates before the race
        checked, release = threading.Event(), threading.Event()
        real_add = store.seed.add

        def add_after_the_other_tried(obligation: SeedObligation) -> int:
            """Insert once the main thread has let the second writer try."""
            checked.set()
            assert release.wait(10)
            return real_add(obligation)

        row = SeedObligation(
            info_hash=_ENTRY,
            source_tracker=_OWED,
            min_seed_time_s=1,
            min_ratio=0.0,
            added_at=1,
            dispatched_path="/srv/invented/shared",
            cross_seed_of=_ORIGIN,
        )
        results: dict[str, str] = {}
        with patch.object(store.seed, "add", side_effect=add_after_the_other_tried):
            first = threading.Thread(target=lambda: results.update(first=store.seed.add_or_complete_cross_seed(row)))
            first.start()
            assert checked.wait(10)
            second = threading.Thread(target=lambda: results.update(second=other.seed.add_or_complete_cross_seed(row)))
            second.start()
            second.join(0.5)
            waited = second.is_alive()
            release.set()
            first.join(10)
            second.join(10)
    finally:
        other.close()

    assert waited, "the second writer went through while the first held its read"
    assert results == {"first": "inserted", "second": "held"}
    assert len(_rows(store)) == 1


def test_an_adopted_entry_the_back_fill_recorded_gets_its_row_completed(
    store: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """The client already holds the entry and the back-fill wrote its row: the adoption completes it."""
    payload = _library_folder(tmp_path)
    _sweep(store, FakeClient([_paused_entry()]))

    placement = _cross_seed_writer(store).held(_origin(payload), _OWED, [_paused_entry()])

    assert placement.entry_hash == _ENTRY
    assert [(r["dispatched_path"], r["cross_seed_of"]) for r in _active(store, _ENTRY)] == [(str(payload), _ORIGIN)]


@pytest.mark.parametrize(
    ("path", "origin"), [("/srv/invented/filed", None), (None, "0b0b7777")], ids=["own-path", "own-origin"]
)
def test_a_row_naming_its_path_or_its_origin_is_not_rewritten(
    store: ConcreteAcquireStore, tmp_path: Path, path: str | None, origin: str | None
) -> None:
    """Only a bare row is completed: one that names its path or its origin stays as written."""
    store.seed.add(
        SeedObligation(
            info_hash=_ENTRY,
            source_tracker=_OWED,
            min_seed_time_s=7,
            min_ratio=0.5,
            added_at=3,
            dispatched_path=path,
            cross_seed_of=origin,
        )
    )
    before = [tuple(r) for r in _rows(store)]

    assert _cross_seed_writer(store).owe(_ENTRY, _OWED, _ORIGIN, str(tmp_path / "shared")) is True

    assert [tuple(r) for r in _rows(store)] == before


def test_the_absent_row_naming_no_tracker_is_left_as_written(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """The back-fill's unknown row names no tracker: never matched, the cross-seed gets its own row beside it."""
    store.seed.add(
        SeedObligation(
            info_hash=_ENTRY,
            source_tracker=UNRESOLVED_TRACKER,
            min_seed_time_s=0,
            min_ratio=0.0,
            added_at=3,
            absent_since=5,
            seed_rule="unknown",
        )
    )
    before = tuple(_rows(store)[0])

    assert _cross_seed_writer(store).owe(_ENTRY, _OWED, _ORIGIN, str(tmp_path / "shared")) is True

    rows = _rows(store)
    assert tuple(rows[0]) == before
    assert [(r["source_tracker"], r["cross_seed_of"]) for r in rows[1:]] == [(_OWED, _ORIGIN)]


def test_a_row_filed_elsewhere_is_kept_and_said(
    store: ConcreteAcquireStore, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """A row of (hash, tracker) filed under another path stays as written, and one warning names both paths."""
    caplog.set_level(logging.WARNING)
    store.seed.add(
        SeedObligation(
            info_hash=_ENTRY,
            source_tracker=_OWED,
            min_seed_time_s=7,
            min_ratio=0.5,
            added_at=3,
            dispatched_path="/srv/invented/filed",
        )
    )
    before = [tuple(r) for r in _rows(store)]

    assert _cross_seed_writer(store).owe(_ENTRY, _OWED, _ORIGIN, "/srv/invented/shared") is True

    assert [tuple(r) for r in _rows(store)] == before
    assert caplog.text.count("acquire.store.cross_seed_row_filed_elsewhere") == 1
    assert "/srv/invented/filed" in caplog.text
    assert "/srv/invented/shared" in caplog.text
