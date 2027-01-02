"""An episode file that belongs to a show the library does not hold: its folder is made, and taken back.

The folder's maker is a stand-in for the correction's own tests; the real one is run once against a stand-in
provider, on temporary folders.
"""

from __future__ import annotations

import hashlib
import os
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from personalscraper import indexer
from personalscraper.acquire.catalogue import CatalogueEpisode
from personalscraper.app.errors import RefusalCode
from personalscraper.app.library import episode_moves
from personalscraper.app.library.episode_correction import CorrectionBlock, EpisodeTarget
from personalscraper.app.library.new_show import DescribedShow, NewShows, ShowFolders
from personalscraper.app.store.store import AppStore
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus
from personalscraper.indexer.db import apply_migrations
from personalscraper.indexer.repos import disk_repo
from personalscraper.indexer.schema import DiskRow
from personalscraper.lock import library_folder_lock
from personalscraper.scraper import tv_service_write
from personalscraper.scraper.artwork import ArtworkDownloader
from personalscraper.scraper.orchestrator import Scraper
from personalscraper.written_files import WrittenFiles
from tests.unit.app.library.test_delete_media import shelf
from tests.unit.app.library.test_episode_correction import _SHOW, Desk, _refusal, desk, orbit

__all__ = ["desk", "orbit", "shelf"]

_NOVA = "series/Nova (2022)"
_TARGET = EpisodeTarget(1, 2, 2, ("tvdb", "888"))
_SHEET = "<tvshow><title>Nova</title><uniqueid type='tvdb' default='true'>888</uniqueid></tvshow>"


class Folders(ShowFolders):
    """« Nova », which the library does not hold: five episodes, a sheet and a poster."""

    def __init__(self, root: Path) -> None:
        """Stand on a disk.

        Args:
            root: Its root.
        """
        self.root = root
        self.read: list[tuple[int, Path]] = []

    def describe(self, provider: str, provider_id: str, size: int) -> DescribedShow | None:
        """Say the folder, unless one bears its name.

        Args:
            provider: The provider.
            provider_id: The id.
            size: The bytes to arrive.

        Returns:
            It, for « Nova » alone.
        """
        if (provider, provider_id) != ("tvdb", "888") or (self.root / _NOVA).exists():
            return None
        catalogue = {(1, n): CatalogueEpisode(1, n, date(2022, 1, 1), f"N{n}") for n in range(1, 6)}
        return DescribedShow("Nova", catalogue, self.root, 1, "Disk1", _NOVA)

    def make(
        self, show: DescribedShow, provider: str, provider_id: str, season: int, keep: Callable[[dict[str, str]], None]
    ) -> None:
        """Write the sheet and the poster.

        Args:
            show: The show.
            provider: Its provider.
            provider_id: Its id.
            season: The season.
            keep: Given what the folder holds.
        """
        files = {"tvshow.nfo": _SHEET.encode(), "poster.jpg": b"poster"}
        keep({name: hashlib.sha256(data).hexdigest() for name, data in files.items()})
        (show.root / show.folder).mkdir(parents=True)
        for name, data in files.items():
            (show.root / show.folder / name).write_bytes(data)

    def index(self, disk_id: int, folder: Path) -> None:
        """Note what was asked to be read.

        Args:
            disk_id: The disk.
            folder: The folder.
        """
        self.read.append((disk_id, folder))


@pytest.fixture
def folders(desk: Desk) -> Folders:
    """The maker, given to the corrections.

    Args:
        desk: The desk.

    Returns:
        It.
    """
    made = Folders(desk.shelf.root)
    desk.corrections._shows = made
    return made


def _correct(desk: Desk, file_id: int) -> int:
    """Move the file to « Nova », as the preview says.

    Args:
        desk: The desk.
        file_id: The file.

    Returns:
        The correction.
    """
    seen = desk.preview(file_id, _TARGET).seen
    return desk.corrections.correct(desk.shelf.actor, file_id, _TARGET, seen=seen).id


