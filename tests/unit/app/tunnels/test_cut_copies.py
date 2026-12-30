"""A new medium's copy cut on one disk while another has more room by then: taken up there, else gone once filed.

The show, the disks, the copy's record, the journal and the journeys' store are real; the test says the free space.
"""

from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path

import pytest

from personalscraper.app.store.store import AppStore
from personalscraper.app.tunnels.model import BlockReason
from personalscraper.app.tunnels.steps import TunnelRunOutcome
from personalscraper.app.tunnels.video_owners import videos_brought
from personalscraper.conf import ids as CID
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.disks import DiskConfig
from personalscraper.dispatch.commit_record import Commit, Filing
from personalscraper.dispatch.copy_hold import copy_running, holding_copy
from personalscraper.dispatch.crash_recovery import dispatch_tmp_dir
from personalscraper.dispatch.disk_scanner import DiskStatus
from personalscraper.dispatch.dispatcher import Dispatcher
from tests._destruction_journal import RecordingJournal
from tests.dispatch.test_filing_precedence import config as one_disk
from tests.dispatch.test_filing_precedence import disk
from tests.unit.app.tunnels.test_unplaced_journeys import _journey, _read, _staged, run, store

__all__ = ["disk", "one_disk", "run", "store"]

_VIDEO = "Saison 01/S01E01 - Pilot.mkv"
_RELEASE = "Drift.S01E01.1080p.WEB-GRP"

pytestmark = pytest.mark.skipif(shutil.which("rsync") is None, reason="needs the rsync binary")


@pytest.fixture
def second(tmp_path: Path) -> Path:
    """The other disk's root.

    Args:
        tmp_path: The test's directory.

    Returns:
        It.
    """
    root = tmp_path / "Disk2"
    root.mkdir()
    return root


@pytest.fixture
def config(one_disk: Config, disk: Path, second: Path) -> Config:
    """A config with two disks that take shows.

    Args:
        one_disk: The config with one.
        disk: The first.
        second: The second.

    Returns:
        It.
    """
    disks = [
        DiskConfig(id=name, path=root, categories=[CID.MOVIES, CID.TV_SHOWS])
        for name, root in (("disk1", disk), ("disk2", second))
    ]
    return one_disk.model_copy(update={"disks": disks})


@pytest.fixture
def free(monkeypatch: pytest.MonkeyPatch) -> dict[str, float]:
    """The free space of each disk, in GB; a disk left out is not mounted.

    Args:
        monkeypatch: The test's monkeypatch.

    Returns:
        What the test changes.
    """
    said = {"disk1": 200.0, "disk2": 100.0}

    def status(one: DiskConfig) -> DiskStatus:
        """What is said of a disk."""
        return DiskStatus(config=one, free_space_gb=said.get(one.id, 0.0), is_mounted=one.id in said)

    monkeypatch.setattr("personalscraper.dispatch._item.get_disk_status", status)
    monkeypatch.setattr("personalscraper.dispatch.begun_copies.get_disk_status", status)
    return said


@pytest.fixture
def journal(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str | None]]:
    """The path and the detail of each row the destructive journal takes.

    Args:
        monkeypatch: The test's monkeypatch.

    Returns:
        The rows.
    """
    rows: list[tuple[str, str | None]] = []
    monkeypatch.setattr(
        RecordingJournal, "record", lambda _self, *, path, detail=None, **_said: rows.append((str(path), detail))
    )
    return rows


