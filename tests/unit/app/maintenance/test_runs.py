"""``MaintenanceRuns`` (K8 P12): the catalogue's availability, the guards of an ask, and the worker's.

The guards are applied in their order (DESIGN § 2.4): the right, a strict duplicate, the dry run
first, the deletion journal. A destructive real run's dry run is checked again by the worker against
the moment of the ask. Row 40's two commands run for real through the worker.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import sys
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from personalscraper.acquire.store import build_acquire_store
from personalscraper.app.accounts.actor import Actor, RoleKind
from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId, RoleId
from personalscraper.app.accounts.rights import WRITE_RIGHTS, Right
from personalscraper.app.errors import AppRefusal, RefusalCode
from personalscraper.app.maintenance import execution
from personalscraper.app.maintenance import runs as maintenance_runs
from personalscraper.app.maintenance.actions import CATALOGUE, DRY_RUN_VALID_S
from personalscraper.app.maintenance.runs import MaintenanceRuns
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor import worker
from personalscraper.app.supervisor.model import MaintenanceJob, RequestState, RunKind, RunRequest, RunTrigger
from personalscraper.app.supervisor.service import RunService
from personalscraper.conf.loader import load_config
from personalscraper.conf.models.config import Config
from personalscraper.core.app_store import ensure_app_schema

_EXAMPLE_CONFIG = Path(__file__).resolve().parents[4] / "config.example"

_NO_CEILING = InstanceCeiling(forbidden=frozenset(), read_only=False)
#: A ceiling forbidding ``library.delete`` alone.
_NO_DELETE = InstanceCeiling(forbidden=frozenset({Right.LIBRARY_DELETE}), read_only=False)
#: The read-only clone's ceiling.
_READ_ONLY = InstanceCeiling(forbidden=WRITE_RIGHTS, read_only=True)


def _actor(*rights: Right, ceiling: InstanceCeiling = _NO_CEILING) -> Actor:
    """An ordinary account holding *rights*.

    Args:
        *rights: Its role's rights.
        ceiling: The instance's ceiling.

    Returns:
        The actor.
    """
    return Actor(
        account_id=AccountId("account-a"),
        name="a",
        role_id=RoleId("role-a"),
        role_kind=RoleKind.ORDINARY,
        role_rights=frozenset(rights),
        ceiling=ceiling,
    )


_PILOT = _actor(Right.PIPELINE_CONTROL, Right.LIBRARY_DELETE, Right.SYSTEM_VIEW)


@dataclass
class _Clock:
    """A clock the test moves."""

    now: float = 1_000_000.0

    def __call__(self) -> float:
        """The current instant.

        Returns:
            The epoch.
        """
        return self.now


@dataclass
class _Maintenance:
    """The service over throwaway stores."""

    config: Config
    store: AppStore
    clock: _Clock
    runs: MaintenanceRuns

    def dry_run_ended(
        self,
        action: str,
        *,
        ago: float,
        outcome: str = "success",
        dry_run: bool = True,
        options: str = "{}",
    ) -> None:
        """Write the ``pipeline_run`` row of a run of *action* that ended *ago* seconds before now.

        Args:
            action: The action.
            ago: How long before now it ended.
            outcome: How it ended.
            dry_run: Its mode.
            options: The options it ran with.
        """
        _history(self.config, action, ended_at=self.clock.now - ago, outcome=outcome, dry_run=dry_run, options=options)

    def refusal(self, actor: Actor, action: str, *, dry_run: bool) -> RefusalCode | None:
        """Ask *action*, which must be refused, and say by which code.

        Args:
            actor: Who asks.
            action: The action.
            dry_run: The mode.

        Returns:
            The refusal's code.
        """
        queued = len(self.store.runs.queued())
        with pytest.raises(AppRefusal) as refused:
            self.runs.run(actor, action, dry_run=dry_run)
        assert len(self.store.runs.queued()) == queued, "a refused ask queued a request"
        return refused.value.code

    def unavailable(self, actor: Actor) -> dict[str, RefusalCode]:
        """The listed actions that cannot run, each with its code.

        Args:
            actor: Who reads.

        Returns:
            Code per action id.
        """
        return {
            listed.action.id: listed.unavailable for listed in self.runs.list(actor) if listed.unavailable is not None
        }


def _history(
    config: Config,
    command: str,
    *,
    ended_at: float,
    outcome: str = "success",
    dry_run: bool = True,
    options: str = "{}",
) -> None:
    """Write one finished maintenance row.

    Args:
        config: The configuration, its history store migrated.
        command: The action's id.
        ended_at: When it ended.
        outcome: How it ended.
        dry_run: Its mode.
        options: Its canonical options.
    """
    conn = sqlite3.connect(str(config.app_db_path))
    try:
        conn.execute(
            "INSERT INTO pipeline_run (run_uid, pid, trigger, dry_run, started_at, ended_at, outcome, kind, command,"
            " options_json) VALUES (?, 1, 'web', ?, ?, ?, ?, 'maintenance', ?, ?)",
            (os.urandom(16).hex(), int(dry_run), ended_at - 1, ended_at, outcome, command, options),
        )
        conn.commit()
    finally:
        conn.close()


def _migrate(config: Config) -> None:
    """Create the history store (``app.db``) and the data directory.

    Args:
        config: The configuration.
    """
    config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    ensure_app_schema(config.app_db_path)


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
def maintenance(test_config: Config, store: AppStore) -> _Maintenance:
    """The service over a migrated history store.

    Args:
        test_config: The synthetic configuration.
        store: The ``app.db``.

    Returns:
        The service and what it reads.
    """
    _migrate(test_config)
    clock = _Clock()
    runs = MaintenanceRuns(
        runs=RunService(store=store, data_dir=test_config.paths.data_dir, clock=clock),
        store=store,
        db_path=test_config.app_db_path,
    )
    return _Maintenance(test_config, store, clock, runs)


class TestTheAsk:
    """An accepted ask is a queued request, in the lane its mode takes."""

    @pytest.mark.parametrize(
        ("action", "dry_run", "kind"),
        [
            ("library-gc", False, RunKind.MAINTENANCE),
            ("library-gc", True, RunKind.JOB),
            ("library-status", False, RunKind.JOB),
            ("acquisition-follow-duplicates", False, RunKind.JOB),
            ("acquisition-follows-reproject", False, RunKind.MAINTENANCE),
        ],
    )
    def test_it_answers_the_queued_request(
        self, maintenance: _Maintenance, action: str, dry_run: bool, kind: RunKind
    ) -> None:
        """``{state: queued, uid}``, the request under that uid."""
        asked = maintenance.runs.run(_PILOT, action, dry_run=dry_run)

        request = maintenance.store.runs.get(asked.uid)
        assert asked.state == "queued"
        assert request is not None
        assert (request.kind, request.asked_job) == (kind, MaintenanceJob(action, dry_run))

    @pytest.mark.parametrize("action", ["no-such-action", "library-search", "acquisition-requeue"])
    def test_an_action_outside_the_catalogue_is_unknown(self, maintenance: _Maintenance, action: str) -> None:
        """A registry action left out of v1's catalogue is unknown too."""
        assert maintenance.refusal(_PILOT, action, dry_run=False) is RefusalCode.MAINTENANCE_ACTION_UNKNOWN

    def test_a_dry_run_of_an_action_that_has_none_is_invalid(self, maintenance: _Maintenance) -> None:
        """The refusal carries a code the interface words."""
        assert maintenance.refusal(_PILOT, "library-verify", dry_run=True) is RefusalCode.REQUEST_INVALID


