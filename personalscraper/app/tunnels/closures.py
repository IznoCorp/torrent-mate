"""A vanished medium closes (K4b DESIGN § 2.6, BK3; ruling O-5 A).

A tunnel whose release vanished before its ingest brought the medium into the staging closes:
``torrent_removed`` when its torrent left the client, ``files_absent`` when its files left a volume
still mounted; the volume absent is the ``content_missing`` block, which waits for the remount. The
ingest kernel tells them apart (:class:`~personalscraper.app.tunnels.blocks.RungVanished`) and the
rung runner closes the tunnel.

Between executions the acquisition's sweep (:func:`~personalscraper.acquire.reconcile.reconcile_wanted`)
sees the torrent gone too. Handed :class:`VanishedTunnels` — with ``pipeline.tunnels.enabled`` only,
:meth:`VanishedTunnels.for_environment` — it closes the tunnel first, then remembers the removed hash
as tried and requeues the wanted row, so another release is sought (O-5 A). A medium the library
owns by its provider ids ends its tunnel ``done``, with no closure: it was filed by hand elsewhere.
A torrent the client still holds whose tunnel closed ``files_absent`` is tried and requeued the
same way (:meth:`VanishedTunnels.files_absent`); its files back, the arrivals open a new tunnel on
it, and the filing precedence (DESIGN § 2.8) settles it against the release grabbed since.
A sweep handed no tunnels (detect's, the post-dispatch one) closes the owned row alone; the tunnel's
ingest then reads the same ownership and ends it ``done`` all the same.

A tunnel past its ingest carries its medium in the staging: its torrent leaving the client (the
ingest's own move removes it, a person may after it) closes nothing, and its wanted row is left to
the tunnel, which files the medium. A tunnel whose execution runs holds its lock: it is left to that
execution, whose ingest sees the torrent gone, and the next sweep finds it closed. Each move is
announced once saved: ``TunnelClosed``, or ``TunnelDone`` for an owned medium.

The sweep walks the wanted rows only: a direct add has none. A tunnel blocked on a judgement
(``step_error`` at its ingest, ``resumes`` hand) is never resumed on its own, so no ingest would see
its torrent gone either. The lift watch reads, each cycle, which torrents of those blocks the client
still holds and hands the gone ones here (:meth:`~personalscraper.app.tunnels.lifts.LiftWatch.tick`),
the ownership read as the ingest reads it (:func:`library_owns`).
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from personalscraper.app.tunnels.blocks import volume_of
from personalscraper.app.tunnels.events import TunnelClosed, TunnelDone, identity_of
from personalscraper.app.tunnels.folder_mark import interrupted_marks
from personalscraper.app.tunnels.model import BlockReason, ClosureReason, Rung, Tunnel, TunnelState
from personalscraper.app.tunnels.steps import TunnelStore, tunnel_lock_key
from personalscraper.core.ownership import OWNERSHIP_UNKNOWN, reason_of
from personalscraper.core.sqlite import is_mounted
from personalscraper.lock import acquire_tunnel_lock, release_tunnel_lock, tunnel_locks_dir_for
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire.context import AcquireContext
    from personalscraper.conf.models.config import Config
    from personalscraper.core.event_bus import EventBus

__all__ = ["TunnelsByHash", "VanishedTunnels", "carries_its_medium", "held_folder", "library_owns"]

log = get_logger("app.tunnels.closures")

#: The blocks at the Plex rung about the filed folder, which may be deleted meanwhile: a person's to answer, or
#: Plex's, which may stay down long after the medium is gone.
_PLEX_CHECKS = frozenset({BlockReason.PLEX_MATCH, BlockReason.PLEX_UNREACHABLE, BlockReason.STEP_ERROR})


class TunnelsByHash(TunnelStore, Protocol):
    """Where the tunnel of a torrent is read and written (``TunnelRepository``)."""

    def by_hash(self, info_hash: str) -> Tunnel | None:
        """Read a torrent's tunnel: the one not closed, else the latest closed.

        Args:
            info_hash: The torrent's hash.

        Returns:
            The tunnel, or ``None`` when the torrent has none.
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


def carries_its_medium(tunnel: Tunnel) -> bool:
    """Whether the tunnel no longer needs its torrent: its medium is staged, or filed.

    Args:
        tunnel: A tunnel on its way.

    Returns:
        Whether its ingest brought the medium into the staging.
    """
    return tunnel.staging_path is not None or tunnel.filed