@pytest.fixture
def cut(
    config: Config,
    disk: Path,
    store: AppStore,
    run: Callable[..., TunnelRunOutcome],
    free: dict[str, float],
    journal: list[tuple[str, str | None]],
    monkeypatch: pytest.MonkeyPatch,
) -> Path:
    """A show half copied onto the first disk when its worker was killed.

    Args:
        config: The config.
        disk: The first disk.
        store: The store.
        run: Runs a journey.
        free: The free space.
        journal: The journal.
        monkeypatch: The test's monkeypatch.

    Returns:
        The stage left there.
    """
    show = _staged(config)
    (show / _VIDEO).write_bytes(b"0" * 1000)
    store.tunnels.save(_journey("a", _RELEASE, show, brought_files=videos_brought(show)))
    stage = dispatch_tmp_dir(disk / config.category(CID.TV_SHOWS).folder_name / show.name)

    def half(_source: Path, tmp: Path, **_options: object) -> bool:
        """Copy half of the video, then the process ends."""
        (tmp / _VIDEO).parent.mkdir(parents=True)
        (tmp / _VIDEO).write_bytes(b"0" * 500)
        raise SystemExit(137)

    with monkeypatch.context() as killed:
        killed.setattr(Dispatcher, "_rsync", staticmethod(half))
        with pytest.raises(SystemExit):
            run("a")
    assert (stage / _VIDEO).stat().st_size == 500
    return stage


def _filed(root: Path) -> list[int]:
    """The size of the show's video on a disk.

    Args:
        root: The disk.

    Returns:
        It, in a list; empty when it is not there.
    """
    return [one.stat().st_size for one in root.rglob("S01E01 - Pilot.mkv")]


def _left(root: Path) -> list[str]:
    """The hidden entries at a disk's root.

    Args:
        root: The disk.

    Returns:
        Their names.
    """
    return [one.name for one in root.iterdir() if one.name.startswith(".tmp_")]


def test_the_copy_goes_on_where_it_was_begun(
    cut: Path, disk: Path, second: Path, free: dict[str, float], run: Callable[..., TunnelRunOutcome]
) -> None:
    """The other disk has more room by then: the first is there with room, and takes the show all the same."""
    free.update(disk1=100.0, disk2=200.0)

    assert run("a") is TunnelRunOutcome.DONE

    assert _filed(disk) == [1000] and _filed(second) == [] and _left(disk) == []


def test_what_is_copied_is_room_the_disk_has(
    cut: Path, disk: Path, free: dict[str, float], run: Callable[..., TunnelRunOutcome]
) -> None:
    """The disk's free space alone is a little under what the show needs, and its half is there."""
    free.clear()
    free["disk1"] = 1800 / 1024**3

    assert run("a") is TunnelRunOutcome.DONE
    assert _filed(disk) == [1000]


def test_a_cut_filing_that_waits_for_room_waits_for_the_rest_alone(
    cut: Path, disk: Path, store: AppStore, free: dict[str, float], run: Callable[..., TunnelRunOutcome]
) -> None:
    """No disk has the room: the wait says what is copied and where, so its lift counts it. Before, it asked all of it."""
    free.clear()
    free.update(disk1=900 / 1024**3, disk2=1300 / 1024**3)

    assert run("a") is TunnelRunOutcome.BLOCKED

    blocked = _read(store, "a")
    assert blocked.block_reason is BlockReason.LIBRARY_FULL and blocked.block_details is not None
    assert (blocked.block_details["copied_gb"], blocked.block_details["copied_disk"]) == (500 / 1024**3, "disk1")


@pytest.mark.parametrize("known", ["by-the-journey", "by-its-staged-files"])
def test_what_was_begun_goes_once_the_show_is_filed_elsewhere(
    cut: Path,
    disk: Path,
    second: Path,
    store: AppStore,
    free: dict[str, float],
    journal: list[tuple[str, str | None]],
    run: Callable[..., TunnelRunOutcome],
    known: str,
) -> None:
    """The first disk has no room left: the show is filed on the other, and the half copy goes, traced."""
    free["disk1"] = 1e-9
    if known == "by-its-staged-files":
        journey = _read(store, "a")
        journey.brought_files = ()
        store.tunnels.save(journey)

    assert run("a") is TunnelRunOutcome.DONE

    assert _filed(second) == [1000] and _filed(disk) == [] and _left(disk) == []
    rows = [detail for path, detail in journal if path == str(cut)]
    assert len(rows) == 2 and rows[0] is not None and rows[1] is not None and rows[0].endswith(rows[1])


