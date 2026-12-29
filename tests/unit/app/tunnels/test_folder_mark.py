"""A process killed between a rename and its record: the relaunch finds the folder, or says what it does not know."""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from types import SimpleNamespace

import pytest

from personalscraper.acquire.store import ConcreteAcquireStore
from personalscraper.app.store.store import AppStore
from personalscraper.app.tunnels.arrivals import ArrivalWatch, StagingTree
from personalscraper.app.tunnels.blocks import step_reason_kept
from personalscraper.app.tunnels.closures import VanishedTunnels
from personalscraper.app.tunnels.folder_mark import bears, find_marked, mark_of
from personalscraper.app.tunnels.model import BlockReason, ClosureReason, Tunnel, TunnelState
from personalscraper.app.tunnels.steps import TunnelRunOutcome
from personalscraper.conf.models.config import Config
from personalscraper.core.delete_permit import ALLOW
from personalscraper.core.event_bus import EventBus
from personalscraper.core.folder_renames import rename_folder
from personalscraper.reports.reasons import StepReasonCode
from tests.unit.app.tunnels.test_rename_records import _HASH, _authority, _recorded, acquire, config, disk
from tests.unit.app.tunnels.test_unplaced_journeys import _journey, _read, _staged, run, store

__all__ = ["acquire", "config", "disk", "run", "store"]

_NAMING = "personalscraper.app.tunnels.renames.Following.renamed"


def _killed(*_heard: object) -> None:
    """The process ends as soon as the folder is renamed, before any record follows.

    Raises:
        SystemExit: Always.
    """
    raise SystemExit(137)


