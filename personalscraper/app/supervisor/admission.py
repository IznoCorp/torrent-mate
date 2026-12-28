"""What the supervisor's admission reads of the pipeline and tunnel lanes, written once.

The supervisor starts a tunnel by :class:`WritingLanes`; the run service answers by it whether the one just asked
starts at the supervisor's next look (:meth:`~personalscraper.app.supervisor.service.RunService.tunnel_held_back`).
Every method is a pure read of the store, the locks and the configuration: nothing is taken nor written here.
"""

from __future__ import annotations

import socket
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

from personalscraper.app.supervisor import hold
from personalscraper.app.supervisor.model import Lane, RunRequest, WaitReason
from personalscraper.lock import (
    any_scrape_resolve_active,
    scrape_locks_dir_for,
    tunnel_locks_dir_for,
    tunnel_waits_on_held,
)
from personalscraper.run_reaper import pid_alive as process_runs

if TYPE_CHECKING:
    from personalscraper.app.store.store import AppStore
    from personalscraper.app.supervisor.ids import RunUid
    from personalscraper.conf.models.pipeline import TunnelsConfig


class WritingLanes:
    """The admission rule of the two lanes whose requests write the staging and the library."""

    def __init__(
        self,
        *,
        store: AppStore,
        data_dir: Path,
        tunnels: TunnelsConfig,
        clock: Callable[[], float],
        pid_alive: Callable[[int], bool] = process_runs,
        host: str | None = None,
    ) -> None:
        """Hold what the rule reads; nothing is read until the first call.

        Args:
            store: The environment's ``app.db``.
            data_dir: The pipeline data directory.
            tunnels: Whether the tunnels run, and how many at once.
            clock: The epoch clock.
            pid_alive: Whether a process id names a live process of this machine.
            host: This machine; ``socket.gethostname()`` when ``None``.
        """
        self._store = store
        self._data_dir = data_dir
        self._tunnels = tunnels
        self._clock = clock
        self._pid_alive = pid_alive
        self._host = host if host is not None else socket.gethostname()

    @property
    def tunnels_admitted(self) -> bool:
        """Whether the tunnel lane admits anything: ``pipeline.tunnels.enabled``, off by default.

        Returns:
            Whether it does.
        """
        return self._tunnels.enabled

    @property
    def tunnel_room(self) -> int:
        """How many tunnels run at once.

        Returns:
            ``pipeline.tunnels.max_parallel``.
        """
        return self._tunnels.max_parallel

    def blocker(self, lane: Lane) -> WaitReason | None:
        """Why the head of *lane* may not start now, if anything stops it.

        Args:
            lane: The pipeline or the tunnel lane.

        Returns:
            ``behind_run`` when the other of the two lanes holds a request that excludes this one (a running
            tunnel for the pipeline lane; a pipeline-lane request queued or running for the tunnel lane,
            O-13 A); ``paused`` when ``pipeline.pause`` is present; ``items_held`` when a writer runs
            (``hold.writer``), a scrape-resolve lock is held, or, for the pipeline lane, a tunnel lock or a
            library folder is held (the worker would find it and exit); ``None`` otherwise.
        """
        if self._excluded(lane):
            return WaitReason.BEHIND_RUN
        if hold.pipeline_paused(self._data_dir):
            return WaitReason.PAUSED
        writing = hold.excludes(
            hold.writer(self._store, self._clock(), pid_alive=self._pid_alive, this_host=self._host)
        )
        if writing or any_scrape_resolve_active(scrape_locks_dir_for(self._data_dir)):
            return WaitReason.ITEMS_HELD
        if lane is Lane.PIPELINE and hold.held_item(self._data_dir) is not None:
            # What the worker checks once started: a tunnel's lock, a deletion's folders. The request waits
            # in the open instead of starting to lose. A tunnel does not wait for a folder here: its dispatch
            # waits for it itself, and holds one as it files.
            return WaitReason.ITEMS_HELD
        return None

    def _excluded(self, lane: Lane) -> bool:
        """Whether the other of the pipeline and tunnel lanes keeps *lane* from starting its head.

        Args:
            lane: The pipeline or the tunnel lane.

        Returns:
            For the pipeline lane, whether a tunnel or an act asked by hand runs; for the tunnel lane, whether a
            pipeline-lane request runs or waits, so it runs once the running tunnels end (O-13 A).
        """
        runs = self._store.runs
        if lane is Lane.PIPELINE:
            return bool(runs.running(Lane.TUNNEL)) or bool(runs.running(Lane.ACTS))
        return bool(runs.running(Lane.PIPELINE)) or runs.first_queued(Lane.PIPELINE) is not None

    def tunnels_on_held(self) -> frozenset[str]:
        """The queued tunnel requests whose tunnel was refused at a media folder still held.

        Starting one would spawn a worker that opens the engine only to find the folder held again,
        at every admission tick for as long as the holder works (P7 review, finding 2): it waits
        ``behind_run`` (the run that holds its folder) instead, and starts once the folder is released.

        Returns:
            Their uids.
        """
        locks = tunnel_locks_dir_for(self._data_dir)
        return frozenset(
            request.uid
            for request in self._store.runs.queued(Lane.TUNNEL)
            if tunnel_waits_on_held(request.tunnel_job.tunnel_id, locks)
        )

    def tunnel_turns(self, held: frozenset[str]) -> list[RunRequest]:
        """The queued tunnel requests, in the order the lane starts them while the running ones run.

        Args:
            held: Those waiting on a held folder, passed over (:meth:`tunnels_on_held`).

        Returns:
            Oldest first, one per tunnel and none of a tunnel already running: a rescrape queued behind its
            tunnel's run waits for it, its worker would only find the tunnel's lock held.
        """
        runs = self._store.runs
        climbing = {request.tunnel_job.tunnel_id for request in runs.running(Lane.TUNNEL)}
        turns: list[RunRequest] = []
        for request in runs.queued(Lane.TUNNEL):
            if request.uid in held or request.tunnel_job.tunnel_id in climbing:
                continue
            climbing.add(request.tunnel_job.tunnel_id)
            turns.append(request)
        return turns

    def starts_next(self, uid: RunUid) -> bool:
        """Whether the supervisor starts a queued tunnel request at its next look, as things stand.

        Args:
            uid: The request.

        Returns:
            Whether the lane admits, nothing blocks it, and its turn comes within the room left.
        """
        if not self.tunnels_admitted or self.blocker(Lane.TUNNEL) is not None:
            return False
        room = max(0, self.tunnel_room - len(self._store.runs.running(Lane.TUNNEL)))
        return any(request.uid == uid for request in self.tunnel_turns(self.tunnels_on_held())[:room])
