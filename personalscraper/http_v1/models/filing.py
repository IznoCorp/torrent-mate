"""The contract's ``FilingProgress``: where a copy onto a disk stands, on a card, a journey and a run alike."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

from personalscraper.http_v1.contract import ContractModel

if TYPE_CHECKING:
    from personalscraper.dispatch.filing_progress import FilingProgress

__all__ = ["FilingProgressModel"]


class FilingProgressModel(ContractModel):
    """Where one filing stands; facts, which the interface words.

    Attributes:
        item: The staged folder's name.
        disk: The destination disk's id.
        folder: The destination folder, relative to the disk's root.
        state: What it is doing.
        since: Since when, epoch seconds; for a stall, when the last byte was copied.
        bytes_done: The bytes copied; ``None`` when the copy cannot say it.
        bytes_total: The bytes to copy.
        eta_seconds: The time left; ``None`` while nothing founds it.
        position: Its rank in the queue; ``None`` when it is alone.
        queue_length: How many that queue holds.
    """

    item: str
    disk: str
    folder: str
    state: Literal["waiting", "resuming", "copying", "stalled", "finishing"]
    since: float
    bytes_done: int | None = None
    bytes_total: int | None = None
    eta_seconds: int | None = None
    position: int | None = None
    queue_length: int | None = None

    @classmethod
    def of(cls, filing: FilingProgress) -> FilingProgressModel:
        """The wire of one filing.

        Args:
            filing: Where it stands.

        Returns:
            The body.
        """
        return cls(
            item=filing.item,
            disk=filing.disk,
            folder=filing.folder,
            state=filing.state.value,
            since=filing.since,
            bytes_done=filing.bytes_done,
            bytes_total=filing.bytes_total,
            eta_seconds=filing.eta_s,
            position=filing.position,
            queue_length=filing.queue_length,
        )
