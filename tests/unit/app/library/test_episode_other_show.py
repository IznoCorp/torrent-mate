"""An episode file that belongs to another show: moved there, on the same disk or another, and put back.

Temporary folders standing for the disks, a temporary index, the real ``app.db`` and ``acquire.db``.
"""

from __future__ import annotations

import shutil
from collections.abc import Callable
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from personalscraper.acquire.catalogue import CatalogueStore
from personalscraper.acquire.delete_authority import build_delete_authority
from personalscraper.acquire.domain import SeedObligation
from personalscraper.acquire.store import build_acquire_store
from personalscraper.app.errors import RefusalCode
from personalscraper.app.library import episode_moves
from personalscraper.app.library.episode_correction import CorrectionBlock, CorrectionState, EpisodeTarget
from personalscraper.app.tunnels.model import Tunnel, TunnelId, TunnelState
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.api_config import TrackerEconomyConfig
from personalscraper.core.delete_permit import ALLOW
from personalscraper.core.event_bus import EventBus
from tests.unit.app.library.test_delete_media import shelf
from tests.unit.app.library.test_episode_correction import _SHOW, Desk, _refusal, desk, orbit
from tests.unit.app.library.world import catalogued

__all__ = ["desk", "orbit", "shelf"]

_OTHER = "series/Comet (2021)"
_AIRED = date(2021, 1, 1)
_TARGET = EpisodeTarget(1, 2, 2, ("tvdb", "777"))
_HASH = "a" * 40


def _comet(desk: Desk, root: Path, *, disk: int = 1) -> int:
    """« Comet », another show of the library, which holds its episode 1 of five catalogued.

    Args:
        desk: The desk.
        root: The root of the disk it is on.
        disk: The index's disk.

    Returns:
        Its row.
    """
    index = desk.shelf.index
    item = index.item("Comet", kind="show", year=2021, tvdb="777")
    index.attribute(item, "dispatch_path", str(root / _OTHER))
    catalogue = CatalogueStore(desk.acquire_db)
    catalogued(catalogue, "tvdb", "777", {1: [_AIRED] * 5})
    catalogue.close()
    index.episodes(item, 1, [1], folder=f"{_OTHER}/Saison 01", disk=disk)
    [file_id] = index.conn.execute("SELECT MAX(id) FROM media_file").fetchone()
    index.conn.execute("UPDATE media_file SET filename = 'S01E01 - S1E1.mkv' WHERE id = ?", (file_id,))
    season = root / _OTHER / "Saison 01"
    season.mkdir(parents=True)
    (season / "S01E01 - S1E1.mkv").write_bytes(b"x")
    return item


def _files(root: Path) -> set[str]:
    """Every file of a disk.

    Args:
        root: Its root.

    Returns:
        Their places below it.
    """
    return {str(one.relative_to(root)) for one in root.rglob("*") if one.is_file()}


def _correct(desk: Desk, file_id: int) -> int:
    """Move the file to « Comet », as the preview says.

    Args:
        desk: The desk.
        file_id: The file.

    Returns:
        The correction.
    """
    seen = desk.preview(file_id, _TARGET).seen
    return desk.corrections.correct(desk.shelf.actor, file_id, _TARGET, seen=seen).id


def _owe(desk: Desk, folder: Path) -> Callable[[Path], bool]:
    """A torrent still owed its seeding, recorded as filed in a folder.

    Args:
        desk: The desk.
        folder: The folder.

    Returns:
        Whether the permit lets a path go.
    """
    store = build_acquire_store(AcquireConfig(db_path=desk.acquire_db))
    store.seed.add(
        SeedObligation(
            info_hash=_HASH,
            source_tracker="c411",
            dispatched_path=str(folder),
            min_seed_time_s=10**9,
            min_ratio=1.0,
            added_at=int(datetime.now(UTC).timestamp()),
        )
    )
    store.close()

    def may(path: Path) -> bool:
        """Ask the permit.

        Args:
            path: What would be deleted.

        Returns:
            Whether it may.
        """
        opened = build_acquire_store(AcquireConfig(db_path=desk.acquire_db))
        try:
            economy = {"c411": TrackerEconomyConfig(min_seed_time=10**9, min_ratio=1.0, target_ratio=2.0)}
            authority = build_delete_authority(opened, None, economy, event_bus=EventBus())
            return authority.may_delete(path) is ALLOW
        finally:
            opened.close()

    return may


