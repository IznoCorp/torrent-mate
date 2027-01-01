"""A dead download that received nothing is switched on a PROOF the network worked, not on one instant's rate.

The case seen on 2027-01-01: two films taken from a tracker with one seeder that never connects stayed at 0 %.
Every pass was withheld, ``client_idle`` at the second it ran, or ``all_stalled`` for the two dead films, and each
withholding dated the marks again, while twelve other torrents had finished since the films stopped.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from rich.console import Console

from personalscraper.acquire._reswitch import (
    DEFAULT_DEAD_AFTER_S,
    record_client_connection,
    reswitch_due,
    reswitch_stalled,
)
from personalscraper.acquire.events import GrabReswitched
from personalscraper.acquire.service import AcquisitionService
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api.torrent._base import TorrentItem
from personalscraper.commands.acquisition_surroundings import reswitch_before_run
from personalscraper.commands.supervise import _switch_asker
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.schedules import SchedulesConfig
from personalscraper.core.event_bus import EventBus
from tests.acquire.test_reswitch import _grab_row, _Journal, _ListingClient, _torrent

_NOW = 2_000_000_000.0
_HOUR = 3_600
#: The stall began three hours before the pass judged: past the two-hour deadline.
_SINCE = int(_NOW - 3 * _HOUR)
_ADDED = _NOW - 4 * _HOUR


@pytest.fixture(autouse=True)
def _positive_readings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Read every download root as a mounted volume with room to spare, unless a test says otherwise."""
    monkeypatch.setattr("personalscraper.acquire._reswitch.is_mounted", lambda _path: True)
    monkeypatch.setattr("personalscraper.acquire._reswitch._free_bytes", lambda _path: 10**15)


@pytest.fixture
def db(tmp_path: Path) -> Path:
    """The acquire store's file, so a test can open it again as a restarted process does."""
    return tmp_path / "acquire.db"


@pytest.fixture
def store(db: Path) -> Iterator[ConcreteAcquireStore]:
    """A store whose last pass read the client connected twelve hours before ``_NOW``."""
    opened = build_acquire_store(AcquireConfig(db_path=db))
    opened.stall_watch.record_read_pass(int(_NOW - 12 * _HOUR))
    try:
        yield opened
    finally:
        opened.close()


def _dead(store: ConcreteAcquireStore, info_hash: str, tvdb_id: int = 1, *, since: int = _SINCE) -> TorrentItem:
    """A grabbed film that received nothing, stalled since *since* with a seeder announced that never connects."""
    _grab_row(store, info_hash, tvdb_id=tvdb_id)
    store.stall_watch.mark(info_hash, since, 0.0)
    item = _torrent(info_hash, swarm_seeds=1, added_on_ts=_ADDED)
    item.downloaded_bytes = 0
    return item


def _finished(info_hash: str, at: int, *, downloaded: int = 4_000) -> TorrentItem:
    """Another torrent of the client that finished at *at*, having received *downloaded* bytes."""
    item = _torrent(info_hash, state="stalledUP", progress=1.0, added_on_ts=_ADDED)
    item.completion_on = at
    item.downloaded_bytes = downloaded
    return item


def _run(store: ConcreteAcquireStore, client: _ListingClient, now: float = _NOW, **extra: object):
    """Run the real pass on *client*."""
    seen: list[GrabReswitched] = []
    bus = EventBus()
    bus.subscribe(GrabReswitched, seen.append)
    return reswitch_stalled(store, client, now, event_bus=bus, scope=None, journal=_Journal([]), **extra)  # type: ignore[arg-type]


def _since(store: ConcreteAcquireStore, info_hash: str) -> int | None:
    """Since."""
    mark = store.stall_watch.get(info_hash)
    return None if mark is None else mark.stalled_since


# ── idle client ─────────────────────────────────────────────────────────────────


def test_an_idle_client_with_a_torrent_finished_since_the_stall_switches_the_lone_dead_download(
    store: ConcreteAcquireStore,
) -> None:
    """An idle client with a torrent finished since the stall switches the lone dead download."""
    dead = _dead(store, "dead0001")
    client = _ListingClient([dead, _finished("done0001", _SINCE + 600)], transfer=0)

    summary = _run(store, client)

    assert (summary.reswitched, summary.withheld) == (1, None)
    assert client.deleted == ["dead0001"]


