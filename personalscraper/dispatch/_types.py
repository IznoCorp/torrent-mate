"""Shared dispatch types — data structures and exceptions.

Extracted from ``dispatcher.py`` during the module split so that
``_movie.py``, ``_tv.py``, and ``dispatcher.py`` can import these
without circular-dependency issues.
"""

from dataclasses import dataclass
from pathlib import Path


class DispatchError(Exception):
    """Error during dispatch operation."""


@dataclass
class DispatchResult:
    """Result of dispatching a single media item.

    Attributes:
        source: Source directory path.
        destination: Destination path (None if skipped).
        disk: Target disk name (None if skipped).
        action: Operation performed.
        reason: Reason for skip or error.
        files_copied: Number of files transferred.
        size_mb: Total size transferred in MB.
        item_size_gb: The item's size in GB, when it was skipped for lack of room.
        needed_gb: The free space the filing needed, when no disk it may file on had it; ``None``
            for every other result. A tunnel blocks ``library_full`` on it (K4b P9).
        needed_disk: The one disk that must have that room: the disk of the copy in place a
            supersede files over; ``None`` when any disk of the category may take the item.
    """

    source: Path
    destination: Path | None = None
    disk: str | None = None
    action: str = "error"
    reason: str | None = None
    files_copied: int = 0
    size_mb: float = 0
    item_size_gb: float | None = None
    needed_gb: float | None = None
    needed_disk: str | None = None
