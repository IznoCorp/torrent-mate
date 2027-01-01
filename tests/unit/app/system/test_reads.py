"""The system's reads (K8 DESIGN § 2.5, § 2.6): components, errors, disks, index, locks, journal, schedulers."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from personalscraper.app.accounts.actor import SYSTEM_ROLE_ID
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.accounts.model import Account
from personalscraper.app.errors import AppUnavailable
from personalscraper.app.store.component_repository import Component, ComponentKind, ComponentState
from personalscraper.app.store.schedule_repository import ScheduleState
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.hold import Writer
from personalscraper.app.supervisor.ids import RunUid
from personalscraper.app.supervisor.model import (
    COMMAND_HOLDER,
    MaintenanceJob,
    RunKind,
    RunOptions,
    RunRequest,
    RunTrigger,
    Settlement,
)
from personalscraper.app.system import reads
from personalscraper.app.system.components import dependency_probes
from personalscraper.app.system.reads import LockState, SystemReads
from personalscraper.app.tunnels.staging import LibraryJournal
from personalscraper.conf.environment import Environment
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.schedules import JobId, JobScheduleConfig, SchedulesConfig
from personalscraper.core.app_store import ensure_app_schema
from personalscraper.http_v1.models.maintenance import DeletionJournal
from personalscraper.i18n import Language
from personalscraper.indexer.db import ensure_library_schema
from personalscraper.indexer.destructive_journal import (
    DISCARD_DETAIL,
    DOWNLOAD_DETAIL,
    EXCHANGED_DELETED_DETAIL,
    EXCHANGED_DETAIL,
    GIVEN_BACK_DETAIL,
    INTENT_PREFIX,
    KEPT_DETAIL,
    PARTIAL_PREFIX,
    UNKNOWN_PREFIX,
    AppDestructionJournal,
    record_destruction,
)
from personalscraper.lock import dispatch_disk_lock
from personalscraper.maintenance.disk_cleaner import CleanResult, _clean_media_dir

_GIB = 1024**3

#: Wednesday 2026-03-18, 03:16 on the machine's clock.
_NOW = datetime(2026, 3, 18, 3, 16).timestamp()


class _Clock:
    """A clock the test moves."""

    def __init__(self) -> None:
        """Start at :data:`_NOW`."""
        self.now = _NOW

    def __call__(self) -> float:
        """Read it.

        Returns:
            The epoch.
        """
        return self.now


@pytest.fixture
def config(test_config: Config) -> Config:
    """The synthetic configuration, its library store migrated and its data directory made.

    Args:
        test_config: The synthetic configuration.

    Returns:
        The configuration.
    """
    assert test_config.indexer.db_path is not None
    Path(test_config.indexer.db_path).parent.mkdir(parents=True, exist_ok=True)
    ensure_library_schema(Path(test_config.indexer.db_path))
    test_config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    return test_config


@pytest.fixture
def store(config: Config) -> Iterator[AppStore]:
    """The configuration's ``app.db``, where the run history lives too.

    Args:
        config: The configuration, whose ``app_db_path`` is opened.

    Yields:
        The store.
    """
    ensure_app_schema(config.app_db_path)
    app_store = AppStore(config.app_db_path)
    try:
        yield app_store
    finally:
        app_store.close()


@pytest.fixture
def clock() -> _Clock:
    """The fake clock.

    Returns:
        The clock.
    """
    return _Clock()


#: The scheduler on: it alone fires a job (prod's PM2 schedule apps are deleted, K9 P16).
_SCHEDULER_ON = SchedulesConfig(enabled=True)


def _reads(config: Config, store: AppStore, clock: _Clock, schedules: SchedulesConfig | None = None) -> SystemReads:
    """The reads over the test's stores, as prod.

    Args:
        config: The configuration.
        store: ``app.db``.
        clock: The clock.
        schedules: The ``schedules`` file; the configuration's when not given.

    Returns:
        The reads.
    """
    if schedules is not None:
        config = config.model_copy(update={"schedules": schedules})
    assert config.indexer.db_path is not None
    return SystemReads(
        config, store, library_db=Path(config.indexer.db_path), environment=Environment.PROD, clock=clock
    )


def _sql(config: Config, statement: str, *params: Any, app: bool = False) -> int:
    """Write one row in ``library.db`` (or in ``app.db`` when *app*).

    Args:
        config: The configuration.
        statement: The statement.
        *params: Its values.
        app: Write in ``app.db`` (migrated first) instead of ``library.db``.

    Returns:
        The inserted row's id.
    """
    assert config.indexer.db_path is not None
    if app:
        ensure_app_schema(config.app_db_path)
    conn = sqlite3.connect(config.app_db_path if app else config.indexer.db_path)
    try:
        cursor = conn.execute(statement, params)
        conn.commit()
        return int(cursor.lastrowid or 0)
    finally:
        conn.close()


def _run_row(
    config: Config,
    uid: str,
    started_at: float,
    *,
    outcome: str = "success",
    kind: str = "maintenance",
    command: str | None = None,
    steps: list[dict[str, Any]] | None = None,
    pid: int | None = None,
    trigger: str = "web",
    dry_run: bool = False,
    ended_at: float | None = None,
    options_json: str | None = None,
) -> None:
    """Insert one ``pipeline_run`` row.

    Args:
        config: The configuration.
        uid: The run's uid.
        started_at: When it started.
        outcome: How it ended, or ``running``.
        kind: Its kind.
        command: Its command.
        steps: Its steps.
        pid: Its process.
        trigger: Its trigger.
        dry_run: Whether it only previewed.
        ended_at: When it ended.
        options_json: What it was asked.
    """
    _sql(
        config,
        "INSERT INTO pipeline_run (run_uid, trigger, dry_run, started_at, outcome, steps_json, pid, kind, command,"
        " ended_at, options_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        uid,
        trigger,
        int(dry_run),
        started_at,
        outcome,
        json.dumps(steps or []),
        pid,
        kind,
        command,
        ended_at,
        options_json,
        app=True,
    )


def _supervisor_up(store: AppStore, clock: _Clock) -> None:
    """Give the supervisor a live lease.

    Args:
        store: ``app.db``.
        clock: The clock.
    """
    store.lease.claim(os.getpid(), "host", clock.now, 60.0, lambda pid: True)


def _running(store: AppStore, request: RunRequest) -> None:
    """Queue a request and admit it.

    Args:
        store: ``app.db``.
        request: The request.
    """
    store.runs.insert(request)
    request.admit(os.getpid(), request.asked_at)
    assert store.runs.save(request)


# --- errors ------------------------------------------------------------------


def test_two_of_nine_runs_failed_over_seven_days(config: Config, store: AppStore, clock: _Clock) -> None:
    """Quiet passes count as ran; a killed run is no failure; what is older than a week is not counted."""
    day = 86400.0
    for index in range(5):
        _run_row(config, f"ok-{index}", clock.now - day - index, command="seed-sweep")
    _run_row(config, "killed", clock.now - 2 * day, outcome="killed", command="grab")
    _run_row(config, "live", clock.now - 60, outcome="running", command="grab")
    _run_row(
        config,
        "first-error",
        clock.now - 3 * day,
        outcome="error",
        kind="pipeline",
        steps=[{"name": "scrape", "status": "error"}],
    )
    _run_row(config, "last-error", clock.now - day / 2, outcome="error", command="library-gc", dry_run=True)
    _run_row(config, "old-error", clock.now - 8 * day, outcome="error", command="grab")

    errors = _reads(config, store, clock).errors()

    assert (errors.total, errors.out_of) == (2, 9)
    latest = errors.latest
    assert latest is not None
    assert (latest.run_uid, latest.at, latest.command, latest.dry_run, latest.step, latest.code) == (
        "last-error",
        clock.now - day / 2,
        "library-gc",
        True,
        None,
        None,
    )


def test_the_latest_failure_names_its_step_and_no_command_for_a_pipeline_run(
    config: Config, store: AppStore, clock: _Clock
) -> None:
    """A step that failed is a ``step_error``."""
    _run_row(
        config,
        "run",
        clock.now - 60,
        outcome="error",
        kind="pipeline",
        command="tunnel",
        steps=[{"name": "sort", "status": "success"}, {"name": "scrape", "status": "error"}],
    )

    latest = _reads(config, store, clock).errors().latest

    assert latest is not None
    assert (latest.command, latest.step, latest.code) == (None, "scrape", "step_error")


def test_a_week_without_failure_has_no_latest(config: Config, store: AppStore, clock: _Clock) -> None:
    """Nothing failed."""
    errors = _reads(config, store, clock).errors()

    assert (errors.total, errors.out_of, errors.latest) == (0, 0, None)


def test_an_unreadable_index_is_refused(config: Config, store: AppStore, clock: _Clock) -> None:
    """The reads over ``library.db`` refuse rather than answer zeros."""
    assert config.indexer.db_path is not None
    Path(config.indexer.db_path).write_bytes(b"not a database")
    system = _reads(config, store, clock)

    for read in (system.index_health, system.schedulers):
        with pytest.raises(AppUnavailable):
            read()


def test_an_unreadable_run_history_is_refused(config: Config, store: AppStore, clock: _Clock, tmp_path: Path) -> None:
    """The errors and the journal of deletions moved to ``app.db`` (k9 P17a): they refuse a broken one too."""
    broken = tmp_path / "broken"
    broken.mkdir()
    (broken / "app.db").write_bytes(b"not a database")
    moved = config.model_copy(update={"paths": config.paths.model_copy(update={"data_dir": broken})})
    assert moved.app_db_path == broken / "app.db"
    system = _reads(moved, store, clock)

    for read in (system.errors, system.deletion_journal):
        with pytest.raises(AppUnavailable):
            read()


# --- disks -------------------------------------------------------------------


def test_a_disk_under_its_floor_is_nearly_full_and_an_unmounted_one_offline(
    config: Config, store: AppStore, clock: _Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each disk against the floor the engine files by, the staging disk against the ingest's."""
    first, second, third = config.disks
    floor = config.thresholds.min_free_space_disk_gb * _GIB
    free = {
        first.path: int(floor) + 1,
        second.path: int(floor) - 1,
        config.paths.staging_dir: config.thresholds.min_free_space_staging_gb * _GIB - 1,
    }
    monkeypatch.setattr(
        reads,
        "get_disk_status",
        lambda disk: SimpleNamespace(is_mounted=disk.path != third.path, free_space_gb=0.0),
    )
    monkeypatch.setattr(reads, "is_mounted", lambda path: True)
    monkeypatch.setattr(
        reads.shutil, "disk_usage", lambda path: SimpleNamespace(free=free[path], total=1000 * _GIB, used=0)
    )

    disks = _reads(config, store, clock).disks()

    assert [(disk.id, disk.state, disk.free_bytes, disk.total_bytes) for disk in disks] == [
        (first.id, "room", free[first.path], 1000 * _GIB),
        (second.id, "nearly_full", free[second.path], 1000 * _GIB),
        (third.id, "offline", None, None),
        ("staging", "nearly_full", free[config.paths.staging_dir], 1000 * _GIB),
    ]


