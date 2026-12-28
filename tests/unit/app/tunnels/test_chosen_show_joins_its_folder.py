"""A show a person identified joins the folder its medium already has in the staging, never one that bears its name only.

Real folders, the real scrape and the real records: only the provider and the artwork are stood in for.
"""

from __future__ import annotations

import itertools
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest

from personalscraper.acquire.store import ConcreteAcquireStore
from personalscraper.app.store.store import AppStore
from personalscraper.app.tunnels.decisions import OperatorChoice
from personalscraper.app.tunnels.kernels import EngineKernels
from personalscraper.app.tunnels.model import Rung, TunnelId
from personalscraper.app.tunnels.steps import TunnelRunContext, TunnelRunOutcome, run_tunnel
from personalscraper.conf.models.config import Config
from personalscraper.core.event_bus import EventBus
from personalscraper.lock import acquire_tunnel_lock, release_tunnel_lock, tunnel_locks_dir_for
from personalscraper.scraper.scraper import Scraper
from tests.dispatch.test_filing_precedence import config, disk
from tests.unit.app.tunnels.test_rename_records import _HASH, _kernels, _recorded, acquire
from tests.unit.app.tunnels.test_unplaced_journeys import _RAW_11, _journey, _read, _staged, store

__all__ = ["acquire", "config", "disk", "store"]

_RAW_02 = "Drift.S01E02.1080p.WEB-GRP"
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
        assert acquire_tunnel_lock(show, lambda: False, tunnel_locks_dir_for(config.paths.data_dir)) is None
        return {(1, 1): {"title": "Pilot", "still_path": ""}, (1, 2): {"title": "Two", "still_path": ""}}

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


def _incoming(config: Config, store: AppStore) -> Path:
    """Stage a release beside the show, on its journey's scrape.

    Args:
        config: The config.
        store: The journeys.

    Returns:
        Its folder.
    """
    folder = config.paths.staging_dir / "002-TVSHOWS" / _RAW_02
    folder.mkdir()
    for name in (f"{_RAW_02}.mkv", f"{_RAW_11}.mkv"):
        (folder / name).write_bytes(name.encode())
    journey = _journey("a", _RAW_02, folder)
    journey.advance(Rung.SCRAPE, 952)
    store.tunnels.save(journey)
    return folder


def test_it_joins_the_folder_whose_sheet_says_the_same_show(
    config: Config, store: AppStore, acquire: ConcreteAcquireStore, scrape: Callable[[str], TunnelRunOutcome]
) -> None:
    """« Associer » on S01E02 beside « Maid (2021) » was refused for ever (dev replay, 2026-12-28)."""
    show = _staged(config)
    folder = _incoming(config, store)
    _recorded(acquire, folder)

    assert scrape("a") is TunnelRunOutcome.DONE

    assert not folder.exists()
    assert (show / "Saison 01" / "S01E02 - Two.mkv").read_bytes() == f"{_RAW_02}.mkv".encode()
    assert (show / "Saison 01" / "S01E01 - Pilot.mkv").is_file()
    assert (show / f"{_RAW_11}.mkv").is_file()
    row = acquire.provenance.by_hash(_HASH)
    assert (_read(store, "a").staging_path, row and row.current_path) == (str(show), str(show))
    lock = acquire_tunnel_lock(show, lambda: False, tunnel_locks_dir_for(config.paths.data_dir))
    assert lock is not None
    release_tunnel_lock(lock)


@pytest.mark.parametrize("sheet", [None, "999"], ids=["no-sheet", "another-show"])
def test_a_name_alone_joins_nothing(
    config: Config, store: AppStore, scrape: Callable[[str], TunnelRunOutcome], sheet: str | None
) -> None:
    """The folder that bears the name proves no identity, or proves another: both keep their files."""
    show = _staged(config)
    nfo = show / "tvshow.nfo"
    said = nfo.read_text()
    nfo.unlink()
    if sheet is not None:
        nfo.write_text(said.replace(str(_TVDB), sheet))
    folder = _incoming(config, store)
    before = {path: path.read_bytes() for path in show.parent.rglob("*") if path.is_file()}

    assert scrape("a") is TunnelRunOutcome.BLOCKED

    assert {path: path.read_bytes() for path in show.parent.rglob("*") if path.is_file()} == before
    assert _read(store, "a").staging_path == str(folder)
    assert "identity unverified" in str(_read(store, "a").block_details) or sheet is not None


def test_it_waits_for_a_journey_at_work_on_the_folder(
    config: Config, store: AppStore, scrape: Callable[[str], TunnelRunOutcome]
) -> None:
    """A filing may be moving that folder: nothing goes into it, and the journey runs again once it is free."""
    show = _staged(config)
    folder = _incoming(config, store)
    other = acquire_tunnel_lock(show, lambda: False, tunnel_locks_dir_for(config.paths.data_dir))
    assert other is not None

    assert scrape("a") is TunnelRunOutcome.LOCKED
    assert len(list(folder.iterdir())) == 2

    release_tunnel_lock(other)
    assert scrape("a") is TunnelRunOutcome.DONE
    assert (show / "Saison 01" / "S01E02 - Two.mkv").is_file()
