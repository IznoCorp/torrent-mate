"""Tests for the ``health-check`` command helpers.

Covers the three anomaly detectors: daemon liveness (the pid=None phantom from
#216), recent log errors (with the benign-event allowlist + the lookback
window), and a stuck pipeline lock.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.app.accounts.actor import SYSTEM_ROLE_ID
from personalscraper.app.accounts.model import Account
from personalscraper.app.jobs import health_check as health_check_job
from personalscraper.app.notifications import wiring
from personalscraper.app.store.store import build_app_store
from personalscraper.commands import health_check as hc
from personalscraper.conf.models.config import Config
from personalscraper.core.event_bus import Event, EventBus
from personalscraper.i18n import Language
from personalscraper.indexer.events import DiskFullWarning
from personalscraper.push.dispatch import DispatchReport


class TestCheckBackup:
    """The nightly snapshot that no longer comes is told: one that never starts says nothing itself."""

    _NOW = datetime(2027, 1, 2, 9, 0).timestamp()

    def _kept(self, folder: Path, stamp: str, *, written: int = 100, listed: int = 100) -> None:
        """Keep one snapshot.

        Args:
            folder: The snapshots' folder.
            stamp: Its date.
            written: Its size on the disk.
            listed: The size its index says.
        """
        name = f"daily/tm-data-{stamp}.tar.gz"
        (folder / "daily").mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(b"x" * written)
        with (folder / "INDEX.tsv").open("a", encoding="utf-8") as index:
            index.write(f"{stamp}\t{name}\t{listed}\tdigest\n")

    def test_last_night_s_is_no_anomaly(self, tmp_path: Path) -> None:
        """Whatever lies beside it, an older one included."""
        self._kept(tmp_path, "20261230-023000")
        self._kept(tmp_path, "20270102-023000")
        assert health_check_job.check_backup(tmp_path, self._NOW) == []

    def test_one_too_old_is_told(self, tmp_path: Path) -> None:
        """Two nights with none."""
        self._kept(tmp_path, "20261231-023000")
        [line] = health_check_job.check_backup(tmp_path, self._NOW)
        assert line.code == "system.service_down.backup_old"  # type: ignore[attr-defined]
        assert health_check_job.found_in_facts([line]) == {"count": 1, "backup_old": 1}

    def test_one_cut_short_does_not_count(self, tmp_path: Path) -> None:
        """Last night's has lost its end since: the last good one is the one before."""
        self._kept(tmp_path, "20261231-023000")
        self._kept(tmp_path, "20270102-023000", written=40)
        assert len(health_check_job.check_backup(tmp_path, self._NOW)) == 1

    def test_a_folder_emptied_is_told_and_no_folder_is_not(self, tmp_path: Path) -> None:
        """A machine that saves nothing has nothing late."""
        assert health_check_job.check_backup(tmp_path / "none", self._NOW) == []
        (tmp_path / "daily").mkdir()
        assert len(health_check_job.check_backup(tmp_path, self._NOW)) == 1


