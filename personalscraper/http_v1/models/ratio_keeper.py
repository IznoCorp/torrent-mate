"""RWK's body: the contract's ``RatioKeeper``. What cannot be read is ``null``, never 0."""

from __future__ import annotations

from typing import TYPE_CHECKING

from personalscraper.http_v1.contract import ContractModel

if TYPE_CHECKING:
    from personalscraper.app.trackers.ratio_keeper import RatioKeeper


class RatioKeeperModel(ContractModel):
    """The contract's ``RatioKeeper``: the room the ratio torrents take, and its bounds.

    Attributes:
        client_available: Whether the download client answered.
        client_off: Whether it is switched off, rather than silent.
        tag: The tag of this environment's ratio torrents, ``None`` when none is set.
        ceiling_bytes: The most every environment's may take together.
        used_bytes: What they take, ``None`` when it is not known.
        others_bytes: The part of it the other environments' take, ``None`` likewise.
        free_space_floor_bytes: The free space their disk must keep.
        free_space_bytes: Its free space now, ``None`` when no folder is set or it cannot be read.
        folder_set: Whether the arrival folder is set.
    """

    client_available: bool
    client_off: bool
    tag: str | None
    ceiling_bytes: int
    used_bytes: int | None
    others_bytes: int | None
    free_space_floor_bytes: int
    free_space_bytes: int | None
    folder_set: bool

    @classmethod
    def from_keeper(cls, keeper: RatioKeeper) -> RatioKeeperModel:
        """Map the reading.

        Args:
            keeper: The room and its bounds.

        Returns:
            The body.
        """
        return cls(
            client_available=keeper.client_available,
            client_off=keeper.client_off,
            tag=keeper.tag,
            ceiling_bytes=keeper.ceiling_bytes,
            used_bytes=keeper.used_bytes,
            others_bytes=keeper.others_bytes,
            free_space_floor_bytes=keeper.free_space_floor_bytes,
            free_space_bytes=keeper.free_space_bytes,
            folder_set=keeper.folder_set,
        )