def _elsewhere(desk: Desk, folders: Folders, tmp_path: Path) -> Path:
    """Give the new show a disk of its own, mounted, the file staying on its own.

    Args:
        desk: The desk.
        folders: The maker.
        tmp_path: Pytest's temporary directory.

    Returns:
        The disk's root.
    """
    root = tmp_path / "Disk9" / "medias"
    (root / "series").mkdir(parents=True)
    folders.root = root
    desk.shelf.mounts.add(root.parent.resolve())
    return root


@pytest.mark.parametrize("asked", ["correct", "going"])
def test_a_new_show_whose_disk_went_since_the_preview_is_refused_and_nothing_leaves(
    desk: Desk, orbit: int, folders: Folders, tmp_path: Path, asked: str
) -> None:
    """The folder left under an unmounted disk takes no file, at the tap as at the act's turn."""
    root = _elsewhere(desk, folders, tmp_path)
    before = desk.tree()
    seen = desk.preview(orbit, _TARGET).seen
    desk.shelf.mounts.discard(root.parent.resolve())

    def act() -> object:
        """Tap, or run the act that waited."""
        if asked == "going":
            return desk.corrections.going(orbit, _TARGET, seen)
        return desk.corrections.correct(desk.shelf.actor, orbit, _TARGET, seen=seen)

    assert _refusal(act) == (RefusalCode.LIBRARY_CORRECTION_REFUSED, "disk_unreachable")
    assert desk.tree() == before
    assert [one for one in root.rglob("*")] == [root / "series"]