class TestCheckDaemons:
    """_check_daemons flags a required daemon that is not truly running."""

    def _jlist(self, watch: dict) -> MagicMock:
        proc = MagicMock()
        proc.stdout = json.dumps([{"name": "torrentmate-supervisor", **watch}])
        return proc

    def test_healthy_daemon_no_anomaly(self) -> None:
        """Watch online with a real pid → no anomaly."""
        with patch("subprocess.run", return_value=self._jlist({"pid": 1234, "pm2_env": {"status": "online"}})):
            assert hc._check_daemons() == []

    def test_phantom_pid_none_flagged(self) -> None:
        """The #216 failure — online but pid=None → anomaly."""
        with patch("subprocess.run", return_value=self._jlist({"pid": None, "pm2_env": {"status": "online"}})):
            out = hc._check_daemons()
        assert len(out) == 1 and "pid=None" in out[0]

    def test_missing_daemon_flagged(self) -> None:
        """A required daemon absent from PM2 → anomaly."""
        proc = MagicMock()
        proc.stdout = "[]"
        with patch("subprocess.run", return_value=proc):
            out = hc._check_daemons()
        assert len(out) == 1 and "not known" in out[0]

    @pytest.mark.parametrize(
        ("env", "own"),
        [
            ("prod", "torrentmate-supervisor"),
            ("staging", "personalscraper-preprod-watch"),
            ("dev", "torrentmate-supervisor-dev"),
        ],
    )
    def test_each_environment_watches_its_own_daemon(self, env: str, own: str, monkeypatch: pytest.MonkeyPatch) -> None:
        """Only the environment's own daemon is read: another's death is not said, its own is."""
        monkeypatch.setenv("PERSONALSCRAPER_ENV", env)
        names = ("torrentmate-supervisor", "personalscraper-preprod-watch", "torrentmate-supervisor-dev")

        def jlist(dead: set[str]) -> MagicMock:
            return MagicMock(
                stdout=json.dumps(
                    [{"name": n, "pid": None if n in dead else 1, "pm2_env": {"status": "online"}} for n in names]
                )
            )

        with patch("subprocess.run", return_value=jlist(set(names) - {own})):
            assert hc._check_daemons() == []
        with patch("subprocess.run", return_value=jlist({own})):
            out = hc._check_daemons()
        assert len(out) == 1 and out[0].startswith(f"{own}:")

    def test_pm2_failure_reported_not_raised(self) -> None:
        """A pm2 invocation failure is reported, never raised."""
        with patch("subprocess.run", side_effect=OSError("no pm2")):
            out = hc._check_daemons()
        assert len(out) == 1 and "did not answer" in out[0]


class TestCheckRecentErrors:
    """_check_recent_errors scans for recent error lines, skipping benign ones."""

    def _write_log(self, tmp_path: Path, lines: list[dict]) -> Path:
        p = tmp_path / "personalscraper.json"
        p.write_text("\n".join(json.dumps(x) for x in lines))
        return p

    def test_recent_error_flagged(self, tmp_path: Path) -> None:
        """An error line inside the window is reported."""
        from datetime import datetime

        now = datetime.now().isoformat()
        log = self._write_log(tmp_path, [{"level": "error", "event": "cli.failed.run", "timestamp": now}])
        with patch.object(hc, "LOGS_DIR", tmp_path):
            _ = log
            out = hc._check_recent_errors(90)
        assert any("cli.failed.run" in o for o in out)

    def test_old_error_outside_window_ignored(self, tmp_path: Path) -> None:
        """An error older than the lookback window is ignored."""
        from datetime import datetime, timedelta

        old = (datetime.now() - timedelta(hours=5)).isoformat()
        self._write_log(tmp_path, [{"level": "error", "event": "cli.failed.run", "timestamp": old}])
        with patch.object(hc, "LOGS_DIR", tmp_path):
            assert hc._check_recent_errors(90) == []

    def test_no_log_file_no_anomaly(self, tmp_path: Path) -> None:
        """No log file → no anomaly (fresh install)."""
        with patch.object(hc, "LOGS_DIR", tmp_path / "absent"):
            assert hc._check_recent_errors(90) == []


