"""A cross-seed owes nothing (ruling 2027-01-01), and the files it seeds stay protected as shared."""

from __future__ import annotations

import dataclasses
import inspect
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from personalscraper.acquire.delete_authority import build_delete_authority, obligation_state
from personalscraper.acquire.domain import SeedObligation
from personalscraper.acquire.entry_settlement import release_obligations
from personalscraper.acquire.events import SeedObligationBreached, SeedObligationReleased, SeedObligationSatisfied
from personalscraper.acquire.obligations import (
    DEFAULT_SEED_RULE,
    Figures,
    Leaving,
    files_hold,
    judge,
    owed_now,
    seed_hold,
    sweep_obligations,
)
from personalscraper.acquire.store import ConcreteAcquireStore, _SeedSubStore, build_acquire_store
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.api_config import TrackerEconomyConfig
from personalscraper.core.delete_permit import ALLOW, FilingBreak, ObligationState
from personalscraper.core.event_bus import Event, EventBus
from tests.acquire.test_reswitch import _ListingClient, _torrent

_ECONOMIES = {"draupnirr": TrackerEconomyConfig(target_ratio=2.0, min_seed_time="3d")}
_CROSS = "c205500000000001"
_ORIGIN = "0419100000000001"


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """An acquire store on the test's directory."""
    opened = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield opened
    finally:
        opened.close()


def _row(path: str | None, **facts: object) -> SeedObligation:
    """A cross-seed's obligation, freshly written."""
    values: dict[str, object] = {
        "info_hash": _CROSS,
        "source_tracker": "draupnirr",
        "min_seed_time_s": 3 * 86_400,
        "min_ratio": 1.0,
        "added_at": int(time.time()),
        "dispatched_path": path,
        "cross_seed_of": _ORIGIN,
        "seed_rule": "time_or_ratio",
    }
    values.update(facts)
    return SeedObligation(**values)  # type: ignore[arg-type]


def _folder(tmp_path: Path) -> Path:
    """A library folder that exists."""
    folder = tmp_path / "Invented Show"
    folder.mkdir()
    return folder


def _item(folder: Path):  # type: ignore[no-untyped-def]
    """The cross-seed's client entry, seeding from *folder*."""
    item = _torrent(_CROSS, progress=1.0, swarm_seeds=5)
    item.content_path = str(folder)
    item.ratio = 0.0
    item.seeding_time_s = 60
    item.tags = ["draupnirr"]
    return item


@pytest.mark.parametrize(
    "facts",
    [{}, {"seed_rule": "unknown"}, {"source_tracker": "unheard-of"}, {"breached_at": 5}],
    ids=["open", "rule-unknown", "no-economy", "stamped-broken"],
)
def test_the_judge_says_a_cross_seed_owes_nothing(facts: dict[str, object]) -> None:
    """Met, and told apart from a met row: nothing was owed."""
    verdict = judge(_row("/x", **facts), _ECONOMIES, now=int(time.time()))
    assert (verdict.met, verdict.nothing_owed, verdict.unwritten, verdict.by, verdict.stamp_holds) == (
        True,
        True,
        False,
        None,
        False,
    )


def test_a_cross_seed_is_never_broken_nor_holds_its_entry() -> None:
    """Taking it out breaks nothing."""
    leaving = Leaving(completed=True, share=1.0, figures=Figures(0.0, 60))
    row = _row("/x", observed_at=1, observed_seed_time_s=60)
    assert owed_now(row, _ECONOMIES, int(time.time()), leaving=leaving) is False
    assert owed_now(row, _ECONOMIES, int(time.time())) is False
    assert seed_hold([row], "draupnirr", _ECONOMIES, leaving) is None


