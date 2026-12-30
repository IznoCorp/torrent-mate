"""Unit tests for the worker's tunnel request (K4b P7, DESIGN § 2.2, § 2.3).

A tunnel worker takes no hold on the whole staging (N run at once): it runs the rung runner, which takes the
tunnel's own lock. A block ends the execution with exit 0 (the request settles ``success``); a tunnel
whose lock is taken exits :data:`HELD_EXIT`, so the supervisor queues it again.
"""

from __future__ import annotations

import json
import os
import pickle
import pkgutil
import shutil
import signal
import sqlite3
import subprocess
import sys
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor import worker
from personalscraper.app.supervisor.ids import RunUid
from personalscraper.app.supervisor.launcher import (
    HELD_EXIT,
    KILLED_EXIT,
    NOT_RUN_EXIT,
    PAUSED_EXIT,
    kill_mark,
    mark_killed,
)
from personalscraper.app.supervisor.model import RunKind, RunOptions, RunRequest, RunTrigger, TunnelAction, TunnelJob
from personalscraper.app.tunnels.blocks import step_reason_kept
from personalscraper.app.tunnels.events import TunnelAdmitted, TunnelBlocked, TunnelDone, TunnelProgressed
from personalscraper.app.tunnels.kernels import EngineKernels
from personalscraper.app.tunnels.model import (
    BlockReason,
    FiledRelease,
    FilingUnit,
    Resumes,
    Rung,
    RungState,
    Tunnel,
    TunnelId,
    TunnelState,
)
from personalscraper.app.tunnels.steps import RungKernel
from personalscraper.conf import ids as CID
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.disks import DiskConfig
from personalscraper.conf.models.web import WebConfig
from personalscraper.config import Settings
from personalscraper.core.event_bus import Event, EventBus
from personalscraper.dispatch import _transfer
from personalscraper.dispatch._movie import replace as replace_folder
from personalscraper.dispatch._tv import merge as merge_folder
from personalscraper.dispatch._types import DispatchResult
from personalscraper.dispatch.commit_record import keeping_until_told
from personalscraper.dispatch.dispatcher import Dispatcher
from personalscraper.dispatch.events import ItemDispatched
from personalscraper.indexer.scanner._shutdown import install_sigterm_handler, is_shutdown_requested, reset_shutdown
from personalscraper.lock import (
    acquire_tunnel_lock,
    any_tunnel_active,
    release_tunnel_lock,
    tunnel_locks_dir_for,
)
from personalscraper.reports.reasons import StepReason, StepReasonCode
from personalscraper.verify.verifier import VerifyResult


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

    def build(self, bus: EventBus, web: WebConfig, *, origin: str) -> _Publisher:
        """Build one over *bus*, as ``build_redis_publisher`` does.

        Args:
            bus: The bus it publishes.
            web: The stream's configuration.
            origin: The publishing process's name.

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
    """Its lock live in another process: nothing runs, the worker exits ``HELD_EXIT`` to be queued again."""
    request = _running_tunnel(store)
    data_dir = test_config.paths.data_dir
    data_dir.mkdir(parents=True, exist_ok=True)
    held = acquire_tunnel_lock(Path("tunnel-1"), lambda: False, tunnel_locks_dir_for(data_dir))
    assert held is not None
    try:
        code = worker.tunnel_body(_opener({}))(test_config, None, request, store)  # type: ignore[arg-type]
    finally:
        release_tunnel_lock(held)

    assert code == HELD_EXIT


def test_a_tunnel_waits_behind_an_admitted_run_with_no_lock_file(store: AppStore, test_config: Config) -> None:
    """The worker's tunnel body reads the writer: a pipeline-lane run admitted, no file, nothing runs."""
    request = _running_tunnel(store)
    run = RunRequest.ask(RunKind.PIPELINE, RunTrigger.WEB, RunOptions(), AccountId("account-a"), time.time())
    store.runs.insert(run)
    run.admit(os.getpid(), time.time())
    assert store.runs.save(run)
    ran: list[Rung] = []

    def ingest(tunnel: Tunnel, medium: Path | None) -> Path | None:
        ran.append(Rung.INGEST)
        return medium

    code = worker.tunnel_body(_opener({Rung.INGEST: ingest}))(test_config, None, request, store)  # type: ignore[arg-type]

    assert code == HELD_EXIT
    assert ran == []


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


def test_a_store_held_by_another_leaves_the_tunnel_on_its_way(store: AppStore, test_config: Config) -> None:
    """A lock that outlasts the store's wait is nothing for a person to decide: the supervisor starts it again."""
    request = _running_tunnel(store)
    test_config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    held = test_config.paths.data_dir / "held.db"
    other, waiting = sqlite3.connect(held), sqlite3.connect(held, timeout=0)

    @contextmanager
    def busy(config: Config, settings: object) -> Iterator[Mapping[Rung, RungKernel]]:
        other.execute("BEGIN IMMEDIATE")
        waiting.execute("BEGIN IMMEDIATE")
        yield {}  # pragma: no cover — never reached

    code = worker.run_request(
        request.uid,
        config=test_config,
        settings=None,  # type: ignore[arg-type] — the fake opener never reads it
        store=store,
        bodies=worker.Bodies(tunnel=worker.tunnel_body(busy)),  # type: ignore[arg-type] — idem
    )
    other.close()
    waiting.close()

    assert code == worker.FAILED_EXIT
    tunnel = store.tunnels.get(TunnelId("tunnel-1"))
    assert tunnel is not None and (tunnel.state, tunnel.blocks) == (TunnelState.QUEUED, [])


def test_a_tunnel_unreadable_before_it_climbs_is_blocked(
    store: AppStore, test_config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The read for the history's mark fails: the tunnel is blocked, not left queued with no request."""
    request = _running_tunnel(store)
    test_config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    real_get = store.tunnels.get
    reads: list[int] = []

    def flaky_get(tunnel_id: TunnelId) -> Tunnel | None:
        reads.append(1)
        if len(reads) == 1:
            raise sqlite3.OperationalError("disk I/O error")
        return real_get(tunnel_id)

    monkeypatch.setattr(store.tunnels, "get", flaky_get)

    code = worker.run_request(
        request.uid,
        config=test_config,
        settings=None,  # type: ignore[arg-type] — the fake opener never reads it
        store=store,
        bodies=worker.Bodies(tunnel=worker.tunnel_body(_opener({}))),
    )

    assert code == worker.FAILED_EXIT
    tunnel = real_get(TunnelId("tunnel-1"))
    assert tunnel is not None
    assert (tunnel.state, tunnel.block_reason) == (TunnelState.BLOCKED, BlockReason.STEP_ERROR)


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
    def open_engine_kernels(
        config: Config, settings: object, *, filings: object, ask_search: object
    ) -> Iterator[dict[Rung, RungKernel]]:
        assert callable(ask_search)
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

    def listen(bus: EventBus, web: WebConfig, *, origin: str) -> _Publisher:
        bus.subscribe(Event, seen.append)
        return publisher.build(bus, web, origin=origin)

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


def _passing(tunnel: Tunnel, medium: Path | None) -> Path | None:
    """A kernel that passes, moving nothing.

    Args:
        tunnel: The tunnel.
        medium: Its medium.

    Returns:
        ``None``: the medium stays where it is.
    """
    return None


def test_a_paused_tunnel_exits_paused(store: AppStore, test_config: Config) -> None:
    """``pipeline.pause`` present at a rung boundary: the worker exits ``PAUSED_EXIT``, the tunnel left on its way."""
    request = _running_tunnel(store)
    data_dir = test_config.paths.data_dir
    data_dir.mkdir(parents=True, exist_ok=True)

    def ingest_then_pause(tunnel: Tunnel, medium: Path | None) -> Path | None:
        (data_dir / "pipeline.pause").write_text("")
        return None

    body = worker.tunnel_body(_opener({Rung.INGEST: ingest_then_pause, Rung.SORT: _passing}))

    code = body(test_config, None, request, store)  # type: ignore[arg-type] — the fake opener ignores the settings

    assert code == PAUSED_EXIT
    tunnel = store.tunnels.get(TunnelId("tunnel-1"))
    assert tunnel is not None and (tunnel.state, tunnel.rung) == (TunnelState.RUNNING, Rung.INGEST)


class _Unhandled(Exception):
    """A SIGTERM no handler of the worker's took, raised by the test's net instead of killing pytest."""


@pytest.fixture
def sigterm_net() -> Iterator[None]:
    """Catch, for the test, a SIGTERM the worker does not handle: a missing handler fails, never kills pytest.

    Yields:
        Nothing; the net stands for the test, the previous handler restored after.
    """

    def net(signum: int, frame: object) -> None:
        raise _Unhandled("SIGTERM reached the test's net")

    previous = signal.signal(signal.SIGTERM, net)
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, previous)


