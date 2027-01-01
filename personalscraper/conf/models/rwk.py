"""RWK's settings (the Ratio Warm Keeper): the room its torrents may take, and where they arrive.

See ``docs/features/rwk/DESIGN.md``. Everything arrives off: ``mode`` is ``off`` and no tracker is on, so
nothing searches and nothing downloads until a person says so.
"""

from enum import StrEnum
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator

from personalscraper.conf.models._base import _StrictModel
from personalscraper.conf.models._refusals import refused_value


class RwkTracker(StrEnum):
    """The trackers RWK takes from, in the order a pass searches and takes them: v3x and draupnirr first.

    digitalcore is not one: the design looks for nothing there until its bonus is measured.
    """

    V3X = "v3x"
    DRAUPNIRR = "draupnirr"
    C411 = "c411"


class RwkTrackerConfig(_StrictModel):
    """One tracker's RWK settings.

    Attributes:
        enabled: Whether RWK searches it and takes from it.
        batch: The most torrents taken from it in any 24 hours, by this environment.
    """

    enabled: bool = False
    batch: int = Field(default=10, ge=1, le=50)


def _every_tracker_off() -> dict[RwkTracker, RwkTrackerConfig]:
    """Name every tracker, off.

    Returns:
        One default block per tracker.
    """
    return {name: RwkTrackerConfig() for name in RwkTracker}


class RwkConfig(_StrictModel):
    """RWK's switches and the room it may take.

    Attributes:
        mode: ``off`` searches nothing, ``trial`` says what it would take, ``on`` takes.
        trackers: Each tracker's switch and batch; one not written is off.
        disk_ceiling_gb: The most its torrents may take, in GiB: every tracker and every environment
            of the shared client together, the unfinished ones at their full size.
        free_space_floor_gb: The free space, in GiB, its disk must keep.
        download_dir: Where its torrents arrive, a folder of their own that no ingest and no sort
            reads. ``None`` = not chosen yet.
    """

    mode: Literal["off", "trial", "on"] = "off"
    trackers: dict[RwkTracker, RwkTrackerConfig] = Field(default_factory=_every_tracker_off)
    disk_ceiling_gb: float = Field(default=100, gt=0, allow_inf_nan=False)
    free_space_floor_gb: float = Field(default=150, ge=0, allow_inf_nan=False)
    download_dir: Path | None = Field(default=None, json_schema_extra={"absolute": True})

    @field_validator("download_dir")
    @classmethod
    def _download_dir_absolute(cls, v: Path | None) -> Path | None:
        """Refuse a relative folder, which each process would resolve against its own directory.

        Args:
            v: The folder as configured.

        Returns:
            The folder, unchanged.

        Raises:
            ValueError: The folder is relative.
        """
        if v is not None and not v.is_absolute():
            raise refused_value("path_relative", f"rwk.download_dir: {v} is not an absolute path")
        return v

    def tracker(self, name: RwkTracker) -> RwkTrackerConfig:
        """Read one tracker's settings.

        Args:
            name: The tracker.

        Returns:
            Its block; off with the default batch when the files write none.
        """
        return self.trackers.get(name, RwkTrackerConfig())

    def active_trackers(self) -> tuple[RwkTracker, ...]:
        """List the trackers a pass may search now.

        Returns:
            Those switched on, in the order they are searched; none while ``mode`` is ``off``.
        """
        if self.mode == "off":
            return ()
        return tuple(name for name in RwkTracker if self.tracker(name).enabled)
