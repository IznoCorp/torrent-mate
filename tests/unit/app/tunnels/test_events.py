"""Unit tests for the tunnels' events and the engine events' codes (K4b P16, DESIGN § 2.13, E4, E9).

Each move of a tunnel emits its event once, after it is persisted, naming the tunnel and its medium
(the media key, the season, the episode): the rung runner its admission, each rung entered, its
block, a rescrape's lift and its end; the tunnel service its opening, a resume and an abandon. The
Redis publisher carries every one of them to the stream as an envelope that reads back intact; the
engine's ``StepErrored``, ``VerifyItemDone`` and ``GrabFailed`` carry a code beside their free text.
"""

from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Iterator
from pathlib import Path

import fakeredis
import pytest

from personalscraper.acquire._dedup import SearchOutcome
from personalscraper.acquire.desired import QualityProfile
from personalscraper.acquire.events import GrabFailed
from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.model import TunnelAction
from personalscraper.app.tunnels.events import (
    PipelineState,
    PipelineStateChanged,
    TunnelAdmitted,
    TunnelBlocked,
    TunnelClosed,
    TunnelDone,
    TunnelProgressed,
    TunnelQueued,
    TunnelResumed,
    identity_of,
)
from personalscraper.app.tunnels.model import (
    BlockReason,
    ClosureReason,
    IllegalMove,
    Resumes,
    Rung,
    Tunnel,
    TunnelId,
    TunnelKind,
    TunnelState,
)
from personalscraper.app.tunnels.service import TunnelService
from personalscraper.app.tunnels.steps import (
    RungKernel,
    TunnelRunContext,
    TunnelRunOutcome,
    block_failed_execution,
    run_tunnel,
)
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.web import WebConfig
from personalscraper.config import Settings
from personalscraper.core._contracts import CircuitOpenError
from personalscraper.core.event_bus import Event, EventBus
from personalscraper.lock import acquire_tunnel_lock, release_tunnel_lock, tunnel_locks_dir_for
from personalscraper.pipeline import Pipeline
from personalscraper.pipeline_events import StepErrored
from personalscraper.subscribers.redis_stream import RedisEventPublisher
from personalscraper.verify.events import VerifyItemDone
from personalscraper.verify.run import run_verify, verify_one
from personalscraper.verify.verifier import Verifier
from tests.acquire.test_orchestrator import _make_orchestrator, _make_wanted
from tests.fixtures.config import CANONICAL_STAGING_DIRS
from tests.fixtures.event_bus import CollectingSubscriber
from tests.fixtures.event_decoder import event_from_envelope
from tests.pipeline.test_pipeline_lifecycle_events import _run_pipeline, _step_registry, _stub_app

_SYSTEM = Actor.system(
    InstanceCeiling(forbidden=frozenset(), read_only=False), account_id=AccountId("account-admin"), name="admin"
)

#: The rungs the fake kernels cover: every one but Plex, which has no kernel before P14.
_ENGINE_RUNGS = [rung for rung in Rung if rung is not Rung.PLEX]

#: The identity every event of the test's tunnel names.
_IDENTITY = {"tunnel_id": "tunnel-1", "media_key": "tvdb:81189", "season": 2, "episode": 5}


class _Recorder:
    """Every event the bus carries, in order."""

    def __init__(self, bus: EventBus) -> None:
        """Listen to every event on *bus*.

        Args:
            bus: The bus.
        """
        self.events: list[Event] = []
        bus.subscribe(Event, self.events.append)

    def kinds(self) -> list[type[Event]]:
        """The classes of the events seen, in order.

        Returns:
            One class per event.
        """
        return [type(event) for event in self.events]


@pytest.fixture
def store(tmp_path: Path) -> Iterator[AppStore]:
    """A fresh ``app.db`` on ``tmp_path``.

    Args:
        tmp_path: The test's temporary directory.

    Yields:
        The store.
    """
    app_store = AppStore(tmp_path / "app.db")
    try:
        yield app_store
    finally:
        app_store.close()


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    """The data directory the locks live under.

    Args:
        tmp_path: The test's temporary directory.

    Returns:
        ``<tmp>/data``, created.
    """
    path = tmp_path / "data"
    path.mkdir()
    return path


