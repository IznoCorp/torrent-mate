"""``PipelineLevers``: the pipeline's state and its global levers over its lanes (K4b DESIGN § 2.13, O-6 A).

With tunnels the pipeline is N workers, not one run, and the levers act on all of them:

- the **state** reads the queue over the pipeline, acquisition and tunnel lanes: ``paused`` while
  ``pipeline.pause`` stands, whatever runs or waits (so a pause asked of an idle pipeline can be seen,
  and lifted); else ``running`` while a request of one of them runs, ``queued`` while one only waits,
  else ``idle``. The jobs lane is not read: a scheduled job (K8) is no pipeline run, and neither the
  pause nor the kill reaches it;
- the **pause** is the supervisor's sentinel, ``pipeline.pause``: admission stops (the supervisor's
  blocker), and each running tunnel stops at its next rung boundary (the rung runner reads it there);
  the **resume** lifts it;
- the **kill** sends SIGTERM, once, to the worker of every running request of the pipeline and tunnel
  lanes whose heartbeat is fresh (a silent worker's pid may name another process by now: the
  supervisor settles it); the acquisition lane runs beside the pipeline and is not killed. A tunnel's
  request gets its kill mark first (:func:`mark_killed`), which tells its worker the SIGTERM is the
  lever's, not the machine's: it blocks its tunnel ``step_error`` on the rung it was on, resumable by
  ``requeueJourney``; a request still queued has no worker and stays queued. The pause is left as it
  stands, so a kill under a pause admits nothing behind it;
- the **automatic trigger** is ``watch.enabled`` and the ``watcher.paused`` sentinel, as the supervisor's
  watcher half reads them: off by either, no arrival and no completion run is asked on its own; the
  sentinel is the lever, the configuration is not (``watcherConfigured`` tells it apart); ``watcherDown``
  tells a trigger ON whose supervisor holds no live lease (a technical fault) from a person turning it off.

The pause, the resume and the kill each publish ``PipelineStateChanged`` with the state they leave,
so another screen's pipeline status moves with them.

The last run is the newest settled pipeline run of ``app.db`` (:meth:`RunHistoryReader.last_pipeline_run`).
"""

from __future__ import annotations

import os
import signal
import time
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Literal

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.authorise import requires
from personalscraper.app.history.run_reader import PipelineRunRecord, RunHistoryReader
from personalscraper.app.library.listing import library_unavailable
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.launcher import mark_killed
from personalscraper.app.supervisor.model import Lane, RunKind, RunRequest
from personalscraper.app.tunnels.events import PipelineState as AnnouncedState
from personalscraper.app.tunnels.events import PipelineStateChanged
from personalscraper.app.tunnels.model import Rung
from personalscraper.core.event_bus import EventBus
from personalscraper.core.run_history_port import RunHistoryUnavailable
from personalscraper.logger import get_logger

__all__ = ["PipelineLevers", "PipelineState", "PipelineView", "send_signal"]

log = get_logger("app.tunnels.levers")

#: The contract's ``PipelineState``.
PipelineState = Literal["idle", "running", "queued", "paused", "stopping"]

#: The lanes the state reads: every one but the jobs lane, whose jobs are no pipeline run.
_STATE_LANES: Final = (Lane.PIPELINE, Lane.ACQUISITION, Lane.TUNNEL)

#: The lanes the kill reaches: the batch runs and rescrapes, and the tunnels.
_KILLED_LANES: Final = (Lane.PIPELINE, Lane.TUNNEL)

#: The nine engine steps the pipeline reads, in their order: the rungs but Plex, which is no engine step.
_STEPS: Final = tuple(rung.value for rung in Rung if rung is not Rung.PLEX)

#: The supervisor's pause sentinel, under ``paths.data_dir``.
PAUSE_SENTINEL: Final = "pipeline.pause"

#: The automatic trigger's off sentinel, under ``paths.data_dir``.
WATCHER_PAUSED_SENTINEL: Final = "watcher.paused"


def send_signal(pid: int, sig: int) -> None:
    """Send *sig* to *pid* (``os.kill``); the one place a lever signals a process.

    Args:
        pid: The worker's process id.
        sig: The signal.
    """
    os.kill(pid, sig)


