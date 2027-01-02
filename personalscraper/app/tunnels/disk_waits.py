"""A filing stopped by the state of a disk: what it waits on, and how often it may start again.

A filing that did not end is a judgement a person lifts, unless the state of a disk explains it: a library disk
that is absent, that cannot be listed or that is mounted read-only, one that has no room left, or the staging's
own disk gone. The journey then waits for that disk by its name, and the lift watch
(:mod:`personalscraper.app.tunnels.lifts`) resumes it once the disk is back.

THE RULE FOR A DISK THE FILING HAS NO REASON TO TOUCH: a medium found on a disk that is read is filed there,
whatever other disk is absent. A medium found on no disk read waits as long as one configured disk cannot be read,
whatever its category: it may be held there, and filed elsewhere it would be filed twice.

A COPY THAT FAILS IS NOT TRIED WITHOUT END: after :data:`MAX_FAILED_COPIES` copies of one journey failed in a row on
the state of a disk, the next failure is a person's to look at. A wait during which nothing was copied is not
counted.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Final

from personalscraper.app.tunnels.blocks import RungBlocked, RungRefused, volume_of
from personalscraper.app.tunnels.model import BlockDetails, BlockReason, Rung, Tunnel
from personalscraper.conf.resolver import room_needed_gb
from personalscraper.core import disk_space
from personalscraper.core.run_history_port import RunErrorCode
from personalscraper.core.sqlite import is_mounted
from personalscraper.logger import get_logger
from personalscraper.reports.reasons import StepReason, StepReasonCode

if TYPE_CHECKING:
    from personalscraper.conf.models.config import Config
    from personalscraper.conf.models.disks import DiskConfig
    from personalscraper.dispatch._types import DispatchResult

__all__ = ["MAX_FAILED_COPIES", "library_away", "library_wait", "names_library_disks", "staging_wait"]

log = get_logger("app.tunnels.disk_waits")

#: How many copies of one journey may fail in a row on the state of a disk before it waits for a person.
MAX_FAILED_COPIES: Final = 3

#: The detail counting the copies that failed in a row, carried from a block to the next.
_FAILED_COPIES: Final = "failed_copies"

#: The action of a filing whose copy was begun and failed.
_COPY_FAILED: Final = "error"

#: What separates the disks a block names: a disk's id holds none.
_SEPARATOR: Final = ", "

_GIB: Final = 1024**3

#: The two causes a block of this module gives.
_DISK_REASONS: Final = frozenset({BlockReason.CONTENT_MISSING, BlockReason.LIBRARY_FULL})


def library_wait(
    config: Config, tunnel: Tunnel, staged: Path, result: DispatchResult, category: str | None
) -> RungRefused | None:
    """Say what a medium not filed waits on, when the state of a library disk explains it.

    Args:
        config: The configuration, for the disks and their floor.
        tunnel: The tunnel, inside its filing.
        staged: Its staged folder.
        result: What the dispatch answered, not filed.
        category: The medium's category.

    Returns:
        The block on the disk; the refusal of a journey whose copies failed too often in a row; ``None`` when no
        library disk explains the result, the staging's own disk being gone included (:func:`staging_wait`).
    """
    from personalscraper.dispatch.disk_scanner import disk_fault  # noqa: PLC0415 — the engine is reached lazily

    if not staged.exists():
        return None
    copied = result.action == _COPY_FAILED
    said = result.step_reason.code if result.step_reason is not None else None
    unread_codes = (StepReasonCode.DISPATCH_EXISTING_COPY_UNKNOWN, StepReasonCode.DISPATCH_DISK_NOT_CONNECTED)
    if result.step_reason is not None and said in unread_codes:
        # The disks the dispatch could not read, no other: a disk that takes no write is read, and explains nothing.
        unread = str(result.step_reason.params["disk"]).split(_SEPARATOR)
        suspects = [disk for disk in config.disks if disk.id in unread]
    elif copied or said is StepReasonCode.DISPATCH_FOLDER_UNLISTED:
        suspects = [disk for disk in config.disks if disk.id == result.disk]
    else:
        return None
    faults = {disk.id: fault for disk in suspects if (fault := disk_fault(disk)) is not None}
    why = f"dispatch {result.action}: {result.reason}"
    if faults:
        # Disks in different states are waited on one state after the other: one sentence says one state.
        state = next(iter(faults.values()))
        names = _SEPARATOR.join(disk for disk, fault in faults.items() if fault is state)
        details: BlockDetails = {"disk": names, "disk_state": state.value}
        return _counted(tunnel, staged, BlockReason.CONTENT_MISSING, details, names, copied, why)
    if copied and suspects:
        room = _lack_of_room(config, suspects[0], staged, result.destination)
        if room is not None:
            in_place = result.destination is not None and result.destination.exists()
            details = {**room, "disk": suspects[0].id if in_place else None, "category": category}
            return _counted(tunnel, staged, BlockReason.LIBRARY_FULL, details, suspects[0].id, copied, why)
    return None


def library_away(config: Config, folder: Path, mounted: Callable[[str], bool]) -> RungBlocked | None:
    """Say that the disk of a folder already filed into is away, when it is: its filing waits to be finished.

    Args:
        config: The configuration, for the disks.
        folder: The library folder.
        mounted: Tells whether a volume is mounted, for a folder no configured disk holds.

    Returns:
        The block on that disk; ``None`` when it can be read and written.
    """
    from personalscraper.dispatch.disk_scanner import disk_fault  # noqa: PLC0415 — the engine is reached lazily

    for disk in config.disks:
        if folder.is_relative_to(disk.path):
            fault = disk_fault(disk)
            if fault is None:
                return None
            return RungBlocked(
                BlockReason.CONTENT_MISSING,
                {"disk": disk.id, "disk_state": fault.value},
                f"the disk of a filing cut short is {fault.value}: {disk.id}",
            )
    volume = volume_of(str(folder))
    if volume is None or mounted(volume):
        return None
    return RungBlocked(
        BlockReason.CONTENT_MISSING,
        {"path": str(folder), "volume": volume},
        f"the destination's volume is not mounted: {volume}",
    )


def staging_wait(tunnel: Tunnel, rung: Rung, raised: Exception) -> RungBlocked | None:
    """Say that a step failed because the disk of its staged medium is gone, when it is.

    Args:
        tunnel: The tunnel, inside the rung.
        rung: The rung whose step failed.
        raised: What the step raised.

    Returns:
        The block on that disk; ``None`` when it is there, the medium is not in the staging, or too many steps
        failed on it in a row.
    """
    if tunnel.staging_path is None or tunnel.filed:
        return None
    volume = volume_of(tunnel.staging_path)
    if volume is None or is_mounted(volume):
        return None
    failed = _failed_before(tunnel, rung) + 1
    if failed > MAX_FAILED_COPIES:
        return None
    return RungBlocked(
        BlockReason.CONTENT_MISSING,
        {"path": tunnel.staging_path, "volume": volume, _FAILED_COPIES: failed},
        f"the medium's volume is not mounted: {volume} ({raised})",
    )


def names_library_disks(details: BlockDetails) -> list[str]:
    """The library disks a ``content_missing`` block waits on.

    Args:
        details: The block's details.

    Returns:
        Their ids; empty for a block on a volume, which it names by its mount point.
    """
    disks = details.get("disk")
    return disks.split(_SEPARATOR) if isinstance(disks, str) and "volume" not in details else []


def _counted(
    tunnel: Tunnel, staged: Path, reason: BlockReason, details: BlockDetails, disk: str, copied: bool, why: str
) -> RungRefused:
    """Block on a disk, or refuse once too many copies failed in a row.

    Args:
        tunnel: The tunnel, inside its filing.
        staged: Its staged folder.
        reason: The block's cause.
        details: Its details.
        disk: The disk, for the refusal's words.
        copied: Whether a copy was begun.
        why: The dispatch's own line.

    Returns:
        The block, or the refusal.
    """
    failed = _failed_before(tunnel, Rung.DISPATCH) + (1 if copied else 0)
    if copied and failed > MAX_FAILED_COPIES:
        log.warning("tunnel.disk_fails_again", tunnel_id=tunnel.id, disk=disk, failed=failed)
        return RungRefused(
            f"{why} (disk {disk}: {failed} copies failed in a row)",
            code=RunErrorCode.DISPATCH_REFUSED,
            params={"action": _COPY_FAILED, "reason": why},
            step_reason=StepReason(
                StepReasonCode.DISPATCH_DISK_FAILING, {"name": staged.name, "disk": disk, "count": failed}
            ),
        )
    return RungBlocked(reason, {**details, _FAILED_COPIES: failed}, why)


def _failed_before(tunnel: Tunnel, rung: Rung) -> int:
    """How many copies failed in a row before this one, as the last block lifted on the rung says.

    A person who relaunches a journey stopped by hand starts the count again.

    Args:
        tunnel: The tunnel.
        rung: The rung.

    Returns:
        The count, 0 when the rung was not resumed from a wait on a disk.
    """
    last = tunnel.blocks[-1] if tunnel.blocks else None
    if last is None or last.rung is not rung or last.reason not in _DISK_REASONS:
        return 0
    failed = last.details.get(_FAILED_COPIES)
    return failed if isinstance(failed, int) else 0


def copied_on(disk: str | None, copied_gb: float) -> BlockDetails:
    """The details by which a wait for room keeps what is copied already, for its lift to count it as the filing does.

    Args:
        disk: The disk's id.
        copied_gb: What is copied there, in GB.

    Returns:
        Them; none when nothing is.
    """
    return {"copied_gb": copied_gb, "copied_disk": disk} if copied_gb and disk is not None else {}


def _lack_of_room(config: Config, disk: DiskConfig, staged: Path, destination: Path | None) -> BlockDetails | None:
    """The room a failed copy lacks on its disk now, by the filing's own rule.

    Args:
        config: The configuration, for the disks' floor.
        disk: The disk.
        staged: The staged folder.
        destination: The library folder it was copied to: what is there already is room it has.

    Returns:
        The sizes a ``library_full`` block names; ``None`` when the disk has the room, or cannot be read.
    """
    from personalscraper.dispatch import copied_already_gb, folder_size_gb  # noqa: PLC0415 — the engine is reached lazily

    try:
        free_gb = disk_space.free_for_filing(disk.path) / _GIB
    except OSError:
        return None
    size_gb = folder_size_gb(staged)
    needed_gb = room_needed_gb(config.thresholds.min_free_space_disk_gb, size_gb)
    copied_gb = copied_already_gb(destination) if destination is not None else 0.0
    if free_gb + copied_gb >= needed_gb:
        return None
    return {"size_gb": size_gb, "needed_gb": needed_gb, **copied_on(disk.id, copied_gb)}