def test_each_disk_serves_the_floor_its_state_was_decided_against(
    config: Config, store: AppStore, clock: _Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Row 905: the staging's floor and a library disk's are two keys; each row serves the one it was read by.

    One byte above its floor reads « room », one byte under « nearly_full », each with that floor; an offline
    disk still serves its floor.
    """
    thresholds = config.thresholds.model_copy(update={"min_free_space_disk_gb": 100, "min_free_space_staging_gb": 20})
    config = config.model_copy(update={"thresholds": thresholds})
    first, second, third = config.disks
    disk_floor, staging_floor = 100 * _GIB, 20 * _GIB
    free = {first.path: disk_floor + 1, second.path: disk_floor - 1, config.paths.staging_dir: staging_floor + 1}
    monkeypatch.setattr(
        reads,
        "get_disk_status",
        lambda disk: SimpleNamespace(is_mounted=disk.path != third.path, free_space_gb=0.0),
    )
    monkeypatch.setattr(reads, "is_mounted", lambda path: True)
    monkeypatch.setattr(
        reads.shutil, "disk_usage", lambda path: SimpleNamespace(free=free[path], total=1000 * _GIB, used=0)
    )

    disks = _reads(config, store, clock).disks()

    assert [(disk.id, disk.state, disk.floor_bytes) for disk in disks] == [
        (first.id, "room", disk_floor),
        (second.id, "nearly_full", disk_floor),
        (third.id, "offline", disk_floor),
        ("staging", "room", staging_floor),
    ]
    free[config.paths.staging_dir] = staging_floor - 1
    staging = _reads(config, store, clock).disks()[-1]
    assert (staging.state, staging.floor_bytes) == ("nearly_full", staging_floor)


def test_a_staging_whose_volume_is_not_mounted_is_offline(
    config: Config, store: AppStore, clock: _Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A folder left on the system disk under an unmounted volume's name is not that volume: no figure."""
    monkeypatch.setattr(reads, "get_disk_status", lambda disk: SimpleNamespace(is_mounted=False, free_space_gb=0.0))
    monkeypatch.setattr(reads, "is_mounted", lambda path: False)
    monkeypatch.setattr(reads.shutil, "disk_usage", lambda path: SimpleNamespace(free=1, total=2, used=0))
    paths = config.paths.model_copy(update={"staging_dir": Path("/Volumes/Absent/staging")})

    staging = _reads(config.model_copy(update={"paths": paths}), store, clock).disks()[-1]

    assert (staging.id, staging.state, staging.free_bytes) == ("staging", "offline", None)


def test_a_staging_on_the_system_disk_is_read(
    config: Config, store: AppStore, clock: _Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The system disk is always there, though it is no mounted volume."""
    monkeypatch.setattr(reads, "get_disk_status", lambda disk: SimpleNamespace(is_mounted=False, free_space_gb=0.0))
    monkeypatch.setattr(reads, "is_mounted", lambda path: False)
    config.paths.staging_dir.mkdir(parents=True, exist_ok=True)

    staging = _reads(config, store, clock).disks()[-1]

    assert staging.state != "offline"
    assert staging.free_bytes is not None


# --- the index's health -------------------------------------------------------


def _item(config: Config, kind: str, *, nfo: str | None, provider: str | None) -> int:
    """Insert one ``media_item``.

    Args:
        config: The configuration.
        kind: ``movie`` or ``show``.
        nfo: Its NFO status.
        provider: Its canonical provider, which names it; ``None`` for a title held under no id.

    Returns:
        Its id.
    """
    return _sql(
        config,
        "INSERT INTO media_item (kind, title, title_sort, category_id, nfo_status, canonical_provider,"
        " external_ids_json, date_created, date_modified) VALUES (?, ?, ?, 'movies', ?, ?, ?, 0, 0)",
        kind,
        f"title-{kind}-{nfo}-{provider}",
        "t",
        nfo,
        provider,
        "{}" if provider is None else json.dumps({provider: {"series_id": "1", "episode_id": None}}),
    )


def test_the_index_health_is_figures_with_a_state_where_one_is_an_anomaly(
    config: Config, store: AppStore, clock: _Clock
) -> None:
    """The figures, in the contract's order."""
    for item in (
        _item(config, "movie", nfo="valid", provider="tmdb"),
        _item(config, "movie", nfo="invalid", provider=None),
        _item(config, "show", nfo=None, provider="tvdb"),
    ):
        _live(config, item)
    _sql(
        config,
        "INSERT INTO scan_run (mode, status, started_at, generation) VALUES ('full', 'ok', ?, 1)",
        int(clock.now) - 100,
    )

    facts = _reads(config, store, clock).index_health()

    assert [(fact.id, fact.count, fact.state, fact.parts) for fact in facts] == [
        ("items", 3, None, {"files": 3, "movies": 2, "shows": 1}),
        ("last_scan", None, "succeeded", None),
        ("repair_queue", 0, "none", None),
        ("outbox", 0, "none", None),
        ("nfo", 2, "to_clean", {"invalid": 1, "missing": 1}),
        ("soft_deleted", 0, "none", None),
        ("unidentified", 1, "to_clean", None),
        ("without_french", 0, "none", {"unnamed": 0}),
    ]
    assert (facts[1].at, facts[1].mode) == (int(clock.now) - 100, "full")


def test_a_figure_of_the_index_names_the_first_media_it_counts(config: Config, store: AppStore, clock: _Clock) -> None:
    """« Fiches à revoir : 1 invalide » led to a row saying the same words: nobody could tell which title."""
    _live(config, _item(config, "movie", nfo="valid", provider="tmdb"))
    _live(config, _item(config, "show", nfo=None, provider="tvdb"))
    _live(config, _item(config, "movie", nfo="invalid", provider=None))
    for _ in range(5):
        _live(config, _item(config, "movie", nfo="missing", provider="tmdb"))

    facts = {fact.id: fact for fact in _reads(config, store, clock).index_health()}

    assert facts["unidentified"].titles == ("title-movie-invalid-None",)
    # The invalid ones first, five at most.
    assert facts["nfo"].titles[0] == "title-movie-invalid-None"
    assert (facts["nfo"].count, len(facts["nfo"].titles)) == (7, 5)
    assert facts["items"].titles == ()


def _live(config: Config, item: int) -> None:
    """Give one item a live file, as a title the library lists holds.

    Args:
        config: The configuration.
        item: The item's id.
    """
    disk = _sql(
        config,
        "INSERT INTO disk (uuid, label, mount_path, is_mounted) VALUES (?, 'd', ?, 1)",
        f"u{item}",
        f"/vol/{item}",
    )
    folder = _sql(config, "INSERT INTO path (disk_id, rel_path) VALUES (?, ?)", disk, f"films/Film {item}")
    release = _sql(config, "INSERT INTO media_release (item_id) VALUES (?)", item)
    _file(config, release, folder, "film.mkv")


def test_a_title_with_no_live_file_is_not_counted_among_the_library_s(
    config: Config, store: AppStore, clock: _Clock
) -> None:
    """Row 760: the System screen counted every row of the index, the library the live titles alone."""
    _live(config, _item(config, "movie", nfo="valid", provider="tmdb"))
    gone = _item(config, "movie", nfo="valid", provider="tvdb")
    disk = _sql(config, "INSERT INTO disk (uuid, label, mount_path, is_mounted) VALUES ('gone', 'd', '/vol/gone', 1)")
    folder = _sql(config, "INSERT INTO path (disk_id, rel_path) VALUES (?, 'films/Gone (2020)')", disk)
    _file(config, _sql(config, "INSERT INTO media_release (item_id) VALUES (?)", gone), folder, "x.mkv", deleted_at=100)
    _item(config, "show", nfo="valid", provider="tvdb")

    facts = {fact.id: fact for fact in _reads(config, store, clock).index_health()}

    assert facts["items"].count == 1
    assert facts["items"].parts == {"files": 1, "movies": 1, "shows": 0}


def test_what_waits_on_the_index_and_its_files_are_counted(config: Config, store: AppStore, clock: _Clock) -> None:
    """The pending repairs and writes alone, the live files apart from the tombstoned ones."""
    disk = _sql(config, "INSERT INTO disk (uuid, label, mount_path, is_mounted) VALUES ('u', 'd', '/vol/d', 1)")
    folder = _sql(config, "INSERT INTO path (disk_id, rel_path) VALUES (?, 'films/Film (2020)')", disk)
    item = _item(config, "movie", nfo="valid", provider="tmdb")
    release = _sql(config, "INSERT INTO media_release (item_id) VALUES (?)", item)
    for index, deleted_at in enumerate((None, None, None, 100, 100)):
        _file(config, release, folder, f"{index}.mkv", deleted_at=deleted_at)
    for index, status in enumerate(("pending", "pending", "done", "failed", "running")):
        _sql(
            config,
            "INSERT INTO repair_queue (scope, scope_id, reason, enqueued_at, status) VALUES ('item', ?, 'r', 1, ?)",
            index,
            status,
        )
    for status in ("pending", "done", "failed", "deferred"):
        _sql(
            config,
            "INSERT INTO index_outbox (source, op, payload_json, created_at, status)"
            " VALUES ('dispatch', 'move', '{}', 1, ?)",
            status,
        )

    facts = {fact.id: fact for fact in _reads(config, store, clock).index_health()}

    assert facts["items"].parts == {"files": 3, "movies": 1, "shows": 0}
    assert [
        (fact_id, facts[fact_id].count, facts[fact_id].state) for fact_id in ("repair_queue", "outbox", "soft_deleted")
    ] == [
        ("repair_queue", 2, "to_clean"),
        ("outbox", 1, None),  # the index's next write propagates it: nobody has anything to do
        # No act takes them out: a figure, not something to do.
        ("soft_deleted", 2, None),
    ]


def test_the_files_filed_without_a_french_track_are_counted(config: Config, store: AppStore, clock: _Clock) -> None:
    """Only what is certain: no language left unsaid, none a reader made up, no trailer, no extra, no sample."""
    disk = _sql(config, "INSERT INTO disk (uuid, label, mount_path, is_mounted) VALUES ('u', 'd', '/vol/d', 1)")
    film = _sql(config, "INSERT INTO path (disk_id, rel_path) VALUES (?, 'films/Extras (2020)')", disk)
    bonus = _sql(config, "INSERT INTO path (disk_id, rel_path) VALUES (?, 'films/Extras (2020)/Trailers')", disk)
    item = _item(config, "movie", nfo="valid", provider="tmdb")
    release = _sql(config, "INSERT INTO media_release (item_id) VALUES (?)", item)
    held: tuple[tuple[str, int, int | None, tuple[str | None, ...]], ...] = (
        ("written.mkv", film, None, ("eng",)),
        ("two.mkv", film, None, ("eng", "jpn")),
        ("other-container.mp4", film, None, ("en",)),
        ("made-up.mkv", film, None, ("en",)),  # MediaInfo's English for a Matroska track that names none
        ("unwritten.mkv", film, None, (None,)),
        ("undetermined.mkv", film, None, ("eng", "und")),
        ("french-too.mkv", film, None, ("eng", "fr-CA")),
        ("french.mkv", film, None, ("fre",)),
        ("french-in-full.avi", film, None, ("Français",)),
        ("nothing-in-full.avi", film, None, ("inconnu",)),
        ("gone.mkv", film, 100, ("eng",)),
        ("titled-english.mkv", film, None, ("jpn", "=Anglais VO")),
        ("titled-french.mkv", film, None, ("jpn", "=Français")),
        ("titled-original.mkv", film, None, ("jpn", "=VO")),
        ("Extras (2020)-trailer.mp4", film, None, ("eng",)),
        ("sample.mkv", film, None, ("eng",)),
        ("teaser.mp4", bonus, None, ("eng",)),
    )
    for name, folder, deleted_at, languages in held:
        _file(config, release, folder, name, deleted_at=deleted_at)
        for track, language in enumerate(languages):
            _sql(
                config,
                "INSERT INTO media_stream (file_id, idx, kind, lang, title)"
                " VALUES ((SELECT id FROM media_file WHERE filename = ?), ?, 'audio', ?, ?)",
                name,
                track,
                None if language is not None and language.startswith("=") else language,
                language[1:] if language is not None and language.startswith("=") else None,
            )

    [fact] = [one for one in _reads(config, store, clock).index_health() if one.id == "without_french"]

    assert (fact.count, fact.state, fact.parts) == (4, None, {"unnamed": 5})


def test_no_french_is_counted_where_another_audio_is_accepted(config: Config, store: AppStore, clock: _Clock) -> None:
    """A file in its original version is what such a configuration asks for."""
    config.acquire.accepted_audio = ["VF", "VO"]

    assert "without_french" not in {fact.id for fact in _reads(config, store, clock).index_health()}


def test_the_outbox_says_since_when_its_oldest_write_waits(config: Config, store: AppStore, clock: _Clock) -> None:
    """The outbox's figure carries the moment its oldest pending write was published (preprod reading).

    A write published three days before read « 1 en attente » as one published a second ago: the contract
    served no age. A write already applied, however old, is not the oldest waiting.
    """
    for created_at, status in ((100, "done"), (700, "pending"), (400, "pending"), (900, "pending")):
        _sql(
            config,
            "INSERT INTO index_outbox (source, op, payload_json, created_at, status)"
            " VALUES ('scanner', 'move', '{}', ?, ?)",
            created_at,
            status,
        )

    facts = {fact.id: fact for fact in _reads(config, store, clock).index_health()}

    assert (facts["outbox"].count, facts["outbox"].at) == (3, 400)
    assert facts["repair_queue"].at is None


def test_an_empty_outbox_says_no_moment(config: Config, store: AppStore, clock: _Clock) -> None:
    """Nothing waiting: the outbox's figure carries no moment."""
    facts = {fact.id: fact for fact in _reads(config, store, clock).index_health()}

    assert (facts["outbox"].count, facts["outbox"].at) == (0, None)


@pytest.mark.parametrize(
    ("status", "age", "state"),
    [("running", 60, None), ("running", 3601, "late"), ("failed", 60, "failed"), ("aborted", 60, "failed")],
)
def test_the_last_scan_says_how_it_ended_or_that_it_is_late(
    config: Config, store: AppStore, clock: _Clock, status: str, age: int, state: str | None
) -> None:
    """Late once it has run for over an hour."""
    _sql(
        config,
        "INSERT INTO scan_run (mode, status, started_at, generation) VALUES ('quick', ?, ?, 1)",
        status,
        int(clock.now) - age,
    )

    facts = {fact.id: fact for fact in _reads(config, store, clock).index_health()}

    assert facts["last_scan"].state == state


def test_a_scan_the_bulk_change_guard_froze_is_said_frozen_with_what_it_counted(
    config: Config, store: AppStore, clock: _Clock
) -> None:
    """Not a failure like another (row 804): the state is ``frozen`` and the sample's counts are served."""
    scan_id = _sql(
        config,
        "INSERT INTO scan_run (mode, status, started_at, generation) VALUES ('quick', 'failed', ?, 1)",
        int(clock.now) - 60,
    )
    _sql(
        config,
        "INSERT INTO scan_event (scan_id, ts, event, payload_json) VALUES (?, ?, 'indexer.scan.bulk_change_frozen', ?)",
        scan_id,
        int(clock.now) - 59,
        '{"disk_uuid": "uuid-a", "delta": 0.8, "gone": 3, "changed": 1, "unreadable": 0, "asked": 5}',
    )

    facts = {fact.id: fact for fact in _reads(config, store, clock).index_health()}

    assert facts["last_scan"].state == "frozen"
    assert facts["last_scan"].parts == {"gone": 3, "changed": 1, "unreadable": 0, "asked": 5}


def test_a_freeze_of_an_older_scan_does_not_freeze_the_last_one(config: Config, store: AppStore, clock: _Clock) -> None:
    """The walk run again with the confirmation succeeded: the last scan says so."""
    frozen = _sql(
        config,
        "INSERT INTO scan_run (mode, status, started_at, generation) VALUES ('quick', 'failed', ?, 1)",
        int(clock.now) - 600,
    )
    _sql(
        config,
        "INSERT INTO scan_event (scan_id, ts, event, payload_json) VALUES (?, ?, 'indexer.scan.bulk_change_frozen', ?)",
        frozen,
        int(clock.now) - 599,
        "{}",
    )
    _sql(
        config,
        "INSERT INTO scan_run (mode, status, started_at, generation) VALUES ('quick', 'ok', ?, 2)",
        int(clock.now) - 60,
    )

    facts = {fact.id: fact for fact in _reads(config, store, clock).index_health()}

    assert facts["last_scan"].state == "succeeded"
    assert facts["last_scan"].parts is None


def test_the_last_scan_is_the_one_that_walked_the_library_not_the_drain_after_it(
    config: Config, store: AppStore, clock: _Clock
) -> None:
    """A full scan applies the waiting writes at its end, under a ``repair`` run nobody launched."""
    at = int(clock.now) - 60
    for mode in ("full", "repair"):
        _sql(config, "INSERT INTO scan_run (mode, status, started_at, generation) VALUES (?, 'ok', ?, 1)", mode, at)

    facts = {fact.id: fact for fact in _reads(config, store, clock).index_health()}

    assert (facts["last_scan"].mode, facts["last_scan"].at) == ("full", at)


def test_an_index_never_scanned_has_no_last_scan(config: Config, store: AppStore, clock: _Clock) -> None:
    """A null state means « still running »: a scan that never was is not listed."""
    assert "last_scan" not in [fact.id for fact in _reads(config, store, clock).index_health()]


# --- the locks ---------------------------------------------------------------


def test_a_lock_held_by_a_maintenance_run_names_it(config: Config, store: AppStore, clock: _Clock) -> None:
    """The running request of the pipeline lane is the holder."""
    request = RunRequest.ask(
        RunKind.MAINTENANCE, RunTrigger.WEB, MaintenanceJob("library-clean", False), AccountId("a"), clock.now
    )
    _running(store, request)

    lock = _reads(config, store, clock).locks().pipeline_lock

    assert (lock.held, lock.stale, lock.pid) == (True, False, os.getpid())
    assert (lock.holder, lock.command, lock.run_uid) == ("maintenance", "library-clean", request.uid)
    assert lock.age_s is not None


def test_a_dry_run_holds_no_lock(config: Config, store: AppStore, clock: _Clock) -> None:
    """A dry maintenance action runs in the jobs lane: nothing is held, nothing is drawn as held."""
    _running(
        store,
        RunRequest.ask(RunKind.JOB, RunTrigger.WEB, MaintenanceJob("library-clean", True), AccountId("a"), clock.now),
    )
    _run_row(config, "dry", clock.now, outcome="running", command="library-clean", pid=os.getpid(), dry_run=True)

    lock = _reads(config, store, clock).locks().pipeline_lock

    assert (lock.held, lock.stale, lock.pid, lock.age_s) == (False, False, None, None)
    assert (lock.holder, lock.command, lock.run_uid) == (None, None, None)


@pytest.mark.parametrize(
    ("kind", "trigger", "options", "holder"),
    [
        (RunKind.PIPELINE, RunTrigger.WEB, RunOptions(), "pipeline"),
        (RunKind.PIPELINE, RunTrigger.SCRAPE_RESOLVE, RunOptions(), "decision"),
        (RunKind.RESCRAPE, RunTrigger.WEB, RunOptions(), "rescrape"),
    ],
)
def test_a_running_request_says_what_holds_the_lock(
    config: Config,
    store: AppStore,
    clock: _Clock,
    kind: RunKind,
    trigger: RunTrigger,
    options: RunOptions,
    holder: str,
) -> None:
    """A run, an identification resume, a re-identification: none names a command."""
    _running(store, RunRequest.ask(kind, trigger, options, AccountId("a"), clock.now))

    lock = _reads(config, store, clock).locks().pipeline_lock

    assert (lock.holder, lock.command) == (holder, None)


def _admit(store: AppStore, request: RunRequest, worker_pid: int | None) -> RunRequest:
    """Queue a request and admit it under *worker_pid*, as the supervisor does before the worker starts.

    Args:
        store: ``app.db``.
        request: The request.
        worker_pid: Its worker's process id; ``None`` while the worker is not started.

    Returns:
        The stored request.
    """
    store.runs.insert(request)
    request.admit(worker_pid, request.asked_at)
    assert store.runs.save(request)
    return request


def test_a_run_admitted_holds_the_lock(config: Config, store: AppStore, clock: _Clock) -> None:
    """The writer is the request: held from its admission, by its worker."""
    request = _admit(
        store,
        RunRequest.ask(RunKind.PIPELINE, RunTrigger.WEB, RunOptions(), AccountId("a"), clock.now - 90),
        os.getpid(),
    )

    lock = _reads(config, store, clock).locks().pipeline_lock

    assert (lock.held, lock.stale, lock.pid, lock.age_s) == (True, False, os.getpid(), 90.0)
    assert (lock.holder, lock.command, lock.run_uid) == ("pipeline", None, request.uid)


def test_a_run_admitted_whose_worker_has_not_started_is_held_with_no_pid(
    config: Config, store: AppStore, clock: _Clock
) -> None:
    """Held from the admission, its worker not there yet."""
    request = _admit(
        store, RunRequest.ask(RunKind.PIPELINE, RunTrigger.WEB, RunOptions(), AccountId("a"), clock.now), None
    )

    lock = _reads(config, store, clock).locks().pipeline_lock

    assert (lock.held, lock.stale, lock.pid) == (True, False, None)
    assert (lock.holder, lock.run_uid) == ("pipeline", request.uid)


def test_a_run_whose_worker_is_gone_is_stale_until_it_is_settled(
    config: Config, store: AppStore, clock: _Clock
) -> None:
    """Drawn stale with its worker's pid, held by nothing: the supervisor settles it at its next tick."""
    _admit(
        store, RunRequest.ask(RunKind.PIPELINE, RunTrigger.WEB, RunOptions(), AccountId("a"), clock.now), 2**22 + 12345
    )

    lock = _reads(config, store, clock).locks().pipeline_lock

    assert (lock.held, lock.stale, lock.pid, lock.holder, lock.run_uid) == (False, True, 2**22 + 12345, None, None)


def test_a_settled_run_holds_nothing(config: Config, store: AppStore, clock: _Clock) -> None:
    """Settled: no writer, nothing drawn."""
    request = _admit(
        store, RunRequest.ask(RunKind.PIPELINE, RunTrigger.WEB, RunOptions(), AccountId("a"), clock.now), os.getpid()
    )
    request.settle(Settlement.SUCCESS, clock.now + 1)
    assert store.runs.save(request)

    assert _reads(config, store, clock).locks().pipeline_lock == LockState()


def test_a_hand_commands_lease_is_not_the_supervisor_up(config: Config, store: AppStore, clock: _Clock) -> None:
    """The System page reads the engine up only for a supervisor's lease."""
    store.lease.claim(
        os.getpid(), "host", clock.now, 60.0, lambda pid: True, holder_kind=COMMAND_HOLDER, holder_command="run"
    )

    assert _reads(config, store, clock)._supervisor_up(clock.now) is False


@pytest.mark.parametrize(
    ("command", "holder", "named"),
    [("library-gc", "maintenance", "library-gc"), ("run", "pipeline", None), (None, "pipeline", None)],
)
def test_a_hand_command_holding_the_lease_reads_as_its_kind_of_holder(
    config: Config, store: AppStore, clock: _Clock, command: str | None, holder: str, named: str | None
) -> None:
    """A catalogue action by hand reads ``maintenance`` with its command; any other reads ``pipeline``."""
    found = Writer(kind="command", uid=None, request_kind=None, command=command, pid=1, since=clock.now, alive=True)

    assert _reads(config, store, clock)._holder(found) == (holder, named, None)


def test_the_batch_began_at_the_admission_of_the_run(config: Config, store: AppStore, clock: _Clock) -> None:
    """The dispatch stages the run writes are newer than its admission."""
    _admit(store, RunRequest.ask(RunKind.PIPELINE, RunTrigger.WEB, RunOptions(), AccountId("a"), clock.now - 90), None)

    assert _reads(config, store, clock)._batch_since() == clock.now - 90


def test_a_rescrape_has_no_batch(config: Config, store: AppStore, clock: _Clock) -> None:
    """A rescrape files nothing: no stage is hidden for it."""
    _admit(
        store, RunRequest.ask(RunKind.RESCRAPE, RunTrigger.WEB, RunOptions(), AccountId("a"), clock.now), os.getpid()
    )

    assert _reads(config, store, clock)._batch_since() is None


def test_the_two_pauses_are_read_with_their_ages(config: Config, store: AppStore, clock: _Clock) -> None:
    """Each sentinel file is a pause."""
    pause = config.paths.data_dir / "pipeline.pause"
    pause.write_text("")
    os.utime(pause, (clock.now - 30, clock.now - 30))

    sentinels = _reads(config, store, clock).locks().sentinels

    assert (sentinels.pause, sentinels.pause_age_s) == (True, 30.0)
    assert (sentinels.watcher_paused, sentinels.watcher_paused_age_s) == (False, None)


def test_the_orphan_sweep_answers_pending_first_then_what_it_found(
    config: Config, store: AppStore, clock: _Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The walk runs in a thread; its result is remembered for 60 s."""
    config.paths.staging_dir.mkdir(parents=True, exist_ok=True)
    (config.paths.staging_dir / ".tmp_dispatch_x").mkdir()
    walking = threading.Event()
    walked: list[int] = []
    walk = reads._walk_orphans

    def held(*args: Any) -> Any:
        """Count the walk, and hold it until the test lets it go.

        Returns:
            What the walk found.
        """
        walked.append(1)
        walking.wait(5)
        return walk(*args)

    monkeypatch.setattr(reads, "_walk_orphans", held)
    system = _reads(config, store, clock)

    first = system.locks().sweep
    assert (first.status, first.orphans, first.age_s) == ("pending", (), None)
    # A read while the walk runs starts no second one over the disks.
    assert system.locks().sweep.status == "pending"
    walking.set()
    system.join_sweep()
    clock.now += 59
    ready = system.locks().sweep

    assert (ready.status, ready.age_s) == ("ready", 59.0)
    assert [(orphan.prefix, Path(orphan.path).name) for orphan in ready.orphans] == [
        (".tmp_dispatch_", ".tmp_dispatch_x")
    ]
    assert len(walked) == 1
    clock.now += 2
    assert system.locks().sweep.status == "ready"
    system.join_sweep()
    assert len(walked) == 2


def test_a_stage_a_live_dispatch_writes_is_no_leftover(
    config: Config, store: AppStore, clock: _Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A dispatch stage on a disk a tunnel files onto is in use."""
    monkeypatch.setattr(reads, "is_mounted", lambda path: True)
    first, second, _ = config.disks
    for disk in (first, second):
        Path(disk.path).mkdir(parents=True, exist_ok=True)
        (Path(disk.path) / ".tmp_dispatch_6_series_Rookie").mkdir()

    with dispatch_disk_lock(first.id, config.paths.data_dir):
        found = reads._walk_orphans(config, clock.now)
    assert [orphan.path for orphan in found] == [str(Path(second.path) / ".tmp_dispatch_6_series_Rookie")]


def test_a_dispatch_that_ends_during_the_walk_leaves_no_leftover(
    config: Config, store: AppStore, clock: _Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The disk lock is read before the walk too: a tunnel that lets its disk go mid-walk wrote no leftover."""
    monkeypatch.setattr(reads, "is_mounted", lambda path: True)
    disk = config.disks[0]
    Path(disk.path).mkdir(parents=True, exist_ok=True)
    (Path(disk.path) / ".tmp_dispatch_6_series_Rookie").mkdir()
    holding = ExitStack()
    holding.enter_context(dispatch_disk_lock(disk.id, config.paths.data_dir))
    walk = reads._walk

    def ending(*args: Any, **kwargs: Any) -> None:
        """Walk, the dispatch ending as soon as the walk has begun."""
        holding.close()
        walk(*args, **kwargs)

    monkeypatch.setattr(reads, "_walk", ending)

    assert reads._walk_orphans(config, clock.now) == ()


def test_a_dispatch_that_starts_during_the_walk_leaves_no_leftover(
    config: Config, store: AppStore, clock: _Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The disk lock is read after the walk too: a tunnel that takes its disk mid-walk writes no leftover."""
    monkeypatch.setattr(reads, "is_mounted", lambda path: True)
    disk = config.disks[0]
    Path(disk.path).mkdir(parents=True, exist_ok=True)
    holding = ExitStack()
    walk = reads._walk

    def starting(*args: Any, **kwargs: Any) -> None:
        """Walk, a dispatch taking the disk and writing its stage as soon as the walk has begun."""
        if not (Path(disk.path) / ".tmp_dispatch_6_series_Rookie").exists():
            holding.enter_context(dispatch_disk_lock(disk.id, config.paths.data_dir))
            _stage(disk.path, "Rookie")
        walk(*args, **kwargs)

    monkeypatch.setattr(reads, "_walk", starting)

    with holding:
        assert reads._walk_orphans(config, clock.now) == ()


def test_a_stage_the_batch_files_into_place_during_the_walk_is_no_leftover(
    config: Config, store: AppStore, clock: _Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stage gone by the walk's end was filed into place, even one older than the running batch's lock."""
    monkeypatch.setattr(reads, "is_mounted", lambda path: True)
    disk = config.disks[0]
    stage = _stage(disk.path, "Rookie", touched=clock.now - 1000)
    walk = reads._walk

    def filing(*args: Any, **kwargs: Any) -> None:
        """Walk, the batch's dispatch renaming its stage into place once the walk has seen its disk."""
        walk(*args, **kwargs)
        if args[1] == disk.id and kwargs.get("depth") == 0:
            stage.rename(Path(disk.path) / "Rookie")

    monkeypatch.setattr(reads, "_walk", filing)
    batch_since = max(stage.stat().st_mtime, stage.stat().st_ctime) + 100

    assert reads._walk_orphans(config, clock.now, batch_since) == ()


def _stage(disk_path: str | Path, name: str, *, touched: float | None = None) -> Path:
    """Make a dispatch stage on a disk.

    Args:
        disk_path: The disk.
        name: The medium.
        touched: Its modification time; now when not given.

    Returns:
        The stage.
    """
    stage = Path(disk_path) / f".tmp_dispatch_6_series_{name}"
    stage.mkdir(parents=True)
    if touched is not None:
        os.utime(stage, (touched, touched))
    return stage


def _swept(system: SystemReads) -> list[str]:
    """Walk once and answer the names of the entries found.

    Args:
        system: The reads.

    Returns:
        The entries' names.
    """
    system.locks()
    system.join_sweep()
    return sorted(Path(orphan.path).name for orphan in system.locks().sweep.orphans)


def test_the_batch_hides_only_the_stages_written_since_it_took_the_pipeline(
    config: Config, store: AppStore, clock: _Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Under a pipeline run, a stage older than its admission is a leftover still; a fresh one is its dispatch's."""
    monkeypatch.setattr(reads, "is_mounted", lambda path: True)
    disk = config.disks[0]
    left = _stage(disk.path, "Left")
    started = max(left.stat().st_mtime, left.stat().st_ctime) + 100
    _stage(disk.path, "Filing", touched=started + 100)
    (Path(disk.path) / "cat_x").mkdir()
    (Path(disk.path) / "cat_x" / ".ingest_tmp_Silo").mkdir()
    _running(store, RunRequest.ask(RunKind.PIPELINE, RunTrigger.WEB, RunOptions(), AccountId("a"), started))

    assert _swept(_reads(config, store, clock)) == [".ingest_tmp_Silo", ".tmp_dispatch_6_series_Left"]


def test_a_maintenance_holder_hides_no_stage(
    config: Config, store: AppStore, clock: _Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A maintenance command holds the pipeline and writes no stage: every stage is drawn."""
    monkeypatch.setattr(reads, "is_mounted", lambda path: True)
    disk = config.disks[0]
    _stage(disk.path, "Left")
    request = RunRequest.ask(
        RunKind.MAINTENANCE, RunTrigger.WEB, MaintenanceJob("library-clean", False), AccountId("a"), clock.now
    )
    _running(store, request)

    assert _swept(_reads(config, store, clock)) == [".tmp_dispatch_6_series_Left"]


def test_an_entry_names_its_disk_and_its_medium(
    config: Config, store: AppStore, clock: _Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What is drawn of an entry is its disk and the medium it was made for, never its local path."""
    monkeypatch.setattr(reads, "is_mounted", lambda path: True)
    disk = config.disks[0]
    Path(disk.path).mkdir(parents=True, exist_ok=True)
    (Path(disk.path) / ".tmp_dispatch_6_series_The Rookie (2018)").mkdir()
    (config.paths.staging_dir / "cat_x").mkdir(parents=True, exist_ok=True)
    (config.paths.staging_dir / "cat_x" / ".ingest_tmp_Silo").mkdir()

    found = reads._walk_orphans(config, clock.now)

    assert sorted((orphan.disk, orphan.name) for orphan in found) == [
        (disk.id, "The Rookie (2018)"),
        ("staging", "Silo"),
    ]


# --- the journal of deletions -------------------------------------------------


def _journal(
    config: Config, at: float, path: str, actor: str = "dispatch", op: str = "delete", run_uid: str | None = None
) -> None:
    """Append one ``destructive_op`` row.

    Args:
        config: The configuration.
        at: When.
        path: What.
        actor: By what.
        op: Which operation.
        run_uid: The run it was done under.
    """
    _sql(
        config,
        "INSERT INTO destructive_op (ts, op, path, actor, detail, run_uid) VALUES (?, ?, ?, ?, ?, ?)",
        at,
        op,
        path,
        actor,
        "a French sentence",
        run_uid,
        app=True,
    )


def test_the_journals_second_page(config: Config, store: AppStore, clock: _Clock) -> None:
    """Newest first, the total the whole journal's, the account kept out of the actor."""
    for index in range(5):
        _journal(config, 1000.0 + index, f"/medias/{index}", actor="web:account-1" if index == 2 else "dispatch")

    page = _reads(config, store, clock).deletion_journal(limit=2, offset=2)

    assert page.total == 5
    assert [(row.at, row.path, row.actor, row.op) for row in page.rows] == [
        (1002.0, "/medias/2", "web", "delete"),
        (1001.0, "/medias/1", "dispatch", "delete"),
    ]
    assert not hasattr(page.rows[0], "detail")


def test_a_journal_row_carries_the_title_the_index_holds_for_its_folder(
    config: Config, store: AppStore, clock: _Clock
) -> None:
    """A path in a medium's folder on a mounted disk is named; any other is not."""
    disk = _sql(config, "INSERT INTO disk (uuid, label, mount_path, is_mounted) VALUES ('u', 'd', '/vol/d', 1)")
    folder = _sql(config, "INSERT INTO path (disk_id, rel_path) VALUES (?, 'films/Some Film (2020)')", disk)
    item = _item(config, "movie", nfo="valid", provider="tmdb")
    release = _sql(config, "INSERT INTO media_release (item_id) VALUES (?)", item)
    _sql(
        config,
        "INSERT INTO media_file (release_id, path_id, filename, size_bytes, mtime_ns, scan_generation,"
        " last_verified_at) VALUES (?, ?, 'f.mkv', 1, 1, 1, 1)",
        release,
        folder,
    )
    _journal(config, 1001.0, "/vol/d/films/Some Film (2020)", op="overwrite")
    _journal(config, 1000.0, "/vol/d/films/Gone Film (1999)")

    rows = _reads(config, store, clock).deletion_journal().rows

    assert [row.title for row in rows] == ["title-movie-valid-tmdb", None]


def test_a_journal_row_says_the_kind_of_the_medium_it_names(config: Config, store: AppStore, clock: _Clock) -> None:
    """Row 536 D20: a film's row and a show's are not worded alike, so the row carries what the index knows."""
    disk = _sql(config, "INSERT INTO disk (uuid, label, mount_path, is_mounted) VALUES ('u', 'd', '/vol/d', 1)")
    for kind, folder_name in (("movie", "films/A Film (2020)"), ("show", "series/A Show (2021)")):
        folder = _sql(config, "INSERT INTO path (disk_id, rel_path) VALUES (?, ?)", disk, folder_name)
        item = _item(config, kind, nfo="valid", provider="tmdb")
        release = _sql(config, "INSERT INTO media_release (item_id) VALUES (?)", item)
        _sql(
            config,
            "INSERT INTO media_file (release_id, path_id, filename, size_bytes, mtime_ns, scan_generation,"
            " last_verified_at) VALUES (?, ?, 'f.mkv', 1, 1, 1, 1)",
            release,
            folder,
        )
    _journal(config, 1002.0, "/vol/d/films/A Film (2020)/A Film.nfo", op="metadata-refresh")
    _journal(config, 1001.0, "/vol/d/series/A Show (2021)/tvshow.nfo", op="metadata-refresh")
    _journal(config, 1000.0, "/vol/d/films/Gone Film (1999)/Gone.nfo", op="metadata-refresh")

    rows = _reads(config, store, clock).deletion_journal().rows

    assert [row.kind for row in rows] == ["movie", "show", None]
    assert [row.rewritten for row in rows] == [("nfo",)] * 3


def test_an_index_row_of_the_journal_is_titled_by_the_tombstone_of_its_medium(
    config: Config, store: AppStore, clock: _Clock
) -> None:
    """D-12: « index:media_item/<id> » names a row that is gone; the last tombstone before the line names it."""
    for deleted_at, title in ((900, "Reused Id"), (990, "Metropolis")):
        snapshot = json.dumps({"kind": "item", "snapshot": {"title": title, "kind": "movie"}})
        _sql(
            config,
            "INSERT INTO deleted_item (kind, original_id, deleted_at, reason, payload_json)"
            " VALUES ('item', 8, ?, 'r', ?)",
            deleted_at,
            snapshot,
        )
    _journal(config, 1000.0, "index:media_item/8", actor="web:account-1")
    _journal(config, 999.0, "index:media_item/9")

    rows = _reads(config, store, clock).deletion_journal().rows

    assert [(row.title, row.kind) for row in rows] == [("Metropolis", "movie"), (None, None)]


def test_a_journal_row_says_what_was_deleted(config: Config, store: AppStore, clock: _Clock) -> None:
    """A download gone with its torrent read as the film gone: each deletion says what it removed, and where."""
    disk = config.disks[0].path
    for path, actor, detail in (
        ("/downloads/complete/Film.2020.1080p-GRP.mkv", "web:account-1", f"{DOWNLOAD_DETAIL}Film.2020.1080p-GRP.mkv"),
        ("/downloads/complete/Purged", "preprod-purge", None),
        (str(disk / "films" / "Dr. Some Film (2020)"), "web:account-1", "x"),
        (str(disk / "films" / "Other (2021)" / "Other.nfo"), "maintenance", "x"),
        ("index:media_item/9", "repair", None),
        ("/staging/leftover", "clean", "x"),
    ):
        record_destruction(config.app_db_path, op="delete", path=path, actor=actor, detail=detail)
    record_destruction(config.app_db_path, op="move", path=str(disk / "films" / "A"), actor="maintenance")

    rows = _reads(config, store, clock).deletion_journal().rows

    assert [row.removed for row in reversed(rows)] == [
        "download",
        "download",
        "library-folder",
        "library-file",
        "index",
        "work",
        None,
    ]


@pytest.mark.parametrize(
    ("below", "removed"),
    [
        ("films/Other (2021)", "library-folder"),
        ("series/Show (2020)/Saison 02", "library-season"),
        ("series/Show (2020)/Specials", "library-season"),
        ("films/Other (2021)/.actors", "library-leftover"),
        ("series/Show (2020)/Saison 02/.actors", "library-leftover"),
        ("series/Show (2020)/Trailers", "library-leftover"),
    ],
)
def test_a_journal_row_says_how_much_of_the_medium_went(
    config: Config, store: AppStore, clock: _Clock, below: str, removed: str
) -> None:
    """A cleaned ``.actors`` read as the film's folder deleted; the path of a row already written tells which."""
    path = str(config.disks[0].path / below)
    record_destruction(config.app_db_path, op="delete", path=path, actor="disk-clean", detail="disk-clean: x")

    rows = _reads(config, store, clock).deletion_journal().rows

    assert [row.removed for row in rows] == [removed]


def test_a_purged_quarantine_entry_is_named_by_the_folder_it_was(
    config: Config, store: AppStore, clock: _Clock
) -> None:
    """Its place in the quarantine is a code: the row of its deletion showed « 32dd6c2733caa2f6 »."""
    staging = config.paths.staging_dir
    known, unknown = staging / "_quarantine" / "32dd6c2733caa2f6", staging / "_quarantine" / "77aa"
    record_destruction(
        config.app_db_path,
        op="delete",
        path=staging / "001-MOVIES" / "Paris (2020)",
        actor="web",
        detail=f"{DISCARD_DETAIL}Paris (2020) -> {known}",
    )
    for entry in (known, unknown):
        detail = f"Delete quarantined medium: {entry.name} at 1"
        record_destruction(config.app_db_path, op="delete", path=entry, actor="web:account-1", detail=detail)

    rows = _reads(config, store, clock).deletion_journal().rows

    assert [row.title for row in rows] == [None, "Paris (2020)", None]


def test_a_quarantine_entry_made_file_by_file_is_named_by_the_medium_they_left(config: Config) -> None:
    """A release parted from its show goes file by file, each with its line: the entry came from the show's folder."""
    show, entry = config.paths.staging_dir / "002-TVSHOWS" / "Drift (2020)", config.paths.staging_dir / "_quarantine/e1"
    for name in ("Saison 01/S01E02.srt", "Saison 01/S01E02.mkv"):
        detail = f"{DISCARD_DETAIL}{Path(name).name} -> {entry / name}"
        record_destruction(config.app_db_path, op="delete", path=show / name, actor="web", detail=detail)

    assert {put: aside.origin for put, aside in LibraryJournal(config.app_db_path).set_aside().items()} == {
        str(entry): str(show)
    }


def test_a_deletion_that_stopped_part_way_says_so(config: Config, store: AppStore, clock: _Clock) -> None:
    """A folder half of which is still on the disk read as deleted: its row says the act did not end."""
    films = config.disks[0].path / "films"
    for name, detail in (
        ("Half (2020)", f"{PARTIAL_PREFIX}web: library delete — 1 gone, 2 left: a.mkv, b.nfo"),
        ("Whole (2021)", "web: library delete"),
    ):
        record_destruction(config.app_db_path, op="delete", path=films / name, actor="web:account-1", detail=detail)
    client = f"{PARTIAL_PREFIX}{DOWNLOAD_DETAIL}Pack"
    record_destruction(config.app_db_path, op="delete", path="/downloads/Pack", actor="web", detail=client)
    assert not any(row.unconfirmed for row in _reads(config, store, clock).deletion_journal().rows)

    rows = _reads(config, store, clock).deletion_journal().rows

    assert [(Path(row.path).name, row.removed, row.partial) for row in reversed(rows)] == [
        ("Half (2020)", "library-folder", True),
        ("Whole (2021)", "library-folder", False),
        ("Pack", "download", True),
    ]
    assert [row.partial for row in DeletionJournal.from_page(reads.DeletionJournal(3, rows)).rows] == [
        True,
        False,
        True,
    ]


def test_a_deletion_whose_end_is_not_known_is_told_as_such(config: Config, store: AppStore, clock: _Clock) -> None:
    """One a crash cut, and one the client answered with an error, read as done."""
    films = config.disks[0].path / "films"
    for path, detail in (
        (films / "Cut (2020)", f"{INTENT_PREFIX}web: library delete"),
        (films / "Whole (2021)", f"{INTENT_PREFIX}web: library delete"),
        (films / "Whole (2021)", "web: library delete"),
        (Path("/downloads/Pack"), f"{INTENT_PREFIX}{DOWNLOAD_DETAIL}Pack"),
        (Path("/downloads/Pack"), f"{UNKNOWN_PREFIX}{DOWNLOAD_DETAIL}Pack"),
    ):
        record_destruction(config.app_db_path, op="delete", path=path, actor="web:account-1", detail=detail)

    rows = _reads(config, store, clock).deletion_journal().rows

    assert [(Path(row.path).name, row.removed, row.partial, row.unconfirmed) for row in reversed(rows)] == [
        ("Cut (2020)", "library-folder", False, True),
        ("Whole (2021)", "library-folder", False, False),
        ("Pack", "download", False, True),
    ]
    assert [row.unconfirmed for row in DeletionJournal.from_page(reads.DeletionJournal(3, rows)).rows] == [
        True,
        False,
        True,
    ]


def test_a_junk_file_the_disk_cleaning_removed_is_never_told_as_a_folder(
    config: Config, store: AppStore, clock: _Clock
) -> None:
    """A « .DS_Store » cleaned away read as the loss of a library folder; an emptied folder in it is a leftover."""
    film = config.disks[0].path / "films" / "Dune (2021)"
    (film / "Extras").mkdir(parents=True)
    names = (".DS_Store", "Thumbs.db", "._Dune.mkv")
    for name in names:
        (film / name).write_bytes(b"x")
    _clean_media_dir(
        film,
        CleanResult(dry_run=False),
        dry_run=False,
        clean_actors=True,
        clean_empty=True,
        clean_junk=True,
        clean_release=True,
        db_path=config.indexer.db_path,
        journal=AppDestructionJournal(config.app_db_path),
    )
    # The words this line carried in an older journal, which the reprise carries as they are.
    older = "Nettoyage disque — junk file"  # french-ok: the stored words of an older journal
    record_destruction(config.app_db_path, op="delete", path=film / "desktop.ini", actor="disk-clean", detail=older)

    said = {Path(row.path).name: row.removed for row in _reads(config, store, clock).deletion_journal().rows}

    assert said == {**dict.fromkeys((*names, "desktop.ini"), "library-file"), "Extras": "library-leftover"}


def test_a_staged_folder_put_in_quarantine_is_not_said_deleted(config: Config, store: AppStore, clock: _Clock) -> None:
    """« Abandonner » moves the folder aside, where it still is: its line says so."""
    folder = config.paths.staging_dir / "002-TVSHOWS" / "Drift (2020)"
    record_destruction(
        config.app_db_path, op="delete", path=folder, actor="web", detail=f"{DISCARD_DETAIL}Drift (2020) -> /q/m1"
    )

    (row,) = _reads(config, store, clock).deletion_journal().rows

    assert row.removed == "quarantined"


def test_what_a_correction_moved_is_named_by_its_medium(config: Config, store: AppStore, clock: _Clock) -> None:
    """The lines read « .replaced » and « 6de553287a85-Friends (1994) »: no title, and the place's own name."""
    kept = config.disks[0].path / ".torrentmate-kept" / "6de553287a85-Friends (1994)"
    folder = config.disks[0].path / "series" / "Friends (1994)"
    now = folder.with_name("Winter Harbour (2021)")
    lines = [
        ("move", folder / "tvshow.nfo", f"{KEPT_DETAIL}{kept / 'tvshow.nfo'}"),
        ("move", kept / "poster.jpg", f"{GIVEN_BACK_DETAIL}{folder / 'show.jpg'}"),
        ("delete", kept / ".replaced" / "a.jpg", f"{EXCHANGED_DELETED_DETAIL}Winter Harbour (2021)"),
        ("move", now / "Season 01" / "b.jpg", f"{EXCHANGED_DETAIL}{kept / 'Season 01' / 'b.jpg'}"),
        ("delete", kept, "Delete quarantined medium: Friends (1994)"),
    ]
    for op, path, detail in lines:
        record_destruction(config.app_db_path, op=op, path=path, actor="web:account-1", detail=detail)

    rows = _reads(config, store, clock).deletion_journal().rows

    assert [(row.kept, row.title, row.renamed_to) for row in reversed(rows)] == [
        ("kept-apart", "Friends (1994)", None),
        ("given-back", "Friends (1994)", None),
        ("exchanged", "Winter Harbour (2021)", None),
        ("exchanged", "Winter Harbour (2021)", None),
        ("discarded", "Friends (1994)", None),
    ]


def test_the_lines_of_one_act_on_one_medium_bear_its_key(config: Config, store: AppStore, clock: _Clock) -> None:
    """One correction wrote 150 lines, and its return 300: the screen tells them as one act each."""
    disk = config.disks[0].path
    kept = disk / ".torrentmate-kept" / "6de553287a85-Friends (1994)"
    other = disk / ".torrentmate-kept" / "aaaaaaaaaaaa-Friends (1994)"
    now = disk / "series" / "Winter Harbour (2021)"
    lines = [
        ("move", now / "tvshow.nfo", f"{KEPT_DETAIL}{kept / 'tvshow.nfo'}"),
        ("move", now / "Season 01" / "a.jpg", f"{KEPT_DETAIL}{kept / 'Season 01' / 'a.jpg'}"),
        ("move", now / "poster.jpg", f"{KEPT_DETAIL}{other / 'poster.jpg'}"),
        ("move", kept / "Season 01" / "a.jpg", f"{GIVEN_BACK_DETAIL}{now / 'Season 01' / 'b.jpg'}"),
        ("delete", kept / ".replaced" / "Season 01" / "b.jpg", f"{EXCHANGED_DELETED_DETAIL}{now.name}"),
        ("move", now / "Season 01" / "c.jpg", f"{EXCHANGED_DETAIL}{kept / 'Season 01' / 'c.jpg'}"),
        ("move", now / "Season 01" / "S01E12 - x.mkv", "corrected: S01E12 - x.mkv -> S01E05 - y.mkv"),
        ("move", now / "Season 02" / "S02E01 - x.nfo", "corrected: S02E01 - x.nfo -> S02E02 - y.nfo"),
        ("move", now, f"renamed: {now.name} -> Winter Harbor (2021)"),
        ("delete", now / "Season 02" / "S02E01 - x.mkv", "removed"),
        ("delete", kept, "Delete quarantined medium: Friends (1994)"),
        ("move", Path("/elsewhere/a/b/c.mkv"), "moved: c.mkv -> d.mkv"),
    ]
    for op, path, detail in lines:
        record_destruction(config.app_db_path, op=op, path=path, actor="web:account-1", detail=detail)

    keys = [row.act for row in reversed(_reads(config, store, clock).deletion_journal().rows)]

    apart, back, renamed = keys[0], keys[3], keys[6]
    assert len({apart, back, renamed, None}) == 4
    assert keys == [apart, apart, keys[2], back, back, back, renamed, renamed, None, None, None, None]
    assert keys[2] not in {None, apart}, "another correction of the folder is another act"


def test_what_an_interrupted_filing_left_is_working_matter_even_on_a_disk(
    config: Config, store: AppStore, clock: _Clock
) -> None:
    """The stage of a stopped filing sits on the library's disk: sweeping it loses no folder of the library."""
    stage = config.disks[0].path / ".tmp_dispatch_5_films_Dune (2021)"
    record_destruction(
        config.app_db_path, op="delete", path=stage, actor="crash-recovery", detail="orphan tmp_dispatch swept"
    )

    (row,) = _reads(config, store, clock).deletion_journal().rows

    assert row.removed == "work"


def _file(config: Config, release: int, folder: int, name: str, *, deleted_at: int | None = None) -> None:
    """Insert one ``media_file``.

    Args:
        config: The configuration.
        release: Its release.
        folder: Its ``path`` row.
        name: Its file name.
        deleted_at: When it was tombstoned; ``None`` for a live file.
    """
    _sql(
        config,
        "INSERT INTO media_file (release_id, path_id, filename, size_bytes, mtime_ns, scan_generation,"
        " last_verified_at, deleted_at) VALUES (?, ?, ?, 1, 1, 1, 1, ?)",
        release,
        folder,
        name,
        deleted_at,
    )


def test_a_folder_two_items_hold_names_no_medium(config: Config, store: AppStore, clock: _Clock) -> None:
    """No title rather than one of the two."""
    disk = _sql(config, "INSERT INTO disk (uuid, label, mount_path, is_mounted) VALUES ('u', 'd', '/vol/d', 1)")
    folder = _sql(config, "INSERT INTO path (disk_id, rel_path) VALUES (?, 'films/Shared (2020)')", disk)
    for provider in ("tmdb", "tvdb"):
        item = _item(config, "movie", nfo="valid", provider=provider)
        release = _sql(config, "INSERT INTO media_release (item_id) VALUES (?)", item)
        _file(config, release, folder, f"{provider}.mkv")
    _journal(config, 1000.0, "/vol/d/films/Shared (2020)")

    (row,) = _reads(config, store, clock).deletion_journal().rows

    assert row.title is None


# --- the schedulers -----------------------------------------------------------


def _facts(system: SystemReads) -> dict[str, Any]:
    """The schedulers by job id.

    Args:
        system: The reads.

    Returns:
        Job id → fact.
    """
    return {fact.id: fact for fact in system.schedulers()}


def test_a_job_sixteen_minutes_late_is_late(config: Config, store: AppStore, clock: _Clock) -> None:
    """Follow-detect runs at 03:00: at 03:16 with no pass asked since yesterday's, it is late."""
    _supervisor_up(store, clock)
    yesterday = datetime(2026, 3, 17, 3, 0).timestamp()
    _run_row(config, "detect", yesterday, command="follow-detect")

    late = _facts(_reads(config, store, clock, _SCHEDULER_ON))["follow-detect"]

    assert (late.state, late.enabled, late.cron) == ("late", True, "0 3 * * *")
    assert (late.last_at, late.last_outcome, late.last_run_uid) == (yesterday, "success", "detect")
    assert late.next_at == datetime(2026, 3, 19, 3, 0).timestamp()

    clock.now -= 120
    _supervisor_up(store, clock)
    assert _facts(_reads(config, store, clock, _SCHEDULER_ON))["follow-detect"].state == "on_time"


def test_a_job_watched_that_never_ran_is_late(config: Config, store: AppStore, clock: _Clock) -> None:
    """The scheduler stands at yesterday's boundary and nothing was ever asked: today's passed unanswered."""
    _supervisor_up(store, clock)
    store.schedules.save(ScheduleState("follow-detect", datetime(2026, 3, 17, 3, 0).timestamp()))

    fact = _facts(_reads(config, store, clock, _SCHEDULER_ON))["follow-detect"]

    assert (fact.last_at, fact.state) == (None, "late")


def test_a_job_first_met_after_its_last_pass_is_not_late_for_the_boundaries_before(
    config: Config, store: AppStore, clock: _Clock
) -> None:
    """Row 413 (D8): the scheduler began watching the weekly enrichment on Tuesday, long after its last scan.

    The scheduler owes nothing before the day it first met the job (``Scheduler.tick`` only remembers it), so
    the boundaries of the weeks it was off are no lateness: the job waits for Sunday.
    """
    _supervisor_up(store, clock)
    _sql(
        config,
        "INSERT INTO scan_run (mode, status, started_at, generation) VALUES ('enrich', 'ok', ?, 1)",
        int(datetime(2026, 1, 4, 5, 0).timestamp()),
    )
    store.schedules.save(ScheduleState("index-enrich", datetime(2026, 3, 17, 8, 28).timestamp()))

    fact = _facts(_reads(config, store, clock))["index-enrich"]

    last_scan = int(datetime(2026, 1, 4, 5, 0).timestamp())
    assert (fact.last_at, fact.last_run_uid, fact.state) == (last_scan, None, "on_time")


def test_a_boundary_the_scheduler_skipped_is_no_lateness_for_a_job_never_asked(
    config: Config, store: AppStore, clock: _Clock
) -> None:
    """Row 413 (review, doubt 2): the scheduler writes a boundary it chose to skip as passed, asking nothing.

    Follow-detect last ran five days ago and the scheduler wrote today's 03:00 as handled (« scheduler.missed »,
    never asked): it owes nothing until tomorrow's boundary, so the job reads on time, not late.
    """
    _supervisor_up(store, clock)
    five_days_ago = datetime(2026, 3, 13, 3, 0).timestamp()
    _run_row(config, "detect", five_days_ago, command="follow-detect")
    store.schedules.save(ScheduleState("follow-detect", datetime(2026, 3, 18, 3, 0).timestamp()))

    fact = _facts(_reads(config, store, clock))["follow-detect"]

    assert (fact.last_at, fact.last_run_uid, fact.state) == (five_days_ago, "detect", "on_time")


def test_a_job_switched_back_on_is_not_late_for_the_boundaries_it_was_off(
    config: Config, store: AppStore, clock: _Clock
) -> None:
    """Journeys of 2026-12-25: a job asked days ago, then switched off and back on, read late for good.

    The scheduler moved its boundary to the moment the job came back and owes nothing before it; the read
    looked at that boundary only for a job never asked, so the pass asked five days ago made today's boundary
    read as missed until the next one ran.
    """
    _supervisor_up(store, clock)
    five_days_ago = datetime(2026, 3, 13, 3, 0).timestamp()
    _run_row(config, "detect", five_days_ago, command="follow-detect")
    store.schedules.save(ScheduleState("follow-detect", clock.now - 60, five_days_ago + 1, RunUid("detect")))

    fact = _facts(_reads(config, store, clock, _SCHEDULER_ON))["follow-detect"]

    assert (fact.last_at, fact.state) == (five_days_ago, "on_time")


def test_a_boundary_skipped_or_refused_since_the_last_ask_reads_late(
    config: Config, store: AppStore, clock: _Clock
) -> None:
    """A job asked once whose later boundary the scheduler wrote as passed without asking is late.

    ``scheduler.missed`` and ``scheduler.ask_refused`` both write the cron's own boundary as handled and ask
    nothing: a due pass did not run. Only a boundary MOVED to an instant that is no boundary of the cadence
    (the job switched back on, another cadence) declares the past not owed; read for both, an instance that
    refused the scheduler's asks for days showed every job on time.
    """
    _supervisor_up(store, clock)
    five_days_ago = datetime(2026, 3, 13, 3, 0).timestamp()
    _run_row(config, "detect", five_days_ago, command="follow-detect")
    todays_boundary = datetime(2026, 3, 18, 3, 0).timestamp()
    store.schedules.save(ScheduleState("follow-detect", todays_boundary, five_days_ago + 1, RunUid("detect")))

    fact = _facts(_reads(config, store, clock, _SCHEDULER_ON))["follow-detect"]

    assert (fact.last_at, fact.state) == (five_days_ago, "late")


def test_a_pass_asked_since_the_boundary_is_on_time(config: Config, store: AppStore, clock: _Clock) -> None:
    """Asked and still waiting: not late, whatever the last run says."""
    _supervisor_up(store, clock)
    boundary = datetime(2026, 3, 18, 3, 0).timestamp()
    store.schedules.save(ScheduleState("follow-detect", boundary, boundary + 1, RunUid("asked")))
    _run_row(config, "detect", boundary - 86400, command="follow-detect")

    assert _facts(_reads(config, store, clock))["follow-detect"].state == "on_time"


def test_a_job_that_never_ran_and_was_never_watched_awaits_its_first_pass(
    config: Config, store: AppStore, clock: _Clock
) -> None:
    """Nothing to be late against."""
    _supervisor_up(store, clock)

    fact = _facts(_reads(config, store, clock))["follow-detect"]

    assert (fact.state, fact.last_at, fact.last_outcome, fact.last_run_uid) == ("on_time", None, None, None)


def test_with_no_supervisor_every_job_is_offline(config: Config, store: AppStore, clock: _Clock) -> None:
    """No live lease: nothing fires."""
    facts = _reads(config, store, clock).schedulers()

    assert [fact.id for fact in facts] == [job.value for job in JobId if job is not JobId.SEED_PURGE]
    assert {fact.state for fact in facts} == {"offline"}


@pytest.mark.parametrize("environment", list(Environment))
def test_a_job_the_environment_never_runs_is_not_listed(
    config: Config, store: AppStore, clock: _Clock, environment: Environment
) -> None:
    """The purge of the sandbox's torrents is no job of production, switched off: production has none."""
    assert config.indexer.db_path is not None
    system = SystemReads(config, store, library_db=Path(config.indexer.db_path), environment=environment, clock=clock)

    listed = "seed-purge" in {fact.id for fact in system.schedulers()}

    assert listed is (environment is not Environment.PROD)


def test_a_job_turned_off_has_no_next_pass_and_is_never_late(config: Config, store: AppStore, clock: _Clock) -> None:
    """The configuration's switch."""
    _supervisor_up(store, clock)
    _run_row(config, "detect", clock.now - 7 * 86400, command="follow-detect")
    schedules = SchedulesConfig(jobs={JobId.FOLLOW_DETECT: JobScheduleConfig(enabled=False)})

    fact = _facts(_reads(config, store, clock, schedules))["follow-detect"]

    assert (fact.enabled, fact.next_at, fact.state) == (False, None, "on_time")


def test_a_job_says_its_command_and_which_switch_turned_it_off(config: Config, store: AppStore, clock: _Clock) -> None:
    """The run's command is the job's one name; a job off says whether it is the scheduler's switch or its own."""
    _supervisor_up(store, clock)
    one_off = SchedulesConfig(enabled=True, jobs={JobId.FOLLOW_DETECT: JobScheduleConfig(enabled=False)})
    all_off = SchedulesConfig(enabled=False)

    job_off = _facts(_reads(config, store, clock, one_off))
    scheduler_off = _facts(_reads(config, store, clock, all_off))

    assert (job_off["follow-detect"].off_by, job_off["grab"].off_by) == ("job", None)
    assert {fact.off_by for fact in scheduler_off.values() if not fact.enabled} == {"scheduler"}
    assert {job: fact.command for job, fact in job_off.items()} == {
        "index-full": "library-index",
        "index-enrich": "library-index",
        "backfill-ids": "library-backfill-ids",
        "suggestions-refresh": "acquisition-suggestions-refresh",
        "follow-detect": "follow-detect",
        "search": "search",
        "grab": "grab",
        "health-check": "health-check",
        "seed-sweep": "seed-sweep",
        "library-catalogue-refresh": "library-catalogue-refresh",
        "cross-seed-sweep": "cross-seed-sweep",
        "owed-retry": "owed-retry",
        "plex-watchlist-refresh": "plex-watchlist-refresh",
    }


@pytest.mark.parametrize("environment", list(Environment))
def test_with_the_scheduler_off_no_job_has_a_next_pass(
    config: Config, store: AppStore, clock: _Clock, environment: Environment
) -> None:
    """``schedules.enabled`` false: the supervisor fires nothing, and nothing else fires a job."""
    every = {job: JobScheduleConfig(enabled=True) for job in JobId}
    assert config.indexer.db_path is not None

    for scheduler_on, fired in ((False, set()), (True, {job.value for job in JobId})):
        system = SystemReads(
            config.model_copy(update={"schedules": SchedulesConfig(enabled=scheduler_on, jobs=every)}),
            store,
            library_db=Path(config.indexer.db_path),
            environment=environment,
            clock=clock,
        )
        facts = system.schedulers()

        assert {fact.id for fact in facts if fact.enabled} == fired
        assert {fact.id for fact in facts if fact.next_at is not None} == fired


def test_a_dry_run_is_no_pass_of_its_job(config: Config, store: AppStore, clock: _Clock) -> None:
    """A maintenance action tried out under the job's command is not the job's last pass."""
    _run_row(config, "dry", clock.now - 60, command="library-backfill-ids", dry_run=True)

    assert _facts(_reads(config, store, clock))["backfill-ids"].last_at is None


def test_the_two_index_jobs_are_told_apart(config: Config, store: AppStore, clock: _Clock) -> None:
    """They record the same command: the asked request names its row, else the scan of its mode."""
    _run_row(config, "asked-full", clock.now - 500, outcome="error", command="library-index")
    _run_row(config, "other", clock.now - 100, command="library-index")
    store.schedules.save(ScheduleState("index-full", clock.now - 500, clock.now - 500, RunUid("asked-full")))
    _sql(
        config,
        "INSERT INTO scan_run (mode, status, started_at, generation) VALUES ('enrich', 'ok', ?, 1)",
        int(clock.now) - 900,
    )

    facts = _facts(_reads(config, store, clock))

    full, enrich = facts["index-full"], facts["index-enrich"]
    assert (full.last_run_uid, full.last_outcome, full.last_at) == ("asked-full", "error", clock.now - 500)
    assert (enrich.last_run_uid, enrich.last_outcome, enrich.last_at) == (None, "success", int(clock.now) - 900)


def test_a_pass_on_one_follow_is_no_pass_of_the_scheduled_job(config: Config, store: AppStore, clock: _Clock) -> None:
    """Someone's « search » of one follow neither stands for the scheduled search nor hides that it is late."""
    _supervisor_up(store, clock)
    yesterday = datetime(2026, 3, 17, 15, 10).timestamp()
    _run_row(config, "scheduled", yesterday, command="search")
    _run_row(config, "one-follow", clock.now - 60, outcome="error", command="search", options_json='{"followed_id": 7}')
    clock.now = datetime(2026, 3, 18, 16, 0).timestamp()
    _supervisor_up(store, clock)

    fact = _facts(_reads(config, store, clock, _SCHEDULER_ON))["search"]

    assert (fact.last_run_uid, fact.last_at, fact.last_outcome) == ("scheduled", yesterday, "success")
    assert fact.state == "late"


def test_an_index_scan_after_the_asked_run_ended_is_the_last_pass(
    config: Config, store: AppStore, clock: _Clock
) -> None:
    """Once the scheduler stops asking, the passes run otherwise are read: the job is not late for good."""
    _supervisor_up(store, clock)
    asked = datetime(2026, 2, 23, 1, 0).timestamp()
    _run_row(config, "asked-full", asked, command="library-index", ended_at=asked + 600)
    store.schedules.save(ScheduleState("index-full", asked, asked, RunUid("asked-full")))
    scanned = int(datetime(2026, 3, 16, 1, 0).timestamp())
    _sql(config, "INSERT INTO scan_run (mode, status, started_at, generation) VALUES ('full', 'ok', ?, 1)", scanned)

    fact = _facts(_reads(config, store, clock))["index-full"]

    assert (fact.last_at, fact.last_outcome, fact.last_run_uid, fact.state) == (scanned, "success", None, "on_time")


def test_the_asked_runs_own_scan_leaves_the_run_standing(config: Config, store: AppStore, clock: _Clock) -> None:
    """The scan that started while the asked run ran is that run's: its uid and its outcome stand."""
    asked = clock.now - 900
    _run_row(config, "asked-full", asked, outcome="error", command="library-index", ended_at=asked + 600)
    store.schedules.save(ScheduleState("index-full", asked, asked, RunUid("asked-full")))
    _sql(
        config,
        "INSERT INTO scan_run (mode, status, started_at, generation) VALUES ('full', 'ok', ?, 1)",
        int(asked) + 5,
    )

    fact = _facts(_reads(config, store, clock))["index-full"]

    assert (fact.last_run_uid, fact.last_outcome, fact.last_at) == ("asked-full", "error", asked)


# --- the services and the dependencies ---------------------------------------


def _seen(
    store: AppStore,
    kind: ComponentKind,
    component: str,
    state: ComponentState | None,
    *,
    since: float | None,
    checked_at: float,
) -> None:
    """Store what the watch last saw of a component.

    Args:
        store: ``app.db``.
        kind: A service or a dependency.
        component: Its id.
        state: What it was judged to be.
        since: Since when.
        checked_at: When it was looked at.
    """
    store.components.save(Component(kind, component, state, since, checked_at))


def _shown(facts: tuple[Any, ...]) -> list[tuple[str, str, float | None, float | None]]:
    """The facts as tuples.

    Args:
        facts: Services or dependencies.

    Returns:
        ``(id, state, since, checked_at)`` of each, in order.
    """
    return [(fact.id, fact.state, fact.since, fact.checked_at) for fact in facts]


def test_the_sites_services_are_what_the_watch_saw(config: Config, store: AppStore, clock: _Clock) -> None:
    """With the engine up, each service of the site is served as stored; one never looked at is unknown."""
    _supervisor_up(store, clock)
    _seen(store, ComponentKind.SERVICE, "web", ComponentState.REACHABLE, since=10.0, checked_at=20.0)
    _seen(store, ComponentKind.SERVICE, "supervisor", ComponentState.REACHABLE, since=11.0, checked_at=21.0)

    assert _shown(_reads(config, store, clock).services()) == [
        ("web", "reachable", 10.0, 20.0),
        ("supervisor", "reachable", 11.0, 21.0),
        ("autodeploy", "unknown", None, None),
    ]


def test_dev_lists_no_automatic_deployment(config: Config, store: AppStore, clock: _Clock) -> None:
    """No poller deploys dev: its site has a website and an engine."""
    assert config.indexer.db_path is not None
    system = SystemReads(
        config, store, library_db=Path(config.indexer.db_path), environment=Environment.DEV, clock=clock
    )

    assert [fact.id for fact in system.services()] == ["web", "supervisor"]


def test_with_no_supervisor_what_it_watched_is_unknown(config: Config, store: AppStore, clock: _Clock) -> None:
    """Not known is not reachable (DESIGN § 2.5): what the web watches — the engine and itself — stands (P25 D-4)."""
    _seen(store, ComponentKind.SERVICE, "web", ComponentState.REACHABLE, since=10.0, checked_at=20.0)
    _seen(store, ComponentKind.SERVICE, "supervisor", ComponentState.OFFLINE, since=30.0, checked_at=40.0)
    _seen(store, ComponentKind.SERVICE, "autodeploy", ComponentState.OFFLINE, since=12.0, checked_at=22.0)
    _seen(store, ComponentKind.DEPENDENCY, "plex", ComponentState.REACHABLE, since=13.0, checked_at=23.0)
    system = _reads(config, store, clock)

    assert _shown(system.services()) == [
        ("web", "reachable", 10.0, 20.0),
        ("supervisor", "offline", 30.0, 40.0),
        ("autodeploy", "unknown", None, 22.0),
    ]
    assert _shown(system.dependencies())[2] == ("plex", "unknown", None, 23.0)


def test_the_five_dependencies_are_served_whatever_was_looked_at(
    config: Config, store: AppStore, clock: _Clock
) -> None:
    """One never looked at, or that a look could not judge, is unknown; they are the probes' five."""
    _supervisor_up(store, clock)
    _seen(store, ComponentKind.DEPENDENCY, "redis", None, since=None, checked_at=5.0)
    _seen(store, ComponentKind.DEPENDENCY, "tvdb", ComponentState.OFFLINE, since=6.0, checked_at=7.0)

    facts = _reads(config, store, clock).dependencies()

    assert _shown(facts) == [
        ("redis", "unknown", None, 5.0),
        ("qbittorrent", "unknown", None, None),
        ("plex", "unknown", None, None),
        ("tmdb", "unknown", None, None),
        ("tvdb", "offline", 6.0, 7.0),
    ]
    assert tuple(fact.id for fact in facts) == tuple(dependency_probes(config, registry=None, plex=None))


def test_the_schedules_are_read_at_each_call(config: Config, store: AppStore, clock: _Clock) -> None:
    """A cadence saved after the process booted shows without a restart."""
    saved = [SchedulesConfig()]
    assert config.indexer.db_path is not None
    system = SystemReads(
        config,
        store,
        library_db=Path(config.indexer.db_path),
        environment=Environment.PROD,
        clock=clock,
        schedules=lambda: saved[0],
    )
    assert _facts(system)["follow-detect"].cron == "0 3 * * *"

    saved[0] = SchedulesConfig(jobs={JobId.FOLLOW_DETECT: JobScheduleConfig(cron="5 4 * * *")})

    assert _facts(system)["follow-detect"].cron == "5 4 * * *"


def test_a_journal_actor_no_writer_of_the_application_names_is_a_command_line_one(
    config: Config, store: AppStore, clock: _Clock
) -> None:
    """A row written by hand on the machine (the real journal holds some) is served with a code the contract names."""
    _journal(config, 10.0, "/a/hand", actor="operator-duplicates")
    _journal(config, 9.0, "/a/web", actor="web:account-1")

    rows = _reads(config, store, clock).deletion_journal().rows

    assert [row.actor for row in rows] == ["cli", "web"]


def test_the_journal_names_the_engine_s_own_actors_never_the_command_line(
    config: Config, store: AppStore, clock: _Clock
) -> None:
    """A removal by the scrape step or the reswitch was served ``cli`` (rows 1009, 838): each writer keeps its code."""
    actors = ["scrape", "reswitch", "clean", "cleanup", "sort", "crash-recovery", "web:account-1", "typed-by-hand"]
    for index, actor in enumerate(actors):
        _journal(config, 1000.0 + index, f"/medias/{index}", actor=actor)

    rows = _reads(config, store, clock).deletion_journal().rows

    assert [row.actor for row in reversed(rows)] == [
        "scrape",
        "reswitch",
        "clean",
        "cleanup",
        "sort",
        "crash-recovery",
        "web",
        "cli",
    ]


def _account(store: AppStore, name: str) -> AccountId:
    """Write one account.

    Args:
        store: The environment's store.
        name: Its name.

    Returns:
        Its key.
    """
    account = AccountId("account-invented")
    store.accounts.insert_account(
        Account(
            id=account,
            name=name,
            email="invented@example.org",
            avatar="",
            role_id=SYSTEM_ROLE_ID,
            password_hash=None,
            created_at=1.0,
            updated_at=1.0,
            language=Language.EN,
        )
    )
    return account


@pytest.mark.parametrize("stored", ["cli:account-system", "disk-clean", "maintenance"])
def test_a_deletion_launched_from_the_page_names_who_launched_it(
    config: Config, store: AppStore, clock: _Clock, stored: str
) -> None:
    """The maintenance command ran by the worker signed « cli »: the page said « en ligne de commande ».

    Who asked is on the request the line's run names, whatever the command signs with.
    """
    asker = _account(store, "Invented Person")
    request = RunRequest.ask(
        RunKind.MAINTENANCE, RunTrigger.WEB, MaintenanceJob("library-clean", False), asker, clock.now
    )
    store.runs.insert(request)
    _journal(config, 10.0, "/a/gone", actor=stored, run_uid=request.uid)
    _journal(config, 9.0, "/a/hand", actor="cli:account-system")

    asked, typed = _reads(config, store, clock).deletion_journal().rows

    assert (asked.actor, asked.asked_by) == ("web" if stored.startswith("cli") else stored, "Invented Person")
    assert (typed.actor, typed.asked_by) == ("cli", None)


def test_a_deletion_made_on_a_screen_names_the_account_its_line_bears(
    config: Config, store: AppStore, clock: _Clock
) -> None:
    """« web:<account> » names the person, with or without a run."""
    asker = _account(store, "Invented Person")
    _journal(config, 10.0, "/a/web", actor=f"web:{asker}")

    [row] = _reads(config, store, clock).deletion_journal().rows

    assert (row.actor, row.asked_by) == ("web", "Invented Person")


def test_the_latest_failure_carries_its_own_code(config: Config, store: AppStore, clock: _Clock) -> None:
    """A run that recorded why it failed says that code, a step failed or not.

    Preprod reading of 2026-12-26: 33 refusals of the providers' configuration and 25 health checks ending on an
    anomaly all read « une étape a planté », the constant every failed step was given.
    """
    _run_row(config, "health", clock.now - 120, outcome="error", command="health-check")
    _sql(config, "UPDATE pipeline_run SET error_code = ? WHERE run_uid = ?", "health_anomalies", "health", app=True)

    assert _reads(config, store, clock).errors().latest.code == "health_anomalies"  # type: ignore[union-attr]

    _run_row(
        config,
        "refused",
        clock.now - 60,
        outcome="error",
        command="follow-detect",
        steps=[{"name": "follow-detect", "status": "error"}],
    )
    _sql(config, "UPDATE pipeline_run SET error_code = ? WHERE run_uid = ?", "config_invalid", "refused", app=True)

    latest = _reads(config, store, clock).errors().latest
    assert latest is not None
    assert (latest.run_uid, latest.step, latest.code) == ("refused", "follow-detect", "config_invalid")
