"""A download that received data is replaced only when its tracker is owed nothing for it.

A digitalcore torrent downloaded to 10 % or more owes its seeding although it never completed
(``docs/reference/digitalcore-api.md``, « Economy »). The automatic replacement removed such a torrent from the
client and released its obligation: a hit-and-run, without a word.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from rich.console import Console

from personalscraper.acquire.delete_authority import DeleteAuthority
from personalscraper.acquire.domain import SeedObligation
from personalscraper.acquire.entry_settlement import release_entry
from personalscraper.acquire.entry_tracker import EntryTracker
from personalscraper.acquire.events import SeedObligationBreached
from personalscraper.acquire.obligations import DEFAULT_SEED_RULE, leaving_of, owed_now, sweep_obligations
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api.torrent._base import TorrentErrorCode, TorrentItem
from personalscraper.commands.acquisition_surroundings import reswitch_before_run
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.api_config import TrackerEconomyConfig
from personalscraper.core.event_bus import EventBus
from tests.acquire.test_reswitch import _grab_row, _ListingClient, _torrent

_NOW = 2_000_000_000.0
_HOUR = 3_600
_DAY = 24 * _HOUR
_ADDED = _NOW - 4 * _HOUR

#: digitalcore's rule: owed from 10 % downloaded, 5 days or 1:1.
_PARTIAL_OWES = TrackerEconomyConfig(target_ratio=2.0, min_seed_time="5d", hit_and_run_min_downloaded=0.1)
#: A tracker that owes only a completed download.
_COMPLETE_OWES = TrackerEconomyConfig(target_ratio=2.0, min_seed_time="3d")
_ECONOMIES = {"digitalcore": _PARTIAL_OWES, "v3x": _COMPLETE_OWES}


@pytest.fixture(autouse=True)
def _positive_readings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Read every download root as a mounted volume with room to spare, and the clock as ``_NOW``."""
    monkeypatch.setattr("personalscraper.acquire._reswitch.is_mounted", lambda _path: True)
    monkeypatch.setattr("personalscraper.acquire._reswitch._free_bytes", lambda _path: 10**15)
    monkeypatch.setattr("personalscraper.commands.acquisition_surroundings.time.time", lambda: _NOW)


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """A store whose last pass read the client connected an hour before ``_NOW``."""
    opened = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    opened.stall_watch.record_read_pass(int(_NOW - _HOUR))
    try:
        yield opened
    finally:
        opened.close()


def _dead(store: ConcreteAcquireStore, tracker: str, progress: float, *, row: bool = True) -> TorrentItem:
    """A grabbed download of *tracker*, stuck at *progress* for three hours, with its obligation."""
    _grab_row(store, "dead0001")
    store.stall_watch.mark("dead0001", int(_NOW - 3 * _HOUR), progress)
    item = _torrent("dead0001", progress=progress, swarm_seeds=5, added_on_ts=_ADDED)
    item.size_bytes = 1_000
    item.downloaded_bytes = int(progress * 1_000)
    item.seeding_time_s = 0
    item.tags = [tracker]
    if row:
        store.seed.add(
            SeedObligation(
                info_hash="dead0001",
                source_tracker=tracker,
                min_seed_time_s=5 * _DAY,
                min_ratio=1.0,
                added_at=int(_ADDED),
                seed_rule="time_or_ratio",
            )
        )
    return item


def _entry_tracker(economies: dict[str, TrackerEconomyConfig]) -> EntryTracker:
    """The tracker resolver over *economies*, plus a tracker with no rules written."""
    providers = {name: SimpleNamespace(economy=economy) for name, economy in economies.items()}
    providers["c411"] = SimpleNamespace(economy=None)
    return EntryTracker(SimpleNamespace(tracker=SimpleNamespace(providers=providers)))  # type: ignore[arg-type]


def _pass(store: ConcreteAcquireStore, item: TorrentItem, tmp_path: Path) -> _ListingClient:
    """Run the replacement as the grab command does, with the delete authority wired."""
    client = _ListingClient([item, _other()], transfer=1)
    authority = DeleteAuthority(
        store, economy=dict(_ECONOMIES), event_bus=EventBus(), entry_tracker=_entry_tracker(_ECONOMIES)
    )
    acquire = SimpleNamespace(store=store, torrent_client=client, delete_authority=authority, grab=None)
    reswitch_before_run(acquire, EventBus(), Console(quiet=True), tmp_path / "app.db", scope=None)  # type: ignore[arg-type]
    return client


def _other() -> TorrentItem:
    """Another torrent of the client, seeding."""
    return _torrent("done0001", state="uploading", progress=1.0, added_on_ts=_ADDED)


def _held(store: ConcreteAcquireStore) -> str | None:
    """The cause the screens read for the download's held-back replacement."""
    record = store.stall_watch.withheld(["dead0001"]).get("dead0001")
    return None if record is None else record.reason


# ── the automatic replacement ───────────────────────────────────────────────────