class TestTheRight:
    """``pipeline.control``, and ``library.delete`` for a destructive action run for real."""

    def test_without_the_pipeline_right_nothing_is_asked(self, maintenance: _Maintenance) -> None:
        """A dry run is a run too."""
        reader = _actor(Right.SYSTEM_VIEW)

        assert maintenance.refusal(reader, "library-gc", dry_run=True) is RefusalCode.RIGHT_MISSING

    def test_under_a_no_delete_ceiling_a_real_destructive_run_is_refused_its_dry_run_passes(
        self, maintenance: _Maintenance
    ) -> None:
        """The instance forbids the deletion, not the preview."""
        bound = _actor(Right.PIPELINE_CONTROL, Right.LIBRARY_DELETE, ceiling=_NO_DELETE)
        maintenance.dry_run_ended("library-clean", ago=60)

        assert maintenance.refusal(bound, "library-clean", dry_run=False) is RefusalCode.INSTANCE_FORBIDDEN_WRITE
        assert maintenance.runs.run(bound, "library-clean", dry_run=True).state == "queued"

    def test_without_the_delete_right_a_destructive_real_run_is_refused(self, maintenance: _Maintenance) -> None:
        """Its dry run asks nothing more than the pipeline right."""
        pilot_only = _actor(Right.PIPELINE_CONTROL)
        maintenance.dry_run_ended("library-clean", ago=60)

        assert maintenance.refusal(pilot_only, "library-clean", dry_run=False) is RefusalCode.RIGHT_MISSING
        assert maintenance.runs.run(pilot_only, "library-clean", dry_run=True).state == "queued"

    def test_a_write_that_destroys_nothing_asks_no_delete_right(self, maintenance: _Maintenance) -> None:
        """``library-gc`` is a write."""
        assert maintenance.runs.run(_actor(Right.PIPELINE_CONTROL), "library-gc", dry_run=False).state == "queued"