def test_a_file_moves_to_another_show_with_what_is_its_own_and_comes_back(desk: Desk, orbit: int) -> None:
    """Video, subtitle, image and sheet take the other show's names; its neighbour stays; the undo gives all back."""
    comet = _comet(desk, desk.shelf.root)
    before = desk.tree()
    nfo = (desk.shelf.root / _SHOW / "Saison 01" / "S01E12 - Wrong.nfo").read_bytes()

    preview = desk.preview(orbit, _TARGET)

    assert (preview.block, preview.title, preview.episodes) == (None, "Comet", ("S1E2",))
    assert preview.folder == f"{_OTHER}/Saison 01"
    assert preview.copies_to is None
    assert desk.tree() == before

    done = _correct(desk, orbit)

    season, other = f"{_SHOW}/Saison 01", f"{_OTHER}/Saison 01"
    assert desk.tree() == {
        f"{season}/S01E01 - S1E1.mkv",
        f"{other}/S01E01 - S1E1.mkv",
        f"{other}/S01E02 - S1E2.mkv",
        f"{other}/S01E02 - S1E2.fr.srt",
        f"{other}/S01E02 - S1E2-thumb.jpg",
        f"{other}/S01E02 - S1E2.nfo",
    }
    assert desk.indexed(orbit) == (other, "S01E02 - S1E2.mkv", 1, 2)
    [item] = desk.shelf.index.conn.execute(
        "SELECT s.item_id FROM media_file f JOIN media_release r ON r.id = f.release_id"
        " JOIN episode e ON e.id = r.episode_id JOIN season s ON s.id = e.season_id WHERE f.id = ?",
        (orbit,),
    ).fetchone()
    assert item == comet
    written = (desk.shelf.root / other / "S01E02 - S1E2.nfo").read_text(encoding="utf-8")
    assert "<showtitle>Comet</showtitle>" in written and "hevc" in written
    assert "Of another episode" not in written
    assert desk.waiting() == []

    desk.undo(done)

    assert desk.tree() == before
    assert (desk.shelf.root / season / "S01E12 - Wrong.nfo").read_bytes() == nfo
    assert desk.indexed(orbit) == (season, "S01E12 - Wrong.mkv", 1, 12)


def test_an_episode_the_other_show_holds_is_said_and_never_replaced(desk: Desk, orbit: int) -> None:
    """The preview names what stands there; the act refuses; nothing moves."""
    _comet(desk, desk.shelf.root)
    before = desk.tree()

    preview = desk.preview(orbit, EpisodeTarget(1, 1, 1, ("tvdb", "777")))

    assert preview.block is CorrectionBlock.EPISODE_HELD
    assert preview.holds == ("S01E01 - S1E1.mkv",)
    assert desk.tree() == before


def test_a_show_the_library_does_not_hold_is_refused(desk: Desk, orbit: int) -> None:
    """No folder is made up."""
    assert desk.preview(orbit, EpisodeTarget(1, 2, 2, ("tvdb", "31337"))).block is CorrectionBlock.UNKNOWN_SHOW


def test_what_the_old_folder_owed_holds_the_new_place_too(desk: Desk, orbit: int) -> None:
    """A torrent filed into the show left refuses the deletion of the file's new place, and of the show entered."""
    _comet(desk, desk.shelf.root)
    may = _owe(desk, desk.shelf.root / _SHOW)
    assert may(desk.shelf.root / _OTHER)

    done = _correct(desk, orbit)

    assert not may(desk.shelf.root / _OTHER / "Saison 01" / "S01E02 - S1E2.mkv")
    assert not may(desk.shelf.root / _OTHER)
    assert not may(desk.shelf.root / _SHOW)

    desk.undo(done)

    assert not may(desk.shelf.root / _SHOW)


def test_a_refused_move_owes_nothing_at_the_new_place(desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch) -> None:
    """A rename that fails puts the files back, and nothing is recorded of the other show."""
    _comet(desk, desk.shelf.root)
    may = _owe(desk, desk.shelf.root / _SHOW)
    before = desk.tree()
    seen = desk.preview(orbit, _TARGET).seen
    real = episode_moves._rename_on_disk

    def fails(source: Path, dest: Path) -> None:
        """Refuse the NFO's rename."""
        if dest.name == "S01E02 - S1E2.nfo":
            raise OSError("no")
        real(source, dest)

    monkeypatch.setattr(episode_moves, "_rename_on_disk", fails)

    code, reason = _refusal(lambda: desk.corrections.correct(desk.shelf.actor, orbit, _TARGET, seen=seen))

    assert (code, reason) == (RefusalCode.LIBRARY_CORRECTION_REFUSED, "failed")
    assert desk.tree() == before
    assert may(desk.shelf.root / _OTHER)


