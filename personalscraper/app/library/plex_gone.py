"""What left the disks leaves Plex too: told once at the deletion, then again until Plex lists it no more.

A deletion never waits on Plex, and Plex may keep what is gone: its trash is kept while a disk is away
(:class:`~personalscraper.app.library.deletion.TrashKept`), it may not answer, or the process may stop on the way. So
each folder deleted is written down before Plex is told, and dropped only when Plex, asked, lists nothing under it. The
hourly ``owed-retry`` job tells again whatever is left, and once a day looks among the journaled deletions for one that
nobody wrote down.
"""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Final

from personalscraper.app.errors import AppUnavailable
from personalscraper.app.library.category_folders import CategoryFolders
from personalscraper.app.library.deletion import PlexSteps, TrashKept, follow_up_plex
from personalscraper.app.library.listing import open_reader
from personalscraper.app.owed.model import TAKEN_EARLY_S
from personalscraper.app.store.plex_gone_repository import PlexGoneRow
from personalscraper.conf.environment import is_sandboxed
from personalscraper.core.listed_absent import absence
from personalscraper.core.path_forms import fold_text
from personalscraper.dispatch.disk_scanner import get_disk_status
from personalscraper.indexer.destructive_journal import folders_deleted_since
from personalscraper.indexer.library_view import MEDIA_FOLDER_DEPTH
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.api.plex import PlexClient, PlexSection
    from personalscraper.app.store.store import AppStore
    from personalscraper.conf.models.config import Config
    from personalscraper.conf.models.disks import DiskConfig
    from personalscraper.indexer.library_view import LibraryIndex

__all__ = ["TOLD_FOR_A_DAY", "PlexGone", "PlexKeeps"]

log = get_logger("app.library.plex_gone")

_HOUR_S: Final = 3600.0
_DAY_S: Final = 24 * _HOUR_S
#: The waits after each time Plex was told and kept listing; the last repeats for ever.
_WAITS_S: Final = (_HOUR_S, 3 * _HOUR_S, 6 * _HOUR_S, 12 * _HOUR_S, _DAY_S)
#: How many times Plex was told once about a day of those waits went by.
TOLD_FOR_A_DAY: Final = len(_WAITS_S)
#: How long the deletion itself has to tell Plex before the retry takes its row up.
_TOLD_WITHIN_S: Final = 10 * 60.0
#: How long Plex is given to take out what its emptied trash held.
_TRASH_WAIT_S: Final = 10.0
#: What begins the name each disk's daily look is remembered under, beside those of what is owed.
_LOOK: Final = "plex_gone"


class PlexKeeps(StrEnum):
    """Why Plex still lists what is gone."""

    LOCATION_MISSING = "location_missing"
    """A folder of its section is missing: its trash is kept, a disk away would look the same."""
    DISK_UNMOUNTED = "disk_unmounted"
    """A disk is not mounted: its trash is kept."""
    NOT_OWN_SECTION = "not_own_section"
    """The section is another environment's too: its trash is not this one's to empty."""
    UNANSWERED = "unanswered"
    """Plex did not answer."""
    STILL_LISTED = "still_listed"
    """It accepted everything and lists it all the same."""


_KEPT: Final = {
    TrashKept.LOCATION_MISSING: PlexKeeps.LOCATION_MISSING,
    TrashKept.DISK_UNMOUNTED: PlexKeeps.DISK_UNMOUNTED,
    TrashKept.NOT_OWN_SECTION: PlexKeeps.NOT_OWN_SECTION,
}


