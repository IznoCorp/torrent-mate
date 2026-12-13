"""What a pass could not read, so that its trial can say it.

A trial names what the real run would delete or rewrite. What it could not read it cannot name:
each such thing is handed up as an :class:`Unread`, and the command words one line for it.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class UnreadReason(StrEnum):
    """Why something was not read."""

    DISK_NOT_MOUNTED = "disk_not_mounted"
    DISK_FROZEN = "disk_frozen"
    FOLDER = "folder"
    NFO = "nfo"
    CATALOGUE = "catalogue"
    FAILED = "failed"


@dataclass(frozen=True)
class Unread:
    """One thing a pass could not read.

    Attributes:
        entry: The disk, folder or file.
        reason: Why.
        season: The season of the show *entry*, when only that season was not read.
    """

    entry: str
    reason: UnreadReason
    season: int | None = None
