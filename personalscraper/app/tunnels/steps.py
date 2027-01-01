"""The rung runner: one tunnel climbs the engine's one-medium kernels, in order (K4b DESIGN § 2.2, § 2.7).

:func:`run_tunnel` takes the tunnel's own lock (the scrape-resolve family, which a writer
backs off from), reads the tunnel back, and runs the kernel of each rung from the one it was left
on: the rung persisted on entry (``advance``) and on exit (``pass_rung``), the medium's path carried
from each kernel to the next. Every rung after the sort also runs under the per-item lock of the
medium's folder, so two tunnels on one folder (two episodes of one show) never work on it at once;
the sort itself takes the lock of the folder it is about to file into BEFORE it moves anything, when
its kernel can say where (:class:`PlacedKernel`), and then moves only into that folder: a real move
the strategy would send elsewhere (its fuzzy match found another show's folder since) is refused
(:class:`PlacementChanged`) and the execution stops ``locked``, nothing moved. A tunnel refused at a
folder's lock records the folder (:func:`~personalscraper.lock.record_tunnel_wait`), so the
supervisor does not start it again while that folder is held.
Once the dispatch's filing is complete (:mod:`personalscraper.dispatch.filing_signal`), the folder
filed into is saved on the tunnel at once, before the long work that follows. From then on the
dispatch is never run again: an execution that finds it unfinished there (its worker stopped by the
machine, or a block since lifted) leaves it done and climbs on, the staging no longer being read. A
filed medium climbs no rung of the staging: a tunnel opened on its library folder to correct it (ruling
O-11 A) runs its scrape there, in place, then its Plex check, and passes every rung between by.
A block ENDS the execution (§ 20-2): the reason is persisted and the runner returns, the worker
exits 0 and its request settles ``success``; a resume is a new request of the same tunnel. A kernel
that raises :class:`~personalscraper.app.tunnels.blocks.RungBlocked` blocks its tunnel on that
external cause, ``resumes`` auto, its details kept (P9: the lift watch resumes it); any other
exception is ``step_error``, its rung the failed step, lifted by hand. A dispatch a later choice
outranks raises :class:`RungSuperseded`: the tunnel closes ``superseded``, its winner named (DESIGN
§ 2.8), and nothing touches the client. A release found gone raises
:class:`~personalscraper.app.tunnels.blocks.RungVanished`: the tunnel closes on its reason,
``torrent_removed`` or ``files_absent`` (DESIGN § 2.6, BK3); gone with its medium owned by the
library, :class:`~personalscraper.app.tunnels.blocks.RungOwned`: the tunnel ends ``done``. A kernel
that waits for what is not here yet raises :class:`RungWaiting` (the Plex rung, DESIGN § 2.11): the
execution ends with the tunnel queued inside its stay, which the lift watch asks to run again; going
back into it announces nothing.
The pause (``pausePipeline``, the ``pipeline.pause`` sentinel) is read at each rung boundary, before a
rung is entered: standing, the execution stops ``paused``, the rungs it passed persisted and the next
one not entered, never mid-rung; the next execution starts at that rung (K4b P21, DESIGN § 2.13). A kill
asked (``killPipeline``'s mark, read there too) stops it ``killed``, for its worker to block it. The dispatch reads
that mark once more, when the disk and the folder it waited for are its own and before it copies anything.

The kernels are a port (:data:`RungKernels`): the engine's live in
:mod:`personalscraper.app.tunnels.kernels` and :mod:`personalscraper.app.tunnels.plex`,
a test hands fakes. A rung with no kernel is passed by (the Plex rung, without a Plex token). Times
on the tunnel are epoch seconds, read from the context's clock.

Each move is announced on the context's bus once it is saved (E4): ``TunnelAdmitted`` when a queued
tunnel enters its first rung, ``TunnelProgressed`` at each rung entered, ``TunnelBlocked``,
``TunnelResumed`` when a rescrape lifts a block, ``TunnelClosed`` when a later choice supersedes it or
its release vanished, ``TunnelDone``.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from functools import partial
from pathlib import Path
from typing import Final, Protocol, runtime_checkable

from personalscraper.app.supervisor.model import TunnelAction
from personalscraper.app.tunnels.blocks import (
    DETAIL_ERROR_CODE,
    DETAIL_ERROR_PARAMS,
    DETAIL_STEP_REASON,
    RungBlocked,
    RungOwned,
    RungRefused,
    RungVanished,
    RungWithout,
    step_reason_json,
)
from personalscraper.app.tunnels.disk_waits import staging_wait
from personalscraper.app.tunnels.events import (
    TunnelAdmitted,
    TunnelBlocked,
    TunnelClosed,
    TunnelDone,
    TunnelProgressed,
    TunnelResumed,
    identity_of,
)
from personalscraper.app.tunnels.model import (
    ENDED_STATES,
    MOVING_STATES,
    BlockDetails,
    BlockReason,
    ClosureReason,
    FiledRelease,
    FilingUnit,
    Rung,
    RungState,
    Tunnel,
    TunnelId,
    TunnelState,
)
from personalscraper.app.tunnels.renames import JourneysOnFolder, follow_rename
from personalscraper.app.tunnels.staged_contents import still_holds
from personalscraper.core.event_bus import EventBus
from personalscraper.core.media_types import VIDEO_EXTENSIONS
from personalscraper.dispatch.filing_signal import (
    FilingStopped,
    listening_for_complete_filing,
    stoppable_before_the_copy,
)
from personalscraper.episode_names import covered_episodes
from personalscraper.lock import (
    FolderBusy,
    acquire_tunnel_lock,
    clear_tunnel_wait,
    record_tunnel_wait,
    release_tunnel_lock,
    tunnel_lock_file,
    tunnel_locks_dir_for,
)
from personalscraper.logger import get_logger
from personalscraper.reports.reasons import StepReason

__all__ = [
    "PlacedKernel",
    "PlacementChanged",
    "RungKernel",
    "block_failed_execution",
    "RungKernels",
    "RungSuperseded",
    "RungWaiting",
    "TunnelRunContext",
    "TunnelRunOutcome",
    "TunnelStore",
    "run_tunnel",
    "tunnel_lock_key",
]

log = get_logger("app.tunnels.steps")

#: The rungs in the order a tunnel climbs them.
_LADDER: Final = tuple(Rung)

#: The sort's place on the ladder: past it, the medium is in its category's folder, which tunnels share.
_AFTER_SORT: Final = _LADDER.index(Rung.SORT)


#: The rungs a tunnel whose medium is filed still climbs: a scrape in place (a filed medium's
#: correction, ruling O-11 A) and the Plex check; the staging's rungs are behind its medium.
_FILED_RUNGS: Final = frozenset({Rung.SCRAPE, Rung.PLEX})

#: The rungs a climb sent back by a correction runs again.
_FROM_SCRAPE: Final = _LADDER[_LADDER.index(Rung.SCRAPE) :]

#: The most characters of a kernel's error kept in the block's details.
_ERROR_CHARS: Final = 500


class RungKernel(Protocol):
    """One rung's engine kernel, run on the tunnel's one medium."""

    def __call__(self, tunnel: Tunnel, medium: Path | None) -> Path | None:
        """Run the rung on the medium.

        Args:
            tunnel: The tunnel, as persisted on entry to the rung.
            medium: Where the medium is now; ``None`` before the ingest put it in the staging.

        Returns:
            Where the medium is after the rung (a sort moves it, a scrape renames it); ``None``
            leaves it where it was.

        Raises:
            RungBlocked: The rung did not pass for an external cause; the tunnel is blocked on it.
            RungVanished: The release is gone; the tunnel is closed on its reason.
            RungOwned: The release is gone and the library owns its medium; the tunnel ends ``done``.
            RungWaiting: What the rung waits for is not here yet; the tunnel waits inside it.
            Exception: The rung did not pass otherwise; the tunnel is blocked ``step_error`` on it.
        """
        ...


class RungSuperseded(Exception):
    """The rung found its medium outranked: a release chosen later holds its place (DESIGN § 2.8, BK4).

    Attributes:
        winner: The release line in place.
    """

    def __init__(self, winner: str) -> None:
        """Name the release that keeps its place.

        Args:
            winner: The release line in place.
        """
        super().__init__(f"superseded by {winner}")
        self.winner = winner


class RungWaiting(Exception):
    """What the rung waits for is not here yet: the execution ends, the tunnel waits inside the rung."""


class SheetAwaited(RungWaiting):
    """The medium joins a staged folder whose sheet another journey is still to write.

    Attributes:
        folder: That folder.
    """

    def __init__(self, folder: Path) -> None:
        """Name the folder waited on.

        Args:
            folder: It.
        """
        super().__init__(f"the sheet of {folder} is still to be written")
        self.folder = folder


class PlacementChanged(FolderBusy):
    """A rung refused to move the medium: its real destination is not the folder it holds.

    Attributes:
        folder: The media folder the real move would have put the medium into.
    """

    def __init__(self, folder: Path) -> None:
        """Name the folder the real move chose.

        Args:
            folder: It.
        """
        super().__init__(f"the medium would go into {folder}, not the folder held")
        self.folder = folder


@runtime_checkable
class PlacedKernel(RungKernel, Protocol):
    """A rung's kernel that can say, moving nothing, which media folder it is about to put the medium in.

    The sort's: it files the medium into a ``<category>/<show>/`` folder other tunnels may hold, so
    the runner takes that folder's lock before the move rather than after it.
    """

    def placement(self, tunnel: Tunnel, medium: Path | None) -> Path | None:
        """Say where the rung will put the medium, without moving it.

        Args:
            tunnel: The tunnel, before it enters the rung.
            medium: Where the medium is now.

        Returns:
            The media folder the rung will put it in; ``None`` when it cannot say (the rung will
            not move the medium, or will refuse it).
        """
        ...

    def run_into(self, tunnel: Tunnel, medium: Path | None, folder: Path) -> Path | None:
        """Run the rung, moving the medium into *folder* only.

        Args:
            tunnel: The tunnel, inside the rung.
            medium: Where the medium is now.
            folder: The media folder whose lock the execution holds.

        Returns:
            What the kernel returns.

        Raises:
            PlacementChanged: The real move would file the medium elsewhere; nothing moved.
        """
        ...


#: The kernel of each rung a tunnel climbs; a rung missing here is passed by.
type RungKernels = Mapping[Rung, RungKernel]


class TunnelStore(Protocol):
    """Where the runner reads and writes the tunnel (``TunnelRepository``)."""

    def get(self, tunnel_id: TunnelId) -> Tunnel | None:
        """Read a tunnel.

        Args:
            tunnel_id: Its id.

        Returns:
            The tunnel, or ``None``.
        """
        ...

    def save(self, tunnel: Tunnel) -> None:
        """Write a tunnel as it now is.

        Args:
            tunnel: The tunnel.
        """
        ...


@runtime_checkable
class FiledRecords(Protocol):
    """Where what a tunnel's release has filed is read (``TunnelRepository``)."""

    def filed_by(self, tunnel_id: TunnelId) -> Sequence[FiledRelease]:
        """Read the records in place that carry a tunnel, whoever's dispatch placed them.

        Args:
            tunnel_id: The tunnel.

        Returns:
            Its records; empty when nothing of its release is in place.
        """
        ...

    def replaced_by(self, tunnel_id: TunnelId) -> Sequence[FiledRelease]:
        """Read the records a later filing replaced that carried a tunnel.

        Args:
            tunnel_id: The tunnel.

        Returns:
            Its replaced records; empty when no unit of its release was filed again.
        """
        ...

    def on_staging_path(self, staging_path: str) -> list[Tunnel]:
        """Read every tunnel opened on a staged folder.

        Args:
            staging_path: The folder.

        Returns:
            The tunnels, newest first.
        """
        ...

    def filed(self, unit: FilingUnit) -> FiledRelease | None:
        """Read the release in place for a unit.

        Args:
            unit: The film or episode.

        Returns:
            Its record, or ``None`` when no tunnel filed it.
        """
        ...


