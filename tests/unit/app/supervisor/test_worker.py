"""Unit tests for the worker: one request, by the uid in its environment, under its admission.

The bodies are stubs: no pipeline phase and no rescrape runs. The worker takes no lock of its own: a
pipeline-lane worker that finds an item lock live exits 3 and writes no ``pipeline_run`` row; the
heartbeat beats while the body runs.
"""

from __future__ import annotations

import os
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from unittest.mock import patch

import pytest

from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor import worker
from personalscraper.app.supervisor.ids import RunUid
from personalscraper.app.supervisor.launcher import RUN_UID_ENV, SETTINGS_EXIT
from personalscraper.app.supervisor.model import RunKind, RunOptions, RunRequest, RunTrigger, ScheduledJob
from personalscraper.conf.models.api_config import TorrentClientEntry, TorrentConfig
from personalscraper.conf.models.config import Config
from personalscraper.core.identity import ItemId
from personalscraper.lock import (
    acquire_scrape_resolve_lock,
    acquire_tunnel_lock,
    library_folder_lock,
    release_scrape_resolve_lock,
    release_tunnel_lock,
    scrape_locks_dir_for,
    tunnel_locks_dir_for,
)
from personalscraper.reports.reasons import StepReason, StepReasonCode


@pytest.fixture
def store(tmp_path: Path) -> Iterator[AppStore]:
    """A fresh ``app.db`` on ``tmp_path``.

    Args:
        tmp_path: The test's temporary directory.

    Yields:
        The store.
    """
    app_store = AppStore(tmp_path / "app.db")
    try:
        yield app_store
    finally:
        app_store.close()


@pytest.fixture
def library(test_config: Config) -> Path:
    """Migrate the synthetic config's ``app.db``, where ``pipeline_run`` lives.

    Args:
        test_config: The synthetic configuration.

    Returns:
        The history store's path.
    """
    from personalscraper.core.app_store import ensure_app_schema

    db_path = test_config.app_db_path
    db_path.parent.mkdir(parents=True, exist_ok=True)
    ensure_app_schema(db_path)
    return db_path


def _running(store: AppStore, kind: RunKind = RunKind.PIPELINE, options: RunOptions | None = None) -> RunRequest:
    """Store a request and admit it, as the supervisor would.

    Args:
        store: The store.
        kind: The request's kind.
        options: Its options.

    Returns:
        The running request.
    """
    request = RunRequest.ask(kind, RunTrigger.WEB, options or RunOptions(), AccountId("account-a"), 100.0)
    store.runs.insert(request)
    request.admit(os.getpid(), 100.0)
    store.runs.save(request)
    return request


def _pipeline_rows(db_path: Path) -> list[tuple[object, ...]]:
    """The ``pipeline_run`` rows of ``app.db``.

    Args:
        db_path: ``app.db``.

    Returns:
        The rows' ``run_uid, kind, command, outcome``.
    """
    conn = sqlite3.connect(str(db_path))
    try:
        return conn.execute("SELECT run_uid, kind, command, outcome FROM pipeline_run").fetchall()
    finally:
        conn.close()


@contextmanager
def _holding(data_dir: Path, held: str) -> Iterator[None]:
    """Hold one item lock, as a resolve, a tunnel or a deletion does.

    Args:
        data_dir: The configured data directory.
        held: ``scrape``, ``tunnel`` or ``library``.

    Yields:
        ``None`` while the item is held.
    """
    if held == "library":
        with library_folder_lock(Path("/Volumes/Disk1/medias/films/Film (2020)"), data_dir, timeout=0):
            yield
        return
    if held == "scrape":
        item = acquire_scrape_resolve_lock(Path("staging/item"), lambda: False, scrape_locks_dir_for(data_dir))
        release = release_scrape_resolve_lock
    else:
        item = acquire_tunnel_lock(Path("staging/item"), lambda: False, tunnel_locks_dir_for(data_dir))
        release = release_tunnel_lock
    assert item is not None
    try:
        yield
    finally:
        release(item)