def _kill_asked(config: Config, request: RunRequest) -> None:
    """Write *request*'s kill mark, as ``killPipeline`` does before it signals the worker.

    Args:
        config: The configuration (its data directory).
        request: The request the kill is asked of.
    """
    mark_killed(config.paths.data_dir, request.uid)


def _blocked_killed_on(store: AppStore) -> Rung | None:
    """The rung the tunnel stands blocked « killed » on, by hand.

    Args:
        store: The store.

    Returns:
        The rung; the test fails when the tunnel is not blocked « killed ».
    """
    tunnel = store.tunnels.get(TunnelId("tunnel-1"))
    assert tunnel is not None
    assert (tunnel.state, tunnel.block_reason) == (TunnelState.BLOCKED, BlockReason.STEP_ERROR)
    assert tunnel.block_details["error"] == "killed"
    assert tunnel.resumes is Resumes.HAND
    return tunnel.failed_step


@pytest.mark.usefixtures("sigterm_net")
def test_a_sigterm_mid_rung_blocks_its_tunnel_killed_on_that_rung(store: AppStore, test_config: Config) -> None:
    """``killPipeline``'s SIGTERM inside a rung: the tunnel stands ``step_error`` « killed » there.

    The worker exits ``KILLED_EXIT``: settled, never put back in the queue on its own.
    """
    request = _running_tunnel(store)
    test_config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    after: list[Rung] = []

    def killed(tunnel: Tunnel, medium: Path | None) -> Path | None:
        _kill_asked(test_config, request)
        os.kill(os.getpid(), signal.SIGTERM)
        after.append(Rung.SORT)  # pragma: no cover — the handler raises before this line
        return None

    body = worker.tunnel_body(_opener({Rung.INGEST: _passing, Rung.SORT: killed, Rung.CLEAN: _passing}))
    previous = signal.getsignal(signal.SIGTERM)

    code = body(test_config, None, request, store)  # type: ignore[arg-type] — the fake opener ignores the settings

    assert code == KILLED_EXIT
    assert after == []
    tunnel = store.tunnels.get(TunnelId("tunnel-1"))
    assert tunnel is not None
    assert (tunnel.state, tunnel.block_reason, tunnel.failed_step) == (
        TunnelState.BLOCKED,
        BlockReason.STEP_ERROR,
        Rung.SORT,
    )
    assert tunnel.block_details["error"] == "killed"
    assert tunnel.resumes is Resumes.HAND
    assert signal.getsignal(signal.SIGTERM) == previous, "the body left its SIGTERM handler installed"
    assert not any_tunnel_active(tunnel_locks_dir_for(test_config.paths.data_dir))


@pytest.mark.usefixtures("sigterm_net")
@pytest.mark.parametrize("by", ["Camille", None])
def test_a_tunnel_stopped_by_hand_says_so_and_by_whom(store: AppStore, test_config: Config, by: str | None) -> None:
    """The block keeps the stop as its reason, with who asked it when the mark names them: nothing failed."""
    request = _running_tunnel(store)
    test_config.paths.data_dir.mkdir(parents=True, exist_ok=True)

    def killed(tunnel: Tunnel, medium: Path | None) -> Path | None:
        mark_killed(test_config.paths.data_dir, request.uid, by=by)
        os.kill(os.getpid(), signal.SIGTERM)
        return None  # pragma: no cover — the handler raises before this line

    body = worker.tunnel_body(_opener({Rung.INGEST: killed}))

    assert body(test_config, None, request, store) == KILLED_EXIT  # type: ignore[arg-type] — the fake opener ignores the settings

    tunnel = store.tunnels.get(TunnelId("tunnel-1"))
    assert tunnel is not None
    assert step_reason_kept(tunnel.block_details) == StepReason(
        StepReasonCode.STOPPED, {} if by is None else {"by": by}
    )


@pytest.mark.usefixtures("sigterm_net")
def test_a_system_sigterm_mid_rung_leaves_its_tunnel_to_be_run_again(store: AppStore, test_config: Config) -> None:
    """A SIGTERM no kill asked (the weekly reboot, PM2): the tunnel is left on its rung, never blocked.

    The body unwinds with :class:`~worker.WorkerTerminated`, its locks released; ``main`` then dies of the
    signal, so the supervisor reads ``-15`` and puts the request back in the queue as it always did.
    """
    request = _running_tunnel(store)
    test_config.paths.data_dir.mkdir(parents=True, exist_ok=True)

    def terminated(tunnel: Tunnel, medium: Path | None) -> Path | None:
        os.kill(os.getpid(), signal.SIGTERM)
        return None  # pragma: no cover — the handler raises before this line

    body = worker.tunnel_body(_opener({Rung.INGEST: _passing, Rung.SORT: terminated}))

    with pytest.raises(worker.WorkerTerminated):
        body(test_config, None, request, store)  # type: ignore[arg-type] — the fake opener ignores the settings

    tunnel = store.tunnels.get(TunnelId("tunnel-1"))
    assert tunnel is not None and (tunnel.state, tunnel.rung) == (TunnelState.RUNNING, Rung.SORT)
    assert not any_tunnel_active(tunnel_locks_dir_for(test_config.paths.data_dir))


@pytest.mark.usefixtures("sigterm_net")
def test_a_kill_landing_before_the_body_blocks_the_tunnel_killed(store: AppStore, test_config: Config) -> None:
    """The kill lands while the worker still starts (its config, its store): held, then the tunnel blocked « killed ».

    Never the default action, whose ``-15`` the supervisor would requeue: the kill would be lost.
    """
    request = _running_tunnel(store)
    test_config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    ran: list[Rung] = []

    def recording(tunnel: Tunnel, medium: Path | None) -> Path | None:
        ran.append(Rung.INGEST)
        return None

    worker.hold_sigterm()  # what ``main`` does first
    _kill_asked(test_config, request)
    os.kill(os.getpid(), signal.SIGTERM)

    code = worker.tunnel_body(_opener({Rung.INGEST: recording}))(test_config, None, request, store)  # type: ignore[arg-type]

    assert code == KILLED_EXIT
    assert ran == []
    assert _blocked_killed_on(store) is Rung.INGEST


