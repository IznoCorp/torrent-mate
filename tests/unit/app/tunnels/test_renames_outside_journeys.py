"""A full run and the steps run by hand keep the records of the folders they rename, and file them held.

No journey tells such a filing whose files it takes: what the ingest recorded does, moved by every rename whichever
step makes it. What nothing recorded is unknown, and the library folder is then refused, never let go.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from personalscraper.acquire.delete_authority import DeleteAuthority
from personalscraper.acquire.domain import SeedObligation
from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.execution import RunOptions, execute_run
from personalscraper.app.tunnels.renames import RecordsOfTheProcess
from personalscraper.cli_helpers import per_step_boundary
from personalscraper.conf.models.api_config import TrackerEconomyConfig
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.delete_permit import ALLOW, PermitDecision
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import MediaRef
from personalscraper.dispatch.run import run_dispatch
from personalscraper.models import StepReport
from personalscraper.pipeline_protocol import StepContext
from personalscraper.pipeline_steps import DEFAULT_STEPS, resolve_dispatch_authority
from personalscraper.process.reclean import reclean_folder
from personalscraper.sorter.cleaner import NameCleaner
from personalscraper.verify.run import verify_one
from tests._destruction_journal import RecordingJournal
from tests.dispatch.test_filing_precedence import config, disk
from tests.unit.app.tunnels.test_unplaced_journeys import _journey, _read, _staged

__all__ = ["config", "disk"]

_HASH = "a" * 40
_RAW = "Drift.2020.MULTi.1080p.WEB.x264-GRP"
_ECONOMY = TrackerEconomyConfig.model_validate({"target_ratio": 1.0, "min_seed_time": "72h", "min_ratio": 1.0})


@pytest.fixture(autouse=True)
def _nothing_after_a_filing(monkeypatch: pytest.MonkeyPatch) -> None:
    """Leave out what follows a filing: the index's scan and the catalogue.

    Args:
        monkeypatch: The test's monkeypatch.
    """
    monkeypatch.setattr(
        "personalscraper.dispatch.post_maintenance.maybe_run_post_dispatch_maintenance", lambda *_a, **_k: None
    )
    monkeypatch.setattr("personalscraper.app.jobs.catalogue.fill_after_dispatch", lambda *_a, **_k: None)


@pytest.fixture
def acquire(config: Config) -> Iterator[ConcreteAcquireStore]:
    """The configuration's own acquisition store, holding one obligation still owed.

    Args:
        config: The configuration.

    Yields:
        It.
    """
    opened = build_acquire_store(config.acquire)
    opened.seed.add(
        SeedObligation(
            info_hash=_HASH,
            source_tracker="rivertrack",
            min_seed_time_s=259_200,
            min_ratio=1.0,
            added_at=int(time.time()),
        )
    )
    try:
        yield opened
    finally:
        opened.close()


@pytest.fixture
def journeys(config: Config) -> Iterator[AppStore]:
    """The configuration's own application store.

    Args:
        config: The configuration.

    Yields:
        It.
    """
    opened = AppStore(config.app_db_path)
    try:
        yield opened
    finally:
        opened.close()


def _ingested(acquire: ConcreteAcquireStore, folder: Path, *, grabbed: bool) -> None:
    """Record the torrent's folder as the ingest does.

    Args:
        acquire: The store.
        folder: The folder.
        grabbed: Whether a follow grabbed it; a torrent added by hand has no journey of a follow.
    """
    if grabbed:
        acquire.provenance.upsert_grab(
            _HASH, followed_id=None, media_ref=MediaRef(tvdb_id=403245), kind="season", grabbed_at=7
        )
    acquire.provenance.set_ingest(_HASH, ingest_path=str(folder), ingested_at=8)


def _asked(acquire: ConcreteAcquireStore, folder: Path) -> PermitDecision:
    """Ask the deletion authority about a library folder, an invented tracker's rules written.

    Args:
        acquire: The store.
        folder: The folder.

    Returns:
        Its decision.
    """
    return DeleteAuthority(
        store=acquire,
        torrent_client=None,
        economy={"rivertrack": _ECONOMY},
        scope=None,
        event_bus=EventBus(),
        entry_tracker=None,
    ).may_delete(folder)


def _full_run(config: Config, monkeypatch: pytest.MonkeyPatch, unmatched: list[str] | None = None) -> None:
    """Run the whole pipeline as the supervisor does; the steps that ask the network do nothing.

    Args:
        config: The configuration.
        monkeypatch: The test's monkeypatch.
        unmatched: The folders the scrape says it matched nothing for.
    """
    for name in ("ingest", "sort", "scrape", "trailers"):

        def step(_ctx: StepContext, name: str = name) -> StepReport:
            """Do nothing.

            Args:
                _ctx: The step's context.
                name: The step.

            Returns:
                An empty report.
            """
            return StepReport(name=name, unmatched_paths=unmatched if unmatched and name == "scrape" else [])

        monkeypatch.setitem(DEFAULT_STEPS, name, step)
    monkeypatch.setattr("personalscraper.logger.cleanup_old_logs", lambda: None)
    execute_run(config, Settings(), RunOptions(), trigger="", console=None, verbose=False, headless=True)


@pytest.mark.parametrize("grabbed", [True, False], ids=["grabbed", "added-by-hand"])
@pytest.mark.parametrize("name", [_RAW, "Drift? (2020)", "Drifts (2020)"], ids=["clean", "enforce", "dedup"])
def test_a_full_run_files_a_folder_it_renamed_held_for_its_torrent(
    config: Config,
    disk: Path,
    acquire: ConcreteAcquireStore,
    journeys: AppStore,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    grabbed: bool,
) -> None:
    """Each step's rename moves the journeys and the provenance; the filed folder is refused to a deletion."""
    show = _staged(config)
    show = show.rename(show.with_name(name))
    if name == "Drifts (2020)":
        _staged(config, "Saison 01/S01E02 - Next.mkv")  # the fuller of the two, which the other goes into
    journeys.tunnels.save(_journey("a", _RAW, show))
    _ingested(acquire, show, grabbed=grabbed)

    _full_run(config, monkeypatch)

    filed = next(disk.rglob("tvshow.nfo")).parent
    owed = acquire.seed.find_active_by_hash(_HASH)
    assert filed.name == "Drift (2020)" and not show.exists()
    assert owed is not None and owed.dispatched_path == str(filed)
    assert _asked(acquire, filed) is not ALLOW
    assert Path(_read(journeys, "a").staging_path or "").name == "Drift (2020)"