class TestAdmission:
    """The worker takes no lock of its own: its admission is the exclusion, and it checks the items once started."""

    def test_the_bodys_exit_code_is_the_workers(self, store: AppStore, test_config: Config) -> None:
        """A run's body runs under its admission alone; its exit code is the worker's."""
        request = _running(store)

        def body(*_: object) -> int:
            return 2

        code = worker.run_request(
            request.uid,
            config=test_config,
            settings=None,  # type: ignore[arg-type]
            store=store,
            bodies=worker.Bodies(pipeline=body, rescrape=lambda *_: 0),
        )

        assert code == 2

    def test_a_rescrape_runs_under_its_admission_alone(self, store: AppStore, test_config: Config) -> None:
        """A rescrape request runs its body under its admission alone."""
        request = _running(store, RunKind.RESCRAPE, RunOptions(item_id=ItemId(42)))
        ran: list[bool] = []

        def rescrape(*_: object) -> int:
            ran.append(True)
            return 0

        code = worker.run_request(
            request.uid,
            config=test_config,
            settings=None,  # type: ignore[arg-type]
            store=store,
            bodies=worker.Bodies(pipeline=lambda *_: 1, rescrape=rescrape),
        )

        assert code == 0
        assert ran == [True]

    @pytest.mark.parametrize("held", ["scrape", "tunnel", "library"])
    def test_an_item_lock_live_at_the_start_makes_the_worker_exit_3(
        self, store: AppStore, test_config: Config, library: Path, held: str
    ) -> None:
        """A resolve, a tunnel or a deletion holds an item: nothing runs, no row is written."""
        request = _running(store)
        data_dir = test_config.paths.data_dir
        data_dir.mkdir(parents=True, exist_ok=True)
        ran: list[RunUid] = []

        with _holding(data_dir, held):
            code = worker.run_request(
                request.uid,
                config=test_config,
                settings=None,  # type: ignore[arg-type] — the stub body never reads it
                store=store,
                bodies=worker.Bodies(pipeline=lambda *_: ran.append(request.uid) or 0, rescrape=lambda *_: 0),
            )

        assert code == worker.HELD_EXIT
        assert code == 3
        assert ran == []
        assert _pipeline_rows(library) == []

    def test_a_stale_item_lock_holds_nothing(self, store: AppStore, test_config: Config) -> None:
        """An item lock naming a dead process is free: the worker runs."""
        request = _running(store)
        data_dir = test_config.paths.data_dir
        scrape = data_dir / "locks" / "scrape"
        scrape.mkdir(parents=True, exist_ok=True)
        (scrape / "gone.lock").write_text("999999999")

        code = worker.run_request(
            request.uid,
            config=test_config,
            settings=None,  # type: ignore[arg-type]
            store=store,
            bodies=worker.Bodies(pipeline=lambda *_: 0, rescrape=lambda *_: 0),
        )

        assert code == 0

    def test_a_job_does_not_check_the_item_locks(self, store: AppStore, test_config: Config) -> None:
        """Only the pipeline lane writes the staging: a job runs beside a held item."""
        request = RunRequest.ask(RunKind.JOB, RunTrigger.SCHEDULE, ScheduledJob("seed-sweep"), AccountId("a"), 100.0)
        store.runs.insert(request)
        request.admit(os.getpid(), 100.0)
        store.runs.save(request)
        data_dir = test_config.paths.data_dir
        data_dir.mkdir(parents=True, exist_ok=True)

        with _holding(data_dir, "scrape"):
            code = worker.run_request(
                request.uid,
                config=test_config,
                settings=None,  # type: ignore[arg-type]
                store=store,
                bodies=worker.Bodies(job=lambda *_: 0),
            )

        assert code == 0

    def test_a_body_that_raises_exits_1(self, store: AppStore, test_config: Config) -> None:
        """An exception out of the body is an error (exit 1), and no file is left."""
        request = _running(store)

        def body(*_: object) -> int:
            raise RuntimeError("boom")

        code = worker.run_request(
            request.uid,
            config=test_config,
            settings=None,  # type: ignore[arg-type]
            store=store,
            bodies=worker.Bodies(pipeline=body, rescrape=lambda *_: 0),
        )

        assert code == 1

    def test_a_rescrape_runs_the_rescrape_body_with_its_item(self, store: AppStore, test_config: Config) -> None:
        """A rescrape request runs the rescrape body, handed the request (its item)."""
        request = _running(store, RunKind.RESCRAPE, RunOptions(item_id=ItemId(42)))
        items: list[object] = []

        def rescrape(_config: object, _settings: object, asked: RunRequest) -> int:
            items.append(asked.options.item_id)
            return 0

        code = worker.run_request(
            request.uid,
            config=test_config,
            settings=None,  # type: ignore[arg-type]
            store=store,
            bodies=worker.Bodies(pipeline=lambda *_: 1, rescrape=rescrape),
        )

        assert code == 0
        assert items == [42]

    def test_an_unknown_uid_exits_1_without_the_lock(self, store: AppStore, test_config: Config) -> None:
        """A uid with no request runs nothing and never takes the lock."""
        code = worker.run_request(
            RunUid("f" * 32),
            config=test_config,
            settings=None,  # type: ignore[arg-type]
            store=store,
            bodies=worker.Bodies(pipeline=lambda *_: 0, rescrape=lambda *_: 0),
        )

        assert code == 1

    def test_a_request_that_is_not_running_is_refused(self, store: AppStore, test_config: Config) -> None:
        """A worker started for a request the supervisor did not admit runs nothing and never takes the lock."""
        request = RunRequest.ask(RunKind.PIPELINE, RunTrigger.WEB, RunOptions(), AccountId("account-a"), 100.0)
        store.runs.insert(request)
        ran: list[RunUid] = []

        code = worker.run_request(
            request.uid,
            config=test_config,
            settings=None,  # type: ignore[arg-type]
            store=store,
            bodies=worker.Bodies(pipeline=lambda *_: ran.append(request.uid) or 0, rescrape=lambda *_: 0),
        )

        assert code == 1
        assert ran == []