@dataclass(frozen=True)
class PipelineView:
    """What ``readPipeline`` answers, as facts.

    Attributes:
        steps: The nine engine steps' codes, in their order; the interface words them (D-L08-5).
        state: What the pipeline does right now.
        watcher_enabled: Whether the automatic trigger is on.
        watcher_configured: Whether the configuration lets it run (``watch.enabled``); off, no lever turns it on.
        watcher_down: Whether it is on while no supervisor holds a live lease.
        last: The newest settled pipeline run, or ``None`` before any.
    """

    steps: tuple[str, ...]
    state: PipelineState
    watcher_enabled: bool
    watcher_configured: bool
    watcher_down: bool
    last: PipelineRunRecord | None


class PipelineLevers:
    """Reads the pipeline's state and moves its global levers."""

    def __init__(
        self,
        *,
        store: AppStore,
        data_dir: Path,
        open_index: Callable[[], AbstractContextManager[RunHistoryReader]],
        index_path: Path | None,
        bus: EventBus,
        watch_enabled: bool,
        clock: Callable[[], float] = time.time,
    ) -> None:
        """Build the levers; nothing is opened until the first call.

        Args:
            store: The environment's ``app.db`` (the queue and the lease).
            data_dir: The pipeline data directory, where the sentinels live.
            open_index: Opens a reader over the run history of ``app.db``.
            index_path: ``app.db``'s path; absent, no run has ever been recorded.
            bus: The process's bus, where a lever's new state is published.
            watch_enabled: ``watch.enabled``: off, the supervisor opens no arrival, whatever the sentinel says.
            clock: The epoch clock.
        """
        self._store = store
        self._data_dir = data_dir
        self._open_index = open_index
        self._index_path = index_path
        self._bus = bus
        self._watch_enabled = watch_enabled
        self._clock = clock

    @requires("readPipeline")
    def read(self, actor: Actor) -> PipelineView:
        """Read the pipeline: its state, its automatic trigger, and its last run.

        Args:
            actor: Who reads; needs ``system.view``.

        Returns:
            The view.

        Raises:
            AppUnavailable: ``library.unavailable`` when ``app.db`` exists but cannot be read.
        """
        with self._store.snapshot():
            lease = self._store.lease.read()
        watcher_enabled = self._trigger_on()
        lease_live = lease is not None and lease.supervised(self._clock())
        return PipelineView(
            steps=_STEPS,
            state=self._state(),
            watcher_enabled=watcher_enabled,
            watcher_configured=self._watch_enabled,
            watcher_down=watcher_enabled and not lease_live,
            last=self._last_run(),
        )

    @requires("pausePipeline")
    def pause(self, actor: Actor) -> PipelineState:
        """Pause: no request admitted, each running tunnel stopped at its next rung boundary.

        Args:
            actor: Who asks; needs ``pipeline.control``.

        Returns:
            The state it leaves the pipeline in.
        """
        self._data_dir.mkdir(parents=True, exist_ok=True)
        (self._data_dir / PAUSE_SENTINEL).touch()
        log.info("app.levers.paused", account_id=actor.account_id)
        return self._announce(self._state())

    @requires("resumePipeline")
    def resume(self, actor: Actor) -> PipelineState:
        """Resume: requests admitted again, the paused tunnels climbing on from their boundary.

        Args:
            actor: Who asks; needs ``pipeline.control``.

        Returns:
            The state it leaves the pipeline in.
        """
        (self._data_dir / PAUSE_SENTINEL).unlink(missing_ok=True)
        log.info("app.levers.resumed", account_id=actor.account_id)
        return self._announce(self._state())

    @requires("killPipeline")
    def kill(self, actor: Actor) -> PipelineState:
        """Stop every running tunnel and pipeline-lane worker: one SIGTERM each.

        Args:
            actor: Who asks; needs ``pipeline.control``.

        Returns:
            ``stopping`` when a worker was signalled (its request settles once it has exited), else
            the state the pipeline stands in.
        """
        now = self._clock()
        signalled = 0
        for request in self._running():
            pid = request.worker_pid
            if pid is None or request.stale(now):
                # No worker recorded, or one gone silent whose pid may be another process's now.
                continue
            # Written before the signal: the worker reads it in its handler, and at each rung boundary.
            mark = mark_killed(self._data_dir, request.uid, by=actor.name) if request.kind is RunKind.TUNNEL else None
            try:
                send_signal(pid, signal.SIGTERM)
            except ProcessLookupError:
                log.info("app.levers.worker_gone", uid=request.uid, worker_pid=pid)
                self._take_back(mark)
                continue
            except PermissionError:
                log.warning("app.levers.kill_denied", uid=request.uid, worker_pid=pid)
                self._take_back(mark)
                continue
            signalled += 1
            log.info("app.levers.worker_signalled", uid=request.uid, kind=request.kind, worker_pid=pid)
        log.info("app.levers.killed", account_id=actor.account_id, signalled=signalled)
        return self._announce("stopping" if signalled else self._state())

    @requires("setWatcher")
    def set_watcher(self, actor: Actor, *, enabled: bool) -> bool:
        """Turn the automatic trigger on or off.

        Args:
            actor: Who asks; needs ``pipeline.control``.
            enabled: Whether it is on.

        Returns:
            Whether it is now on.
        """
        sentinel = self._data_dir / WATCHER_PAUSED_SENTINEL
        was_enabled = self._trigger_on()
        if enabled:
            sentinel.unlink(missing_ok=True)
        else:
            self._data_dir.mkdir(parents=True, exist_ok=True)
            sentinel.touch()
        log.info("app.levers.watcher_set", account_id=actor.account_id, enabled=enabled)
        now_enabled = self._trigger_on()
        if now_enabled != was_enabled:
            self._announce(self._state())
        return now_enabled

    def _trigger_on(self) -> bool:
        """Whether the automatic trigger runs: the configuration lets it AND nobody paused it.

        Returns:
            ``False`` under ``watch.enabled`` false whatever the sentinel says, as the supervisor's watcher
            half reads it; else whether ``watcher.paused`` is absent.
        """
        return self._watch_enabled and not (self._data_dir / WATCHER_PAUSED_SENTINEL).exists()

    def _announce(self, state: PipelineState) -> PipelineState:
        """Publish the state a lever leaves the pipeline in.

        Args:
            state: That state.

        Returns:
            It.
        """
        self._bus.emit(PipelineStateChanged(state=AnnouncedState(state)))
        return state

    @staticmethod
    def _take_back(mark: Path | None) -> None:
        """Remove a kill mark no worker took the signal of.

        Args:
            mark: The mark written, ``None`` for a request that gets none.
        """
        if mark is not None:
            mark.unlink(missing_ok=True)

    def _running(self) -> list[RunRequest]:
        """The running requests of the lanes the kill reaches.

        Returns:
            Them, the pipeline lane's first.
        """
        with self._store.snapshot():
            return [request for lane in _KILLED_LANES for request in self._store.runs.running(lane)]

    def _state(self) -> PipelineState:
        """What the pipeline does now, over its lanes (the jobs lane apart).

        Returns:
            ``paused`` while the pause stands; else ``running``, ``queued`` or ``idle``.
        """
        if (self._data_dir / PAUSE_SENTINEL).exists():
            return "paused"
        with self._store.snapshot():
            running = any(self._store.runs.running(lane) for lane in _STATE_LANES)
            queued = any(self._store.runs.queued(lane) for lane in _STATE_LANES)
        if running:
            return "running"
        return "queued" if queued else "idle"

    def _last_run(self) -> PipelineRunRecord | None:
        """The newest settled pipeline run.

        Returns:
            It; ``None`` before any, or with no ``app.db`` at all.

        Raises:
            AppUnavailable: ``library.unavailable`` when ``app.db`` exists but cannot be read.
        """
        if self._index_path is None or not self._index_path.exists():
            return None
        try:
            with self._open_index() as reader:
                return reader.last_pipeline_run()
        except RunHistoryUnavailable as exc:
            raise library_unavailable(exc) from exc