@pytest.mark.parametrize("progress", [0.1, 0.6])
def test_a_partial_download_its_tracker_is_owed_for_stays_in_the_client(
    store: ConcreteAcquireStore, tmp_path: Path, progress: float
) -> None:
    """From 10 % downloaded, a digitalcore torrent is neither removed nor released, and the screen says why."""
    client = _pass(store, _dead(store, "digitalcore", progress), tmp_path)

    assert client.deleted == []
    assert [row.info_hash for row in store.seed.list_unreleased()] == ["dead0001"]
    assert store.wanted.list_grabbed() != []
    assert _held(store) == "seeding_owed"


@pytest.mark.parametrize(("tracker", "progress"), [("digitalcore", 0.09), ("v3x", 0.6), ("digitalcore", 0.0)])
def test_a_download_that_owes_nothing_is_replaced_as_before(
    store: ConcreteAcquireStore, tmp_path: Path, tracker: str, progress: float
) -> None:
    """Under the part a tracker counts, on a tracker that counts none, or with nothing received."""
    client = _pass(store, _dead(store, tracker, progress), tmp_path)

    assert client.deleted == ["dead0001"]


def test_a_met_obligation_lets_a_partial_download_go(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """A ratio of 1:1 and its margin meets the rule: nothing is owed any more."""
    item = _dead(store, "digitalcore", 0.6)
    item.ratio = 1.5

    assert _pass(store, item, tmp_path).deleted == ["dead0001"]


@pytest.mark.parametrize(("tracker", "row"), [("c411", True), ("c411", False), ("unlisted", False)])
def test_a_download_that_received_data_under_unknown_rules_stays(
    store: ConcreteAcquireStore, tmp_path: Path, tracker: str, row: bool
) -> None:
    """A tracker with no written rules, or none resolved: unknown is never free."""
    client = _pass(store, _dead(store, tracker, 0.05, row=row), tmp_path)

    assert client.deleted == []
    assert _held(store) == "rules_unknown"


def test_unknown_rules_replace_a_download_that_received_nothing(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """0 byte owes nothing under any rule."""
    assert _pass(store, _dead(store, "c411", 0.0), tmp_path).deleted == ["dead0001"]


def test_what_was_received_counts_when_the_client_reads_no_progress(
    store: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """Files gone read 0 %: the bytes the tracker counted are still owed."""
    item = _dead(store, "digitalcore", 0.0)
    item.downloaded_bytes = 400

    assert _pass(store, item, tmp_path).deleted == []


# ── the removal a person asks, and the lost files ───────────────────────────────


@pytest.mark.parametrize(("progress", "broken"), [(0.1, True), (0.09, False)])
def test_a_person_removing_a_partial_download_is_recorded_as_breaking_what_is_owed(
    store: ConcreteAcquireStore, progress: float, broken: bool
) -> None:
    """The removal stays possible; what it breaks is stamped and announced, as for a complete one."""
    item = _dead(store, "digitalcore", progress)
    seen: list[SeedObligationBreached] = []
    bus = EventBus()
    bus.subscribe(SeedObligationBreached, seen.append)

    released = release_entry(
        "dead0001",
        "digitalcore",
        store=store,
        event_bus=bus,
        clock=lambda: _NOW,
        economies=_ECONOMIES,
        breach_owed=True,
        leaving=leaving_of(item),
    )

    assert released == ["digitalcore"]
    assert bool(seen) is broken


def test_a_tracker_that_counts_completed_downloads_alone_is_not_owed_a_partial_one(
    store: ConcreteAcquireStore,
) -> None:
    """With no such key, as before."""
    item = _dead(store, "v3x", 0.9)

    assert owed_now(store.seed.list_unreleased()[0], _ECONOMIES, int(_NOW), leaving=leaving_of(item)) is False


def test_a_partial_download_whose_files_are_deleted_is_broken(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """The sweep reads the files gone: what was owed on the downloaded part is broken."""
    item = _dead(store, "digitalcore", 0.6)
    item.save_path = str(tmp_path)
    item.content_path = tmp_path / "gone.mkv"
    item.error_code = TorrentErrorCode.MISSING_FILES
    item.state = "missingFiles"

    for at in (_NOW, _NOW + _HOUR):
        sweep_obligations(
            store,
            _ListingClient([item]),
            now=int(at),
            rule=DEFAULT_SEED_RULE,
            event_bus=EventBus(),
            scope=None,
            economies=_ECONOMIES,
        )

    assert store.seed.list_unreleased()[0].breached_at is not None


# ── the key ─────────────────────────────────────────────────────────────────────


def test_the_key_is_optional() -> None:
    """An overlay without it loads, and only a completed download owes there."""
    assert _COMPLETE_OWES.hit_and_run_min_downloaded is None


@pytest.mark.parametrize("value", [0, 1.5, -0.1])
def test_the_key_is_a_part_of_a_download(value: float) -> None:
    """Outside ]0, 1] it is refused."""
    with pytest.raises(ValidationError):
        TrackerEconomyConfig(target_ratio=2.0, min_seed_time="5d", hit_and_run_min_downloaded=value)