class TestDuplicate:
    """The same action in the same mode, waiting or running, is refused."""

    @pytest.mark.parametrize("running", [False, True])
    @pytest.mark.parametrize(
        ("action", "dry_run"),
        [
            ("library-gc", False),  # a live write, in the pipeline lane
            ("library-gc", True),  # its dry run, in the jobs lane
            ("library-status", False),  # a read-only action, in the jobs lane
        ],
    )
    def test_an_identical_one_is_refused(
        self, maintenance: _Maintenance, action: str, dry_run: bool, running: bool
    ) -> None:
        """Queued or running, in either lane."""
        first = maintenance.runs.run(_PILOT, action, dry_run=dry_run)
        if running:
            request = maintenance.store.runs.get(first.uid)
            assert request is not None
            request.admit(os.getpid(), maintenance.clock.now)
            maintenance.store.runs.save(request)

        assert maintenance.refusal(_PILOT, action, dry_run=dry_run) is RefusalCode.MAINTENANCE_DUPLICATE

    def test_of_two_asks_at_once_one_is_queued_and_the_other_refused(
        self, maintenance: _Maintenance, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """The duplicate and the guard are read in the transaction that queues: the second ask waits for it."""
        maintenance.dry_run_ended("library-clean", ago=60)
        # Migrated before the two askers open it, each on a connection of its own.
        assert maintenance.store.runs.queued() == ()
        db_path = maintenance.config.app_db_path
        first_inside, second_inside = threading.Event(), threading.Event()
        entered_beside_the_first: list[bool] = []
        read = maintenance_runs.dry_run_succeeded

        def held(path: Path, action_id: str, *, asked_at: float) -> bool:
            if first_inside.is_set():
                second_inside.set()
            else:
                first_inside.set()
                # The second asker has this long to get into the guard while the first is in it.
                entered_beside_the_first.append(second_inside.wait(timeout=1.0))
            return read(path, action_id, asked_at=asked_at)

        monkeypatch.setattr(maintenance_runs, "dry_run_succeeded", held)
        outcomes: list[str | RefusalCode | None] = []

        def ask() -> None:
            store = AppStore(tmp_path / "app.db")
            try:
                service = MaintenanceRuns(
                    runs=RunService(store=store, data_dir=maintenance.config.paths.data_dir, clock=maintenance.clock),
                    store=store,
                    db_path=db_path,
                )
                outcomes.append(service.run(_PILOT, "library-clean", dry_run=False).state)
            except AppRefusal as exc:
                outcomes.append(exc.code)
            finally:
                store.close()

        first, second = threading.Thread(target=ask), threading.Thread(target=ask)
        first.start()
        assert first_inside.wait(timeout=10)
        second.start()
        first.join(timeout=30)
        second.join(timeout=30)

        assert entered_beside_the_first == [False]
        assert sorted(map(str, outcomes)) == sorted(["queued", str(RefusalCode.MAINTENANCE_DUPLICATE)])
        assert len(maintenance.store.runs.queued()) == 1

    def test_the_other_mode_is_another_run(self, maintenance: _Maintenance) -> None:
        """A preview beside a real run is not a duplicate."""
        maintenance.runs.run(_PILOT, "library-gc", dry_run=False)

        assert maintenance.runs.run(_PILOT, "library-gc", dry_run=True).state == "queued"

    def test_a_settled_one_is_no_duplicate(self, maintenance: _Maintenance) -> None:
        """Once it ended, it may be asked again."""
        first = maintenance.runs.run(_PILOT, "library-gc", dry_run=False)
        request = maintenance.store.runs.get(first.uid)
        assert request is not None
        request.abandon(maintenance.clock.now)
        maintenance.store.runs.save(request)

        assert maintenance.runs.run(_PILOT, "library-gc", dry_run=False).uid != first.uid

    def test_it_is_said_before_the_dry_run_is_asked_for(self, maintenance: _Maintenance) -> None:
        """The duplicate guard comes first: its dry run has since aged out."""
        maintenance.dry_run_ended("library-clean", ago=60)
        maintenance.runs.run(_PILOT, "library-clean", dry_run=False)
        maintenance.clock.now += 2 * DRY_RUN_VALID_S

        assert maintenance.refusal(_PILOT, "library-clean", dry_run=False) is RefusalCode.MAINTENANCE_DUPLICATE


class TestDryRunFirst:
    """A destructive real run follows a successful dry run of the same action, ended under 30 minutes ago."""

    def test_one_of_31_minutes_is_too_old(self, maintenance: _Maintenance) -> None:
        """Refused."""
        maintenance.dry_run_ended("library-clean", ago=31 * 60)

        assert maintenance.refusal(_PILOT, "library-clean", dry_run=False) is RefusalCode.MAINTENANCE_DRY_RUN_FIRST

    def test_one_of_29_minutes_opens_the_run(self, maintenance: _Maintenance) -> None:
        """Accepted."""
        maintenance.dry_run_ended("library-clean", ago=29 * 60)

        assert maintenance.runs.run(_PILOT, "library-clean", dry_run=False).state == "queued"

    @pytest.mark.parametrize(
        ("action", "outcome", "dry_run", "options"),
        [
            ("library-clean", "error", True, "{}"),  # a dry run that failed
            ("library-clean", "success", False, "{}"),  # a real run
            ("library-fix-nfo", "success", True, "{}"),  # another action
            ("library-clean", "success", True, '{"disk":"drive_a"}'),  # a narrower dry run (v0)
        ],
    )
    def test_nothing_else_stands_for_it(
        self, maintenance: _Maintenance, action: str, outcome: str, dry_run: bool, options: str
    ) -> None:
        """Only a successful dry run of the whole action."""
        maintenance.dry_run_ended(action, ago=60, outcome=outcome, dry_run=dry_run, options=options)

        assert maintenance.refusal(_PILOT, "library-clean", dry_run=False) is RefusalCode.MAINTENANCE_DRY_RUN_FIRST

    def test_an_unreadable_history_is_said_so(self, maintenance: _Maintenance) -> None:
        """Not « run it blank first »: the run history (``app.db``) does not answer."""
        maintenance.config.app_db_path.write_text("not a database")

        assert maintenance.refusal(_PILOT, "library-clean", dry_run=False) is RefusalCode.LIBRARY_UNAVAILABLE


class TestTheJournalIsAskedBeforeTheQueueIsHeld:
    """The probe writes to ``app.db``: under the ask's own transaction it waits on the ask itself."""

    @pytest.mark.parametrize("action", ["library-clean", "library-keep-best-copy"])
    def test_the_store_takes_a_write_while_the_probe_runs(
        self, test_config: Config, monkeypatch: pytest.MonkeyPatch, action: str
    ) -> None:
        """No write lock of the ask is held while the journal is probed (one ``app.db``, as the app has)."""
        _migrate(test_config)
        clock = _Clock()
        _history(test_config, action, ended_at=clock.now - 60)
        free: list[bool] = []

        def probe(db_path: Path) -> bool:
            conn = sqlite3.connect(str(db_path), timeout=0, isolation_level=None)
            try:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute("ROLLBACK")
                free.append(True)
            except sqlite3.OperationalError:
                free.append(False)
            finally:
                conn.close()
            return True

        monkeypatch.setattr(maintenance_runs, "journal_reachable", probe)
        store = AppStore(test_config.app_db_path)
        try:
            runs = MaintenanceRuns(
                runs=RunService(store=store, data_dir=test_config.paths.data_dir, clock=clock),
                store=store,
                db_path=test_config.app_db_path,
            )

            assert runs.run(_PILOT, action, dry_run=False).state == "queued"
        finally:
            store.close()
        assert free == [True]


class TestTheJournal:
    """An action that deletes files is refused when its deletions could not be traced."""

    @pytest.fixture(autouse=True)
    def _no_journal(self, maintenance: _Maintenance) -> None:
        """Drop the journal's table, the history left readable.

        Args:
            maintenance: The service.
        """
        for action in ("library-clean", "library-keep-best-copy", "library-dedup-titles"):
            maintenance.dry_run_ended(action, ago=60)
        conn = sqlite3.connect(str(maintenance.config.app_db_path))
        try:
            conn.execute("DROP TABLE destructive_op")
            conn.commit()
        finally:
            conn.close()

    @pytest.mark.parametrize("action", ["library-clean", "library-keep-best-copy"])
    def test_a_real_run_that_deletes_files_is_refused(self, maintenance: _Maintenance, action: str) -> None:
        """503 ``maintenance.journal_unavailable``."""
        assert maintenance.refusal(_PILOT, action, dry_run=False) is RefusalCode.MAINTENANCE_JOURNAL_UNAVAILABLE

    @pytest.mark.parametrize(("action", "dry_run"), [("library-clean", True), ("library-dedup-titles", False)])
    def test_a_run_that_deletes_no_file_is_not(self, maintenance: _Maintenance, action: str, dry_run: bool) -> None:
        """A preview, or an action that only changes rows."""
        assert maintenance.runs.run(_PILOT, action, dry_run=dry_run).state == "queued"


class TestTheList:
    """The catalogue, with why an action cannot run now."""

    def test_it_lists_the_catalogue_with_nothing_unavailable(self, maintenance: _Maintenance) -> None:
        """Every action, once."""
        listed = maintenance.runs.list(_PILOT)

        assert [entry.action.id for entry in listed] == list(CATALOGUE)
        assert {entry.unavailable for entry in listed} == {None}

    def test_an_action_every_mode_of_which_is_taken_is_a_duplicate(self, maintenance: _Maintenance) -> None:
        """One mode taken leaves the other open; an action with no dry run has one mode."""
        maintenance.runs.run(_PILOT, "library-verify", dry_run=False)
        maintenance.runs.run(_PILOT, "library-gc", dry_run=False)

        assert maintenance.unavailable(_PILOT) == {"library-verify": RefusalCode.MAINTENANCE_DUPLICATE}

        maintenance.runs.run(_PILOT, "library-gc", dry_run=True)

        assert maintenance.unavailable(_PILOT) == {
            "library-verify": RefusalCode.MAINTENANCE_DUPLICATE,
            "library-gc": RefusalCode.MAINTENANCE_DUPLICATE,
        }

    def test_the_read_only_instance_refuses_every_action(self, maintenance: _Maintenance) -> None:
        """``instance.forbidden_write``."""
        clone = _actor(Right.PIPELINE_CONTROL, Right.SYSTEM_VIEW, ceiling=_READ_ONLY)

        assert maintenance.unavailable(clone) == dict.fromkeys(CATALOGUE, RefusalCode.INSTANCE_FORBIDDEN_WRITE)

    def test_under_a_no_delete_ceiling_every_action_runs_in_some_mode(self, maintenance: _Maintenance) -> None:
        """A destructive action keeps its dry run there."""
        bound = _actor(Right.PIPELINE_CONTROL, Right.SYSTEM_VIEW, ceiling=_NO_DELETE)

        assert maintenance.unavailable(bound) == {}

    def test_reading_it_asks_the_system_view(self, maintenance: _Maintenance) -> None:
        """``right.missing``."""
        with pytest.raises(AppRefusal) as refused:
            maintenance.runs.list(_actor(Right.PIPELINE_CONTROL))

        assert refused.value.code is RefusalCode.RIGHT_MISSING


def _script(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Put a script that does nothing in the place of the action's command.

    Args:
        monkeypatch: The test's patcher.

    Returns:
        The ids of the actions whose command line was built.
    """
    built: list[str] = []

    def build(action: Any, options_json: str, dry_run: bool) -> list[str]:
        built.append(action.id)
        return [sys.executable, "-c", "pass"]

    monkeypatch.setattr(execution, "_build_argv", build)
    return built


def _run_in_worker(store: AppStore, config: Config, request: RunRequest) -> tuple[int, dict[str, Any]]:
    """Admit *request* as the supervisor would and run it with the worker's own bodies.

    Args:
        store: The store.
        config: The configuration.
        request: The queued request.

    Returns:
        The worker's exit code and the run's ``pipeline_run`` row.
    """
    request.admit(os.getpid(), request.asked_at)
    store.runs.save(request)
    code = worker.run_request(
        request.uid,
        config=config,
        settings=None,  # type: ignore[arg-type] — a maintenance body reads no setting
        store=store,
    )
    conn = sqlite3.connect(str(config.app_db_path))
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute("SELECT * FROM pipeline_run WHERE run_uid = ?", (request.uid,)).fetchone()
    finally:
        conn.close()
    assert row is not None
    return code, dict(row)


class TestTheWorkerChecksAgain:
    """The worker reads the dry run against the moment of the ask, not its own."""

    def _asked(self, store: AppStore, asked_at: float) -> RunRequest:
        """Queue a real ``library-clean`` asked at *asked_at*.

        Args:
            store: The store.
            asked_at: The moment of the ask.

        Returns:
            The request.
        """
        job = MaintenanceJob("library-clean", False)
        request = RunRequest.ask(RunKind.MAINTENANCE, RunTrigger.WEB, job, AccountId("account-a"), asked_at)
        store.runs.insert(request)
        return request

    def test_one_asked_at_29_minutes_that_waited_an_hour_runs(
        self, maintenance: _Maintenance, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The wait in the queue does not age the dry run."""
        built = _script(monkeypatch)
        now = time.time()
        _history(maintenance.config, "library-clean", ended_at=now - 3600 - 29 * 60)
        request = self._asked(maintenance.store, now - 3600)

        code, row = _run_in_worker(maintenance.store, maintenance.config, request)

        assert (code, row["outcome"], built) == (0, "success", ["library-clean"])

    def test_one_whose_ask_had_no_fresh_dry_run_starts_nothing(
        self, maintenance: _Maintenance, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Refused on its row, no child."""
        built = _script(monkeypatch)
        now = time.time()
        _history(maintenance.config, "library-clean", ended_at=now - 31 * 60)
        request = self._asked(maintenance.store, now)

        code, row = _run_in_worker(maintenance.store, maintenance.config, request)

        assert (code, row["outcome"], built) == (1, "error", [])
        assert "dry run" in row["error"]


def _real_config(root: Path) -> Path:
    """A configuration directory whose every path is under *root*, with no web stream.

    Args:
        root: The directory to write under.

    Returns:
        The configuration directory.
    """
    config_dir = root / "config"
    shutil.copytree(_EXAMPLE_CONFIG, config_dir)
    (root / "disk").mkdir()
    paths = {
        "torrent_complete_dir": str(root / "complete"),
        "staging_dir": str(root / "staging"),
        "data_dir": str(root / "data"),
    }
    categories = ["movies", "tv_shows", "anime", "audiobooks"]
    disks = [{"id": "drive_a", "path": str(root / "disk"), "categories": categories}]
    (config_dir / "paths.json5").write_text(json.dumps({"paths": paths}))
    (config_dir / "disks.json5").write_text(json.dumps({"disks": disks}))
    (config_dir / "web.json5").write_text(json.dumps({"web": {"enabled": False}}))
    return config_dir


@pytest.mark.parametrize(
    ("action", "kind", "answer"),
    [
        ("acquisition-follow-duplicates", RunKind.JOB, "groups"),
        ("acquisition-follows-reproject", RunKind.MAINTENANCE, "reprojected"),
    ],
)
def test_row_40s_commands_run_through_the_worker(
    store: AppStore, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, action: str, kind: RunKind, answer: str
) -> None:
    """Asked, then run for real as the worker's child over a throwaway configuration."""
    root = tmp_path / "real"
    root.mkdir()
    config_dir = _real_config(root)
    monkeypatch.setenv("PERSONALSCRAPER_CONFIG", str(config_dir))
    # The child loads no secret: a named env file that does not exist loads nothing.
    monkeypatch.setenv("PERSONALSCRAPER_ENV_FILE", str(root / "no.env"))
    config = load_config(config_dir)
    _migrate(config)
    # The follows' store, migrated: the commands read it.
    acquire_store = build_acquire_store(config.acquire)
    acquire_store.follow.list_active()
    acquire_store.close()
    assert config.indexer.db_path is not None
    runs = MaintenanceRuns(
        runs=RunService(store=store, data_dir=config.paths.data_dir),
        store=store,
        db_path=Path(config.indexer.db_path),
    )

    asked = runs.run(_PILOT, action, dry_run=False)
    request = store.runs.get(asked.uid)
    assert request is not None
    assert (request.kind, request.state) == (kind, RequestState.QUEUED)
    code, row = _run_in_worker(store, config, request)

    assert (code, row["outcome"], row["command"]) == (0, "success", action), row["output_tail"]
    assert answer in row["output_tail"]
