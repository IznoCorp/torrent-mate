"""What is recorded of a staged folder follows its rename, through the real chain and the real records.

The filing points a torrent's seeding obligation at the library by what the staged folder's records say. A rename no
record followed left the obligation with no path, and the library folder read as free to delete.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast
from unittest.mock import MagicMock

import pytest

from personalscraper.acquire.delete_authority import DeleteAuthority
from personalscraper.acquire.domain import SeedObligation
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.app.store.store import AppStore
from personalscraper.app.tunnels.film_ending import FilmJourneys
from personalscraper.app.tunnels.kernels import EngineKernels
from personalscraper.app.tunnels.model import TunnelState
from personalscraper.app.tunnels.steps import TunnelRunOutcome
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.api_config import TrackerEconomyConfig
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.delete_permit import ALLOW
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.subscribers.dispatch_reconcile import PostDispatchReconcileSubscriber
from tests._destruction_journal import RecordingJournal
from tests.dispatch.test_filing_precedence import config, disk
from tests.fixtures.torrent_scope import SCOPE
from tests.unit.app.tunnels.test_unplaced_journeys import _journey, _read, _staged, run, store

if TYPE_CHECKING:
    from personalscraper.acquire.context import AcquireContext

__all__ = ["config", "disk", "run", "store"]

_HASH = "a" * 40
_ECONOMY = TrackerEconomyConfig.model_validate({"target_ratio": 1.0, "min_seed_time": "72h", "min_ratio": 1.0})


@pytest.fixture
def acquire(tmp_path: Path) -> Iterator[ConcreteAcquireStore]:
    """An empty acquisition store.

    Args:
        tmp_path: The test's directory.

    Yields:
        It.
    """
    opened = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
    try:
        yield opened
    finally:
        opened.close()


def _authority(acquire: ConcreteAcquireStore) -> DeleteAuthority:
    """The deletion authority over the real records, an invented tracker's rules written.

    Args:
        acquire: The store.

    Returns:
        It.
    """
    return DeleteAuthority(
        store=acquire,
        torrent_client=None,
        economy={"rivertrack": _ECONOMY},
        scope=SCOPE,
        event_bus=EventBus(),
        entry_tracker=None,
    )


def _recorded(acquire: ConcreteAcquireStore, folder: Path | None, info_hash: str = _HASH) -> None:
    """Record a torrent still owed its seeding, and, when the engine grabbed it, its provenance.

    Args:
        acquire: The store.
        folder: Where its files are in the staging; ``None`` for a torrent added by hand.
        info_hash: The torrent.
    """
    if folder is not None:
        acquire.provenance.upsert_grab(
            info_hash, followed_id=None, media_ref=MediaRef(tvdb_id=403245), kind="episode", grabbed_at=7
        )
        acquire.provenance.set_ingest(info_hash, ingest_path=str(folder), ingested_at=8)
    acquire.seed.add(
        SeedObligation(
            info_hash=info_hash,
            source_tracker="rivertrack",
            min_seed_time_s=259_200,
            min_ratio=1.0,
            added_at=int(time.time()),
        )
    )


@pytest.mark.parametrize("renamed", [False, True], ids=["named-right", "renamed-by-the-verify"])
@pytest.mark.parametrize("grabbed", [True, False], ids=["grabbed", "added-by-hand"])
def test_the_folder_a_filing_makes_is_kept_for_the_torrent_it_owes(
    config: Config,
    disk: Path,
    store: AppStore,
    acquire: ConcreteAcquireStore,
    run: Callable[..., TunnelRunOutcome],
    renamed: bool,
    grabbed: bool,
) -> None:
    """Its obligation names the library folder, its provenance is filed, and the permit refuses the deletion."""
    show = _staged(config)
    if renamed:
        show = show.rename(show.with_name("Drift"))
    store.tunnels.save(_journey("a", "Drift.S01E01.1080p.WEB-GRP", show))
    _recorded(acquire, show if grabbed else None)
    authority = _authority(acquire)

    outcome = run("a", SimpleNamespace(store=acquire, delete_authority=authority))

    filed = _read(store, "a").filed_path
    owed, row = acquire.seed.find_active_by_hash(_HASH), acquire.provenance.by_hash(_HASH)
    assert outcome is TunnelRunOutcome.DONE and filed is not None
    assert owed is not None and owed.dispatched_path == filed
    assert authority.may_delete(Path(filed)) is not ALLOW
    assert not grabbed or (row is not None and (row.status, row.dispatch_path) == ("dispatched", filed))


def test_the_sweep_after_another_filing_keeps_what_a_renamed_blocked_medium_is_known_by(
    config: Config, disk: Path, store: AppStore, acquire: ConcreteAcquireStore, run: Callable[..., TunnelRunOutcome]
) -> None:
    """Renamed then refused, the medium stays in the staging: its record and its journeys are on the new name."""
    show = _staged(config)
    (show / "Saison 01" / "S01E01 - Pilot.mkv").unlink()
    show = show.rename(show.with_name("Drift"))
    store.tunnels.save(_journey("a", "Drift.S01E01.1080p.WEB-GRP", show))
    store.tunnels.save(_journey("b", "Drift.S01E02.1080p.WEB-GRP", show))
    _recorded(acquire, show)

    outcome = run("a", SimpleNamespace(store=acquire, delete_authority=_authority(acquire)))
    acquire.provenance.prune_stale(os.path.exists)

    now = str(show.with_name("Drift (2020)"))
    row = acquire.provenance.by_hash(_HASH)
    assert outcome is TunnelRunOutcome.BLOCKED
    assert row is not None and row.current_path == now
    assert [_read(store, name).staging_path for name in "ab"] == [now, now]


def _kernels(config: Config, store: AppStore, acquire: ConcreteAcquireStore) -> EngineKernels:
    """The kernels of a journey over the real records.

    Args:
        config: The config.
        store: The journeys.
        acquire: The torrents' records.

    Returns:
        Them.
    """
    return EngineKernels(
        config=config,
        settings=Settings(),
        event_bus=EventBus(),
        registry=MagicMock(),
        torrent_client=None,
        acquire=cast("AcquireContext", SimpleNamespace(store=acquire, delete_authority=_authority(acquire))),
        destruction=RecordingJournal(),
        filings=store.tunnels,
    )


@pytest.mark.parametrize("merged", [False, True], ids=["renamed", "merged-in-part"])
def test_the_clean_of_a_journey_takes_the_records_along(
    config: Config, store: AppStore, acquire: ConcreteAcquireStore, merged: bool
) -> None:
    """Every journey on the folder and its torrent's provenance; a merge that leaves something keeps them on it."""
    folder = config.paths.staging_dir / "001-MOVIES" / "Drift.2020.1080p.WEB.x264-GRP"
    named = folder.with_name("Drift (2020)")
    folder.mkdir(parents=True)
    for one in (folder, named) if merged else ():
        one.mkdir(exist_ok=True)
        (one / "movie.nfo").write_text('<movie><title>Drift</title><uniqueid type="tmdb">5</uniqueid></movie>')
    if merged:
        (folder / "extras").write_bytes(b"a file where the other has a folder")
        (named / "extras").mkdir()
    mine = _journey("a", folder.name, folder)
    store.tunnels.save(mine)
    store.tunnels.save(_journey("b", folder.name, folder))
    _recorded(acquire, folder)

    _kernels(config, store, acquire).clean(mine, folder)

    row, there = acquire.provenance.by_hash(_HASH), folder if merged else named
    assert there.is_dir() and row is not None and row.current_path == str(there)
    assert mine.staging_path == str(there) and _read(store, "b").staging_path == str(there)
    acquire.provenance.record_dispatch_by_path(str(named), dispatch_path="/library/Drift (2020)", dispatched_at=9)
    assert bool(acquire.seed.loosely_filed_at(Path("/library/Drift (2020)"))) is merged


