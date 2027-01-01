"""Tests of ``personalscraper supervise``: the environment's store, the isolation guard, the watcher's helpers.

No supervisor loop runs for real: ``Supervisor.run`` is replaced by one admission tick, the
application context is a stub (no torrent client, no provider), and no worker is started.
"""

from __future__ import annotations

import dataclasses
import json
import os
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from typer.testing import CliRunner

from personalscraper.acquire.store import ConcreteAcquireStore, build_acquire_store
from personalscraper.acquire.watcher import WatcherDecision, WatcherInput, WatcherOutput, WatcherState
from personalscraper.api.notify.fcm import PushMessage, PushOutcome, PushResult
from personalscraper.app.accounts import system_notice
from personalscraper.app.accounts.actor import Actor, RoleKind
from personalscraper.app.accounts.ids import AccountId, RoleId
from personalscraper.app.accounts.model import Account, Role
from personalscraper.app.accounts.rights import Right
from personalscraper.app.accounts.system_notice import BOOT_REFUSED_CODE, SUPERVISOR_DOWN_NOTIFICATION_TYPE
from personalscraper.app.composition import build_app_services
from personalscraper.app.notifications.push_events import AppStoreAccounts, AppStoreSwitches, PushRelay
from personalscraper.app.notifications.push_memory import component_entry, push_memory_of
from personalscraper.app.store.component_repository import ComponentKind
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.ids import RunUid
from personalscraper.app.supervisor.model import (
    CrossSeedJob,
    Lane,
    Lease,
    RunKind,
    RunOptions,
    RunRequest,
    RunTrigger,
    Settlement,
    WaitReason,
)
from personalscraper.app.supervisor.supervisor import Supervisor, SupervisorWedged
from personalscraper.app.system import components
from personalscraper.app.system.events import ServiceState, ServiceStateChanged
from personalscraper.app.tunnels.model import Rung, Tunnel, TunnelId, TunnelState
from personalscraper.cli import app as cli_app
from personalscraper.commands import supervise as supervise_command
from personalscraper.conf.isolation import ENVIRONMENT_MARKER
from personalscraper.conf.models.acquire import AcquireConfig
from personalscraper.conf.models.config import Config
from personalscraper.core.event_bus import EventBus
from personalscraper.core.sqlite import apply_migrations, db_lock
from personalscraper.i18n import Language, t
from personalscraper.indexer import db as indexer_db
from personalscraper.indexer.migrations import MIGRATIONS_DIR
from personalscraper.push.dispatch import DispatchReport, PushDispatcher, UnconfiguredPush
from tests.conftest import LoggedEvents
from tests.integration.acquire.test_cross_seed_service import _SOURCE_HASH, _source_item
from tests.unit.app.supervisor.fakes import FakeWorkerLauncher

_PATCH_LOAD_CONFIG = "personalscraper.conf.loader.load_config"
_PATCH_RESOLVE_PATH = "personalscraper.conf.loader.resolve_config_path"


@pytest.fixture
def cli_runner() -> CliRunner:
    """A runner separating stdout from stderr.

    Returns:
        The runner.
    """
    from tests.conftest import make_cli_runner

    return make_cli_runner()


def _staging(test_config: Config, monkeypatch: pytest.MonkeyPatch, marker: str) -> Config:
    """Run as ``staging`` over the synthetic config, its data directory marked *marker*.

    Args:
        test_config: The synthetic configuration.
        monkeypatch: Pytest monkeypatch fixture.
        marker: The environment the data directory's marker names.

    Returns:
        The config, with a stream key of its own (a sandbox may not publish on prod's).
    """
    data_dir = test_config.paths.data_dir
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / ENVIRONMENT_MARKER).write_text(f"{marker}\n", encoding="utf-8")
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "staging")
    return test_config.model_copy(
        update={"web": test_config.web.model_copy(update={"stream_key": "personalscraper:events:staging"})}
    )


# typer's Result
def _invoke(cli_runner: CliRunner, config: Config, leases: list[Lease | None], *, wedged: bool = False) -> Any:
    """Run ``supervise`` for one admission tick over *config*, recording the lease it held.

    Args:
        cli_runner: The runner.
        config: The configuration the CLI loads.
        leases: Receives the lease read from the store during the tick.
        wedged: Whether the loop then gives up, as after too many failing ticks.

    Returns:
        The run's result.
    """
    context = MagicMock(event_bus=EventBus(), acquire=None, torrent_client=None)

    def one_tick(self: Supervisor, should_stop: object, sleep: object = None) -> None:
        self.tick_admission()
        leases.append(self._store.lease.read())
        self.stop()
        if wedged:
            raise SupervisorWedged("tick_admission failed 30 times in a row")

    with (
        patch(_PATCH_RESOLVE_PATH, return_value=config.paths.data_dir / "fake.json5"),
        patch(_PATCH_LOAD_CONFIG, return_value=config),
        patch("personalscraper.cli.configure_logging"),
        patch("personalscraper.commands.supervise.build_app_context", return_value=context),
        patch("personalscraper.commands.supervise.build_redis_publisher", return_value=None),
        patch("personalscraper.commands.supervise.signal.signal"),
        patch.object(Supervisor, "run", one_tick),
    ):
        return cli_runner.invoke(cli_app, ["supervise"])


