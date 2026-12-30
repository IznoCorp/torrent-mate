"""Give a filed medium's subtitles the names Plex reads: beside their video, with their language.

A subtitle filed before its release's folders were read is still in ``Subs/``, where Plex attaches nothing, or beside
its video under a name that says no language, which Plex shows as « Unknown » and never chooses by itself. The scrape
names a staged one right; this is the same reading over the library
(:func:`~personalscraper.scraper._loose_subtitles.plan_filed_subtitles`), proposed first and carried out on a person's
word.

NEVER BY ITSELF, AND NEVER ANYTHING BUT A SUBTITLE'S NAME. No video is touched, nothing is written over, nothing is
deleted (a folder left empty is removed, being empty). A torrent may seed from these very files, and one renamed no
longer seeds: while its seeding is owed such a file keeps its name, and so does one whose seeding cannot be read.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path, PurePath
from typing import Final, Protocol

from personalscraper.conf.ids import TV_CATEGORY_IDS
from personalscraper.conf.models.config import Config
from personalscraper.conf.sandbox_guard import SandboxGuardError, assert_all_within_sandbox
from personalscraper.core.delete_permit import ALLOW, FilingBreak, ObligationsUnreadable, PermitDecision
from personalscraper.core.destruction_port import DestructionPort
from personalscraper.core.sqlite import SqliteLockError, is_mounted
from personalscraper.core.unread import Unread, UnreadReason
from personalscraper.indexer.destructive_journal import FAILED_PREFIX, INTENT_PREFIX, OP_MOVE
from personalscraper.indexer.scanner._modes._item_stage import _category_dirs_on_disk
from personalscraper.lock import library_folder_lock
from personalscraper.logger import get_logger
from personalscraper.scraper._film_subtitles import _move_together
from personalscraper.scraper._loose_subtitles import PlannedSubtitle, plan_filed_subtitles, remove_emptied

__all__ = ["MediumNames", "NotNamed", "SeedingReader", "SubtitleName", "SubtitleNames", "name_filed_subtitles"]

log = get_logger("maintenance.subtitle_names")

_ACTOR: Final = "subtitle-names"


class NotNamed(StrEnum):
    """Why a subtitle keeps the name it has."""

    SEEDED = "seeded"
    SEEDING_UNKNOWN = "seeding_unknown"
    BUSY = "busy"
    REFUSED = "refused"
    OWNER_UNKNOWN = "owner_unknown"
    LANGUAGE_UNKNOWN = "language_unknown"


class SeedingReader(Protocol):
    """What the seeding of a folder says: the deletion authority's two questions."""

    def may_delete(self, path: Path) -> PermitDecision:
        """Whether nothing under a folder is owed its seeding.

        Args:
            path: The folder.
        """
        ...

    def filing_break(self, path: Path, destroyed: Sequence[Path] | None = None) -> FilingBreak:
        """What taking some of its files away would break of that seeding.

        Args:
            path: The folder.
            destroyed: The files.
        """
        ...


@dataclass(frozen=True)
class SubtitleName:
    """One subtitle, and the name it takes.

    Attributes:
        former: Where it is, below its medium's folder, by its first file.
        name: The name it takes, likewise; ``None`` for one that has none to take.
        kept: Why it keeps the one it has; ``None`` for one named, or to be named.
        silent: Its new name says no language: it could not be told.
    """

    former: str
    name: str | None
    kept: NotNamed | None = None
    silent: bool = False


@dataclass
class MediumNames:
    """What becomes of one medium's subtitles.

    Attributes:
        folder: Its folder.
        names: Its subtitles that have a name to take, then those left as they are.
    """

    folder: Path
    names: list[SubtitleName] = field(default_factory=list)

    @property
    def written(self) -> bool:
        """Whether one of them was, or would be, named.

        Returns:
            Whether it is.
        """
        return any(one.kept is None for one in self.names)


@dataclass
class SubtitleNames:
    """What a pass over the library found, and did.

    Attributes:
        media: The media with a subtitle to name, or left as it is.
        looked_at: How many media were read whole.
        unread: What could not be read.
    """

    media: list[MediumNames] = field(default_factory=list)
    looked_at: int = 0
    unread: list[Unread] = field(default_factory=list)

    def count(self, *, kept: bool) -> int:
        """How many subtitles take a name, or keep theirs.

        Args:
            kept: Count those that keep theirs.

        Returns:
            The count.
        """
        return sum((one.kept is not None) is kept for medium in self.media for one in medium.names)


def _media_of(config: Config, unread: list[Unread]) -> Iterator[tuple[Path, bool]]:
    """Every media folder of every disk, and whether it is a show's.

    Args:
        config: The configuration.
        unread: Receives the disks and folders that could not be listed.

    Yields:
        Them, a disk after another.
    """
    for disk in config.disks:
        if not is_mounted(disk.path):
            unread.append(Unread(disk.id, UnreadReason.DISK_NOT_MOUNTED))
            continue
        try:
            categories = _category_dirs_on_disk(config, disk)
        except OSError as exc:
            log.warning("subtitle_names.unlisted", path=str(disk.path), error=str(exc))
            unread.append(Unread(disk.id, UnreadReason.FOLDER))
            continue
        for category, listing in categories:
            # Each on its own: one that cannot be listed hides none of the others.
            try:
                folders = sorted(one for one in listing.iterdir() if not one.name.startswith("."))
            except OSError as exc:
                log.warning("subtitle_names.unlisted", path=str(listing), error=str(exc))
                unread.append(Unread(str(PurePath(disk.id, listing.name)), UnreadReason.FOLDER))
                continue
            for folder in folders:
                try:
                    if not folder.is_dir():
                        continue
                except OSError as exc:
                    log.warning("subtitle_names.unlisted", path=str(folder), error=str(exc))
                    unread.append(Unread(folder.name, UnreadReason.FOLDER))
                    continue
                yield folder, category in TV_CATEGORY_IDS