class TunnelRunOutcome(StrEnum):
    """How one execution of a tunnel ended."""

    #: Every rung passed: the tunnel is done.
    DONE = "done"
    #: A rung did not pass: the tunnel is blocked, its reason persisted.
    BLOCKED = "blocked"
    #: A rung waits for what is not here yet: the tunnel is queued inside it, to be asked again.
    WAITING = "waiting"
    #: A lock it needs is held (the same tunnel runs elsewhere, another tunnel works on its medium's
    #: folder, or a writer runs): it stopped before the next rung, nothing of it lost.
    LOCKED = "locked"
    #: A rung found the medium outranked by a later choice, or its release gone: the tunnel is closed.
    CLOSED = "closed"
    #: Nothing to run: no such tunnel, or one blocked, closed or done.
    IDLE = "idle"
    #: A rescrape of a tunnel that ended or filed its medium before it ran (by the run it was queued
    #: behind): nothing ran, and its request must not settle as if it had.
    NOT_RUN = "not_run"
    #: ``pipeline.pause`` stood at a rung boundary: it stopped before the next rung, nothing of it lost,
    #: and it climbs on from that rung once the pause is lifted.
    PAUSED = "paused"
    #: ``killPipeline``'s kill was asked at a rung boundary (its signal taken by a handler a kernel installed
    #: for itself): it stopped before the next rung, for its worker to block it « killed ». A kill landing
    #: once the dispatch has filed the medium interrupts neither the dispatch nor what it runs after: the
    #: next boundary, the Plex check's, reads it. With no Plex kernel none follows and the tunnel ends
    #: ``done``. The one thing it still cuts short is the post-dispatch scan, whose own handler takes the
    #: signal.
    KILLED = "killed"


