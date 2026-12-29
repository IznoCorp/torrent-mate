"""No torrent of ours without its obligation, no obligation of a torrent never added.

The grab pass over a real orchestrator, a real store and a fake client: what stands in ``seed_obligation`` at
the instant of the add, after a refused one, after a crash on either side of it, and after a write that
fails. Invented media and trackers only.
"""

from __future__ import annotations

import base64
import json
import sqlite3
import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import requests
from requests.adapters import HTTPAdapter

from personalscraper.acquire._dedup import SearchOutcome
from personalscraper.acquire.domain import SeedObligation, WantedItem
from personalscraper.acquire.events import (
    GrabFailed,
    SeedObligationBreached,
    SeedObligationRecorded,
    SeedObligationReleased,
)
from personalscraper.acquire.grab_obligation import unconfirmed
from personalscraper.acquire.obligation_backfill import backfill_obligations
from personalscraper.acquire.obligations import DEFAULT_CONFIRM_ABSENT_AFTER_S, DEFAULT_SEED_RULE, sweep_obligations
from personalscraper.acquire.orchestrator import GrabOrchestrator
from personalscraper.acquire.reconcile import reconcile_wanted
from personalscraper.acquire.service import AcquisitionService
from personalscraper.acquire.store import ConcreteAcquireStore, _SeedSubStore, build_acquire_store
from personalscraper.api._contracts import ApiError
from personalscraper.api.torrent._base import TorrentItem, TorrentSource
from personalscraper.api.torrent._contracts import TorrentAdder
from personalscraper.api.torrent.qbittorrent import QBitClient
from personalscraper.api.torrent.transmission import TransmissionClient
from personalscraper.api.tracker._base import TrackerResult
from personalscraper.api.tracker._ranking import RankingConfig
from personalscraper.conf.models.acquire import AcquireConfig, BandwidthConfig
from personalscraper.conf.models.api_config import TrackerConfig, TrackerEconomyConfig, TrackerProviderConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.core.units import ByteSize
from tests._follows import follow_of

_HASH = "abcd" * 10
_TRACKER = "nebula"
_ECONOMY = TrackerEconomyConfig(target_ratio=1.0, min_ratio=0.8, min_seed_time=432_000)
_RESOLVE = "personalscraper.acquire._resolve_walk.resolve_source"


class _Crash(BaseException):
    """The process dies: nothing of the application catches it."""


class _Client:
    """A torrent client that says what stood in the store when it was handed a torrent."""

    def __init__(self, open_rows: Callable[[], int]) -> None:
        """Hold nothing.

        Args:
            open_rows: Counts the open obligations.
        """
        self._open_rows = open_rows
        self.held: dict[str, TorrentItem] = {}
        self.rows_at_add: list[int] = []
        self.lands = True
        self.fails: BaseException | None = None
        self.silent = False

    def add(self, source: TorrentSource, **_kwargs: object) -> str:
        """Take the torrent when it lands, then answer or fail."""
        self.rows_at_add.append(self._open_rows())
        if self.lands:
            self.hold()
        if self.fails is not None:
            raise self.fails
        return _HASH

    def hold(self) -> None:
        """Hold the torrent, downloading."""
        self.held[_HASH] = TorrentItem(
            hash=_HASH,
            name="Invented.Film.2031.MULTi.1080p",
            size_bytes=1_000,
            progress=0.1,
            state="downloading",
            category=None,
            tags=[_TRACKER],
        )

    def get_completed(self) -> list[TorrentItem]:
        """List the complete torrents."""
        return [item for item in self.held.values() if item.progress >= 1.0]

    def get_by_hashes(self, hashes: set[str]) -> list[TorrentItem]:
        """List the held torrents among *hashes*, or fail."""
        if self.silent:
            raise ApiError("qbittorrent", 0, "unreachable")
        return [item for key, item in self.held.items() if key in hashes]

    def get_all_hashes(self) -> set[str]:
        """List every held hash."""
        return set(self.held)


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """Yield a store on a temp acquire.db and close it afterwards."""
    s = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield s
    finally:
        s.close()


