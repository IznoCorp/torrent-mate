"""``ArrivalWatch``: a tunnel starts on its own release's completion (K4b DESIGN § 2.4, row 29).

Each tick, for every completed torrent of the environment's scope — the ingest's own triage
(``scoped(client.get_completed(), scope)`` and ``triage_skip_reason``) — with no tunnel yet and not
ingested, whose own ``completion_on`` is older than the settle (``pipeline.tunnels.settle_s``, else
``watch.debounce_s``), one tunnel is opened and its start asked (``TunnelJob(start)``). It reads NO
client-wide count: the quiescence gate of the batch watcher (``acquire/watcher.py``) does not apply,
a per-hash settle replaces it. **A v1 tunnel starts per release on its own completion, never on a
client-wide quiescence.**

A release back later opens a new tunnel (DESIGN § 2.6): a torrent whose tunnel closed
``torrent_removed`` once it is completed in the client again, one closed ``files_absent`` once its
content path exists again. The closed tunnel stays as it is; the new one then holds the hash, so a
release still gone is never asked tick after tick.

A folder of the staging's film and show directories that no tunnel carries (dropped there by hand, or
left by the batch) is a release of its own: one tunnel too, with no torrent (``droppedByHand``). A folder of
any other directory is not: nobody asked for it, and nothing says it is a film or a show, even a video in it
(a game holds clips). The list is of what is taken, never of what is not: a directory of a kind added later, or
of none, is left alone. A tunnel carries its folder
while open, and the latest tunnel of a folder still carries it once closed ``superseded``: a later
choice holds the place and nothing was moved (DESIGN § 2.8), so a new tunnel, with no medium key nor
choice date, would file the older release over the newer one. That hold ends with the folder: once
the app's delete or discard removed it, at that name or where a reclassification had put it, or a
tick sees it gone from the staging, the closed tunnel records it (``folder_left_at``) and a folder of
that name staged later is a new release. To a tick, gone means missing from a directory that is
still there, on a staging that is on its volume: a staging that cannot be read releases nothing, nor
one created again on the system disk while its ``/Volumes/<name>`` is unmounted. A folder a
reclassification moved, which can be put back, is not gone either. The folders
are matched to the tunnels by ``mediaId`` (their paths may differ in Unicode form or in being
relative). They are tunnelled, and a gone one released, only while nothing of the engine may be
moving one (no tunnel worker, no pipeline-lane writer, no scrape resolve): a folder a worker has just
moved or renamed is not on its tunnel's row yet, and must not be taken for a dropped one. A folder
is tunnelled only once it is still: the same size and the same newest modification for the whole
settle (the torrents' own), measured in time from the tick that first read that footprint, however
many ticks read it meanwhile (a sweep asked right after a watcher tick is no second proof), so a copy
still coming in from outside the engine (Finder, SMB, rsync) or stalled for an instant is not taken
half-written. What a filing left there is still at once: the engine wrote it, and nothing in it changed
since that filing passed. The supervisor asks a tick of the folders alone when a tunnel's worker ends, so
the journey of what a partly placed pack left opens right behind the pack's.

A folder a reclassification moved a medium into is no release either, while its record stands: a
tunnel there could not pass its scrape, and would refuse the restore that puts the folder back.
Once restored, the record is gone and the folder is read in its old place like any other.

A tunnel's choice date (DESIGN § 2.8) is when its release was grabbed, for an engine grab: the grab
pass records it by hash in ``staging_provenance``. A torrent with no such record is a direct add,
dated by the client's add date. A dropped folder takes the grab date of the records still in it,
the oldest of several (a batch's show folder), and has none otherwise.

A torrent client that cannot be reached skips the torrents of that tick (logged), never the tick:
the staged folders are still read, and the watcher's own cycle still runs after it.

The supervisor ticks it every ``watch.poll_interval_s`` under ``watch.enabled`` and
``watcher.paused`` when ``pipeline.tunnels.enabled``, in place of the batch watcher's trigger only (its
cycle still cross-seeds and publishes), and once at once for a run asked while the tunnels are on
(O-7 A: the run is the sweep).
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePath, PurePosixPath
from typing import TYPE_CHECKING, Final, Protocol

from personalscraper.api.torrent import TORRENT_LISTING_ERRORS, client_name, scoped, triage_skip_reason
from personalscraper.app.errors import AppForbidden
from personalscraper.app.supervisor.model import Lane, RunTrigger
from personalscraper.app.tunnels.blocks import volume_of
from personalscraper.app.tunnels.folder_mark import bears, holds_marked, interrupted_marks
from personalscraper.app.tunnels.model import (
    ClosureReason,
    Reclassification,
    Rung,
    RungState,
    Tunnel,
    TunnelId,
    TunnelKind,
    TunnelState,
)
from personalscraper.app.tunnels.read_model import (
    ParkedFolder,
    StagedFolder,
    StagedFolderFacts,
    ended_holds,
    reclassified_places,
    staging_media_id,
)
from personalscraper.core.media_types import FileType
from personalscraper.core.outages import OUTAGES
from personalscraper.core.sqlite import is_mounted
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.api.torrent._base import TorrentItem
    from personalscraper.app.accounts.actor import Actor
    from personalscraper.app.store.store import AppStore
    from personalscraper.app.tunnels.service import TunnelService
    from personalscraper.conf.models.api_config import ClientScope
    from personalscraper.conf.models.config import Config

__all__ = [
    "ArrivalWatch",
    "CompletedTorrents",
    "Footprint",
    "GrabDates",
    "GrabLinks",
    "GrabbedFor",
    "IngestRecord",
    "StagingTree",
    "TunnelLookup",
    "footprint",
    "settle_of",
    "untouched_since",
]

log = get_logger("app.tunnels.arrivals")

#: The staging categories whose folders are parked for good (filing there IS the resolution).
_PARKED_FILE_TYPES: Final = frozenset({"ebook", "audio", "app"})

#: How long a folder the sorter parked is left unsaid, seconds: the time of a replacement at work.
_PARKED_GRACE_S: Final = 300

#: The closures a torrent listed among the completed, and not skipped by the triage, is back from (:func:`_free`).
_BACK_WHEN_LISTED: Final = frozenset(
    {ClosureReason.TORRENT_REMOVED, ClosureReason.KEPT_FOR_SEEDING, ClosureReason.NOT_OWN}
)


class CompletedTorrents(Protocol):
    """The one read of the torrent client an arrival makes."""

    def get_completed(self) -> list[TorrentItem]:
        """The torrents whose download is complete.

        Returns:
            Them, whatever instance they belong to.
        """
        ...


class IngestRecord(Protocol):
    """The ingest tracker's record (``IngestTracker``)."""

    def is_ingested(self, torrent_hash: str) -> bool:
        """Whether a torrent was ingested already.

        Args:
            torrent_hash: Its hash.

        Returns:
            True when it was.
        """
        ...


