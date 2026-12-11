"""The pipeline's levers on v1, over every lane (K4b P21, DESIGN § 2.13, O-6 A).

``readPipeline``, ``pausePipeline``, ``resumePipeline``, ``killPipeline`` and ``setWatcher``.

Each verb's answer, refusal and right: the reads ask ``system.view``, the levers ``pipeline.control``
and are refused on a read-only instance. A pause stops admission (the supervisor admits no tunnel
while it stands); a kill signals every running tunnel and pipeline-lane worker once, and leaves the
queued ones queued. The signal is a stand-in: no process is ever killed here.
"""

from __future__ import annotations

import json
import signal
import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.accounts.rights import WRITE_RIGHTS, Right
from personalscraper.app.services import AppServices
from personalscraper.app.supervisor.ids import RunUid
from personalscraper.app.supervisor.launcher import kill_mark
from personalscraper.app.supervisor.model import (
    AcquisitionJob,
    JobKind,
    RunKind,
    RunOptions,
    RunRequest,
    RunTrigger,
    ScheduledJob,
    TunnelAction,
    TunnelJob,
)
from personalscraper.app.supervisor.service import RunService
from personalscraper.app.supervisor.supervisor import Supervisor
from personalscraper.app.tunnels.events import PipelineStateChanged
from personalscraper.app.tunnels.model import Rung
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.pipeline import PipelineConfig, TunnelsConfig
from personalscraper.conf.models.watch_seed import WatchConfig
from personalscraper.core.event_bus import EventBus
from personalscraper.pipeline_history import PipelineRunWriter
from tests.unit.app.supervisor.fakes import FakeWorkerLauncher

_CONTROL = frozenset({Right.PIPELINE_CONTROL})
# A run's start and how long it ran, apart enough that its start and its end cannot be mistaken.
_STARTED_AT = 1_700_000_000.0
_RAN_FOR = 754.0
_VIEW = frozenset({Right.SYSTEM_VIEW})
_LEVERS = [
    ("/pipeline/pause", None),
    ("/pipeline/resume", None),
    ("/pipeline/kill", None),
    ("/pipeline/watcher", {"enabled": False}),
]
_ADMIN = Actor.system(
    InstanceCeiling(forbidden=frozenset(), read_only=False), account_id=AccountId("account-admin"), name="admin"
)


class _Signals:
    """A stand-in for ``os.kill``: it records each signal sent, and sends none.

    Attributes:
        sent: The ``(pid, signal)`` pairs, in order.
        gone: The process ids that answer « no such process ».
    """

    def __init__(self) -> None:
        """Record nothing yet."""
        self.sent: list[tuple[int, int]] = []
        self.gone: set[int] = set()

    def __call__(self, pid: int, sig: int) -> None:
        """Record one signal.

        Args:
            pid: The process signalled.
            sig: The signal.

        Raises:
            ProcessLookupError: For a pid in :attr:`gone`.
        """
        self.sent.append((pid, sig))
        if pid in self.gone:
            raise ProcessLookupError(pid)


def _services(client: TestClient) -> AppServices:
    """The services the client's application runs on.

    Args:
        client: The test client.

    Returns:
        Its services.
    """
    return client.app.state.services  # type: ignore[attr-defined,no-any-return]


@pytest.fixture
def test_config(test_config: Config) -> Config:
    """The synthetic config with ``watch.enabled`` on: the trigger these tests read is the lever's alone.

    Args:
        test_config: The synthetic config, whose watcher is off by default.

    Returns:
        A copy with the watcher on.
    """
    return test_config.model_copy(update={"watch": WatchConfig(enabled=True)})


@pytest.fixture
def signals(monkeypatch: pytest.MonkeyPatch) -> _Signals:
    """Every lever's signal goes to a stand-in, never to a process.

    Args:
        monkeypatch: Pytest's patcher.

    Returns:
        The stand-in.
    """
    stand_in = _Signals()
    monkeypatch.setattr("personalscraper.app.tunnels.levers.send_signal", stand_in)
    return stand_in