def held_folder(tunnel: Tunnel) -> str | None:
    """The folder a blocked tunnel's block is about: gone, there is nothing left to answer or to wait for.

    A tunnel waiting on a decision (``identity_pending``) holds the folder it scrapes: its filed one once
    filed, else its staged one. One blocked at its Plex check holds the folder it filed, Plex answering or not, and
    so does a correction that failed: what stopped it (« this name is taken ») is nothing to answer once the medium
    is deleted.

    Args:
        tunnel: A tunnel.

    Returns:
        The folder; ``None`` for a tunnel not blocked, or blocked on a cause not about a folder.
    """
    if tunnel.state is not TunnelState.BLOCKED:
        return None
    if tunnel.block_reason is BlockReason.IDENTITY_PENDING:
        return tunnel.filed_path if tunnel.filed else tunnel.staging_path
    if tunnel.rung is Rung.PLEX and tunnel.block_reason in _PLEX_CHECKS:
        return tunnel.filed_path
    if tunnel.corrects_filed and tunnel.block_reason is BlockReason.STEP_ERROR:
        return tunnel.filed_path
    return None


def library_owns(acquire: AcquireContext | None, tunnel: Tunnel) -> bool | None:
    """Whether the library owns the medium of the tunnel's acquisition, by its provider ids.

    Read on a torrent gone (DESIGN § 2.6): an owned medium ends its tunnel ``done``, with no closure.

    Args:
        acquire: The acquire lobe; ``None`` without one.
        tunnel: The tunnel.

    Returns:
        THE one predicate (:func:`~personalscraper.acquire.reconcile.owned_for`) over the
        tunnel's wanted row; ``False`` for a direct add or without an acquire lobe; ``None`` when the
        library could not say (``ownership_unknown``): the tunnel is then left as it is.
    """
    from personalscraper.acquire.reconcile import owned_for  # noqa: PLC0415 — the acquire lobe loads only here

    store = getattr(acquire, "store", None)
    ownership = getattr(acquire, "ownership", None)
    if tunnel.wanted_id is None or store is None or ownership is None:
        return False
    try:
        row = store.wanted.get(tunnel.wanted_id)
        return row is not None and owned_for(store, ownership, row)
    except Exception as exc:  # a blind spot is neither owned nor gone: no verdict
        log.warning(
            "tunnel.ownership_unknown",
            tunnel_id=tunnel.id,
            reason=OWNERSHIP_UNKNOWN,
            detail=reason_of(exc),
            exc_info=True,
        )
        return None