def test_bytes_the_frequent_reader_saw_since_the_stall_prove_the_network_after_a_restart(
    store: ConcreteAcquireStore, db: Path
) -> None:
    """The proof is in the store: a process restarted between the proof and the pass still has it."""
    dead = _dead(store, "dead0001")
    record_client_connection(store, _ListingClient([dead], transfer=1), _SINCE + 600)
    restarted = build_acquire_store(AcquireConfig(db_path=db))
    try:
        # The restarted process reads the connection up for one whole deadline again.
        for at in range(int(_NOW - DEFAULT_DEAD_AFTER_S), int(_NOW) + 1, 240):
            record_client_connection(restarted, _ListingClient([dead], transfer=0), at)
        client = _ListingClient([dead], transfer=0)

        summary = _run(restarted, client)
    finally:
        restarted.close()

    assert (summary.reswitched, summary.withheld) == (1, None)


def test_an_idle_client_with_no_proof_switches_nothing_and_never_dates_the_mark_again(
    store: ConcreteAcquireStore,
) -> None:
    """An idle client with no proof switches nothing and never dates the mark again."""
    dead = _dead(store, "dead0001")
    client = _ListingClient([dead], transfer=0)

    for step in range(3):
        summary = _run(store, client, _NOW + step * _HOUR)
        assert (summary.reswitched, summary.withheld) == (0, "client_idle")

    assert client.deleted == []
    assert _since(store, "dead0001") == _SINCE

    # The first sign the network works switches it at the next pass.
    client = _ListingClient([dead, _finished("done0001", int(_NOW + 3 * _HOUR))], transfer=0)
    assert _run(store, client, _NOW + 4 * _HOUR).reswitched == 1


@pytest.mark.parametrize(
    "other",
    [
        _finished("done0001", _SINCE - 60),
        # A cross-seed is « completed » the second it is added, without a byte from the network.
        _finished("done0001", _SINCE + 600, downloaded=0),
    ],
    ids=["finished-before-the-stall", "received-nothing"],
)
def test_a_completion_that_proves_nothing_switches_nothing(store: ConcreteAcquireStore, other: TorrentItem) -> None:
    """A completion that proves nothing switches nothing."""
    client = _ListingClient([_dead(store, "dead0001"), other], transfer=0)

    assert _run(store, client).withheld == "client_idle"
    assert client.deleted == []


def test_a_download_that_received_something_keeps_the_idle_rule(store: ConcreteAcquireStore) -> None:
    """Only a download that owes nothing is switched on a proof; one that received bytes waits as before."""
    dead = _dead(store, "dead0001")
    dead.downloaded_bytes = 1
    client = _ListingClient([dead, _finished("done0001", _SINCE + 600)], transfer=0)

    assert _run(store, client).withheld == "client_idle"
    assert client.deleted == [] and _since(store, "dead0001") == int(_NOW)


def test_a_download_not_yet_past_the_deadline_is_not_switched_on_a_proof(store: ConcreteAcquireStore) -> None:
    """A download not yet past the deadline is not switched on a proof."""
    dead = _dead(store, "dead0001", since=int(_NOW - _HOUR))
    client = _ListingClient([dead, _finished("done0001", int(_NOW - 60))], transfer=0)

    assert _run(store, client).reswitched == 0
    assert client.deleted == []


# ── every incomplete download dead ──────────────────────────────────────────────


def test_every_incomplete_download_dead_is_switched_when_the_network_is_proved(store: ConcreteAcquireStore) -> None:
    """Every incomplete download dead is switched when the network is proved."""
    first, second = _dead(store, "dead0001", 1), _dead(store, "dead0002", 2)
    client = _ListingClient([first, second, _finished("done0001", _SINCE + 600)])

    summary = _run(store, client)

    assert (summary.reswitched, summary.withheld) == (2, None)
    assert sorted(client.deleted) == ["dead0001", "dead0002"]