class GrabDates(Protocol):
    """When the engine grabbed a release (``ProvenanceGrabDates``)."""

    def of_torrent(self, info_hash: str) -> int | None:
        """Read when a torrent was grabbed.

        Args:
            info_hash: The torrent's hash.

        Returns:
            The grab's epoch; ``None`` for a torrent the engine did not grab.
        """
        ...

    def of_folder(self, folder: str) -> int | None:
        """Read when the releases still tracked in a staged folder were grabbed.

        Args:
            folder: The folder.

        Returns:
            The oldest of their grab epochs; ``None`` when no grab is tracked in it.
        """
        ...


@dataclass(frozen=True, slots=True)
class GrabbedFor:
    """The acquisition an engine grab was made for (row 100).

    Attributes:
        wanted_id: Its wanted row.
        followed_id: Its follow, if it has one.
    """

    wanted_id: int
    followed_id: int | None


class GrabLinks(Protocol):
    """Which acquisition grabbed a torrent (``ProvenanceGrabDates``)."""

    def acquisition_of(self, info_hash: str) -> GrabbedFor | None:
        """Read the acquisition still waiting on a torrent it grabbed.

        Args:
            info_hash: The torrent's hash.

        Returns:
            The open wanted row holding that hash; ``None`` for a direct add.
        """
        ...


class _NoLinks:
    """No acquisition known for any torrent: every one is a direct add."""

    def acquisition_of(self, info_hash: str) -> GrabbedFor | None:
        """Read no acquisition.

        Args:
            info_hash: The torrent's hash.

        Returns:
            ``None``.
        """
        return None