def _kept_by_seeding(folder: Path, files: Sequence[Path], seeding: SeedingReader | None) -> NotNamed | None:
    """Why the seeding of a folder keeps a subtitle under its name.

    Args:
        folder: The medium's folder.
        files: The subtitle's files.
        seeding: The deletion authority; ``None`` when it could not be built.

    Returns:
        ``None`` when nothing owed seeds from these files; what is not known keeps them.
    """
    if seeding is None:
        return NotNamed.SEEDING_UNKNOWN
    try:
        if seeding.may_delete(folder) is ALLOW:
            return None
    except ObligationsUnreadable as exc:
        log.warning("subtitle_names.seeding_unread", path=str(folder), error=str(exc))
        return NotNamed.SEEDING_UNKNOWN
    broken = seeding.filing_break(folder, files)
    if broken is FilingBreak.NONE:
        return None
    return NotNamed.SEEDING_UNKNOWN if broken is FilingBreak.UNREADABLE else NotNamed.SEEDED


def _name(folder: Path, planned: PlannedSubtitle, journal: DestructionPort, run_uid: str | None) -> NotNamed | None:
    """Give one subtitle its name, traced before and after.

    Args:
        folder: The medium's folder.
        planned: The subtitle and its name.
        journal: The destructive journal, which answered just before.
        run_uid: The run.

    Returns:
        ``None`` once named; else why it keeps its name, every file where it was.
    """
    first = planned.files[0]
    detail = f"subtitle named {planned.stem}{first.suffix.lower()}"
    journal.record(op=OP_MOVE, path=first, actor=_ACTOR, detail=INTENT_PREFIX + detail, run_uid=run_uid)
    try:
        _move_together(list(planned.files), planned.folder, planned.stem)
    except OSError as exc:
        log.warning("subtitle_names.refused", source=str(first), dest=planned.stem, error=str(exc))
        journal.record(op=OP_MOVE, path=first, actor=_ACTOR, detail=FAILED_PREFIX + detail, run_uid=run_uid)
        return NotNamed.REFUSED
    journal.record(op=OP_MOVE, path=first, actor=_ACTOR, detail=detail, run_uid=run_uid)
    log.info("subtitle_names.named", source=str(first), dest=planned.stem)
    remove_emptied(folder, first.parent)
    return None


def _entry(folder: Path, planned: PlannedSubtitle, kept: NotNamed | None) -> SubtitleName:
    """What is remembered of a subtitle that has a name to take.

    Args:
        folder: The medium's folder.
        planned: The subtitle and its name.
        kept: Why it keeps its own.

    Returns:
        It.
    """
    first = planned.files[0]
    new = planned.folder / f"{planned.stem}{first.suffix.lower()}"
    return SubtitleName(str(first.relative_to(folder)), str(new.relative_to(folder)), kept, planned.silent)


def name_filed_subtitles(
    config: Config,
    *,
    apply: bool,
    seeding: SeedingReader | None,
    journal: DestructionPort,
    on_named: Callable[[Path], None],
    run_uid: str | None = None,
) -> SubtitleNames:
    """Find the filed subtitles Plex does not attach, or whose language it cannot tell, and name them.

    Args:
        config: The configuration.
        apply: Give the names; the default only proposes them.
        seeding: The deletion authority; ``None`` names nothing, its seeding being unknown.
        journal: The destructive journal, asked before each medium: silent, nothing is renamed.
        on_named: Called with each folder a subtitle was named in, once the folder is free again.
        run_uid: The run, for the journal.

    Returns:
        What was found and done, medium by medium.
    """
    found = SubtitleNames()
    for folder, is_show in _media_of(config, found.unread):
        plan = plan_filed_subtitles(folder, is_show=is_show)
        medium = MediumNames(folder)
        if not apply:
            medium.names = [_entry(folder, one, _kept_by_seeding(folder, one.files, seeding)) for one in plan.planned]
        elif plan.planned:
            try:
                assert_all_within_sandbox(config, folder)
                with library_folder_lock(folder, config.paths.data_dir, timeout=0):
                    # Read again now that nothing else writes there: a correction may have renamed the video meanwhile.
                    plan = plan_filed_subtitles(folder, is_show=is_show)
                    for one in plan.planned:
                        kept = _kept_by_seeding(folder, one.files, seeding)
                        if kept is None and not journal.reachable():
                            kept = NotNamed.REFUSED
                        medium.names.append(_entry(folder, one, kept or _name(folder, one, journal, run_uid)))
            except SqliteLockError:
                medium.names = [_entry(folder, one, NotNamed.BUSY) for one in plan.planned]
            except SandboxGuardError as exc:
                log.error("subtitle_names.outside_sandbox", path=str(folder), error=str(exc))
                medium.names = [_entry(folder, one, NotNamed.REFUSED) for one in plan.planned]
        medium.names += [SubtitleName(one, None, NotNamed.OWNER_UNKNOWN) for one in plan.left]
        medium.names += [SubtitleName(one, None, NotNamed.LANGUAGE_UNKNOWN) for one in plan.silent]
        # What was not read is said by its medium's name: a path of the server's tells nobody which it is.
        found.unread += [Unread(str(PurePath(folder.name, one)), UnreadReason.FOLDER) for one in plan.unread]
        found.looked_at += not plan.unread
        if medium.names:
            found.media.append(medium)
        if apply and medium.written:
            on_named(folder)
    return found