def _never() -> bool:
    """Nothing asked: the default of a run no lever can kill.

    Returns:
        ``False``.
    """
    return False


def _nothing_asked(_tunnel: Tunnel) -> float | None:
    """No decision is read: the default of a run whose caller holds none.

    Returns:
        ``None``.
    """
    return None


def _nothing_held() -> None:
    """No stop was held: the default of a run whose worker holds none."""


def _nothing_owed(folder: Path) -> None:
    """Nobody tells the library: the default of a run without a configuration.

    Args:
        folder: The filed folder.
    """


@dataclass(frozen=True)
class TunnelRunContext:
    """What :func:`run_tunnel` runs in.

    Attributes:
        tunnels: Where the tunnel is read and persisted.
        kernels: The kernel of each rung.
        data_dir: The pipeline data directory (the tunnel locks are under it).
        event_bus: Where the tunnel's moves are announced.
        clock: The epoch clock.
        killed: Whether ``killPipeline`` asked this execution's kill, read at each rung boundary.
        filing_settled: Called once the filed folder is saved, and after each rung passed: the worker
            then raises a machine's SIGTERM it held since the move (a ``BaseException``).
        asked_since: When a person settled or reopened the identity of a staged tunnel's medium since its last
            scrape, ``None`` when no one did: read before each rung past the scrape, and once more by the
            dispatch before its copy.
        owe_filed: Has the library told a filed folder again: asked for a tunnel stopped in what follows its
            filing, before that dispatch is left behind.
        writer_running: Whether a writer of the staging and the library is alive (the store's writer,
            :mod:`personalscraper.app.supervisor.hold`): a tunnel's lock is refused while one is. The
            worker passes the real read. Required and keyword-only: a context built without one would
            read « no writer ».
    """

    tunnels: TunnelStore
    kernels: RungKernels
    data_dir: Path
    event_bus: EventBus
    clock: Callable[[], float] = field(default=time.time)
    killed: Callable[[], bool] = field(default=_never)
    filing_settled: Callable[[], None] = field(default=_nothing_held)
    asked_since: Callable[[Tunnel], float | None] = field(default=_nothing_asked)
    owe_filed: Callable[[Path], None] = field(default=_nothing_owed)
    writer_running: Callable[[], bool] = field(kw_only=True)

    def now(self) -> int:
        """Read the clock in whole seconds, the tunnel's unit.

        Returns:
            The epoch second.
        """
        return int(self.clock())


def tunnel_lock_key(tunnel_id: TunnelId) -> Path:
    """The key a tunnel's own lock is registered under: one request of a tunnel runs at a time.

    The medium moves between rungs (the ingest brings it in, the sort files it under its category,
    the scrape renames it), so a key derived from its path would change under the running tunnel;
    its id never does. Two tunnels are kept off one medium folder by the medium's locks
    (:func:`_hold_medium`), taken beside this one.

    Args:
        tunnel_id: The tunnel.

    Returns:
        The key handed to :func:`~personalscraper.lock.acquire_tunnel_lock`.
    """
    return Path(tunnel_id)


def _announce_entry(tunnel: Tunnel, rung: Rung, admitted: bool, ctx: TunnelRunContext) -> None:
    """Announce a rung the tunnel was just saved on: its admission first when it left the queue.

    Args:
        tunnel: The tunnel, on the rung.
        rung: The rung entered.
        admitted: Whether it was queued before it entered the rung.
        ctx: The run's context.
    """
    if admitted:
        ctx.event_bus.emit(TunnelAdmitted(**identity_of(tunnel)))
    ctx.event_bus.emit(TunnelProgressed(**identity_of(tunnel), rung=rung))


def _announce_block(tunnel: Tunnel, ctx: TunnelRunContext) -> None:
    """Announce the block a tunnel was just saved under.

    Args:
        tunnel: The tunnel, blocked.
        ctx: The run's context.
    """
    # Just blocked: ``Tunnel.block`` set its reason and how it resumes.
    assert tunnel.block_reason is not None and tunnel.resumes is not None
    ctx.event_bus.emit(TunnelBlocked(**identity_of(tunnel), reason=tunnel.block_reason, resumes=tunnel.resumes))


def _start_rung(tunnel: Tunnel, action: TunnelAction) -> Rung:
    """The rung a tunnel's execution starts at.

    Args:
        tunnel: The tunnel, queued or running.
        action: What its request asks.

    Returns:
        The scrape for a rescrape of a tunnel past it or standing on it done (paused before the next
        rung), its medium not filed; else the rung it was left
        on — or the next one when it left that rung done before it stopped — or the first rung for a
        tunnel on none.
    """
    if tunnel.rung is None:
        return _LADDER[0]
    at = _LADDER.index(tunnel.rung)
    if action is TunnelAction.RESCRAPE and not tunnel.filed and at >= _LADDER.index(Rung.SCRAPE):
        return Rung.SCRAPE
    last = tunnel.rungs[-1] if tunnel.rungs else None
    left_done = last is not None and last.rung is tunnel.rung and last.state is RungState.DONE
    if left_done and at + 1 < len(_LADDER):
        return _LADDER[at + 1]
    return tunnel.rung


def _hold_medium(medium: Path, held: dict[Path, Path], ctx: TunnelRunContext) -> bool:
    """Hold the per-item lock of the medium's folder, unless this execution holds it already.

    Two tunnels can share one media folder: the sort files two episodes of one show into the same
    ``<category>/<show>/``, and the rungs after it clean, scrape, verify and dispatch that folder
    whole. Its lock is the P6 tunnel lock keyed by the folder's path (DESIGN § 2.3), held from the
    first rung after the sort to the end of the execution, every path the medium takes added.

    Args:
        medium: Where the medium is, under its category.
        held: The medium locks this execution holds, by path; the new one is added.
        ctx: The run's context.

    Returns:
        ``True`` when the lock is held; ``False`` when another tunnel holds it, or a writer runs.
    """
    # By its lock, never by its path: the rename that only respells a folder leaves it under the lock held.
    locks_dir = tunnel_locks_dir_for(ctx.data_dir)
    if tunnel_lock_file(medium, locks_dir) in held.values():
        return True
    lock = acquire_tunnel_lock(medium, ctx.writer_running, locks_dir)
    if lock is None:
        return False
    held[medium] = lock
    return True


def _refused(tunnel: Tunnel, rung: Rung, folder: Path, ctx: TunnelRunContext) -> TunnelRunOutcome:
    """Stop an execution refused at a media folder's lock, recording the folder it waits on.

    Args:
        tunnel: The tunnel.
        rung: The rung it was about to run.
        folder: The folder whose lock another tunnel holds.
        ctx: The run's context.

    Returns:
        ``locked``.
    """
    log.warning("tunnel.medium_lock_refused", tunnel_id=tunnel.id, rung=rung, medium=str(folder))
    _record_wait(tunnel, folder, ctx)
    return TunnelRunOutcome.LOCKED


