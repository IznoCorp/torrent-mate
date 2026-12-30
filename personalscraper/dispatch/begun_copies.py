"""The copy of a new medium that was cut: taken up on the disk it was begun on, else removed once the medium is filed.

A dispatch picks the disk with the most room at that moment, and a copy's stage is on the disk picked then. Another
disk picked by the next attempt started the copy over, and the stage stayed for good on the first, up to a whole film.

THE PROOF IS THE COPY'S OWN RECORD (:mod:`personalscraper.dispatch.copy_hold`): written before the copy, it gives the
size, the date and the inode of each file it is made from. A stage is a medium's when the videos recorded are that
medium's own files; nothing is ever read from its name. Without a record, or with one video that is not known to be
filed, the stage stays, counted among what System says was left behind.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path, PurePath
from typing import TYPE_CHECKING, Final

from personalscraper.conf import resolver
from personalscraper.conf.sandbox_guard import SandboxGuardError, assert_within_sandbox
from personalscraper.core.dispatch_marks import COPY_RECORD_PREFIX, DISPATCH_TMP_PREFIX
from personalscraper.core.media_types import VIDEO_EXTENSIONS
from personalscraper.dispatch._transfer import dir_size_gb, force_rmtree
from personalscraper.dispatch.commit_record import held_by_commits, spelled
from personalscraper.dispatch.copy_hold import files_copied, forget_ended_copy, recorded_stage
from personalscraper.dispatch.crash_recovery import dispatch_tmp_dir
from personalscraper.dispatch.disk_scanner import get_disk_status
from personalscraper.indexer.destructive_journal import FAILED_PREFIX, INTENT_PREFIX, OP_DELETE
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.conf.models.config import Config
    from personalscraper.conf.models.disks import DiskConfig
    from personalscraper.core.destruction_port import DestructionPort

__all__ = ["begun_on", "drop_ended_records", "drop_filed_copies", "videos_of"]

log = get_logger("dispatcher.begun")

#: The actor and the detail of the journal's rows.
_ACTOR: Final = "dispatch"
_DETAIL: Final = "copy cut short, its medium filed since on another disk:"


def videos_of(files: Mapping[str, list[int]]) -> frozenset[str]:
    """Name the videos of a listing by what the disk knows them by.

    Args:
        files: Each file's size, date and inode, by relative path (``copy_hold.files_copied``).

    Returns:
        Each video's inode, size and date in one word, as a journey keeps those it brought.
    """
    return frozenset(
        f"{inode}:{size}:{modified}"
        for rel, (size, modified, inode) in files.items()
        if PurePath(rel).suffix.lstrip(".").lower() in VIDEO_EXTENSIONS
    )


def begun_on(
    config: Config, src: Path, category_id: str, free_gb: Mapping[str, float], needed_gb: float
) -> tuple[DiskConfig, float] | None:
    """Find the disk an earlier attempt had begun to copy a new medium onto.

    Args:
        config: The configuration.
        src: The staged medium.
        category_id: Its category.
        free_gb: The free space of each disk by its id, ``0.0`` for one that is not mounted.
        needed_gb: The free space a disk needs to be picked, what is copied there counted in.

    Returns:
        The disk and what is copied there already, in GB, which is room this medium has; the one that holds the most of
        it when there are several, one that has the room before any other. ``None`` when no disk holds a copy proven to
        be made from these files. The disk may lack the room: the caller asks, and tells its wait what is there.
    """
    found: list[tuple[bool, float, DiskConfig]] = []
    for disk in config.disks_accepting(category_id):
        stage = dispatch_tmp_dir(resolver.folder_for(config, disk, category_id) / src.name)
        if not free_gb.get(disk.id) or not stage.is_dir():
            continue
        with recorded_stage(stage) as files:
            if files is None or not videos_of(files) or not videos_of(files) <= videos_of(files_copied(src)):
                continue
        copied = dir_size_gb(stage)
        found.append((free_gb[disk.id] + copied >= needed_gb, copied, disk))
    if not found:
        return None
    _, copied, disk = max(found, key=lambda one: one[:2])
    log.info("dispatch.copy_begun_here", item=src.name, disk=disk.id, copied_gb=round(copied, 2))
    return disk, copied


def drop_filed_copies(
    config: Config, filed: Callable[[frozenset[str]], bool], destruction: DestructionPort | None
) -> int:
    """Remove the stages of the copies cut short whose medium is filed: every video recorded is one that was.

    One that a commit not over places its files from stays, whatever is filed: it may hold the only copy left.

    Args:
        config: The configuration, which names the disks; one that is not mounted is left for a later filing.
        filed: Says whether every one of these videos, by what the disk knew them by in the staging, is filed.
        destruction: The destructive journal, each removal told before and after; ``None`` removes nothing.

    Returns:
        How many went.
    """
    removed = 0
    for disk in config.disks if destruction is not None else ():
        if not get_disk_status(disk).is_mounted:
            continue
        try:
            stages = [one for one in disk.path.iterdir() if one.name.startswith(DISPATCH_TMP_PREFIX) and one.is_dir()]
        except OSError as exc:
            log.warning("dispatch.begun_copies_unread", disk=disk.id, error=str(exc))
            continue
        for stage in stages:
            # Held while it goes: nobody begins to write it meanwhile, and one being written is not judged.
            with recorded_stage(stage) as files:
                videos = videos_of(files or {})
                # Read under its hold: a filing that began to place it since has written it down first.
                held = spelled(str(stage)) in held_by_commits(config.paths.data_dir)
                if held or not videos or not filed(videos):
                    log.info("dispatch.begun_copy_kept", path=str(stage), recorded=files is not None)
                    continue
                assert destruction is not None
                removed += _drop(config, stage, destruction)
    return removed


def drop_ended_records(config: Config) -> None:
    """Remove the records of the copies that are over: no process writes them, and their stage is gone.

    A copy removes its own; one stays when an rsync still lived as its copy was brought to its end, when its medium was
    never filed again, or from an earlier version. A few hundred bytes, which nothing reads again.

    Args:
        config: The configuration, which names the disks; one that is not mounted is left for a later filing.
    """
    for disk in config.disks:
        if not get_disk_status(disk).is_mounted:
            continue
        try:
            records = [one for one in disk.path.iterdir() if one.name.startswith(COPY_RECORD_PREFIX)]
        except OSError as exc:
            log.warning("dispatch.copy_records_unread", disk=disk.id, error=str(exc))
            continue
        for record in records:
            forget_ended_copy(record)


def _drop(config: Config, stage: Path, destruction: DestructionPort) -> bool:
    """Remove one stage, journaled before and after.

    Args:
        config: The configuration, for a sandbox's guard.
        stage: The stage, held.
        destruction: The destructive journal.

    Returns:
        Whether it went.
    """
    detail = f"{_DETAIL} {stage.name}"
    try:
        assert_within_sandbox(config, stage)
        destruction.record(op=OP_DELETE, path=stage, actor=_ACTOR, detail=f"{INTENT_PREFIX}{detail}")
        force_rmtree(stage)
    except (OSError, SandboxGuardError) as exc:
        log.warning("dispatch.begun_copy_left", path=str(stage), error=str(exc))
        destruction.record(op=OP_DELETE, path=stage, actor=_ACTOR, detail=f"{FAILED_PREFIX}{detail}")
        return False
    destruction.record(op=OP_DELETE, path=stage, actor=_ACTOR, detail=detail)
    log.info("dispatch.begun_copy_removed", path=str(stage))
    return True