class TestEnvironment:
    """The supervisor works in its environment's store, and only on its own data directory."""

    def test_the_supervisor_asks_for_a_client_it_can_wait_for(
        self, cli_runner: CliRunner, test_config: Config, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Its client down at the start, it runs all the same: what needs none goes on (journeys past their ingest)."""
        config = _staging(test_config, monkeypatch, "staging")
        asked: list[dict[str, object]] = []

        def _context(*_: object, **kwargs: object) -> None:
            asked.append(kwargs)
            raise RuntimeError("seen")

        with (
            patch(_PATCH_RESOLVE_PATH, return_value=config.paths.data_dir / "fake.json5"),
            patch(_PATCH_LOAD_CONFIG, return_value=config),
            patch("personalscraper.cli.configure_logging"),
            patch("personalscraper.commands.supervise.build_app_context", side_effect=_context),
            patch("personalscraper.commands.supervise.signal.signal"),
        ):
            cli_runner.invoke(cli_app, ["supervise"])

        assert [one["torrent_client_awaited"] for one in asked] == [True]

    def test_the_supervisor_records_what_it_loaded_at_its_start(
        self, cli_runner: CliRunner, test_config: Config, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Its ``configuration_boot`` row is what the restart status compares the files with (K8)."""
        config = _staging(test_config, monkeypatch, "staging")

        result = _invoke(cli_runner, config, [])

        assert result.exit_code == 0, result.output
        store = AppStore(config.paths.data_dir / "app-staging.db")
        try:
            boot = store.boots.get("supervisor")
        finally:
            store.close()
        assert boot is not None
        assert "config" in boot.digests

    def test_staging_opens_app_staging_db(
        self, cli_runner: CliRunner, test_config: Config, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Under ``PERSONALSCRAPER_ENV=staging`` the lease is taken in ``app-staging.db``, never ``app.db``."""
        config = _staging(test_config, monkeypatch, "staging")
        leases: list[Lease | None] = []

        result = _invoke(cli_runner, config, leases)

        assert result.exit_code == 0, result.output
        data_dir = config.paths.data_dir
        assert (data_dir / "app-staging.db").exists()
        assert not (data_dir / "app.db").exists()
        assert leases and leases[0] is not None
        store = AppStore(data_dir / "app-staging.db")
        try:
            assert store.lease.read() is None, "a clean stop leaves the lease behind"
        finally:
            store.close()

    def test_a_prod_marked_data_dir_is_refused(
        self, cli_runner: CliRunner, test_config: Config, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A staging process pointed at a prod-marked data directory refuses it before opening any store."""
        config = _staging(test_config, monkeypatch, "prod")
        leases: list[Lease | None] = []

        result = _invoke(cli_runner, config, leases)

        assert result.exit_code != 0
        assert leases == []
        assert not list(config.paths.data_dir.glob("app*.db"))


def _library_one_behind(db_path: Path, monkeypatch: pytest.MonkeyPatch) -> int:
    """Create the library store as the previous deploy left it, one script behind the code.

    The library holds a single baseline script, so a deploy that "ships a migration" is staged here:
    the store is built from the baseline alone, then the code's scripts become the baseline plus one
    ordinary migration above it.

    Args:
        db_path: Where the store is created.
        monkeypatch: Points the code's library scripts at the baseline plus the shipped migration.

    Returns:
        The schema version the code needs (the shipped migration's number), one above the store's.
    """
    baseline = next(MIGRATIONS_DIR.glob("*_baseline.sql"))
    head = int(baseline.name.split("_")[0]) + 1
    behind_dir = db_path.parent / "library-migrations-behind"
    behind_dir.mkdir(parents=True)
    (behind_dir / baseline.name).write_text(baseline.read_text(encoding="utf-8"), encoding="utf-8")
    ahead_dir = db_path.parent / "library-migrations-ahead"
    ahead_dir.mkdir()
    (ahead_dir / baseline.name).write_text(baseline.read_text(encoding="utf-8"), encoding="utf-8")
    (ahead_dir / f"{head:03d}_shipped.sql").write_text(
        f"BEGIN TRANSACTION;\nCREATE TABLE shipped (id INTEGER PRIMARY KEY);\nPRAGMA user_version = {head};\nCOMMIT;\n",
        encoding="utf-8",
    )
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    apply_migrations(conn, behind_dir)
    conn.close()
    monkeypatch.setattr(indexer_db, "MIGRATIONS_DIR", ahead_dir)
    return head


def _user_version(db_path: Path) -> int:
    """Read ``PRAGMA user_version`` of *db_path*.

    Args:
        db_path: The store.

    Returns:
        Its schema version.
    """
    conn = sqlite3.connect(db_path)
    try:
        return int(conn.execute("PRAGMA user_version").fetchone()[0])
    finally:
        conn.close()


def _account(account_id: str, role_id: str) -> Account:
    """An account on one role.

    Args:
        account_id: Its key.
        role_id: The role it holds (``admin`` or a seeded ordinary one).

    Returns:
        The account.
    """
    return Account(
        id=account_id,
        name=account_id,
        email=f"{account_id}@example.org",
        avatar="",
        role_id=role_id,
        password_hash=None,
        created_at=1.0,
        updated_at=1.0,
    )


def _refused_library_and_admins(config: Config) -> Path:
    """Make the library store refuse the boot for good, and seed two Admin accounts in ``app.db``.

    Args:
        config: The staging configuration.

    Returns:
        The path of the environment's ``app.db``.
    """
    db_path = config.indexer.db_path
    assert db_path is not None
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA user_version = 9999")
    conn.close()
    app_db = config.paths.data_dir / "app-staging.db"
    store = AppStore(app_db)
    try:
        store.accounts.insert_account(_account("account-admin", "admin"))
        store.accounts.insert_account(_account("account-second", "admin"))
    finally:
        store.close()
    return app_db


class TestLibrarySchema:
    """The supervisor owns the library's writes in its environment, so it migrates the store at start."""

    def test_a_store_one_version_behind_is_migrated_at_start(
        self, cli_runner: CliRunner, test_config: Config, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A deploy ships a migration and restarts the supervisor: the store is at head once it has started."""
        config = _staging(test_config, monkeypatch, "staging")
        db_path = config.indexer.db_path
        assert db_path is not None
        head = _library_one_behind(db_path, monkeypatch)
        assert _user_version(db_path) == head - 1

        result = _invoke(cli_runner, config, [])

        assert result.exit_code == 0, result.output
        assert _user_version(db_path) == head

    def test_the_vertical_trailers_are_looked_for_in_the_library(
        self, cli_runner: CliRunner, test_config: Config, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """At each start, those the library holds are said."""
        config = _staging(test_config, monkeypatch, "staging")
        read: list[Path | None] = []
        monkeypatch.setattr("personalscraper.commands.supervise.log_vertical_trailers", read.append)

        result = _invoke(cli_runner, config, [])

        assert result.exit_code == 0, result.output
        assert read == [config.indexer.db_path]

    def test_a_store_newer_than_the_code_refuses_the_boot(
        self, cli_runner: CliRunner, test_config: Config, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An older code never serves nor writes a store a newer one migrated: no lease, the store untouched."""
        config = _staging(test_config, monkeypatch, "staging")
        db_path = config.indexer.db_path
        assert db_path is not None
        db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(db_path)
        conn.execute("PRAGMA user_version = 9999")
        conn.close()
        leases: list[Lease | None] = []

        result = _invoke(cli_runner, config, leases)

        assert result.exit_code == supervise_command.LIBRARY_REFUSED_EXIT
        assert leases == []
        assert _user_version(db_path) == 9999

    def test_a_refused_boot_tells_the_admins_in_the_app(
        self, cli_runner: CliRunner, test_config: Config, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """PM2 leaves the app stopped, so the log is no signal: every Admin finds a notice, no one else does."""
        config = _staging(test_config, monkeypatch, "staging")
        db_path = config.indexer.db_path
        assert db_path is not None
        db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(db_path)
        conn.execute("PRAGMA user_version = 9999")
        conn.close()
        app_db = config.paths.data_dir / "app-staging.db"
        store = AppStore(app_db)
        try:
            store.accounts.insert_account(_account("account-admin", "admin"))
            store.accounts.insert_account(_account("account-member", "household"))
        finally:
            store.close()

        result = _invoke(cli_runner, config, [])

        assert result.exit_code == supervise_command.LIBRARY_REFUSED_EXIT
        store = AppStore(app_db)
        try:
            admin_notices = store.notices.notices_of("account-admin", limit=10)
            assert [(row.code, dict(row.params)) for row in admin_notices] == [(BOOT_REFUSED_CODE, {})]
            assert store.notices.notices_of("account-member", limit=10) == []
        finally:
            store.close()

    def test_a_refused_boot_pushes_the_admins_devices_that_kept_the_switch_on(
        self, cli_runner: CliRunner, test_config: Config, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """No one reads the log of a stopped app: the push reaches an Admin's devices, in the Admin's language."""
        config = _staging(test_config, monkeypatch, "staging")
        db_path = config.indexer.db_path
        assert db_path is not None
        db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(db_path)
        conn.execute("PRAGMA user_version = 9999")
        conn.close()
        store = AppStore(config.paths.data_dir / "app-staging.db")
        try:
            store.accounts.insert_account(dataclasses.replace(_account("account-admin", "admin"), language=Language.EN))
            store.accounts.insert_account(_account("account-silent", "admin"))
            store.accounts.insert_account(_account("account-member", "household"))
            for account_id in ("account-admin", "account-silent", "account-member"):
                store.push.upsert(
                    account_id=account_id, token=f"token-{account_id}", platform="desktop", user_agent=None, now=1.0
                )
            store.preferences.set_enabled("account-silent", SUPERVISOR_DOWN_NOTIFICATION_TYPE, enabled=False, now=1.0)
        finally:
            store.close()
        sent: list[tuple[str, PushMessage]] = []

        class _Sender:
            def send(self, token: str, message: PushMessage, *, validate_only: bool = False) -> PushResult:
                sent.append((token, message))
                return PushResult(PushOutcome.DELIVERED)

        monkeypatch.setattr(
            supervise_command,
            "build_push_channel",
            lambda subscriptions, _file: PushDispatcher(_Sender(), subscriptions),
        )

        result = _invoke(cli_runner, config, [])

        assert result.exit_code == supervise_command.LIBRARY_REFUSED_EXIT
        assert [(token, message.code, message.link, message.language) for token, message in sent] == [
            ("token-account-admin", "system.supervisor_down", "/system", "en")
        ]
        # The web's lease watch sees the same outage a moment later: it must not push it a second time.
        assert push_memory_of(config).recall(component_entry("supervisor")) is True

    def test_a_refused_boot_pushes_every_holder_of_system_view_once(
        self, cli_runner: CliRunner, test_config: Config, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A role holding ``system.view`` is pushed like the Admins, the notice stays theirs, and nothing follows."""
        config = _staging(test_config, monkeypatch, "staging")
        db_path = config.indexer.db_path
        assert db_path is not None
        db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(db_path)
        conn.execute("PRAGMA user_version = 9999")
        conn.close()
        store = AppStore(config.paths.data_dir / "app-staging.db")
        try:
            rights = frozenset({Right.SYSTEM_VIEW})
            store.roles.insert_role(
                Role(id=RoleId("role-watcher"), name="watcher", kind=RoleKind.ORDINARY, rights=rights), now=1.0
            )
            store.accounts.insert_account(_account("account-watcher", "role-watcher"))
            store.push.upsert(
                account_id="account-watcher", token="token-watcher", platform="desktop", user_agent=None, now=1.0
            )
        finally:
            store.close()
        sent: list[str] = []

        class _Sender:
            def send(self, token: str, message: PushMessage, *, validate_only: bool = False) -> PushResult:
                sent.append(token)
                return PushResult(PushOutcome.DELIVERED)

        monkeypatch.setattr(
            supervise_command,
            "build_push_channel",
            lambda subscriptions, _file: PushDispatcher(_Sender(), subscriptions),
        )

        result = _invoke(cli_runner, config, [])

        assert result.exit_code == supervise_command.LIBRARY_REFUSED_EXIT
        assert sent == ["token-watcher"]
        # What the web's lease watch announces next, through the relay every process builds.
        store = AppStore(config.paths.data_dir / "app-staging.db")
        try:
            assert store.notices.notices_of("account-watcher", limit=10) == []
            bus = EventBus()
            relay = PushRelay(
                AppStoreAccounts(store),
                AppStoreSwitches(store),
                PushDispatcher(_Sender(), store.push),
                memory=push_memory_of(config),
                defer=lambda send: send(),
            )
            relay.subscribe(bus)
            bus.emit(
                ServiceStateChanged(
                    component="supervisor", kind=ComponentKind.SERVICE, state=ServiceState.OFFLINE, since=1.0
                )
            )
        finally:
            store.close()
        assert sent == ["token-watcher"]

    def test_a_push_channel_that_cannot_be_built_still_leaves_every_admin_their_notice(
        self, cli_runner: CliRunner, test_config: Config, monkeypatch: pytest.MonkeyPatch, logged_events: LoggedEvents
    ) -> None:
        """The in-app notice never depends on FCM: a push channel that fails to build costs nothing but the push."""
        config = _staging(test_config, monkeypatch, "staging")
        app_db = _refused_library_and_admins(config)

        def cannot_be_built(_subscriptions: object, _file: str) -> object:
            raise RuntimeError("the push channel cannot be built")

        monkeypatch.setattr(supervise_command, "build_push_channel", cannot_be_built)

        with logged_events() as logs:
            result = _invoke(cli_runner, config, [])

        assert result.exit_code == supervise_command.LIBRARY_REFUSED_EXIT
        store = AppStore(app_db)
        try:
            assert [row.code for row in store.notices.notices_of("account-admin", limit=10)] == [BOOT_REFUSED_CODE]
            assert [row.code for row in store.notices.notices_of("account-second", limit=10)] == [BOOT_REFUSED_CODE]
        finally:
            store.close()
        events = [entry["event"] for entry in logs]
        assert "system_notice.boot_refused_push_failed" in events
        assert "system_notice.boot_refused_not_written" not in events

    def test_an_unreachable_fcm_does_not_hold_the_refused_exit(
        self, cli_runner: CliRunner, test_config: Config, monkeypatch: pytest.MonkeyPatch, logged_events: LoggedEvents
    ) -> None:
        """A push that hangs is given up on after the deadline: exit 78 comes at once, the notices are written."""
        config = _staging(test_config, monkeypatch, "staging")
        app_db = _refused_library_and_admins(config)
        store = AppStore(app_db)
        try:
            for account_id in ("account-admin", "account-second"):
                store.push.upsert(
                    account_id=account_id, token=f"token-{account_id}", platform="desktop", user_agent=None, now=1.0
                )
        finally:
            store.close()
        release = threading.Event()

        class _HangingSender:
            def send(self, token: str, message: PushMessage, *, validate_only: bool = False) -> PushResult:
                release.wait(timeout=3)
                return PushResult(PushOutcome.UNREACHABLE)

        monkeypatch.setattr(system_notice, "PUSH_DEADLINE_SECONDS", 0.2)
        monkeypatch.setattr(
            supervise_command,
            "build_push_channel",
            lambda subscriptions, _file: PushDispatcher(_HangingSender(), subscriptions),
        )

        started = time.monotonic()
        try:
            with logged_events() as logs:
                result = _invoke(cli_runner, config, [])
            elapsed = time.monotonic() - started
        finally:
            release.set()

        assert result.exit_code == supervise_command.LIBRARY_REFUSED_EXIT
        assert elapsed < 2.0, f"the exit waited {elapsed:.1f}s for a push"
        assert "system_notice.boot_refused_push_timed_out" in [entry["event"] for entry in logs]
        store = AppStore(app_db)
        try:
            assert [row.code for row in store.notices.notices_of("account-second", limit=10)] == [BOOT_REFUSED_CODE]
        finally:
            store.close()

    @pytest.mark.parametrize("breakage", ["invalid_bytes", "store_cannot_be_built"])
    def test_an_unusable_app_db_still_exits_with_the_refused_code(
        self,
        cli_runner: CliRunner,
        test_config: Config,
        monkeypatch: pytest.MonkeyPatch,
        logged_events: LoggedEvents,
        breakage: str,
    ) -> None:
        """The notice is a courtesy: an ``app.db`` it cannot use is logged, and the exit code stays the refused one."""
        config = _staging(test_config, monkeypatch, "staging")
        db_path = config.indexer.db_path
        assert db_path is not None
        db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(db_path)
        conn.execute("PRAGMA user_version = 9999")
        conn.close()
        if breakage == "invalid_bytes":
            (config.paths.data_dir / "app-staging.db").write_bytes(b"this is not a sqlite database" * 100)
        else:

            def cannot_be_built(_config: Config) -> AppStore:
                raise OSError("the data directory cannot be read")

            monkeypatch.setattr(supervise_command, "build_app_store", cannot_be_built)

        with logged_events() as logs:
            result = _invoke(cli_runner, config, [])

        assert result.exit_code == supervise_command.LIBRARY_REFUSED_EXIT
        events = [entry["event"] for entry in logs]
        assert "supervisor.library_migration_failed" in events
        assert "system_notice.boot_refused_not_written" in events

    def test_a_failed_script_exits_with_the_code_pm2_does_not_restart(
        self, cli_runner: CliRunner, test_config: Config, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A script that fails does not heal by restarting: its exit code is the one PM2 is told to leave stopped."""
        config = _staging(test_config, monkeypatch, "staging")
        db_path = config.indexer.db_path
        assert db_path is not None
        head = _library_one_behind(db_path, monkeypatch)
        broken_dir = db_path.parent / "library-migrations-behind"
        (broken_dir / f"{head:03d}_broken.sql").write_text(
            f"BEGIN TRANSACTION;\nINSERT INTO no_such_table VALUES (1);\nPRAGMA user_version = {head};\nCOMMIT;\n",
            encoding="utf-8",
        )
        monkeypatch.setattr(indexer_db, "MIGRATIONS_DIR", broken_dir)
        leases: list[Lease | None] = []

        result = _invoke(cli_runner, config, leases)

        assert result.exit_code == supervise_command.LIBRARY_REFUSED_EXIT
        assert leases == []
        assert _user_version(db_path) == head - 1

    def test_a_quarantined_acquire_store_refuses_the_boot_and_tells_the_admins(
        self, cli_runner: CliRunner, test_config: Config, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A quarantine file beside acquire.db: no lease, every Admin told, and no acquire store created (row 696).

        Design: docs/reference/storage.md#acquire-store-quarantine
        Contract: The supervisor exits 78 and writes the boot-refused notice while a quarantine file sits
        beside acquire.db.
        """
        config = _staging(test_config, monkeypatch, "staging")
        acquire_db = config.acquire.db_path
        assert acquire_db is not None
        acquire_db.parent.mkdir(parents=True, exist_ok=True)
        (acquire_db.parent / f"{acquire_db.name}.corrupt-1700000000").write_bytes(b"the corrupt store, moved aside")
        app_db = config.paths.data_dir / "app-staging.db"
        store = AppStore(app_db)
        try:
            store.accounts.insert_account(_account("account-admin", "admin"))
        finally:
            store.close()
        leases: list[Lease | None] = []

        result = _invoke(cli_runner, config, leases)

        assert result.exit_code == supervise_command.LIBRARY_REFUSED_EXIT
        assert leases == []
        assert not acquire_db.exists()
        store = AppStore(app_db)
        try:
            notices = store.notices.notices_of("account-admin", limit=10)
            assert [row.code for row in notices] == [BOOT_REFUSED_CODE]
        finally:
            store.close()

    @pytest.mark.skipif(os.geteuid() == 0, reason="root reads every directory")
    def test_an_acquire_folder_that_cannot_be_listed_refuses_the_boot_and_tells_the_admins(
        self, cli_runner: CliRunner, test_config: Config, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The folder of acquire.db cannot be listed: no lease, every Admin told, no store created (row 696, a1 #1).

        Design: docs/reference/storage.md#acquire-store-quarantine
        Contract: The supervisor exits 78 and writes the boot-refused notice while the folder of
        acquire.db cannot be listed: it cannot tell whether a quarantine file lies there.
        """
        config = _staging(test_config, monkeypatch, "staging")
        folder = config.paths.data_dir / "acquire"
        folder.mkdir()
        acquire_db = folder / "acquire-staging.db"
        config = config.model_copy(update={"acquire": config.acquire.model_copy(update={"db_path": acquire_db})})
        (folder / f"{acquire_db.name}.corrupt-1700000000").write_bytes(b"the corrupt store, moved aside")
        app_db = config.paths.data_dir / "app-staging.db"
        store = AppStore(app_db)
        try:
            store.accounts.insert_account(_account("account-admin", "admin"))
        finally:
            store.close()
        leases: list[Lease | None] = []

        folder.chmod(0o300)
        try:
            result = _invoke(cli_runner, config, leases)
        finally:
            folder.chmod(0o700)

        assert result.exit_code == supervise_command.LIBRARY_REFUSED_EXIT
        assert leases == []
        assert not acquire_db.exists()
        assert str(folder) in result.output
        store = AppStore(app_db)
        try:
            notices = store.notices.notices_of("account-admin", limit=10)
            assert [row.code for row in notices] == [BOOT_REFUSED_CODE]
        finally:
            store.close()

    def test_a_store_that_cannot_be_migrated_refuses_the_boot(
        self, cli_runner: CliRunner, test_config: Config, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The indexer's lock held past the wait: the supervisor does not run on a stale schema."""
        monkeypatch.setattr(indexer_db, "_MIGRATION_LOCK_TIMEOUT_S", 0.2)
        config = _staging(test_config, monkeypatch, "staging")
        db_path = config.indexer.db_path
        assert db_path is not None
        head = _library_one_behind(db_path, monkeypatch)
        leases: list[Lease | None] = []

        with db_lock(db_path):
            result = _invoke(cli_runner, config, leases)

        assert result.exit_code == 1
        assert leases == []
        assert _user_version(db_path) == head - 1


class TestTheVanishedTunnels:
    """The supervisor's closure of the tunnels whose torrent left the client reads the writer of its own store."""

    def test_a_tunnel_is_left_while_a_run_is_admitted_and_closed_once_it_settles(
        self, tmp_path: Path, test_config: Config
    ) -> None:
        """An admitted run, no lock file: the tunnel stays; the run settled, the same port closes it."""
        test_config.paths.data_dir.mkdir(parents=True, exist_ok=True)
        store = AppStore(tmp_path / "app.db")
        try:
            store.tunnels.save(Tunnel(id=TunnelId("tunnel-1"), created_at=900, updated_at=900, info_hash="a" * 40))
            run = RunRequest.ask(RunKind.PIPELINE, RunTrigger.WEB, RunOptions(), AccountId("account-a"), time.time())
            store.runs.insert(run)
            run.admit(None, time.time())
            assert store.runs.save(run)
            services: Any = SimpleNamespace(app_store=store)
            vanished = supervise_command.vanished_tunnels(services, test_config, EventBus())

            assert vanished.torrent_removed("a" * 40, owned=False) is True
            left = store.tunnels.get(TunnelId("tunnel-1"))
            assert left is not None and left.state is TunnelState.QUEUED

            run.settle(Settlement.SUCCESS, time.time())
            assert store.runs.save(run)

            assert vanished.torrent_removed("a" * 40, owned=False) is False
            closed = store.tunnels.get(TunnelId("tunnel-1"))
            assert closed is not None and closed.state is TunnelState.CLOSED
        finally:
            store.close()


class TestWedged:
    """A loop that gave up ends the process non-zero, so PM2 restarts it."""

    def test_a_wedged_loop_exits_1(self, cli_runner: CliRunner, test_config: Config) -> None:
        """``SupervisorWedged`` from the loop: exit code 1, a clean exit rather than a traceback."""
        result = _invoke(cli_runner, test_config, [], wedged=True)

        assert result.exit_code == 1
        assert not isinstance(result.exception, SupervisorWedged)


class TestWatchHelpers:
    """The watcher half over ``personalscraper watch``'s own helpers."""

    def test_poll_carries_the_deferral_snapshot_between_cycles(self, test_config: Config) -> None:
        """Each poll hands the previous cycle's deferred snapshot to the watch poll."""
        helpers = supervise_command.WatchHelpers(test_config, MagicMock(), None, event_bus=EventBus())
        snapshots: list[dict[str, str]] = []

        def poll(*args: object) -> tuple[None, dict[str, str]]:
            snapshots.append(dict(args[-1]))  # type: ignore[call-overload]
            return None, {"hash": "ratio"}

        with patch("personalscraper.commands.supervise.watching._poll", side_effect=poll):
            assert helpers.poll() is None
            helpers.poll()

        assert snapshots == [{}, {"hash": "ratio"}]

    def test_a_followed_space_deferral_is_alerted_from_the_cycle(self, test_config: Config) -> None:
        """A polled cycle hands its deferral snapshot, the store and the config to the alert pass."""
        info_hash = "9a7768ead1e5" + "0" * 28
        inp = WatcherInput(
            now=0.0,
            completed_hashes=frozenset({info_hash}),
            ingested_hashes=frozenset(),
            triage_skipped_hashes=frozenset(),
            sentinel_present=False,
            pipeline_lock_held=False,
            deferred_hashes=frozenset({info_hash}),
        )
        store, bus, client = MagicMock(), MagicMock(), MagicMock()
        helpers = supervise_command.WatchHelpers(test_config, client, store, event_bus=bus)

        with (
            patch(
                "personalscraper.commands.supervise.watching._poll",
                return_value=(inp, {info_hash: "insufficient_space"}),
            ),
            patch("personalscraper.commands.supervise.watching._alert_followed_space_deferrals") as alert,
        ):
            assert helpers.poll() is inp
            assert helpers.poll() is inp

        assert alert.call_count == 2
        for call in alert.call_args_list:
            assert call.args[0] == {info_hash: "insufficient_space"}
            assert call.kwargs["store"] is store
            assert call.kwargs["event_bus"] is bus
            assert call.kwargs["torrent_client"] is client
            assert call.kwargs["config"] is test_config
            # The alert is armed by the staging ingest dir: ``None`` would silence it at its first line.
            assert call.kwargs["ingest_dir"] is not None
            assert call.kwargs["ingest_dir"] == helpers._deferral_ingest_dir
        # One memo for the watcher's whole life: a fresh set per poll would announce the torrent on every pass.
        first, second = (call.kwargs["alerted"] for call in alert.call_args_list)
        assert first is second is helpers._space_alerted
        # And one mark of the unreadable failures told: a fresh set per poll would tell the same failure every pass.
        told_first, told_second = (call.kwargs["told_unreadable"] for call in alert.call_args_list)
        assert told_first is told_second is helpers._space_unread_told

    def test_a_skipped_cycle_alerts_nothing(self, test_config: Config) -> None:
        """A cycle the poll gave up (no input) does not announce a deferral it did not read."""
        helpers = supervise_command.WatchHelpers(test_config, MagicMock(), MagicMock(), event_bus=EventBus())

        with (
            patch(
                "personalscraper.commands.supervise.watching._poll", return_value=(None, {"h": "insufficient_space"})
            ),
            patch("personalscraper.commands.supervise.watching._alert_followed_space_deferrals") as alert,
        ):
            assert helpers.poll() is None

        alert.assert_not_called()

    def test_a_completion_not_taken_is_asked_again_and_one_taken_is_not(self, test_config: Config) -> None:
        """An ask that fails leaves its hash to the next cycle; a hash asked stays dispatched."""
        asked: list[str] = []

        def ask(info_hash: str) -> None:
            if info_hash == "bad":
                raise RuntimeError("app.db is locked")
            asked.append(info_hash)

        helpers = supervise_command.WatchHelpers(test_config, MagicMock(), None, event_bus=EventBus(), ask=ask)
        dispatched = frozenset({"bad", "good"})
        out = WatcherOutput(
            decision=WatcherDecision.FIRE_CROSS_SEED, new_state=WatcherState(), cross_seed_hashes=["bad", "good"]
        )

        state = helpers.cross_seed(out, WatcherState(cross_seed_dispatched=dispatched))

        assert asked == ["good"]
        assert state.cross_seed_dispatched == frozenset({"good"})

    def test_no_completion_is_asked_while_cross_seed_is_off(self, test_config: Config) -> None:
        """Row 816: with the engine off no request is queued, and the hashes stay dispatched."""
        asked: list[str] = []
        on = [False]
        helpers = supervise_command.WatchHelpers(
            test_config, MagicMock(), None, event_bus=EventBus(), ask=asked.append, cross_seed_on=lambda: on[0]
        )
        out = WatcherOutput(decision=WatcherDecision.FIRE_CROSS_SEED, new_state=WatcherState(), cross_seed_hashes=["h"])
        dispatched = WatcherState(cross_seed_dispatched=frozenset({"h"}))

        off = helpers.cross_seed(out, dispatched)
        on[0] = True
        helpers.cross_seed(out, dispatched)

        assert off.cross_seed_dispatched == frozenset({"h"})
        assert asked == ["h"]

    def test_a_completion_refused_three_times_is_given_up(self, test_config: Config) -> None:
        """As the watch daemon does: a hash asked for ever would keep the run's trigger from ever being read."""

        def ask(info_hash: str) -> None:
            raise RuntimeError("refused")

        helpers = supervise_command.WatchHelpers(test_config, MagicMock(), None, event_bus=EventBus(), ask=ask)
        out = WatcherOutput(decision=WatcherDecision.FIRE_CROSS_SEED, new_state=WatcherState(), cross_seed_hashes=["h"])

        kept = [
            helpers.cross_seed(out, WatcherState(cross_seed_dispatched=frozenset({"h"}))).cross_seed_dispatched
            for _ in range(3)
        ]

        assert kept == [frozenset(), frozenset(), frozenset({"h"})]

    def test_the_state_goes_to_the_acquire_store(self, test_config: Config) -> None:
        """A success is written to the acquire store; without one it is a no-op."""
        store = MagicMock()
        helpers = supervise_command.WatchHelpers(test_config, MagicMock(), store, event_bus=EventBus())
        helpers.record_success(7.0)

        store.watch.set_last_successful_run_at.assert_called_once_with(7.0)

        bare = supervise_command.WatchHelpers(test_config, MagicMock(), None, event_bus=EventBus())
        bare.record_success(1.0)


class _Completed:
    """A watcher half whose every poll sees one completed torrent, over the command's own cross-seed seam."""

    def __init__(self, helpers: supervise_command.WatchHelpers) -> None:
        """Keep the real seam.

        Args:
            helpers: The command's watcher half.
        """
        self.cross_seed = helpers.cross_seed

    def restore(self, state: WatcherState) -> None:
        """Nothing was stored."""

    def poll(self) -> WatcherInput:
        """See the same completion again."""
        return WatcherInput(
            now=1000.0,
            completed_hashes=frozenset({"AB" * 20}),
            ingested_hashes=frozenset(),
            triage_skipped_hashes=frozenset(),
            sentinel_present=False,
            pipeline_lock_held=False,
        )

    def record_success(self, now: float) -> None:
        """No run succeeds here."""


class TestCompletions:
    """A completion is asked of the queue: the supervisor's loop starts no process for it."""

    @pytest.fixture
    def services(self, test_config: Config) -> Iterator[Any]:
        """The command's services over a fresh ``app.db``.

        Args:
            test_config: The synthetic configuration.

        Yields:
            The services, closed afterwards.
        """
        test_config.paths.data_dir.mkdir(parents=True, exist_ok=True)
        built = build_app_services(test_config, MagicMock(fcm_service_account_file=None), event_bus=EventBus())
        try:
            yield built
        finally:
            built.close()

    def test_a_run_is_admitted_while_the_check_lasts_and_the_completion_is_asked_once(
        self, test_config: Config, services: Any
    ) -> None:
        """The check's worker never ends; the loop goes on, and each later poll asks nothing."""
        config = test_config.model_copy(update={"watch": test_config.watch.model_copy(update={"enabled": True})})
        helpers = supervise_command.WatchHelpers(
            config, MagicMock(), None, event_bus=EventBus(), ask=supervise_command.completion_ask(services)
        )
        launcher = FakeWorkerLauncher()
        supervisor = Supervisor.from_services(services, config, launcher, watcher=_Completed(helpers))

        with patch("subprocess.run") as child, patch("subprocess.Popen") as spawned:
            supervisor.tick_admission()
            supervisor.tick_watcher()
            supervisor.tick_admission()
            supervisor.tick_watcher()
            supervisor.tick_watcher()
            run = services.runs.ask_run(
                services.credentials.system_actor(), trigger=RunTrigger.WEB, options=RunOptions()
            )
            supervisor.tick_admission()

        child.assert_not_called()
        spawned.assert_not_called()
        checks = [services.runs.request(uid) for uid in launcher.started]
        assert [request.kind for request in checks if request is not None] == [RunKind.CROSS_SEED, RunKind.PIPELINE]
        assert launcher.started[-1] == run.uid
        first = checks[0]
        assert first is not None
        assert first.cross_seed_job == CrossSeedJob("ab" * 20, None, False)
        assert first.trigger is RunTrigger.COMPLETION
        assert services.app_store.runs.queued() == ()


class TestTheQuotaRead:
    """What the supervisor reads of the day's searches, over ``acquire.db``."""

    def test_it_reads_spent_until_the_next_day(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """The quota is the local calendar day's."""
        store = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
        try:
            assert not store.cross_seed.claim_search(1, 0, time.time()).spent
            spent = supervise_command.quota_spent(MagicMock(store=store), 1)
            assert spent()

            class _Tomorrow(date):
                @classmethod
                def today(cls) -> date:
                    return date.today() + timedelta(days=1)

            monkeypatch.setattr("personalscraper.acquire._cross_seed_store.date", _Tomorrow)
            assert not spent()
        finally:
            store.close()

    def test_a_store_that_cannot_be_read_holds_nothing(self) -> None:
        """The worker's own claim is what bounds the searches."""
        store = MagicMock()
        store.cross_seed.daily_searches_remaining.side_effect = sqlite3.OperationalError("locked")

        assert supervise_command.quota_spent(MagicMock(store=store), 1)() is False
        assert supervise_command.quota_spent(MagicMock(store=None), 1)() is False


def _supervise_and(
    cli_runner: CliRunner,
    config: Config,
    acquire_db: Path,
    drive: Callable[[Supervisor, ConcreteAcquireStore, FakeWorkerLauncher], None],
    *,
    event_bus: EventBus | None = None,
) -> None:
    """Run ``supervise`` and, in place of its loop, drive the supervisor it built.

    Args:
        cli_runner: The runner.
        config: The configuration the CLI loads.
        acquire_db: Where the environment's ``acquire.db`` is made.
        drive: Given the supervisor the command built, its acquisition store and its launcher.
        event_bus: The application context's bus; a fresh one when omitted.
    """
    store = build_acquire_store(AcquireConfig(db_path=acquire_db))
    client = MagicMock()
    client.get_completed.return_value = [_source_item()]
    context = MagicMock(event_bus=event_bus or EventBus(), acquire=MagicMock(store=store), torrent_client=client)
    launcher = FakeWorkerLauncher()

    def driven(self: Supervisor, should_stop: object, sleep: object = None) -> None:
        drive(self, store, launcher)
        self.stop()

    try:
        with (
            patch(_PATCH_RESOLVE_PATH, return_value=config.paths.data_dir / "fake.json5"),
            patch(_PATCH_LOAD_CONFIG, return_value=config),
            patch("personalscraper.cli.configure_logging"),
            patch("personalscraper.commands.supervise.build_app_context", return_value=context),
            patch("personalscraper.commands.supervise.build_redis_publisher", return_value=None),
            patch("personalscraper.commands.supervise.signal.signal"),
            patch("personalscraper.commands.supervise.ProcessWorkerLauncher", return_value=launcher),
            patch.object(Supervisor, "run", driven),
        ):
            result = cli_runner.invoke(cli_app, ["supervise"])
    finally:
        store.close()
    assert result.exit_code == 0, result.output


class TestTheCrossSeedWiring:
    """What ``supervise`` hands the supervisor it builds for the cross-seed lane."""

    def test_a_completion_the_booted_watcher_sees_is_asked_of_the_queue(
        self, cli_runner: CliRunner, test_config: Config, tmp_path: Path
    ) -> None:
        """One poll of the command's own watcher half leaves a completion's request in ``app.db``."""
        config = test_config.model_copy(
            update={
                "watch": test_config.watch.model_copy(update={"enabled": True}),
                "cross_seed": test_config.cross_seed.model_copy(update={"enabled": True}),
            }
        )
        asked: list[tuple[RunTrigger, CrossSeedJob]] = []

        def drive(supervisor: Supervisor, store: ConcreteAcquireStore, launcher: FakeWorkerLauncher) -> None:
            supervisor.tick_admission()
            supervisor.tick_watcher()
            asked.extend((r.trigger, r.cross_seed_job) for r in supervisor._store.runs.queued(Lane.CROSS_SEED))

        _supervise_and(cli_runner, config, tmp_path / "acquire.db", drive)

        assert asked == [(RunTrigger.COMPLETION, CrossSeedJob(_SOURCE_HASH, None, False))]

    def test_the_booted_watcher_alerts_on_the_application_contexts_bus(
        self, cli_runner: CliRunner, test_config: Config, tmp_path: Path
    ) -> None:
        """The bus the push relay listens on is the one the command's watcher half puts its alert on."""
        config = test_config.model_copy(update={"watch": test_config.watch.model_copy(update={"enabled": True})})
        context_bus = EventBus()
        buses: list[object] = []

        def drive(supervisor: Supervisor, store: ConcreteAcquireStore, launcher: FakeWorkerLauncher) -> None:
            supervisor.tick_admission()
            with patch("personalscraper.app.supervisor.watching._alert_followed_space_deferrals") as alert:
                supervisor.tick_watcher()
            buses.extend(call.kwargs["event_bus"] for call in alert.call_args_list)

        _supervise_and(cli_runner, config, tmp_path / "acquire.db", drive, event_bus=context_bus)

        assert len(buses) == 1
        assert buses[0] is context_bus

    def test_the_booted_supervisor_holds_the_lane_while_the_quota_is_spent(
        self, cli_runner: CliRunner, test_config: Config, tmp_path: Path
    ) -> None:
        """The day's one search taken in ``acquire.db``: the queued check starts no worker."""
        config = test_config.model_copy(
            update={"cross_seed": test_config.cross_seed.model_copy(update={"max_searches_per_day": 1})}
        )
        started: list[RunUid] = []
        waiting: list[WaitReason | None] = []

        def drive(supervisor: Supervisor, store: ConcreteAcquireStore, launcher: FakeWorkerLauncher) -> None:
            assert not store.cross_seed.claim_search(1, 0, time.time()).spent
            supervisor._runs.ask_cross_seed(
                supervisor._system_actor(), CrossSeedJob(_SOURCE_HASH, None, False), trigger=RunTrigger.COMPLETION
            )
            supervisor.tick_admission()
            started.extend(launcher.started)
            waiting.extend(r.wait_reason for r in supervisor._store.runs.queued(Lane.CROSS_SEED))

        _supervise_and(cli_runner, config, tmp_path / "acquire.db", drive)

        assert started == []
        assert waiting == [WaitReason.QUOTA_SPENT]


class TestCatalogue:
    """Every line the command prints exists in both languages."""

    @pytest.mark.parametrize(
        "key", ["help", "started", "no_client", "stopped", "library_unavailable", "library_refused"]
    )
    def test_the_lines_exist_in_both_languages(self, key: str) -> None:
        """English and French differ, and neither is the key itself."""
        english = t(f"cli_core.supervise.{key}", language=Language.EN, pid=1, error="x")
        french = t(f"cli_core.supervise.{key}", language=Language.FR, pid=1, error="x")

        assert english != french
        assert f"cli_core.supervise.{key}" not in (english, french)


class TestDisabledActiveClient:
    """A disabled active client: the supervisor boots, takes the lease and runs without its watcher."""

    def test_the_supervisor_takes_the_lease_without_a_watcher(
        self, cli_runner: CliRunner, test_config: Config, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The boot does not die on the disabled client, holds the lease and builds no watcher half."""
        from personalscraper.conf.models.api_config import TorrentClientEntry, TorrentConfig

        config = _staging(test_config, monkeypatch, "staging")
        config = config.model_copy(
            update={
                "watch": config.watch.model_copy(update={"enabled": True}),
                "torrent": TorrentConfig(
                    active="qbittorrent",
                    clients={"qbittorrent": TorrentClientEntry(enabled=False)},
                ),
            }
        )
        leases: list[Lease | None] = []
        watchers: list[object] = []
        real_from_services = Supervisor.from_services.__func__  # type: ignore[attr-defined]

        def spy(
            cls: type[Supervisor],
            services: object,
            cfg: Config,
            launcher: object,
            *,
            watcher: object,
            torrent_client: object = None,
        ) -> Supervisor:
            watchers.append(watcher)
            return real_from_services(cls, services, cfg, launcher, watcher=watcher, torrent_client=torrent_client)

        def one_tick(self: Supervisor, should_stop: object, sleep: object = None) -> None:
            self.tick_admission()
            leases.append(self._store.lease.read())
            self.stop()

        with (
            patch(_PATCH_RESOLVE_PATH, return_value=config.paths.data_dir / "fake.json5"),
            patch(_PATCH_LOAD_CONFIG, return_value=config),
            patch("personalscraper.cli.configure_logging"),
            patch("personalscraper.api.metadata.registry.ProviderRegistry"),
            patch("personalscraper.commands.supervise.build_redis_publisher", return_value=None),
            patch("personalscraper.commands.supervise.signal.signal"),
            patch.object(Supervisor, "from_services", classmethod(spy)),
            patch.object(Supervisor, "run", one_tick),
        ):
            result = cli_runner.invoke(cli_app, ["supervise"])

        assert result.exit_code == 0, result.output
        assert watchers == [None]
        assert leases and leases[0] is not None


class TestComponentLooks:
    """The booted supervisor looks at its site's services and dependencies, and announces on its bus."""

    def test_the_booted_supervisor_watches_this_site(
        self, cli_runner: CliRunner, test_config: Config, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """One tick of the booted command: preprod's other services and the five dependencies are judged."""
        config = _staging(test_config, monkeypatch, "staging")
        context = MagicMock(event_bus=EventBus(), acquire=None, torrent_client=None)
        announced: list[ServiceStateChanged] = []
        context.event_bus.subscribe(ServiceStateChanged, announced.append)
        running = [
            {"name": name, "pid": 12, "pm2_env": {"status": "online"}}
            for name in ("torrentmate-web-staging", "torrentmate-autodeploy")
        ]
        monkeypatch.setattr(components.subprocess, "run", lambda *args, **kwargs: MagicMock(stdout=json.dumps(running)))
        real_probes = supervise_command.dependency_probes
        monkeypatch.setattr(
            supervise_command,
            "dependency_probes",
            lambda *args, **kwargs: dict.fromkeys(real_probes(*args, **kwargs), lambda: True),
        )
        judged: list[tuple[str, str]] = []

        def one_tick(self: Supervisor, should_stop: object, sleep: object = None) -> None:
            self.tick_admission()
            self.tick_components()
            if self._components is not None:
                self._components.close()
            judged.extend((row.kind.value, row.id) for row in self._store.components.all())
            self.stop()

        with (
            patch(_PATCH_RESOLVE_PATH, return_value=config.paths.data_dir / "fake.json5"),
            patch(_PATCH_LOAD_CONFIG, return_value=config),
            patch("personalscraper.cli.configure_logging"),
            patch("personalscraper.commands.supervise.build_app_context", return_value=context),
            patch("personalscraper.commands.supervise.build_redis_publisher", return_value=None),
            patch("personalscraper.commands.supervise.signal.signal"),
            patch.object(Supervisor, "run", one_tick),
        ):
            result = cli_runner.invoke(cli_app, ["supervise"])

        assert result.exit_code == 0, result.output
        expected = [("dependency", name) for name in ("plex", "qbittorrent", "redis", "tmdb", "tvdb")]
        assert judged == [*expected, ("service", "autodeploy"), ("service", "web")]
        assert sorted(event.component for event in announced) == sorted(name for _, name in judged)


class TestLiftWatch:
    """With the tunnels on, the supervisor is built with the lift watch and the engine's probes."""

    def _boot(
        self, cli_runner: CliRunner, config: Config, during: Callable[[Supervisor], None] | None = None
    ) -> dict[str, object]:
        """Boot the command for one admission tick, and hand back what the supervisor was built with.

        Args:
            cli_runner: The CLI runner.
            config: The configuration the command loads.
            during: Run on the booted supervisor after its tick, its store still open.

        Returns:
            The keyword arguments ``from_services`` received.
        """
        built: dict[str, object] = {}
        real_from_services = Supervisor.from_services.__func__  # type: ignore[attr-defined]

        def spy(cls: type[Supervisor], services: object, cfg: Config, launcher: object, **kwargs: object) -> Supervisor:
            built.update(kwargs)
            return real_from_services(cls, services, cfg, launcher, **kwargs)

        def one_tick(self: Supervisor, should_stop: object, sleep: object = None) -> None:
            self.tick_admission()
            if during is not None:
                during(self)
            self.stop()

        with (
            patch(_PATCH_RESOLVE_PATH, return_value=config.paths.data_dir / "fake.json5"),
            patch(_PATCH_LOAD_CONFIG, return_value=config),
            patch("personalscraper.cli.configure_logging"),
            patch("personalscraper.api.metadata.registry.ProviderRegistry"),
            patch("personalscraper.commands.supervise.build_redis_publisher", return_value=None),
            patch("personalscraper.commands.supervise.signal.signal"),
            patch.object(Supervisor, "from_services", classmethod(spy)),
            patch.object(Supervisor, "run", one_tick),
        ):
            result = cli_runner.invoke(cli_app, ["supervise"])
        assert result.exit_code == 0, result.output
        return built

    def _config(self, test_config: Config, monkeypatch: pytest.MonkeyPatch, *, tunnels: bool) -> Config:
        """The staging config with the watcher off, no client to reach, and the tunnels on or off.

        Args:
            test_config: The synthetic configuration.
            monkeypatch: The test's monkeypatch.
            tunnels: ``pipeline.tunnels.enabled``.

        Returns:
            The configuration.
        """
        from personalscraper.conf.models.api_config import TorrentClientEntry, TorrentConfig
        from personalscraper.conf.models.pipeline import PipelineConfig, TunnelsConfig

        config = _staging(test_config, monkeypatch, "staging")
        return config.model_copy(
            update={
                "watch": config.watch.model_copy(update={"enabled": False}),
                "pipeline": PipelineConfig(tunnels=TunnelsConfig(enabled=tunnels)),
                "torrent": TorrentConfig(
                    active="qbittorrent", clients={"qbittorrent": TorrentClientEntry(enabled=False)}
                ),
            }
        )

    def test_the_tunnels_on_build_the_lift_watch_and_its_probes(
        self, cli_runner: CliRunner, test_config: Config, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The supervisor is handed the lift watch and the engine's probes."""
        from personalscraper.app.tunnels.lifts import LiftWatch
        from personalscraper.app.tunnels.probes import EngineLiftProbes

        built = self._boot(cli_runner, self._config(test_config, monkeypatch, tunnels=True))

        assert isinstance(built["lifts"], LiftWatch)
        assert isinstance(built["lift_probes"], EngineLiftProbes)

    def test_the_tunnels_on_end_what_removed_follows_still_ask(
        self, cli_runner: CliRunner, test_config: Config, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The loop is handed the follows' own look at the asks whose follow was removed."""
        from personalscraper.app.acquisition.follows import FollowService

        looks: list[str] = []
        with patch.object(FollowService, "end_left_asks", lambda _self: looks.append("looked")):
            self._boot(
                cli_runner,
                self._config(test_config, monkeypatch, tunnels=True),
                during=lambda supervisor: supervisor.tick_left_asks(),
            )

        assert looks == ["looked"]

    @pytest.mark.parametrize("tunnels", [True, False])
    def test_the_loop_settles_the_deletions_cut_short(
        self, cli_runner: CliRunner, test_config: Config, monkeypatch: pytest.MonkeyPatch, tunnels: bool
    ) -> None:
        """A deletion whose process died is looked at each watch cycle, the tunnels on or off."""
        from personalscraper.app.accounts.credentials import CredentialService
        from personalscraper.app.library.deleting import LibraryDeletion
        from personalscraper.app.store.begun_deletion_repository import BegunDeletionRepository

        looks: list[str] = []
        due: list[list[object]] = [[], [object()]]
        with (
            patch.object(LibraryDeletion, "settle_cut_short", lambda _self, actor: looks.append(actor.account_id)),
            patch.object(BegunDeletionRepository, "due", lambda _self, _now: due.pop(0)),
            patch.object(
                CredentialService, "system_actor", autospec=True, side_effect=CredentialService.system_actor
            ) as asked,
        ):

            def two_cycles(supervisor: Supervisor) -> None:
                before = asked.call_count
                supervisor.tick_left_asks()
                quiet.append(asked.call_count - before)
                supervisor.tick_left_asks()

            quiet: list[int] = []
            self._boot(cli_runner, self._config(test_config, monkeypatch, tunnels=tunnels), during=two_cycles)

        assert (len(looks), due) == (1, [])
        if not tunnels:
            assert quiet == [0], "nothing cut short: no actor is asked, whose absence would be a warning each cycle"

    def test_the_tunnels_on_tell_the_index_what_it_is_owed(
        self, cli_runner: CliRunner, test_config: Config, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The loop is handed what tells the index the corrections a scan kept from it."""
        told: list[Path] = []
        config = self._config(test_config, monkeypatch, tunnels=True)
        with patch(
            "personalscraper.commands.supervise.OwedIndex.tell", lambda self: told.append(self._config.paths.data_dir)
        ):
            self._boot(cli_runner, config, during=lambda supervisor: supervisor.tick_owed_index())

        assert told == [config.paths.data_dir]

    def test_the_lift_probes_read_the_engines_tracker_health(
        self, cli_runner: CliRunner, test_config: Config, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The supervisor's ``tracker_unreachable`` probe answers from ``tracker_health`` of its own ``acquire.db``."""
        from personalscraper.acquire.store import build_acquire_store
        from personalscraper.app.tunnels.model import BlockReason

        config = self._config(test_config, monkeypatch, tunnels=True)
        now = int(time.time())
        seed = build_acquire_store(config.acquire)
        try:
            seed.tracker_health.record_ok("c411", now)
            seed.tracker_health.record_failure("v3x", now, "timeout", answered=False)
        finally:
            seed.close()
        answers: dict[str, bool] = {}

        def during(supervisor: Supervisor) -> None:
            probes = supervisor._lift_probes
            assert probes is not None
            for tracker in ("c411", "v3x", "unknown"):
                answers[tracker] = probes.answering(BlockReason.TRACKER_UNREACHABLE, tracker)

        self._boot(cli_runner, config, during)

        assert answers == {"c411": True, "v3x": False, "unknown": False}

    def test_the_booted_supervisor_pushes_what_waits_for_a_hand(
        self, cli_runner: CliRunner, test_config: Config, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An item that stopped is read by the system's own cards and pushed through the relay, once settled."""
        from personalscraper.app.notifications.to_handle import SETTLE_S, WaitingItem
        from personalscraper.app.tunnels.read_model import CardReads

        config = self._config(test_config, monkeypatch, tunnels=True)
        seed = AppStore(config.app_db_path)
        try:
            role = Role(
                id=RoleId("r"),
                name="r",
                kind=RoleKind.ORDINARY,
                rights=frozenset({Right.ACQUISITION_TODO_VIEW, Right.ACQUISITION_PILOT_OWN}),
            )
            seed.roles.insert_role(role, now=1.0)
            seed.accounts.insert_account(_account("asker", "r"))
        finally:
            seed.close()
        waiting: list[WaitingItem] = []
        readers: list[RoleKind] = []

        def cards(self: object, actor: Actor) -> tuple[WaitingItem, ...]:
            readers.append(actor.role_kind)
            return tuple(waiting)

        monkeypatch.setattr(CardReads, "waiting_for_a_hand", cards)
        pushed: list[tuple[str, str]] = []

        def during(supervisor: Supervisor) -> None:
            now = time.time()
            monkeypatch.setattr(supervisor, "_clock", lambda: now)
            supervisor.tick_to_handle()
            waiting.append(WaitingItem("j1", "Orbit", "j1", now, frozenset({"asker"}), frozenset({"requeueJourney"})))
            now += SETTLE_S
            supervisor.tick_to_handle()

        def deliver(self: object, account_id: str, message: PushMessage) -> DispatchReport:
            pushed.append((account_id, message.code))
            return DispatchReport(delivered=1)

        monkeypatch.setattr(UnconfiguredPush, "notify_account", deliver)
        self._boot(cli_runner, config, during)

        assert set(readers) == {RoleKind.ADMIN}
        assert pushed == [("asker", "acquisition.to_handle")]

    def test_services_with_no_relay_build_no_push_watch(self, test_config: Config) -> None:
        """Without a relay there is nothing to push through: no watch, and no read of the cards."""
        services = MagicMock(push_relay=None)

        assert supervise_command.to_handle_watch(services, test_config) is None

    def test_the_tunnels_off_build_no_lift_watch(
        self, cli_runner: CliRunner, test_config: Config, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """With the tunnels off the supervisor is built as before: no lift watch, no probe."""
        built = self._boot(cli_runner, self._config(test_config, monkeypatch, tunnels=False))

        assert "lifts" not in built
        assert "lift_probes" not in built

    def test_the_booted_lift_watch_resumes_a_tunnel_its_cause_left(
        self, cli_runner: CliRunner, test_config: Config, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The watch the command wires resumes, as the system, a tunnel whose client answers again."""
        from personalscraper.app.supervisor.model import RequestState, TunnelAction
        from personalscraper.app.tunnels.lifts import LiftWatch, SpaceReading
        from personalscraper.app.tunnels.model import BlockReason, Tunnel, TunnelId, TunnelState

        class _ClientBack:
            """Probes where the client answers and nothing else is read."""

            def answering(self, reason: BlockReason, subject: str | None) -> bool:
                return reason is BlockReason.CLIENT_UNREACHABLE

            def mounted(self, volume: str) -> bool:
                return False

            def space(self) -> SpaceReading:
                return SpaceReading(staging_free_bytes=0)

            def ratios(self, hashes: frozenset[str]) -> dict[str, float]:
                return {}

            def ratio_floor(self, tracker: str | None) -> float | None:
                return None

        seen: dict[str, object] = {}

        def lift_one(supervisor: Supervisor) -> None:
            store = supervisor._store
            tunnel = Tunnel(id=TunnelId("tunnel-1"), created_at=900, updated_at=900, info_hash="a" * 40)
            tunnel.advance(Rung.INGEST, 900)
            tunnel.block(BlockReason.CLIENT_UNREACHABLE, {"client": "qbittorrent"}, 900)
            store.tunnels.save(tunnel)
            lifts = supervisor._lifts
            assert isinstance(lifts, LiftWatch)
            seen["resumed"] = lifts.tick(_ClientBack(), 1000)
            stored = store.tunnels.get(TunnelId("tunnel-1"))
            seen["state"] = stored.state if stored is not None else None
            seen["asks"] = [
                r.tunnel_job.action
                for r in store.runs.open_for_tunnel(TunnelId("tunnel-1"))
                if r.tunnel_job is not None and r.state is RequestState.QUEUED
            ]

        self._boot(cli_runner, self._config(test_config, monkeypatch, tunnels=True), lift_one)

        assert seen == {"resumed": ["tunnel-1"], "state": TunnelState.QUEUED, "asks": [TunnelAction.RESUME]}

    def test_the_booted_lift_watch_closes_a_hand_block_whose_torrent_left_the_client(
        self, cli_runner: CliRunner, test_config: Config, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """P25 D-2: a direct add's ingest ``step_error``, its torrent removed: the wired watch closes it."""
        from personalscraper.app.tunnels.lifts import LiftWatch, SpaceReading
        from personalscraper.app.tunnels.model import BlockReason, ClosureReason, Tunnel, TunnelId, TunnelState

        class _TorrentGone:
            """Probes where the client holds none of the torrents asked."""

            def answering(self, reason: BlockReason, subject: str | None) -> bool:
                return False

            def mounted(self, volume: str) -> bool:
                return False

            def space(self) -> SpaceReading:
                return SpaceReading(staging_free_bytes=0)

            def ratios(self, hashes: frozenset[str]) -> dict[str, float]:
                return {}

            def held(self, hashes: frozenset[str]) -> frozenset[str]:
                return frozenset()

            def ratio_floor(self, tracker: str | None) -> float | None:
                return None

        seen: dict[str, object] = {}

        def close_one(supervisor: Supervisor) -> None:
            store = supervisor._store
            tunnel = Tunnel(id=TunnelId("tunnel-1"), created_at=900, updated_at=900, info_hash="a" * 40)
            tunnel.advance(Rung.INGEST, 900)
            tunnel.block(BlockReason.STEP_ERROR, {"error": "ingest failed: transfer failed"}, 900)
            store.tunnels.save(tunnel)
            lifts = supervisor._lifts
            assert isinstance(lifts, LiftWatch)
            lifts.tick(_TorrentGone(), 1000)
            # A second read that does not list the torrent: one read is not its removal (row 928).
            lifts.tick(_TorrentGone(), 1060)
            stored = store.tunnels.get(TunnelId("tunnel-1"))
            assert stored is not None
            seen["state"] = stored.state
            seen["closure"] = stored.closure_reason

        self._boot(cli_runner, self._config(test_config, monkeypatch, tunnels=True), close_one)

        assert seen == {"state": TunnelState.CLOSED, "closure": ClosureReason.TORRENT_REMOVED}

    @pytest.mark.parametrize("rung", [Rung.PLEX, Rung.SCRAPE], ids=["on-plex", "on-a-sheet"])
    def test_the_booted_lift_watch_asks_a_waiting_tunnel(
        self, cli_runner: CliRunner, test_config: Config, monkeypatch: pytest.MonkeyPatch, rung: Rung
    ) -> None:
        """The watch the command wires asks, as the system, the run of a tunnel that waits inside its rung."""
        from personalscraper.app.supervisor.model import TunnelAction
        from personalscraper.app.tunnels.lifts import LiftWatch
        from personalscraper.app.tunnels.model import Tunnel, TunnelId

        asks: list[object] = []

        def tick_one(supervisor: Supervisor) -> None:
            store = supervisor._store
            tunnel = Tunnel(id=TunnelId("tunnel-1"), created_at=900, updated_at=900, info_hash="a" * 40)
            tunnel.advance(rung, 900)
            tunnel.wait(900)
            store.tunnels.save(tunnel)
            lifts = supervisor._lifts
            assert isinstance(lifts, LiftWatch)
            lifts.tick(object(), 1000)  # type: ignore[arg-type]  # nothing is blocked: nothing is probed
            asks.extend(
                r.tunnel_job.action
                for r in store.runs.open_for_tunnel(TunnelId("tunnel-1"))
                if r.tunnel_job is not None
            )

        self._boot(cli_runner, self._config(test_config, monkeypatch, tunnels=True), tick_one)

        assert asks == [TunnelAction.RESUME]

    def test_the_booted_probes_ask_plex_when_it_has_a_token(
        self, cli_runner: CliRunner, test_config: Config, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """With a ``PLEX_TOKEN``, ``plex_unreachable`` lifts once the server lists its sections."""
        from personalscraper.api.plex import PlexClient, PlexSection
        from personalscraper.app.tunnels.model import BlockReason
        from personalscraper.config import Settings

        settings = Settings(_env_file=None, plex_token="a-token")  # type: ignore[call-arg]
        section = PlexSection("4", "Films", ["/films"])

        with (
            patch("personalscraper.cli_helpers.get_settings", return_value=settings),
            patch.object(PlexClient, "sections", return_value=[section]) as sections,
            # With a token the supervisor also hears the server, on threads of its own: started and stopped with it.
            patch.object(supervise_command, "playback_listener") as listener,
        ):
            built = self._boot(cli_runner, self._config(test_config, monkeypatch, tunnels=True))
            answers = built["lift_probes"].answering(BlockReason.PLEX_UNREACHABLE, None)  # type: ignore[attr-defined]

        assert answers is True
        assert sections.call_count >= 1
        listener.return_value.start.assert_called_once_with()
        listener.return_value.stop.assert_called_once_with()


class TestTrackerAnswering:
    """``_tracker_answering``: the lift probes' read of ``tracker_health``, opened lazily."""

    def test_no_acquire_store_reads_not_answering(self) -> None:
        """An acquire context with no store answers ``False``, whatever the tracker."""
        answering = supervise_command._tracker_answering(MagicMock(store=None), EventBus())

        assert answering("c411") is False

    def test_the_store_is_opened_at_the_first_read_not_before(self, tmp_path: Path) -> None:
        """Building the read touches no database: the store opens when a tracker is asked about."""
        from personalscraper.acquire.store import build_acquire_store
        from personalscraper.conf.models.acquire import AcquireConfig

        store = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
        try:
            answering = supervise_command._tracker_answering(MagicMock(store=store), EventBus())
            assert not (tmp_path / "acquire.db").exists()

            assert answering("c411") is False
            assert (tmp_path / "acquire.db").exists()
        finally:
            store.close()

    def test_it_answers_from_the_last_recorded_call(self, tmp_path: Path) -> None:
        """An answered call reads ``True``, a later unanswered one ``False``, a tracker never called ``False``."""
        from personalscraper.acquire.store import build_acquire_store
        from personalscraper.conf.models.acquire import AcquireConfig

        store = build_acquire_store(AcquireConfig(db_path=tmp_path / "acquire.db"))
        try:
            answering = supervise_command._tracker_answering(MagicMock(store=store), EventBus())
            store.tracker_health.record_ok("c411", 1_000)
            store.tracker_health.record_ok("v3x", 1_000)
            store.tracker_health.record_failure("v3x", 1_100, "circuit", answered=False)

            assert (answering("c411"), answering("v3x"), answering("draupnirr")) == (True, False, False)
        finally:
            store.close()


def test_production_refuses_an_unscoped_torrent_client(
    cli_runner: CliRunner, test_config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Under ``prod`` an enabled client with no scope: the supervisor takes no lease and stays stopped.

    Args:
        cli_runner: The runner.
        test_config: The synthetic configuration.
        monkeypatch: Pytest monkeypatch fixture.
    """
    from personalscraper.conf.models.api_config import TorrentClientEntry, TorrentConfig

    monkeypatch.setenv("PERSONALSCRAPER_ENV", "prod")
    test_config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    torrent = TorrentConfig(active="qbittorrent", clients={"qbittorrent": TorrentClientEntry()})
    leases: list[Lease | None] = []

    result = _invoke(cli_runner, test_config.model_copy(update={"torrent": torrent}), leases)

    assert result.exit_code == supervise_command.LIBRARY_REFUSED_EXIT, result.output
    assert "production_scope" in result.stderr
    assert leases == []
    assert not list(test_config.paths.data_dir.glob("app*.db"))
