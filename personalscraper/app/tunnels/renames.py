"""What is recorded of a staged folder follows its rename: the journeys on it and its torrents' provenance.

The one place a rename moves them, whoever renamed the folder: a rung of a journey, or a step run by hand. The
filing reads the provenance by the folder it files to point each seeding obligation at the library; a record left on
the former name leaves the obligation with no path, and the library folder reads as free to delete.
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from personalscraper.app.tunnels.folder_mark import mark_of
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.app.tunnels.model import Tunnel
    from personalscraper.conf.models.acquire import AcquireConfig
    from personalscraper.core.provenance_port import StagingProvenanceWriter

__all__ = ["Following", "JourneysOnFolder", "RecordsOfTheProcess", "follow_part", "follow_rename", "mark_before_rename"]

log = get_logger(__name__)


@runtime_checkable
class JourneysOnFolder(Protocol):
    """Where the journeys on a staged folder are read and saved (``TunnelRepository``)."""

    def on_staging_path(self, staging_path: str) -> list[Tunnel]:
        """Read every tunnel opened on a staged folder.

        Args:
            staging_path: The folder.

        Returns:
            The tunnels, newest first.
        """
        ...

    def save(self, tunnel: Tunnel) -> None:
        """Save a tunnel whole.

        Args:
            tunnel: The tunnel.
        """
        ...


def follow_rename(
    old: Path, new: Path, *, journeys: JourneysOnFolder | None, provenance: StagingProvenanceWriter | None
) -> None:
    """Name a renamed staged folder on every record that carries it; done again, it changes nothing.

    Never raises: the folder is renamed already. Each record is moved on its own, so one that cannot be written
    keeps no other from following.

    Args:
        old: The folder before.
        new: The folder after.
        journeys: The journeys; ``None`` when there are none to move.
        provenance: The torrents' provenance; ``None`` without an acquisition store.
    """
    if new == old:
        return
    if provenance is not None:
        try:
            provenance.move_path(str(old), str(new))
        except Exception as exc:  # noqa: BLE001 — the folder is renamed: the filing fails closed on what is lost
            log.error("tunnel.rename_provenance_not_moved", old=str(old), new=str(new), error=str(exc))
    if journeys is None:
        return
    try:
        # THE ONE THAT KEEPS THE FOLDER'S MARK LAST: killed before it, the others are still found by it.
        for one in sorted(journeys.on_staging_path(str(old)), key=lambda each: each.folder_mark is not None):
            # A filed journey keeps the path its medium left, which a new release may take since.
            if one.carries_staged_folder or one.holds_set_aside:
                one.staging_path, one.folder_mark = str(new), None
                journeys.save(one)
    except Exception as exc:  # noqa: BLE001 — idem
        log.error("tunnel.rename_journeys_not_moved", old=str(old), new=str(new), error=str(exc))


def mark_before_rename(tunnel: Tunnel, folder: Path, *, journeys: JourneysOnFolder | None) -> None:
    """Keep on a journey what proves its folder, saved before the folder leaves its name.

    READ AT THE RENAME ITSELF, never when its step began: the step may have extracted, deleted or written files since.
    Never raises: without the mark, a process killed at once is what it was before there was one.

    Args:
        tunnel: The journey whose step renames the folder.
        folder: The folder, still at its name.
        journeys: Where the journey is saved; ``None`` when nothing keeps it.
    """
    if journeys is None or not (tunnel.carries_staged_folder or tunnel.corrects_filed):
        return
    tunnel.folder_mark = mark_of(folder)
    try:
        journeys.save(tunnel)
    except Exception as exc:  # noqa: BLE001 — the step goes on: only a kill at this instant would miss the mark
        log.error("tunnel.folder_mark_not_saved", folder=str(folder), error=str(exc))


def follow_part(old: Path, new: Path, *, provenance: StagingProvenanceWriter | None) -> None:
    """Record that a merge left a staged folder's torrents in two folders; never raises, the files are moved already.

    The journeys and the provenance stay on what is left; the folder that took the rest is recorded beside, so its
    filing counts for the same torrents.

    Args:
        old: The folder, still there.
        new: The folder that took a part of it.
        provenance: The torrents' provenance; ``None`` without an acquisition store.
    """
    if provenance is None:
        return
    try:
        provenance.record_part(str(old), str(new))
    except Exception as exc:  # noqa: BLE001 — the files are moved, whatever acquire.db says
        log.error("tunnel.rename_part_not_recorded", old=str(old), new=str(new), error=str(exc))


@dataclass(frozen=True)
class Following:
    """A listener of the staged folders' renames (``core.folder_renames.RenameListener``) made of its calls.

    Attributes:
        on_renamed: Called with a folder before and after its rename.
        on_parted: Called with a folder a merge left something in, and the one that took the rest.
        on_renaming: Called with a folder about to leave its name.
    """

    on_renamed: Callable[[Path, Path], None]
    on_parted: Callable[[Path, Path], None]
    on_renaming: Callable[[Path], None] = lambda _folder: None

    def renaming(self, old: Path) -> None:
        """Hear that a folder is about to leave its name.

        Args:
            old: The folder.
        """
        self.on_renaming(old)

    def renamed(self, old: Path, new: Path) -> None:
        """Hear a rename.

        Args:
            old: The folder before.
            new: The folder after.
        """
        self.on_renamed(old, new)

    def parted(self, old: Path, new: Path) -> None:
        """Hear a merge that left something behind.

        Args:
            old: The folder, still there.
            new: The folder that took the rest.
        """
        self.on_parted(old, new)


@dataclass(frozen=True)
class RecordsOfTheProcess:
    """The process's own listener: every rename no journey makes, in a full run or a step run by hand.

    Both stores are opened at a rename only, by their paths and for its time: a process that renames nothing opens
    none, a store that does not exist is never created, and nothing depends on the life of an application context.

    Attributes:
        app_db: ``app.db``.
        acquire: The acquisition settings, which name ``acquire.db``.
    """

    app_db: Path
    acquire: AcquireConfig

    def renaming(self, old: Path) -> None:
        """Nothing is kept before a rename no journey makes: no journey's step would be cut short.

        Args:
            old: The folder.
        """

    def renamed(self, old: Path, new: Path) -> None:
        """Move the provenance, then the journeys.

        Args:
            old: The folder before.
            new: The folder after.
        """
        self._on_provenance(lambda records: follow_rename(old, new, journeys=None, provenance=records))
        self._on_journeys(old, new)

    def parted(self, old: Path, new: Path) -> None:
        """Record the folder that took a part of another.

        Args:
            old: The folder, still there.
            new: The folder that took the rest.
        """
        self._on_provenance(lambda records: follow_part(old, new, provenance=records))

    def _on_provenance(self, act: Callable[[StagingProvenanceWriter], None]) -> None:
        """Do something with the torrents' provenance; never raises.

        Args:
            act: It.
        """
        from personalscraper.acquire.store import build_acquire_store  # noqa: PLC0415 — only when a folder is renamed

        path = self.acquire.db_path
        if path is None or not path.exists():
            return
        try:
            with closing(build_acquire_store(self.acquire)) as store:
                act(store.provenance)
        except Exception as exc:  # noqa: BLE001 — the folder is renamed already: the filing answers « unknown »
            log.error("tunnel.rename_provenance_not_moved", error=str(exc))

    def _on_journeys(self, old: Path, new: Path) -> None:
        """Move the journeys; never raises.

        Args:
            old: The folder before.
            new: The folder after.
        """
        from personalscraper.app.store.store import AppStore  # noqa: PLC0415 — only when a folder is renamed

        if not self.app_db.exists():
            return
        try:
            with closing(AppStore(self.app_db)) as store:
                follow_rename(old, new, journeys=store.tunnels, provenance=None)
        except Exception as exc:  # noqa: BLE001 — the folder is renamed already
            log.error("tunnel.rename_journeys_not_moved", old=str(old), new=str(new), error=str(exc))