def _admitted(services: AppServices, kind: RunKind, pid: int, now: float, *, tunnel_id: str = "tunnel-1") -> RunUid:
    """Store a request of *kind* admitted with its worker *pid*, its heartbeat fresh at *now*.

    Args:
        services: The services (their ``app.db``).
        kind: The request's kind.
        pid: Its worker's process id.
        now: The epoch it was admitted at.
        tunnel_id: The tunnel, for a tunnel request.

    Returns:
        Its uid.
    """
    options: RunOptions | AcquisitionJob | TunnelJob = RunOptions()
    if kind is RunKind.TUNNEL:
        options = TunnelJob(TunnelAction.START, tunnel_id)
    elif kind is RunKind.ACQUISITION:
        options = AcquisitionJob(kind=JobKind.DETECT)
    request = RunRequest.ask(kind, RunTrigger.SYSTEM, options, AccountId("account-admin"), now - 1)
    store = services.app_store
    store.runs.insert(request)
    request.admit(pid, now)
    store.runs.save(request)
    return request.uid


def _queued_tunnel(services: AppServices, tunnel_id: str, now: float) -> RunUid:
    """Store a tunnel request still queued.

    Args:
        services: The services.
        tunnel_id: The tunnel.
        now: The ask's epoch.

    Returns:
        Its uid.
    """
    request = RunRequest.ask(
        RunKind.TUNNEL, RunTrigger.SYSTEM, TunnelJob(TunnelAction.START, tunnel_id), AccountId("account-admin"), now
    )
    services.app_store.runs.insert(request)
    return request.uid