def _record_wait(tunnel: Tunnel, folder: Path, ctx: TunnelRunContext) -> None:
    """Record the folder a tunnel waits on; a failure is logged.

    Args:
        tunnel: The tunnel.
        folder: The folder.
        ctx: The run's context.
    """
    try:
        record_tunnel_wait(tunnel.id, folder, tunnel_locks_dir_for(ctx.data_dir))
    except OSError:  # advisory: unrecorded, the tunnel is only tried again at the next admission, or watch cycle
        log.warning("tunnel.wait_unrecorded", tunnel_id=tunnel.id, medium=str(folder), exc_info=True)


def _at_boundary(
    tunnel: Tunnel, rung: Rung, kernel: RungKernel, medium: Path | None, ctx: TunnelRunContext, held: dict[Path, Path]
) -> tuple[TunnelRunOutcome | None, Path | None]:
    """Whether the climb stops before *rung*, and else where its kernel puts the medium.

    Before a rung is entered: a kill asked stops it ``killed``, even when a kernel's own SIGTERM
    handler took its signal; the pause (``pipeline.pause``) stops it ``paused``; a rung after the
    sort and before the Plex check needs its medium folder's lock — the Plex check reads the filed
    folder, no longer in the staging, and holds none — and a placed kernel the lock of the folder it
    files into, a folder held stopping it ``locked``.

    Args:
        tunnel: The tunnel, under its lock.
        rung: The rung about to be entered.
        kernel: Its kernel.
        medium: Where the medium is now.
        ctx: The run's context.
        held: The medium locks this execution holds; a lock taken here joins them.

    Returns:
        The outcome the climb stops with, or ``None`` to enter the rung; and the folder a placed
        kernel files into, ``None`` for any other.
    """
    if ctx.killed():
        log.info("tunnel.killed", tunnel_id=tunnel.id, rung=rung)
        return TunnelRunOutcome.KILLED, None
    if (ctx.data_dir / "pipeline.pause").exists():
        log.info("tunnel.paused", tunnel_id=tunnel.id, rung=rung)
        return TunnelRunOutcome.PAUSED, None
    staged = rung is not Rung.PLEX and _LADDER.index(rung) > _AFTER_SORT
    if medium is not None and staged and not _hold_medium(medium, held, ctx):
        return _refused(tunnel, rung, medium, ctx), None
    destination = kernel.placement(tunnel, medium) if isinstance(kernel, PlacedKernel) else None
    if destination is not None and not _hold_medium(destination, held, ctx):
        return _refused(tunnel, rung, destination, ctx), None
    return None, destination


def _run_kernel(kernel: RungKernel, tunnel: Tunnel, medium: Path | None, destination: Path | None) -> Path | None:
    """Run a rung's kernel: into the folder held when it placed the medium, as it chooses otherwise.

    Args:
        kernel: The rung's kernel.
        tunnel: The tunnel, inside the rung.
        medium: Where the medium is now.
        destination: The media folder whose lock the execution holds for a placed kernel, if any.

    Returns:
        What the kernel returns.
    """
    if destination is not None and isinstance(kernel, PlacedKernel):
        return kernel.run_into(tunnel, medium, destination)
    return kernel(tunnel, medium)


def _waits_in(tunnel: Tunnel, rung: Rung) -> bool:
    """Say whether the tunnel waits inside a rung, whose stay an execution goes back into.

    Args:
        tunnel: The tunnel.
        rung: The rung.

    Returns:
        Whether it does.
    """
    return tunnel.waiting and tunnel.rungs[-1].rung is rung


def _close_stay_left(tunnel: Tunnel, start: Rung, ctx: TunnelRunContext) -> None:
    """Close the stay an earlier execution left open, unfinished, unless this one goes back into it.

    One a worker stopped inside, or a wait this execution does not start on, ends unfinished, never
    done; the wait it starts on goes on in the same stay.

    Args:
        tunnel: The tunnel.
        start: The first rung this execution runs.
        ctx: The run's context.
    """
    if not _waits_in(tunnel, start):
        tunnel.leave_unfinished(ctx.now())


def _enter(tunnel: Tunnel, rung: Rung, ctx: TunnelRunContext) -> None:
    """Enter a rung, persisted and announced; going back into a wait announces nothing, it was already.

    Args:
        tunnel: The tunnel, under its lock.
        rung: The rung.
        ctx: The run's context.
    """
    admitted = tunnel.state is TunnelState.QUEUED
    back_to_wait = _waits_in(tunnel, rung)
    now = ctx.now()
    if not back_to_wait and any(stay.rung is rung and stay.entered_at == now for stay in tunnel.rungs):
        # A stay is told from another by its second (``tunnel_rung``'s key): one entered again waits for the next.
        time.sleep(1)
        now = ctx.now()
    tunnel.advance(rung, now)
    ctx.tunnels.save(tunnel)
    log.info("tunnel.rung_entered", tunnel_id=tunnel.id, rung=rung)
    if not back_to_wait:
        _announce_entry(tunnel, rung, admitted, ctx)


def _keep_filed_folder(tunnel: Tunnel, ctx: TunnelRunContext, folder: Path) -> None:
    """Save on the tunnel the folder its medium's filing is complete in, as soon as it is.

    A save that fails is logged, never raised, the medium being filed: each announcement saves (the
    save is a full write), so the next one tries again, and so does the rung's exit. Once saved, a stop
    the worker held since the move is let through.

    Args:
        tunnel: The tunnel, inside its dispatch.
        ctx: The run's context.
        folder: The folder filed into.

    Raises:
        BaseException: The stop the worker held, once the folder is saved.
    """
    try:
        tunnel.filing_complete(str(folder), ctx.now())
        ctx.tunnels.save(tunnel)
    except Exception:
        log.error("tunnel.filed_folder_unsaved", tunnel_id=tunnel.id, folder=str(folder), exc_info=True)
        return
    ctx.filing_settled()


def _pass_filed_dispatch(tunnel: Tunnel, ctx: TunnelRunContext) -> None:
    """Leave behind, done, the dispatch of a tunnel whose filing is complete, saved when it was unfinished.

    Args:
        tunnel: The tunnel, under its lock, queued or running.
        ctx: The run's context.
    """
    if tunnel.pass_filed_dispatch(ctx.now()):
        # What stopped it may have stopped what the library is told of its filing. Before the save, which passes it.
        ctx.owe_filed(Path(tunnel.filed_path or ""))
        ctx.tunnels.save(tunnel)
        _end_left_beside(tunnel, Rung.DISPATCH, ctx)
        log.info("tunnel.dispatch_already_filed", tunnel_id=tunnel.id, folder=tunnel.filed_path)


