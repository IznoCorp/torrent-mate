"""A grab ALWAYS writes its seed obligation row (row 1015).

A tracker that declares no ``economy`` block has no written rules (operator ruling O-3 B): its grab is
still owed, so each writer — the grab pass, the crash window's recovery, the dispatch — writes the row
with the rule ``unknown`` and floors 0, the row the sweep's back-fill writes. Nothing meets that row
until its tracker's economy is written; it is then adopted and judged as any row. Fake client, real
store over a tmp ``acquire.db``; invented media and trackers only.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable, Iterator
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from personalscraper.acquire import entry_tracker, obligation_backfill
from personalscraper.acquire.delete_authority import DeleteAuthority
from personalscraper.acquire.entry_tracker import EntryTracker
from personalscraper.acquire.events import SeedObligationRecorded
from personalscraper.acquire.obligations import DEFAULT_SEED_RULE, ObligationSweepReport, sweep_obligations
from personalscraper.acquire.service import AcquisitionService
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api.torrent._base import TorrentItem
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
from tests.fixtures.acquire_rows import file_journey

_NOW = 1_800_000_000
_ADDED = datetime.fromtimestamp(_NOW - 7_200)
_FLOOR_S = 432_000
#: The tracker that declares its economy (five days of seeding).
_OWED = "nebula"
#: The tracker configured with no economy block: its rules are not written.
_BARE = "quasar"
#: The announce URL of the tracker with an economy (an invented host).
_OWED_ANNOUNCE = "https://announce.nebula.invalid/abc/announce"
_ECONOMY = TrackerEconomyConfig(target_ratio=1.0, min_ratio=0.8, min_seed_time=_FLOOR_S)
_ECONOMIES = {_OWED: _ECONOMY}
_CATEGORY = "mine"
_SCOPE = TorrentScope(category=_CATEGORY, download_root=Path("/srv/invented"))
_RELEASE = "Invented.Film.2031.MULTi.1080p"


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
    """Give each test a process with no hash warned about yet, and an announce host for the owed tracker."""
    monkeypatch.setattr(obligation_backfill, "_warned", set())
    monkeypatch.setattr(entry_tracker, "TRACKER_BASE_URLS", {_OWED: "https://announce.nebula.invalid"})


def _providers() -> dict[str, TrackerProviderConfig]:
    """Both invented trackers, only one with an economy."""
    return {
        _OWED: TrackerProviderConfig(enabled=True, economy=_ECONOMY),
        _BARE: TrackerProviderConfig(enabled=True),
    }


def _resolver() -> EntryTracker:
    """The tracker resolver of the configuration naming both trackers."""
    return EntryTracker(SimpleNamespace(tracker=TrackerConfig(providers=_providers())))  # type: ignore[arg-type]


def _held(
    info_hash: str,
    *,
    tags: list[str] | None = None,
    tracker_url: str = "",
    ratio: float = 0.0,
    seeding_time_s: int | None = None,
) -> TorrentItem:
    """A completed torrent of this instance's category, as the client lists it."""
    return TorrentItem(
        hash=info_hash,
        name=_RELEASE,
        size_bytes=1_000,
        progress=1.0,
        state="uploading",
        category=_CATEGORY,
        tags=[_BARE] if tags is None else tags,
        added_on=_ADDED,
        ratio=ratio,
        seeding_time_s=seeding_time_s,
        tracker_url=tracker_url,
    )


class FakeClient:
    """A torrent client answering both listings from a fixed list; every torrent it holds seeds."""

    def __init__(self, items: list[TorrentItem]) -> None:
        """Store the canned torrents.

        Args:
            items: The torrents the client holds.
        """
        self.items = items

    def get_completed(self) -> list[TorrentItem]:
        """Return the held torrents."""
        return list(self.items)

    def get_by_hashes(self, hashes: set[str]) -> list[TorrentItem]:
        """Return the held torrents among *hashes*."""
        return [i for i in self.items if i.hash.lower() in {h.lower() for h in hashes}]

    def is_seeding(self, item: TorrentItem) -> bool:
        """Say *item* seeds."""
        return True


def _rows(store: ConcreteAcquireStore) -> list[sqlite3.Row]:
    """Read every seed_obligation row back."""
    conn = sqlite3.connect(store._db_path)
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute("SELECT * FROM seed_obligation ORDER BY id").fetchall()
    finally:
        conn.close()