def test_a_disk_that_goes_just_before_the_folder_is_made_gets_none(
    desk: Desk, orbit: int, folders: Folders, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The plan was made with the disk there: it is asked again before anything is written."""
    root = _elsewhere(desk, folders, tmp_path)
    before = desk.tree()
    seen = desk.preview(orbit, _TARGET).seen
    judge = desk.corrections._judge_torrents

    def unplugs(rename: episode_moves.Rename) -> None:
        """Judge, and lose the destination disk meanwhile."""
        judge(rename)
        desk.shelf.mounts.discard(root.parent.resolve())

    monkeypatch.setattr(desk.corrections, "_judge_torrents", unplugs)

    refusal = _refusal(lambda: desk.corrections.correct(desk.shelf.actor, orbit, _TARGET, seen=seen))

    assert refusal == (RefusalCode.LIBRARY_CORRECTION_REFUSED, "disk_unreachable")
    assert desk.tree() == before
    assert list(root.rglob("*")) == [root / "series"]


def test_the_preview_says_the_folder_and_makes_nothing(desk: Desk, orbit: int, folders: Folders) -> None:
    """The folder, its disk and the new names are said; the disk is untouched."""
    before = desk.tree()

    preview = desk.preview(orbit, _TARGET)

    assert (preview.block, preview.new_folder, preview.new_folder_disk) == (None, _NOVA, "Disk1")
    assert preview.renames[0][1] == "S01E02 - N2.mkv"
    assert desk.tree() == before and not (desk.shelf.root / _NOVA).exists()
    assert desk.corrections.copies(orbit, _TARGET, preview.seen)


def test_the_folder_is_made_entered_and_taken_back(desk: Desk, orbit: int, folders: Folders) -> None:
    """The file enters the new folder; the index is told to read it; the undo gives back all and removes it."""
    before = desk.tree()

    done = _correct(desk, orbit)

    assert (desk.shelf.root / _NOVA / "Saison 01" / "S01E02 - N2.mkv").is_file()
    assert (desk.shelf.root / _NOVA / "tvshow.nfo").is_file()
    assert folders.read == [(1, desk.shelf.root / _NOVA)]

    desk.undo(done)

    assert desk.tree() == before
    assert not (desk.shelf.root / _NOVA).exists()


def test_a_folder_that_holds_something_else_stays_whole(desk: Desk, orbit: int, folders: Folders) -> None:
    """What the act did not put there is never removed with it, nor what it did beside it."""
    done = _correct(desk, orbit)
    (desk.shelf.root / _NOVA / "mine.jpg").write_bytes(b"mine")

    desk.undo(done)

    assert {one.name for one in (desk.shelf.root / _NOVA).rglob("*") if one.is_file()} == {
        "mine.jpg",
        "poster.jpg",
        "tvshow.nfo",
    }


def test_a_move_that_fails_leaves_no_folder(
    desk: Desk, orbit: int, folders: Folders, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The folder made is taken back with the files put back."""
    before = desk.tree()
    seen = desk.preview(orbit, _TARGET).seen
    real = episode_moves.rename_on_disk

    def fails(source: Path, dest: Path) -> None:
        """Refuse the NFO's rename."""
        if dest.name == "S01E02 - N2.nfo":
            raise OSError("no")
        real(source, dest)

    monkeypatch.setattr(episode_moves, "rename_on_disk", fails)

    code, reason = _refusal(lambda: desk.corrections.correct(desk.shelf.actor, orbit, _TARGET, seen=seen))

    assert (code, reason) == (RefusalCode.LIBRARY_CORRECTION_REFUSED, "failed")
    assert desk.tree() == before
    assert not (desk.shelf.root / _NOVA).exists()


@pytest.mark.parametrize("after", ["the_folder", "the_video"])
def test_cut_on_the_way_the_undo_leaves_no_folder(
    desk: Desk, orbit: int, folders: Folders, monkeypatch: pytest.MonkeyPatch, after: str
) -> None:
    """A process dead once the folder is there, or once the video is in it: the page brings everything back."""
    before = desk.tree()
    seen = desk.preview(orbit, _TARGET).seen
    real = episode_moves.rename_on_disk

    def dies(source: Path, dest: Path) -> None:
        """Die before the first rename, or right after it."""
        if after == "the_video":
            real(source, dest)
        raise KeyboardInterrupt

    with monkeypatch.context() as dying:
        dying.setattr(episode_moves, "rename_on_disk", dies)
        with pytest.raises(KeyboardInterrupt):
            desk.corrections.correct(desk.shelf.actor, orbit, _TARGET, seen=seen)

    # The list settles an act whose files are all back; one half moved is undone from it.
    for left in desk.corrections.lately(desk.shelf.actor):
        desk.undo(left.id)

    assert desk.tree() == before
    assert not (desk.shelf.root / _NOVA).exists()


def test_the_page_read_removes_no_folder_that_is_held(
    desk: Desk, orbit: int, folders: Folders, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Something files into the folder the act made: reading the page leaves it, and settles once it is free."""
    seen = desk.preview(orbit, _TARGET).seen

    def dies(_source: Path, _dest: Path) -> None:
        """Stop the process before the first rename."""
        raise KeyboardInterrupt

    with monkeypatch.context() as dying:
        dying.setattr(episode_moves, "rename_on_disk", dies)
        with pytest.raises(KeyboardInterrupt):
            desk.corrections.correct(desk.shelf.actor, orbit, _TARGET, seen=seen)

    with library_folder_lock(desk.shelf.root / _NOVA, desk.shelf.deletion._data_dir, timeout=0):
        desk.corrections.lately(desk.shelf.actor)
        assert (desk.shelf.root / _NOVA / "tvshow.nfo").is_file()

    desk.corrections.lately(desk.shelf.actor)
    assert not (desk.shelf.root / _NOVA).exists()


def _stops_at(desk: Desk, file_id: int, monkeypatch: pytest.MonkeyPatch, *, moved: bool) -> None:
    """Die once the folder is there, or once the video is in it; another file then takes the old name.

    Args:
        desk: The desk.
        file_id: The file.
        monkeypatch: Pytest's patcher.
        moved: Whether the video was renamed before the process died.
    """
    seen = desk.preview(file_id, _TARGET).seen
    real = episode_moves.rename_on_disk

    def dies(source: Path, dest: Path) -> None:
        """Die before the first rename, or right after it."""
        if moved:
            real(source, dest)
        raise KeyboardInterrupt

    with monkeypatch.context() as dying:
        dying.setattr(episode_moves, "rename_on_disk", dies)
        with pytest.raises(KeyboardInterrupt):
            desk.corrections.correct(desk.shelf.actor, file_id, _TARGET, seen=seen)
    (desk.shelf.root / _SHOW / "Saison 01" / "S01E12 - Wrong.mkv").write_bytes(b"another one")


def _close(desk: Desk) -> None:
    """Close the one stopped correction.

    Args:
        desk: The desk.
    """
    [left] = desk.corrections.lately(desk.shelf.actor)
    desk.corrections.dismiss(desk.shelf.actor, left.id, seen=left.seen)


def test_closing_removes_the_folder_that_holds_only_what_the_act_made(
    desk: Desk, orbit: int, folders: Folders, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing entered it: it goes with the correction, and the index is told."""
    _stops_at(desk, orbit, monkeypatch, moved=False)

    _close(desk)

    assert not (desk.shelf.root / _NOVA).exists()
    assert folders.read == [(1, desk.shelf.root / _NOVA)]


@pytest.mark.parametrize("holds", ["the_video", "a_file_of_another"])
def test_closing_keeps_a_folder_that_holds_anything_else(
    desk: Desk, orbit: int, folders: Folders, monkeypatch: pytest.MonkeyPatch, holds: str
) -> None:
    """The video, or a file the act did not put there: the folder stays whole."""
    _stops_at(desk, orbit, monkeypatch, moved=holds == "the_video")
    if holds == "a_file_of_another":
        (desk.shelf.root / _NOVA / "mine.jpg").write_bytes(b"mine")
    before = desk.tree()

    _close(desk)

    assert desk.tree() == before and (desk.shelf.root / _NOVA / "tvshow.nfo").is_file()


def test_an_undo_cut_at_its_end_has_the_index_read_the_folder_taken_back(
    desk: Desk, orbit: int, folders: Folders, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The files are all back and the folder is still there: the page settles it and says so to the index."""
    done = _correct(desk, orbit)
    folders.read.clear()

    def dies(*_args: object) -> None:
        """Die with every file back, before the folder is taken."""
        raise KeyboardInterrupt

    with monkeypatch.context() as dying:
        dying.setattr(desk.corrections, "_take_back", dies)
        with pytest.raises(KeyboardInterrupt):
            desk.undo(done)

    desk.corrections.lately(desk.shelf.actor)

    assert not (desk.shelf.root / _NOVA).exists()
    assert folders.read == [(1, desk.shelf.root / _NOVA)]


def test_a_show_nothing_can_be_made_for_is_said(desk: Desk, orbit: int, folders: Folders) -> None:
    """A folder of that name, a provider that answers nothing: no folder, and why."""
    (desk.shelf.root / _NOVA).mkdir(parents=True)

    assert desk.preview(orbit, _TARGET).block is CorrectionBlock.NO_FOLDER
    assert (desk.shelf.root / _SHOW / "Saison 01" / "S01E12 - Wrong.mkv").is_file()


def _real_maker(test_config: Config, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[NewShows, set[Path]]:
    """The real maker over a stand-in provider, every disk of the configuration mounted.

    Args:
        test_config: The configuration.
        tmp_path: Pytest's temporary directory.
        monkeypatch: Pytest's patcher.

    Returns:
        The maker, and the mount points: a disk taken out of them is not mounted, its folder left.
    """
    details = {
        "name": "Nova",
        "id": 99,
        "external_ids": {"tvdb_id": 888},
        "first_air_date": "2022-03-01",
        "genres": [{"name": "Drama"}],
        "seasons": [{"season_number": 1}],
    }
    monkeypatch.setattr(tv_service_write, "fetch_show_data", lambda *_a, **_k: (dict(details), 99))
    monkeypatch.setattr(Scraper, "_apply_external_ids", lambda *_a: None)

    def images(_self: object, _data: object, folder: Path, _patterns: object, **_kwargs: object) -> list[Path]:
        """Stand for the download: one poster."""
        (folder / "poster.jpg").write_bytes(b"poster")
        return [folder / "poster.jpg"]

    monkeypatch.setattr(ArtworkDownloader, "download_tvshow_artwork", images)

    class Client:
        """A provider that lists two episodes."""

        def get_every_episode(self, _series_id: str, _seasons: list[int]) -> list[SimpleNamespace]:
            """Answer them."""
            return [
                SimpleNamespace(season_number=1, episode_number=n, air_date="2022-03-01", title=f"N{n}") for n in (1, 2)
            ]

    registry = MagicMock()
    registry.get.return_value = Client()
    for disk in test_config.disks:
        disk.path.mkdir(parents=True, exist_ok=True)
    mounts = {disk.path.resolve() for disk in test_config.disks}
    monkeypatch.setattr(os.path, "ismount", lambda path: Path(path) in mounts | {Path("/")})
    index_db = tmp_path / "library.db"
    with closing(sqlite3.connect(index_db)) as conn:
        apply_migrations(conn, Path(indexer.__file__).parent / "migrations")
        with conn:
            for d in test_config.disks:
                disk_repo.insert(
                    conn,
                    DiskRow(
                        id=0,
                        uuid=d.id,
                        label=d.id,
                        mount_path=str(d.path),
                        last_seen_at=None,
                        merkle_root=None,
                        is_mounted=1,
                        unreachable_strikes=0,
                    ),
                )
    test_config.indexer.db_path = index_db
    test_config.thresholds.min_free_space_disk_gb = 0

    @contextmanager
    def providers() -> Iterator[MagicMock]:
        """Open the stand-in."""
        yield registry

    AppStore(test_config.app_db_path).close()
    shows = NewShows(
        test_config,
        Settings(_env_file=None),
        registry=providers,
        event_bus=EventBus(),
        written=WrittenFiles(test_config.app_db_path),
    )

    return shows, mounts


def test_the_real_maker_writes_what_a_first_filing_writes(
    test_config: Config, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The filing's naming, category, disk, sheet and season folder, over a stand-in provider."""
    shows, _mounts = _real_maker(test_config, tmp_path, monkeypatch)

    described = shows.describe("tvdb", "888", 10)

    assert described is not None
    assert described.folder.endswith("/Nova (2022)") and sorted(described.catalogue) == [(1, 1), (1, 2)]
    assert not (described.root / described.folder).exists()
    kept: dict[str, str] = {}
    shows.make(described, "tvdb", "888", 1, kept.update)
    folder = described.root / described.folder
    assert (folder / "Saison 01").is_dir()
    assert set(kept) == {str(one.relative_to(folder)) for one in folder.rglob("*") if one.is_file()}
    assert {"tvshow.nfo", "poster.jpg"} <= set(kept)
    assert not list(described.root.glob(".tm-new-show-*"))
    assert shows.describe("tvdb", "888", 10) is None


def test_a_disk_that_is_not_mounted_is_never_offered_to_a_new_show(
    test_config: Config, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The folder left under an unmounted disk's path is on the system's own volume, and is no place to file on."""
    shows, mounts = _real_maker(test_config, tmp_path, monkeypatch)
    first = shows.describe("tvdb", "888", 10)
    assert first is not None
    [taken] = [disk for disk in test_config.disks if disk.id == first.disk]

    mounts.discard(taken.path.resolve())

    again = shows.describe("tvdb", "888", 10)
    assert again is None or again.disk != taken.id
    mounts.clear()
    assert shows.describe("tvdb", "888", 10) is None