def test_a_full_run_that_gives_a_name_back_takes_the_records_back(
    config: Config, acquire: ConcreteAcquireStore, journeys: AppStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The scrape matched nothing for the cleaned name: the folder bears its release's again, and so do its records."""
    show = _staged(config)
    show = show.rename(show.with_name(_RAW))
    journeys.tunnels.save(_journey("a", _RAW, show))
    _ingested(acquire, show, grabbed=True)
    heard: list[str] = []
    monkeypatch.setattr(RecordsOfTheProcess, "renamed", _counted(RecordsOfTheProcess.renamed, heard))

    _full_run(config, monkeypatch, unmatched=["Drift (2020)"])

    row = acquire.provenance.by_hash(_HASH)
    assert heard == ["Drift (2020)", _RAW] and show.is_dir()
    assert row is not None and row.current_path == str(show)
    assert _read(journeys, "a").staging_path == str(show)


def _counted(
    renamed: Callable[[RecordsOfTheProcess, Path, Path], None], heard: list[str]
) -> Callable[[RecordsOfTheProcess, Path, Path], None]:
    """Keep the names the process hears of, in order.

    Args:
        renamed: The listener's own.
        heard: Where they go.

    Returns:
        It, counted.
    """

    def counted(records: RecordsOfTheProcess, old: Path, new: Path) -> None:
        """Hear one rename.

        Args:
            records: The listener.
            old: The folder before.
            new: The folder after.
        """
        heard.append(new.name)
        renamed(records, old, new)

    return counted


def _file_by_hand(config: Config, show: Path) -> Path:
    """Verify and file one staged show by the commands' own boundary.

    Args:
        config: The configuration.
        show: The show.

    Returns:
        Its library folder.
    """
    with per_step_boundary(config, Settings()) as app:
        verified = verify_one(show, app.settings, config, event_bus=app.event_bus)
        _report, results = run_dispatch(
            app.settings,
            config=config,
            verified=[verified],
            event_bus=app.event_bus,
            destruction=RecordingJournal(),
            **resolve_dispatch_authority(app),
        )
    assert len(results) == 1 and results[0].destination is not None
    return results[0].destination


def _clean_by_hand(config: Config, folder: Path) -> Path:
    """Clean one staged show's name by the commands' own boundary.

    Args:
        config: The configuration.
        folder: The show.

    Returns:
        The folder after it.
    """
    with per_step_boundary(config, Settings()):
        return reclean_folder(folder, NameCleaner(), journal=RecordingJournal(), media_type="tvshow").folder


def test_a_step_run_by_hand_takes_the_records_along(
    config: Config, acquire: ConcreteAcquireStore, journeys: AppStore
) -> None:
    """Through the boundary every command opens, nothing listening but what it wires itself."""
    show = _staged(config)
    show = show.rename(show.with_name(_RAW))
    journeys.tunnels.save(_journey("a", _RAW, show))
    journeys.tunnels.save(_journey("b", _RAW, show, filed_path="/library/Drift (2020)"))
    _ingested(acquire, show, grabbed=True)

    cleaned = _clean_by_hand(config, show)

    row = acquire.provenance.by_hash(_HASH)
    assert cleaned != show and row is not None and row.current_path == str(cleaned)
    assert [_read(journeys, name).staging_path for name in "ab"] == [str(cleaned), str(show)]


def test_a_folder_the_verify_renames_by_hand_is_filed_held_for_a_torrent_added_by_hand(
    config: Config, acquire: ConcreteAcquireStore
) -> None:
    """No journey of a follow tells its torrent: what the ingest wrote does, and no such journey is made up."""
    show = _staged(config)
    show = show.rename(show.with_name("Drift"))
    _ingested(acquire, show, grabbed=False)

    filed = _file_by_hand(config, show)

    owed = acquire.seed.find_active_by_hash(_HASH)
    assert filed.name == "Drift (2020)" and owed is not None and owed.dispatched_path == str(filed)
    assert _asked(acquire, filed) is not ALLOW
    assert acquire.provenance.by_hash(_HASH) is None and acquire.provenance.by_path(str(show)) is None


@pytest.mark.parametrize("grabbed", [True, False], ids=["grabbed", "added-by-hand"])
def test_a_folder_a_clean_by_hand_merged_in_part_is_held_once_filed(
    config: Config, disk: Path, acquire: ConcreteAcquireStore, grabbed: bool
) -> None:
    """The rest of the torrent still stands in the staging: that does not free the part that is in the library."""
    raw = _staged(config, "extras")
    raw = raw.rename(raw.with_name(_RAW))
    cleaned = _staged(config, "extras/bonus.txt")
    _ingested(acquire, raw, grabbed=grabbed)
    assert _clean_by_hand(config, raw) == cleaned and (raw / "extras").is_file()

    filed = _file_by_hand(config, cleaned)

    assert filed.name == "Drift (2020)" and raw.exists()
    decision = _asked(acquire, filed)
    assert decision is not ALLOW and getattr(decision, "filing_unknown", False)
    assert _asked(acquire, filed / "Saison 01") is not ALLOW


@pytest.mark.parametrize(
    ("known", "held"),
    [("nothing", True), ("another-folder", False), ("cross-seed", False), ("met", False)],
)
def test_a_filing_nothing_is_recorded_of_holds_its_folder_for_the_torrents_nothing_is_known_of(
    config: Config, acquire: ConcreteAcquireStore, known: str, held: bool
) -> None:
    """It may be theirs. A torrent known to be elsewhere, one that seeds another's files and a met one are not it."""
    show = _staged(config)
    if known == "another-folder":
        elsewhere = show.with_name("Silo (2023)")
        elsewhere.mkdir()
        _ingested(acquire, elsewhere, grabbed=False)
    standing = acquire.seed.find_active_by_hash(_HASH)
    assert standing is not None and standing.id is not None
    if known in ("cross-seed", "met"):
        acquire.seed.release(standing.id, 9, "goneFromClient")
    if known == "cross-seed":
        acquire.seed.add(
            SeedObligation(
                info_hash="b" * 40,
                source_tracker="rivertrack",
                min_seed_time_s=259_200,
                min_ratio=1.0,
                added_at=int(time.time()),
                cross_seed_of="c" * 40,
            )
        )

    filed = _file_by_hand(config, show)

    decision = _asked(acquire, filed)
    assert (decision is not ALLOW) is held
    assert _asked(acquire, filed.with_name("Silo (2023)")) is ALLOW