def _terms(row: sqlite3.Row) -> tuple[str, str, int, float]:
    """The tracker, rule and floors a row holds."""
    return (row["source_tracker"], row["seed_rule"], row["min_seed_time_s"], row["min_ratio"])


def _service(store: ConcreteAcquireStore, bus: MagicMock) -> AcquisitionService:
    """A grab service over the configuration naming both trackers."""
    config = MagicMock()
    config.acquire = AcquireConfig()
    config.tracker = TrackerConfig(providers=_providers())
    return AcquisitionService(store=store, orchestrator=MagicMock(), event_bus=bus, config=config)


def _recorded(bus: MagicMock) -> list[SeedObligationRecorded]:
    """The ``SeedObligationRecorded`` events a mock bus was given."""
    return [c.args[0] for c in bus.emit.call_args_list if isinstance(c.args[0], SeedObligationRecorded)]


def _sweep(
    store: ConcreteAcquireStore,
    client: FakeClient,
    *,
    economies: dict[str, TrackerEconomyConfig] = _ECONOMIES,
    now: int = _NOW,
) -> ObligationSweepReport:
    """Run one sweep pass with the back-fill on, scoped to this instance's category."""
    return sweep_obligations(
        store,  # type: ignore[arg-type]
        client,  # type: ignore[arg-type]
        now=now,
        rule=DEFAULT_SEED_RULE,
        event_bus=EventBus(),
        confirm_absent_after_s=1800,
        scope=_SCOPE,
        economies=economies,
        tracker_of=_resolver().of,
    )


def _authority(store: ConcreteAcquireStore, client: FakeClient, bus: EventBus | None = None) -> DeleteAuthority:
    """The delete authority the composition root builds: the economy map and the entry resolver."""
    return DeleteAuthority(
        store=store,
        torrent_client=client,  # type: ignore[arg-type]
        economy=_ECONOMIES,
        scope=_SCOPE,
        event_bus=bus or EventBus(),
        entry_tracker=_resolver(),
    )


def _dispatch(store: ConcreteAcquireStore, tmp_path: Path, client: FakeClient) -> Path:
    """Dispatch a staging folder matching the client's torrent by name and size; return its destination."""
    staging = tmp_path / "staging" / _RELEASE
    staging.mkdir(parents=True)
    (staging / "film.mkv").write_bytes(b"x" * 1_000)
    dest = tmp_path / "library" / "Invented Film (2031)"
    _authority(store, client).record_dispatch(staging_source=staging, dispatched_dest=dest)
    return dest


# ═══════════════════════════════════════════════════════════════════════════
# The grab pass's writer
# ═══════════════════════════════════════════════════════════════════════════


def test_a_grab_on_a_tracker_with_no_economy_writes_one_unknown_row(
    store: ConcreteAcquireStore, caplog: pytest.LogCaptureFixture
) -> None:
    """Rules not written: ONE row, rule unknown, floors 0, announced once, its log line said once and no duration."""
    bus = MagicMock()

    with caplog.at_level(logging.INFO):
        _service(store, bus)._record_seed_obligation("a1a10001", _BARE)

    [row] = _rows(store)
    assert _terms(row) == (_BARE, "unknown", 0, 0.0)
    assert row["dispatched_path"] is None
    assert [(e.info_hash, e.source_tracker, e.min_seed_time_s) for e in _recorded(bus)] == [("a1a10001", _BARE, 0)]
    said = [r.getMessage() for r in caplog.records]
    assert len([m for m in said if "acquire.grab.obligation_rules_not_written" in m]) == 1
    assert not [m for m in said if "acquire.grab.obligation_recorded" in m]


def test_a_second_grab_of_the_same_hash_writes_and_says_nothing_more(
    store: ConcreteAcquireStore, caplog: pytest.LogCaptureFixture
) -> None:
    """The row stands: a second grab adds no row, no event, no second log line."""
    bus = MagicMock()
    service = _service(store, bus)

    with caplog.at_level(logging.INFO):
        service._record_seed_obligation("a2a20002", _BARE)
        service._record_seed_obligation("a2a20002", _BARE)

    assert len(_rows(store)) == 1
    assert len(_recorded(bus)) == 1
    said = [r.getMessage() for r in caplog.records]
    assert len([m for m in said if "acquire.grab.obligation_rules_not_written" in m]) == 1


