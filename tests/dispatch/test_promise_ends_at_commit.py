"""A filing's promise of room ends when its copy takes its place: what is renamed into the library is not promised."""

from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path

import pytest

from personalscraper.conf import ids as CID
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.disks import DiskConfig
from personalscraper.config import Settings
from personalscraper.core import disk_space
from personalscraper.core.event_bus import EventBus
from personalscraper.dispatch import _movie, _transfer, _tv, dispatcher
from personalscraper.dispatch.commit_record import Commit
from personalscraper.dispatch.media_index import MediaIndex
from personalscraper.indexer.destructive_journal import AppDestructionJournal


@pytest.mark.parametrize(
    ("category", "held", "action"),
    [
        (CID.MOVIES, None, "moved"),
        (CID.MOVIES, "Invented Lantern (2023).mkv", "replaced"),
        (CID.TV_SHOWS, "Saison 01/S01E01 - First.mkv", "merged"),
    ],
    ids=["new", "replace", "merge"],
)
def test_the_room_is_promised_while_copying_and_no_longer_once_filed(
    test_config: Config,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    category: str,
    held: str | None,
    action: str,
) -> None:
    """New media, a replacement and a merge each hold their size during the copy, and nothing at the commit."""
    if shutil.which("rsync") is None:
        pytest.skip("rsync not available on this system")
    disk = tmp_path / "Disk1"
    disk.mkdir()
    config = test_config.model_copy(
        update={
            "disks": [DiskConfig(id="disk1", path=disk, categories=[CID.MOVIES, CID.TV_SHOWS])],
            "indexer": test_config.indexer.model_copy(update={"db_path": test_config.paths.data_dir / "library.db"}),
            "thresholds": test_config.thresholds.model_copy(update={"min_free_space_disk_gb": 0.0}),
        }
    )
    config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    name = "Invented Lantern (2023)"
    if held is not None:
        former = disk / config.category(category).folder_name / name / held
        former.parent.mkdir(parents=True)
        former.write_bytes(b"o" * 1024)
    source = tmp_path / "staging_src" / name
    new = source / (held.replace("E01 - First", "E02 - Second") if held else f"{name}.mkv")
    new.parent.mkdir(parents=True)
    new.write_bytes(b"n" * 4096)
    # A folder held is superseded only by the same medium, told by its provider id.
    nfo, root = ("tvshow.nfo", "tvshow") if category == CID.TV_SHOWS else (f"{name}.nfo", "movie")
    for folder in [source] if held is None else [source, disk / config.category(category).folder_name / name]:
        (folder / nfo).write_text(f'<{root}><uniqueid type="tmdb">4242</uniqueid></{root}>')
    size = sum(one.stat().st_size for one in source.rglob("*") if one.is_file())
    copying: list[int | None] = []
    filed: list[int | None] = []
    rsync: Callable[..., bool] = _transfer.rsync

    def _rsync(*args: object, **kwargs: object) -> bool:
        copying.append(disk_space.promised_by_filings(disk))
        return rsync(*args, **kwargs)

    monkeypatch.setattr(_transfer, "rsync", _rsync)
    for module in (_movie, _tv, dispatcher):
        monkeypatch.setattr(module, "announce_filed", lambda: filed.append(disk_space.promised_by_filings(disk)))
    place = _tv._place

    def _place(commit: Commit) -> None:
        # A merge announces before its renames: measured again once the files have left the stage.
        place(commit)
        filed.append(disk_space.promised_by_filings(disk))

    monkeypatch.setattr(_tv, "_place", _place)
    index = MediaIndex(config.indexer.db_path, event_bus=EventBus())  # type: ignore[arg-type]
    engine = dispatcher.Dispatcher(
        config, Settings(), index, event_bus=EventBus(), destruction=AppDestructionJournal(config.app_db_path)
    )

    try:
        filing = engine.dispatch_tvshow if category == CID.TV_SHOWS else engine.dispatch_movie
        result = filing(source, category)
    finally:
        index.close()

    assert result.action == action, result.reason
    assert copying == [size]
    assert filed == ([0, 0] if category == CID.TV_SHOWS else [0])