def _end(
    tunnel: Tunnel, rung: Rung | None, ended: RungSuperseded | RungVanished | RungOwned, ctx: TunnelRunContext
) -> TunnelRunOutcome:
    """End the tunnel on the rung it is on, saved then announced: outranked, its release gone, or owned.

    Args:
        tunnel: The tunnel, inside its rung.
        rung: The rung; ``None`` before the first.
        ended: What the kernel raised: the winner in place, the reason the release is gone, or its
            medium owned by the library (done, no closure).
        ctx: The run's context.

    Returns:
        ``closed``; ``done`` for a medium the library owns.
    """
    if isinstance(ended, RungOwned):
        log.info("tunnel.done_owned", tunnel_id=tunnel.id, rung=rung)
        return _done(tunnel, ctx)
    if isinstance(ended, RungSuperseded):
        reason, winner = ClosureReason.SUPERSEDED, ended.winner
        log.info("tunnel.superseded", tunnel_id=tunnel.id, rung=rung, winner=winner)
    else:
        reason, winner = ended.reason, None
        log.info("tunnel.vanished", tunnel_id=tunnel.id, rung=rung, reason=reason)
    tunnel.folder_mark = None
    tunnel.close(reason, winner, ctx.now())
    ctx.tunnels.save(tunnel)
    ctx.event_bus.emit(TunnelClosed(**identity_of(tunnel), reason=reason))
    return TunnelRunOutcome.CLOSED


def _leave_inside(
    tunnel: Tunnel, rung: Rung, early: RungWaiting | FilingStopped, ctx: TunnelRunContext
) -> TunnelRunOutcome:
    """Stop the execution inside a rung that did nothing yet: it waits, or a kill was asked before its copy.

    Args:
        tunnel: The tunnel, inside its rung.
        rung: The rung.
        early: What the kernel raised.
        ctx: The run's context.

    Returns:
        ``waiting``, the wait saved; ``killed`` for a filing stopped before its copy, which its worker blocks.
    """
    if isinstance(early, FilingStopped):
        log.info("tunnel.killed", tunnel_id=tunnel.id, rung=rung)
        return TunnelRunOutcome.KILLED
    if isinstance(early, SheetAwaited):
        _record_wait(tunnel, early.folder, ctx)
    tunnel.wait(ctx.now())
    ctx.tunnels.save(tunnel)
    log.info("tunnel.waiting", tunnel_id=tunnel.id, rung=rung, why=str(early))
    return TunnelRunOutcome.WAITING


def _done(tunnel: Tunnel, ctx: TunnelRunContext) -> TunnelRunOutcome:
    """End the tunnel, saved then announced.

    Args:
        tunnel: The tunnel: its last rung passed, or its medium found owned by the library.
        ctx: The run's context.

    Returns:
        ``done``.
    """
    tunnel.done(ctx.now())
    ctx.tunnels.save(tunnel)
    log.info("tunnel.done", tunnel_id=tunnel.id)
    ctx.event_bus.emit(TunnelDone(**identity_of(tunnel)))
    return TunnelRunOutcome.DONE


def _filed_by_sibling(tunnel: Tunnel, ctx: TunnelRunContext) -> bool:
    """Say whether another tunnel's dispatch filed this tunnel's medium: its folder left the staging with it.

    Two tunnels share a show folder when the sort files two releases of one show into it (DESIGN § 2.3):
    whichever reaches the dispatch files the whole folder, and records each episode with the tunnel
    whose release brought it (§ 2.8). The tunnel that did not file has nothing left to run on in the
    staging: its folder is gone, and the rungs after the sort would fail on it. It takes what was
    recorded for it (:func:`_end_filed_by_sibling`).

    Args:
        tunnel: The tunnel, queued or running.
        ctx: The run's context.

    Returns:
        Whether it is: it never filed itself, and a record in place carries it.
    """
    if tunnel.filed or not isinstance(ctx.tunnels, FiledRecords):
        return False
    # A record a third tunnel's filing replaced moved to the history: the release was filed all the same.
    if not (ctx.tunnels.filed_by(tunnel.id) or ctx.tunnels.replaced_by(tunnel.id)):
        return False
    log.info("tunnel.filed_by_sibling", tunnel_id=tunnel.id, rung=tunnel.rung)
    return True


def _take_the_filing(tunnel: Tunnel, ctx: TunnelRunContext) -> tuple[bool, str | None]:
    """Give a journey whose release another's dispatch filed its own medium and the folder it went into.

    The medium and the episodes are the ones recorded for its release, the folder the one the filing journey saved. Its
    own files are looked for there: an episode the folder does not hold, or a film's video, is not said filed.

    Args:
        tunnel: The tunnel, filed by another (:func:`_filed_by_sibling`).
        ctx: The run's context.

    Returns:
        Whether the filing's folder is known yet (``False`` only while the journey that files it still runs), and what
        of its own the folder does not hold, in words; ``None`` when nothing is found missing.
    """
    assert isinstance(ctx.tunnels, FiledRecords)  # what said it was filed
    filed = ctx.tunnels.filed_by(tunnel.id) or ctx.tunnels.replaced_by(tunnel.id)
    key = filed[0].unit.media_key
    on_folder = [] if tunnel.staging_path is None else ctx.tunnels.on_staging_path(tunnel.staging_path)
    others = [other for other in on_folder if other.id != tunnel.id and other.media_key == key]
    filing = next((other for other in others if other.filed_path not in (None, other.staging_path)), None)
    if filing is None and any(other.state is TunnelState.RUNNING and other.rung is Rung.DISPATCH for other in others):
        return False, None
    episodes = sorted(
        {
            (record.unit.season, record.unit.episode)
            for record in filed
            if record.unit.season is not None and record.unit.episode is not None
        }
    )
    tunnel.media_key = key
    if not tunnel.carried:
        from personalscraper.app.tunnels.kernels import _learn_sorted  # noqa: PLC0415 — the engine loads lazily

        _learn_sorted(tunnel, tuple(episodes))
    if filing is None or filing.filed_path is None:
        return True, None
    tunnel.filed_path = filing.filed_path
    folder = Path(filing.filed_path)
    if not folder.is_dir():
        return True, None  # a disk away, or the folder gone: the Plex check says which
    videos = [path.name for path in folder.rglob("*") if path.suffix.lstrip(".").lower() in VIDEO_EXTENSIONS]
    held = {episode for name in videos for episode in covered_episodes(name, marked_only=True)}
    missing = ", ".join(f"S{season:02d}E{episode:02d}" for season, episode in episodes if (season, episode) not in held)
    if not episodes and not videos:
        missing = "its video"
    return True, missing or None


