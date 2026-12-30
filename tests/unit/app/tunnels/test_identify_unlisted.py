"""A library folder nothing identifies is listed, on every disk, and « Identifier » takes it into the library.

The scan refuses to index a folder with no sheet, or whose sheet names no provider id, and said so in its log alone:
the list of what waits for an identity stayed empty. The scan, the stores, the disk, the scrape and the correction are
real; only the provider and its images are invented.
"""

from __future__ import annotations

import shutil
import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

import pytest

from personalscraper.app.library.listing import open_reader
from personalscraper.app.tunnels.steps import TunnelRunOutcome
from personalscraper.conf.models.config import Config
from personalscraper.core.dispatch_marks import KEPT_DIR, LEGACY_DISPATCH_TMP_PREFIX
from personalscraper.indexer.library_view import LibraryIndex, UnidentifiedItem
from personalscraper.indexer.repair import settle_gone_folders
from personalscraper.indexer.repos import disk_repo
from personalscraper.indexer.scanner._modes import _item_stage
from tests.conftest import LoggedEvents
from tests.unit.app.tunnels.test_correct_any_filed import _Unrecorded, filed
from tests.unit.app.tunnels.test_corrected_identity import _CHOSEN, _drawn_for, _ids_said, chain, config, disk

__all__ = ["chain", "config", "disk", "filed"]

_SKIPPED = "indexer.item.skipped_no_provider_id"


def _index(config: Config) -> Path:
    """The index's file.

    Args:
        config: The configuration.

    Returns:
        It.
    """
    assert config.indexer.db_path is not None
    return config.indexer.db_path


def _scan(config: Config) -> None:
    """Stage the whole library, as a full scan does first.

    Args:
        config: The configuration.
    """
    with closing(sqlite3.connect(_index(config), isolation_level=None)) as conn:
        _item_stage.stage_library_items(conn, config)


def _waiting(config: Config) -> list[UnidentifiedItem]:
    """The folders that wait for an identity, as the library's list reads them.

    Args:
        config: The configuration.

    Returns:
        Them.
    """
    with open_reader(LibraryIndex(_index(config))) as reader:
        assert reader.index_figures().unidentified == len(reader.unidentified_items())
        return reader.unidentified_items()


def _nameless(medium: _Unrecorded, sheet: str) -> Path:
    """Leave the medium's folder as a person may put one: its video, and at most a sheet that names no id.

    Args:
        medium: The medium.
        sheet: ``none`` for no sheet, ``no_id`` for one that names no provider id.

    Returns:
        The folder.
    """
    for one in list(medium.folder.rglob("*")):
        if one.is_file() and one.suffix != ".mkv":
            one.unlink()
    if sheet == "no_id":
        name, root = ("Autumn Quarry.nfo", "movie") if medium.medium.kind == "movie" else ("tvshow.nfo", "tvshow")
        (medium.folder / name).write_text(f"<{root}><title>Autumn Quarry</title></{root}>", encoding="utf-8")
    with closing(sqlite3.connect(_index(medium.config))) as conn, conn:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("DELETE FROM media_item")
        conn.execute("DELETE FROM media_file")
        conn.execute("DELETE FROM path")
    return medium.folder


@pytest.mark.parametrize("sheet", ["none", "no_id"])
@pytest.mark.parametrize("kind", ["movie", "tvshow"])
def test_a_folder_nothing_names_is_listed_then_identified_to_the_end(
    filed: Callable[[str], _Unrecorded], kind: str, sheet: str
) -> None:
    """Scan, list, « Identifier »: its sheet and images, its row, its file, Plex's turn, and the list empty.

    Args:
        filed: What files a medium.
        kind: ``movie`` or ``tvshow``.
        sheet: What its folder says of it.
    """
    medium = filed(kind)
    folder = _nameless(medium, sheet)

    _scan(medium.config)

    [listed] = _waiting(medium.config)
    assert (listed.folder, listed.title) == (str(folder), "Autumn Quarry")
    assert listed.kind == ("movie" if kind == "movie" else "show")
    with closing(sqlite3.connect(_index(medium.config))) as conn:
        assert conn.execute("SELECT count(*) FROM media_item").fetchone() == (0,)

    assert medium.shown().title == "Autumn Quarry"
    assert medium.correct() == 1
    told: list[str | None] = []
    ended = medium.run(plex=lambda tunnel, _medium: told.append(tunnel.filed_path))
    assert ended is TunnelRunOutcome.DONE, medium.journey.block_details

    now = medium.now
    assert now.name == "Winter Harbour (2021)" and not folder.exists()
    assert _ids_said(now) == _drawn_for(now) == {str(_CHOSEN)}
    assert told == [str(now)]
    assert _waiting(medium.config) == []
    with closing(sqlite3.connect(_index(medium.config))) as conn:
        held = conn.execute(
            "SELECT m.external_ids_json, a.value FROM media_item m"
            " JOIN item_attribute a ON a.item_id = m.id AND a.key = 'dispatch_path'"
        ).fetchall()
        files = conn.execute("SELECT count(*) FROM media_file WHERE deleted_at IS NULL").fetchone()[0]
    assert [(str(_CHOSEN) in ids, path) for ids, path in held] == [(True, str(now))]
    assert files >= 1
    _scan(medium.config)
    assert _waiting(medium.config) == []