class TestReadPipeline:
    """``GET /pipeline/status``: the state over every lane, the trigger, its liveness, and the last run."""

    def test_an_idle_pipeline_reads_idle_with_its_nine_steps(self, v1_client: Callable[..., TestClient]) -> None:
        """Nothing asked: ``idle``, the trigger on, the nine engine steps by their code, no ``last`` (row 106)."""
        response = v1_client(rights=_VIEW).get("/pipeline/status")

        assert response.status_code == 200
        body = response.json()
        assert body["state"] == "idle"
        assert body["watcherEnabled"] is True
        assert [step["name"] for step in body["steps"]] == [rung.value for rung in Rung if rung is not Rung.PLEX]
        assert all(set(step) == {"name"} for step in body["steps"])
        assert "last" in body and body["last"] is None

    def test_the_status_says_the_configuration_lets_the_trigger_run(self, v1_client: Callable[..., TestClient]) -> None:
        """``watch.enabled`` on: ``watcherConfigured`` is on the wire, true, so the screen offers the lever."""
        assert v1_client(rights=_VIEW).get("/pipeline/status").json()["watcherConfigured"] is True

    def test_with_no_live_lease_the_trigger_is_down(self, v1_client: Callable[..., TestClient]) -> None:
        """The trigger on but no supervisor holding its lease: ``watcherDown``, a fault told from « off »."""
        assert v1_client(rights=_VIEW).get("/pipeline/status").json()["watcherDown"] is True

    def test_a_live_lease_keeps_the_trigger_up(self, v1_client: Callable[..., TestClient]) -> None:
        """A supervisor holding a live lease: the trigger answers."""
        client = v1_client(rights=_VIEW)
        _services(client).app_store.lease.claim(4242, "host-a", 10**10, 60.0, lambda _pid: True)

        assert client.get("/pipeline/status").json()["watcherDown"] is False

    def test_a_running_tunnel_reads_running(self, v1_client: Callable[..., TestClient]) -> None:
        """A tunnel being run is the pipeline running, as a pipeline-lane run is."""
        client = v1_client(rights=_VIEW)
        _admitted(_services(client), RunKind.TUNNEL, 4001, 10**10)

        assert client.get("/pipeline/status").json()["state"] == "running"

    def test_a_queued_tunnel_reads_queued(self, v1_client: Callable[..., TestClient]) -> None:
        """A tunnel asked and not yet admitted: ``queued``."""
        client = v1_client(rights=_VIEW)
        _queued_tunnel(_services(client), "tunnel-1", 1000.0)

        assert client.get("/pipeline/status").json()["state"] == "queued"

    def test_an_acquisition_pass_is_the_pipeline_running(self, v1_client: Callable[..., TestClient]) -> None:
        """The state reads every lane: an acquisition pass alone is the pipeline ``running``."""
        client = v1_client(rights=_VIEW)
        _admitted(_services(client), RunKind.ACQUISITION, 4001, 10**10)

        assert client.get("/pipeline/status").json()["state"] == "running"

    @pytest.mark.parametrize("admitted", [True, False], ids=["running", "waiting"])
    def test_a_scheduled_job_is_not_the_pipeline(self, v1_client: Callable[..., TestClient], admitted: bool) -> None:
        """A job (K8) is no pipeline run: running or waiting, it leaves the pipeline ``idle``."""
        client = v1_client(rights=_VIEW)
        store = _services(client).app_store
        job = ScheduledJob("health-check")
        request = RunRequest.ask(RunKind.JOB, RunTrigger.SCHEDULE, job, AccountId("account-admin"), 1000.0)
        store.runs.insert(request)
        if admitted:
            request.admit(4001, 10**10)
            store.runs.save(request)

        assert client.get("/pipeline/status").json()["state"] == "idle"

    def test_an_unreadable_library_is_unavailable(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """``library.db`` present but no database: 503 ``library.unavailable``, never a run-less ``last``."""
        assert test_config.indexer.db_path is not None
        index = Path(test_config.indexer.db_path)
        index.parent.mkdir(parents=True, exist_ok=True)
        index.write_bytes(b"not a database, " * 64)

        response = v1_client(rights=_VIEW).get("/pipeline/status")

        assert response.status_code == 503
        assert response.json()["code"] == "library.unavailable"

    def test_the_last_run_is_the_newest_settled_pipeline_run(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """``last`` reads ``pipeline_run``: the newest settled pipeline row, as facts (row 106, D-L08-5)."""
        assert test_config.indexer.db_path is not None
        writer = PipelineRunWriter(Path(test_config.indexer.db_path))
        writer.insert("run-old", trigger="cli", dry_run=False, pid=1)
        writer.finalize("run-old", "error")
        writer.insert("run-new", trigger="completion", dry_run=False, pid=1)
        writer.update_step(
            "run-new",
            "ingest",
            1.0,
            2.0,
            "success",
            success_count=3,
            skip_count=79,
            error_count=0,
            unmatched_count=0,
            counts={"copied": 3},
        )
        writer.update_step("run-new", "sort", 2.0, 3.0, "error")
        writer.finalize("run-new", "success")
        writer.insert("run-going", trigger="web", dry_run=False, pid=1)
        writer.insert("run-maintenance", trigger="web", dry_run=False, pid=1, kind="maintenance")
        writer.finalize("run-maintenance", "success")

        last = v1_client(rights=_VIEW).get("/pipeline/status").json()["last"]

        assert (last["uid"], last["trigger"], last["outcome"]) == ("run-new", "completion", "success")
        assert last["facts"] == [
            {
                "name": "ingest",
                "status": "success",
                "successCount": 3,
                "skipCount": 79,
                "errorCount": 0,
                "unmatchedCount": 0,
                "counts": {"copied": 3},
            },
            {
                "name": "sort",
                "status": "error",
                "successCount": None,
                "skipCount": None,
                "errorCount": None,
                "unmatchedCount": None,
                "counts": None,
            },
        ]
        assert isinstance(last["when"], float) and last["when"] > 0
        assert isinstance(last["duration"], float) and last["duration"] >= 0

    def test_the_last_run_s_start_duration_and_counts_are_its_own(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """``when`` is the run's start, ``duration`` its end less its start, each count its own (finding 10).

        The start and the end are written apart, and the four counts differ: a ``when`` read off the end, a
        duration of zero or two counts swapped each fails.
        """
        assert test_config.indexer.db_path is not None
        index = Path(test_config.indexer.db_path)
        writer = PipelineRunWriter(index)
        writer.insert("run-1", trigger="cli", dry_run=False, pid=1)
        writer.update_step(
            "run-1",
            "ingest",
            1.0,
            2.0,
            "success",
            success_count=3,
            skip_count=79,
            error_count=5,
            unmatched_count=2,
        )
        writer.finalize("run-1", "success")
        with sqlite3.connect(index) as conn:
            conn.execute(
                "UPDATE pipeline_run SET started_at = ?, ended_at = ? WHERE run_uid = ?",
                (_STARTED_AT, _STARTED_AT + _RAN_FOR, "run-1"),
            )

        last = v1_client(rights=_VIEW).get("/pipeline/status").json()["last"]

        assert (last["when"], last["duration"]) == (_STARTED_AT, _RAN_FOR)
        [fact] = last["facts"]
        assert (fact["successCount"], fact["skipCount"], fact["errorCount"], fact["unmatchedCount"]) == (3, 79, 5, 2)

    def test_a_malformed_step_record_reads_as_absent_facts(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """A ``steps_json`` entry whose values are malformed serves nulls, never a 500 (finding 9).

        A count spelled as a string or a boolean, a status that is no string, ``counts`` a list or holding
        non-integers: each is no fact, and the read still answers.
        """
        assert test_config.indexer.db_path is not None
        index = Path(test_config.indexer.db_path)
        writer = PipelineRunWriter(index)
        writer.insert("run-1", trigger="cli", dry_run=False, pid=1)
        writer.finalize("run-1", "success")
        steps = [
            {
                "name": "ingest",
                "status": 7,
                "success_count": "3",
                "skip_count": True,
                "error_count": 1.5,
                "unmatched_count": None,
                "counts": ["copied", 3],
            },
            {"name": "sort", "status": "success", "counts": {"moved": 2, "kept": "x", "late": False}},
            {"name": "clean", "status": "success", "counts": {"kept": "x"}},
            {"status": "success"},
        ]
        with sqlite3.connect(index) as conn:
            conn.execute("UPDATE pipeline_run SET steps_json = ? WHERE run_uid = ?", (json.dumps(steps), "run-1"))

        response = v1_client(rights=_VIEW).get("/pipeline/status")

        assert response.status_code == 200
        absent = {"successCount": None, "skipCount": None, "errorCount": None, "unmatchedCount": None}
        assert response.json()["last"]["facts"] == [
            {"name": "ingest", "status": None, **absent, "counts": None},
            {"name": "sort", "status": "success", **absent, "counts": {"moved": 2}},
            {"name": "clean", "status": "success", **absent, "counts": None},
        ]

    def test_without_system_view_it_is_forbidden(self, v1_client: Callable[..., TestClient]) -> None:
        """``pipeline.control`` alone does not read the pipeline: 403 ``right.missing`` naming ``system.view``."""
        response = v1_client(rights=_CONTROL).get("/pipeline/status")

        assert response.status_code == 403
        assert response.json()["params"] == {"rights": ["system.view"]}


class TestPause:
    """``POST /pipeline/pause`` and ``/resume``: the supervisor's sentinel, set and lifted."""

    def test_a_pause_sets_the_sentinel_and_reads_paused(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """A tunnel running: the pause answers ``paused`` and ``pipeline.pause`` stands."""
        client = v1_client(rights=_CONTROL | _VIEW)
        _admitted(_services(client), RunKind.TUNNEL, 4001, 10**10)

        response = client.post("/pipeline/pause")

        assert (response.status_code, response.json()) == (200, {"state": "paused"})
        assert (test_config.paths.data_dir / "pipeline.pause").exists()
        assert client.get("/pipeline/status").json()["state"] == "paused"

    def test_a_pause_with_nothing_asked_reads_paused(self, v1_client: Callable[..., TestClient]) -> None:
        """Nothing runs or waits: the pause stands all the same, and reads ``paused`` so it can be lifted."""
        client = v1_client(rights=_CONTROL | _VIEW)

        assert client.post("/pipeline/pause").json() == {"state": "paused"}
        assert client.get("/pipeline/status").json()["state"] == "paused"

    def test_paused_the_supervisor_admits_no_tunnel(
        self, v1_client: Callable[..., TestClient], test_config: Config
    ) -> None:
        """The pause asked over v1, a tunnel queued: the supervisor's tick starts no worker."""
        client = v1_client(rights=_CONTROL)
        services = _services(client)
        _queued_tunnel(services, "tunnel-1", 1000.0)
        client.post("/pipeline/pause")
        config = test_config.model_copy(
            update={"pipeline": PipelineConfig(tunnels=TunnelsConfig(enabled=True, max_parallel=2))}
        )
        launcher = FakeWorkerLauncher()
        store = services.app_store
        supervisor = Supervisor(
            store=store,
            runs=RunService(store=store, data_dir=config.paths.data_dir),
            system_actor=lambda: _ADMIN,
            event_bus=EventBus(),
            config=config,
            launcher=launcher,
            watcher=None,
            pid=100,
            host="host-a",
            pid_alive=lambda _pid: True,
        )

        supervisor.tick_admission()
        assert launcher.started == []

        client.post("/pipeline/resume")
        supervisor.tick_admission()
        assert len(launcher.started) == 1

    def test_a_resume_lifts_the_sentinel(self, v1_client: Callable[..., TestClient], test_config: Config) -> None:
        """The resume removes ``pipeline.pause``; the running tunnel reads ``running`` again."""
        client = v1_client(rights=_CONTROL)
        _admitted(_services(client), RunKind.TUNNEL, 4001, 10**10)
        client.post("/pipeline/pause")

        response = client.post("/pipeline/resume")

        assert (response.status_code, response.json()) == (200, {"state": "running"})
        assert not (test_config.paths.data_dir / "pipeline.pause").exists()


class TestKill:
    """``POST /pipeline/kill``: every running tunnel and pipeline-lane worker signalled, once."""

    def test_every_running_worker_is_signalled_once(
        self, v1_client: Callable[..., TestClient], signals: _Signals
    ) -> None:
        """Two tunnels and a pipeline run running: one SIGTERM each, and the answer is ``stopping``."""
        client = v1_client(rights=_CONTROL)
        services = _services(client)
        _admitted(services, RunKind.TUNNEL, 4001, 10**10, tunnel_id="tunnel-1")
        _admitted(services, RunKind.TUNNEL, 4002, 10**10, tunnel_id="tunnel-2")
        _admitted(services, RunKind.PIPELINE, 4003, 10**10)

        response = client.post("/pipeline/kill")

        assert (response.status_code, response.json()) == (200, {"state": "stopping"})
        assert sorted(signals.sent) == [(4001, signal.SIGTERM), (4002, signal.SIGTERM), (4003, signal.SIGTERM)]

    def test_a_queued_tunnel_is_left_queued(self, v1_client: Callable[..., TestClient], signals: _Signals) -> None:
        """A tunnel not yet admitted has no worker: nothing is signalled, its request still waits."""
        client = v1_client(rights=_CONTROL)
        services = _services(client)
        uid = _queued_tunnel(services, "tunnel-1", 1000.0)

        response = client.post("/pipeline/kill")

        assert response.json() == {"state": "queued"}
        assert signals.sent == []
        assert [request.uid for request in services.app_store.runs.queued()] == [uid]

    def test_the_acquisition_pass_is_not_the_pipeline_s(
        self, v1_client: Callable[..., TestClient], signals: _Signals
    ) -> None:
        """The kill reaches the pipeline and tunnel lanes only: the acquisition pass is left running, and read so."""
        client = v1_client(rights=_CONTROL)
        _admitted(_services(client), RunKind.ACQUISITION, 4001, 10**10)

        assert client.post("/pipeline/kill").json() == {"state": "running"}
        assert signals.sent == []

    def test_a_silent_worker_s_pid_is_never_signalled(
        self, v1_client: Callable[..., TestClient], signals: _Signals
    ) -> None:
        """A heartbeat gone stale: its pid may name another process by now, so it is left to the supervisor."""
        client = v1_client(rights=_CONTROL)
        _admitted(_services(client), RunKind.TUNNEL, 4001, 1000.0)

        client.post("/pipeline/kill")

        assert signals.sent == []

    def test_a_worker_already_gone_is_no_failure(self, v1_client: Callable[..., TestClient], signals: _Signals) -> None:
        """Its process ended between the read and the signal: the kill still answers."""
        client = v1_client(rights=_CONTROL)
        _admitted(_services(client), RunKind.TUNNEL, 4001, 10**10)
        signals.gone.add(4001)

        response = client.post("/pipeline/kill")

        assert response.status_code == 200
        assert signals.sent == [(4001, signal.SIGTERM)]

    def test_a_tunnel_s_kill_is_marked_before_its_signal(
        self,
        v1_client: Callable[..., TestClient],
        signals: _Signals,
        test_config: Config,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The tunnel's kill mark stands when its worker is signalled: its worker tells the lever's SIGTERM apart.

        A pipeline-lane worker dies of its SIGTERM (as v0's run did): it gets no mark.
        """
        client = v1_client(rights=_CONTROL)
        services = _services(client)
        tunnel_uid = _admitted(services, RunKind.TUNNEL, 4001, 10**10)
        pipeline_uid = _admitted(services, RunKind.PIPELINE, 4002, 10**10)
        data_dir = test_config.paths.data_dir
        marked_at_signal: list[bool] = []

        def record(pid: int, sig: int) -> None:
            if pid == 4001:
                marked_at_signal.append(kill_mark(data_dir, tunnel_uid).exists())
            signals(pid, sig)

        monkeypatch.setattr("personalscraper.app.tunnels.levers.send_signal", record)

        client.post("/pipeline/kill")

        assert marked_at_signal == [True]
        assert len(signals.sent) == 2
        assert not kill_mark(data_dir, pipeline_uid).exists()

    def test_a_gone_worker_s_mark_is_taken_back(
        self, v1_client: Callable[..., TestClient], signals: _Signals, test_config: Config
    ) -> None:
        """No process took the signal: its mark is removed, so no later worker of that request reads an old kill."""
        client = v1_client(rights=_CONTROL)
        uid = _admitted(_services(client), RunKind.TUNNEL, 4001, 10**10)
        signals.gone.add(4001)

        client.post("/pipeline/kill")

        assert not kill_mark(test_config.paths.data_dir, uid).exists()

    def test_the_kill_leaves_the_pause_as_it_stands(
        self, v1_client: Callable[..., TestClient], signals: _Signals, test_config: Config
    ) -> None:
        """A kill under a pause keeps the pause: the queued tunnels are not admitted the moment it lands."""
        client = v1_client(rights=_CONTROL)
        client.post("/pipeline/pause")

        client.post("/pipeline/kill")

        assert (test_config.paths.data_dir / "pipeline.pause").exists()


class TestTheLeversAnnounce:
    """A lever moved is said on the bus, so another screen's pipeline status moves with it."""

    def test_each_lever_announces_the_state_it_leaves(
        self, v1_client: Callable[..., TestClient], signals: _Signals
    ) -> None:
        """Pause, resume and kill each publish ``PipelineStateChanged`` with the state they leave."""
        client = v1_client(rights=_CONTROL)
        services = _services(client)
        announced: list[PipelineStateChanged] = []
        services.event_bus.subscribe(PipelineStateChanged, announced.append)

        client.post("/pipeline/pause")
        client.post("/pipeline/resume")
        _admitted(services, RunKind.TUNNEL, 4001, 10**10)
        client.post("/pipeline/kill")

        assert [event.state for event in announced] == ["paused", "idle", "stopping"]

    def test_the_automatic_trigger_announces_when_it_moves_and_only_then(
        self, v1_client: Callable[..., TestClient], signals: _Signals
    ) -> None:
        """Off then on each publish the state the status is read again on; asking what stands does not."""
        client = v1_client(rights=_CONTROL)
        services = _services(client)
        announced: list[PipelineStateChanged] = []
        services.event_bus.subscribe(PipelineStateChanged, announced.append)

        client.post("/pipeline/watcher", json={"enabled": True})
        client.post("/pipeline/watcher", json={"enabled": False})
        client.post("/pipeline/watcher", json={"enabled": False})
        client.post("/pipeline/watcher", json={"enabled": True})

        assert [event.state for event in announced] == ["idle", "idle"]


class TestSetWatcher:
    """``POST /pipeline/watcher``: the automatic trigger off and on, read back by ``readPipeline``."""

    def test_off_then_on(self, v1_client: Callable[..., TestClient], test_config: Config) -> None:
        """Off: ``watcher.paused`` stands and the status reads it; on: it is gone."""
        client = v1_client(rights=_CONTROL | _VIEW)
        sentinel = test_config.paths.data_dir / "watcher.paused"

        off = client.post("/pipeline/watcher", json={"enabled": False})

        assert (off.status_code, off.json()) == (200, {"watcherEnabled": False})
        assert sentinel.exists()
        status = client.get("/pipeline/status").json()
        assert (status["watcherEnabled"], status["watcherDown"]) == (False, False)

        on = client.post("/pipeline/watcher", json={"enabled": True})

        assert on.json() == {"watcherEnabled": True}
        assert not sentinel.exists()

    def test_a_body_without_enabled_is_refused(self, v1_client: Callable[..., TestClient]) -> None:
        """``enabled`` is required: 400, nothing moved."""
        assert v1_client(rights=_CONTROL).post("/pipeline/watcher", json={}).status_code == 400


class TestTheLeversRights:
    """Every lever asks ``pipeline.control`` and is refused on a read-only instance."""

    @pytest.mark.parametrize(("path", "body"), _LEVERS)
    def test_without_pipeline_control_it_is_forbidden(
        self, v1_client: Callable[..., TestClient], path: str, body: dict[str, bool] | None
    ) -> None:
        """``system.view`` alone: 403 ``right.missing`` naming ``pipeline.control``."""
        response = v1_client(rights=_VIEW).post(path, json=body)

        assert response.status_code == 403
        assert response.json()["params"] == {"rights": ["pipeline.control"]}

    @pytest.mark.parametrize(("path", "body"), _LEVERS)
    def test_the_read_only_instance_refuses_it(
        self, v1_client: Callable[..., TestClient], test_config: Config, path: str, body: dict[str, bool] | None
    ) -> None:
        """Under the read-only ceiling, the Admin's too: 403 ``instance.forbidden_write``, no sentinel written."""
        ceiling = InstanceCeiling(forbidden=WRITE_RIGHTS, read_only=True)

        response = v1_client(role="admin", ceiling=ceiling).post(path, json=body)

        assert response.status_code == 403
        assert response.json()["code"] == "instance.forbidden_write"
        assert not (test_config.paths.data_dir / "pipeline.pause").exists()
        assert not (test_config.paths.data_dir / "watcher.paused").exists()

    @pytest.mark.parametrize(("path", "body"), [*_LEVERS, ("/pipeline/status", None)])
    def test_without_a_session_is_auth_required(
        self, v1_client: Callable[..., TestClient], path: str, body: dict[str, bool] | None
    ) -> None:
        """No session: 401."""
        client = v1_client(role=None)
        response = client.get(path) if path.endswith("status") else client.post(path, json=body)

        assert response.status_code == 401