class _OwnsNothing:
    """A library that owns nothing."""

    def __getattr__(self, _name: str) -> Callable[..., bool]:
        """Answer no to any question.

        Args:
            _name: The question.

        Returns:
            What answers no.
        """
        return lambda *_a, **_k: False


@pytest.mark.parametrize(
    ("owed", "carried", "kept"),
    [(True, False, True), (False, True, True), (False, False, False)],
    ids=["still-owed", "live-journey", "neither"],
)
def test_the_sweep_keeps_the_record_of_a_torrent_still_owed_or_still_on_its_way(
    store: AppStore, acquire: ConcreteAcquireStore, tmp_path: Path, owed: bool, carried: bool, kept: bool
) -> None:
    """The folder is gone from its recorded path: it may only have been renamed."""
    gone = tmp_path / "Drift"
    _recorded(acquire, gone)
    if not owed:
        standing = acquire.seed.find_active_by_hash(_HASH)
        assert standing is not None and standing.id is not None
        acquire.seed.release(standing.id, 9, "goneFromClient")
    if carried:
        journey = _journey("a", "Drift.S01E01.1080p.WEB-GRP", gone)
        store.tunnels.save(journey)
    journeys = FilmJourneys(tmp_path / "app.db")

    PostDispatchReconcileSubscriber(
        EventBus(),
        acquire,
        cast("object", _OwnsNothing()),  # type: ignore[arg-type]
        carried_torrents=journeys.torrents_on_their_way,
    ).settle()

    assert (acquire.provenance.by_hash(_HASH) is not None) is kept


def test_the_torrents_of_ended_journeys_are_on_their_way_no_more(store: AppStore, tmp_path: Path) -> None:
    """Only the open ones, whatever rung they stand on; none without an application store."""
    store.tunnels.save(_journey("a", "Drift.S01E01", tmp_path))
    store.tunnels.save(_journey("b", "Drift.S01E02", tmp_path, state=TunnelState.DONE))

    assert FilmJourneys(tmp_path / "app.db").torrents_on_their_way() == frozenset({_HASH})
    assert FilmJourneys(tmp_path / "absent.db").torrents_on_their_way() == frozenset()