class _World:
    """One request, the grab pass and what it told."""

    def __init__(
        self, store: ConcreteAcquireStore, client: TorrentAdder | None = None, published: str | None = _HASH
    ) -> None:
        """Queue a film found on the tracker.

        Args:
            store: The acquire store.
            client: The torrent client; the fake one by default.
            published: The info-hash the tracker publishes for the release.
        """
        self.store = store
        self.events: list[object] = []
        self.bus = EventBus()
        for kind in (SeedObligationRecorded, SeedObligationReleased, SeedObligationBreached, GrabFailed):
            self.bus.subscribe(kind, self.events.append)
        self.client = _Client(lambda: len(store.seed.list_unreleased()))
        ref = MediaRef(tmdb_id=42)
        self.row = store.wanted.add(
            WantedItem(
                media_ref=ref,
                kind="movie",
                status="pending",
                enqueued_at=int(time.time()),
                followed_id=follow_of(store, ref, "movie"),
            )
        )
        store.wanted.record_search_outcome(self.row, "available", 1)
        store.wanted.set_status(self.row, "available")
        found = TrackerResult(
            provider=_TRACKER,
            tracker_id="7",
            title="Invented Film 2031 MULTi 1080p WEB x265-GRP",
            size=ByteSize(3_000_000_000),
            seeders=42,
            leechers=1,
            resolution="1080p",
            info_hash=published,
            download_url="/torrents/7/download",
        )
        registry = MagicMock()
        registry.search_candidates.return_value = SearchOutcome(results=[found], trackers_queried=1, trackers_errored=0)
        registry.transports.return_value = {_TRACKER: MagicMock()}
        config = MagicMock()
        config.acquire = AcquireConfig()
        config.tracker = TrackerConfig(providers={_TRACKER: TrackerProviderConfig(enabled=True, economy=_ECONOMY)})
        self.service = AcquisitionService(
            store=store,
            orchestrator=GrabOrchestrator(
                tracker_registry=registry,
                torrent_client=client or self.client,  # type: ignore[arg-type]
                event_bus=self.bus,
                ranking=RankingConfig(min_seeders=0),
                bandwidth=BandwidthConfig(),
            ),
            event_bus=self.bus,
            config=config,
        )

    def grab(self) -> None:
        """Run one grab pass."""
        source = MagicMock(spec=TorrentSource)
        source.info_hash = _HASH
        with patch(_RESOLVE, return_value=source):
            self.service.run()

    def sweep(self, now: float) -> None:
        """Run one obligation sweep.

        Args:
            now: The instant of the pass.
        """
        sweep_obligations(
            self.store,
            self.client,  # type: ignore[arg-type]
            now=int(now),
            rule=DEFAULT_SEED_RULE,
            event_bus=self.bus,
            scope=None,
            economies={_TRACKER: _ECONOMY},
        )

    def reconcile(self) -> None:
        """Run one reconciliation of the requests against the client."""
        ownership = MagicMock()
        ownership.owns_movie.return_value = False
        ownership.owns.return_value = False
        reconcile_wanted(self.store, ownership, dict(self.client.held), event_bus=self.bus)

    def rows(self) -> int:
        """Count every obligation, released ones included."""
        return len(self.store.seed.list_records())

    def told(self, kind: type) -> int:
        """Count the events of *kind*."""
        return sum(isinstance(event, kind) for event in self.events)

    def status(self) -> str:
        """The request's status."""
        row = self.store.wanted.get(self.row)
        assert row is not None
        return row.status


@pytest.fixture
def world(store: ConcreteAcquireStore) -> _World:
    """One request ready to be grabbed."""
    return _World(store)


def test_the_obligation_stands_before_the_client_is_handed_the_torrent(world: _World) -> None:
    """The row is there at the instant of the add, and is said once the torrent is in."""
    world.grab()

    assert world.client.rows_at_add == [1]
    assert world.status() == "grabbed"
    [row] = world.store.seed.list_unreleased()
    assert (row.info_hash, row.source_tracker, row.min_seed_time_s) == (_HASH, _TRACKER, 432_000)
    assert world.told(SeedObligationRecorded) == 1


