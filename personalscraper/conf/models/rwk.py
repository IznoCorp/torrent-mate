"""RWK's settings (the Ratio Warm Keeper): the room its torrents may take, and where they arrive.

See ``docs/features/rwk/DESIGN.md``. Nothing downloads yet, so no setting starts a download.
"""

from pathlib import Path

from pydantic import Field, field_validator

from personalscraper.conf.models._base import _StrictModel
from personalscraper.conf.models._refusals import refused_value


class RwkConfig(_StrictModel):
    """The room RWK may take.

    Attributes:
        disk_ceiling_gb: The most its torrents may take, in GiB: every tracker and every environment
            of the shared client together, the unfinished ones at their full size.
        free_space_floor_gb: The free space, in GiB, its disk must keep.
        download_dir: Where its torrents arrive, a folder of their own that no ingest and no sort
            reads. ``None`` = not chosen yet.
    """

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