def test_what_was_begun_on_a_disk_away_goes_at_a_later_filing(
    cut: Path,
    disk: Path,
    second: Path,
    config: Config,
    store: AppStore,
    free: dict[str, float],
    run: Callable[..., TunnelRunOutcome],
) -> None:
    """The disk is back when the next episode is filed: the journey filed before proves whose half copy it is."""
    del free["disk1"]
    assert run("a") is TunnelRunOutcome.DONE
    assert _filed(second) == [1000] and cut.is_dir()

    free["disk1"] = 1.0
    other = _staged(config)
    for one in (other / "Saison 01").iterdir():
        one.rename(one.with_name(one.name.replace("S01E01 - Pilot", "S01E02 - Second")))
    store.tunnels.save(_journey("b", "Drift.S01E02.1080p.WEB-GRP", other, chosen_at=200))
    assert run("b") is TunnelRunOutcome.DONE

    assert not cut.exists() and _left(disk) == []


def test_the_records_of_the_copies_that_are_over_go_at_the_next_filing(
    cut: Path, second: Path, free: dict[str, float], run: Callable[..., TunnelRunOutcome]
) -> None:
    """One left behind, its stage gone, stayed: the batch alone, run by hand, ever took it away."""
    free["disk1"] = 1e-9
    over = second / ".tmp_copy_0123abcd"
    over.write_text('{"stage": ".tmp_dispatch_3_tv_Elsewhere (2020)", "files": {"a.mkv": [1, 2, 3]}}')
    resumable = cut.parent / ".tmp_copy_4567abcd"
    resumable.write_text(over.read_text().replace(".tmp_dispatch_3_tv_Elsewhere (2020)", "a stage"))
    (cut.parent / "a stage").mkdir()

    with holding_copy(second / ".tmp_dispatch_3_tv_Written (2021)"):
        [_, written] = sorted(second.glob(".tmp_copy_*"), key=lambda one: one != over)
        assert run("a") is TunnelRunOutcome.DONE
        assert _left(second) == [written.name], "a copy that begins has no stage yet"

    assert _left(second) == [] and _left(cut.parent) == [resumable.name]


@pytest.mark.parametrize("doubt", ["no-record", "another-release", "being-written", "being-placed"])
def test_a_half_copy_nothing_proves_is_kept(
    cut: Path,
    disk: Path,
    second: Path,
    free: dict[str, float],
    journal: list[tuple[str, str | None]],
    run: Callable[..., TunnelRunOutcome],
    config: Config,
    tmp_path: Path,
    doubt: str,
) -> None:
    """Its name is the show's, and nothing else: it stays, and the show is filed on the other disk."""
    free["disk1"] = 1e-9
    if doubt == "no-record":
        [record] = disk.glob(".tmp_copy_*")
        record.unlink()
    elif doubt == "another-release":
        video = config.paths.staging_dir / "002-TVSHOWS" / "Drift (2020)" / _VIDEO
        video.unlink()
        video.write_bytes(b"1" * 1001)

    if doubt == "being-written":
        with holding_copy(cut):
            assert copy_running(cut)
            assert run("a") is TunnelRunOutcome.DONE
    elif doubt == "being-placed":
        # Another worker, alive, has written down that it places its files from there.
        placing = Filing(config.paths.data_dir, "another")
        placing.write(Commit("new", tmp_path / "Drift", disk / "tv" / "Drift", cut, None, {_VIDEO: 500}))
        try:
            assert run("a") is TunnelRunOutcome.DONE
        finally:
            placing.forget()
    else:
        assert run("a") is TunnelRunOutcome.DONE

    assert _filed(second) == [1001 if doubt == "another-release" else 1000] and (cut / _VIDEO).stat().st_size == 500
    assert [path for path, _ in journal if path == str(cut)] == []
