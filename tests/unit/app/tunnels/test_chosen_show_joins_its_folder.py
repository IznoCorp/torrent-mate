"""A show a person identified joins the folder its medium has in the staging, never one that bears its name only.

Real folders, the real scrape and the real records: only the provider and the artwork are stood in for.
"""

from __future__ import annotations

import itertools
import unicodedata
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest

from personalscraper.acquire.store import ConcreteAcquireStore
from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.store.store import AppStore
from personalscraper.app.tunnels.decisions import OperatorChoice
from personalscraper.app.tunnels.first_folder import sheet_settled
from personalscraper.app.tunnels.kernels import EngineKernels
from personalscraper.app.tunnels.lifts import LiftProbes, LiftWatch
from personalscraper.app.tunnels.model import ClosureReason, Rung, TunnelId
from personalscraper.app.tunnels.service import TunnelService
from personalscraper.app.tunnels.steps import TunnelRunContext, TunnelRunOutcome, run_tunnel
from personalscraper.conf.models.config import Config
from personalscraper.conf.staging import find_ingest_dir, staging_path
from personalscraper.core.event_bus import EventBus
from personalscraper.lock import acquire_tunnel_lock, release_tunnel_lock, tunnel_locks_dir_for
from personalscraper.reports.reasons import StepReasonCode
from personalscraper.scraper.scraper import Scraper
from tests.dispatch.test_filing_precedence import config, disk
from tests.unit.app.tunnels.test_rename_records import _HASH, _authority, _kernels, _recorded, acquire
from tests.unit.app.tunnels.test_unplaced_journeys import _RAW_11, _journey, _read, _staged, run, store

__all__ = ["acquire", "config", "disk", "run", "store"]

_RAW_02 = "Derive.S01E02.1080p.WEB-GRP"
_TVDB = 403245


@pytest.fixture
def scrape(
    config: Config, store: AppStore, acquire: ConcreteAcquireStore, monkeypatch: pytest.MonkeyPatch
) -> Callable[[str], TunnelRunOutcome]:
    """Run the scrape of a journey whose folder a person said is the show ``Drift (2020)``.

    Args:
        config: The config.
        store: The journeys.
        acquire: The torrents' records.
        monkeypatch: The test's monkeypatch.

    Returns:
        What runs one by its id.
    """
    sheet = {
        "id": 5,
        "name": "Drift",
        "original_name": "Drift",
        "genres": [{"name": "Drama"}],
        "first_air_date": "2020-01-01",
        "external_ids": {"tvdb_id": _TVDB, "imdb_id": "tt123"},
        "images": {"posters": [], "backdrops": []},
        "seasons": [],
    }
    monkeypatch.setattr("personalscraper.scraper.tv_service_write.fetch_show_data", lambda *_a, **_k: (sheet, None))
    monkeypatch.setattr(Scraper, "_apply_external_ids", lambda *_a, **_k: None)
    monkeypatch.setattr(Scraper, "_xref_enrichment", lambda *_a, **_k: None)
    monkeypatch.setattr(Scraper, "_classify_item", lambda *_a, **_k: "tv_shows")
    monkeypatch.setattr(
        "personalscraper.scraper.artwork.ArtworkDownloader.download_tvshow_artwork", lambda *_a, **_k: []
    )

    def episodes(_scraper: Scraper, *_a: object, **_k: object) -> dict[tuple[int, int], dict[str, str]]:
        """Say the show's episodes; the folder joined is held while its files are put in place."""
        show = config.paths.staging_dir / "002-TVSHOWS" / "Drift (2020)"
        if (show / "Derive").is_dir():  # joined; a folder that only took the show's name is held under its own
            assert acquire_tunnel_lock(show, lambda: False, tunnel_locks_dir_for(config.paths.data_dir)) is None
        return {
            (1, 1): {"title": "Pilot", "still_path": "", "tvdb_episode_id": "9001"},
            (1, 2): {"title": "Two", "still_path": "", "tvdb_episode_id": "9002"},
        }

    monkeypatch.setattr(Scraper, "_build_episode_map", episodes)
    choice = OperatorChoice("tvshow", "tvdb", _TVDB)
    monkeypatch.setattr(
        EngineKernels,
        "_decisions",
        lambda _self: SimpleNamespace(operator_choice=lambda _folder: choice, of_folder=lambda _folder: None),
    )

    clock = itertools.count(1000).__next__

    def one(name: str) -> TunnelRunOutcome:
        """Run one journey's scrape.

        Args:
            name: Its id.

        Returns:
            How its run ended.
        """
        context = TunnelRunContext(
            tunnels=store.tunnels,
            kernels={Rung.SCRAPE: _kernels(config, store, acquire).scrape},
            data_dir=config.paths.data_dir,
            event_bus=EventBus(),
            clock=clock,
            writer_running=lambda: False,
        )
        return run_tunnel(TunnelId(name), context)

    return one