class TunnelLookup(Protocol):
    """Where the arrivals read the tunnels, and record a held folder gone (``TunnelRepository``)."""

    def by_hash(self, info_hash: str) -> Tunnel | None:
        """Read a torrent's tunnel: the one not closed, else the latest closed.

        Args:
            info_hash: The torrent's hash.

        Returns:
            Its tunnel, or ``None``.
        """
        ...

    def listed(self) -> list[Tunnel]:
        """Read every tunnel.

        Returns:
            Them, the oldest opened first.
        """
        ...

    def get(self, tunnel_id: TunnelId) -> Tunnel | None:
        """Read a tunnel by its id.

        Args:
            tunnel_id: Its id.

        Returns:
            It, or ``None``.
        """
        ...

    def reclassifications(self) -> list[Reclassification]:
        """Read every standing reclassification, in the order the moves were recorded.

        Returns:
            Them, the oldest first.
        """
        ...

    def save(self, tunnel: Tunnel) -> None:
        """Write a tunnel as it now is.

        Args:
            tunnel: The tunnel.
        """
        ...


#: What a staged folder looks like at one tick: its total size and its newest modification; ``None``
#: when it cannot be read whole.
type Footprint = tuple[int, int] | None


def footprint(path: str) -> Footprint:
    """Read a staged folder's footprint: the bytes of its files and its newest modification.

    Args:
        path: The folder.

    Returns:
        ``(total size, newest mtime in nanoseconds)`` over the folder and every file and folder in it;
        ``None`` when any part of it cannot be read (it is then never taken for still).
    """
    root = Path(path)
    try:
        newest = root.stat().st_mtime_ns
        size = 0
        for entry in root.rglob("*"):
            stat = entry.stat()
            newest = max(newest, stat.st_mtime_ns)
            if entry.is_file():
                size += stat.st_size
    except OSError:
        return None
    return size, newest


def untouched_since(path: str, instant: int) -> bool:
    """Whether nothing in a staged folder was written, moved or renamed after an instant.

    The change time is read, never the modification's: a copy made from outside keeps the latter as it was.

    Args:
        path: The folder.
        instant: Epoch seconds.

    Returns:
        Whether it is; False when any part of it cannot be read.
    """
    root = Path(path)
    try:
        return all(int(entry.lstat().st_ctime) <= instant for entry in (root, *root.rglob("*")))
    except OSError:
        return False


def _gone(folder: Path) -> bool:
    """Whether a folder is positively gone: missing from a directory that is still there.

    Args:
        folder: The folder.

    Returns:
        ``False`` too when it cannot be told: its directory missing (a staging not mounted) or a
        read refused.
    """
    try:
        folder.stat()
    except FileNotFoundError:
        return folder.parent.is_dir()
    except OSError:
        return False
    return False


def _on_its_volume(staging_root: PurePath) -> bool:
    """Whether the staging root is on the volume it names, not a folder left on the system disk.

    With its ``/Volumes/<name>`` unmounted, the engine creates the staging tree again, empty, on the
    system disk (``ensure_staging_tree``), where every folder reads as gone.

    Args:
        staging_root: The staging root.

    Returns:
        ``True`` too for a root on the system disk, which is always there.
    """
    volume = volume_of(str(staging_root))
    return volume is None or is_mounted(volume)


def _free(tunnel: Tunnel | None, torrent: TorrentItem) -> bool:
    """Whether a completed torrent may open a tunnel: it has none, or its release is back (DESIGN § 2.6).

    A tunnel closed ``torrent_removed`` is back with its torrent completed in the client again, which
    it is when listed among the completed. One closed ``files_absent`` is back once its content path
    exists again: one stat, while its torrent stays completed, until its new tunnel holds the hash. One
    closed by the triage (``kept_for_seeding``, ``not_own``) is back once the triage no longer skips its
    torrent, which it does not when asked here (:meth:`ArrivalWatch._arrived` passes a skipped one by
    first): a torrent still marked never reaches this, so its closed tunnel is never reopened. A
    tunnel on its way or done, or closed ``superseded`` (a later choice holds the place), keeps it.

    Args:
        tunnel: The torrent's tunnel (:meth:`~TunnelLookup.by_hash`: the one not closed first).
        torrent: The completed torrent.

    Returns:
        True when a new tunnel opens on it.
    """
    if tunnel is None:
        return True
    if tunnel.state is not TunnelState.CLOSED:
        return False
    if tunnel.closure_reason in _BACK_WHEN_LISTED:
        return True
    if tunnel.closure_reason is not ClosureReason.FILES_ABSENT or torrent.content_path is None:
        return False
    try:
        return Path(torrent.content_path).exists()
    except OSError:  # unreadable is not back: the next tick reads it again
        return False


