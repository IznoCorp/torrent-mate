"""RWK's settings: the room its torrents may take, and a folder nothing is filed from."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from personalscraper.conf.models.config import Config
from personalscraper.conf.models.rwk import RwkConfig


def test_the_defaults_are_the_operators_figures() -> None:
    """100 for every tracker together, 150 left free, and no folder chosen for him."""
    rwk = RwkConfig()
    assert (rwk.disk_ceiling_gb, rwk.free_space_floor_gb, rwk.download_dir) == (100, 150, None)


@pytest.mark.parametrize("ceiling", [0, -1, float("nan"), float("inf")])
def test_a_ceiling_that_bounds_nothing_is_refused(ceiling: float) -> None:
    """The ceiling is what keeps the disk."""
    with pytest.raises(ValidationError):
        RwkConfig(disk_ceiling_gb=ceiling)


def test_a_relative_folder_is_refused() -> None:
    """It would name one folder per process."""
    with pytest.raises(ValidationError, match="absolute"):
        RwkConfig(download_dir=Path("rwk"))


@pytest.mark.parametrize("place", ["torrent_complete_dir", "staging_dir"])
@pytest.mark.parametrize("where", ["same", "under", "above"])
def test_a_folder_something_is_filed_from_is_refused(test_config: Config, place: str, where: str) -> None:
    """The folder protects a torrent that lost its tag: it meets neither the downloads nor the staging area."""
    read: Path = getattr(test_config.paths, place)
    folder = {"same": read, "under": read / "rwk", "above": read.parent}[where]
    with pytest.raises(ValidationError, match="rwk.download_dir"):
        Config.model_validate({**test_config.model_dump(), "rwk": {"download_dir": folder}})


def test_a_folder_of_its_own_is_taken(test_config: Config, tmp_path: Path) -> None:
    """Beside them, it is accepted."""
    folder = tmp_path / "ratio-only"
    config = Config.model_validate({**test_config.model_dump(), "rwk": {"download_dir": folder}})
    assert config.rwk.download_dir == folder