def _sorted(
    config: Config, store: AppStore, acquire: ConcreteAcquireStore, name: str, release: str, *files: str
) -> Path:
    """Ingest a release and file it as the real sort does, under a folder named by its title, on its journey's scrape.

    Args:
        config: The config.
        store: The journeys.
        acquire: The torrents' records.
        name: The journey's id; its torrent's hash is made of it.
        release: The release's name.
        *files: The videos of its folder; none is a release of one file.

    Returns:
        The folder it was sorted into.
    """
    arrived = staging_path(config, find_ingest_dir(config)) / (release if files else f"{release}.mkv")
    arrived.parent.mkdir(parents=True, exist_ok=True)
    if files:
        arrived.mkdir()
    for file in [arrived / f"{one}.mkv" for one in files] or [arrived]:
        file.write_bytes(file.name.encode())
    journey = _journey(name, release, arrived)
    folder = _kernels(config, store, acquire).sort(journey, arrived)
    assert folder is not None
    journey.staging_path = str(folder)
    journey.advance(Rung.SCRAPE, 952)
    store.tunnels.save(journey)
    return folder


def _incoming(config: Config, store: AppStore, acquire: ConcreteAcquireStore) -> Path:
    """Stage a release of another title beside the show: an episode the scrape places, and one it does not.

    Args:
        config: The config.
        store: The journeys.
        acquire: The torrents' records.

    Returns:
        Its folder.
    """
    return _sorted(config, store, acquire, "a", _RAW_02, _RAW_02, _RAW_11)


def test_it_joins_the_folder_whose_sheet_says_the_same_show(
    config: Config, store: AppStore, acquire: ConcreteAcquireStore, scrape: Callable[[str], TunnelRunOutcome]
) -> None:
    """« Associer » on S01E02 beside « Maid (2021) » was refused for ever (dev replay, 2026-12-28)."""
    show = _staged(config)
    folder = _incoming(config, store, acquire)
    _recorded(acquire, folder)

    assert scrape("a") is TunnelRunOutcome.DONE

    assert not folder.exists()
    assert (show / "Saison 01" / "S01E02 - Two.mkv").read_bytes() == f"{_RAW_02}.mkv".encode()
    assert (show / "Saison 01" / "S01E01 - Pilot.mkv").is_file()
    assert (show / "Derive" / _RAW_02 / f"{_RAW_11}.mkv").is_file()
    row = acquire.provenance.by_hash(_HASH)
    assert (_read(store, "a").staging_path, row and row.current_path) == (str(show), str(show))
    lock = acquire_tunnel_lock(show, lambda: False, tunnel_locks_dir_for(config.paths.data_dir))
    assert lock is not None
    release_tunnel_lock(lock)


@pytest.mark.parametrize("sheet", [None, "999"], ids=["no-sheet", "another-show"])
def test_a_name_alone_joins_nothing(
    config: Config,
    store: AppStore,
    acquire: ConcreteAcquireStore,
    scrape: Callable[[str], TunnelRunOutcome],
    sheet: str | None,
) -> None:
    """The folder that bears the name proves no identity, or proves another: both keep their files."""
    show = _staged(config)
    nfo = show / "tvshow.nfo"
    said = nfo.read_text()
    nfo.unlink()
    if sheet is not None:
        nfo.write_text(said.replace(str(_TVDB), sheet))
    folder = _incoming(config, store, acquire)
    before = {path: path.read_bytes() for path in show.parent.rglob("*") if path.is_file()}

    assert scrape("a") is TunnelRunOutcome.BLOCKED

    assert {path: path.read_bytes() for path in show.parent.rglob("*") if path.is_file()} == before
    assert _read(store, "a").staging_path == str(folder)
    assert StepReasonCode.SCRAPE_MERGE_IDENTITY_UNVERIFIED in str(_read(store, "a").block_details)


