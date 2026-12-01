"""The staged medium a decision names: the ``mediaId`` its folder's card serves (row 126).

The contract's ``PendingDecision.mediaId`` and ``SettledDecision.mediaId`` are « the same id its
folder's card serves in ``QueueCard.mediaId``, derived the same way »: « Ce n'est pas un média » and
« Corriger » opened from a decision address that id, never the folder's name, which names nothing
the server knows. So the id is read here from the very rule the staging read cards by
(:func:`~personalscraper.app.tunnels.read_model.named_staged_media`), over the same tunnels and the
same staging listing — a decision and its card cannot disagree — and is ``None`` where no card names
the decision's folder: it left the staging, was filed, or was moved aside as no medium.

The v1 route serving decisions (K4b P19, row 97) reads it through :meth:`DecisionMedia.media_ids`,
one call for the whole list, so the tunnels and the staging are read once per answer.
"""

from __future__ import annotations

from collections.abc import Iterable
from os import PathLike
from pathlib import PurePosixPath

from personalscraper.app.tunnels.read_model import StagedFolderFacts, named_staged_media, staging_media_id
from personalscraper.app.tunnels.repository import TunnelRepository

__all__ = ["DecisionMedia"]


class DecisionMedia:
    """Reads the staged medium each decision's folder is, as the staging read's cards name it."""

    def __init__(
        self,
        tunnels: TunnelRepository,
        folders: StagedFolderFacts,
        *,
        staging_root: str | PathLike[str],
    ) -> None:
        """Bind the read to the store and the staging the cards are read from.

        Args:
            tunnels: The tunnel rows, and the standing reclassifications.
            folders: The staging's folders.
            staging_root: The staging root a ``mediaId`` is relative to.
        """
        self._tunnels = tunnels
        self._folders = folders
        self._staging_root = PurePosixPath(staging_root)

    def media_ids(self, staging_paths: Iterable[str]) -> dict[str, str | None]:
        """Read the staged medium of each decision's folder.

        Args:
            staging_paths: The decisions' folders (``scrape_decision.staging_path``), absolute under
                the staging root or relative to it, NFC or NFD.

        Returns:
            By folder as given, the ``mediaId`` its card names, or ``None`` where no staging card
            names that folder.
        """
        staged = {staging_media_id(folder.path, self._staging_root) for folder in self._folders.staged_folders()}
        named = named_staged_media(
            self._tunnels.listed(), staged, self._tunnels.reclassifications(), self._staging_root
        )
        answered: dict[str, str | None] = {}
        for path in staging_paths:
            media_id = staging_media_id(path, self._staging_root)
            answered[path] = media_id if media_id in named else None
        return answered
