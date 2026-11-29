"""Unit tests for the worker's tunnel request (K4b P7, DESIGN § 2.2, § 2.3).

A tunnel worker takes no ``pipeline.lock`` (N run at once): it runs the rung runner, which takes the
tunnel's own lock. A block ends the execution with exit 0 (the request settles ``success``); a tunnel
whose lock is taken exits :data:`LOST_LOCK_EXIT`, so the supervisor queues it again.
"""

from __future__ import annotations

import os
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path

import pytest

from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor import worker
from personalscraper.app.supervisor.launcher import LOST_LOCK_EXIT, NOT_RUN_EXIT
from personalscraper.app.supervisor.model import RunKind, RunRequest, RunTrigger, TunnelAction, TunnelJob
from personalscraper.app.tunnels.events import TunnelAdmitted, TunnelBlocked, TunnelDone, TunnelProgressed
from personalscraper.app.tunnels.model import BlockReason, Rung, Tunnel, TunnelId, TunnelState
from personalscraper.app.tunnels.steps import RungKernel
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.web import WebConfig
from personalscraper.core.event_bus import Event, EventBus
from personalscraper.lock import acquire_tunnel_lock, is_lock_held, release_tunnel_lock, tunnel_locks_dir_for


class _Publisher:
    """A stand-in for the Redis publisher: it records the bus it was built on and its close.

    Attributes:
        buses: The buses publishers were built on.
        closed: How many were closed.
    """

    def __init__(self) -> None:
        """Record nothing yet."""
        self.buses: list[EventBus] = []
        self.closed = 0

    def build(self, bus: EventBus, web: WebConfig) -> _Publisher:
        """Build one over *bus*, as ``build_redis_publisher`` does.

        Args:
            bus: The bus it publishes.
            web: The stream's configuration.

        Returns:
            Itself, to be closed.
        """
        self.buses.append(bus)
        return self

    def close(self) -> None:
        """Close it."""
        self.closed += 1


@pytest.fixture(autouse=True)
def publisher(monkeypatch: pytest.MonkeyPatch) -> _Publisher:
    """Keep the tunnel body's events off the real Redis: its publisher is a stand-in.

    Args:
        monkeypatch: Pytest's patcher.

    Returns:
        The stand-in.
    """
    stand_in = _Publisher()
    monkeypatch.setattr("personalscraper.subscribers.redis_stream.build_redis_publisher", stand_in.build)
    return stand_in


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


def _running_tunnel(store: AppStore, action: TunnelAction = TunnelAction.START) -> RunRequest:
    """Store a tunnel and its request, admitted as the supervisor would.

    Args:
        store: The store.
        action: The request's action.

    Returns:
        The running request.
    """
    store.tunnels.save(Tunnel(id=TunnelId("tunnel-1"), created_at=900, updated_at=900, info_hash="a" * 40))
    request = RunRequest.ask(
        RunKind.TUNNEL, RunTrigger.SYSTEM, TunnelJob(action, "tunnel-1"), AccountId("account-a"), 100.0
    )
    store.runs.insert(request)
    request.admit(os.getpid(), 100.0)
    store.runs.save(request)
    return request


def _opener(kernels: Mapping[Rung, RungKernel]) -> worker.KernelOpener:
    """An opener serving *kernels* whatever the configuration.

    Args:
        kernels: The fake kernels.

    Returns:
        The opener.
    """

    @contextmanager
    def open_kernels(config: Config, settings: object) -> Iterator[Mapping[Rung, RungKernel]]:
        yield kernels

    return open_kernels  # type: ignore[return-value] — the fake ignores the settings' type


def test_a_tunnel_runs_its_body_without_pipeline_lock(store: AppStore, test_config: Config) -> None:
    """The tunnel body runs with ``pipeline.lock`` free: a tunnel never takes the global lock."""
    request = _running_tunnel(store)
    held: list[bool] = []

    def body(config: Config, settings: object, req: RunRequest, app_store: AppStore) -> int:
        held.append(is_lock_held(config.paths.data_dir / "pipeline.lock"))
        return 0

    code = worker.run_request(
        request.uid,
        config=test_config,
        settings=None,  # type: ignore[arg-type] — the stub body never reads it
        store=store,
        bodies=worker.Bodies(tunnel=body),  # type: ignore[arg-type] — the stub ignores the settings' type
    )

    assert code == 0
    assert held == [False]