@pytest.mark.parametrize("then", ["its-sheet-written", "filed", "ended-without-a-sheet"])
def test_it_waits_for_the_sheet_another_journey_is_to_write(
    config: Config,
    store: AppStore,
    acquire: ConcreteAcquireStore,
    scrape: Callable[[str], TunnelRunOutcome],
    then: str,
) -> None:
    """« Top Chef (2025) » scraped before « Top Chef (2010) » had its sheet was asked of a person (2026-12-30)."""
    show = _staged(config)
    said = (show / "tvshow.nfo").read_text()
    (show / "tvshow.nfo").unlink()
    first = _journey("p", "Drift.S01E01.1080p.WEB-GRP", show)
    first.advance(Rung.SCRAPE, 952)
    store.tunnels.save(first)
    folder = _incoming(config, store, acquire)
    before = _tree(config)
    service = TunnelService(store=store, event_bus=EventBus(), clock=lambda: 3000.0)
    ceiling = InstanceCeiling(forbidden=frozenset(), read_only=False)
    actor = Actor.system(ceiling, account_id=AccountId("account-admin"), name="admin")
    locks = tunnel_locks_dir_for(config.paths.data_dir)
    watch = LiftWatch(
        store.tunnels,
        resume=lambda _tunnel: None,
        recheck=lambda tunnel: service.recheck(actor, tunnel),
        sheet_settled=lambda tunnel: sheet_settled(tunnel, store.tunnels, locks),
    )

    def asked() -> int:
        """Let the watch look once.

        Returns:
            How many runs of the journey are asked.
        """
        watch.tick(cast(LiftProbes, None), 3000)
        return len(store.runs.open_for_tunnel(TunnelId("a")))

    assert scrape("a") is TunnelRunOutcome.WAITING
    assert _tree(config) == before
    assert asked() == 0

    if then == "its-sheet-written":
        (show / "tvshow.nfo").write_text(said)
    elif then == "filed":
        show.rename(config.paths.staging_dir.parent / "filed")
    else:
        first.close(ClosureReason.TORRENT_REMOVED, None, 2000)
        store.tunnels.save(first)
    assert asked() == 1

    ended = scrape("a")
    if then == "ended-without-a-sheet":
        assert ended is TunnelRunOutcome.BLOCKED
        assert _tree(config) == before
        return
    assert ended is TunnelRunOutcome.DONE
    assert not folder.exists()
    assert (show / "Saison 01" / "S01E02 - Two.mkv").read_bytes() == f"{_RAW_02}.mkv".encode()