@pytest.fixture
def bus() -> EventBus:
    """The bus the events go to.

    Returns:
        A fresh bus.
    """
    return EventBus()


@pytest.fixture
def seen(bus: EventBus) -> _Recorder:
    """What the bus carries.

    Args:
        bus: The bus.

    Returns:
        The recorder.
    """
    return _Recorder(bus)


def _tunnel() -> Tunnel:
    """The test's tunnel, queued: an episode, identified.

    Returns:
        The tunnel.
    """
    return Tunnel(
        id=TunnelId("tunnel-1"),
        created_at=900,
        updated_at=900,
        info_hash="a" * 40,
        media_key="tvdb:81189",
        kind=TunnelKind.EPISODE,
        season=2,
        episode=5,
    )


def _passing(tunnel: Tunnel, medium: Path | None) -> Path | None:
    """A kernel that passes, the medium left where it is.

    Args:
        tunnel: The tunnel.
        medium: Where the medium is.

    Returns:
        ``None``: the medium did not move.
    """
    return None


def _kernels(raises_on: Rung | None = None) -> dict[Rung, RungKernel]:
    """A kernel per engine rung; the one of *raises_on* raises.

    Args:
        raises_on: The rung whose kernel raises, if any.

    Returns:
        The kernels by rung.
    """

    def broken(tunnel: Tunnel, medium: Path | None) -> Path | None:
        raise RuntimeError("the kernel broke")

    return {rung: broken if rung is raises_on else _passing for rung in _ENGINE_RUNGS}


def _context(store: AppStore, data_dir: Path, bus: EventBus, raises_on: Rung | None = None) -> TunnelRunContext:
    """The runner's context over the test's store, kernels and bus.

    Args:
        store: The store.
        data_dir: The data directory.
        bus: The bus the runner emits on.
        raises_on: The rung whose kernel raises, if any.

    Returns:
        The context.
    """
    return TunnelRunContext(
        tunnels=store.tunnels,
        kernels=_kernels(raises_on),
        data_dir=data_dir,
        event_bus=bus,
        clock=lambda: 1000.0,
        writer_running=lambda: False,
    )


def _identity(event: Event) -> dict[str, object]:
    """The identity fields an event carries.

    Args:
        event: A tunnel event.

    Returns:
        Its tunnel id, media key, season and episode.
    """
    return {name: getattr(event, name) for name in _IDENTITY}