def test_a_grab_with_an_economy_still_writes_its_written_rule(store: ConcreteAcquireStore) -> None:
    """The one builder keeps a written economy's floors and rule, and announces its seed time."""
    bus = MagicMock()

    _service(store, bus)._record_seed_obligation("a3a30003", _OWED)

    [row] = _rows(store)
    assert _terms(row) == (_OWED, "time_or_ratio", _FLOOR_S, 0.8)
    assert [e.min_seed_time_s for e in _recorded(bus)] == [_FLOOR_S]


# ═══════════════════════════════════════════════════════════════════════════
# What reads the unknown row: the sweep, the permit, the adoption
# ═══════════════════════════════════════════════════════════════════════════


def test_the_sweep_never_meets_the_unknown_row_of_a_grab(store: ConcreteAcquireStore) -> None:
    """Floors 0 free nothing: at any ratio and any seed time the row stays unmet."""
    _service(store, MagicMock())._record_seed_obligation("b1b10001", _BARE)
    client = FakeClient([_held("b1b10001", ratio=99.0, seeding_time_s=10**7)])

    report = _sweep(store, client)

    assert report.satisfied == 0
    [row] = _rows(store)
    assert row["satisfied_at"] is None
    assert row["seed_rule"] == "unknown"


def test_the_permit_vetoes_the_folder_of_a_grab_with_no_economy_with_no_owed_until(
    store: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """The path-less row of the grab speaks for the folder its torrent was filed into: owed, until no instant."""
    _service(store, MagicMock())._record_seed_obligation("b2b20002", _BARE)
    folder = tmp_path / "library" / "Invented Film (2031)"
    folder.mkdir(parents=True)
    (folder / "film.mkv").write_bytes(b"x")
    store.provenance.upsert_grab(
        "b2b20002", followed_id=None, media_ref=MediaRef(tmdb_id=1), kind="movie", grabbed_at=7
    )
    file_journey(store, "b2b20002", dispatch_path=str(folder), dispatched_at=9)

    decision = _authority(store, FakeClient([])).may_delete(folder)

    assert decision is not ALLOW
    assert decision.rules_unwritten_tracker == _BARE  # type: ignore[union-attr]
    assert decision.owed_until is None  # type: ignore[union-attr]


def _written_by_the_grab(store: ConcreteAcquireStore, tmp_path: Path, info_hash: str) -> None:
    """Write *info_hash*'s row through the grab pass's writer."""
    _service(store, MagicMock())._record_seed_obligation(info_hash, _BARE)


def _written_by_the_crash_window(store: ConcreteAcquireStore, tmp_path: Path, info_hash: str) -> None:
    """Write *info_hash*'s row through the crash window's writer."""
    assert _authority(store, FakeClient([_held(info_hash)])).record_grab_obligation(info_hash) is True


def _written_by_the_dispatch(store: ConcreteAcquireStore, tmp_path: Path, info_hash: str) -> None:
    """Write *info_hash*'s row through the dispatch's writer."""
    _dispatch(store, tmp_path, FakeClient([_held(info_hash)]))


@pytest.mark.parametrize(
    "write", [_written_by_the_grab, _written_by_the_crash_window, _written_by_the_dispatch], ids=lambda w: w.__name__
)
def test_the_unknown_row_adopts_the_economy_once_written_then_is_judged_normally(
    store: ConcreteAcquireStore, tmp_path: Path, write: Callable[[ConcreteAcquireStore, Path, str], None]
) -> None:
    """Whichever writer wrote it, once its tracker's economy is written the row takes that rule and floors."""
    write(store, tmp_path, "b3b30003")
    [row] = _rows(store)
    assert _terms(row) == (_BARE, "unknown", 0, 0.0)
    written = {**_ECONOMIES, _BARE: _ECONOMY}

    first = _sweep(store, FakeClient([_held("b3b30003", ratio=0.1, seeding_time_s=60)]), economies=written)

    [row] = _rows(store)
    assert _terms(row) == (_BARE, "time_or_ratio", _FLOOR_S, 0.8)
    assert first.satisfied == 0
    second = _sweep(
        store, FakeClient([_held("b3b30003", ratio=0.1, seeding_time_s=_FLOOR_S)]), economies=written, now=_NOW + 60
    )
    assert second.satisfied == 1
    [row] = _rows(store)
    assert row["satisfied_by"] == "seedTime"


# ═══════════════════════════════════════════════════════════════════════════
# The crash window's writer
# ═══════════════════════════════════════════════════════════════════════════


def test_a_grab_recovered_from_the_crash_window_on_a_tracker_with_no_economy_writes_one_unknown_row(
    store: ConcreteAcquireStore,
) -> None:
    """The tag names a tracker with no economy: one unknown row, announced once; a second call writes nothing."""
    bus = MagicMock()
    authority = _authority(store, FakeClient([_held("c1c10001")]), bus)

    assert authority.record_grab_obligation("c1c10001") is True
    assert authority.record_grab_obligation("c1c10001") is False

    [row] = _rows(store)
    assert _terms(row) == (_BARE, "unknown", 0, 0.0)
    assert [(e.info_hash, e.min_seed_time_s, e.dispatched_path) for e in _recorded(bus)] == [("c1c10001", 0, None)]


def test_a_manual_torrent_recovered_from_the_crash_window_gets_no_row(
    store: ConcreteAcquireStore, caplog: pytest.LogCaptureFixture
) -> None:
    """A tag naming no configured tracker and no announce host: still a miss, said in one line."""
    with caplog.at_level(logging.INFO):
        assert (
            _authority(store, FakeClient([_held("c2c20002", tags=["manual"])])).record_grab_obligation("c2c20002")
            is False
        )

    assert _rows(store) == []
    assert len([r for r in caplog.records if "acquire.record_grab_obligation.miss" in r.getMessage()]) == 1


# ═══════════════════════════════════════════════════════════════════════════
# The dispatch's writer
# ═══════════════════════════════════════════════════════════════════════════


def test_the_dispatch_of_a_torrent_of_a_tracker_with_no_economy_writes_its_unknown_row(
    store: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """The name+size match tagged with a tracker with no economy: one unknown row, with the filed path."""
    dest = _dispatch(store, tmp_path, FakeClient([_held("d1d10001")]))

    [row] = _rows(store)
    assert _terms(row) == (_BARE, "unknown", 0, 0.0)
    assert row["dispatched_path"] == str(dest)


def test_an_untagged_torrent_of_a_tracker_with_an_economy_gets_its_row_at_the_dispatch_and_one_only(
    store: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """Resolved by its announce host as the back-fill resolves it: the written rule at the dispatch, no second row."""
    client = FakeClient([_held("d2d20002", tags=[], tracker_url=_OWED_ANNOUNCE)])

    dest = _dispatch(store, tmp_path, client)

    [row] = _rows(store)
    assert _terms(row) == (_OWED, "time_or_ratio", _FLOOR_S, 0.8)
    assert row["dispatched_path"] == str(dest)
    assert _sweep(store, client).backfilled == 0
    assert len(_rows(store)) == 1


def test_the_dispatch_of_a_manual_torrent_writes_no_row(
    store: ConcreteAcquireStore, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """A tag naming no configured tracker and no announce host: still a miss, said in one line."""
    with caplog.at_level(logging.INFO):
        _dispatch(store, tmp_path, FakeClient([_held("d3d30003", tags=["manual"])]))

    assert _rows(store) == []
    misses = [r.getMessage() for r in caplog.records if "acquire.record_dispatch.miss" in r.getMessage()]
    assert len(misses) == 1
    assert "tracker-unresolved" in misses[0]


def test_the_dispatch_of_a_torrent_whose_grab_wrote_its_unknown_row_only_files_it(
    store: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """The grab wrote the unknown row: the dispatch gives it the filed path, writes no second row, keeps its rule."""
    _service(store, MagicMock())._record_seed_obligation("d4d40004", _BARE)

    dest = _dispatch(store, tmp_path, FakeClient([_held("d4d40004")]))

    [row] = _rows(store)
    assert _terms(row) == (_BARE, "unknown", 0, 0.0)
    assert row["dispatched_path"] == str(dest)
