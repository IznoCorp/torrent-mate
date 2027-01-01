"""A season is judged on the library once the files just filed are linked, never between.

A show's season held its first episode; a pack brought the whole season. The sweep ran on the maintenance scan,
before the relink gave the new files their episodes: it read one episode held, and sent the season back to its
episodes for good.

These tests run the real order of a filing: the dispatch's signal, the copy, the maintenance scan (which indexes
the files as no one's and emits ``LibraryScanCompleted``), the real relink, then the reconciliation, with the
real subscriber, the strict ownership over a real ``library.db`` and a real ``acquire.db``.
"""

from __future__ import annotations

import sqlite3
import time
import unicodedata
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from personalscraper.acquire.domain import FollowedSeries, WantedItem
from personalscraper.acquire.events import SeasonFellBackToEpisodes
from personalscraper.acquire.obligations import DEFAULT_CONFIRM_ABSENT_AFTER_S
from personalscraper.acquire.reconcile import reconcile_wanted
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.api.torrent._base import TorrentItem
from personalscraper.app.composition import build_ownership_checker
from personalscraper.app.tunnels import filed_index
from personalscraper.app.tunnels.filed_index import owing_filings, settle_filing, settle_owed
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.config import Config
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.core.ownership import OwnershipChecker
from personalscraper.dispatch._types import DispatchResult
from personalscraper.dispatch.filing_signal import announce_filing_begins
from personalscraper.dispatch.post_maintenance import run_scoped_refresh
from personalscraper.indexer.events import LibraryScanCompleted
from personalscraper.indexer.reidentify import stage_unknown_folder
from personalscraper.subscribers.dispatch_reconcile import PostDispatchReconcileSubscriber
from tests._aired import seed_aired
from tests.commands._e2e_helpers import make_synthetic_db, make_test_config_with_db, seed_disk
from tests.fixtures.acquire_rows import file_journey

_HASH = "5ea50e99"
_TVDB = 334824
_MAINTENANCE = "personalscraper.dispatch.post_maintenance"


@pytest.fixture
def config(tmp_path: Path, test_config: Config, monkeypatch: pytest.MonkeyPatch) -> Config:
    """A configuration whose first disk is a temporary folder, its index fully scanned once.

    Args:
        tmp_path: The test's folder.
        test_config: The suite's configuration.
        monkeypatch: The test's patches.

    Returns:
        The configuration.
    """
    db_path = make_synthetic_db(tmp_path)
    cfg = make_test_config_with_db(test_config, db_path)
    mount = Path(cfg.disks[0].path)
    mount.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(db_path)) as conn:
        seed_disk(conn, cfg.disks[0].id, mount)
        conn.execute(
            "INSERT INTO scan_run (mode, status, generation, started_at, finished_at, stats_json)"
            " VALUES ('full', 'ok', 1, 1, 2, '{\"disks_unfinished\": []}')"
        )
        conn.commit()

    def scan_disk(_config: Config, disk: str, *, event_bus: EventBus) -> int:
        """Index the disk's files as the incremental scan does: no one's yet, then say the scan completed.

        Args:
            _config: The configuration.
            disk: The label of the disk.
            event_bus: The bus.

        Returns:
            The command's exit code.
        """
        with monkeypatch.context() as unlinked:
            unlinked.setattr(f"{_MAINTENANCE}._run_relink", lambda *_a, **_k: {})
            for folder in mount.glob("*/*"):
                run_scoped_refresh(cfg, disk, [folder])
        event_bus.emit(LibraryScanCompleted(mode="incremental", scanned=1, errors=0, elapsed_s=0.1))
        return 0

    monkeypatch.setattr(f"{_MAINTENANCE}._scan_disk_incremental", scan_disk)
    monkeypatch.setattr(f"{_MAINTENANCE}.read_filed_files", lambda *_a, **_k: True)
    monkeypatch.setattr(f"{_MAINTENANCE}.is_mounted", lambda _path: True)
    monkeypatch.setattr(filed_index, "is_mounted", lambda _path: True)
    monkeypatch.setattr("personalscraper.app.jobs.catalogue.fill_after_dispatch", lambda *_a, **_k: None)
    return cfg