class TestTheRunnerEmits:
    """The rung runner emits the admission, each rung entered, the block, the lift and the end."""

    def test_a_climb_emits_admitted_each_rung_once_then_done(
        self, store: AppStore, data_dir: Path, bus: EventBus, seen: _Recorder
    ) -> None:
        """A queued tunnel climbing every rung: admitted once, one progress per rung in order, done once."""
        store.tunnels.save(_tunnel())

        outcome = run_tunnel(TunnelId("tunnel-1"), _context(store, data_dir, bus))

        assert outcome is TunnelRunOutcome.DONE
        assert seen.kinds() == [TunnelAdmitted, *([TunnelProgressed] * len(_ENGINE_RUNGS)), TunnelDone]
        assert [event.rung for event in seen.events if isinstance(event, TunnelProgressed)] == _ENGINE_RUNGS
        assert all(_identity(event) == _IDENTITY for event in seen.events)

    def test_a_block_emits_its_reason_and_how_it_resumes_and_no_done(
        self, store: AppStore, data_dir: Path, bus: EventBus, seen: _Recorder
    ) -> None:
        """A kernel raising on the scrape: the climb up to it, then one ``TunnelBlocked`` step_error by hand."""
        store.tunnels.save(_tunnel())

        outcome = run_tunnel(TunnelId("tunnel-1"), _context(store, data_dir, bus, raises_on=Rung.SCRAPE))

        assert outcome is TunnelRunOutcome.BLOCKED
        up_to_scrape = _ENGINE_RUNGS[: _ENGINE_RUNGS.index(Rung.SCRAPE) + 1]
        assert seen.kinds() == [TunnelAdmitted, *([TunnelProgressed] * len(up_to_scrape)), TunnelBlocked]
        blocked = seen.events[-1]
        assert isinstance(blocked, TunnelBlocked)
        assert (blocked.reason, blocked.resumes) == (BlockReason.STEP_ERROR, Resumes.HAND)
        assert _identity(blocked) == _IDENTITY

    def test_the_block_is_emitted_after_it_is_persisted(self, store: AppStore, data_dir: Path, bus: EventBus) -> None:
        """A listener reading the store on ``TunnelBlocked`` finds the tunnel blocked: no event ahead of its write."""
        store.tunnels.save(_tunnel())
        states: list[object] = []

        def read_back(event: TunnelBlocked) -> None:
            stored = store.tunnels.get(event.tunnel_id)
            states.append(None if stored is None else stored.block_reason)

        bus.subscribe(TunnelBlocked, read_back)

        run_tunnel(TunnelId("tunnel-1"), _context(store, data_dir, bus, raises_on=Rung.INGEST))

        assert states == [BlockReason.STEP_ERROR]

    @pytest.mark.parametrize(
        ("failed_outside_kernels", "state"), [(False, TunnelState.RUNNING), (True, TunnelState.BLOCKED)]
    )
    def test_the_entry_is_announced_after_it_is_persisted(
        self, store: AppStore, data_dir: Path, bus: EventBus, failed_outside_kernels: bool, state: TunnelState
    ) -> None:
        """A listener reading the store on the admission and the progress finds the tunnel on the ingest.

        The climb's entry, and the one a failed execution enters for its block (one save holds both, so
        that tunnel is read blocked).
        """
        store.tunnels.save(_tunnel())
        read: list[tuple[type[Event], TunnelState | None, Rung | None]] = []

        def read_back(event: Event) -> None:
            stored = store.tunnels.get(TunnelId("tunnel-1"))
            assert stored is not None
            read.append((type(event), stored.state, stored.rungs[-1].rung if stored.rungs else None))

        bus.subscribe(TunnelAdmitted, read_back)
        bus.subscribe(TunnelProgressed, read_back)
        ctx = _context(store, data_dir, bus, raises_on=Rung.INGEST)

        if failed_outside_kernels:
            block_failed_execution(TunnelId("tunnel-1"), ctx, action=TunnelAction.START, error=OSError("gone"))
        else:
            run_tunnel(TunnelId("tunnel-1"), ctx)

        assert read == [(TunnelAdmitted, state, Rung.INGEST), (TunnelProgressed, state, Rung.INGEST)]

    def test_a_rescrape_over_a_block_emits_the_lift_then_climbs_from_the_scrape(
        self, store: AppStore, data_dir: Path, bus: EventBus, seen: _Recorder
    ) -> None:
        """A rescrape over a block: ``TunnelResumed`` with the lifted reason, then admitted, from the scrape."""
        tunnel = _tunnel()
        tunnel.advance(Rung.VERIFY, 950)
        tunnel.block(BlockReason.STEP_ERROR, {"error": "boom"}, 960)
        store.tunnels.save(tunnel)

        run_tunnel(TunnelId("tunnel-1"), _context(store, data_dir, bus), action=TunnelAction.RESCRAPE)

        assert seen.kinds()[:3] == [TunnelResumed, TunnelAdmitted, TunnelProgressed]
        resumed, _, first = seen.events[:3]
        assert isinstance(resumed, TunnelResumed) and resumed.reason is BlockReason.STEP_ERROR
        assert isinstance(first, TunnelProgressed) and first.rung is Rung.SCRAPE
        assert seen.kinds()[-1] is TunnelDone

    def test_a_tunnel_left_running_is_not_admitted_again(
        self, store: AppStore, data_dir: Path, bus: EventBus, seen: _Recorder
    ) -> None:
        """A worker stopped mid-climb left its tunnel running: the next execution progresses, never admitted again."""
        tunnel = _tunnel()
        tunnel.advance(Rung.SORT, 950)
        store.tunnels.save(tunnel)

        run_tunnel(TunnelId("tunnel-1"), _context(store, data_dir, bus))

        assert TunnelAdmitted not in seen.kinds()
        first = seen.events[0]
        assert isinstance(first, TunnelProgressed) and first.rung is Rung.SORT

    def test_a_held_lock_or_nothing_to_run_emits_nothing(
        self, store: AppStore, data_dir: Path, bus: EventBus, seen: _Recorder
    ) -> None:
        """No event when the tunnel's lock is held, nor for a tunnel that does not exist."""
        store.tunnels.save(_tunnel())
        lock = acquire_tunnel_lock(Path("tunnel-1"), lambda: False, tunnel_locks_dir_for(data_dir))
        assert lock is not None
        try:
            assert run_tunnel(TunnelId("tunnel-1"), _context(store, data_dir, bus)) is TunnelRunOutcome.LOCKED
        finally:
            release_tunnel_lock(lock)
        assert run_tunnel(TunnelId("no-such"), _context(store, data_dir, bus)) is TunnelRunOutcome.IDLE

        assert seen.events == []

    def test_an_execution_failed_before_its_first_rung_is_announced_on_it(
        self, store: AppStore, data_dir: Path, bus: EventBus, seen: _Recorder
    ) -> None:
        """A queued tunnel failed outside its kernels: admitted, on the ingest, then blocked, once each."""
        store.tunnels.save(_tunnel())

        assert block_failed_execution(
            TunnelId("tunnel-1"), _context(store, data_dir, bus), action=TunnelAction.START, error=OSError("gone")
        )

        assert seen.kinds() == [TunnelAdmitted, TunnelProgressed, TunnelBlocked]
        progressed = seen.events[1]
        assert isinstance(progressed, TunnelProgressed) and progressed.rung is Rung.INGEST
        assert all(_identity(event) == _IDENTITY for event in seen.events)

    def test_an_execution_failed_inside_its_rung_announces_the_block_only(
        self, store: AppStore, data_dir: Path, bus: EventBus, seen: _Recorder
    ) -> None:
        """The failure came inside the rung's stay, already announced: only ``TunnelBlocked``."""
        tunnel = _tunnel()
        tunnel.advance(Rung.INGEST, 950)
        store.tunnels.save(tunnel)

        assert block_failed_execution(
            TunnelId("tunnel-1"), _context(store, data_dir, bus), action=TunnelAction.START, error=OSError("gone")
        )

        assert seen.kinds() == [TunnelBlocked]

    def test_a_rescrape_failed_outside_its_kernels_is_announced_on_the_scrape(
        self, store: AppStore, data_dir: Path, bus: EventBus, seen: _Recorder
    ) -> None:
        """A rescrape of a tunnel left on the dispatch fails: the scrape it was due to run, then the block."""
        tunnel = _tunnel()
        tunnel.advance(Rung.DISPATCH, 950)
        store.tunnels.save(tunnel)

        assert block_failed_execution(
            TunnelId("tunnel-1"), _context(store, data_dir, bus), action=TunnelAction.RESCRAPE, error=OSError("gone")
        )

        assert seen.kinds() == [TunnelProgressed, TunnelBlocked]
        progressed = seen.events[0]
        assert isinstance(progressed, TunnelProgressed) and progressed.rung is Rung.SCRAPE