def test_the_tunnel_body_climbs_and_exits_zero(store: AppStore, test_config: Config) -> None:
    """The default tunnel body runs the rung runner over the opened kernels: the tunnel ends done, exit 0."""
    request = _running_tunnel(store)
    ran: list[Rung] = []

    def kernel_of(rung: Rung) -> RungKernel:
        def run(tunnel: Tunnel, medium: Path | None) -> Path | None:
            ran.append(rung)
            return medium

        return run

    body = worker.tunnel_body(_opener({rung: kernel_of(rung) for rung in (Rung.INGEST, Rung.SORT)}))

    code = body(test_config, None, request, store)  # type: ignore[arg-type] — the fake opener ignores the settings

    assert code == 0
    assert ran == [Rung.INGEST, Rung.SORT]
    tunnel = store.tunnels.get(TunnelId("tunnel-1"))
    assert tunnel is not None and tunnel.state is TunnelState.DONE


def test_a_block_settles_the_request_success(store: AppStore, test_config: Config) -> None:
    """A kernel raising blocks the tunnel ``step_error`` and the worker still exits 0 (DESIGN § 2.2)."""
    request = _running_tunnel(store)

    def broken(tunnel: Tunnel, medium: Path | None) -> Path | None:
        raise RuntimeError("no room")

    body = worker.tunnel_body(_opener({Rung.INGEST: broken}))

    code = body(test_config, None, request, store)  # type: ignore[arg-type] — the fake opener ignores the settings

    assert code == 0
    tunnel = store.tunnels.get(TunnelId("tunnel-1"))
    assert tunnel is not None
    assert (tunnel.state, tunnel.block_reason) == (TunnelState.BLOCKED, BlockReason.STEP_ERROR)


def test_a_tunnel_whose_lock_is_taken_exits_lost_lock(store: AppStore, test_config: Config) -> None:
    """Its lock live in another process: nothing runs, the worker exits ``LOST_LOCK_EXIT`` to be queued again."""
    request = _running_tunnel(store)
    data_dir = test_config.paths.data_dir
    data_dir.mkdir(parents=True, exist_ok=True)
    held = acquire_tunnel_lock(Path("tunnel-1"), data_dir / "pipeline.lock", tunnel_locks_dir_for(data_dir))
    assert held is not None
    try:
        code = worker.tunnel_body(_opener({}))(test_config, None, request, store)  # type: ignore[arg-type]
    finally:
        release_tunnel_lock(held)

    assert code == LOST_LOCK_EXIT


def _breaking_opener() -> worker.KernelOpener:
    """An opener whose boundary fails to open: no kernel is ever handed.

    Returns:
        The opener.
    """

    @contextmanager
    def open_kernels(config: Config, settings: object) -> Iterator[Mapping[Rung, RungKernel]]:
        raise RuntimeError("the torrent client is unreachable")
        yield {}  # pragma: no cover — never reached

    return open_kernels  # type: ignore[return-value] — the fake ignores the settings' type


def test_a_body_failing_outside_a_kernel_blocks_its_tunnel(store: AppStore, test_config: Config) -> None:
    """The kernels never opened: the worker fails, and its tunnel is blocked ``step_error``, not left queued."""
    request = _running_tunnel(store)
    test_config.paths.data_dir.mkdir(parents=True, exist_ok=True)

    code = worker.run_request(
        request.uid,
        config=test_config,
        settings=None,  # type: ignore[arg-type] — the fake opener never reads it
        store=store,
        bodies=worker.Bodies(tunnel=worker.tunnel_body(_breaking_opener())),
    )

    assert code == worker.FAILED_EXIT
    tunnel = store.tunnels.get(TunnelId("tunnel-1"))
    assert tunnel is not None
    assert (tunnel.state, tunnel.block_reason, tunnel.failed_step) == (
        TunnelState.BLOCKED,
        BlockReason.STEP_ERROR,
        Rung.INGEST,
    )
    assert "the torrent client is unreachable" in str(tunnel.block_details["error"])
    assert not is_lock_held(test_config.paths.data_dir / "pipeline.lock")