def _end_filed_by_sibling(
    tunnel: Tunnel, ctx: TunnelRunContext, held: dict[Path, Path] | None = None
) -> TunnelRunOutcome:
    """End a journey another's filing took: on its own file in the library, or on that file not being there.

    Args:
        tunnel: The tunnel, under its lock unless nothing runs it.
        ctx: The run's context.
        held: The medium locks this execution holds, for one that climbs its Plex check; ``None`` for a journey
            nothing runs, which climbs nothing.

    Returns:
        ``done``, or what its Plex check ends on; ``closed`` for a file the folder does not hold; ``locked`` while
        the filing journey has not saved its folder.
    """
    known, missing = _take_the_filing(tunnel, ctx)
    if not known:
        assert tunnel.staging_path is not None  # the filing journey was found on it
        _record_wait(tunnel, Path(tunnel.staging_path), ctx)
        return TunnelRunOutcome.LOCKED
    if missing is not None:
        gone = RungVanished(ClosureReason.FILES_ABSENT, f"{tunnel.filed_path} does not hold {missing}")
        return _end(tunnel, tunnel.rung, gone, ctx)
    if held is None or tunnel.filed_path is None:
        return _done(tunnel, ctx)
    # Filed: of the ladder, only the check that Plex shows its own episodes is left to it.
    return _climb(tunnel, Rung.PLEX, ctx, held)


def _held_by_sibling_filing(tunnel: Tunnel, ctx: TunnelRunContext) -> str | None:
    """Name the release in place when a sibling's filing took this tunnel's folder and held every episode of it.

    The sibling whose dispatch filed the shared show folder judged each episode with the tunnel
    that owns it (DESIGN § 2.8): an episode held by a newer choice stayed the copy in place and
    no record carries its tunnel, so :func:`_filed_by_sibling` finds nothing, yet its folder is
    gone too. Such a tunnel is outranked: it closes ``superseded``, the release in place its winner.
    A release is judged by the episodes its name covers, a season pack, whose name covers none, by the
    ones its sort read from the names of its files (``carried``): a tunnel that carries none is not judged.

    Args:
        tunnel: The tunnel, queued or running, that never filed itself.
        ctx: The run's context.

    Returns:
        The release line in place for the lowest episode the tunnel's release carries, when a tunnel
        on its folder filed it and a later choice holds every such episode; ``None`` otherwise.
    """
    if tunnel.filed or tunnel.staging_path is None or tunnel.chosen_at is None:
        return None
    if not isinstance(ctx.tunnels, FiledRecords):
        return None
    on_folder = ctx.tunnels.on_staging_path(tunnel.staging_path)
    filing = next((other for other in on_folder if other.filed), None)
    covered = covered_episodes(tunnel.release_name or "") or tunnel.carried
    if filing is None or filing.media_key is None or not covered:
        return None
    if still_holds(tunnel, Path(tunnel.staging_path), on_folder):
        return None  # the filing left its file in the staging: nothing was judged, it is still to be answered
    holders = [ctx.tunnels.filed(FilingUnit(filing.media_key, season, episode)) for season, episode in sorted(covered)]
    if any(held is None or held.chosen_at <= tunnel.chosen_at for held in holders):
        return None
    assert holders[0] is not None  # every holder was checked above
    return holders[0].release_name


def _step_error_details(exc: Exception) -> BlockDetails:
    """What a ``step_error`` block names: the error's text, and for a message the engine composed its code.

    Args:
        exc: What the step raised.

    Returns:
        The block's details; the code and its facts travel with the text to the passage's run row, and the
        step's own reason with them.
    """
    details: BlockDetails = {"error": (str(exc) or type(exc).__name__)[:_ERROR_CHARS]}
    if isinstance(exc, RungRefused) and exc.code is not None:
        details.update({DETAIL_ERROR_CODE: exc.code.value, DETAIL_ERROR_PARAMS: json.dumps(exc.params)})
    if isinstance(exc, RungRefused) and exc.step_reason is not None:
        details[DETAIL_STEP_REASON] = step_reason_json(exc.step_reason)
    return details


def _take_along(rung: Rung, folder: Path | None, renamed: Path, ctx: TunnelRunContext) -> None:
    """Name a folder renamed after the sort on every tunnel that shares it.

    The episodes of one show share its folder. One left on the old name shared nothing any more: its
    episode was recorded under the release that filed the folder, and it ended ``files_absent``.

    Args:
        rung: The rung that renamed it, under the folder's lock; the ingest and the sort put a medium of their
            own somewhere, and take nobody along.
        folder: The folder before, if any.
        renamed: The folder after.
        ctx: The run's context.
    """
    if rung in (Rung.INGEST, Rung.SORT) or folder is None:
        return
    if isinstance(ctx.tunnels, JourneysOnFolder):
        follow_rename(folder, renamed, journeys=ctx.tunnels, provenance=None)


def _run_followed(
    tunnel: Tunnel, rung: Rung, run: Callable[[], Path | None], folder: Path | None, ctx: TunnelRunContext
) -> Path | None:
    """Run a rung's kernel, then name on every tunnel sharing its folder a rename it made, whatever it ended on.

    A kernel names the folder it renames on its own tunnel at once: refused or broken after, the others follow too.

    Args:
        tunnel: The tunnel.
        rung: The rung.
        run: The kernel, ready to run.
        folder: The folder before, if any.
        ctx: The run's context.

    Returns:
        What the kernel returned.
    """
    try:
        return run()
    finally:
        if tunnel.staging_path is not None:
            _take_along(rung, folder, Path(tunnel.staging_path), ctx)


def _end_left_beside(tunnel: Tunnel, rung: Rung, ctx: TunnelRunContext) -> None:
    """End the journeys a person left on the folder this tunnel just filed, each on what became of its release.

    Nothing runs them, and their files left with the filing: one whose release is in place ends done, filed;
    one a later choice outranks closes ``superseded``, the release in place its winner; one no record speaks of
    closes ``files_absent``, as an open tunnel over a vanished folder does. One whose files the filing left in the
    staging stays as the person left it.

    A failure is logged, never raised: the medium is filed.

    Args:
        tunnel: The tunnel, saved.
        rung: The rung it just passed; only its dispatch files.
        ctx: The run's context.
    """
    if rung is not Rung.DISPATCH or tunnel.staging_path is None or not isinstance(ctx.tunnels, FiledRecords):
        return
    try:
        if not tunnel.filed:
            return
        on_folder = ctx.tunnels.on_staging_path(tunnel.staging_path)
        for left in on_folder:
            if not left.holds_set_aside:
                continue
            filed = _filed_by_sibling(left, ctx)
            if not filed and still_holds(left, Path(tunnel.staging_path), on_folder):
                continue  # the filing left its files there: it stays with them
            left.take_up(ctx.now())
            left.resume(ctx.now())
            if filed:
                _end_filed_by_sibling(left, ctx)
                continue
            winner = _held_by_sibling_filing(left, ctx)
            gone = RungVanished(ClosureReason.FILES_ABSENT, f"filed with {tunnel.staging_path}, unrecorded")
            _end(left, left.rung, gone if winner is None else RungSuperseded(winner), ctx)
    except Exception:
        log.error("tunnel.left_beside_not_ended", tunnel_id=tunnel.id, exc_info=True)