class TestTheServiceEmits:
    """The tunnel service emits the opening, the resume and the abandon, once each, after its transaction."""

    @pytest.fixture
    def service(self, store: AppStore, bus: EventBus) -> TunnelService:
        """The service over the store and the bus.

        Args:
            store: The store.
            bus: The bus.

        Returns:
            The service.
        """
        return TunnelService(store=store, event_bus=bus, clock=lambda: 2000.0)

    def test_a_start_emits_queued_once_and_a_join_nothing(self, service: TunnelService, seen: _Recorder) -> None:
        """A new tunnel: one ``TunnelQueued``; the same start again joins its request and says nothing."""
        service.start(_SYSTEM, _tunnel())
        service.start(_SYSTEM, _tunnel())

        assert seen.kinds() == [TunnelQueued]
        assert _identity(seen.events[0]) == _IDENTITY

    def test_a_resume_of_a_block_emits_resumed_with_the_reason_lifted(
        self, service: TunnelService, store: AppStore, seen: _Recorder
    ) -> None:
        """A blocked tunnel resumed: one ``TunnelResumed`` naming the reason; a resume again joins, nothing."""
        tunnel = _tunnel()
        tunnel.advance(Rung.SCRAPE, 1100)
        tunnel.block(BlockReason.PROVIDER_UNREACHABLE, {"provider": "tvdb"}, 1200)
        store.tunnels.save(tunnel)

        service.resume(_SYSTEM, TunnelId("tunnel-1"))
        service.resume(_SYSTEM, TunnelId("tunnel-1"))

        assert seen.kinds() == [TunnelResumed]
        resumed = seen.events[0]
        assert isinstance(resumed, TunnelResumed) and resumed.reason is BlockReason.PROVIDER_UNREACHABLE

    def test_an_abandon_emits_done_once(self, service: TunnelService, store: AppStore, seen: _Recorder) -> None:
        """A queued tunnel abandoned off the queue: one ``TunnelDone``."""
        store.tunnels.save(_tunnel())

        service.abandon(_SYSTEM, TunnelId("tunnel-1"))

        assert seen.kinds() == [TunnelDone]

    def test_a_start_of_an_ended_tunnel_emits_nothing(
        self, service: TunnelService, store: AppStore, seen: _Recorder
    ) -> None:
        """A start of a tunnel that has ended is refused with ``IllegalMove`` and announces nothing."""
        tunnel = _tunnel()
        tunnel.done(1000)
        store.tunnels.save(tunnel)

        with pytest.raises(IllegalMove):
            service.start(_SYSTEM, _tunnel())

        assert seen.events == []

    def test_a_start_whose_transaction_fails_announces_nothing(
        self, service: TunnelService, store: AppStore, seen: _Recorder, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A new tunnel whose ask fails inside the transaction: rolled back, no tunnel saved, no ``TunnelQueued``."""

        def broken_ask(*args: object) -> None:
            raise sqlite3.OperationalError("database is locked")

        monkeypatch.setattr(service, "_ask", broken_ask)

        with pytest.raises(sqlite3.OperationalError):
            service.start(_SYSTEM, _tunnel())

        assert seen.events == []
        assert store.tunnels.get(TunnelId("tunnel-1")) is None

    def test_each_move_is_announced_once_committed(
        self, service: TunnelService, store: AppStore, bus: EventBus, tmp_path: Path
    ) -> None:
        """A listener reading ``app.db`` on a connection of its own finds each move committed when it hears of it."""
        reader = AppStore(tmp_path / "app.db")
        read: list[tuple[str, object]] = []

        def read_back(event: Event) -> None:
            assert isinstance(event, (TunnelQueued, TunnelResumed, TunnelDone))
            stored = reader.tunnels.get(event.tunnel_id)
            read.append((type(event).__name__, None if stored is None else stored.state))

        for kind in (TunnelQueued, TunnelResumed, TunnelDone):
            bus.subscribe(kind, read_back)
        try:
            service.start(_SYSTEM, _tunnel())
            blocked = _tunnel()
            blocked.id = TunnelId("tunnel-2")
            blocked.info_hash = "b" * 40
            blocked.advance(Rung.SCRAPE, 1100)
            blocked.block(BlockReason.STEP_ERROR, {"error": "boom"}, 1200)
            store.tunnels.save(blocked)
            service.resume(_SYSTEM, TunnelId("tunnel-2"))
            service.abandon(_SYSTEM, TunnelId("tunnel-2"))
        finally:
            reader.close()

        assert read == [
            ("TunnelQueued", TunnelState.QUEUED),
            ("TunnelResumed", TunnelState.QUEUED),
            ("TunnelDone", TunnelState.DONE),
        ]


def _samples() -> list[Event]:
    """One event of each tunnel class, and the levers' one.

    Returns:
        The events.
    """
    identity = identity_of(_tunnel())
    return [
        TunnelQueued(**identity),
        TunnelAdmitted(**identity),
        TunnelProgressed(**identity, rung=Rung.SCRAPE),
        TunnelBlocked(**identity, reason=BlockReason.LIBRARY_FULL, resumes=Resumes.AUTO),
        TunnelResumed(**identity, reason=BlockReason.LIBRARY_FULL),
        TunnelClosed(**identity, reason=ClosureReason.SUPERSEDED),
        TunnelDone(**identity),
        PipelineStateChanged(state=PipelineState.PAUSED),
    ]


def test_the_redis_publisher_serialises_every_tunnel_event() -> None:
    """Each event reaches the stream as an envelope of codes and parameters that reads back equal."""
    bus = EventBus()
    redis = fakeredis.FakeRedis()
    web = WebConfig()
    publisher = RedisEventPublisher(bus, web)
    publisher._redis = redis  # the publisher's injection seam: its lazy Redis already set
    samples = _samples()
    try:
        for event in samples:
            bus.emit(event)
        deadline = time.monotonic() + 5
        while redis.xlen(web.stream_key) < len(samples) and time.monotonic() < deadline:
            time.sleep(0.01)
    finally:
        publisher.close()

    entries = redis.xrange(web.stream_key)
    assert [entry[b"type"].decode() for _, entry in entries] == [type(event).__name__ for event in samples]
    envelopes = [json.loads(entry[b"envelope"]) for _, entry in entries]
    assert [event_from_envelope(envelope) for envelope in envelopes] == samples
    blocked = envelopes[3]["data"]
    assert (blocked["reason"], blocked["resumes"], blocked["media_key"], blocked["season"], blocked["episode"]) == (
        "library_full",
        "auto",
        "tvdb:81189",
        2,
        5,
    )


@pytest.fixture
def verify_config(tmp_path: Path) -> Config:
    """A config whose staging is under ``tmp_path``, for the verify step.

    Args:
        tmp_path: The test's directory.

    Returns:
        The config.
    """
    return Config.model_validate(
        {
            "paths": {
                "torrent_complete_dir": str(tmp_path / "torrents"),
                "staging_dir": str(tmp_path / "staging"),
                "data_dir": str(tmp_path / ".data"),
            },
            "disks": [{"id": "disk_a", "path": str(tmp_path / "disk_a"), "categories": ["movies"]}],
            "staging_dirs": [s.model_dump() for s in CANONICAL_STAGING_DIRS],
        }
    )


class TestTheEngineCodes:
    """``StepErrored``, ``VerifyItemDone`` and ``GrabFailed`` carry a code beside their free text (E9)."""

    def test_a_step_error_carries_its_code(self) -> None:
        """A step raising in a pipeline run: ``StepErrored`` carries ``step_error``, its free text kept."""
        app = _stub_app()
        with CollectingSubscriber(app.event_bus, StepErrored) as errored:
            _run_pipeline(Pipeline(app), _step_registry(raise_on="scrape"))

        [event] = errored.received
        assert (event.code, event.step, event.error_class) == ("step_error", "scrape", "RuntimeError")
        assert event.error_message == "boom in scrape"

    def test_a_blocked_verify_carries_the_codes_of_its_failed_checks(self, verify_config: Config) -> None:
        """An unscraped movie is blocked: ``VerifyItemDone`` names each blocking error by its check's code."""
        folder = verify_config.paths.staging_dir / "001-MOVIES" / "Inception (2010)"
        folder.mkdir(parents=True)
        (folder / "Inception (2010).mkv").write_bytes(b"\x00" * 1024)
        bus = EventBus()
        done: list[VerifyItemDone] = []
        bus.subscribe(VerifyItemDone, done.append)

        result = verify_one(folder, Settings(), verify_config, event_bus=bus)

        [event] = done
        assert event.status == "blocked" and event.errors
        assert len(event.error_codes) == len(event.errors)
        assert "nfo_present" in event.error_codes
        assert event.error_codes == result.error_codes

    @pytest.mark.parametrize(("category", "verify"), [("001-MOVIES", "verify_movie"), ("002-TVSHOWS", "verify_tvshow")])
    def test_a_verification_that_raises_is_coded_verify_error_on_the_batch_event(
        self, verify_config: Config, monkeypatch: pytest.MonkeyPatch, category: str, verify: str
    ) -> None:
        """The batch verify: a medium whose verification raised is blocked, its event coded ``verify_error``."""
        (verify_config.paths.staging_dir / category / "Dark (2017)").mkdir(parents=True)

        def broken(self: object, path: Path) -> None:
            raise OSError("unreadable")

        monkeypatch.setattr(Verifier, verify, broken)
        bus = EventBus()
        done: list[VerifyItemDone] = []
        bus.subscribe(VerifyItemDone, done.append)

        run_verify(Settings(), verify_config, event_bus=bus)

        [event] = done
        assert (event.status, event.errors, event.error_codes) == ("blocked", ["verify_error"], ["verify_error"])

    def test_the_batch_verify_event_carries_the_failed_checks_codes(self, verify_config: Config) -> None:
        """``run_verify`` over an unscraped movie: its ``VerifyItemDone`` names each blocking error by its code."""
        folder = verify_config.paths.staging_dir / "001-MOVIES" / "Inception (2010)"
        folder.mkdir(parents=True)
        (folder / "Inception (2010).mkv").write_bytes(b"\x00" * 1024)
        bus = EventBus()
        done: list[VerifyItemDone] = []
        bus.subscribe(VerifyItemDone, done.append)

        run_verify(Settings(), verify_config, event_bus=bus)

        [event] = done
        assert event.status == "blocked"
        assert len(event.error_codes) == len(event.errors)
        assert "nfo_present" in event.error_codes

    def test_verify_item_done_defaults_to_no_codes(self) -> None:
        """An event built as v0 builds it carries no code: the field is additive."""
        assert VerifyItemDone(item="X (2020)", status="valid").error_codes == []

    def test_a_grab_failure_built_as_v0_builds_it_has_no_code(self) -> None:
        """``GrabFailed.code`` is additive: an event built without it carries ``None``."""
        assert GrabFailed(media_ref=None, source_tracker=None, reason="no_candidates").code is None

    def test_a_retryable_grab_failure_carries_its_code(self) -> None:
        """The orchestrator's retryable outcome (a circuit open) emits ``GrabFailed`` coded ``circuit_open``."""
        orchestrator, spy, registry, _client, _seed = _make_orchestrator()
        registry.search_candidates.side_effect = CircuitOpenError("c411", 30.0)

        orchestrator.grab(_make_wanted(), QualityProfile())

        [failed] = [event for event in spy.events if isinstance(event, GrabFailed)]
        assert (failed.code, failed.reason) == ("circuit_open", "circuit_open")

    def test_a_grab_that_found_nothing_carries_its_code(self) -> None:
        """The orchestrator's not-found outcome (a clean search, no hit) emits ``GrabFailed`` ``no_candidates``."""
        no_hits = SearchOutcome(results=[], trackers_queried=1, trackers_errored=0)
        orchestrator, spy, _registry, _client, _seed = _make_orchestrator(search_outcome=no_hits)

        orchestrator.grab(_make_wanted(), QualityProfile())

        [failed] = [event for event in spy.events if isinstance(event, GrabFailed)]
        assert (failed.code, failed.reason) == ("no_candidates", "no_candidates")