@pytest.mark.usefixtures("sigterm_net")
def test_a_sigterm_held_for_a_pipeline_run_dies_of_it_before_the_body(
    store: AppStore, test_config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A pipeline-lane worker keeps SIGTERM's default action: one held since its start kills it, the body unrun."""

    class _Died(Exception):
        """The stand-in for the death by the signal."""

    def die() -> None:
        raise _Died

    monkeypatch.setattr(worker, "_die_of_sigterm", die)
    request = RunRequest.ask(RunKind.PIPELINE, RunTrigger.SYSTEM, RunOptions(), AccountId("account-a"), 100.0)
    store.runs.insert(request)
    request.admit(os.getpid(), 100.0)
    store.runs.save(request)
    ran: list[RunUid] = []

    def pipeline(config: Config, settings: object, req: RunRequest) -> int:
        ran.append(req.uid)
        return 0

    worker.hold_sigterm()
    os.kill(os.getpid(), signal.SIGTERM)

    with pytest.raises(_Died):
        worker.run_request(
            request.uid,
            config=test_config,
            settings=None,  # type: ignore[arg-type] — the stub body never reads it
            store=store,
            bodies=worker.Bodies(pipeline=pipeline),  # type: ignore[arg-type] — the stub ignores the settings' type
        )

    assert ran == []


@pytest.mark.usefixtures("sigterm_net")
def test_a_kill_a_kernel_s_own_handler_swallowed_stops_at_the_next_boundary(
    store: AppStore, test_config: Config
) -> None:
    """A kernel with a rung after it installs its own SIGTERM handler and takes the signal: the mark stops the climb.

    The tunnel is blocked « killed » on the next rung, never carried on to its end.
    """
    request = _running_tunnel(store)
    test_config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    after: list[Rung] = []

    def scanning(tunnel: Tunnel, medium: Path | None) -> Path | None:
        previous = signal.signal(signal.SIGTERM, lambda signum, frame: None)  # the scan's handler: a flag, no raise
        try:
            _kill_asked(test_config, request)
            os.kill(os.getpid(), signal.SIGTERM)
        finally:
            signal.signal(signal.SIGTERM, previous)
        return None

    def recording(tunnel: Tunnel, medium: Path | None) -> Path | None:
        after.append(Rung.CLEAN)
        return None

    body = worker.tunnel_body(_opener({Rung.INGEST: _passing, Rung.SORT: scanning, Rung.CLEAN: recording}))

    code = body(test_config, None, request, store)  # type: ignore[arg-type] — the fake opener ignores the settings

    assert code == KILLED_EXIT
    assert after == []
    assert _blocked_killed_on(store) is Rung.CLEAN


@pytest.mark.usefixtures("sigterm_net")
def test_a_second_kill_during_the_block_is_ignored(
    store: AppStore, test_config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A second ``killPipeline`` re-signals the worker while it blocks its tunnel: the block is still written."""
    from personalscraper.app.tunnels import steps  # noqa: PLC0415 — patched where the body imports it from

    request = _running_tunnel(store)
    test_config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    real_block = steps.block_failed_execution

    def block_under_a_second_kill(*args: object, **kwargs: object) -> bool:
        os.kill(os.getpid(), signal.SIGTERM)
        return real_block(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(steps, "block_failed_execution", block_under_a_second_kill)

    def killed(tunnel: Tunnel, medium: Path | None) -> Path | None:
        _kill_asked(test_config, request)
        os.kill(os.getpid(), signal.SIGTERM)
        return None  # pragma: no cover — the handler raises before this line

    body = worker.tunnel_body(_opener({Rung.INGEST: _passing, Rung.SORT: killed}))

    code = body(test_config, None, request, store)  # type: ignore[arg-type] — the fake opener ignores the settings

    assert code == KILLED_EXIT
    assert _blocked_killed_on(store) is Rung.SORT


@pytest.mark.usefixtures("sigterm_net")
def test_a_kill_that_left_the_tunnel_lock_held_still_blocks_the_tunnel(
    store: AppStore, test_config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The kill lands as the runner releases the tunnel's lock: the worker's own lock released, the block written.

    Without it the block is refused (the lock names a live pid, this one) and the tunnel stays on its way
    with no request left to move it.
    """
    from personalscraper.app.tunnels import steps  # noqa: PLC0415 — patched where the runner calls it

    request = _running_tunnel(store)
    data_dir = test_config.paths.data_dir
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "pipeline.pause").write_text("")  # the climb stops at its first boundary, the tunnel queued
    real_release = steps.release_tunnel_lock
    releases: list[Path] = []

    def release_under_a_kill(item_lock: Path) -> None:
        releases.append(item_lock)
        if len(releases) == 1:
            _kill_asked(test_config, request)
            os.kill(os.getpid(), signal.SIGTERM)
        real_release(item_lock)

    monkeypatch.setattr(steps, "release_tunnel_lock", release_under_a_kill)

    code = worker.tunnel_body(_opener({Rung.INGEST: _passing}))(test_config, None, request, store)  # type: ignore[arg-type]

    assert code == KILLED_EXIT
    assert _blocked_killed_on(store) is Rung.INGEST
    assert not any_tunnel_active(tunnel_locks_dir_for(data_dir))


@pytest.mark.usefixtures("sigterm_net")
def test_a_kill_while_a_failure_blocks_the_tunnel_keeps_that_block(
    store: AppStore, test_config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The kill lands while the body blocks a failure outside a kernel: the failure's block stands, its error raised.

    Never a ``WorkerKilled`` escaping the body, which would leave the worker dead of an uncaught exception.
    """
    from personalscraper.app.tunnels import steps  # noqa: PLC0415 — patched where the body imports it from

    request = _running_tunnel(store)
    test_config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    real_block = steps.block_failed_execution

    def block_under_a_kill(*args: object, **kwargs: object) -> bool:
        _kill_asked(test_config, request)
        os.kill(os.getpid(), signal.SIGTERM)
        return real_block(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(steps, "block_failed_execution", block_under_a_kill)

    with pytest.raises(RuntimeError, match="the torrent client is unreachable"):
        worker.tunnel_body(_breaking_opener())(test_config, None, request, store)  # type: ignore[arg-type]

    tunnel = store.tunnels.get(TunnelId("tunnel-1"))
    assert tunnel is not None and tunnel.state is TunnelState.BLOCKED
    assert "the torrent client is unreachable" in str(tunnel.block_details["error"])


def test_the_worker_clears_its_kill_mark_when_it_ends(store: AppStore, test_config: Config) -> None:
    """The mark is the request's: gone once its worker ends, so a request run again is not killed by an old kill."""
    request = _running_tunnel(store)
    test_config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    _kill_asked(test_config, request)

    def body(config: Config, settings: object, req: RunRequest, app_store: AppStore) -> int:
        return KILLED_EXIT

    code = worker.run_request(
        request.uid,
        config=test_config,
        settings=None,  # type: ignore[arg-type] — the stub body never reads it
        store=store,
        bodies=worker.Bodies(tunnel=body),  # type: ignore[arg-type] — the stub ignores the settings' type
    )

    assert code == KILLED_EXIT
    assert not kill_mark(test_config.paths.data_dir, request.uid).exists()


@pytest.mark.usefixtures("sigterm_net")
def test_a_system_sigterm_landing_before_the_body_ends_it_terminated(store: AppStore, test_config: Config) -> None:
    """A SIGTERM no kill asked lands while the worker starts (the machine's shutdown): held, then delivered.

    The body unwinds with :class:`~worker.WorkerTerminated` before any kernel runs, the tunnel left on its
    way for the request to be run again; never dropped, the worker climbing on through a shutdown.
    """
    request = _running_tunnel(store)
    test_config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    ran: list[Rung] = []

    def recording(tunnel: Tunnel, medium: Path | None) -> Path | None:
        ran.append(Rung.INGEST)
        return None

    worker.hold_sigterm()  # what ``main`` does first
    os.kill(os.getpid(), signal.SIGTERM)

    with pytest.raises(worker.WorkerTerminated):
        worker.tunnel_body(_opener({Rung.INGEST: recording}))(test_config, None, request, store)  # type: ignore[arg-type]

    assert ran == []
    tunnel = store.tunnels.get(TunnelId("tunnel-1"))
    assert tunnel is not None and (tunnel.state, tunnel.rung) == (TunnelState.QUEUED, None)


@pytest.mark.usefixtures("sigterm_net")
def test_main_holds_a_sigterm_from_its_first_act(monkeypatch: pytest.MonkeyPatch) -> None:
    """A SIGTERM landing while ``main`` starts its request is held, never handled by the handler before it."""
    landed: list[bool] = []

    def starting() -> int:
        os.kill(os.getpid(), signal.SIGTERM)  # the test's net raises, unless ``main`` holds the signal
        landed.append(True)
        return 0

    monkeypatch.setattr(worker, "_main", starting)

    assert worker.main() == 0
    assert landed == [True]


@pytest.mark.usefixtures("sigterm_net")
def test_a_kill_the_post_dispatch_scan_takes_ends_the_tunnel_done(store: AppStore, test_config: Config) -> None:
    """The engine's layout: dispatch is the last kernel, and its post-dispatch scan installs the scanner's handler.

    A kill landing in that scan is taken by the scanner, which cuts the scan short; the medium is filed, no
    boundary follows, and the tunnel ends ``done``, the worker exiting 0 (ruled, review-969 r2).
    """
    request = _running_tunnel(store)
    test_config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    cut_short: list[bool] = []

    def dispatching(tunnel: Tunnel, medium: Path | None) -> Path | None:
        restore = install_sigterm_handler()  # as scanner.scan installs it
        try:
            _kill_asked(test_config, request)
            os.kill(os.getpid(), signal.SIGTERM)
            cut_short.append(is_shutdown_requested())
        finally:
            restore()
            reset_shutdown()
        return None

    # As Kernels.by_rung serves them: every rung but Plex's, dispatch the last.
    kernels: dict[Rung, RungKernel] = {rung: _passing for rung in Rung if rung not in (Rung.DISPATCH, Rung.PLEX)}
    kernels[Rung.DISPATCH] = dispatching

    code = worker.tunnel_body(_opener(kernels))(test_config, None, request, store)  # type: ignore[arg-type]

    assert code == 0
    assert cut_short == [True]
    tunnel = store.tunnels.get(TunnelId("tunnel-1"))
    assert tunnel is not None and tunnel.state is TunnelState.DONE


def _engine_dispatching(config: Config, bus: EventBus | None = None) -> dict[Rung, RungKernel]:
    """The engine's layout with its own dispatch kernel, as ``by_rung`` serves it; the rungs before pass.

    Args:
        config: The configuration.
        bus: What its events are said on; one nobody hears by default.

    Returns:
        Every rung's kernel but Plex's, the sort bringing the medium under its category.
    """
    engine = EngineKernels(
        config=config,
        settings=Settings(),
        event_bus=bus or EventBus(),
        registry=MagicMock(),
        torrent_client=None,
        acquire=None,
    )
    kernels: dict[Rung, RungKernel] = {rung: _passing for rung in Rung if rung not in (Rung.DISPATCH, Rung.PLEX)}
    kernels[Rung.SORT] = lambda tunnel, medium: _staged_medium(config)
    kernels[Rung.DISPATCH] = engine.by_rung()[Rung.DISPATCH]
    return kernels


def _staged_medium(config: Config) -> Path:
    """A film in the staging, one file in its folder.

    Args:
        config: The configuration (its staging).

    Returns:
        Its folder.
    """
    medium = config.paths.staging_dir / "001-MOVIES" / "Inception (2010)"
    medium.mkdir(parents=True, exist_ok=True)
    (medium / "movie.mkv").write_bytes(b"\x00" * 16)
    return medium


def _verifying(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stand in the verify the dispatch kernel runs again: the film is valid.

    Args:
        monkeypatch: Pytest's patcher.
    """

    def verify_one(path: Path, settings: Settings, config: Config, *, fix: bool, event_bus: EventBus) -> VerifyResult:
        return VerifyResult(media_path=path, media_type="movie", category="movies", status="valid")

    monkeypatch.setattr("personalscraper.verify.run.verify_one", verify_one)


#: The post-dispatch maintenance's steps; the scan stood in whole, so its kill lands outside ``scanner.scan_with``.
_AFTER_FILING_STEPS = (
    "_invalidate_dispatched_subtrees",
    "_scan_disk_incremental",
    "_run_relink",
    "_run_fix_season_counts",
    "_run_repair_drain",
)


@pytest.mark.usefixtures("sigterm_net")
@pytest.mark.parametrize("where", [*_AFTER_FILING_STEPS, "reconcile"])
def test_a_kill_in_the_work_after_filing_ends_the_tunnel_done(
    store: AppStore, test_config: Config, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, where: str
) -> None:
    """The medium is filed: a kill in what runs after it interrupts nothing, and the tunnel ends ``done``.

    Blocked « killed » on its dispatch, it would verify on resume a medium no longer in the staging, for good
    (ruled, review-969 r3). The dispatch kernel and the maintenance are the engine's; the verify, the move and
    the maintenance's steps are stood in, the kill sent from one of them at a time.
    """
    request = _running_tunnel(store)
    test_config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    reached: list[str] = []

    def step(name: str) -> None:
        reached.append(name)
        if name == where:
            _kill_asked(test_config, request)
            os.kill(os.getpid(), signal.SIGTERM)

    def dispatch_one(verified: VerifyResult, *args: object, **kwargs: object) -> DispatchResult:
        shutil.rmtree(verified.media_path)  # the move: the medium leaves the staging
        return DispatchResult(
            source=verified.media_path, action="moved", disk="disk_a", destination=tmp_path / "disk_a" / "film"
        )

    def maintenance_step(name: str) -> Callable[..., object]:
        def run(*args: object, **kwargs: object) -> object:
            step(name)
            return {"linked": 0, "unmatched": 0, "errors": 0} if name == "_run_relink" else 0

        return run

    reconcile = SimpleNamespace(settle=lambda: step("reconcile"), close=lambda: None)
    for name in _AFTER_FILING_STEPS:
        monkeypatch.setattr(f"personalscraper.dispatch.post_maintenance.{name}", maintenance_step(name))
    monkeypatch.setattr(
        "personalscraper.subscribers.dispatch_reconcile.build_post_dispatch_reconcile_subscriber",
        lambda bus, acquire, on_their_way, carried_torrents: reconcile,
    )
    _verifying(monkeypatch)
    monkeypatch.setattr("personalscraper.dispatch.run.dispatch_one", dispatch_one)

    code = worker.tunnel_body(_opener(_engine_dispatching(test_config)))(test_config, None, request, store)  # type: ignore[arg-type]

    assert code == 0
    assert reached == [*_AFTER_FILING_STEPS, "reconcile"], "the work after the filing was cut short"
    tunnel = store.tunnels.get(TunnelId("tunnel-1"))
    assert tunnel is not None and (tunnel.state, tunnel.block_reason) == (TunnelState.DONE, None)


def _copying(source: Path, dest: Path, *args: object, **kwargs: object) -> bool:
    """Stand in rsync: copy the tree.

    Args:
        source: The folder copied.
        dest: Where to.
        *args: What rsync also takes.
        **kwargs: Likewise.

    Returns:
        ``True``.
    """
    shutil.copytree(source, dest, dirs_exist_ok=True)
    return True


def _moving(move: str, source: Path, dest: Path) -> bool:
    """Run one of the dispatch's three moves, its own code over the stand-in rsync.

    Args:
        move: ``new`` (a media no disk holds), ``replace`` (a film in place) or ``merge`` (a show in place).
        source: The staged folder.
        dest: Where it is filed.

    Returns:
        What the move returns.
    """
    if move == "new":
        return Dispatcher._move_new(Dispatcher.__new__(Dispatcher), source, dest)
    dest.mkdir(parents=True)
    return replace_folder(source, dest) if move == "replace" else merge_folder(source, dest)


def _dispatching_by(monkeypatch: pytest.MonkeyPatch, move: str, dest: Path) -> list[bool]:
    """Stand in ``dispatch_one`` by one that files the medium through the dispatch's own *move*.

    Args:
        monkeypatch: Pytest's patcher.
        move: Which move.
        dest: Where it files.

    Returns:
        What the move returned, once it returns.
    """
    returned: list[bool] = []

    def dispatch_one(verified: VerifyResult, *args: object, **kwargs: object) -> DispatchResult:
        returned.append(_moving(move, verified.media_path, dest))
        return DispatchResult(source=verified.media_path, action="moved", disk="disk_a")

    monkeypatch.setattr("personalscraper.dispatch._transfer.rsync", _copying)
    monkeypatch.setattr("personalscraper.dispatch.run.dispatch_one", dispatch_one)
    return returned


@pytest.mark.usefixtures("sigterm_net")
@pytest.mark.parametrize("move", ["new", "replace", "merge"])
def test_a_kill_while_a_filed_medium_leaves_the_staging_ends_the_tunnel_done(
    store: AppStore, test_config: Config, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, move: str
) -> None:
    """Each move has committed before it removes the staged folder: a kill there cuts nothing of the removal."""
    request = _running_tunnel(store)
    test_config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    medium = _staged_medium(test_config)
    dest = tmp_path / "disk_a" / "movies" / medium.name
    real_rmtree = _transfer.force_rmtree
    killed_at: list[Path] = []

    def removing(path: Path) -> None:
        if path == medium:
            killed_at.append(path)
            _kill_asked(test_config, request)
            os.kill(os.getpid(), signal.SIGTERM)
        real_rmtree(path)

    _verifying(monkeypatch)
    returned = _dispatching_by(monkeypatch, move, dest)
    monkeypatch.setattr("personalscraper.dispatch._transfer.force_rmtree", removing)

    code = worker.tunnel_body(_opener(_engine_dispatching(test_config)))(test_config, None, request, store)  # type: ignore[arg-type]

    assert code == 0
    assert (killed_at, returned) == ([medium], [True])
    assert not medium.exists() and (dest / "movie.mkv").exists()
    tunnel = store.tunnels.get(TunnelId("tunnel-1"))
    assert tunnel is not None and tunnel.state is TunnelState.DONE


@pytest.mark.usefixtures("sigterm_net")
@pytest.mark.parametrize("move", ["new", "replace", "merge"])
def test_a_kill_while_the_medium_is_still_being_copied_interrupts_the_move(
    store: AppStore, test_config: Config, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, move: str
) -> None:
    """Nothing is filed yet: the kill stops the copy, the tunnel blocked « killed », its medium in the staging."""
    request = _running_tunnel(store)
    test_config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    medium = _staged_medium(test_config)
    copied: list[bool] = []

    def killed_copy(*args: object, **kwargs: object) -> bool:
        _kill_asked(test_config, request)
        os.kill(os.getpid(), signal.SIGTERM)
        copied.append(True)  # pragma: no cover — the handler raises before this line
        return True

    _verifying(monkeypatch)
    _dispatching_by(monkeypatch, move, tmp_path / "disk_a" / "movies" / medium.name)
    monkeypatch.setattr("personalscraper.dispatch._transfer.rsync", killed_copy)

    code = worker.tunnel_body(_opener(_engine_dispatching(test_config)))(test_config, None, request, store)  # type: ignore[arg-type]

    assert code == KILLED_EXIT
    assert copied == []
    assert (medium / "movie.mkv").exists()
    assert _blocked_killed_on(store) is Rung.DISPATCH


@pytest.mark.usefixtures("sigterm_net")
def test_a_system_sigterm_after_filing_still_ends_the_worker_terminated(
    store: AppStore, test_config: Config, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only the lever's kill is let pass once the medium is filed: the machine's SIGTERM ends the worker as before."""
    request = _running_tunnel(store)
    test_config.paths.data_dir.mkdir(parents=True, exist_ok=True)

    def maintain(*args: object, **kwargs: object) -> None:
        os.kill(os.getpid(), signal.SIGTERM)

    def dispatch_one(verified: VerifyResult, *args: object, **kwargs: object) -> DispatchResult:
        return DispatchResult(source=verified.media_path, action="moved", disk="disk_a")

    _verifying(monkeypatch)
    monkeypatch.setattr("personalscraper.dispatch.run.dispatch_one", dispatch_one)
    monkeypatch.setattr("personalscraper.dispatch.post_maintenance.maybe_run_post_dispatch_maintenance", maintain)
    body = worker.tunnel_body(_opener(_engine_dispatching(test_config)))

    with pytest.raises(worker.WorkerTerminated):
        body(test_config, None, request, store)  # type: ignore[arg-type] — the fake opener ignores the settings


def _filing_disk(config: Config, disk: Path) -> Config:
    """The configuration filing films on one disk of the test's, no free-space threshold, its index under data.

    Args:
        config: The synthetic configuration.
        disk: The disk's root.

    Returns:
        The configuration.
    """
    disk.mkdir()
    config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    indexer = config.indexer.model_copy(update={"db_path": config.paths.data_dir / "library.db"})
    thresholds = config.thresholds.model_copy(update={"min_free_space_staging_gb": 0, "min_free_space_disk_gb": 0.0})
    disks = [DiskConfig(id="disk1", path=disk, categories=[CID.MOVIES])]
    return config.model_copy(update={"disks": disks, "indexer": indexer, "thresholds": thresholds})


def _verifying_what_is_staged(monkeypatch: pytest.MonkeyPatch) -> list[bool]:
    """Stand in the verify: a staged film is valid, one no longer in the staging is blocked.

    Args:
        monkeypatch: Pytest's patcher.

    Returns:
        Whether the medium was there, at each verify.
    """
    verified: list[bool] = []

    def verify_one(path: Path, settings: Settings, config: Config, *, fix: bool, event_bus: EventBus) -> VerifyResult:
        verified.append(path.exists())
        status = "valid" if path.exists() else "blocked"
        errors = [] if path.exists() else ["no such folder"]
        return VerifyResult(media_path=path, media_type="movie", category="movies", status=status, errors=errors)

    monkeypatch.setattr("personalscraper.verify.run.verify_one", verify_one)
    return verified


def _owed(config: Config) -> list[str]:
    """The folders the library is owed something of, their worker gone.

    Args:
        config: The configuration.

    Returns:
        Them.
    """
    held = [json.loads(one.read_text()) for one in (config.paths.data_dir / "filed-refreshes").glob("*.json")]
    return [one["folder"] for one in held if one["pid"] == 0]


def _a_minute_later(store: AppStore) -> None:
    """Date the tunnel's stays a minute back: the next execution runs later, as a requeued one does.

    Args:
        store: The store.
    """
    tunnel = store.tunnels.get(TunnelId("tunnel-1"))
    assert tunnel is not None
    tunnel.updated_at -= 60
    tunnel.rungs = [
        replace(entry, entered_at=entry.entered_at - 60, left_at=entry.left_at and entry.left_at - 60)
        for entry in tunnel.rungs
    ]
    store.tunnels.save(tunnel)


@pytest.mark.usefixtures("sigterm_net")
@pytest.mark.parametrize(
    "where",
    [
        "personalscraper.dispatch.run._drain_dispatch_outbox",
        "personalscraper.dispatch.run._enrich_after_dispatch",
        "personalscraper.dispatch.post_maintenance.maybe_run_post_dispatch_maintenance",
        # Between the staged folder's removal and the signal that the filing is complete.
        "personalscraper.dispatch.media_index.MediaIndex.add",
        "personalscraper.dispatch._item.media_ref_from_nfo",
    ],
    # No « outbox_publish » point: the dispatch publishes no outbox row any more.
    ids=["outbox_drain", "enrich", "maintenance", "index_write", "dispatched_emit"],
)
def test_a_system_sigterm_after_filing_resumes_after_the_filing(
    store: AppStore, test_config: Config, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, where: str
) -> None:
    """The machine's SIGTERM in what runs after the filing: the requeued run climbs on past the dispatch.

    The real dispatch files the film on a disk of the test's. Run again from its dispatch, the tunnel would
    verify a medium no longer in the staging and block for good.
    """
    if shutil.which("rsync") is None:
        pytest.skip("rsync not available on this system")
    config = _filing_disk(test_config, tmp_path / "Disk1")
    request = _running_tunnel(store)
    verified = _verifying_what_is_staged(monkeypatch)
    checked: list[str | None] = []
    killing = [True]

    def after_filing(*args: object, **kwargs: object) -> None:
        if killing:
            killing.clear()
            os.kill(os.getpid(), signal.SIGTERM)

    monkeypatch.setattr(where, after_filing)
    kernels = _engine_dispatching(config)
    kernels[Rung.PLEX] = lambda tunnel, medium: checked.append(tunnel.filed_path)
    body = worker.tunnel_body(_opener(kernels))

    with pytest.raises(worker.WorkerTerminated):
        body(config, None, request, store)  # type: ignore[arg-type] — the fake opener ignores the settings
    medium = config.paths.staging_dir / "001-MOVIES" / "Inception (2010)"
    assert not medium.exists(), "the film is not filed: the kill landed too early to test the resume"
    assert [Path(owed).name for owed in _owed(config)] == ["Inception (2010)"], "what the kill cut short is lost"
    _a_minute_later(store)

    code = body(config, None, request, store)  # type: ignore[arg-type]

    assert code == 0
    assert [Path(owed).name for owed in _owed(config)] == ["Inception (2010)"]
    tunnel = store.tunnels.get(TunnelId("tunnel-1"))
    assert tunnel is not None and (tunnel.state, tunnel.block_reason) == (TunnelState.DONE, None)
    assert verified == [True], "the requeued run verified the staging again"
    assert tunnel.filed_path is not None and (Path(tunnel.filed_path) / "movie.mkv").exists()
    assert checked == [tunnel.filed_path]
    assert [(entry.rung, entry.state) for entry in tunnel.rungs][-2:] == [
        (Rung.DISPATCH, RungState.DONE),
        (Rung.PLEX, RungState.DONE),
    ]
    assert [entry.rung for entry in tunnel.rungs].count(Rung.DISPATCH) == 1


@pytest.mark.usefixtures("sigterm_net")
@pytest.mark.parametrize("before", ["staged folder removed", "index written", "journey saved"])
def test_a_worker_killed_outright_once_the_film_is_in_the_library_is_taken_up_as_filed(
    store: AppStore, test_config: Config, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, before: str
) -> None:
    """SIGKILL, or a power cut, between the film's last rename and the journey's save: filed, told once.

    The journey was closed ``files_absent``, its film in the library, with no notice and no Plex refresh.
    """
    if shutil.which("rsync") is None:
        pytest.skip("rsync not available on this system")
    config = _filing_disk(test_config, tmp_path / "Disk1")
    medium = _staged_medium(config)
    where = {
        "staged folder removed": "personalscraper.dispatch._transfer.force_rmtree",
        "index written": "personalscraper.dispatch.media_index.MediaIndex.add",
        "journey saved": "personalscraper.dispatch._item.announce_filing_complete",
    }[before]
    (tmp_path / "config").write_bytes(pickle.dumps(config))
    (tmp_path / "Disk1" / ".here").touch()  # mounted, for the worker
    order = {
        "config": str(tmp_path / "config"),
        "source": str(medium),
        "category": CID.MOVIES,
        "journey": "tunnel-1",
        "at": 0,
        "said": str(tmp_path / "said.jsonl"),
        "under": [str(tmp_path / "Disk1")],
        "die_in": where,
    }
    ended = subprocess.run(
        [sys.executable, "-m", "tests.dispatch._cut_worker"],
        input=json.dumps(order) + "\n",
        stdout=subprocess.PIPE,
        text=True,
    )
    assert json.loads(ended.stdout) == -signal.SIGKILL
    assert medium.exists() is (before == "staged folder removed"), "the kill fell elsewhere"

    request = _running_tunnel(store)
    tunnel = store.tunnels.get(TunnelId("tunnel-1"))
    assert tunnel is not None
    tunnel.rung, tunnel.staging_path = Rung.DISPATCH, str(medium)
    store.tunnels.save(tunnel)
    if before == "journey saved":
        # Written by the filing just before: read alone, it says that another tunnel filed the medium.
        store.tunnels.record_filed(
            FiledRelease(FilingUnit("tmdb:1", None, None), tunnel.id, "a" * 40, "Release.a", chosen_at=1, filed_at=2)
        )
    verified = _verifying_what_is_staged(monkeypatch)
    told: list[ItemDispatched] = []
    bus = EventBus()
    bus.subscribe(ItemDispatched, told.append)
    kernels = _engine_dispatching(config, bus)
    checked: list[str | None] = []
    kernels[Rung.PLEX] = lambda tunnel, medium: checked.append(tunnel.filed_path)
    body = worker.tunnel_body(_opener(kernels))

    assert body(config, None, request, store) == 0  # type: ignore[arg-type]

    tunnel = store.tunnels.get(TunnelId("tunnel-1"))
    assert tunnel is not None and (tunnel.state, tunnel.closure_reason) == (TunnelState.DONE, None)
    assert tunnel.filed_path is not None and (Path(tunnel.filed_path) / "movie.mkv").read_bytes() == b"\x00" * 16
    assert not medium.exists()
    assert [(event.action, str(event.target_path)) for event in told] == [("moved", tunnel.filed_path)]
    assert checked == [tunnel.filed_path]
    assert verified == [], "the medium was read again in the staging"
    assert list((config.paths.data_dir / "filings").iterdir()) == []
    assert [left.name for left in (tmp_path / "Disk1").iterdir() if left.name.startswith(".tmp")] == []


@pytest.mark.usefixtures("sigterm_net")
@pytest.mark.parametrize("raises", ["index", "staged folder", "the end of the move", "remarks"])
def test_what_raises_once_the_film_is_in_the_library_never_blocks_its_journey(
    store: AppStore, test_config: Config, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, raises: str
) -> None:
    """The library's database held by another writer, or anything raised after the move: filed, told once, done.

    The journey was blocked by hand on « database is locked », then closed ``files_absent``, its film in the library,
    with no notice and no Plex refresh.
    """
    if shutil.which("rsync") is None:
        pytest.skip("rsync not available on this system")
    config = _filing_disk(test_config, tmp_path / "Disk1")
    medium = _staged_medium(config)
    request = _running_tunnel(store)
    _verifying(monkeypatch)
    where = {
        "index": "personalscraper.dispatch.media_index.MediaIndex.add",
        "staged folder": "personalscraper.dispatch._transfer.force_rmtree",
        "the end of the move": "personalscraper.dispatch.dispatcher.announce_filed",
        "remarks": "personalscraper.app.tunnels.kernels.add_remarks",
    }[raises]
    module, name = where.rsplit(".", 1)
    owner = pkgutil.resolve_name(module)
    real, failures = getattr(owner, name), [sqlite3.OperationalError("database is locked")]

    def _raising_once(*args: object, **kwargs: object) -> object:
        """Raise the first time, then do as the real one."""
        if failures:
            raise failures.pop()
        return real(*args, **kwargs)

    monkeypatch.setattr(owner, name, _raising_once)
    told: list[ItemDispatched] = []
    bus = EventBus()
    bus.subscribe(ItemDispatched, told.append)
    kernels = _engine_dispatching(config, bus)
    checked: list[str | None] = []
    kernels[Rung.PLEX] = lambda tunnel, medium: checked.append(tunnel.filed_path)
    body = worker.tunnel_body(_opener(kernels))

    for _execution in range(2):
        body(config, None, request, store)  # type: ignore[arg-type] — the fake opener ignores the settings
        tunnel = store.tunnels.get(TunnelId("tunnel-1"))
        assert tunnel is not None and tunnel.block_reason is None, tunnel
        if tunnel.state is TunnelState.DONE:
            break
        _a_minute_later(store)

    assert failures == [], "nothing raised: the case proves nothing"
    assert (tunnel.state, tunnel.closure_reason) == (TunnelState.DONE, None)
    assert tunnel.filed_path is not None and (Path(tunnel.filed_path) / "movie.mkv").read_bytes() == b"\x00" * 16
    assert not medium.exists()
    assert {(event.action, str(event.target_path)) for event in told} == {("moved", tunnel.filed_path)}
    assert len({event.correlation_id for event in told}) == 1, "a second notice beside the first"
    assert checked == [tunnel.filed_path]
    assert list((config.paths.data_dir / "filings").iterdir()) == []


@pytest.mark.usefixtures("sigterm_net")
def test_a_filing_whose_journey_could_not_be_saved_is_taken_up_by_the_next_worker(
    store: AppStore, test_config: Config, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The journeys' own database refuses every write from the filing on: the record stays, and the film is filed."""
    if shutil.which("rsync") is None:
        pytest.skip("rsync not available on this system")
    config = _filing_disk(test_config, tmp_path / "Disk1")
    medium = _staged_medium(config)
    request = _running_tunnel(store)
    _verifying(monkeypatch)
    repository = type(store.tunnels)
    refused: list[TunnelId] = []
    holding = [True]
    real_save = repository.save

    def _held(self: object, tunnel: Tunnel) -> None:
        """Refuse the save of a journey whose medium left the staging, during the first execution."""
        if not medium.exists() and holding:
            refused.append(tunnel.id)
            raise sqlite3.OperationalError("database is locked")
        real_save(self, tunnel)  # type: ignore[arg-type]

    monkeypatch.setattr(repository, "save", _held)
    kernels = _engine_dispatching(config)
    checked: list[str | None] = []
    kernels[Rung.PLEX] = lambda tunnel, medium: checked.append(tunnel.filed_path)
    body = worker.tunnel_body(_opener(kernels))
    # As ``open_engine_kernels`` has it, around the whole execution.
    with pytest.raises(sqlite3.OperationalError), keeping_until_told():
        body(config, None, request, store)  # type: ignore[arg-type] — the fake opener ignores the settings
    holding.clear()
    assert refused
    unsaved = store.tunnels.get(TunnelId("tunnel-1"))
    assert unsaved is not None and unsaved.filed_path is None
    assert len(list((config.paths.data_dir / "filings").iterdir())) == 1
    _a_minute_later(store)

    assert body(config, None, request, store) == 0  # type: ignore[arg-type]

    tunnel = store.tunnels.get(TunnelId("tunnel-1"))
    assert tunnel is not None and (tunnel.state, tunnel.closure_reason) == (TunnelState.DONE, None)
    assert tunnel.filed_path is not None and (Path(tunnel.filed_path) / "movie.mkv").exists()
    assert checked == [tunnel.filed_path]


def test_a_tunnel_resumed_past_its_filing_has_its_folder_in_the_index_before_it_goes_on(
    store: AppStore, test_config: Config, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Told by the supervisor's next cycle alone, a film announced was « not in the library » for up to a minute."""
    config = test_config.model_copy(
        update={"disks": [DiskConfig(id="disk1", path=tmp_path / "Disk1", categories=[CID.MOVIES])]}
    )
    folder = tmp_path / "Disk1" / "movies" / "Film (2020)"
    folder.mkdir(parents=True)
    request = _running_tunnel(store)
    tunnel = store.tunnels.get(TunnelId("tunnel-1"))
    assert tunnel is not None
    tunnel.advance(Rung.DISPATCH, 950)
    tunnel.filing_complete(str(folder), 960)
    store.tunnels.save(tunnel)
    said: list[str] = []
    monkeypatch.setattr("personalscraper.app.tunnels.filed_index.is_mounted", lambda _path: True)
    monkeypatch.setattr(
        "personalscraper.app.tunnels.filed_index._index_folder",
        lambda _config, _disk, told, _bus: said.append(f"index {told}") is None,
    )
    kernels: dict[Rung, RungKernel] = {rung: _passing for rung in Rung}
    kernels[Rung.PLEX] = lambda _tunnel, _medium: said.append("plex")

    assert worker.tunnel_body(_opener(kernels))(config, None, request, store) == 0  # type: ignore[arg-type]

    assert said == [f"index {folder}", "plex"]


def test_a_block_after_filing_is_resumed_after_the_filing(
    store: AppStore, test_config: Config, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failure past the filing blocks the tunnel; relaunched by hand, it does not verify the staging again."""
    request = _running_tunnel(store)
    test_config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    verified = _verifying_what_is_staged(monkeypatch)
    owed: list[Path] = []
    monkeypatch.setattr(
        "personalscraper.app.tunnels.filed_index.owe_again", lambda _config, folder: owed.append(folder)
    )

    def dispatch_one(verified_medium: VerifyResult, *args: object, **kwargs: object) -> DispatchResult:
        shutil.rmtree(verified_medium.media_path)  # the move: the medium leaves the staging
        return DispatchResult(
            source=verified_medium.media_path, action="moved", disk="disk_a", destination=tmp_path / "disk_a" / "film"
        )

    def closing() -> None:
        raise RuntimeError("the reconcile would not close")

    reconcile = SimpleNamespace(settle=lambda: None, close=closing)
    monkeypatch.setattr(
        "personalscraper.subscribers.dispatch_reconcile.build_post_dispatch_reconcile_subscriber",
        lambda bus, acquire, on_their_way, carried_torrents: reconcile,
    )
    monkeypatch.setattr(
        "personalscraper.dispatch.post_maintenance.maybe_run_post_dispatch_maintenance", lambda *a, **k: None
    )
    monkeypatch.setattr("personalscraper.dispatch.run.dispatch_one", dispatch_one)
    body = worker.tunnel_body(_opener(_engine_dispatching(test_config)))
    assert body(test_config, None, request, store) == 0  # type: ignore[arg-type]
    tunnel = store.tunnels.get(TunnelId("tunnel-1"))
    assert tunnel is not None and (tunnel.state, tunnel.rung) == (TunnelState.BLOCKED, Rung.DISPATCH)
    tunnel.resume(int(time.time()))
    store.tunnels.save(tunnel)
    _a_minute_later(store)

    code = body(test_config, None, request, store)  # type: ignore[arg-type]

    assert code == 0
    tunnel = store.tunnels.get(TunnelId("tunnel-1"))
    assert tunnel is not None and (tunnel.state, tunnel.block_reason) == (TunnelState.DONE, None)
    assert verified == [True], "the relaunch verified the staging again"
    assert owed == [tmp_path / "disk_a" / "film"], "the library is told again of what the tunnel filed"
    assert [(entry.rung, entry.state) for entry in tunnel.rungs][-1] == (Rung.DISPATCH, RungState.DONE)
    assert [block.reason for block in tunnel.blocks] == [BlockReason.STEP_ERROR]


@pytest.mark.usefixtures("sigterm_net")
@pytest.mark.parametrize("move", ["new", "replace", "merge"])
def test_a_system_sigterm_while_a_filed_medium_leaves_the_staging_waits_for_the_filed_folder(
    store: AppStore, test_config: Config, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, move: str
) -> None:
    """The machine's SIGTERM at the staged folder's removal: the removal ends, the folder is kept, then it dies.

    Delivered at once, it would leave the staged folder gone or partly removed and no filed folder on the tunnel.
    """
    request = _running_tunnel(store)
    test_config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    medium = _staged_medium(test_config)
    dest = tmp_path / "disk_a" / "movies" / medium.name
    verified = _verifying_what_is_staged(monkeypatch)
    returned: list[bool] = []

    def dispatch_one(verified_medium: VerifyResult, *args: object, **kwargs: object) -> DispatchResult:
        returned.append(_moving(move, verified_medium.media_path, dest))
        return DispatchResult(source=verified_medium.media_path, action="moved", disk="disk_a", destination=dest)

    _dispatching_by(monkeypatch, move, dest)
    monkeypatch.setattr("personalscraper.dispatch.run.dispatch_one", dispatch_one)
    monkeypatch.setattr(
        "personalscraper.dispatch.post_maintenance.maybe_run_post_dispatch_maintenance", lambda *a, **k: None
    )
    real_rmtree = _transfer.force_rmtree
    killed_at: list[Path] = []

    def removing(path: Path) -> None:
        if path == medium and not killed_at:
            killed_at.append(path)
            os.kill(os.getpid(), signal.SIGTERM)
        real_rmtree(path)

    monkeypatch.setattr("personalscraper.dispatch._transfer.force_rmtree", removing)
    body = worker.tunnel_body(_opener(_engine_dispatching(test_config)))

    with pytest.raises(worker.WorkerTerminated):
        body(test_config, None, request, store)  # type: ignore[arg-type] — the fake opener ignores the settings
    assert (killed_at, medium.exists()) == ([medium], False)
    _a_minute_later(store)

    code = body(test_config, None, request, store)  # type: ignore[arg-type]

    assert code == 0
    assert (verified, returned) == ([True], [True])
    tunnel = store.tunnels.get(TunnelId("tunnel-1"))
    assert tunnel is not None and (tunnel.state, tunnel.filed_path) == (TunnelState.DONE, str(dest))


@pytest.mark.usefixtures("sigterm_net")
def test_an_index_refusing_under_a_held_sigterm_leaves_the_film_filed_and_the_worker_terminated(
    store: AppStore, test_config: Config, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The held SIGTERM is never lost, nor the filing: its folder saved and its index owed, then the worker dies."""
    if shutil.which("rsync") is None:
        pytest.skip("rsync not available on this system")
    config = _filing_disk(test_config, tmp_path / "Disk1")
    request = _running_tunnel(store)
    _verifying_what_is_staged(monkeypatch)

    def failing_index_write(*args: object, **kwargs: object) -> None:
        os.kill(os.getpid(), signal.SIGTERM)
        raise RuntimeError("the index would not write")

    monkeypatch.setattr("personalscraper.dispatch.media_index.MediaIndex.add", failing_index_write)
    body = worker.tunnel_body(_opener(_engine_dispatching(config)))

    with pytest.raises(worker.WorkerTerminated):
        body(config, None, request, store)  # type: ignore[arg-type] — the fake opener ignores the settings

    tunnel = store.tunnels.get(TunnelId("tunnel-1"))
    assert tunnel is not None and (tunnel.block_reason, tunnel.rung) == (None, Rung.DISPATCH)
    assert tunnel.filed_path is not None and (Path(tunnel.filed_path) / "movie.mkv").exists()
    assert len(_owed(config)) == 1, "the film is in the library and nothing would tell the page"


def _failing_filed_saves(store: AppStore, monkeypatch: pytest.MonkeyPatch, times: int) -> list[str]:
    """Have the first *times* saves of a running tunnel carrying its filed folder fail.

    Args:
        store: The store.
        monkeypatch: Pytest's patcher.
        times: How many fail.

    Returns:
        The folder of each save that failed.
    """
    repository = store.tunnels
    real_save = repository.save
    failed: list[str] = []

    def save(tunnel: Tunnel) -> None:
        if tunnel.filed_path is not None and tunnel.state is TunnelState.RUNNING and len(failed) < times:
            failed.append(tunnel.filed_path)
            raise sqlite3.OperationalError("database is locked")
        real_save(tunnel)

    monkeypatch.setattr(repository, "save", save)
    return failed


def _stored_filed_path(store: AppStore) -> str | None:
    """The filed folder the store holds for the tunnel.

    Args:
        store: The store.

    Returns:
        The folder, or ``None``.
    """
    tunnel = store.tunnels.get(TunnelId("tunnel-1"))
    assert tunnel is not None
    return tunnel.filed_path


def test_a_filed_folder_unsaved_at_the_signal_is_saved_by_the_next_announcement(
    store: AppStore, test_config: Config, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One failed save at the signal blocks nothing, and the folder is stored before the maintenance runs."""
    if shutil.which("rsync") is None:
        pytest.skip("rsync not available on this system")
    config = _filing_disk(test_config, tmp_path / "Disk1")
    request = _running_tunnel(store)
    _verifying_what_is_staged(monkeypatch)
    failed = _failing_filed_saves(store, monkeypatch, 1)
    stored_at_maintenance: list[str | None] = []
    monkeypatch.setattr(
        "personalscraper.dispatch.post_maintenance.maybe_run_post_dispatch_maintenance",
        lambda *a, **k: stored_at_maintenance.append(_stored_filed_path(store)),
    )

    code = worker.tunnel_body(_opener(_engine_dispatching(config)))(config, None, request, store)  # type: ignore[arg-type]

    assert code == 0
    assert len(failed) == 1
    assert stored_at_maintenance == [failed[0]]
    tunnel = store.tunnels.get(TunnelId("tunnel-1"))
    assert tunnel is not None and (tunnel.state, tunnel.block_reason) == (TunnelState.DONE, None)


@pytest.mark.usefixtures("sigterm_net")
@pytest.mark.parametrize(
    ("where", "failures"),
    [
        ("personalscraper.dispatch.run._drain_dispatch_outbox", 1),
        ("personalscraper.dispatch.run._enrich_after_dispatch", 1),
        ("personalscraper.dispatch.post_maintenance.maybe_run_post_dispatch_maintenance", 1),
        # Both announcements fail: the SIGTERM held from the move waits for the rung's exit.
        ("personalscraper.dispatch.media_index.MediaIndex.add", 2),
    ],
    ids=["outbox_drain", "enrich", "maintenance", "both_announcements"],
)
def test_a_system_sigterm_after_a_failed_filed_save_resumes_after_the_filing(
    store: AppStore, test_config: Config, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, where: str, failures: int
) -> None:
    """The filed folder's save failing, then the machine's SIGTERM: the requeued run still climbs on."""
    if shutil.which("rsync") is None:
        pytest.skip("rsync not available on this system")
    config = _filing_disk(test_config, tmp_path / "Disk1")
    request = _running_tunnel(store)
    verified = _verifying_what_is_staged(monkeypatch)
    failed = _failing_filed_saves(store, monkeypatch, failures)
    checked: list[str | None] = []
    killing = [True]

    def after_filing(*args: object, **kwargs: object) -> None:
        if killing:
            killing.clear()
            os.kill(os.getpid(), signal.SIGTERM)

    monkeypatch.setattr(where, after_filing)
    kernels = _engine_dispatching(config)
    kernels[Rung.PLEX] = lambda tunnel, medium: checked.append(tunnel.filed_path)
    body = worker.tunnel_body(_opener(kernels))

    with pytest.raises(worker.WorkerTerminated):
        body(config, None, request, store)  # type: ignore[arg-type] — the fake opener ignores the settings
    assert (len(failed), checked) == (failures, [])
    assert _stored_filed_path(store) == failed[0]
    _a_minute_later(store)

    code = body(config, None, request, store)  # type: ignore[arg-type]

    assert code == 0
    tunnel = store.tunnels.get(TunnelId("tunnel-1"))
    assert tunnel is not None and (tunnel.state, tunnel.block_reason) == (TunnelState.DONE, None)
    assert verified == [True], "the requeued run verified the staging again"
    assert checked == [failed[0]]


@pytest.mark.usefixtures("sigterm_net")
@pytest.mark.parametrize(
    "where",
    [
        "personalscraper.dispatch.run._drain_dispatch_outbox",
        "personalscraper.dispatch.run._enrich_after_dispatch",
        "personalscraper.dispatch.post_maintenance.maybe_run_post_dispatch_maintenance",
    ],
    ids=["outbox_drain", "enrich", "maintenance"],
)
def test_a_system_sigterm_once_the_filed_folder_is_saved_cuts_the_work_at_once(
    store: AppStore, test_config: Config, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, where: str
) -> None:
    """The hold ends with the save: the long work after the filing is not run on under a stopping machine."""
    if shutil.which("rsync") is None:
        pytest.skip("rsync not available on this system")
    config = _filing_disk(test_config, tmp_path / "Disk1")
    request = _running_tunnel(store)
    _verifying_what_is_staged(monkeypatch)
    ran_on: list[bool] = []

    def after_filing(*args: object, **kwargs: object) -> None:
        os.kill(os.getpid(), signal.SIGTERM)
        ran_on.append(True)  # pragma: no cover — the handler raises before this line

    monkeypatch.setattr(where, after_filing)

    with pytest.raises(worker.WorkerTerminated):
        worker.tunnel_body(_opener(_engine_dispatching(config)))(config, None, request, store)  # type: ignore[arg-type]

    assert ran_on == []


@pytest.mark.usefixtures("sigterm_net")
def test_a_held_sigterm_outlives_a_climb_that_raises(
    store: AppStore, test_config: Config, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every save of the filed folder failing, the climb raises: the tunnel is blocked, then the worker dies."""
    if shutil.which("rsync") is None:
        pytest.skip("rsync not available on this system")
    config = _filing_disk(test_config, tmp_path / "Disk1")
    request = _running_tunnel(store)
    _verifying_what_is_staged(monkeypatch)
    # The two announcements, then the rung's exit; the block is saved from what the store holds.
    failed = _failing_filed_saves(store, monkeypatch, 3)
    monkeypatch.setattr(
        "personalscraper.dispatch.media_index.MediaIndex.add", lambda *a, **k: os.kill(os.getpid(), signal.SIGTERM)
    )
    body = worker.tunnel_body(_opener(_engine_dispatching(config)))

    with pytest.raises(worker.WorkerTerminated):
        body(config, None, request, store)  # type: ignore[arg-type] — the fake opener ignores the settings

    assert len(failed) == 3
    tunnel = store.tunnels.get(TunnelId("tunnel-1"))
    assert tunnel is not None and (tunnel.state, tunnel.rung) == (TunnelState.BLOCKED, Rung.DISPATCH)
    assert tunnel.block_details == {"error": "database is locked"}