def test_a_show_identified_alone_joins_as_one_a_person_chose(
    config: Config,
    store: AppStore,
    acquire: ConcreteAcquireStore,
    scrape: Callable[[str], TunnelRunOutcome],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Nobody is asked: its scrape waits for the journey at work on the show's folder, then puts its files there."""
    monkeypatch.setattr(
        EngineKernels,
        "_decisions",
        lambda _self: SimpleNamespace(operator_choice=lambda _folder: None, of_folder=lambda _folder: None),
    )
    monkeypatch.setattr(
        Scraper, "scrape_tvshow", lambda self, folder: self.scrape_tvshow_forced(folder, "tvdb", _TVDB, by_grab=True)
    )
    show = _staged(config)
    folder = _incoming(config, store, acquire)
    other = acquire_tunnel_lock(show, lambda: False, tunnel_locks_dir_for(config.paths.data_dir))
    assert other is not None

    assert scrape("a") is TunnelRunOutcome.LOCKED
    assert folder.is_dir()

    release_tunnel_lock(other)
    assert scrape("a") is TunnelRunOutcome.DONE
    assert not folder.exists()
    assert (show / "Saison 01" / "S01E02 - Two.mkv").is_file()


def test_it_waits_for_a_journey_at_work_on_the_folder(
    config: Config, store: AppStore, acquire: ConcreteAcquireStore, scrape: Callable[[str], TunnelRunOutcome]
) -> None:
    """A filing may be moving that folder: nothing goes into it, and the journey runs again once it is free."""
    show = _staged(config)
    folder = _incoming(config, store, acquire)
    other = acquire_tunnel_lock(show, lambda: False, tunnel_locks_dir_for(config.paths.data_dir))
    assert other is not None

    assert scrape("a") is TunnelRunOutcome.LOCKED
    assert len(list(folder.rglob("*.mkv"))) == 2

    release_tunnel_lock(other)
    assert scrape("a") is TunnelRunOutcome.DONE
    assert (show / "Saison 01" / "S01E02 - Two.mkv").is_file()


def _tree(config: Config) -> dict[Path, bytes]:
    """Read every file of the shows' folder.

    Args:
        config: The config.

    Returns:
        Their contents by path.
    """
    shows = config.paths.staging_dir / "002-TVSHOWS"
    return {path: path.read_bytes() for path in shows.rglob("*") if path.is_file()}


@pytest.mark.parametrize("same", [False, True], ids=["other-bytes", "same-bytes"])
@pytest.mark.parametrize(
    ("there", "incoming"),
    [("01.mkv", "01.mkv"), ("01.fr.srt", "01.FR.srt"), ("Drift.S01.WEB/01.mkv", "CD1/01.mkv")],
    ids=["video", "subtitle", "video-in-a-release"],
)
def test_a_name_both_folders_hold_moves_nothing_and_is_said(
    config: Config,
    store: AppStore,
    acquire: ConcreteAcquireStore,
    scrape: Callable[[str], TunnelRunOutcome],
    there: str,
    incoming: str,
    same: bool,
) -> None:
    """« 01.mkv » of season 2 replaced « 01.mkv » of season 1: the show was proven, never the episode."""
    show = _staged(config, there)
    folder = _incoming(config, store, acquire)
    (folder / incoming).parent.mkdir(exist_ok=True)
    (folder / incoming).write_bytes((show / there).read_bytes() if same else b"season 2")
    before = _tree(config)

    for _ in range(2):
        assert scrape("a") is TunnelRunOutcome.BLOCKED
        assert _tree(config) == before
        blocked = _read(store, "a")
        assert blocked.staging_path == str(folder)
        said = str(blocked.block_details)
        assert StepReasonCode.SCRAPE_JOIN_NAME_TAKEN in said and Path(incoming).name in said
        blocked.resume(2000)
        store.tunnels.save(blocked)

    # The clash settled by a person, « Relancer » joins them.
    (folder / incoming).unlink()
    assert scrape("a") is TunnelRunOutcome.DONE
    assert (show / there).read_bytes() == before[show / there]


def test_what_else_both_folders_hold_is_not_replaced(
    config: Config, store: AppStore, acquire: ConcreteAcquireStore, scrape: Callable[[str], TunnelRunOutcome]
) -> None:
    """The incoming folder stays whole under its own name: its image never takes the show's place."""
    show = _staged(config)
    folder = _incoming(config, store, acquire)
    (folder / "poster.jpg").write_bytes(b"the release's")

    assert scrape("a") is TunnelRunOutcome.DONE

    assert (show / "poster.jpg").read_bytes() == b"image"
    assert (show / "Derive" / "poster.jpg").read_bytes() == b"the release's"


def test_a_join_the_disk_refuses_fails_the_step_and_is_done_again(
    config: Config,
    store: AppStore,
    acquire: ConcreteAcquireStore,
    scrape: Callable[[str], TunnelRunOutcome],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One rename puts the folder in place, or nothing moved: no half, no success, and its records stay on it."""
    show = _staged(config)
    folder = _incoming(config, store, acquire)
    _recorded(acquire, folder)
    before = _tree(config)
    real = Path.rename

    def refused(self: Path, target: Path) -> Path:
        """Refuse the folder's own rename."""
        if self == folder:
            raise PermissionError(13, "refused", str(self))
        return real(self, target)

    with monkeypatch.context() as patched:
        patched.setattr(Path, "rename", refused)
        assert scrape("a") is TunnelRunOutcome.BLOCKED

    assert _tree(config) == before
    blocked, row = _read(store, "a"), acquire.provenance.by_hash(_HASH)
    assert (blocked.staging_path, row and row.current_path) == (str(folder), str(folder))
    acquire.provenance.record_dispatch_by_path(str(show), dispatch_path="/library/Drift (2020)", dispatched_at=9)
    assert not acquire.seed.loosely_filed_at(Path("/library/Drift (2020)"))
    blocked.resume(2000)
    store.tunnels.save(blocked)
    assert scrape("a") is TunnelRunOutcome.DONE
    assert (show / "Saison 01" / "S01E02 - Two.mkv").is_file()


def test_a_join_killed_before_its_records_followed_is_found_again(
    config: Config,
    store: AppStore,
    acquire: ConcreteAcquireStore,
    scrape: Callable[[str], TunnelRunOutcome],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The process dies once the folder is in the other: the journey finds it there, and goes on."""
    show = _staged(config)
    folder = _incoming(config, store, acquire)
    _recorded(acquire, folder)
    real = Path.rename

    def killed(self: Path, target: Path) -> Path:
        """Die just after the folder's own rename."""
        moved = real(self, target)
        if self == folder:
            raise KeyboardInterrupt
        return moved

    with monkeypatch.context() as patched:
        patched.setattr(Path, "rename", killed)
        with pytest.raises(KeyboardInterrupt):
            scrape("a")
    assert _read(store, "a").staging_path == str(folder) and not folder.exists()

    # Found in a folder whose lock it does not hold yet: the next execution takes it first.
    assert scrape("a") is TunnelRunOutcome.LOCKED
    assert scrape("a") is TunnelRunOutcome.DONE

    row = acquire.provenance.by_hash(_HASH)
    assert (_read(store, "a").staging_path, row and row.current_path) == (str(show), str(show))
    assert (show / "Saison 01" / "S01E02 - Two.mkv").is_file()


def test_a_folder_held_under_another_spelling_is_held(
    config: Config, store: AppStore, acquire: ConcreteAcquireStore, scrape: Callable[[str], TunnelRunOutcome]
) -> None:
    """The lock of the folder joined is the one every rung takes, however its name is spelled."""
    show = _staged(config)
    folder = _incoming(config, store, acquire)
    spelled = show.with_name(unicodedata.normalize("NFD", show.name).upper())
    assert acquire_tunnel_lock(spelled, lambda: False, tunnel_locks_dir_for(config.paths.data_dir)) is not None

    assert scrape("a") is TunnelRunOutcome.LOCKED
    assert folder.is_dir()


_LEFT = "Derive.S01E11.1080p.WEB-GRP"


@pytest.mark.parametrize("filer", ["a", "p"], ids=["filed-by-the-one-that-joined", "filed-by-the-show-s-own"])
@pytest.mark.parametrize(
    ("release", "files", "stays"),
    [
        (_LEFT, (_LEFT,), True),
        (_LEFT, (), True),
        (_LEFT, ("01",), True),
        ("Derive.2020.WEB-GRP", ("Derive.S01E11.WEB",), True),
        ("Derive.S01.1080p.WEB-GRP", ("Derive.S01E11.WEB", "Derive.S01E12.WEB"), True),
        ("Derive.S01.1080p.WEB-GRP", ("Derive.S01E02.WEB", "Derive.S01E12.WEB"), False),
    ],
    ids=["folder", "single-file", "video-unnamed", "renamed-by-hand", "pack", "pack-partly-placed"],
)
def test_the_records_of_a_torrent_left_in_a_joined_folder_stay_in_the_staging(
    config: Config,
    disk: Path,
    store: AppStore,
    acquire: ConcreteAcquireStore,
    scrape: Callable[[str], TunnelRunOutcome],
    run: Callable[..., TunnelRunOutcome],
    release: str,
    files: tuple[str, ...],
    stays: bool,
    filer: str,
) -> None:
    """The sort names the folder by its title: « Derive » was no torrent's, and the one that stayed was said filed."""
    show = _staged(config)
    ingest = staging_path(config, find_ingest_dir(config))
    store.tunnels.save(_journey("p", "Drift.S01E01.1080p.WEB-GRP", show, chosen_at=90))
    _recorded(acquire, show, "p" * 40)
    _recorded(acquire, ingest / (release if files else f"{release}.mkv"), "c" * 40)
    folder = _sorted(config, store, acquire, "c", release, *files)
    if stays:
        _recorded(acquire, ingest / _RAW_02, "a" * 40)
        assert _sorted(config, store, acquire, "a", _RAW_02, _RAW_02) == folder
        assert folder.name == "Derive"
    joining = "a" if stays else "c"
    assert scrape(joining) is TunnelRunOutcome.DONE
    # No name says whose files a folder renamed by hand holds: the library folder is held for their torrent.
    unsure = files == ("Derive.S01E11.WEB",)
    if unsure:
        (show / "Derive" / release).rename(show / "Derive" / "renamed")
    kept = {path: data for path, data in _tree(config).items() if show / "Derive" in path.parents}
    assert kept

    filer = joining if filer == "a" else filer
    for name in {joining, "c"}:
        # The run of the scrape alone ended there: the journey goes on to its verification.
        sorted_as = _read(store, name)
        assert sorted_as.staging_path == str(show)
        store.tunnels.save(_journey(name, sorted_as.release_name or "", show, carried=sorted_as.carried))
    authority = SimpleNamespace(store=acquire, delete_authority=_authority(acquire))
    ended = run(filer, authority)
    assert ended is TunnelRunOutcome.DONE, _read(store, filer).block_details

    filed = _read(store, filer).filed_path
    row, owed = acquire.provenance.by_hash("c" * 40), acquire.seed.find_active_by_hash("c" * 40)
    assert filed is not None and row is not None and owed is not None
    assert (row.dispatch_path, owed.dispatched_path) == ((None, None) if stays else (filed, filed))
    assert {path: path.read_bytes() for path in kept} == kept
    held = [one.info_hash for one in acquire.seed.loosely_filed_at(Path(filed))]
    assert held == (["c" * 40] if unsure else [])
    if stays:
        placed = acquire.provenance.by_hash("a" * 40)
        assert placed is not None and placed.dispatch_path == filed
        assert run("c", authority) is TunnelRunOutcome.BLOCKED
        assert _read(store, "c").staging_path == str(show)