class TestHeartbeat:
    """The worker shows a sign of life while its body runs; the body knows nothing of it."""

    def test_the_heartbeat_is_written_while_the_body_runs(self, store: AppStore, test_config: Config) -> None:
        """With a short interval, the body sees its request's heartbeat move forward."""
        request = _running(store)
        beaten = threading.Event()
        ticks = iter(float(n) for n in range(1000, 2000))

        def body(*_: object) -> int:
            beaten.wait(timeout=5)
            return 0

        def clock() -> float:
            value = next(ticks)
            beaten.set()
            return value

        worker.run_request(
            request.uid,
            config=test_config,
            settings=None,  # type: ignore[arg-type]
            store=store,
            bodies=worker.Bodies(pipeline=body, rescrape=lambda *_: 0),
            heartbeat_interval_s=0.01,
            clock=clock,
        )

        stored = store.runs.get(request.uid)
        assert stored is not None and stored.heartbeat_at is not None
        assert stored.heartbeat_at >= 1000.0


class TestMain:
    """The entry point: the uid comes from the environment, nowhere else."""

    def test_the_uid_is_read_from_the_environment(
        self, store: AppStore, test_config: Config, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """``main`` runs the request named by ``PERSONALSCRAPER_RUN_UID`` and returns its body's code."""
        request = _running(store)
        monkeypatch.setenv(RUN_UID_ENV, request.uid)
        seen: list[RunUid] = []

        def run_request(uid: RunUid, **_: object) -> int:
            seen.append(uid)
            return 0

        with (
            patch("personalscraper.app.supervisor.worker.load_config", return_value=test_config),
            patch("personalscraper.app.supervisor.worker.get_settings"),
            patch("personalscraper.app.supervisor.worker.configure_logging"),
            patch("personalscraper.app.supervisor.worker.build_app_store", return_value=store),
            patch("personalscraper.app.supervisor.worker.run_request", side_effect=run_request),
        ):
            code = worker.main()

        assert code == 0
        assert seen == [request.uid]

    def test_a_system_sigterm_dies_of_the_signal_once_the_store_is_closed(
        self, store: AppStore, test_config: Config, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A body unwound by a SIGTERM no kill asked: ``main`` closes the store, then dies of the signal (``-15``)."""
        request = _running(store)
        monkeypatch.setenv(RUN_UID_ENV, request.uid)
        order: list[str] = []
        closing = store.close

        def close() -> None:
            order.append("closed")
            closing()

        def run_request(uid: RunUid, **_: object) -> int:
            raise worker.WorkerTerminated

        monkeypatch.setattr(store, "close", close)
        monkeypatch.setattr(worker, "_die_of_sigterm", lambda: order.append("died"))
        with (
            patch("personalscraper.app.supervisor.worker.hold_sigterm"),
            patch("personalscraper.app.supervisor.worker.load_config", return_value=test_config),
            patch("personalscraper.app.supervisor.worker.get_settings"),
            patch("personalscraper.app.supervisor.worker.configure_logging"),
            patch("personalscraper.app.supervisor.worker.build_app_store", return_value=store),
            patch("personalscraper.app.supervisor.worker.run_request", side_effect=run_request),
        ):
            worker.main()

        assert order == ["closed", "died"]

    def test_an_unscoped_prod_runs_nothing(
        self, store: AppStore, test_config: Config, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The files are read again at each start: a prod that lost its ``production_scope`` is refused."""
        monkeypatch.setenv(RUN_UID_ENV, _running(store).uid)
        monkeypatch.setenv("PERSONALSCRAPER_ENV", "prod")
        torrent = TorrentConfig(active="qbittorrent", clients={"qbittorrent": TorrentClientEntry()})
        config = test_config.model_copy(update={"torrent": torrent})
        with (
            patch("personalscraper.app.supervisor.worker.load_config", return_value=config),
            patch("personalscraper.app.supervisor.worker.get_settings"),
            patch("personalscraper.app.supervisor.worker.configure_logging"),
            patch("personalscraper.app.supervisor.worker.build_app_store", return_value=store),
            patch("personalscraper.app.supervisor.worker.run_request", return_value=0) as run_request,
        ):
            assert worker.main() == SETTINGS_EXIT

        run_request.assert_not_called()

    def test_settings_that_cannot_be_read_are_said_by_the_exit_code(
        self, store: AppStore, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A file cut while it was edited: the supervisor kept the settings it had read, its worker reads them again."""
        monkeypatch.setenv(RUN_UID_ENV, _running(store).uid)
        with (
            patch("personalscraper.app.supervisor.worker.load_config", side_effect=ValueError("unexpected end")),
            patch("personalscraper.app.supervisor.worker.configure_logging"),
            patch("personalscraper.app.supervisor.worker.run_request", return_value=0) as run_request,
        ):
            assert worker.main() == SETTINGS_EXIT

        run_request.assert_not_called()

    def test_no_uid_in_the_environment_exits_1(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A worker started without its uid runs nothing."""
        monkeypatch.delenv(RUN_UID_ENV, raising=False)
        with patch("personalscraper.app.supervisor.worker.load_config") as load:
            assert worker.main() == 1
        load.assert_not_called()


class TestRescrapeRow:
    """A rescrape's ``pipeline_run`` row is the worker's own, under the request's uid."""

    def test_the_row_is_recorded_under_the_request_uid_and_finalized(self, test_config: Config, library: Path) -> None:
        """The row factory inserts a maintenance row under the uid and closes it ``success``."""
        uid = RunUid("b" * 32)
        factory = worker.request_run_row(uid)
        with factory(test_config, "library-rescrape-item") as recorder:
            assert recorder is not None
            why = StepReason(StepReasonCode.SCRAPE_ARTWORK_FAILED, {"name": "Harbour", "errorClass": "Timeout"})
            recorder.record_counts({"rescraped": 1}, reasons=[why])

        assert _pipeline_rows(library) == [(uid, "maintenance", "library-rescrape-item", "success")]
        with closing(sqlite3.connect(test_config.app_db_path)) as conn:
            [(steps,)] = conn.execute("SELECT steps_json FROM pipeline_run WHERE run_uid = ?", (uid,)).fetchall()
        assert why.code in steps and "Timeout" in steps, "why a part of it failed is on the row, for the interface"

    def test_a_failure_inside_finalizes_the_row_error(self, test_config: Config, library: Path) -> None:
        """An exception leaving the row's block records it ``error`` and goes on."""
        uid = RunUid("c" * 32)
        factory = worker.request_run_row(uid)
        with pytest.raises(RuntimeError), factory(test_config, "library-rescrape-item"):
            raise RuntimeError("1")

        assert _pipeline_rows(library) == [(uid, "maintenance", "library-rescrape-item", "error")]