class TestReapStaleRuns:
    """The hourly health-check keeps the run journal true (prod runs no supervisor to do it)."""

    @staticmethod
    def _state(db_path: Path) -> MagicMock:
        """A CLI state whose config points ``app_db_path`` at ``db_path``."""
        state = MagicMock()
        state.config.app_db_path = db_path
        return state

    def test_it_closes_the_rows_of_gone_processes_and_counts_them(self, tmp_path: Path) -> None:
        """Rows the reaper closed are counted for the report."""
        from personalscraper.run_reaper import ReapedRun

        db = tmp_path / "app.db"
        db.write_bytes(b"")
        reaped = [ReapedRun(run_uid="a", pid=1)]
        with patch("personalscraper.run_reaper.reap_stale_runs", return_value=reaped) as sweep:
            assert hc._reap_stale_runs(self._state(db)) == 1
        sweep.assert_called_once()
        assert sweep.call_args.args[0]._db_path == db

    def test_a_failing_sweep_is_swallowed(self, tmp_path: Path) -> None:
        """Housekeeping never crashes the health check."""
        db = tmp_path / "app.db"
        with patch("personalscraper.run_reaper.reap_stale_runs", side_effect=RuntimeError("boom")):
            assert hc._reap_stale_runs(self._state(db)) == 0

    def test_a_config_without_a_db_path_is_skipped(self) -> None:
        """No ``app.db`` configured: nothing to sweep."""
        state = MagicMock()
        state.config.app_db_path = None
        assert hc._reap_stale_runs(state) == 0

    def test_the_command_sweeps_and_a_reap_is_not_an_anomaly(self, tmp_path: Path) -> None:
        """End to end: an orphan row is closed by ``health-check``, which still exits 0 when healthy."""
        import sqlite3

        from typer.testing import CliRunner

        from personalscraper.cli import app
        from personalscraper.core.app_store import ensure_app_schema

        db = tmp_path / "app.db"
        ensure_app_schema(db)
        conn = sqlite3.connect(str(db), isolation_level=None)
        conn.execute(
            "INSERT INTO pipeline_run (run_uid, trigger, started_at, outcome, steps_json, pid, kind, command)"
            " VALUES ('orphan', 'cron', 1000.0, 'running', '[]', 4000000, 'maintenance', 'library-index')"
        )
        conn.close()
        config = MagicMock()
        config.app_db_path = db
        config.paths.data_dir = tmp_path
        with (
            patch.object(hc, "_check_daemons", return_value=[]),
            patch.object(hc, "_check_recent_errors", return_value=[]),
            patch("personalscraper.conf.loader.load_config", return_value=config),
            patch("personalscraper.conf.loader.resolve_config_path", return_value=tmp_path),
        ):
            result = CliRunner().invoke(app, ["health-check", "--no-alert"])

        assert result.exit_code == 0, result.output
        assert "closed 1 stale run row" in result.output
        row = sqlite3.connect(str(db)).execute("SELECT outcome FROM pipeline_run").fetchone()
        assert row == ("killed",)