def _two_disks(config: Config) -> Config:
    """Give the library a second disk, beside its first.

    Args:
        config: The configuration.

    Returns:
        The configuration that names both.
    """
    [first] = config.disks
    path = first.path.with_name("Disk2")
    path.mkdir()
    return config.model_copy(update={"disks": [first, first.model_copy(update={"id": "disk2", "path": path})]})


def _put(config: Config, number: int, name: str) -> Path:
    """Put a film's folder with no sheet on a library disk, by hand.

    Args:
        config: The configuration.
        number: The disk, in the configuration's order.
        name: The folder's name.

    Returns:
        It.
    """
    folder = config.disks[number].path / config.category("movies").folder_name / name
    folder.mkdir(parents=True)
    (folder / "video.mkv").write_bytes(b"\x00" * 1000)
    return folder


def test_every_disk_is_read_and_what_the_application_leaves_is_no_folder(
    filed: Callable[[str], _Unrecorded],
) -> None:
    """One folder a disk, each named with its disk; a dispatch's stage and what a correction keeps are not media.

    Args:
        filed: What files a medium.
    """
    config = _two_disks(filed("movie").config)
    put = [_put(config, number, f"Nameless {number} (2001)") for number in range(len(config.disks))]
    _put(config, 0, f"{LEGACY_DISPATCH_TMP_PREFIX}Half Copied (2002)")
    (config.disks[0].path / KEPT_DIR / "0123456789ab-Former (2003)").mkdir(parents=True)

    _scan(config)

    assert [(one.folder, one.disk) for one in _waiting(config)] == [
        (str(folder), config.disks[number].id) for number, folder in enumerate(put)
    ]


def test_a_folder_already_listed_is_not_warned_of_again(
    filed: Callable[[str], _Unrecorded], logged_events: LoggedEvents
) -> None:
    """The first scan warns; the next says nothing, until the folder waits for another reason.

    Args:
        filed: What files a medium.
        logged_events: What records the log.
    """
    config = filed("movie").config
    folder = _put(config, 0, "Nameless (2001)")

    def warned() -> list[object]:
        """The reasons one scan warns of."""
        with logged_events() as events:
            _scan(config)
        return [one["reason"] for one in events if one["event"] == _SKIPPED and one["log_level"] == "warning"]

    assert warned() == ["nfo_missing"]
    assert warned() == []
    (folder / "Nameless.nfo").write_text("<movie><title>Nameless</title></movie>", encoding="utf-8")
    assert warned() == ["nfo_incomplete"]
    assert warned() == []


def test_a_folder_gone_leaves_the_list_and_a_disk_away_keeps_its_own(
    filed: Callable[[str], _Unrecorded], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Deleted by hand, a folder leaves at the next scan; one on a disk away stays, as it was last seen.

    Args:
        filed: What files a medium.
        monkeypatch: The test's monkeypatch.
    """
    config = _two_disks(filed("movie").config)
    here, there = _put(config, 0, "Here (2001)"), _put(config, 1, "There (2002)")
    _scan(config)
    assert [one.folder for one in _waiting(config)] == [str(here), str(there)]

    shutil.rmtree(here)
    away = config.disks[1].path
    probed = _item_stage.is_mounted
    monkeypatch.setattr(_item_stage, "is_mounted", lambda path: path != away and probed(path))
    _scan(config)

    assert [one.folder for one in _waiting(config)] == [str(there)]


def test_a_folder_deleted_by_hand_leaves_the_list_before_the_next_scan(
    filed: Callable[[str], _Unrecorded], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The hourly look after the index takes it out, on a disk that verifies alone.

    Args:
        filed: What files a medium.
        monkeypatch: The test's monkeypatch.
    """
    from personalscraper.indexer import merkle  # noqa: PLC0415 — the module the look reads it through

    config = filed("movie").config
    folder, stays = _put(config, 0, "Here (2001)"), _put(config, 0, "Stays (2002)")
    _scan(config)
    shutil.rmtree(folder)

    def settled(standing: merkle.DiskMountStatus) -> int:
        """Look after the disk while it verifies so."""
        monkeypatch.setattr(merkle, "verify_disk_mounted", lambda _disk: standing)
        with closing(sqlite3.connect(_index(config), isolation_level=None)) as conn:
            row = disk_repo.get_by_label(conn, config.disks[0].id)
            assert row is not None
            return settle_gone_folders(conn, row)

    assert settled(merkle.DiskMountStatus.UNMOUNTED) == 0
    assert len(_waiting(config)) == 2
    assert settled(merkle.DiskMountStatus.MOUNTED_AND_VERIFIED) == 1
    assert [one.folder for one in _waiting(config)] == [str(stays)]