def _dispatched_at(tunnel: Tunnel) -> int | None:
    """When a tunnel's filing passed.

    Args:
        tunnel: The tunnel.

    Returns:
        When it left its dispatch done; ``None`` while it did not.
    """
    return max(
        (
            stay.left_at
            for stay in tunnel.rungs
            if stay.rung is Rung.DISPATCH and stay.state is RungState.DONE and stay.left_at is not None
        ),
        default=None,
    )


def settle_of(config: Config) -> int:
    """How long a completed release stays still before its tunnel starts.

    Args:
        config: Loaded configuration.

    Returns:
        ``pipeline.tunnels.settle_s`` when it is set, else ``watch.debounce_s``.
    """
    own = config.pipeline.tunnels.settle_s
    return own if own is not None else config.watch.debounce_s


def _new_tunnel_id() -> TunnelId:
    """A fresh opaque tunnel id.

    Returns:
        A random hex id.
    """
    return TunnelId(uuid.uuid4().hex)


class ArrivalWatch:
    """Opens one tunnel per release as it arrives, and asks its start."""

    def __init__(
        self,
        *,
        tunnels: TunnelLookup,
        service: TunnelService,
        actor: Callable[[], Actor],
        folders: StagedFolderFacts,
        ingested: Callable[[], IngestRecord],
        grabs: GrabDates,
        scope: ClientScope | None,
        settle_s: float,
        staging_root: PurePath,
        quiet: Callable[[], bool],
        new_id: Callable[[], TunnelId] = _new_tunnel_id,
        footprint_of: Callable[[str], Footprint] = footprint,
        untouched: Callable[[str, int], bool] = untouched_since,
        links: GrabLinks | None = None,
    ) -> None:
        """Hold what a tick reads; nothing is read until the first.

        Args:
            tunnels: The tunnels already opened.
            service: Opens a tunnel and asks its start.
            actor: The actor the asks are made as (the system).
            folders: The staging's folders.
            ingested: Reads the ingest tracker's record afresh, once per tick.
            grabs: When the engine grabbed a release.
            scope: The environment's scope in a shared client; ``None`` for the whole client.
            settle_s: How old a torrent's own completion must be before its tunnel is asked, and how
                long a dropped folder's footprint must hold unchanged before its tunnel is.
            staging_root: The staging root a ``mediaId`` is relative to.
            quiet: Whether nothing of the engine may be moving a staged folder now (no tunnel worker,
                no pipeline-lane writer, no scrape resolve); the folders are read only then.
            new_id: Makes a tunnel's id.
            footprint_of: Reads a staged folder's footprint, compared from one tick to the next.
            untouched: Says whether nothing in a staged folder changed since an instant.
            links: Which acquisition grabbed a torrent; ``None`` knows none, every torrent a direct add.
        """
        self._tunnels = tunnels
        self._service = service
        self._actor = actor
        self._folders = folders
        self._ingested = ingested
        self._grabs = grabs
        self._scope = scope
        self._settle_s = settle_s
        self._staging_root = staging_root
        self._quiet = quiet
        self._new_id = new_id
        self._footprint_of = footprint_of
        self._untouched = untouched
        self._links: GrabLinks = links if links is not None else _NoLinks()
        # By mediaId, the footprint each folder in no tunnel had at the last tick it was read, and the
        # epoch of the tick that first read that footprint unchanged.
        self._footprints: dict[str, tuple[Footprint, float]] = {}

    @classmethod
    def for_environment(
        cls, config: Config, *, store: AppStore, service: TunnelService, actor: Callable[[], Actor]
    ) -> ArrivalWatch:
        """Build the watch over an environment's staging, ingest tracker and ``app.db``.

        Args:
            config: Loaded configuration (scope, settle, staging, data directory).
            store: The environment's ``app.db`` (the tunnels, the running tunnel requests).
            service: Opens the tunnels.
            actor: The system actor.

        Returns:
            The watch.
        """
        from personalscraper.acquire.store import build_acquire_store  # noqa: PLC0415
        from personalscraper.app.supervisor import hold  # noqa: PLC0415
        from personalscraper.app.tunnels.facts import ProvenanceGrabDates  # noqa: PLC0415 — facts imports the client
        from personalscraper.ingest.tracker import IngestTracker  # noqa: PLC0415 — the engine loads only here
        from personalscraper.lock import (  # noqa: PLC0415
            any_scrape_resolve_active,
            any_tunnel_active,
            scrape_locks_dir_for,
            tunnel_locks_dir_for,
        )

        data_dir = config.paths.data_dir
        read_writer = hold.reader(store)

        def quiet() -> bool:
            """Whether no tunnel worker, pipeline-lane writer or scrape resolve may be moving a staged folder.

            A resolve (``scrape-resolve``, ``spine``, the v1 decision runner) holds only its scrape
            lock, and its scrape renames the folder it resolves: the holders ``_blocker`` counts.

            Returns:
                True when none is.
            """
            return (
                not store.runs.running(Lane.TUNNEL)
                and not hold.excludes(read_writer())
                and not any_tunnel_active(tunnel_locks_dir_for(data_dir))
                and not any_scrape_resolve_active(scrape_locks_dir_for(data_dir))
            )

        grabs = ProvenanceGrabDates(lambda: build_acquire_store(config.acquire))
        return cls(
            tunnels=store.tunnels,
            service=service,
            actor=actor,
            folders=StagingTree(config),
            ingested=lambda: IngestTracker(data_dir / "ingested_torrents.json"),
            grabs=grabs,
            links=grabs,
            scope=config.torrent.active_scope(),
            settle_s=settle_of(config),
            staging_root=PurePosixPath(config.paths.staging_dir),
            quiet=quiet,
        )

    def tick(self, client: CompletedTorrents | None, now: float) -> tuple[TunnelId, ...]:
        """Open a tunnel for each release arrived since the last tick, and ask its start.

        Args:
            client: The torrent client; ``None`` when there is none (the staged folders alone).
            now: The tick's epoch.

        Returns:
            The tunnels opened, in the order asked; none once the instance refuses an ask.
        """
        opened: list[TunnelId] = []
        try:
            for torrent in self._arrived(client, now):
                opened.append(self._open(self._torrent_tunnel(torrent, now), RunTrigger.COMPLETION))
            for folder in self._dropped(now):
                opened.append(self._open(self._folder_tunnel(folder, now), RunTrigger.SYSTEM))
        except AppForbidden as exc:
            # Every ask of this tick would be refused alike (a read-only instance, a right withdrawn).
            log.warning("tunnel.arrivals_refused", code=exc.code, opened=len(opened))
        return tuple(opened)

    def _arrived(self, client: CompletedTorrents | None, now: float) -> list[TorrentItem]:
        """The completed torrents of the scope that are this environment's, settled, and in no tunnel on its way.

        A torrent whose tunnel closed on its release vanished is back once its release is
        (:func:`_free`): its new tunnel then holds the hash, so the next tick passes it by.

        Args:
            client: The torrent client; ``None`` when there is none.
            now: The tick's epoch.

        Returns:
            Them, in the client's order; none when there is no client, or it cannot be read now (the
            next tick reads it again).
        """
        if client is None:
            return []
        try:
            completed = client.get_completed()
        except TORRENT_LISTING_ERRORS as exc:
            # The client down or refusing: this tick's torrents wait, its staged folders do not.
            if not OUTAGES.silent(client_name(client), exc):
                log.warning("tunnel.arrivals_client_unreadable", exc_info=True, error=str(exc) or type(exc).__name__)
            return []
        OUTAGES.answered(client_name(client))
        record = self._ingested()
        arrived = []
        for torrent in scoped(completed, self._scope):
            if triage_skip_reason(torrent, self._scope) is not None:
                continue
            # A completion the client does not date is old enough: it never will be dated.
            if torrent.completion_on is not None and now - torrent.completion_on < self._settle_s:
                continue
            if record.is_ingested(torrent.hash) or not _free(self._tunnels.by_hash(torrent.hash), torrent):
                continue
            arrived.append(torrent)
        return arrived

    def _holders(self) -> tuple[set[str], dict[str, Tunnel], list[Tunnel], list[Tunnel], dict[str, int]]:
        """The tunnels that carry a folder: the open ones not yet filed, and a folder's latest that ended holding it.

        A tunnel open on its Plex check has filed its medium: its folder left the staging, so a folder
        of that name staged meanwhile is a new release.

        Returns:
            The ``mediaId`` an open tunnel carries; and, by ``mediaId``, the latest tunnel of each
            folder it still holds, closed ``superseded`` or left as it is by a person (not seen gone since);
            every tunnel a person left on its folder, the latest there or not; the open ones whose last step
            was cut short, which may have renamed their folder; and, by ``mediaId`` of the folder they were
            filed from, when the last filing from it passed.
        """
        tunnels = self._tunnels.listed()
        open_on = {
            staging_media_id(tunnel.staging_path, self._staging_root)
            for tunnel in tunnels
            if tunnel.staging_path is not None and tunnel.carries_staged_folder
        }
        left = [one for one in tunnels if one.holds_set_aside]
        cut_short = [one for one in tunnels if one.folder_mark is not None and one.carries_staged_folder]
        filed_at: dict[str, int] = {}
        for tunnel in tunnels:
            if tunnel.staging_path is not None and (passed := _dispatched_at(tunnel)) is not None:
                media_id = staging_media_id(tunnel.staging_path, self._staging_root)
                filed_at[media_id] = max(passed, filed_at.get(media_id, passed))
        return open_on, ended_holds(tunnels, self._staging_root), left, cut_short, filed_at

    def _release_gone(self, held: dict[str, Tunnel], left: list[Tunnel], listed: set[str], now: float) -> None:
        """Record each held folder now gone from the staging: its tunnel holds that name no longer.

        A folder a reclassification took away, which can be put back (``folder_taken_by``), is not
        gone, and nothing is gone from a staging off its volume.

        Args:
            held: By ``mediaId``, the closed tunnels holding a folder; a released one leaves it.
            left: The tunnels a person left on their folder, which none of them holds once it is gone.
            listed: The ``mediaId`` of the folders the staging lists now.
            now: The tick's epoch.
        """
        released = {one.id: one for one in (*held.values(), *left)}
        for tunnel in released.values():
            if tunnel.staging_path is None:
                continue
            media_id = staging_media_id(tunnel.staging_path, self._staging_root)
            if media_id in listed:
                continue
            # A relative path is under the staging root; an absolute one stays itself.
            path = Path(self._staging_root) / tunnel.staging_path
            if not _gone(path):
                continue
            # Missing, not taken away, missing still: the web moves outside the engine's quiet, and
            # reclassify records before it moves, restore moves back before it forgets. Read again,
            # so a verb landed since the tick read the tunnels is neither missed nor overwritten.
            current = self._tunnels.get(tunnel.id)
            if current is None or current.folder_taken_by is not None or not _gone(path):
                continue
            # Asked after the folder was read: a volume dropped meanwhile shows here.
            if not _on_its_volume(self._staging_root):
                continue
            current.folder_left(int(now))
            self._tunnels.save(current)
            held.pop(media_id, None)
            log.info("tunnel.folder_left", tunnel_id=current.id, staging_path=current.staging_path)

    def _dropped(self, now: float) -> list[StagedFolder]:
        """The staged films and shows no tunnel carries and that are still, while nothing may be moving one.

        A folder a medium was reclassified into is never one of them.

        A folder an ended tunnel holds, now gone, is released first. The folders are read
        before the tunnels and the quiet after them: a folder a worker moved while they were read is
        then either on its tunnel's row, or the worker still runs. A folder is still when its
        footprint has not changed for the settle, timed from the tick that first read it: the first
        tick that sees it only notes it, and a changed footprint starts over. What a filing left, unchanged
        since, is still at the first tick.

        Args:
            now: The tick's epoch.

        Returns:
            Them; none while a worker, a pipeline-lane writer or a resolve may be moving a folder.
        """
        folders = self._folders.staged_folders()
        open_on, held, left, cut_short, filed_at = self._holders()
        if not self._quiet():
            return []
        # A step cut short may have renamed the folder others were left on: it is not known to be gone.
        renamed = {one.staging_path for one in cut_short}
        held = {media_id: one for media_id, one in held.items() if one.staging_path not in renamed}
        left = [one for one in left if one.staging_path not in renamed]
        marks = interrupted_marks(cut_short)
        media_ids = [staging_media_id(folder.path, self._staging_root) for folder in folders]
        self._release_gone(held, left, set(media_ids), now)
        # Read after the folders: a reclassification records before it moves.
        records = self._tunnels.reclassifications()
        skipped = open_on | held.keys() | reclassified_places(records, self._staging_root)
        seen: dict[str, tuple[Footprint, float]] = {}
        still: list[StagedFolder] = []
        for folder, media_id in zip(folders, media_ids, strict=True):
            if media_id in skipped or not folder.is_medium:
                continue
            here = Path(self._staging_root) / folder.path
            if any(bears(here, mark) for mark in marks) or holds_marked(here, tuple(marks)):
                continue  # the medium of a journey cut short, where its step put it: not a new one
            if media_id in filed_at and self._untouched(folder.path, filed_at[media_id]):
                still.append(folder)
                continue
            current = self._footprint_of(folder.path)
            last = self._footprints.get(media_id)
            if last is None or last[0] != current:
                seen[media_id] = (current, now)  # first read, or moved since: the settle starts here
                continue
            seen[media_id] = last
            if current is not None and now - last[1] >= self._settle_s:
                still.append(folder)
        # Only the folders read this tick are kept: one that went and came back is new again.
        self._footprints = seen
        return still

    def _torrent_tunnel(self, torrent: TorrentItem, now: float) -> Tunnel:
        """The tunnel of a torrent just arrived.

        Args:
            torrent: The torrent.
            now: The tick's epoch.

        Returns:
            A queued tunnel on its hash; its choice date the grab's for an engine grab, the client's
            add date for a direct add (DESIGN § 2.8); the acquisition that grabbed it and its follow,
            none for a direct add (row 100: its card names that acquisition, never the owner's add).
        """
        at = int(now)
        chosen_at = self._grabs.of_torrent(torrent.hash)
        if chosen_at is None and torrent.added_on is not None:
            chosen_at = int(torrent.added_on.timestamp())
        grabbed_for = self._links.acquisition_of(torrent.hash)
        return Tunnel(
            id=self._new_id(),
            created_at=at,
            updated_at=at,
            info_hash=torrent.hash,
            wanted_id=grabbed_for.wanted_id if grabbed_for is not None else None,
            followed_id=grabbed_for.followed_id if grabbed_for is not None else None,
            release_name=torrent.name,
            chosen_at=chosen_at,
        )

    def _folder_tunnel(self, folder: StagedFolder, now: float) -> Tunnel:
        """The tunnel of a folder dropped in the staging by hand.

        Args:
            folder: The folder.
            now: The tick's epoch.

        Returns:
            A queued tunnel on the folder, with no torrent; dated only by a grab tracked in it.
        """
        at = int(now)
        return Tunnel(
            id=self._new_id(),
            created_at=at,
            updated_at=at,
            info_hash=folder.info_hash,
            wanted_id=folder.wanted_id,
            kind=folder.kind,
            release_name=PurePath(folder.path).name,
            staging_path=folder.path,
            chosen_at=self._grabs.of_folder(folder.path),
        )

    def _open(self, tunnel: Tunnel, trigger: RunTrigger) -> TunnelId:
        """Store the tunnel and ask its start, in one transaction.

        Args:
            tunnel: The new tunnel.
            trigger: What the ask comes from.

        Returns:
            Its id.

        Raises:
            AppForbidden: The instance refuses the ask.
        """
        asked = self._service.start(self._actor(), tunnel, trigger=trigger)
        log.info(
            "tunnel.arrived",
            tunnel_id=tunnel.id,
            uid=asked.uid,
            info_hash=tunnel.info_hash,
            staging_path=tunnel.staging_path,
        )
        return tunnel.id