@dataclass(frozen=True)
class PlexGone:
    """Tells Plex what left the disks, over the environment's store.

    Attributes:
        plex: The Plex client.
        index: The library: which disks it knows unmounted, and what a missing category held.
        store: ``app.db``, where what Plex may still list is kept; ``None`` keeps nothing.
        config: The disks, whose category folders are made again, and marked while Plex scans one left empty;
            ``None`` does neither.
        sleep: Pauses for a number of seconds.
        monotonic: Monotonic seconds.
        clock: The epoch clock.
    """

    plex: PlexClient
    index: LibraryIndex
    store: AppStore | None = None
    config: Config | None = None
    sleep: Callable[[float], None] = time.sleep
    monotonic: Callable[[], float] = time.monotonic
    clock: Callable[[], float] = time.time

    def owe(self, gone: Sequence[Path]) -> None:
        """Write down what just left the disks, before Plex is told.

        A store that refuses costs the memory of it alone: the deletion is done, and the daily look finds it.

        Args:
            gone: The folders, or the files.
        """
        if self.store is None:
            return
        now = self.clock()
        try:
            for path in gone:
                self.store.plex_gone.save(PlexGoneRow(path, now, None, 0, now + _TOLD_WITHIN_S))
        except Exception:  # never the deletion's failure: the folders are gone, and the journal names them
            log.warning("app.library.plex_gone_not_kept", exc_info=True)

    def tell(
        self, gone: Sequence[Path], *, clean_bundles: bool = True, started: float | None = None
    ) -> dict[Path, PlexSteps]:
        """Tell Plex, then ask it whether it still lists each.

        Args:
            gone: The folders, or the files, that left the disks.
            clean_bundles: Whether the server's bundles are cleaned too; never in a sandbox, which shares prod's server.
            started: When the pass that tells it began, from which the next time is counted; now, for a deletion.

        Returns:
            Each one's section steps.
        """
        steps = follow_up_plex(
            self.plex,
            gone,
            folders=self._folders(),
            disk_unmounted=self.disk_unmounted(),
            section_away=self.section_away,
            clean_bundles=clean_bundles and not is_sandboxed(),
            own_sections_only=is_sandboxed(),
            sleep=self.sleep,
            clock=self.monotonic,
        )
        if self.store is None:
            return steps
        try:
            rows = {row.path: row for row in self.store.plex_gone.rows()}
            deadline = self.monotonic() + _TRASH_WAIT_S
            for path in gone:
                if (row := rows.get(path)) is not None:
                    self._settle(row, steps[path], deadline, started)
        except Exception:  # what is written stands: the retry takes it up
            log.warning("app.library.plex_gone_not_settled", exc_info=True)
        return steps

    def run(self, started: float | None = None) -> dict[str, int]:
        """Tell Plex again what it may still list and whose time has come.

        Args:
            started: When the pass began, its other work included; now, when it is not said.

        Returns:
            How many it was told again, and how many it still lists; with them, how many disks the daily look could not
            read whole, when there are some. Nothing when nothing is kept.
        """
        if (folders := self._folders()) is not None:
            folders.sweep()
        if self.store is None:
            return {}
        started = self.clock() if started is None else started
        unread = self._look()
        now = self.clock()
        listed: list[Path] = []
        for row in self.store.plex_gone.rows():
            if row.back:
                # Filed again since: what Plex lists there is the library's.
                self.store.plex_gone.forget(row.path)
                continue
            # One no answer was had about may still be the deletion's to tell: it is not taken early.
            if row.next_try - (TAKEN_EARLY_S if row.cause is not None else 0.0) > now:
                continue
            answer = self.plex.lists_under(row.path)
            if answer is None:
                self._again(row, PlexKeeps.UNANSWERED, started)
            elif answer:
                listed.append(row.path)
            else:
                self.store.plex_gone.forget(row.path)
                log.info("app.library.plex_gone_done", path=str(row.path), attempts=row.attempts)
        if listed:
            self.tell(listed, started=started)
        counts = {"plex_told_again": len(listed), "plex_still_lists": len(self.store.plex_gone.rows())}
        return counts | ({"plex_disks_unread": unread} if unread else {})

    def _folders(self) -> CategoryFolders | None:
        """The category folders of the disks, ``None`` without a configuration."""
        return None if self.config is None else CategoryFolders(self.config, self.index, clock=self.clock)

    def disk_unmounted(self) -> bool:
        """Whether a disk the index knows is not mounted.

        Returns:
            ``True`` when one is; the index unreadable counts as one (the trash kept).
        """
        try:
            with open_reader(self.index) as reader:
                return reader.any_disk_unmounted()
        except (sqlite3.Error, AppUnavailable) as exc:
            log.warning("app.library.delete_disks_unreadable", error=type(exc).__name__)
            return True

    def section_away(self, section: PlexSection) -> bool:
        """Whether a configured disk of a section is not mounted, asked of the disk itself.

        The index's flag is as old as the last scan: a disk unplugged since leaves its folders behind, and Plex's
        trash would be emptied of a whole library that is only away.

        Args:
            section: The section.

        Returns:
            ``True`` when a disk holding one of its locations is not mounted, or cannot be read.
        """
        if self.config is None:
            return False
        locations = [fold_text(location.rstrip("/")) + "/" for location in section.locations]
        return any(
            not get_disk_status(disk).is_mounted
            for disk in self.config.disks
            if any(one.startswith(fold_text(str(disk.path).rstrip("/")) + "/") for one in locations)
        )

    def _settle(self, row: PlexGoneRow, steps: PlexSteps, deadline: float, started: float | None) -> None:
        """Drop what Plex lists no more, and say of the rest why it does.

        Args:
            row: What left the disks.
            steps: What Plex was asked.
            deadline: Until when an emptied trash may still be taking it out, monotonic.
            started: When the pass began; ``None`` for now.
        """
        assert self.store is not None  # its callers read the row there
        listed = self.plex.lists_under(row.path)
        while listed and steps.trash_emptied and self.monotonic() < deadline:
            self.sleep(1.0)
            listed = self.plex.lists_under(row.path)
        if listed is False:
            self.store.plex_gone.forget(row.path)
            log.info("app.library.plex_gone_done", path=str(row.path), attempts=row.attempts + 1)
            return
        if steps.trash_kept is not None:
            cause = _KEPT[steps.trash_kept]
        else:
            cause = PlexKeeps.STILL_LISTED if listed and steps.trash_emptied else PlexKeeps.UNANSWERED
        self._again(row, cause, started)

    def _again(self, row: PlexGoneRow, cause: PlexKeeps, started: float | None) -> None:
        """Put the next time Plex is told.

        Args:
            row: What it still lists.
            cause: Why.
            started: When the pass began, from which the wait is counted; ``None`` for now.
        """
        assert self.store is not None  # its callers read the row there
        wait = _WAITS_S[min(row.attempts, len(_WAITS_S) - 1)]
        since = self.clock() if started is None else started
        self.store.plex_gone.save(replace(row, cause=cause.value, attempts=row.attempts + 1, next_try=since + wait))
        log.warning("app.library.plex_still_lists", path=str(row.path), cause=cause.value, attempts=row.attempts + 1)

    def _look(self) -> int:
        """Once a day and a disk, write down each journaled deletion Plex still lists and nobody wrote down.

        A disk's first look reads the whole journal, the next ones what it gained since. It is noted as looked at only
        once everything deleted from it was judged: a disk away, a folder no listing answers for, a Plex or a journal
        that does not answer leave it to the next pass, which reads from the same moment.

        Returns:
            How many disks could not be read whole.
        """
        if self.store is None or self.config is None:
            return 0
        now = self.clock()
        looked = {disk.id: self.store.owed.looked_at(f"{_LOOK}:{disk.id}") for disk in self.config.disks}
        due = [disk for disk in self.config.disks if (last := looked[disk.id]) is None or now - last >= _DAY_S]
        if not due:
            return 0
        since = {disk.id: 0.0 if (last := looked[disk.id]) is None else last - _DAY_S for disk in due}
        try:
            deleted = folders_deleted_since(self.config.app_db_path, min(since.values()))
        except (OSError, sqlite3.Error) as exc:
            log.warning("app.library.plex_gone_journal_unread", error=type(exc).__name__)
            return len(due)
        known = {row.path for row in self.store.plex_gone.rows()}
        unread = 0
        for disk in due:
            if self._looked_in(disk, {p: at for p, at in deleted.items() if p not in known and at >= since[disk.id]}):
                self.store.owed.looked(f"{_LOOK}:{disk.id}", now)
            else:
                unread += 1
                log.warning("app.library.plex_gone_disk_unread", disk=disk.id)
        return unread

    def _looked_in(self, disk: DiskConfig, deleted: Mapping[Path, float]) -> bool:
        """Write down what was deleted from one disk and Plex still lists.

        A folder is only looked for when a listing of its mounted disk shows it absent.

        Args:
            disk: The disk.
            deleted: The deletions nobody wrote down, on any disk.

        Returns:
            Whether every one of this disk's could be judged.
        """
        assert self.store is not None  # its caller reads the rows there
        its = {
            path: gone_at
            for path, gone_at in deleted.items()
            if len(path.parents) > MEDIA_FOLDER_DEPTH and path.parents[MEDIA_FOLDER_DEPTH - 1] == disk.path
        }
        if not its:
            return True
        if not get_disk_status(disk).is_mounted:
            return False
        whole = True
        for path, gone_at in its.items():
            gone = absence(path, disk.path)
            if gone is None:
                whole = False
            elif gone:
                answer = self.plex.lists_under(path)
                if answer is None:
                    return False  # Plex does not answer: nothing more is asked of it in this pass
                if answer:
                    self.store.plex_gone.save(PlexGoneRow(path, gone_at, None, 0, self.clock()))
                    log.info("app.library.plex_gone_found", path=str(path))
        return whole