def test_a_body_failing_mid_climb_blocks_its_tunnel_on_its_rung(store: AppStore, test_config: Config) -> None:
    """The store fails the save of a rung's exit: the tunnel is blocked on that rung, not left running."""
    request = _running_tunnel(store)
    test_config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    real_save = store.tunnels.save
    saves: list[int] = []

    def flaky_save(tunnel: Tunnel) -> None:
        saves.append(1)
        if len(saves) == 2:  # the exit of the first rung
            raise OSError("disk I/O error")
        real_save(tunnel)

    def passing(tunnel: Tunnel, medium: Path | None) -> Path | None:
        return None

    body = worker.tunnel_body(_opener({Rung.INGEST: passing, Rung.SORT: passing}))
    store.tunnels.save = flaky_save  # type: ignore[method-assign] — the repository's one write, made to fail once

    with pytest.raises(OSError, match="disk I/O error"):
        body(test_config, None, request, store)  # type: ignore[arg-type] — the fake opener ignores the settings

    tunnel = store.tunnels.get(TunnelId("tunnel-1"))
    assert tunnel is not None
    assert (tunnel.state, tunnel.failed_step) == (TunnelState.BLOCKED, Rung.INGEST)


def test_the_engines_kernels_file_by_the_records_of_the_environments_store(
    store: AppStore, test_config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With no opener given, the engine's kernels are opened over the store's tunnels: the last chosen wins."""
    request = _running_tunnel(store)
    test_config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    handed: list[object] = []

    @contextmanager
    def open_engine_kernels(config: Config, settings: object, *, filings: object) -> Iterator[dict[Rung, RungKernel]]:
        handed.append(filings)
        yield {}

    monkeypatch.setattr("personalscraper.app.tunnels.kernels.open_engine_kernels", open_engine_kernels)

    code = worker.tunnel_body()(test_config, None, request, store)  # type: ignore[arg-type] — the fake ignores them

    assert code == 0
    assert handed == [store.tunnels]


def test_a_rescrape_of_a_tunnel_that_ended_exits_not_run(store: AppStore, test_config: Config) -> None:
    """The start it was queued behind filed the medium: the rescrape runs nothing and exits ``NOT_RUN_EXIT``."""
    request = _running_tunnel(store, TunnelAction.RESCRAPE)
    tunnel = store.tunnels.get(TunnelId("tunnel-1"))
    assert tunnel is not None
    tunnel.advance(Rung.DISPATCH, 950)
    tunnel.done(960)
    store.tunnels.save(tunnel)
    ran: list[Rung] = []

    def kernel(tunnel: Tunnel, medium: Path | None) -> Path | None:
        ran.append(Rung.SCRAPE)
        return medium

    code = worker.tunnel_body(_opener({Rung.SCRAPE: kernel}))(test_config, None, request, store)  # type: ignore[arg-type]

    assert code == NOT_RUN_EXIT
    assert ran == []


def test_the_tunnel_moves_go_out_on_the_streamed_bus(
    store: AppStore, test_config: Config, publisher: _Publisher
) -> None:
    """The body announces the tunnel's moves on a bus streamed to Redis, whose publisher it closes after (E4)."""
    request = _running_tunnel(store)
    test_config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    seen: list[Event] = []

    def passing(tunnel: Tunnel, medium: Path | None) -> Path | None:
        return None

    def listen(bus: EventBus, web: WebConfig) -> _Publisher:
        bus.subscribe(Event, seen.append)
        return publisher.build(bus, web)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("personalscraper.subscribers.redis_stream.build_redis_publisher", listen)
        code = worker.tunnel_body(_opener({Rung.INGEST: passing}))(test_config, None, request, store)  # type: ignore[arg-type]

    assert code == 0
    assert [type(event) for event in seen] == [TunnelAdmitted, TunnelProgressed, TunnelDone]
    assert (len(publisher.buses), publisher.closed) == (1, 1)


def test_a_body_failing_outside_a_kernel_announces_its_block(store: AppStore, test_config: Config) -> None:
    """The kernels never opened: the block it leaves is still announced, on the bus opened before them."""
    request = _running_tunnel(store)
    test_config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    bus = EventBus()
    seen: list[Event] = []
    bus.subscribe(Event, seen.append)

    @contextmanager
    def events(config: Config) -> Iterator[EventBus]:
        yield bus

    with pytest.raises(RuntimeError, match="unreachable"):
        worker.tunnel_body(_breaking_opener(), events)(test_config, None, request, store)  # type: ignore[arg-type]

    assert [type(event) for event in seen] == [TunnelAdmitted, TunnelProgressed, TunnelBlocked]