@pytest.mark.parametrize("error", [sqlite3.OperationalError("locked"), sqlite3.IntegrityError("refused")])
def test_an_obligation_that_cannot_be_written_stops_the_grab(
    world: _World, monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    """Nothing is handed to the client, the request says why and is taken at the next pass."""
    with monkeypatch.context() as broken:
        broken.setattr(_SeedSubStore, "add_if_absent", MagicMock(side_effect=error))
        world.grab()

    assert world.client.rows_at_add == []
    row = world.store.wanted.get(world.row)
    assert row is not None
    assert (row.status, row.grabbed_hash) == ("available", None)
    assert world.store.wanted.grab_reason(world.row) == "obligation_unwritten"
    assert world.told(GrabFailed) == 1

    world.grab()
    assert world.status() == "grabbed"
    assert world.client.rows_at_add == [1]


def test_a_refused_add_ends_its_obligation(world: _World) -> None:
    """The client answered no and holds nothing: nothing is owed, nothing is said to have left."""
    world.client.lands = False
    world.client.fails = ApiError("qbittorrent", 415, "corrupt")

    world.grab()

    assert world.client.rows_at_add == [1]
    assert world.rows() == 0
    assert world.told(SeedObligationRecorded) == world.told(SeedObligationReleased) == 0
    assert world.status() == "available"


def test_a_refused_add_leaves_an_obligation_it_did_not_write(world: _World) -> None:
    """The row of an earlier life of the same torrent is not the grab's to end."""
    world.store.seed.add(
        SeedObligation(info_hash=_HASH, source_tracker=_TRACKER, min_seed_time_s=432_000, min_ratio=0.8, added_at=1)
    )
    world.client.lands = False
    world.client.fails = ApiError("qbittorrent", 415, "corrupt")

    world.grab()

    assert world.rows() == 1


def test_an_add_nobody_can_tell_of_keeps_its_obligation_until_the_client_says(world: _World) -> None:
    """Unreachable after a broken add: the row stays, and goes after two readings without the torrent."""
    broken = ApiError("qbittorrent", 0, "timed out")
    broken.__cause__ = TimeoutError()
    world.client.lands = False
    world.client.fails = broken

    world.grab()
    assert world.rows() == 1

    now = time.time()
    world.sweep(now)
    assert world.rows() == 1, "one reading without the torrent proves nothing"
    world.sweep(now + DEFAULT_CONFIRM_ABSENT_AFTER_S)

    assert world.rows() == 0
    assert world.told(SeedObligationReleased) == world.told(SeedObligationBreached) == 0


def test_a_torrent_that_landed_late_keeps_its_obligation(world: _World) -> None:
    """Listed by a later reading, it is an obligation like any other: its leaving is said as one."""
    broken = ApiError("qbittorrent", 0, "timed out")
    broken.__cause__ = TimeoutError()
    world.client.lands = False
    world.client.fails = broken
    world.grab()
    world.client.hold()

    now = time.time()
    world.sweep(now)
    world.client.held.clear()
    world.sweep(now + 60)
    world.sweep(now + 60 + DEFAULT_CONFIRM_ABSENT_AFTER_S)

    assert world.rows() == 1
    assert world.told(SeedObligationReleased) == 1


def test_a_crash_before_the_torrent_landed_leaves_nothing_owed(world: _World, monkeypatch: pytest.MonkeyPatch) -> None:
    """The next passes read the client without it: the request is searched again and the row is gone."""
    world.client.lands = False
    world.client.fails = _Crash()
    with pytest.raises(_Crash):
        world.grab()
    assert (world.status(), world.rows()) == ("searching", 1)

    world.reconcile()
    assert (world.status(), world.rows()) == ("searching", 1)
    later = time.time() + DEFAULT_CONFIRM_ABSENT_AFTER_S + 1
    monkeypatch.setattr("personalscraper.acquire.reconcile.time.time", lambda: later)
    world.reconcile()

    assert (world.status(), world.rows()) == ("pending", 0)


def test_a_crash_after_the_torrent_landed_finds_its_obligation_written(world: _World) -> None:
    """The torrent is in the client, its row with it, before anything is reconciled."""
    world.client.fails = _Crash()
    with pytest.raises(_Crash):
        world.grab()

    assert len(world.store.seed.list_unreleased()) == 1
    world.reconcile()

    assert world.status() == "grabbed"
    assert len(world.store.seed.list_unreleased()) == 1


def test_the_release_added_again_is_not_withdrawn_by_the_absence_of_the_first_add(world: _World) -> None:
    """A second add of the same release starts the clock again."""
    broken = ApiError("qbittorrent", 0, "timed out")
    broken.__cause__ = TimeoutError()
    world.client.lands = False
    world.client.fails = broken
    world.grab()
    now = time.time()
    world.sweep(now)

    world.grab()
    world.sweep(now + DEFAULT_CONFIRM_ABSENT_AFTER_S)

    assert world.rows() == 1


def test_a_back_fill_the_store_refuses_is_said(world: _World, monkeypatch: pytest.MonkeyPatch) -> None:
    """A torrent of ours the pass could not give its row is counted, not passed over."""
    world.client.hold()
    item = world.client.held[_HASH]
    world.client.held[_HASH] = replace(item, progress=1.0, added_on=datetime.fromtimestamp(1_800_000_000))
    monkeypatch.setattr(_SeedSubStore, "add_if_absent", MagicMock(side_effect=sqlite3.OperationalError("locked")))

    report = backfill_obligations(
        world.store,
        world.client,  # type: ignore[arg-type]
        now=1_800_000_100,
        scope=None,
        tracker_of=lambda _item: _TRACKER,
        economies={_TRACKER: _ECONOMY},
    )

    assert (report.backfilled, report.failed) == (0, 1)


# ── the real clients, over a transport that breaks ───────────────────────────


class _Daemon:
    """The daemon behind a real client, at the HTTP adapter: what it holds, and what its answers come to.

    Attributes:
        held: The info-hashes it holds.
        lands: Whether it takes a torrent it is sent.
        answer: What the next add comes to: an error of the transport, or a status with its body; ``None`` succeeds.
        gone: Whether it answers nothing any more once an add was sent.
        status: Transmission's status of every torrent held: 4 downloads, 6 seeds.
    """

    def __init__(self) -> None:
        """Hold nothing, and answer."""
        self.held: set[str] = set()
        self.lands = True
        self.answer: Exception | tuple[int, str] | None = None
        self.gone = False
        self.status = 4
        self._cut = False

    def send(self, request: requests.PreparedRequest, **_kwargs: object) -> requests.Response:
        """Answer one request of a real client's session.

        Raises:
            requests.RequestException: The connection broke.
        """
        if self._cut:
            raise requests.ConnectionError("connection refused")
        url, body = str(request.url), request.body
        sent = body.decode() if isinstance(body, bytes) else str(body or "")
        if url.endswith("/transmission/rpc"):
            return self._rpc(request, json.loads(sent))
        if url.endswith("/auth/login"):
            return _response(request, 200, "Ok.", cookie="SID=1")
        if url.endswith("/torrents/add"):
            broken = self._take(sent)
            return _response(request, *broken) if broken else _response(request, 200, "Ok.")
        if url.endswith("/torrents/info"):
            return _response(request, 200, json.dumps([self._entry(one) for one in sorted(self.held)]))
        return _response(request, 200, "v5.0.0" if url.endswith("/app/version") else "2.11.0")

    def _rpc(self, request: requests.PreparedRequest, asked: dict[str, dict[str, object]]) -> requests.Response:
        """Answer Transmission's single endpoint."""
        said: dict[str, object] = {"version": "4.0.0", "rpc-version": 17}
        if str(asked["method"]) == "torrent-add":
            broken = self._take(str(asked["arguments"]["filename"]))
            if broken:
                return _response(request, *broken)
            said = {"torrent-added": {"id": 1, "name": "x", "hashString": _HASH}}
        if str(asked["method"]) == "torrent-get":
            # The fields asked for and no other: the library raises on reading one that was not.
            fields = set(asked["arguments"]["fields"])  # type: ignore[call-overload]
            known = [{**self._entry(one), "hashString": one, "id": 1} for one in sorted(self.held)]
            said = {"torrents": [{key: one[key] for key in one if key in fields} for one in known]}
        return _response(request, 200, json.dumps({"result": "success", "arguments": said}))

    def _take(self, sent: str) -> tuple[int, str] | None:
        """Take the torrent when it lands, then break or refuse as told, once.

        Raises:
            Exception: The transport's error.
        """
        answer, self.answer = self.answer, None
        if self.lands:
            self.held.add(next(one for one in (_HASH, _OTHER) if one in sent))
        self._cut = self.gone
        if isinstance(answer, Exception):
            raise answer
        return answer

    def _entry(self, info_hash: str) -> dict[str, object]:
        """One torrent as both clients list it."""
        return {
            "hash": info_hash,
            "name": "x",
            "size": 1000,
            "progress": 0.1,
            "state": "downloading",
            "tags": _TRACKER,
            "category": "",
            "content_path": "",
            "totalSize": 1000,
            "percentDone": 0.1,
            "status": self.status,
            "downloadDir": "/d",
            "addedDate": 1_800_000_000,
            "rateUpload": 0,
            "uploadRatio": 0.0,
            "labels": ["", _TRACKER],
            "error": 0,
            "errorString": "",
            "eta": 60,
            "secondsSeeding": 0,
            "doneDate": 0,
        }


def _response(request: requests.PreparedRequest, status: int, body: str, cookie: str = "") -> requests.Response:
    """Build an HTTP answer."""
    answer = requests.Response()
    answer.status_code, answer._content, answer.request, answer.url = status, body.encode(), request, str(request.url)
    answer.raw = MagicMock()
    answer.headers["Content-Type"] = "application/json" if body[:1] in "[{" else "text/plain"
    if cookie:
        answer.cookies.set(*cookie.split("="))
    return answer


_OTHER = "dcba" * 10


@pytest.fixture
def daemon(monkeypatch: pytest.MonkeyPatch) -> _Daemon:
    """The daemon every real client of the test talks to; no pause between a library's own tries."""
    daemon = _Daemon()
    monkeypatch.setattr(HTTPAdapter, "send", lambda _self, request, **kwargs: daemon.send(request, **kwargs))
    return daemon


@pytest.fixture(params=["qbittorrent", "transmission"])
def real_client(request: pytest.FixtureRequest, daemon: _Daemon) -> TorrentAdder:
    """The application's own client class, its library under it, over the test's transport."""
    if request.param == "qbittorrent":
        return QBitClient("127.0.0.1", 1, "u", "p")
    return TransmissionClient("127.0.0.1", 1, "u", "p")


def _grab(world: _World, *hashes: str) -> None:
    """Run one grab pass, each request being handed the next payload.

    Args:
        world: The requests.
        *hashes: The payloads' own hashes.
    """
    sources = [TorrentSource.from_magnet(f"magnet:?xt=urn:btih:{one}") for one in hashes]
    with patch(_RESOLVE, side_effect=sources):
        world.service.run()


_LOST = [
    pytest.param(requests.ConnectionError("reset by peer"), id="connection"),
    pytest.param(requests.ReadTimeout("timed out"), id="timeout"),
    pytest.param((502, "<html>bad gateway</html>"), id="gateway"),
]


@pytest.mark.parametrize("lost", _LOST)
def test_an_add_whose_answer_was_lost_is_a_grab(
    store: ConcreteAcquireStore, daemon: _Daemon, real_client: TorrentAdder, lost: Exception | tuple[int, str]
) -> None:
    """The client took the torrent and its answer never came: the request is grabbed, not searched again."""
    world = _World(store, real_client)
    daemon.answer = lost

    _grab(world, _HASH)

    assert daemon.held == {_HASH}
    assert world.status() == "grabbed"
    assert [row.info_hash for row in store.seed.list_unreleased()] == [_HASH]


@pytest.mark.parametrize("lost", _LOST)
def test_an_add_lost_with_its_client_keeps_its_obligation(
    store: ConcreteAcquireStore, daemon: _Daemon, real_client: TorrentAdder, lost: Exception | tuple[int, str]
) -> None:
    """The client does not answer after the add either: whether it holds the torrent is unknown, the row stays."""
    world = _World(store, real_client)
    daemon.answer, daemon.gone = lost, True

    _grab(world, _HASH)

    assert world.status() == "available"
    assert [row.info_hash for row in store.seed.list_unreleased()] == [_HASH]


def test_one_broken_add_leaves_the_pass_to_the_other_requests(
    store: ConcreteAcquireStore, daemon: _Daemon, real_client: TorrentAdder, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first release's add breaks and lands nowhere; the second request is taken by the same pass."""
    world = _World(store, real_client, published=None)
    ref = MediaRef(tmdb_id=43)
    second = store.wanted.add(
        WantedItem(
            media_ref=ref,
            kind="movie",
            status="pending",
            enqueued_at=int(time.time()),
            followed_id=follow_of(store, ref, "movie"),
        )
    )
    store.wanted.record_search_outcome(second, "available", 1)
    store.wanted.set_status(second, "available")
    monkeypatch.setattr(real_client, "add", _broken_once(real_client, daemon))

    _grab(world, _HASH, _OTHER)

    assert daemon.held == {_OTHER}
    taken = [row.status for row in map(store.wanted.get, (world.row, second)) if row is not None]
    assert sorted(taken) == ["available", "grabbed"]


def _broken_once(client: TorrentAdder, daemon: _Daemon) -> Callable[..., str]:
    """The client's own add, whose first call finds every connection refused, the library's own tries included.

    Args:
        client: The real client.
        daemon: The daemon it talks to.

    Returns:
        The add.
    """
    add, calls = client.add, iter(range(9))

    def adding(source: TorrentSource, **kwargs: object) -> str:
        daemon._cut = next(calls) == 0
        try:
            return add(source, **kwargs)  # type: ignore[arg-type]
        finally:
            daemon._cut = False

    return adding


def test_a_refusal_of_the_real_client_ends_its_obligation(
    store: ConcreteAcquireStore, daemon: _Daemon, real_client: TorrentAdder
) -> None:
    """Answered no, by its own words: nothing is held and nothing is owed."""
    world = _World(store, real_client)
    daemon.lands = False
    refused = json.dumps({"result": "invalid or corrupt torrent file", "arguments": {}})
    daemon.answer = (200, refused if isinstance(real_client, TransmissionClient) else "Fails.")

    _grab(world, _HASH)

    assert world.status() == "available"
    assert world.rows() == 0


# ── the hash the client reports, whatever the tracker publishes ──────────────


@pytest.mark.parametrize(
    "published",
    [base64.b32encode(bytes.fromhex(_HASH)).decode(), _HASH.upper(), "not-a-hash", "", None],
    ids=["base32", "capitals", "invalid", "empty", "none"],
)
def test_the_obligation_names_the_hash_the_client_reports(store: ConcreteAcquireStore, published: str | None) -> None:
    """Under any spelling of the tracker's the row and the intent carry the payload's own hash, and stay."""
    world = _World(store, published=published)

    world.grab()

    row = store.wanted.get(world.row)
    assert row is not None and (row.status, row.grabbed_hash) == ("grabbed", _HASH)
    assert store.seed.find_active_by_hash(_HASH) is not None
    now = time.time()
    world.sweep(now)
    world.sweep(now + DEFAULT_CONFIRM_ABSENT_AFTER_S)
    assert [one.info_hash for one in store.seed.list_unreleased()] == [_HASH]


@pytest.mark.parametrize("published", [_HASH, None])
def test_a_payload_with_no_hash_of_its_own_is_not_added(store: ConcreteAcquireStore, published: str | None) -> None:
    """Whatever the tracker publishes, nothing would name the torrent the client holds: it is not taken."""
    world = _World(store, published=published)
    with patch(_RESOLVE, return_value=TorrentSource.from_magnet("magnet:?dn=Invented")):
        world.service.run()

    assert world.client.rows_at_add == [] and world.rows() == 0
    assert (world.status(), store.wanted.grab_reason(world.row)) == ("available", "hash_underivable")


def test_a_reconciliation_that_finds_the_torrent_drops_its_mark(world: _World) -> None:
    """The client lists it: its obligation is no longer one a later absence could withdraw."""
    world.client.fails = _Crash()
    with pytest.raises(_Crash):
        world.grab()
    assert unconfirmed(world.store) != {}

    world.reconcile()

    assert unconfirmed(world.store) == {}


def test_transmission_lists_what_it_holds(daemon: _Daemon) -> None:
    """Its listings ask the library for every field they read: one left out made each of them fail."""
    client = TransmissionClient("127.0.0.1", 1, "u", "p")
    daemon.held = {_HASH}

    assert [one.hash for one in client.get_by_hashes({_HASH})] == [_HASH]
    daemon.status = 6
    assert [one.hash for one in client.get_completed()] == [_HASH]