@pytest.fixture
def cut_short(
    config: Config,
    store: AppStore,
    run: Callable[..., TunnelRunOutcome],
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[Path, Path]:
    """A show whose verification renamed it, then was killed.

    Args:
        config: The config.
        store: The store.
        run: Runs a journey.
        monkeypatch: The test's monkeypatch.

    Returns:
        The name its journey stands on, and the one it has.
    """
    named = _staged(config)
    former = named.rename(named.with_name("Drift"))
    store.tunnels.save(_journey("a", "Drift.S01E01.1080p.WEB-GRP", former))
    with monkeypatch.context() as killed:
        killed.setattr(_NAMING, _killed)
        with pytest.raises(SystemExit):
            run("a")
    assert named.is_dir() and not former.exists() and _read(store, "a").staging_path == str(former)
    return former, named


def test_the_relaunch_finds_the_folder_and_its_records_follow(
    disk: Path,
    store: AppStore,
    acquire: ConcreteAcquireStore,
    run: Callable[..., TunnelRunOutcome],
    cut_short: tuple[Path, Path],
) -> None:
    """The medium is filed, its provenance and its obligation name the library: no « files absent »."""
    _recorded(acquire, cut_short[0])
    authority = _authority(acquire)

    outcome = run("a", SimpleNamespace(store=acquire, delete_authority=authority))

    ended, owed, row = _read(store, "a"), acquire.seed.find_active_by_hash(_HASH), acquire.provenance.by_hash(_HASH)
    assert outcome is TunnelRunOutcome.DONE and ended.filed_path is not None and ended.folder_mark is None
    assert owed is not None and owed.dispatched_path == ended.filed_path
    assert row is not None and row.dispatch_path == ended.filed_path
    assert authority.may_delete(Path(ended.filed_path)) is not ALLOW


def test_a_folder_nothing_proves_is_said_unknown_each_time_and_found_once_back(
    disk: Path, store: AppStore, run: Callable[..., TunnelRunOutcome], cut_short: tuple[Path, Path], tmp_path: Path
) -> None:
    """Another folder there is not taken for it; the journey blocks, never closes, and takes its folder up again."""
    former, named = cut_short
    away = named.rename(tmp_path / "away")
    other = named.with_name("Drift (2021)")
    other.mkdir()
    (other / "S01E01.mkv").write_bytes(b"another show")

    for _ in range(2):
        assert run("a") is TunnelRunOutcome.BLOCKED
        blocked = _read(store, "a")
        reason = step_reason_kept(blocked.block_details)
        assert blocked.block_reason is BlockReason.STEP_ERROR and blocked.staging_path == str(former)
        assert reason is not None and reason.code is StepReasonCode.FOLDER_LOST and reason.params == {"name": "Drift"}
        blocked.resume(2000)
        store.tunnels.save(blocked)
    assert (other / "S01E01.mkv").is_file()

    away.rename(former)
    assert run("a") is TunnelRunOutcome.DONE


def test_a_volume_not_mounted_when_the_journey_is_relaunched_erases_no_proof(
    disk: Path,
    store: AppStore,
    run: Callable[..., TunnelRunOutcome],
    cut_short: tuple[Path, Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The machine restarts and the journey runs before its disk is there: it waits, then finds its renamed folder."""
    category = cut_short[1].parent
    away = category.rename(tmp_path / "unmounted")
    with monkeypatch.context() as unmounted:
        unmounted.setattr("personalscraper.app.tunnels.kernels.volume_of", lambda _path: "/Volumes/not-mounted-here")
        assert run("a") is TunnelRunOutcome.BLOCKED
    waiting = _read(store, "a")
    assert waiting.block_reason is BlockReason.CONTENT_MISSING

    away.rename(category)
    waiting.resume(2000)
    store.tunnels.save(waiting)

    assert run("a") is TunnelRunOutcome.DONE


def test_a_step_that_replaced_the_files_before_renaming_is_found_too(
    config: Config, disk: Path, store: AppStore, run: Callable[..., TunnelRunOutcome], monkeypatch: pytest.MonkeyPatch
) -> None:
    """An archive extracted then deleted: the folder is proved by what it holds when it is renamed, not before."""
    named = _staged(config)
    former = named.rename(named.with_name("Drift"))
    [episode] = [one for one in former.rglob("*.mkv")]
    archive = former / "Drift.S01E01.rar"
    archive.write_bytes(b"0" * 1_000_000)
    store.tunnels.save(_journey("a", "Drift.S01E01.1080p.WEB-GRP", former))

    def _extracted(old: Path, new: Path) -> None:
        """The archive gives its file and goes, then the folder is renamed."""
        content = (old / episode.relative_to(former)).read_bytes()
        archive.unlink()
        (old / episode.relative_to(former)).unlink()
        (old / episode.relative_to(former)).write_bytes(content)
        rename_folder(old, new)

    with monkeypatch.context() as killed:
        killed.setattr("personalscraper.verify.checks.naming.rename_folder", _extracted)
        killed.setattr(_NAMING, _killed)
        with pytest.raises(SystemExit):
            run("a")
    assert not former.exists() and named.is_dir()

    assert run("a") is TunnelRunOutcome.DONE


def test_a_folder_removed_while_no_step_ran_is_still_said_gone(
    config: Config, disk: Path, store: AppStore, run: Callable[..., TunnelRunOutcome], tmp_path: Path
) -> None:
    """A step that ended leaves no mark: the files are gone, and the journey closes so."""
    show = _staged(config)
    store.tunnels.save(_journey("a", "Drift.S01E01.1080p.WEB-GRP", show))
    show.rename(tmp_path / "away")

    assert run("a") is TunnelRunOutcome.CLOSED
    assert _read(store, "a").closure_reason is ClosureReason.FILES_ABSENT


def test_the_journeys_beside_it_are_neither_closed_nor_left_behind(
    config: Config,
    disk: Path,
    store: AppStore,
    run: Callable[..., TunnelRunOutcome],
    cut_short: tuple[Path, Path],
) -> None:
    """One waiting on its identity over the same folder is not closed by the sweep, and follows the folder found."""
    former, named = cut_short
    (named / "Drift.S01E02.mkv").write_bytes(b"second")
    beside = _journey("b", "Drift.S01E02.1080p.WEB-GRP", former)
    beside.state, beside.block_reason = TunnelState.BLOCKED, BlockReason.IDENTITY_PENDING
    store.tunnels.save(beside)
    sweep = VanishedTunnels(
        tunnels=store.tunnels, data_dir=config.paths.data_dir, event_bus=EventBus(), writer_running=lambda: False
    )

    assert not sweep.folder_gone(_read(store, "b"))
    run("a")
    assert _read(store, "b").staging_path == str(named)


def test_the_renamed_folder_opens_no_second_journey(
    config: Config, store: AppStore, cut_short: tuple[Path, Path]
) -> None:
    """The arrivals read the folder under its new name as the journey's own; a dropped one still opens one."""
    dropped = cut_short[1].with_name("Basalt (2021)")
    dropped.mkdir()
    (dropped / "Basalt.S01E01.mkv").write_bytes(b"dropped")
    opened: list[Tunnel] = []
    watch = ArrivalWatch(
        tunnels=store.tunnels,
        service=SimpleNamespace(open=lambda _actor, tunnel, _trigger: opened.append(tunnel)),  # type: ignore[arg-type]
        actor=lambda: None,  # type: ignore[arg-type, return-value]
        folders=StagingTree(config),
        ingested=lambda: None,  # type: ignore[arg-type, return-value]
        grabs=SimpleNamespace(),  # type: ignore[arg-type]
        scope=None,
        settle_s=10,
        staging_root=PurePosixPath(config.paths.staging_dir),
        quiet=lambda: True,
    )
    now = time.time()

    stills = [[Path(folder.path).name for folder in watch._dropped(now + later)] for later in (0, 5, 60)]

    assert stills[-1] == ["Basalt (2021)"]


def test_a_mark_tells_a_folder_from_any_other(tmp_path: Path) -> None:
    """A rename keeps it, whatever is written beside; another inode or another file does not bear it."""
    folder = tmp_path / "Quarry"
    folder.mkdir()
    assert mark_of(folder) is None and mark_of(tmp_path / "missing") is None
    (folder / "film.mkv").write_bytes(b"0" * 64)
    mark = mark_of(folder)
    assert mark is not None
    renamed = folder.rename(tmp_path / "Quarry (2019)")
    (renamed / "film.mkv").rename(renamed / "Quarry (2019).mkv")
    (renamed / "sheet.nfo").write_text("<movie/>")

    assert bears(renamed, mark) and find_marked(folder, [mark]) == renamed
    copy = tmp_path / "copy"
    copy.mkdir()
    (copy / "film.mkv").write_bytes(b"0" * 64)
    assert not bears(copy, mark)
    (renamed / "Quarry (2019).mkv").rename(copy / "taken.mkv")
    assert not bears(renamed, mark) and find_marked(folder, [mark]) is None


def test_a_process_killed_half_way_through_a_change_of_case_finds_its_folder_by_its_name(
    config: Config, disk: Path, store: AppStore, run: Callable[..., TunnelRunOutcome]
) -> None:
    """The folder takes the name its journey stands on back, before anything reads the half-way one as a title."""
    named = _staged(config)
    store.tunnels.save(_journey("a", "Drift.S01E01.1080p.WEB-GRP", named))
    named.rename(named.with_name(f"{named.name}.case-rename-tmp"))

    assert run("a") is TunnelRunOutcome.DONE

    filed = _read(store, "a").filed_path
    assert filed is not None and Path(filed).name == named.name
