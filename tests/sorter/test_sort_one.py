"""Tests for ``sort_one`` — the sort step on one item, a tunnel's sort rung (K4b P7).

``sort_one`` sorts one item out of the ingest directory into its category and keeps, around
it, what ``run_sort`` does for each item: the ``started`` and terminal events and the
provenance moved with the item.
"""

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from personalscraper.conf.models.config import Config
from personalscraper.core.event_bus import EventBus
from personalscraper.pipeline_events import ItemProgressed
from personalscraper.sorter.run import media_root_for, sort_one
from tests.fixtures.config import CANONICAL_STAGING_DIRS


@pytest.fixture
def config(tmp_path: Path) -> Config:
    """A config whose staging is under ``tmp_path``.

    Args:
        tmp_path: The test's directory.

    Returns:
        The config.
    """
    return Config.model_validate(
        {
            "paths": {
                "torrent_complete_dir": str(tmp_path / "torrents"),
                "staging_dir": str(tmp_path / "staging"),
                "data_dir": str(tmp_path / ".data"),
            },
            "disks": [{"id": "disk_a", "path": str(tmp_path / "disk_a"), "categories": ["movies"]}],
            "staging_dirs": [s.model_dump() for s in CANONICAL_STAGING_DIRS],
        }
    )


def _ingested(config: Config, name: str) -> Path:
    """Put one movie release in the ingest directory.

    Args:
        config: The test's config.
        name: The release's folder name.

    Returns:
        The release's folder.
    """
    folder = config.paths.staging_dir / "097-TEMP" / name
    folder.mkdir(parents=True)
    (folder / f"{name}.mkv").write_bytes(b"\x00" * 1024)
    return folder


def test_sort_one_moves_the_item_alone_into_its_category(config: Config) -> None:
    """The item lands under the movie category; the other ingested release stays put."""
    item = _ingested(config, "Inception.2010.1080p.BluRay.x264")
    other = _ingested(config, "Heat.1995.1080p.BluRay.x264")
    bus = EventBus()
    events: list[ItemProgressed] = []
    bus.subscribe(ItemProgressed, events.append)
    provenance = MagicMock()

    result = sort_one(item, config, event_bus=bus, provenance=provenance)

    assert result.status == "moved"
    folder = media_root_for(result.destination, config.paths.staging_dir)
    assert folder.parent == config.paths.staging_dir / "001-MOVIES"
    assert folder.is_dir()
    assert not item.exists()
    assert other.is_dir()
    assert [(e.item, e.status) for e in events] == [(item.name, "started"), (item.name, "moved")]
    provenance.move_path.assert_called_once_with(str(item), str(folder))


def test_sort_one_in_dry_run_moves_nothing(config: Config) -> None:
    """A preview reports the move and leaves the item and the provenance alone."""
    item = _ingested(config, "Inception.2010.1080p.BluRay.x264")
    provenance = MagicMock()

    result = sort_one(item, config, dry_run=True, event_bus=EventBus(), provenance=provenance)

    assert result.status == "dry-run"
    assert item.is_dir()
    provenance.move_path.assert_not_called()