def test_every_incomplete_download_dead_without_proof_is_kept_with_its_marks(store: ConcreteAcquireStore) -> None:
    """Every incomplete download dead without proof is kept with its marks."""
    first, second = _dead(store, "dead0001", 1), _dead(store, "dead0002", 2)
    client = _ListingClient([first, second], transfer=0)
    # The client transfers at no second of the pass and nothing finished: no proof.
    summary = _run(store, client)

    assert summary.withheld == "client_idle" and client.deleted == []
    assert [_since(store, h) for h in ("dead0001", "dead0002")] == [_SINCE, _SINCE]


def test_one_dead_download_proved_and_one_not_switches_the_proved_one_and_says_the_other(
    store: ConcreteAcquireStore,
) -> None:
    """One dead download proved and one not switches the proved one and says the other."""
    old = _dead(store, "dead0001", 1)
    young = _dead(store, "dead0002", 2, since=_SINCE + 1_200)
    # Between the two stalls: a proof for the older alone.
    client = _ListingClient([old, young, _finished("done0001", _SINCE + 600)], transfer=0)
    young.added_on = old.added_on

    summary = _run(store, client, _NOW + _HOUR)

    assert summary.reswitched == 1 and client.deleted == ["dead0001"]
    assert store.stall_watch.withheld(["dead0002"])["dead0002"].reason == "client_idle"
    assert _since(store, "dead0002") == _SINCE + 1_200


# ── outages delete nothing, whatever was proved ─────────────────────────────────


def _down(**readings: object) -> Callable[[list[TorrentItem]], _ListingClient]:
    """Down."""
    return lambda items: _ListingClient(items, **readings)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("client_of", "code"),
    [
        (_down(connection="disconnected", transfer=0), "client_disconnected"),
        (_down(connection=RuntimeError("down"), transfer=0), "connection_unreadable"),
        (_down(connection="", transfer=0), "connection_unknown"),
        (_down(lookup_raises=True), "client_unavailable"),
        (_down(transfer=None), "transfer_unreadable"),
    ],
    ids=["network", "unreadable", "vpn-unknown", "client", "no-rate"],
)
def test_an_outage_deletes_nothing_even_with_a_proof(
    store: ConcreteAcquireStore, client_of: Callable[[list[TorrentItem]], _ListingClient], code: str
) -> None:
    """An outage deletes nothing even with a proof."""
    client = client_of([_dead(store, "dead0001"), _finished("done0001", _SINCE + 600)])

    assert _run(store, client).withheld == code
    assert client.deleted == []


@pytest.mark.parametrize(
    ("patch", "code"),
    [
        (("_free_bytes", lambda _path: 0), "disk_full"),
        (("is_mounted", lambda _path: False), "download_root_unmounted"),
    ],
)
def test_a_disk_outage_deletes_nothing_even_with_a_proof(
    store: ConcreteAcquireStore, monkeypatch: pytest.MonkeyPatch, patch: tuple[str, object], code: str
) -> None:
    """A disk outage deletes nothing even with a proof."""
    monkeypatch.setattr(f"personalscraper.acquire._reswitch.{patch[0]}", patch[1])
    monkeypatch.setattr("personalscraper.acquire._reswitch.names_a_volume", lambda _path: True)
    dead = _dead(store, "dead0001")
    dead.size_bytes = 1_000
    client = _ListingClient([dead, _finished("done0001", _SINCE + 600)])

    assert _run(store, client).withheld == code
    assert client.deleted == []


def test_a_silence_of_the_passes_or_of_the_connection_deletes_nothing_even_with_a_proof(
    store: ConcreteAcquireStore,
) -> None:
    """A silence of the passes or of the connection deletes nothing even with a proof."""
    dead = _dead(store, "dead0001")
    client = _ListingClient([dead, _finished("done0001", _SINCE + 600)], transfer=0)
    # The frequent reader saw the connection come back half an hour ago.
    store.stall_watch.record_connection(int(_NOW - 1_800), True, 7_200)
    assert _run(store, client).withheld == "connection_recent"

    store.stall_watch.record_connection(int(_NOW), True, 7_200)
    store.stall_watch.record_read_pass(int(_NOW - 14 * _HOUR))
    assert _run(store, client).withheld in ("pass_gap", "connection_recent")
    assert client.deleted == []