def test_every_read_of_the_seed_store_carries_the_origin(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """A read without ``cross_seed_of`` would judge a cross-seed as owing."""
    folder = _folder(tmp_path)
    seed = store.seed
    seed.add(_row(str(folder)))
    pathless = "c205500000000002"
    seed.add(_row(None, info_hash=pathless))
    store.seed._conn.execute(
        "INSERT INTO staging_provenance (info_hash, dispatch_path) VALUES (?, ?)", (pathless, str(folder))
    )
    loose = "c205500000000003"
    seed.add(_row(None, info_hash=loose))
    store.seed._conn.execute("INSERT INTO loose_filing (info_hash, dispatch_path) VALUES (?, ?)", (loose, str(folder)))
    released = "c205500000000004"
    seed.release(seed.add(_row(None, info_hash=released)), int(time.time()), "removedHere")
    reads = {
        "find_active_by_hash": [seed.find_active_by_hash(_CROSS)],
        "list_active_by_hash": seed.list_active_by_hash(_CROSS),
        "find_released_by_hash": [seed.find_released_by_hash(released)],
        "find_active_under": seed.find_active_under(folder),
        "pathless_filed_under": seed.pathless_filed_under(folder),
        "loosely_filed_at": seed.loosely_filed_at(folder),
        "list_unreleased": seed.list_unreleased(),
        "list_records": [record.obligation for record in seed.list_records()],
        "unplaced": [row for row, _traces in seed.unplaced()],
    }
    for name, rows in reads.items():
        assert rows, name
        assert {row.cross_seed_of for row in rows if row is not None} == {_ORIGIN}, name
    # ``untraced`` leaves cross-seeds out; every other method handing back rows is listed above.
    handing = {
        name
        for name, method in inspect.getmembers(_SeedSubStore, inspect.isfunction)
        if not name.startswith("_") and "Obligation" in str(inspect.signature(method).return_annotation)
    }
    assert handing - {"untraced"} <= set(reads)


def test_the_sweep_says_nothing_of_a_cross_seed(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """Neither satisfied when its figures meet a floor, nor broken when it leaves, nor dated."""
    folder = _folder(tmp_path)
    store.seed.add(_row(str(folder)))
    said: list[Event] = []
    bus = EventBus()
    for kind in (SeedObligationSatisfied, SeedObligationBreached):
        bus.subscribe(kind, said.append)
    item = _item(folder)
    item.seeding_time_s = 10 * 86_400
    now = int(time.time())

    def sweep(client: _ListingClient, at: int) -> None:
        sweep_obligations(
            store, client, now=at, rule=DEFAULT_SEED_RULE, event_bus=bus, scope=None, economies=_ECONOMIES
        )

    sweep(_ListingClient([item]), now)
    row = store.seed.find_active_by_hash(_CROSS)
    assert row is not None and (row.satisfied_at, row.seeding_since) == (None, None)
    item.seeding_time_s = 60
    sweep(_ListingClient([item]), now + 10)
    sweep(_ListingClient([]), now + 20)
    sweep(_ListingClient([]), now + 30 * 86_400)
    released = store.seed.find_released_by_hash(_CROSS)
    assert released is not None and released.breached_at is None
    assert said == []


@pytest.mark.parametrize(("origin", "crossed"), [(_ORIGIN, True), (None, False)], ids=["cross-seed", "download"])
def test_a_released_row_says_whether_it_was_a_cross_seed(
    store: ConcreteAcquireStore, origin: str | None, crossed: bool
) -> None:
    """Gone from the client, or removed here: nobody is told of an obligation that never was."""
    said: list[SeedObligationReleased] = []
    bus = EventBus()
    bus.subscribe(SeedObligationReleased, said.append)
    now = int(time.time())
    store.seed.add(_row(None, cross_seed_of=origin, seeding_since=now))
    for at in (now, now + 20, now + 30 * 86_400):
        sweep_obligations(
            store, _ListingClient([]), now=at, rule=DEFAULT_SEED_RULE, event_bus=bus, scope=None, economies=_ECONOMIES
        )
    assert [(one.released_by, one.cross_seed) for one in said] == [("goneFromClient", crossed)]
    said.clear()
    store.seed.add(_row(None, info_hash="c205500000000002", cross_seed_of=origin))
    release_obligations("c205500000000002", store=store, event_bus=bus, clock=time.time, economies=_ECONOMIES)
    assert [(one.released_by, one.cross_seed) for one in said] == [("removedHere", crossed)]


def test_the_disk_cleaner_and_the_dispatch_still_keep_its_files(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """``may_delete`` and ``filing_break`` hold the shared files as far as the row held them."""
    folder = _folder(tmp_path)
    store.seed.add(_row(str(folder)))
    authority = build_delete_authority(
        store=store,
        economy=_ECONOMIES,
        event_bus=EventBus(),
        torrent_client=_ListingClient([_item(folder)]),
    )
    assert authority.may_delete(folder) is not ALLOW
    assert authority.filing_break(folder) is FilingBreak.OWED


def test_the_files_go_free_when_the_row_held_them_no_longer(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """Once its torrent has seeded what held them, nothing keeps the folder: no stamp is needed."""
    folder = _folder(tmp_path)
    row_id = store.seed.add(_row(str(folder)))
    authority = build_delete_authority(store=store, economy=_ECONOMIES, event_bus=EventBus())
    store.seed.record_observed(row_id, 0.0, 4 * 86_400, int(time.time()))
    assert authority.may_delete(folder) is ALLOW


@pytest.mark.parametrize("facts", [{}, {"source_tracker": "unheard-of"}], ids=["owed-before", "unwritten-before"])
def test_ingest_reswitch_and_purge_read_it_shared(
    store: ConcreteAcquireStore, facts: dict[str, object], tmp_path: Path
) -> None:
    """The one predicate keeps the cross-seed's files, with no pair left running to say so."""
    store.seed.add(_row(str(tmp_path), **facts))
    reading = obligation_state(store, _CROSS, added_on=None, rule_unknown=False, economies=_ECONOMIES)
    assert (reading.state, reading.shared) == (ObligationState.OWED, True)


def test_the_origin_own_obligation_still_vetoes(store: ConcreteAcquireStore, tmp_path: Path) -> None:
    """A met cross-seed row frees nothing of the origin's debt."""
    folder = _folder(tmp_path)
    cross = store.seed.add(_row(str(folder)))
    store.seed.record_observed(cross, 0.0, 4 * 86_400, int(time.time()))
    store.seed.add(_row(str(folder), info_hash=_ORIGIN, cross_seed_of=None))
    authority = build_delete_authority(store=store, economy=_ECONOMIES, event_bus=EventBus())
    assert authority.may_delete(folder) is not ALLOW
    reading = obligation_state(store, _ORIGIN, added_on=None, rule_unknown=False, economies=_ECONOMIES)
    assert (reading.state, reading.shared) == (ObligationState.OWED, False)


@pytest.mark.parametrize("floor", ["3d", "30d"])
def test_a_row_broken_before_the_ruling_still_keeps_its_files(
    store: ConcreteAcquireStore, tmp_path: Path, floor: str
) -> None:
    """Its figures free nothing, met or not: the stamp keeps, as it did."""
    folder = _folder(tmp_path)
    now = int(time.time())
    store.seed.add(_row(str(folder), added_at=now - 4 * 86_400, breached_at=None))
    row = store.seed.find_active_by_hash(_CROSS)
    assert row is not None and row.id is not None
    store.seed.record_observed(row.id, 0.0, 4 * 86_400, now)
    row = store.seed.find_active_by_hash(_CROSS)
    assert row is not None
    economies = {"draupnirr": TrackerEconomyConfig(target_ratio=2.0, min_seed_time=floor)}
    broken = dataclasses.replace(row, breached_at=now)
    assert not files_hold(broken, economies, now=None).met