class VanishedTunnels:
    """Closes the tunnel of a torrent gone from the client: the acquisition sweep's port."""

    def __init__(
        self,
        *,
        tunnels: TunnelsByHash,
        data_dir: Path,
        event_bus: EventBus,
        writer_running: Callable[[], bool],
        clock: Callable[[], float] = time.time,
        mounted: Callable[[str], bool] = is_mounted,
    ) -> None:
        """Hold what a closure needs.

        Args:
            tunnels: Where the tunnels are read and written.
            data_dir: The pipeline data directory (the tunnel locks under it).
            event_bus: Where the closures are announced.
            writer_running: Whether a writer of the staging and the library is alive; a tunnel is not
                closed while one is. Required: a port built without one would read « no writer ».
                :meth:`for_environment` reads the environment's.
            clock: The epoch clock.
            mounted: Whether a volume is mounted: a folder missing from one that is not is out of sight.
        """
        self._tunnels = tunnels
        self._data_dir = data_dir
        self._writer_running = writer_running
        self._bus = event_bus
        self._clock = clock
        self._mounted = mounted

    @classmethod
    @contextmanager
    def for_environment(cls, config: Config, event_bus: EventBus) -> Iterator[VanishedTunnels | None]:
        """Open the environment's tunnels for a sweep, when the tunnels are on.

        Args:
            config: Loaded configuration (the switch, the data directory).
            event_bus: Where the closures are announced.

        Yields:
            The port over the environment's ``app.db``, closed after; ``None`` with
            ``pipeline.tunnels.enabled`` false, where the sweep takes today's path.
        """
        if not config.pipeline.tunnels.enabled:
            yield None
            return
        from personalscraper.app.store.store import build_app_store  # noqa: PLC0415 — opened only with the tunnels on
        from personalscraper.app.supervisor import hold  # noqa: PLC0415 — opened only with the tunnels on

        store = build_app_store(config)
        read = hold.reader(store)

        def writer_running() -> bool:
            """Whether a writer of the staging and the library is alive now.

            Returns:
                ``True`` while one is.
            """
            return hold.excludes(read())

        try:
            yield cls(
                tunnels=store.tunnels,
                data_dir=config.paths.data_dir,
                event_bus=event_bus,
                writer_running=writer_running,
            )
        finally:
            store.close()

    def torrent_removed(self, info_hash: str, *, owned: bool | None) -> bool:
        """Close the tunnel of a torrent gone from the client, or end it when the library owns its medium.

        Args:
            info_hash: The torrent's hash.
            owned: Whether the library owns the medium by its provider ids: the tunnel ends ``done``,
                with no closure. ``None`` when the library could not say: the tunnel stays open.

        Returns:
            Whether a tunnel still carries the release — its medium staged or filed, or its execution
            running: the caller leaves the wanted row to it. ``False`` once the tunnel is closed or
            ended, or when the torrent has none.
        """
        tunnel = self._tunnels.by_hash(info_hash)
        if tunnel is None or tunnel.state in (TunnelState.CLOSED, TunnelState.DONE):
            return False
        if owned is None:
            # Neither owned nor gone for certain: closing it would write « torrent removed » on a guess.
            log.warning("tunnel.left_open", tunnel_id=tunnel.id, info_hash=info_hash, reason=OWNERSHIP_UNKNOWN)
            return True
        if carries_its_medium(tunnel):
            return True
        locks_dir = tunnel_locks_dir_for(self._data_dir)
        lock = acquire_tunnel_lock(tunnel_lock_key(tunnel.id), self._writer_running, locks_dir)
        if lock is None:
            log.info("tunnel.vanished_while_running", tunnel_id=tunnel.id, info_hash=info_hash)
            return True
        try:
            # Read again under the lock: an execution that ended meanwhile may have moved it.
            tunnel = self._tunnels.get(tunnel.id)
            if tunnel is None or tunnel.state in (TunnelState.CLOSED, TunnelState.DONE):
                return False
            if carries_its_medium(tunnel):
                return True
            self._end(tunnel, owned=owned)
            return False
        finally:
            release_tunnel_lock(lock)

    def folder_gone(self, tunnel: Tunnel) -> bool:
        """Close a tunnel blocked on a folder that left a volume still mounted (``files_absent``).

        Nothing is left to judge: a decision superseded with its staged folder has nothing to answer, a
        Plex check of a medium deleted from the library has nothing to verify. A tunnel whose execution
        runs, whose block moved meanwhile, whose folder is back or whose volume is not mounted is left
        as it is.

        Args:
            tunnel: The tunnel, as read blocked.

        Returns:
            Whether it was closed.
        """
        if not self._gone(tunnel):
            return False
        locks_dir = tunnel_locks_dir_for(self._data_dir)
        lock = acquire_tunnel_lock(tunnel_lock_key(tunnel.id), self._writer_running, locks_dir)
        if lock is None:
            log.info("tunnel.folder_gone_while_running", tunnel_id=tunnel.id)
            return False
        try:
            # Read again under the lock: an execution that ended meanwhile may have moved it.
            current = self._tunnels.get(tunnel.id)
            if current is None or not self._gone(current):
                return False
            current.close(ClosureReason.FILES_ABSENT, None, int(self._clock()))
            self._tunnels.save(current)
            log.info("tunnel.folder_gone", tunnel_id=current.id, folder=held_folder(tunnel))
            self._bus.emit(TunnelClosed(**identity_of(current), reason=ClosureReason.FILES_ABSENT))
            return True
        finally:
            release_tunnel_lock(lock)

    def _gone(self, tunnel: Tunnel) -> bool:
        """Say whether the folder a blocked tunnel holds is gone from a volume that is mounted.

        Args:
            tunnel: The tunnel.

        Returns:
            Whether it is.
        """
        folder = held_folder(tunnel)
        if folder is None or not Path(folder).is_absolute() or Path(folder).exists():
            return False  # a relative path names nothing this process can look for
        if tunnel.filed and tunnel.folder_mark is not None:
            return False  # its correction was cut short, and may have renamed it: idem
        if not tunnel.filed and interrupted_marks(self._tunnels.on_staging_path(folder)):
            return False  # a step over it was cut short and may have renamed it: the relaunch looks for it
        volume = volume_of(folder)
        return volume is None or self._mounted(volume)

    def files_absent(self, info_hash: str) -> bool:
        """Say whether a torrent the client still holds lost its files: its tunnel closed ``files_absent``.

        Args:
            info_hash: The torrent's hash.

        Returns:
            Whether its tunnel — the one on its way first, else the latest closed — closed
            ``files_absent``; ``False`` when the torrent has none.
        """
        tunnel = self._tunnels.by_hash(info_hash)
        return (
            tunnel is not None
            and tunnel.state is TunnelState.CLOSED
            and tunnel.closure_reason is ClosureReason.FILES_ABSENT
        )

    def _end(self, tunnel: Tunnel, *, owned: bool) -> None:
        """End the tunnel, saved then announced: done when owned, else closed ``torrent_removed``.

        Args:
            tunnel: The tunnel, under its lock, on its way.
            owned: Whether the library owns its medium.
        """
        now = int(self._clock())
        if owned:
            tunnel.done(now)
            self._tunnels.save(tunnel)
            log.info("tunnel.done_owned", tunnel_id=tunnel.id, info_hash=tunnel.info_hash)
            self._bus.emit(TunnelDone(**identity_of(tunnel)))
            return
        tunnel.close(ClosureReason.TORRENT_REMOVED, None, now)
        self._tunnels.save(tunnel)
        log.info("tunnel.torrent_removed", tunnel_id=tunnel.id, info_hash=tunnel.info_hash)
        self._bus.emit(TunnelClosed(**identity_of(tunnel), reason=ClosureReason.TORRENT_REMOVED))