def _settle_mark(tunnel: Tunnel) -> None:
    """Forget what would prove the tunnel's folder, once it is seen where the tunnel says it is.

    NOTHING ELSE CLEARS IT: a folder not found, or on a volume that is not mounted, is not known to be anywhere.

    Args:
        tunnel: The tunnel, its step over.
    """
    if tunnel.folder_mark is None or tunnel.staging_path is None:
        return
    if not (tunnel.carries_staged_folder or tunnel.corrects_filed) or Path(tunnel.staging_path).exists():
        tunnel.folder_mark = None


def _block(tunnel: Tunnel, reason: BlockReason, details: BlockDetails, ctx: TunnelRunContext) -> TunnelRunOutcome:
    """Block the tunnel on the rung its kernel did not pass, saved then announced.

    Args:
        tunnel: The tunnel, inside its rung.
        reason: Why.
        details: What the block names beside its reason.
        ctx: The run's context.

    Returns:
        ``blocked``.
    """
    _settle_mark(tunnel)
    tunnel.block(reason, details, ctx.now())
    ctx.tunnels.save(tunnel)
    _announce_block(tunnel, ctx)
    return TunnelRunOutcome.BLOCKED


def _found_elsewhere(tunnel: Tunnel, medium: Path | None) -> Path | None:
    """Where a kernel that says it moved nothing found the medium, when a step cut short had renamed it.

    Args:
        tunnel: The tunnel, inside its rung.
        medium: Where the climb had it, if anywhere.

    Returns:
        Its staged folder; ``None`` for a medium not in the staging, before it or once filed.
    """
    if medium is None or tunnel.staging_path is None or not tunnel.carries_staged_folder:
        return None
    return Path(tunnel.staging_path)


def _stopped(tunnel: Tunnel, rung: Rung, raised: Exception, ctx: TunnelRunContext) -> TunnelRunOutcome:
    """Stop the climb on what a rung's kernel raised.

    Args:
        tunnel: The tunnel, inside its rung.
        rung: The rung.
        raised: What its kernel raised.
        ctx: The run's context.

    Returns:
        The outcome the climb stops with.
    """
    match raised:
        case RungSuperseded() | RungVanished() | RungOwned():  # before RungBlocked's: each is a refusal too
            return _end(tunnel, rung, raised, ctx)
        case RungWaiting() | FilingStopped():
            return _leave_inside(tunnel, rung, raised, ctx)
        case PlacementChanged():
            # Nothing moved: the next execution places the medium again, under the folder it now names.
            return _refused(tunnel, rung, raised.folder, ctx)
        case RungBlocked():  # an external cause: the lift watch resumes it once it lifts
            log.info("tunnel.blocked", tunnel_id=tunnel.id, rung=rung, reason=raised.reason)
            return _block(tunnel, raised.reason, raised.details, ctx)
        case _:  # a step's failure blocks its tunnel, never the worker
            gone = staging_wait(tunnel, rung, raised)
            if gone is not None:
                return _stopped(tunnel, rung, gone, ctx)
            log.warning("tunnel.step_error", tunnel_id=tunnel.id, rung=rung, exc_info=raised)
            return _block(tunnel, BlockReason.STEP_ERROR, _step_error_details(raised), ctx)


class _Correction:
    """What a person asked of the medium's identity while its tunnel climbs, each ask taken once."""

    def __init__(self, tunnel: Tunnel, ctx: TunnelRunContext) -> None:
        """Nothing taken yet.

        Args:
            tunnel: The tunnel, under its lock.
            ctx: The run's context.
        """
        self._tunnel = tunnel
        self._ctx = ctx
        self._taken: set[float] = set()

    def asked(self) -> bool:
        """Whether an ask waits that this climb has not gone back to the scrape for.

        Returns:
            Whether one does.
        """
        at = self._ctx.asked_since(self._tunnel)
        return at is not None and at not in self._taken

    def taken(self) -> bool:
        """Take the ask that waits, if any: the climb goes back to the scrape for it.

        Returns:
            Whether there was one.
        """
        at = self._ctx.asked_since(self._tunnel)
        if at is None or at in self._taken:
            return False
        self._taken.add(at)
        log.info("tunnel.identity_corrected", tunnel_id=self._tunnel.id, rung=self._tunnel.rung)
        return True


def _climb(tunnel: Tunnel, start: Rung, ctx: TunnelRunContext, held: dict[Path, Path]) -> TunnelRunOutcome:
    """Run each rung's kernel from *start*, persisting the entry and the exit of each.

    A choice of identity a person made, or a question they asked, since the scrape sends the climb back to it, before
    the next rung and before the dispatch's copy: nothing files an identity corrected. The scrape reads the choice, or
    blocks on the question.

    A tunnel whose medium is filed runs only its scrape (in place) and its Plex check. A rung after
    the sort and before the Plex check runs only under its medium folder's lock
    (:func:`_hold_medium`) — the Plex check reads the filed folder, no longer in the staging — and a rung
    whose kernel says where it puts the medium (the sort) under the lock of that folder, taken before
    it moves anything; a folder held by another tunnel stops the execution before the rung, which
    the next execution runs.

    Args:
        tunnel: The tunnel, under its lock.
        start: The first rung to run.
        ctx: The run's context.
        held: The medium locks this execution holds; the caller releases them.

    Returns:
        ``done`` once every rung passed or its medium was found owned, ``blocked`` at the first
        that did not, ``waiting`` at one that waits, ``closed`` at one that found its medium
        outranked or its release gone, ``locked`` at a rung whose medium folder another tunnel
        works on, ``paused`` at a boundary the pause stood at, ``killed`` at one a kill was asked
        by.
    """
    medium = Path(tunnel.staging_path) if tunnel.staging_path is not None else None
    _close_stay_left(tunnel, start, ctx)
    correction = _Correction(tunnel, ctx)
    ahead = list(_LADDER[_LADDER.index(start) :])
    while ahead:
        rung = ahead.pop(0)
        kernel = ctx.kernels.get(rung)
        if kernel is None or (tunnel.filed and rung not in _FILED_RUNGS):
            continue
        stopped, destination = _at_boundary(tunnel, rung, kernel, medium, ctx, held)
        if stopped is not None:
            return stopped
        if _LADDER.index(rung) > _LADDER.index(Rung.SCRAPE) and correction.taken():
            ahead = list(_FROM_SCRAPE)
            continue
        _enter(tunnel, rung, ctx)
        moved: Path | None = None
        without = False
        try:
            with (
                listening_for_complete_filing(partial(_keep_filed_folder, tunnel, ctx)),
                stoppable_before_the_copy(lambda: ctx.killed() or correction.asked()),
            ):
                moved = _run_followed(
                    tunnel, rung, partial(_run_kernel, kernel, tunnel, medium, destination), medium, ctx
                )
        except RungWithout:
            without = True
        except Exception as exc:  # noqa: BLE001 — a step's failure blocks its tunnel, never the worker
            if isinstance(exc, FilingStopped) and not ctx.killed() and correction.taken():
                tunnel.leave_unfinished(ctx.now())
                ahead = list(_FROM_SCRAPE)
                continue
            return _stopped(tunnel, rung, exc, ctx)
        moved = moved or _found_elsewhere(tunnel, medium)
        if moved is not None:
            _take_along(rung, medium, moved, ctx)
            medium = moved
            tunnel.staging_path = str(moved)
        _settle_mark(tunnel)
        if without:
            tunnel.leave_unfinished(ctx.now())
        else:
            tunnel.pass_rung(ctx.now())
        ctx.tunnels.save(tunnel)
        _end_left_beside(tunnel, rung, ctx)
        ctx.filing_settled()
    return _done(tunnel, ctx)


