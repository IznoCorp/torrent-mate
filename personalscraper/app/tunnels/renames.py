"""What is recorded of a staged folder follows its rename: the journeys on it and its torrents' provenance.

The one place a rename moves them, whoever renamed the folder: a rung of a journey, or a step run by hand. The
filing reads the provenance by the folder it files to point each seeding obligation at the library; a record left on
the former name leaves the obligation with no path, and the library folder reads as free to delete.
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.app.tunnels.model import Tunnel
    from personalscraper.core.provenance_port import StagingProvenanceWriter

__all__ = ["JourneysOnFolder", "follow_rename", "following_by_hand"]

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
        for one in journeys.on_staging_path(str(old)):
            # A filed journey keeps the path its medium left, which a new release may take since.
            if one.carries_staged_folder or one.holds_set_aside:
                one.staging_path = str(new)
                journeys.save(one)
    except Exception as exc:  # noqa: BLE001 — idem
        log.error("tunnel.rename_journeys_not_moved", old=str(old), new=str(new), error=str(exc))


def following_by_hand(
    app_db: Path, provenance: Callable[[], StagingProvenanceWriter | None]
) -> Callable[[Path, Path], None]:
    """What a step run by hand follows its renames with: both stores opened at a rename only, ``app.db`` never created.

    Args:
        app_db: ``app.db``.
        provenance: Reads the torrents' provenance, ``None`` without an acquisition store: a command that renames
            nothing opens no store.

    Returns:
        The listener (:func:`~personalscraper.core.folder_renames.following_renames`).
    """

    def follow(old: Path, new: Path) -> None:
        """Follow one rename.

        Args:
            old: The folder before.
            new: The folder after.
        """
        from personalscraper.app.store.store import AppStore  # noqa: PLC0415 — only when a folder is renamed

        try:
            follow_rename(old, new, journeys=None, provenance=provenance())
        except Exception as exc:  # noqa: BLE001 — the store cannot be opened, and the folder is renamed already
            log.error("tunnel.rename_provenance_not_moved", old=str(old), new=str(new), error=str(exc))
        if not app_db.exists():
            return
        try:
            with closing(AppStore(app_db)) as store:
                follow_rename(old, new, journeys=store.tunnels, provenance=None)
        except Exception as exc:  # noqa: BLE001 — the folder is renamed already
            log.error("tunnel.rename_journeys_not_moved", old=str(old), new=str(new), error=str(exc))

    return follow