@pytest.fixture
def second(desk: Desk, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A second disk holding « Comet »: a rename does not cross to it.

    Args:
        desk: The desk.
        tmp_path: The temporary directory.
        monkeypatch: Pytest's patcher, telling the two folders apart as two disks.

    Returns:
        Its root.
    """
    root = tmp_path / "Disk2" / "medias"
    root.mkdir(parents=True)
    desk.shelf.mounts.add(root.parent.resolve())
    desk.shelf.index.conn.execute(
        "INSERT INTO disk(id, uuid, label, mount_path, is_mounted) VALUES (2, 'u2', 'Disk2', ?, 1)", (str(root),)
    )
    _comet(desk, root, disk=2)

    def one_disk(one: Path, other: Path) -> bool:
        """Whether two directories are below the same temporary disk."""
        return one.is_relative_to(root) == other.is_relative_to(root)

    from personalscraper.app.library import episode_correction

    monkeypatch.setattr(episode_moves, "same_disk", one_disk)
    monkeypatch.setattr(episode_correction, "same_disk", one_disk)
    return root


def test_onto_another_disk_the_files_are_copied_checked_and_removed(desk: Desk, orbit: int, second: Path) -> None:
    """The preview says the disk; each file is on one disk only afterwards, the same bytes; the undo brings it back."""
    before, there = desk.tree(), _files(second)
    video = desk.shelf.root / _SHOW / "Saison 01" / "S01E12 - Wrong.mkv"
    video.write_bytes(b"the very bytes")
    desk.shelf.index.conn.execute("UPDATE media_file SET size_bytes = 14 WHERE id = ?", (orbit,))

    assert desk.preview(orbit, _TARGET).copies_to == "Disk2"
    assert desk.corrections.copies(orbit, _TARGET, desk.preview(orbit, _TARGET).seen)
    done = _correct(desk, orbit)

    assert desk.tree() == {f"{_SHOW}/Saison 01/S01E01 - S1E1.mkv"}
    moved = second / _OTHER / "Saison 01" / "S01E02 - S1E2.mkv"
    assert moved.read_bytes() == b"the very bytes"
    assert not [name for name in _files(second) if ".tm-moving" in name]
    assert desk.indexed(orbit)[:2] == (f"{_OTHER}/Saison 01", "S01E02 - S1E2.mkv")

    desk.undo(done)

    assert desk.tree() == before and _files(second) == there
    assert video.read_bytes() == b"the very bytes"


def test_a_disk_with_no_room_refuses_before_anything(desk: Desk, orbit: int, second: Path) -> None:
    """The floor of the library disks is kept."""
    desk.corrections._min_free_gb = 10**9

    assert desk.preview(orbit, _TARGET).block is CorrectionBlock.NO_SPACE


class _Cut(BaseException):
    """The process dies."""


def test_dead_in_the_first_copy_nothing_stands_and_nothing_is_left(
    desk: Desk, orbit: int, second: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The act is forgotten at the next display, and its half-written copy goes with it."""
    before, there = desk.tree(), _files(second)
    seen = desk.preview(orbit, _TARGET).seen

    def dies(source: Path, dest: Path) -> None:
        """Copy half, then die."""
        del source
        dest.write_bytes(b"ha")
        raise _Cut

    with monkeypatch.context() as dying:
        dying.setattr(episode_moves, "_put_back", lambda rename, done, follow_back: [])
        dying.setattr(shutil, "copyfile", dies)
        # A process that dies runs no ``finally`` either.
        dying.setattr(Path, "unlink", lambda self, missing_ok=False: None)
        with pytest.raises(_Cut):
            desk.corrections.correct(desk.shelf.actor, orbit, _TARGET, seen=seen)
    assert [name for name in _files(second) if name.endswith(".tm-moving")]

    assert desk.corrections.lately(desk.shelf.actor) == ()

    assert desk.tree() == before and _files(second) == there


def test_the_journey_that_brought_that_video_alone_names_its_new_folder(desk: Desk, orbit: int) -> None:
    """Its filed folder, and what its torrent owes, go to the other show, and come back with the file."""
    _comet(desk, desk.shelf.root)
    old, new = desk.shelf.root / _SHOW, desk.shelf.root / _OTHER
    may = _owe(desk, old)
    found = (old / "Saison 01" / "S01E12 - Wrong.mkv").stat()
    desk.store.tunnels.save(
        Tunnel(
            id=TunnelId("journey"),
            created_at=900,
            updated_at=900,
            info_hash=_HASH,
            state=TunnelState.DONE,
            filed_path=str(old),
            brought_files=(f"1:{found.st_size}:{found.st_mtime_ns}",),
        )
    )

    done = _correct(desk, orbit)

    journey = desk.store.tunnels.get(TunnelId("journey"))
    assert journey is not None and journey.filed_path == str(new)
    assert not may(new)

    desk.undo(done)

    journey = desk.store.tunnels.get(TunnelId("journey"))
    assert journey is not None and journey.filed_path == str(old)
    assert not may(old)


@pytest.mark.parametrize("cut", ["copying", "named", "removed"])
def test_a_cut_between_two_disks_leaves_one_file_after_the_undo(
    desk: Desk, orbit: int, second: Path, monkeypatch: pytest.MonkeyPatch, cut: str
) -> None:
    """Dead while it copies, once the copy is named, or once the original is gone: the undo ends with one of each."""
    before, there = desk.tree(), _files(second)
    seen = desk.preview(orbit, _TARGET).seen
    named = episode_moves._rename_on_disk
    real_copy = shutil.copyfile
    removed = episode_moves._carry_across

    def dies_copying(source: Path, dest: Path) -> None:
        """Copy half, then die."""
        if source.suffix == ".srt":
            dest.write_bytes(b"sub")
            raise _Cut
        real_copy(source, dest)

    def dies_named(source: Path, dest: Path) -> None:
        """Name the copy, then die."""
        named(source, dest)
        if dest.suffix == ".srt":
            raise _Cut

    def dies_removed(source: Path, dest: Path) -> None:
        """Move one file whole, then die."""
        removed(source, dest)
        raise _Cut

    with monkeypatch.context() as dying:
        # A process that dies runs no handler: nothing is put back.
        dying.setattr(episode_moves, "_put_back", lambda rename, done, follow_back: [])
        if cut == "copying":
            dying.setattr(shutil, "copyfile", dies_copying)
        elif cut == "named":
            dying.setattr(episode_moves, "_rename_on_disk", dies_named)
        else:
            dying.setattr(episode_moves, "_carry_across", dies_removed)
        with pytest.raises(_Cut):
            desk.corrections.correct(desk.shelf.actor, orbit, _TARGET, seen=seen)

    [standing] = desk.corrections.lately(desk.shelf.actor)
    assert (standing.state, standing.block) == (CorrectionState.STOPPED, None)

    desk.undo(standing.id)

    assert desk.tree() == before and _files(second) == there
    assert desk.corrections.lately(desk.shelf.actor) == ()


def _dies_after_the_video(desk: Desk, file_id: int, monkeypatch: pytest.MonkeyPatch) -> None:
    """Carry the move out up to the video's own rename, then die.

    Args:
        desk: The desk.
        file_id: The file.
        monkeypatch: Pytest's patcher.
    """
    seen = desk.preview(file_id, _TARGET).seen
    real = episode_moves._rename_on_disk

    def dies(source: Path, dest: Path) -> None:
        """Rename, then stop the process."""
        real(source, dest)
        raise KeyboardInterrupt

    with monkeypatch.context() as dying:
        dying.setattr(episode_moves, "_rename_on_disk", dies)
        with pytest.raises(KeyboardInterrupt):
            desk.corrections.correct(desk.shelf.actor, file_id, _TARGET, seen=seen)


def test_closing_a_stopped_move_still_protects_the_video_where_it_is(
    desk: Desk, orbit: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The old name is taken again: the correction is closed as it is, and what was owed holds the video still."""
    _comet(desk, desk.shelf.root)
    may = _owe(desk, desk.shelf.root / _SHOW)
    _dies_after_the_video(desk, orbit, monkeypatch)
    (desk.shelf.root / _SHOW / "Saison 01" / "S01E12 - Wrong.mkv").write_bytes(b"another one")
    moved = desk.shelf.root / _OTHER / "Saison 01" / "S01E02 - S1E2.mkv"
    assert moved.is_file()
    [left] = desk.corrections.lately(desk.shelf.actor)

    desk.corrections.dismiss(desk.shelf.actor, left.id, seen=left.seen)

    assert not may(moved)


def test_two_folders_of_one_name_on_two_disks_carry_what_is_owed(desk: Desk, orbit: int, second: Path) -> None:
    """A folder of the same name on another disk is another folder: the video is protected there."""
    shutil.move(second / _OTHER, second / _SHOW)
    conn = desk.shelf.index.conn
    conn.execute("UPDATE path SET rel_path = replace(rel_path, ?, ?) WHERE disk_id = 2", (_OTHER, _SHOW))
    may = _owe(desk, desk.shelf.root / _SHOW)

    _correct(desk, orbit)

    assert not may(second / _SHOW / "Saison 01" / "S01E02 - S1E2.mkv")


def test_a_refused_undo_removes_nothing_when_the_old_place_holds_a_copy_again(
    desk: Desk, orbit: int, second: Path
) -> None:
    """A whole correction whose file was copied back by hand: the undo refuses and both stay."""
    video = desk.shelf.root / _SHOW / "Saison 01" / "S01E12 - Wrong.mkv"
    done = _correct(desk, orbit)
    filed = second / _OTHER / "Saison 01" / "S01E02 - S1E2.mkv"
    shutil.copy2(filed, video)

    _refusal(lambda: desk.undo(done))

    assert filed.is_file() and video.is_file()