def run_tunnel(
    tunnel_id: TunnelId, ctx: TunnelRunContext, *, action: TunnelAction = TunnelAction.START
) -> TunnelRunOutcome:
    """Run one tunnel under its lock, rung after rung, from where it was left.

    Args:
        tunnel_id: The tunnel.
        ctx: The kernels, the store, the data directory and the clock.
        action: What the request asks: a rescrape starts back at the scrape, and lifts the block of a
            tunnel a run before it left blocked (it was asked while that run ran).

    Returns:
        How the execution ended (:class:`TunnelRunOutcome`).
    """
    locks_dir = tunnel_locks_dir_for(ctx.data_dir)
    lock = acquire_tunnel_lock(tunnel_lock_key(tunnel_id), ctx.writer_running, locks_dir)
    if lock is None:
        log.warning("tunnel.lock_refused", tunnel_id=tunnel_id)
        return TunnelRunOutcome.LOCKED
    held: dict[Path, Path] = {}
    try:
        # This execution holds the tunnel: the folder an earlier one was refused at is tried again.
        clear_tunnel_wait(tunnel_id, locks_dir)
        tunnel = ctx.tunnels.get(tunnel_id)
        if tunnel is not None and action is TunnelAction.RESCRAPE and (tunnel.state in ENDED_STATES or tunnel.filed):
            # Asked while a run ran, and that run filed the medium (or it vanished): nothing to rescrape,
            # a filed medium left the staging. A block the filed tunnel is under is kept.
            log.warning("tunnel.rescrape_not_run", tunnel_id=tunnel_id, state=tunnel.state, rung=tunnel.rung)
            return TunnelRunOutcome.NOT_RUN
        if tunnel is not None and tunnel.state is TunnelState.BLOCKED and action is TunnelAction.RESCRAPE:
            # A rescrape asked while another request ran, and that run blocked: the rescrape lifts it.
            lifted = tunnel.block_reason
            tunnel.resume(ctx.now())
            ctx.tunnels.save(tunnel)
            if lifted is not None:
                ctx.event_bus.emit(TunnelResumed(**identity_of(tunnel), reason=lifted))
        if tunnel is None or tunnel.state not in MOVING_STATES:
            log.info("tunnel.nothing_to_run", tunnel_id=tunnel_id, state=None if tunnel is None else tunnel.state)
            return TunnelRunOutcome.IDLE
        _pass_filed_dispatch(tunnel, ctx)
        # Its own dispatch, cut before its folder was saved, reads as a sibling's: the dispatch has it to say, once.
        from personalscraper.dispatch.commit_record import is_to_take_up  # noqa: PLC0415 — the engine is reached lazily

        own = not tunnel.filed and is_to_take_up(ctx.data_dir, tunnel.id)
        if not own and _filed_by_sibling(tunnel, ctx):
            return _end_filed_by_sibling(tunnel, ctx, held)
        winner = None if own else _held_by_sibling_filing(tunnel, ctx)
        if winner is not None:
            return _end(tunnel, tunnel.rung, RungSuperseded(winner), ctx)
        start = _start_rung(tunnel, action)
        log.info("tunnel.started", tunnel_id=tunnel_id, action=action, rung=start)
        return _climb(tunnel, start, ctx, held)
    finally:
        for medium_lock in held.values():
            release_tunnel_lock(medium_lock)
        release_tunnel_lock(lock)


def block_failed_execution(
    tunnel_id: TunnelId,
    ctx: TunnelRunContext,
    *,
    action: TunnelAction,
    error: BaseException,
    reason: StepReason | None = None,
) -> bool:
    """Block a tunnel whose execution failed outside its kernels: ``step_error`` on the rung it was due to run.

    The boundary did not open, or the store failed a save mid-climb: the worker fails, and without
    this its tunnel would stay queued or running with no request to move it. Under the tunnel's own
    lock, from what the store holds: the rung the execution was due to run is blocked — its stay if
    the failure came inside it, else entered for the block (a stay left open on another rung closed
    unfinished) — the error kept.

    Args:
        tunnel_id: The tunnel.
        ctx: The store, the data directory and the clock (its kernels are not run).
        action: What the failed request asked.
        error: What the execution raised.
        reason: What the interface says of it, when the caller knows: a stop asked by hand is no failure.

    Returns:
        ``True`` when the tunnel was blocked; ``False`` when its lock is held (another execution of it
        runs) or it was no longer queued or running.
    """
    lock = acquire_tunnel_lock(tunnel_lock_key(tunnel_id), ctx.writer_running, tunnel_locks_dir_for(ctx.data_dir))
    if lock is None:
        return False
    try:
        tunnel = ctx.tunnels.get(tunnel_id)
        if tunnel is None or tunnel.state not in MOVING_STATES:
            return False
        _pass_filed_dispatch(tunnel, ctx)
        now = ctx.now()
        rung = _start_rung(tunnel, action)
        last = tunnel.rungs[-1] if tunnel.rungs else None
        admitted = tunnel.state is TunnelState.QUEUED
        entered = (
            tunnel.state is not TunnelState.RUNNING or last is None or last.left_at is not None or last.rung is not rung
        )
        if entered:
            # Not inside that rung's stay (the failure came before it): enter it, to block it there.
            tunnel.leave_unfinished(now)
            tunnel.advance(rung, now)
        details: BlockDetails = {"error": (str(error) or type(error).__name__)[:_ERROR_CHARS]}
        if reason is not None:
            details[DETAIL_STEP_REASON] = step_reason_json(reason)
        tunnel.block(BlockReason.STEP_ERROR, details, now)
        ctx.tunnels.save(tunnel)
        if entered:
            # Announced as the climb announces it: the block is read on the rung last announced.
            _announce_entry(tunnel, rung, admitted, ctx)
        _announce_block(tunnel, ctx)
        log.warning("tunnel.execution_failed", tunnel_id=tunnel_id, rung=tunnel.rung)
        return True
    finally:
        release_tunnel_lock(lock)