class TestDiskFull:
    """A disk under its free-space threshold is signalled on the process's bus."""

    def test_signalled_once_per_crossing(self, test_config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
        """One event per crossing, re-armed above the threshold, none for an unmounted or unreadable disk."""
        gib = 1024**3
        staging = test_config.paths.staging_dir
        drive_a, drive_b, drive_c = (disk.path for disk in test_config.disks)
        for path in (staging, drive_a, drive_b, drive_c, test_config.paths.data_dir):
            path.mkdir(parents=True, exist_ok=True)
        free: dict[Path, int] = {staging: 500 * gib, drive_a: 500 * gib, drive_b: 50 * gib, drive_c: 0}
        mounted = {str(staging), str(drive_a), str(drive_b)}
        unreadable: set[Path] = set()

        def disk_usage(path: Path) -> SimpleNamespace:
            if Path(path) in unreadable:
                raise OSError("I/O error")
            return SimpleNamespace(total=1000 * gib, used=0, free=free[Path(path)])

        emitted: list[Event] = []
        real_emit = EventBus.emit

        def spy_emit(bus: EventBus, event: Event) -> None:
            emitted.append(event)
            real_emit(bus, event)

        store = build_app_store(test_config)
        store.accounts.insert_account(
            Account(
                id="account-admin",
                name="admin",
                email="admin@example.org",
                avatar="",
                role_id=SYSTEM_ROLE_ID,
                password_hash=None,
                created_at=1.0,
                updated_at=1.0,
                language=Language.FR,
            )
        )
        store.close()
        channel = MagicMock()
        channel.notify_account.return_value = DispatchReport(delivered=1)
        monkeypatch.setattr(wiring, "push_channel_of", lambda store, service_account_file, memory: channel)
        monkeypatch.setattr("shutil.disk_usage", disk_usage)
        monkeypatch.setattr("personalscraper.core.sqlite._fs_probe._is_mount_root", lambda path: path in mounted)
        monkeypatch.setattr(EventBus, "emit", spy_emit)
        for check in (
            "_check_daemons",
            "_check_recent_errors",
            "_check_stuck_lock",
            "_check_unmounted_disks",
            "_check_media_owed",
        ):
            monkeypatch.setattr(hc, check, lambda *_args: [])
        ctx = SimpleNamespace(obj=SimpleNamespace(config=test_config))

        def run_pass() -> list[tuple[Path, int, int]]:
            emitted.clear()
            hc.health_check(ctx, 90, 60, False)  # type: ignore[arg-type]
            return [(e.disk_path, e.free_bytes, e.threshold_bytes) for e in emitted if isinstance(e, DiskFullWarning)]

        assert run_pass() == [(drive_b, 50 * gib, 100 * gib)]
        assert run_pass() == []

        free[drive_b] = 150 * gib
        assert run_pass() == []
        free[drive_b] = 50 * gib
        assert run_pass() == [(drive_b, 50 * gib, 100 * gib)]

        free[staging] = 5 * gib
        assert run_pass() == [(staging, 5 * gib, 20 * gib)]

        mounted.remove(str(drive_b))
        unreadable.add(drive_a)
        assert run_pass() == []
        mounted.add(str(drive_b))
        assert run_pass() == []


class TestCheckStuckWriter:
    """The writer is read from ``app.db``: a run admitted and long-lived is stuck."""

    @staticmethod
    def _run(tmp_path: Path, *, admitted_ago_s: float, worker_pid: int | None, beating: bool = True) -> None:
        """Store a pipeline-lane request admitted *admitted_ago_s* ago, in ``tmp_path``'s ``app.db``.

        Args:
            tmp_path: The data directory.
            admitted_ago_s: Seconds since its admission.
            worker_pid: Its worker; ``None`` when not started.
            beating: Whether its worker beat just now (a stuck run still beats; a lost one does not).
        """
        import time

        from personalscraper.app.accounts.ids import AccountId
        from personalscraper.app.store.store import AppStore
        from personalscraper.app.supervisor.model import RunKind, RunOptions, RunRequest, RunTrigger
        from personalscraper.conf.environment import StoreName, store_path

        store = AppStore(store_path(tmp_path, StoreName.APP))
        try:
            admitted = time.time() - admitted_ago_s
            request = RunRequest.ask(RunKind.PIPELINE, RunTrigger.WEB, RunOptions(), AccountId("a"), admitted - 1)
            request.admit(worker_pid, admitted)
            store.runs.insert(request)
            if beating:
                assert store.runs.touch_heartbeat(request.uid, time.time())
        finally:
            store.close()

    def test_a_run_admitted_long_ago_and_alive_is_flagged(self, tmp_path: Path) -> None:
        """The admitted run itself is the writer past ``max_run_minutes``."""
        import os

        self._run(tmp_path, admitted_ago_s=2 * 3600, worker_pid=os.getpid())
        state = MagicMock()
        state.config.paths.data_dir = str(tmp_path)

        out = hc._check_stuck_lock(state, 60)

        assert len(out) == 1 and "stuck" in out[0]

    def test_a_run_admitted_a_moment_ago_is_not_stuck(self, tmp_path: Path) -> None:
        """Under ``max_run_minutes``: nothing to report."""
        import os

        self._run(tmp_path, admitted_ago_s=60, worker_pid=os.getpid())
        state = MagicMock()
        state.config.paths.data_dir = str(tmp_path)

        assert hc._check_stuck_lock(state, 60) == []

    def test_a_run_whose_worker_is_gone_is_not_a_stuck_run(self, tmp_path: Path) -> None:
        """The supervisor settles it: it is no writer alive, so nothing alerts."""
        self._run(tmp_path, admitted_ago_s=2 * 3600, worker_pid=2**22 + 12345)
        state = MagicMock()
        state.config.paths.data_dir = str(tmp_path)

        assert hc._check_stuck_lock(state, 60) == []

    def test_no_writer_no_anomaly(self, tmp_path: Path) -> None:
        """Nothing runs, no file: nothing to report."""
        state = MagicMock()
        state.config.paths.data_dir = str(tmp_path)

        assert hc._check_stuck_lock(state, 60) == []

    def test_an_unreadable_store_is_reported_by_this_check_alone(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The store that names the writer cannot be opened: an anomaly, not an exception out of the pass."""
        from personalscraper.app.supervisor import hold  # noqa: PLC0415

        def unreadable(*_args: object, **_kwargs: object) -> object:
            raise sqlite3.OperationalError("database is locked")

        monkeypatch.setattr(hold, "reading", unreadable)
        state = MagicMock()
        state.config.paths.data_dir = str(tmp_path)

        out = hc._check_stuck_lock(state, 60)

        assert len(out) == 1
        assert "cannot read the pipeline writer" in out[0] and "database is locked" in out[0]