class StagingTree:
    """The staging's folders, read from the configured staging directories (a ``StagedFolderFacts``).

    Each first-level folder of the film and show directories is a medium. Those of the ingest directory and of the
    « other » one are listed too, for the tunnels that already stand on them, and are no medium
    (:attr:`~personalscraper.app.tunnels.read_model.StagedFolder.is_medium`). Loose files, hidden folders, folders
    holding nothing but junk and the parked categories' folders (e-books, audio, apps) are not listed.
    """

    def __init__(self, config: Config) -> None:
        """Hold the configuration; the staging is read at each call.

        Args:
            config: Loaded configuration.
        """
        self._config = config

    def staged_folders(self) -> Sequence[StagedFolder]:
        """Read the staging's folders.

        Returns:
            Them, category by category, by name, a film's kind and a show's « series » said by its
            directory, and by no other; none when the staging is unreadable.
        """
        from personalscraper.conf.staging import staging_path  # noqa: PLC0415
        from personalscraper.text_utils import JUNK_FILE_NAMES  # noqa: PLC0415

        folders: list[StagedFolder] = []
        for entry in self._config.staging_dirs:
            if entry.file_type in _PARKED_FILE_TYPES:
                continue
            category = staging_path(self._config, entry)
            try:
                children = sorted(child for child in category.iterdir() if child.is_dir())
            except OSError:
                continue
            kind = TunnelKind.MOVIE if entry.file_type == FileType.MOVIE.value else None
            series = entry.file_type == FileType.TVSHOW.value
            for child in children:
                if child.name.startswith(".") or not _holds_content(child, JUNK_FILE_NAMES):
                    continue
                folders.append(StagedFolder(str(child), kind=kind, series=series))
        return folders

    def parked_folders(self, now: float | None = None) -> Sequence[ParkedFolder]:
        """Read the films the sorter parked and that are still beside their place (row 694).

        A parked film whose place is free is put back by the next crash-recovery sweep and is not said.
        One whose place is taken stays until a hand answers it. A replacement at work parks the old film
        for the time of its move: a folder parked less than :data:`_PARKED_GRACE_S` ago is not said yet.

        Args:
            now: The instant to read the grace against, epoch seconds; the clock's when ``None``.

        Returns:
            Them, directory by directory, by name; none for a directory that cannot be read. A parked
            folder whose age or whose place cannot be read is said: unknown is never silence.
        """
        from personalscraper.conf.staging import staging_path  # noqa: PLC0415
        from personalscraper.dispatch.crash_recovery import (  # noqa: PLC0415
            LEGACY_REPLACE_BACKUP_SUFFIX,
            SORT_PARKED_PREFIX,
        )

        instant = time.time() if now is None else now
        parked: list[ParkedFolder] = []
        for entry in self._config.staging_dirs:
            if entry.file_type != FileType.MOVIE.value:
                continue
            category = staging_path(self._config, entry)
            try:
                children = sorted(child for child in category.iterdir() if child.is_dir())
            except OSError:
                continue
            for child in children:
                if child.name.startswith(SORT_PARKED_PREFIX):
                    name = child.name.removeprefix(SORT_PARKED_PREFIX)
                elif child.name.endswith(LEGACY_REPLACE_BACKUP_SUFFIX):
                    name = child.name.removesuffix(LEGACY_REPLACE_BACKUP_SUFFIX)
                else:
                    continue
                if name and _left_parked(child, category / name, instant):
                    parked.append(ParkedFolder(str(child), name))
        return parked


def _left_parked(parked: Path, place: Path, instant: float) -> bool:
    """Whether a parked film is left for a hand: its place is taken, and no replacement is at work on it.

    Args:
        parked: The parked folder.
        place: The place it was parked from.
        instant: The instant its age is read against, epoch seconds.

    Returns:
        False when its place is free (the sweep puts it back) or when it was parked less than
        :data:`_PARKED_GRACE_S` ago; True otherwise, and when either cannot be read.
    """
    try:
        if not (place.exists() or place.is_symlink()):
            return False
        return instant - parked.lstat().st_ctime >= _PARKED_GRACE_S
    except OSError:
        return True


def _holds_content(folder: Path, junk: frozenset[str]) -> bool:
    """Whether a folder holds a file other than junk, anywhere in its tree.

    Args:
        folder: The folder.
        junk: The file names that are not content (``.DS_Store``…).

    Returns:
        True at the first real file; True too when the tree cannot be read (a folder never vanishes
        on an I/O error).
    """
    try:
        return any(path.is_file() and path.name not in junk for path in folder.rglob("*"))
    except OSError:
        return True