# ── a switch that finds no other release ────────────────────────────────────────


@pytest.mark.parametrize(
    ("answer", "cause"), [(False, "no_other_release"), (None, "search_unanswered")], ids=["none", "unanswered"]
)
def test_a_download_with_no_other_release_is_kept_and_says_it(
    store: ConcreteAcquireStore, answer: bool | None, cause: str
) -> None:
    """A download with no other release is kept and says it."""
    dead = _dead(store, "dead0001")
    client = _ListingClient([dead, _finished("done0001", _SINCE + 600)], transfer=0)

    summary = _run(store, client, other_release=lambda *_: answer)

    assert summary.reswitched == 0 and client.deleted == []
    assert getattr(summary, cause) == (dead.name,)
    row = store.wanted.list_grabbed()[0]
    assert row.grabbed_hash == "dead0001"
    assert store.wanted.list_tried_hashes(row.id) == ()  # type: ignore[arg-type]
    assert store.stall_watch.withheld(["dead0001"])["dead0001"].reason == cause


def test_a_download_with_another_release_is_switched_and_names_its_row(store: ConcreteAcquireStore) -> None:
    """A download with another release is switched and names its row."""
    dead = _dead(store, "dead0001")
    asked: list[tuple[str, str]] = []
    client = _ListingClient([dead, _finished("done0001", _SINCE + 600)], transfer=0)

    summary = _run(store, client, other_release=lambda _id, hash_, name: asked.append((hash_, name)) or True)

    assert asked == [("dead0001", dead.name)]
    assert summary.reswitched == 1 and len(summary.switched_rows) == 1


# ── what the frequent reader asks ───────────────────────────────────────────────


def _due(store: ConcreteAcquireStore, client: _ListingClient, now: float = _NOW) -> bool:
    """Due."""
    return reswitch_due(store, client, now, scope=None)


def test_a_dead_download_asks_a_pass_as_soon_as_the_deadline_and_a_proof_are_there(
    store: ConcreteAcquireStore,
) -> None:
    """A dead download asks a pass as soon as the deadline and a proof are there."""
    dead = _dead(store, "dead0001", since=int(_NOW - DEFAULT_DEAD_AFTER_S - 1))
    assert _due(store, _ListingClient([dead], transfer=0)) is False

    client = _ListingClient([dead, _finished("done0001", int(_NOW - 60))], transfer=0)
    assert _due(store, client) is True
    # Asked once: not again at the next cycle.
    assert _due(store, client, _NOW + 60) is False


def test_a_stall_no_pass_has_dated_yet_asks_one_so_its_deadline_starts(store: ConcreteAcquireStore) -> None:
    """A stall no pass has dated yet asks one so its deadline starts."""
    dead = _dead(store, "dead0001")
    store.stall_watch.clear("dead0001")

    assert _due(store, _ListingClient([dead], transfer=0)) is True


def test_a_download_kept_for_want_of_another_release_waits_a_deadline_before_asking_again(
    store: ConcreteAcquireStore,
) -> None:
    """A download kept for want of another release waits a deadline before asking again."""
    dead = _dead(store, "dead0001")
    client = _ListingClient([dead, _finished("done0001", _SINCE + 600)], transfer=0)
    _run(store, client, other_release=lambda *_: False)

    assert _due(store, client, _NOW + _HOUR) is False
    assert _due(store, client, _NOW + DEFAULT_DEAD_AFTER_S) is True


def test_nothing_stalled_and_empty_asks_nothing(store: ConcreteAcquireStore) -> None:
    """Nothing stalled and empty asks nothing."""
    dead = _dead(store, "dead0001")
    dead.downloaded_bytes = 5

    assert _due(store, _ListingClient([dead])) is False


# ── the wiring ──────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("readings", "moved"),
    [({}, True), ({"transfer": 0}, False), ({"connection": "disconnected"}, False)],
    ids=["moving", "idle", "disconnected"],
)
def test_the_frequent_reader_keeps_when_bytes_last_moved(
    store: ConcreteAcquireStore, readings: dict[str, object], moved: bool
) -> None:
    """The frequent reader keeps when bytes last moved."""
    record_client_connection(store, _ListingClient([], **readings), _NOW)  # type: ignore[arg-type]

    assert store.stall_watch.moved_at() == (int(_NOW) if moved else None)


