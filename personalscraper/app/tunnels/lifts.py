"""The lift watch: one probe per external cause, and the tunnels it lifts resumed (K4b DESIGN § 2.5, BK2).

The supervisor calls :meth:`LiftWatch.tick` each watcher cycle while ``pipeline.tunnels.enabled``.
It reads the tunnels blocked on an external cause (``resumes`` auto), groups them by cause, and
probes each cause ONCE whatever the number of tunnels it holds (NE-DOIT-PAS-8: never one probe per
tunnel):

- a service — the torrent client, Plex, each tracker, each metadata provider — answering;
- each volume a missing content lives on, mounted;
- the room in the staging and on the disks, read once for every tunnel waiting on room, each
  tunnel's need then taken from what is left, the longest blocked first. The need is the one in
  force now — the floors the reading carries, the release's size the block recorded — never the
  figure the block recorded when it was set: a floor put back would otherwise never lift it;
- the live ratio of every torrent waiting on its floor, read in one call, each held against the
  floor in force now for its tracker (the tracker's own, else the global one — O-15 A), never the
  threshold the block recorded; a torrent the read no longer finds
  left the client, and its tunnel is resumed for its ingest to close it (DESIGN § 2.6).

A block waiting on a judgement before its medium reached the staging (a ``step_error`` at the ingest)
holds a torrent nothing else looks at: a direct add has no wanted row for the acquisition's sweep to
close it by, and no ingest runs until a person resumes it. When the watch is handed the closures
(``vanish``), it reads once per cycle which of those torrents the client still holds, whatever their
category, and hands each one gone to them: closed ``torrent_removed``, or ``done`` when the library
owns its medium (DESIGN § 2.6) — never resumed, its judgement never made for it. A read that fails
closes none.

A lifted cause resumes every tunnel it holds, and none another cause holds: each resume asks a
``TunnelJob(resume)`` through :class:`~personalscraper.app.tunnels.service.TunnelService`, which
moves the block among the tunnel's lifted ones (``tunnel_block``) with its ``resumed_at`` — only
when the tunnel still holds the very block that was probed (``TunnelService.lift``). A probe
that fails keeps its blocks; a block whose details name nothing to probe is kept, never resumed
blind. A block waiting on a judgement (``resumes`` hand) is never probed, save one: a video cut in the
download, whose size may be right again without anybody.

A block waiting on a judgement about a folder (a decision on the staged folder, a Plex match on the filed one)
is never run again by itself: when the folder left a mounted volume (a staging purged, a medium deleted from the
library) nothing is left to judge, and the watch closes the tunnel ``files_absent`` (``gone``). It closes the same way
a Plex check that waits for a Plex that does not answer: nothing is left to check, whenever Plex comes back.

Each cycle also asks the run of the tunnels waiting inside their Plex check (DESIGN § 2.11), through
``TunnelService.recheck``, which asks nothing while a request of the tunnel is open, and of those waiting inside
their scrape for the sheet of the staged folder they join, once nothing is left to wait for.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from functools import partial
from typing import Final, Protocol

from personalscraper.app.tunnels.blocks import waits_for_its_size
from personalscraper.app.tunnels.closures import carries_its_medium, held_folder
from personalscraper.app.tunnels.disk_waits import names_library_disks
from personalscraper.app.tunnels.model import BlockReason, Resumes, Tunnel, TunnelId
from personalscraper.conf.resolver import room_needed_gb
from personalscraper.core import ApiError
from personalscraper.core.outages import OUTAGES
from personalscraper.logger import get_logger

__all__ = ["BlockedTunnels", "LiftProbes", "LiftWatch", "SpaceReading"]

log = get_logger("app.tunnels.lifts")

#: How many reads of the client in a row must not list a torrent before its hand-blocked tunnel is
#: ended for it: one read is not a removal (row 928).
ABSENT_READS: Final = 2

_GIB: Final = 1024**3

#: The services a block may wait on, and the detail that names which one (``None``: there is one).
_SERVICES: Final[Mapping[BlockReason, str | None]] = {
    BlockReason.CLIENT_UNREACHABLE: None,
    BlockReason.PLEX_UNREACHABLE: None,
    BlockReason.TRACKER_UNREACHABLE: "tracker",
    BlockReason.PROVIDER_UNREACHABLE: "provider",
}

#: The causes the one space reading answers.
_ROOM: Final = frozenset({BlockReason.INSUFFICIENT_SPACE, BlockReason.LIBRARY_FULL})


@dataclass(frozen=True)
class SpaceReading:
    """The room in the staging and on the disks, read once per cycle.

    Attributes:
        staging_free_bytes: The ingest disk's free bytes.
        disk_free_gb: Each library disk's free GB, an unmounted one at ``0``.
        category_disks: The disks each category may be filed on.
        min_free_disk_gb: The library disks' floor now in force (``thresholds.min_free_space_disk_gb``);
            ``None`` when the reading names none, and a block then keeps the need it recorded.
        min_free_staging_gb: The staging's floor now in force (``thresholds.min_free_space_staging_gb``);
            ``None`` likewise.
    """

    staging_free_bytes: int
    disk_free_gb: Mapping[str, float] = field(default_factory=dict)
    category_disks: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    min_free_disk_gb: float | None = None
    min_free_staging_gb: float | None = None


class LiftProbes(Protocol):
    """The probes of the external causes; each call is ONE probe of the world."""

    def answering(self, reason: BlockReason, subject: str | None) -> bool:
        """Say whether a service answers.

        Args:
            reason: The cause, naming the kind of service (client, Plex, tracker, provider).
            subject: Which tracker or provider; ``None`` for the client and Plex.

        Returns:
            Whether it answers.
        """
        ...

    def mounted(self, volume: str) -> bool:
        """Say whether a volume is mounted.

        Args:
            volume: The volume (``/Volumes/<name>``).

        Returns:
            Whether it is.
        """
        ...

    def receives(self, disk: str) -> bool:
        """Say whether a library disk can be read and written.

        Args:
            disk: The disk's id.

        Returns:
            Whether it can; ``True`` for a disk no longer configured, which nothing waits for.
        """
        ...

    def space(self) -> SpaceReading:
        """Read the room in the staging and on the disks.

        Returns:
            The reading.
        """
        ...

    def ratios(self, hashes: frozenset[str]) -> Mapping[str, float]:
        """Read the live ratio of some torrents, in one call.

        Args:
            hashes: The torrents.

        Returns:
            The ratio of each one the client holds; one it holds no longer is left out.
        """
        ...

    def held(self, hashes: frozenset[str]) -> frozenset[str]:
        """Read which of some torrents the client still holds, whatever their category, in one call.

        Args:
            hashes: The torrents.

        Returns:
            Those it holds; one it holds no longer is left out.
        """
        ...

    def whole(self, info_hash: str) -> bool:
        """Say whether the videos of a torrent have on the disk the sizes the client gives them.

        Args:
            info_hash: The torrent.

        Returns:
            Whether they do; ``False`` too for a torrent the client does not hold.
        """
        ...

    def ratio_floor(self, tracker: str | None) -> float | None:
        """Read the ratio floor now in force for a torrent of a tracker (a read of the config, no call out).

        Args:
            tracker: The tracker the block named; ``None`` for a torrent under no tracker's own floor.

        Returns:
            The floor; ``None`` when the probes name none, and the block then keeps the one it recorded.
        """
        ...


class BlockedTunnels(Protocol):
    """Where the blocked tunnels are read (``TunnelRepository``)."""

    def blocked_on_their_own(self) -> list[Tunnel]:
        """Read the tunnels blocked with ``resumes`` auto.

        Returns:
            The tunnels, the longest blocked first.
        """
        ...

    def waiting_on_plex(self) -> list[Tunnel]:
        """Read the tunnels waiting inside their Plex check.

        Returns:
            The tunnels, the longest waiting first.
        """
        ...

    def waiting_on_sheet(self) -> list[Tunnel]:
        """Read the tunnels waiting inside their scrape for the sheet of the staged folder they join.

        Returns:
            The tunnels, the longest waiting first.
        """
        ...

    def blocked_by_hand(self) -> list[Tunnel]:
        """Read the tunnels blocked on a judgement (``resumes`` hand).

        Returns:
            The tunnels, the longest blocked first.
        """
        ...


class LiftWatch:
    """Probes each external cause once per cycle and resumes the tunnels the lifted ones held."""

    def __init__(
        self,
        tunnels: BlockedTunnels,
        *,
        resume: Callable[[Tunnel], object | None],
        recheck: Callable[[Tunnel], object | None] | None = None,
        vanish: Callable[[Tunnel], object] | None = None,
        gone: Callable[[Tunnel], object] | None = None,
        sweep: Callable[[], object] | None = None,
        sheet_settled: Callable[[Tunnel], bool] | None = None,
    ) -> None:
        """Hold where the blocked tunnels are read and how one is resumed.

        Args:
            tunnels: The blocked tunnels.
            resume: Resumes one tunnel on the block it was read with, ``None`` when it no longer
                holds that block: ``TunnelService.lift`` as the system.
            recheck: Asks one waiting tunnel's run: ``TunnelService.recheck`` as the system;
                ``None`` asks none.
            vanish: Ends one tunnel blocked by hand whose torrent left the client:
                ``VanishedTunnels.torrent_removed`` with the library's ownership; ``None`` reads no
                such torrent.
            gone: Closes one tunnel blocked by hand whose folder left a mounted volume
                (``VanishedTunnels.folder_gone``); ``None`` reads no such folder.
            sweep: Supersedes the decisions pending on a folder that is gone
                (``DecisionWriter.mark_superseded_orphans``); ``None`` sweeps none.
            sheet_settled: Whether one tunnel waiting for another folder's sheet has nothing left to wait for
                (:func:`~personalscraper.app.tunnels.first_folder.sheet_settled`); ``None`` asks none of them.
        """
        self._tunnels = tunnels
        self._resume = resume
        self._recheck = recheck
        self._vanish = vanish
        self._gone = gone
        self._sweep = sweep
        self._sheet_settled = sheet_settled
        # How many reads of the client in a row did not list a hand-blocked tunnel's torrent.
        self._absent_reads: dict[TunnelId, int] = {}

    def tick(self, probes: LiftProbes, now: int) -> list[TunnelId]:
        """Probe each cause once and resume every tunnel a lifted cause held.

        Args:
            probes: The probes.
            now: The cycle's time, epoch seconds.

        Returns:
            The tunnels resumed, in the order they were.
        """
        by_reason: dict[BlockReason, list[Tunnel]] = defaultdict(list)
        for tunnel in self._tunnels.blocked_on_their_own():
            if tunnel.block_reason is not None and tunnel.resumes is Resumes.AUTO:
                by_reason[tunnel.block_reason].append(tunnel)
        lifted: list[Tunnel] = []
        for reason, key in _SERVICES.items():
            for subject, held in _by_subject(by_reason.get(reason, []), key).items():
                if _probed(reason, subject, partial(probes.answering, reason, subject)) is True:
                    lifted += held
        lifted += _by_disk(by_reason.get(BlockReason.CONTENT_MISSING, []), probes)
        lifted += _by_ratio(by_reason.get(BlockReason.RATIO_BELOW_THRESHOLD, []), probes)
        lifted += [
            one
            for one in self._tunnels.blocked_by_hand()
            if one.info_hash is not None
            and waits_for_its_size(one)
            and _probed(BlockReason.STEP_ERROR, one.info_hash, partial(probes.whole, one.info_hash)) is True
        ]
        lifted += _by_room([t for r in _ROOM for t in by_reason.get(r, [])], probes)
        resumed: list[TunnelId] = []
        for tunnel in lifted:
            if self._resumed(tunnel, now):
                resumed.append(tunnel.id)
        self._end_vanished(probes)
        self._end_gone()
        self._sweep_decisions()
        self._recheck_waiting()
        return resumed

    def _end_vanished(self, probes: LiftProbes) -> None:
        """Hand each tunnel blocked by hand before its staging, its torrent gone from the client, to its end.

        One read of the client for all of them; a read that fails ends none, and one end refused is
        logged while the others go on. A torrent is gone once :data:`ABSENT_READS` reads in a row did
        not list it (row 928): one read of a client that has just restarted, or that answers a partial
        list, is not the torrent's removal, and the tunnel it would end is one a person has to judge.

        Args:
            probes: The probes.
        """
        if self._vanish is None:
            return
        waiting = [
            tunnel for tunnel in self._tunnels.blocked_by_hand() if tunnel.info_hash and not carries_its_medium(tunnel)
        ]
        if not waiting:
            self._absent_reads.clear()
            return
        hashes = frozenset(tunnel.info_hash for tunnel in waiting if tunnel.info_hash)
        held = _probed(None, len(hashes), lambda: probes.held(hashes))
        if held is None:
            # Not a read: the streak of every tunnel starts again.
            self._absent_reads.clear()
            return
        streaks = self._absent_reads
        self._absent_reads = {
            tunnel.id: streaks.get(tunnel.id, 0) + 1 for tunnel in waiting if tunnel.info_hash not in held
        }
        for tunnel in waiting:
            if self._absent_reads.get(tunnel.id, 0) < ABSENT_READS:
                continue
            del self._absent_reads[tunnel.id]
            log.info("tunnel.hand_block_torrent_gone", tunnel_id=tunnel.id, info_hash=tunnel.info_hash)
            try:
                self._vanish(tunnel)
            except Exception:  # one tunnel moved meanwhile: the others gone are still ended
                log.warning("tunnel.vanish_failed", tunnel_id=tunnel.id, exc_info=True)

    def _end_gone(self) -> None:
        """Close each tunnel blocked on a folder that is gone; a refusal is logged, the others go on.

        One whose Plex check waits for a Plex that does not answer is read too: its cause may not lift for long.
        """
        if self._gone is None:
            return
        for tunnel in (*self._tunnels.blocked_by_hand(), *self._tunnels.blocked_on_their_own()):
            if held_folder(tunnel) is None:
                continue
            try:
                self._gone(tunnel)
            except Exception:  # one tunnel moved meanwhile: the others gone are still closed
                log.warning("tunnel.folder_gone_failed", tunnel_id=tunnel.id, exc_info=True)

    def _sweep_decisions(self) -> None:
        """Supersede the decisions pending on a folder gone, which only a scrape swept: none is run for a folder gone.

        A failure is logged and leaves the cycle whole.
        """
        if self._sweep is None:
            return
        try:
            self._sweep()
        except Exception:  # the queue is the scraper's: a locked one is swept at the next cycle
            log.warning("tunnel.decision_sweep_failed", exc_info=True)

    def _recheck_waiting(self) -> None:
        """Ask the run of each tunnel waiting inside its Plex check, or for a sheet now settled.

        A refusal is logged, the others go on.
        """
        if self._recheck is None:
            return
        on_sheet = [] if self._sheet_settled is None else self._tunnels.waiting_on_sheet()
        for tunnel in (*self._tunnels.waiting_on_plex(), *on_sheet):
            try:
                if tunnel in on_sheet and self._sheet_settled is not None and not self._sheet_settled(tunnel):
                    continue  # its run would only find the sheet missing again
                self._recheck(tunnel)
            except Exception:  # one tunnel moved or refused meanwhile: the others are asked
                log.warning("tunnel.recheck_failed", tunnel_id=tunnel.id, exc_info=True)

    def _resumed(self, tunnel: Tunnel, now: int) -> bool:
        """Resume one tunnel whose cause lifted; a refusal is logged and the others go on.

        Args:
            tunnel: The tunnel, as read before the probes.
            now: The cycle's time.

        Returns:
            Whether it was resumed.
        """
        try:
            asked = self._resume(tunnel)
        except Exception:  # one tunnel ended or refused meanwhile: the others of its cause resume
            log.warning("tunnel.lift_resume_failed", tunnel_id=tunnel.id, reason=tunnel.block_reason, exc_info=True)
            return False
        if asked is None:  # its block changed since the read: the probe proved nothing of the new one
            return False
        log.info(
            "tunnel.lifted",
            tunnel_id=tunnel.id,
            reason=tunnel.block_reason,
            blocked_for_s=None if tunnel.blocked_since is None else now - tunnel.blocked_since,
        )
        return True


def _probed[T](reason: BlockReason | None, subject: object, probe: Callable[[], T]) -> T | None:
    """Run one probe; one that raises reads nothing, so the blocks it would lift are kept.

    Args:
        reason: The cause probed, for the log.
        subject: What of it, for the log.
        probe: The probe.

    Returns:
        What it read; ``None`` when it raised.
    """
    try:
        return probe()
    except Exception as exc:  # a probe that fails proves nothing lifted
        # The client's own silence is one outage for all its readers; whatever else failed keeps its traceback.
        if not (isinstance(exc, ApiError) and OUTAGES.silent(str(exc.provider), exc)):
            log.warning("tunnel.lift_probe_failed", reason=reason, subject=subject, exc_info=True, error=str(exc))
        return None


def _by_disk(tunnels: list[Tunnel], probes: LiftProbes) -> list[Tunnel]:
    """Probe once each library disk, and each volume, that some journeys wait for.

    Args:
        tunnels: The tunnels blocked ``content_missing``.
        probes: The probes.

    Returns:
        Those whose disk is back.
    """
    lifted: list[Tunnel] = []
    on_library = [tunnel for tunnel in tunnels if names_library_disks(tunnel.block_details)]
    for disks, held in _by_subject(on_library, "disk").items():
        names = names_library_disks(held[0].block_details)
        if _probed(BlockReason.CONTENT_MISSING, disks, partial(_all_receive, probes, names)):
            lifted += held
    elsewhere = [tunnel for tunnel in tunnels if not names_library_disks(tunnel.block_details)]
    for volume, held in _by_subject(elsewhere, "volume").items():
        if volume is not None and _probed(BlockReason.CONTENT_MISSING, volume, partial(probes.mounted, volume)):
            lifted += held
    return lifted


def _all_receive(probes: LiftProbes, disks: list[str]) -> bool:
    """Say whether every one of some library disks can receive a filing.

    Args:
        probes: The probes.
        disks: The disks' ids.

    Returns:
        Whether all can.
    """
    return all(probes.receives(disk) for disk in disks)


def _by_subject(tunnels: list[Tunnel], key: str | None) -> dict[str | None, list[Tunnel]]:
    """Group one cause's tunnels by what of it they wait on (a service, a volume), each probed once.

    A tunnel whose details do not name that subject is left out: nothing to probe, it is kept.

    Args:
        tunnels: The tunnels of one cause.
        key: The detail that names the subject; ``None`` when the cause has one subject.

    Returns:
        The tunnels by subject; the one subject ``None`` when *key* is ``None``.
    """
    by_subject: dict[str | None, list[Tunnel]] = defaultdict(list)
    for tunnel in tunnels:
        if key is None:
            by_subject[None].append(tunnel)
            continue
        subject = tunnel.block_details.get(key)
        if not isinstance(subject, str):
            log.warning("tunnel.lift_subject_missing", tunnel_id=tunnel.id, reason=tunnel.block_reason, key=key)
            continue
        by_subject[subject].append(tunnel)
    return by_subject


def _by_ratio(tunnels: list[Tunnel], probes: LiftProbes) -> list[Tunnel]:
    """Read every waiting torrent's ratio in one call; each lifts at its own threshold.

    A torrent the read no longer finds left the client: nothing to wait for any more, its tunnel is
    resumed and its ingest closes it (``torrent_removed``, or ``done`` when the library owns its
    medium — DESIGN § 2.6).

    Args:
        tunnels: The tunnels waiting on their ratio.
        probes: The probes.

    Returns:
        The tunnels whose ratio reached the floor now in force for their tracker, or whose torrent
        left the client.
    """
    waiting = [t for t in tunnels if t.info_hash is not None and _number(t.block_details.get("threshold")) is not None]
    if not waiting:
        return []
    hashes = frozenset(t.info_hash for t in waiting if t.info_hash is not None)
    ratios = _probed(BlockReason.RATIO_BELOW_THRESHOLD, len(hashes), lambda: probes.ratios(hashes))
    if ratios is None:
        return []
    lifted: list[Tunnel] = []
    for tunnel in waiting:
        ratio = ratios.get(tunnel.info_hash or "")
        if ratio is None:
            log.info("tunnel.lift_torrent_gone", tunnel_id=tunnel.id, info_hash=tunnel.info_hash)
            lifted.append(tunnel)
            continue
        tracker = tunnel.block_details.get("tracker")
        threshold = probes.ratio_floor(tracker if isinstance(tracker, str) else None)
        if threshold is None:  # the probes name no floor: the one recorded at block time
            threshold = _number(tunnel.block_details.get("threshold"))
        if threshold is not None and ratio >= threshold:
            lifted.append(tunnel)
    return lifted


def _by_room(tunnels: list[Tunnel], probes: LiftProbes) -> list[Tunnel]:
    """Read the room once; each tunnel lifts if what is left holds its need, which is then taken.

    Args:
        tunnels: The tunnels waiting on room in the staging or the library.
        probes: The probes.

    Returns:
        The tunnels the room holds, the longest blocked first.
    """
    if not tunnels:
        return []
    reading = _probed(BlockReason.INSUFFICIENT_SPACE, "space", probes.space)
    if reading is None:
        return []
    staging_left = reading.staging_free_bytes
    disks_left = dict(reading.disk_free_gb)
    lifted: list[Tunnel] = []
    for tunnel in sorted(tunnels, key=lambda t: t.blocked_since or 0):
        details = tunnel.block_details
        if tunnel.block_reason is BlockReason.INSUFFICIENT_SPACE:
            # A clone on the staging's volume takes ``required_bytes`` (0), not the content's size.
            need = _number(details.get("required_bytes"))
            if need is None:
                need = _number(details.get("size_bytes"))
            floor = (
                reading.min_free_staging_gb
                if reading.min_free_staging_gb is not None
                else _number(details.get("min_free_gb"))
            )
            if need is not None and floor is not None and staging_left - need >= floor * _GIB:
                staging_left -= int(need)
                lifted.append(tunnel)
            continue
        disk = _library_disk(details, reading, disks_left)
        if disk is not None:
            disks_left[disk] -= _number(details.get("size_gb")) or 0.0
            lifted.append(tunnel)
    return lifted


def _library_disk(details: Mapping[str, object], reading: SpaceReading, disks_left: Mapping[str, float]) -> str | None:
    """The disk with the room a ``library_full`` block needs, if one has it.

    Args:
        details: The block's details: the ``size_gb`` and the ``needed_gb`` it recorded, and the
            ``disk`` or the ``category``.
        reading: The space reading (the disks each category may be filed on, the floor now in force).
        disks_left: Each disk's room, what earlier lifts took already taken.

    Returns:
        The named disk when it has the room; else the disk of the category with the most room, when
        it has it; ``None`` when none has it, or no need can be worked out.
    """
    needed = _library_need(details, reading)
    if needed is None:
        return None
    disk = details.get("disk")
    if isinstance(disk, str):
        candidates: tuple[str, ...] = (disk,)
    else:
        category = details.get("category")
        candidates = reading.category_disks.get(category, ()) if isinstance(category, str) else ()
    copied = {details.get("copied_disk"): _number(details.get("copied_gb")) or 0.0}
    room = {one: disks_left.get(one, 0.0) + copied.get(one, 0.0) for one in candidates}
    best = max(candidates, key=lambda one: room[one], default=None)
    if best is None or room[best] < needed:
        return None
    return best


def _library_need(details: Mapping[str, object], reading: SpaceReading) -> float | None:
    """The room a ``library_full`` block needs now: dispatch's own rule on today's floor.

    The block's ``needed_gb`` is what dispatch needed WHEN IT BLOCKED, with the floor of that moment;
    it stays on the block as its details, but the lift asks again with the floor in force now and the
    release's size, as dispatch will when the tunnel resumes.

    Args:
        details: The block's details (``size_gb``, ``needed_gb``).
        reading: The space reading (the floor now in force).

    Returns:
        What :func:`~personalscraper.conf.resolver.room_needed_gb` asks; the recorded need when the
        reading names no floor or the block no size; ``None`` when there is none either.
    """
    floor = reading.min_free_disk_gb
    size = _number(details.get("size_gb"))
    if floor is None or size is None:
        return _number(details.get("needed_gb"))
    return room_needed_gb(floor, size)


def _number(value: object) -> float | None:
    """Read a detail that must be a number.

    Args:
        value: The detail.

    Returns:
        The number, or ``None``.
    """
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)