@pytest.fixture
def store(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """Yield a store on a temp acquire.db and close it afterwards."""
    one = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    yield one
    one.close()


def _episode(folder: Path, number: int) -> None:
    """Put an episode video of season 1 in a show's folder.

    Args:
        folder: The show's folder.
        number: The episode.
    """
    (folder / "Saison 01" / f"S01E{number:02d} - Episode.mkv").write_bytes(bytes([number]) * 4096)


def _show_held_in_part(config: Config, name: str = "Dark (2017)") -> Path:
    """File a show the library holds episode 1 of, indexed and linked.

    Args:
        config: The configuration.
        name: The folder's name.

    Returns:
        Its folder.
    """
    folder = Path(config.disks[0].path) / config.category("tv_shows").folder_name / name
    (folder / "Saison 01").mkdir(parents=True)
    _episode(folder, 1)
    (folder / "tvshow.nfo").write_text(
        '<?xml version="1.0"?><tvshow><title>Dark</title><year>2017</year>'
        f'<uniqueid type="tvdb" default="true">{_TVDB}</uniqueid></tvshow>',
        encoding="utf-8",
    )
    stage_unknown_folder(config, config.disks[0], folder)
    run_scoped_refresh(config, config.disks[0].id, [folder])
    return folder


def _asked_season(store: ConcreteAcquireStore, folder: Path, filed_ago: int = 0) -> int:
    """Have the season asked, its pack grabbed and its journey filed in *folder*, three episodes aired.

    Args:
        store: The acquire store.
        folder: The show's folder.
        filed_ago: How long ago it was filed, in seconds.

    Returns:
        The season row's id.
    """
    ref = MediaRef(tvdb_id=_TVDB)
    followed_id = store.follow.add(FollowedSeries(media_ref=ref, title="Dark", added_at=1, kind="show"))
    seed_aired(store, followed_id, [(1, number, None, "2026-01-01") for number in (1, 2, 3)], now=1_750_000_000)
    wanted_id = store.wanted.add(
        WantedItem(
            media_ref=ref,
            kind="season",
            status="pending",
            enqueued_at=1_750_000_000,
            followed_id=followed_id,
            season=1,
        )
    )
    store.wanted.mark_grabbed(wanted_id, _HASH)
    store.provenance.upsert_grab(
        _HASH, followed_id=followed_id, media_ref=ref, kind="season", grabbed_at=1_750_000_000, season=1
    )
    file_journey(store, _HASH, dispatch_path=str(folder), dispatched_at=int(time.time()) - filed_ago)
    return wanted_id


def _file_pack(
    config: Config,
    folder: Path,
    episodes: tuple[int, ...],
    ownership: OwnershipChecker,
    store: ConcreteAcquireStore,
    bus: EventBus,
    during_copy: object = None,
) -> PostDispatchReconcileSubscriber:
    """File a pack into the show's folder as a dispatch does, the real subscriber listening.

    Args:
        config: The configuration.
        folder: The show's folder.
        episodes: The episodes it brings.
        ownership: What the library holds.
        store: The acquire store.
        bus: The process's bus.
        during_copy: Called once the dispatch said where it copies, before the files stand there.

    Returns:
        The subscriber, closed.
    """
    subscriber = PostDispatchReconcileSubscriber(bus, store, ownership)
    try:
        with owing_filings(config):
            announce_filing_begins(config.disks[0].id, folder)
            if callable(during_copy):
                during_copy()
            for number in episodes:
                _episode(folder, number)
            settle_filing(
                config,
                [DispatchResult(source=folder, destination=folder, disk=config.disks[0].id, action="merged")],
                event_bus=bus,
                registry=MagicMock(),
                reconcile=subscriber.settle,
            )
    finally:
        subscriber.close()
    return subscriber


def _fallen(bus: EventBus) -> list[SeasonFellBackToEpisodes]:
    """Collect the fallbacks said on the bus.

    Args:
        bus: The bus.

    Returns:
        The list they are added to.
    """
    seen: list[SeasonFellBackToEpisodes] = []
    bus.subscribe(SeasonFellBackToEpisodes, seen.append)
    return seen


def _episodes_asked(store: ConcreteAcquireStore) -> list[int | None]:
    """The episodes a search could take.

    Args:
        store: The acquire store.

    Returns:
        Their numbers.
    """
    return sorted(row.episode for row in store.wanted.list_pending() if row.kind == "episode")


def test_a_pack_completing_a_season_held_in_part_closes_it(config: Config, store: ConcreteAcquireStore) -> None:
    """The season is done: never sent back to its episodes, no episode row written."""
    folder = _show_held_in_part(config)
    wanted_id = _asked_season(store, folder)
    bus = EventBus()
    fallen = _fallen(bus)

    _file_pack(config, folder, (2, 3), build_ownership_checker(config), store, bus)

    assert fallen == []
    assert store.wanted.get(wanted_id).status == "done"  # type: ignore[union-attr]
    assert _episodes_asked(store) == []


def test_a_pack_truly_short_falls_back_to_what_is_missing(config: Config, store: ConcreteAcquireStore) -> None:
    """Judged on the linked library: the one episode no file brought is asked alone."""
    folder = _show_held_in_part(config)
    wanted_id = _asked_season(store, folder)

    _file_pack(config, folder, (2,), build_ownership_checker(config), store, EventBus())

    assert store.wanted.get(wanted_id).status == "fallback_episodes"  # type: ignore[union-attr]
    assert _episodes_asked(store) == [3]


def test_a_relink_that_fails_leaves_the_season_waiting_until_the_supervisor_told_the_index(
    config: Config, store: ConcreteAcquireStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Files filed and not linked are no « incomplete »: the supervisor's retry judges the season."""
    folder = _show_held_in_part(config)
    wanted_id = _asked_season(store, folder)
    ownership = build_ownership_checker(config)
    with monkeypatch.context() as broken:
        broken.setattr(
            "personalscraper.indexer.release_linker.link_file_to_release",
            MagicMock(side_effect=sqlite3.OperationalError("disk I/O error")),
        )
        subscriber = _file_pack(config, folder, (2, 3), ownership, store, EventBus())
        assert store.wanted.get(wanted_id).status == "grabbed"  # type: ignore[union-attr]
        assert _episodes_asked(store) == []

    settle_owed(config, now=time.time() + 3600, event_bus=EventBus(), registry=None, reconcile=subscriber.settle)

    assert store.wanted.get(wanted_id).status == "done"  # type: ignore[union-attr]


def test_a_search_asked_while_the_pack_is_copied_takes_nothing(config: Config, store: ConcreteAcquireStore) -> None:
    """The journey says filed before the copy: the search pass's own sweep, from another process, waits."""
    folder = _show_held_in_part(config)
    wanted_id = _asked_season(store, folder)
    ownership = build_ownership_checker(config)
    asked: list[list[int | None]] = []

    def search() -> None:
        """Sweep as the search pass does, with its own checker."""
        reconcile_wanted(store, build_ownership_checker(config), client_items=None, event_bus=EventBus())
        asked.append(_episodes_asked(store))
        assert store.wanted.get(wanted_id).status == "grabbed"  # type: ignore[union-attr]

    _file_pack(config, folder, (2, 3), ownership, store, EventBus(), during_copy=search)

    assert asked == [[]]
    assert store.wanted.get(wanted_id).status == "done"  # type: ignore[union-attr]


def test_files_on_the_disk_and_not_indexed_are_no_missing_episode(config: Config, store: ConcreteAcquireStore) -> None:
    """No refresh owed and none made (maintenance off, a record lost): the folder itself says it waits."""
    folder = _show_held_in_part(config)
    wanted_id = _asked_season(store, folder)
    _episode(folder, 2)
    _episode(folder, 3)

    reconcile_wanted(store, build_ownership_checker(config), client_items=None, event_bus=EventBus())

    assert store.wanted.get(wanted_id).status == "grabbed"  # type: ignore[union-attr]
    run_scoped_refresh(config, config.disks[0].id, [folder])
    reconcile_wanted(store, build_ownership_checker(config), client_items=None, event_bus=EventBus())
    assert store.wanted.get(wanted_id).status == "done"  # type: ignore[union-attr]


def test_a_torrent_gone_while_its_files_are_not_linked_is_not_sought_again(
    config: Config, store: ConcreteAcquireStore
) -> None:
    """The same doubt on the other exit: the season keeps its grab, no second download."""
    folder = _show_held_in_part(config)
    wanted_id = _asked_season(store, folder)
    _episode(folder, 2)
    _episode(folder, 3)
    store.watch.set_marks("absent_since:", {_HASH: time.time() - DEFAULT_CONFIRM_ABSENT_AFTER_S - 60})
    nothing: dict[str, TorrentItem] = {}

    summary = reconcile_wanted(store, build_ownership_checker(config), client_items=nothing, event_bus=EventBus())

    assert summary.requeued_missing == 0
    assert store.wanted.get(wanted_id).status == "grabbed"  # type: ignore[union-attr]


def test_a_folder_the_index_spells_otherwise_is_not_waited_for(config: Config, store: ConcreteAcquireStore) -> None:
    """Another letter case and another Unicode form name the same folder: a pack truly short falls back."""
    folder = _show_held_in_part(config, unicodedata.normalize("NFC", "Dark été (2017)"))
    wanted_id = _asked_season(store, folder)
    _episode(folder, 2)
    run_scoped_refresh(config, config.disks[0].id, [folder])
    with closing(sqlite3.connect(str(config.indexer.db_path))) as conn:
        for path_id, rel_path in conn.execute("SELECT id, rel_path FROM path").fetchall():
            other = unicodedata.normalize("NFD", rel_path.replace("Dark été", "DARK ÉTÉ"))
            conn.execute("UPDATE path SET rel_path = ? WHERE id = ?", (other, path_id))
        conn.commit()

    reconcile_wanted(store, build_ownership_checker(config), client_items=None, event_bus=EventBus())

    assert store.wanted.get(wanted_id).status == "fallback_episodes"  # type: ignore[union-attr]
    assert _episodes_asked(store) == [3]


_TWO_DAYS = 2 * 86_400


@pytest.mark.parametrize(("on_disk", "status", "asked"), [((2,), "fallback_episodes", [3]), ((2, 3), "done", [])])
def test_a_video_never_linked_is_judged_by_its_name_after_a_day(
    config: Config, store: ConcreteAcquireStore, on_disk: tuple[int, ...], status: str, asked: list[int]
) -> None:
    """No filing owed and a day gone: the doubt ends, and no episode a file names is sought again."""
    folder = _show_held_in_part(config)
    wanted_id = _asked_season(store, folder, filed_ago=_TWO_DAYS)
    for number in on_disk:
        _episode(folder, number)

    reconcile_wanted(store, build_ownership_checker(config), client_items=None, event_bus=EventBus())

    assert store.wanted.get(wanted_id).status == status  # type: ignore[union-attr]
    assert _episodes_asked(store) == asked


def test_a_filing_still_owed_is_waited_for_however_long(config: Config, store: ConcreteAcquireStore) -> None:
    """The doctor counts it after a day; its files say nothing of what is still to come."""
    folder = _show_held_in_part(config)
    wanted_id = _asked_season(store, folder, filed_ago=_TWO_DAYS)
    _episode(folder, 2)
    filed_index.owe_again(config, folder)

    reconcile_wanted(store, build_ownership_checker(config), client_items=None, event_bus=EventBus())

    assert store.wanted.get(wanted_id).status == "grabbed"  # type: ignore[union-attr]
    assert _episodes_asked(store) == []