@pytest.mark.parametrize(
    ("verdict", "answer"),
    [
        (("available", "available", [("cafe", "Other")]), True),
        (("available", "available", [(None, "show s03e09 mkv")]), False),
        (("available", "available", [(None, "Show.S03E09.OTHER")]), True),
        (("not_found", "all_filtered", []), False),
        (("retryable", "no_seeders", []), False),
        (("retryable", "trackers_unavailable", []), None),
        (("terminal", "tracker_auth", []), None),
    ],
)
def test_another_release_is_asked_of_the_search_with_the_dead_one_excluded(
    store: ConcreteAcquireStore, verdict: tuple[str, str, list[tuple[str | None, str]]], answer: bool | None
) -> None:
    """Another release is asked of the search with the dead one excluded."""
    rowid = _grab_row(store, "dead0001")
    asked: list[frozenset[str]] = []
    disposition, outcome, releases = verdict

    def search(item: object, profile: object, *, exclude_hashes: frozenset[str]) -> object:
        asked.append(exclude_hashes)
        ranked = tuple((SimpleNamespace(info_hash=hash_, title=title), 1) for hash_, title in releases)
        return SimpleNamespace(disposition=disposition, outcome=outcome, ranked=ranked)

    service = SimpleNamespace(
        _store=store, _orchestrator=SimpleNamespace(search=search), _resolve_profile=lambda _item: None
    )

    said = AcquisitionService.offers_other_release(service, rowid, "DEAD0001", "Show.S03E09.mkv")  # type: ignore[arg-type]

    assert said is answer
    assert asked == [frozenset({"dead0001"})]


def test_a_switch_searches_its_row_at_once_so_the_same_pass_takes_the_replacement(
    store: ConcreteAcquireStore, tmp_path: Path
) -> None:
    """A switch searches its row at once so the same pass takes the replacement."""
    now = int(time.time())
    store.stall_watch.record_read_pass(now - 60)
    dead = _dead(store, "dead0001", since=now - 3 * _HOUR)
    dead.added_on = datetime.fromtimestamp(now - 4 * _HOUR)
    rowid = store.wanted.list_grabbed()[0].id
    searched: list[frozenset[int]] = []
    service = SimpleNamespace(
        offers_other_release=lambda *_: True,
        run_search=lambda *, wanted_ids: searched.append(wanted_ids),
    )
    acquire = SimpleNamespace(
        store=store,
        torrent_client=_ListingClient([dead, _finished("done0001", now - 600)], transfer=0),
        delete_authority=None,
        grab=SimpleNamespace(service=service),
    )

    reswitch_before_run(acquire, EventBus(), Console(quiet=True), tmp_path / "app.db", scope=None)  # type: ignore[arg-type]

    assert searched == [frozenset({rowid})]


@pytest.mark.parametrize(("enabled", "due", "asks"), [(True, True, 1), (True, False, 0), (False, True, 0)])
def test_the_supervisor_asks_a_grab_pass_only_when_one_is_due_and_the_schedule_is_on(
    monkeypatch: pytest.MonkeyPatch, enabled: bool, due: bool, asks: int
) -> None:
    """The supervisor asks a grab pass only when one is due and the schedule is on."""
    monkeypatch.setattr("personalscraper.acquire._reswitch.reswitch_due", lambda *_a, **_k: due)
    asked: list[object] = []
    services = SimpleNamespace(
        runs=SimpleNamespace(ask_acquisition=lambda _actor, job, **_k: asked.append(job)),
        credentials=SimpleNamespace(system_actor=lambda: None),
    )
    config = SimpleNamespace(
        schedules=SchedulesConfig(enabled=enabled), torrent=SimpleNamespace(active_scope=lambda: None)
    )

    _switch_asker(services, config, None, None)(_NOW)  # type: ignore[arg-type]

    assert len(asked) == asks
