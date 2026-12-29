"""What left the disks leaves Plex too: told once at the deletion, then again until Plex lists it no more.

A deletion never waits on Plex, and Plex may keep what is gone: its trash is kept while a disk is away
(:class:`~personalscraper.app.library.deletion.TrashKept`), it may not answer, or the process may stop on the way. So
each folder deleted is written down before Plex is told, and dropped only when Plex, asked, lists nothing under it. The
hourly ``owed-retry`` job tells again whatever is left, and once a day looks among the journaled deletions for one that
nobody wrote down.
"""

from __future__ import annotations

import os
import sqlite3
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Final

from personalscraper.app.errors import AppUnavailable
from personalscraper.app.library.category_folders import restore_category_folders
from personalscraper.app.library.deletion import PlexSteps, TrashKept, follow_up_plex
from personalscraper.app.library.listing import open_reader
from personalscraper.app.store.plex_gone_repository import PlexGoneRow
from personalscraper.conf.environment import is_sandboxed
from personalscraper.core.listed_absent import listed_absent
from personalscraper.dispatch.disk_scanner import get_disk_status
from personalscraper.indexer.destructive_journal import folders_deleted_since
from personalscraper.indexer.library_view import MEDIA_FOLDER_DEPTH
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.api.plex import PlexClient
    from personalscraper.app.store.store import AppStore
    from personalscraper.conf.models.config import Config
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
#: The name the daily look is remembered under, beside those of what is owed.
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
        config: The disks, whose category folders are made again; ``None`` makes none.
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

    def tell(self, gone: Sequence[Path], *, clean_bundles: bool = True) -> dict[Path, PlexSteps]:
        """Tell Plex, then ask it whether it still lists each.

        Args:
            gone: The folders, or the files, that left the disks.
            clean_bundles: Whether the server's bundles are cleaned too; never in a sandbox, which shares prod's server.

        Returns:
            Each one's section steps.
        """
        config = self.config
        steps = follow_up_plex(
            self.plex,
            gone,
            restore=None if config is None else lambda section: restore_category_folders(config, self.index, section),
            disk_unmounted=self.disk_unmounted(),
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
                    self._settle(row, steps[path], deadline)
        except Exception:  # what is written stands: the retry takes it up
            log.warning("app.library.plex_gone_not_settled", exc_info=True)
        return steps

    def run(self) -> dict[str, int]:
        """Tell Plex again what it may still list and whose time has come.

        Returns:
            How many it was told again, and how many it still lists; nothing when nothing is kept.
        """
        if self.store is None:
            return {}
        self._look()
        now = self.clock()
        due = [row for row in self.store.plex_gone.rows() if row.next_try <= now]
        listed: list[Path] = []
        for row in due:
            if os.path.lexists(row.path):
                # Filed again since: what Plex lists there is the library's.
                self.store.plex_gone.forget(row.path)
                continue
            answer = self.plex.lists_under(row.path)
            if answer is None:
                self._again(row, PlexKeeps.UNANSWERED)
            elif answer:
                listed.append(row.path)
            else:
                self.store.plex_gone.forget(row.path)
                log.info("app.library.plex_gone_done", path=str(row.path), attempts=row.attempts)
        if listed:
            self.tell(listed)
        return {"plex_told_again": len(listed), "plex_still_lists": len(self.store.plex_gone.rows())}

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

    def _settle(self, row: PlexGoneRow, steps: PlexSteps, deadline: float) -> None:
        """Drop what Plex lists no more, and say of the rest why it does.

        Args:
            row: What left the disks.
            steps: What Plex was asked.
            deadline: Until when an emptied trash may still be taking it out, monotonic.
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
        self._again(row, cause)

    def _again(self, row: PlexGoneRow, cause: PlexKeeps) -> None:
        """Put the next time Plex is told.

        Args:
            row: What it still lists.
            cause: Why.
        """
        assert self.store is not None  # its callers read the row there
        wait = _WAITS_S[min(row.attempts, len(_WAITS_S) - 1)]
        self.store.plex_gone.save(
            replace(row, cause=cause.value, attempts=row.attempts + 1, next_try=self.clock() + wait)
        )
        log.warning("app.library.plex_still_lists", path=str(row.path), cause=cause.value, attempts=row.attempts + 1)

    def _look(self) -> None:
        """Once a day, write down each journaled deletion Plex still lists and nobody wrote down.

        The first look reads the whole journal, the next ones what it gained since. A folder is only looked for when a
        listing of its mounted disk shows it absent.
        """
        if self.store is None or self.config is None:
            return
        now = self.clock()
        looked = self.store.owed.looked_at(_LOOK)
        if looked is not None and now - looked < _DAY_S:
            return
        disks = [disk.path for disk in self.config.disks if get_disk_status(disk).is_mounted]
        known = {row.path for row in self.store.plex_gone.rows()}
        since = 0.0 if looked is None else looked - _DAY_S
        for path, gone_at in folders_deleted_since(self.config.app_db_path, since).items():
            root = path.parents[MEDIA_FOLDER_DEPTH - 1] if len(path.parents) > MEDIA_FOLDER_DEPTH else None
            if path in known or root not in disks or not listed_absent(path, root):
                continue
            answer = self.plex.lists_under(path)
            if answer is None:
                return  # Plex does not answer: the next pass looks again
            if answer:
                self.store.plex_gone.save(PlexGoneRow(path, gone_at, None, 0, now))
                log.info("app.library.plex_gone_found", path=str(path))
        self.store.owed.looked(_LOOK, now)
