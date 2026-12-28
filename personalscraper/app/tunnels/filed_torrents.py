"""The filing's record of what is seeded, told by the journeys which torrents it files.

The provenance finds a folder's torrents by its path, and only knows those the engine grabbed. The journeys on the
folder know theirs by their hash: the obligation of a torrent added by hand names the library folder too.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from personalscraper.core.delete_permit import FilingBreak, SeedObligationRecorder
    from personalscraper.core.event_bus import Event

__all__ = ["FiledTorrentsRecorder"]


@dataclass(frozen=True)
class FiledTorrentsRecorder:
    """The boundary's recorder (a ``SeedObligationRecorder``), handed the torrents of the journeys a filing files.

    Attributes:
        recorder: The boundary's.
        torrents: The lower-case info hashes the filing takes into the library.
    """

    recorder: SeedObligationRecorder
    torrents: frozenset[str]

    def record_dispatch(
        self,
        *,
        staging_source: Path,
        dispatched_dest: Path,
        left: frozenset[str] = frozenset(),
        torrents: frozenset[str] = frozenset(),
    ) -> list[Event]:
        """Record the filing with the journeys' torrents.

        Args:
            staging_source: The staged folder.
            dispatched_dest: Its folder in the library.
            left: The keys of the releases the filing leaves in the staging.
            torrents: The torrents its caller knows of.

        Returns:
            The recorder's events.
        """
        return self.recorder.record_dispatch(
            staging_source=staging_source, dispatched_dest=dispatched_dest, left=left, torrents=self.torrents | torrents
        )

    def filing_break(self, path: Path, destroyed: Sequence[Path] | None = None) -> FilingBreak:
        """Ask the recorder what a filing would break.

        Args:
            path: The library folder.
            destroyed: What the filing destroys under it; ``None`` is the folder whole.

        Returns:
            Its answer.
        """
        return self.recorder.filing_break(path, destroyed)
