"""``health-check`` pushes what it found to the ``system.view`` accounts: one push a run, as its Telegram alert."""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.api.notify.fcm import PushMessage
from personalscraper.app.accounts.actor import SYSTEM_ROLE_ID
from personalscraper.app.accounts.model import Account
from personalscraper.app.notifications import wiring
from personalscraper.app.store.store import build_app_store
from personalscraper.cli import app as cli_app
from personalscraper.commands import health_check as hc
from personalscraper.conf.models.config import Config
from personalscraper.i18n import Language
from personalscraper.push.dispatch import DispatchReport


class _Push:
    """Records each fan-out.

    Attributes:
        sent: One message per call.
    """

    def __init__(self) -> None:
        """Start with nothing sent."""
        self.sent: list[PushMessage] = []

    def notify_account(self, account_id: str, message: PushMessage) -> DispatchReport:
        """Record the fan-out.

        Args:
            account_id: The account.
            message: The message.

        Returns:
            An empty report.
        """
        self.sent.append(message)
        return DispatchReport()


@pytest.fixture
def push(test_config: Config, monkeypatch: pytest.MonkeyPatch) -> _Push:
    """Give the environment one Admin account, and a fake channel where the relay takes its own.

    Args:
        test_config: The synthetic configuration.
        monkeypatch: To replace the channel.

    Returns:
        The fake.
    """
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
    fake = _Push()
    monkeypatch.setattr(wiring, "push_channel_of", lambda store, service_account_file: fake)
    return fake


def _pm2(*, online: bool) -> Callable[..., MagicMock]:
    """Fake ``pm2 jlist``.

    Args:
        online: Whether the watch daemon runs.

    Returns:
        The stand-in for ``subprocess.run``.
    """
    entry = {"name": "personalscraper-watch", "pid": 12 if online else None, "pm2_env": {"status": "online"}}
    return lambda *args, **kwargs: MagicMock(stdout=json.dumps([entry]))


def _run(
    test_config: Config,
    logs: Path,
    *args: str,
    online: bool = True,
    lock_held: bool = False,
    pm2: Callable[..., MagicMock] | None = None,
) -> int:
    """Run ``health-check`` over faked PM2, log directory and lock, its Telegram alert stubbed.

    Args:
        test_config: The synthetic configuration.
        logs: The log directory read.
        *args: Extra command-line arguments.
        online: Whether the watch daemon runs.
        lock_held: Whether ``pipeline.lock`` is held, and was taken two hours ago.
        pm2: Stands in for ``subprocess.run`` in place of *online*'s answer.

    Returns:
        The exit code.
    """
    from tests.conftest import make_cli_runner

    if lock_held:
        lock = test_config.paths.data_dir / "pipeline.lock"
        lock.write_text("x")
        old = datetime.now().timestamp() - 2 * 3600
        os.utime(lock, (old, old))
    with (
        patch("personalscraper.conf.loader.resolve_config_path", return_value=test_config.paths.data_dir / "c.json5"),
        patch("personalscraper.conf.loader.load_config", return_value=test_config),
        patch("personalscraper.cli.configure_logging"),
        patch("subprocess.run", pm2 or _pm2(online=online)),
        patch.object(hc, "LOGS_DIR", logs),
        patch.object(hc, "_send_alert"),
        patch("personalscraper.lock.is_lock_held", return_value=lock_held),
    ):
        return make_cli_runner().invoke(cli_app, ["health-check", *args]).exit_code


def _log_errors(logs: Path, count: int) -> Path:
    """Write recent error lines in a log directory.

    Args:
        logs: The directory.
        count: How many.

    Returns:
        The directory.
    """
    logs.mkdir(exist_ok=True)
    line = {"level": "error", "event": "cli.failed.run", "timestamp": datetime.now().isoformat()}
    (logs / "personalscraper.json").write_text("\n".join(json.dumps(line) for _ in range(count)))
    return logs


def _said(push: _Push) -> list[tuple[str, dict[str, object], str]]:
    """What was pushed.

    Args:
        push: The fake channel.

    Returns:
        ``(code, params, link)`` per push.
    """
    return [(m.code, dict(m.params), m.link) for m in push.sent]


def test_services_that_do_not_answer_are_named_in_one_push(test_config: Config, push: _Push, tmp_path: Path) -> None:
    """The daemon down, a stuck lock and log errors at once: one push, naming what does not answer."""
    logs = _log_errors(tmp_path / "logs", 3)

    assert _run(test_config, logs, online=False, lock_held=True) == 1

    assert _said(push) == [("system.service_down", {"service": "personalscraper-watch, pipeline"}, "/system")]


def test_pm2_unread_is_pm2_not_answering(test_config: Config, push: _Push, tmp_path: Path) -> None:
    """``pm2 jlist`` failing: PM2 is the service said down."""
    assert _run(test_config, tmp_path / "absent", pm2=MagicMock(side_effect=OSError("no pm2"))) == 1

    assert _said(push) == [("system.service_down", {"service": "PM2"}, "/system")]


def test_log_errors_are_pushed_with_their_count(test_config: Config, push: _Push, tmp_path: Path) -> None:
    """Errors in the log alone: their number, never worded as a service that does not answer."""
    assert _run(test_config, _log_errors(tmp_path / "logs", 7)) == 1

    assert _said(push) == [("system.service_down.log_errors", {"count": 7}, "/system")]


def test_a_log_that_cannot_be_read_is_pushed(test_config: Config, push: _Push, tmp_path: Path) -> None:
    """The log is there and cannot be read."""
    logs = tmp_path / "logs"
    (logs / "personalscraper.json").mkdir(parents=True)

    assert _run(test_config, logs) == 1

    assert _said(push) == [("system.service_down.log_unreadable", {}, "/system")]


@pytest.mark.parametrize(("args", "online"), [(("--no-alert",), False), ((), True)])
def test_nothing_is_pushed_without_an_anomaly_or_under_no_alert(
    test_config: Config, push: _Push, tmp_path: Path, args: tuple[str, ...], online: bool
) -> None:
    """``--no-alert`` silences the push as it does Telegram, and a healthy run says nothing."""
    _run(test_config, tmp_path / "absent", *args, online=online)

    assert push.sent == []


def test_a_full_disk_is_pushed_naming_its_volume(
    test_config: Config, push: _Push, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A disk under its floor reaches the devices under the name of its volume, never its path."""
    volume = tmp_path / "Medias1"
    (volume / "medias").mkdir(parents=True)
    disk = test_config.disks[0].model_copy(update={"path": volume / "medias"})
    config = test_config.model_copy(update={"disks": [disk]})
    usage = SimpleNamespace(total=1000 * 1024**3, used=950 * 1024**3, free=50 * 1024**3)
    monkeypatch.setattr("personalscraper.core.sqlite._fs_probe._is_mount_root", lambda path: path == str(volume))
    monkeypatch.setattr("shutil.disk_usage", lambda path: usage)

    assert _run(config, tmp_path / "absent") == 0

    assert _said(push) == [("system.disk_full", {"disk": "Medias1"}, "/system")]


def test_a_persisting_finding_is_pushed_again_only_when_it_changes_or_after_a_healthy_pass(
    test_config: Config, push: _Push, tmp_path: Path
) -> None:
    """The same finding every hour is one push; another service or kind is a new one; a healthy pass re-arms."""
    logs = tmp_path / "logs"
    watch = ("system.service_down", {"service": "personalscraper-watch"}, "/system")

    def pushed(**kwargs: object) -> list[tuple[str, dict[str, object], str]]:
        push.sent.clear()
        _run(test_config, kwargs.pop("logs", tmp_path / "absent"), **kwargs)  # type: ignore[arg-type]
        return _said(push)

    assert pushed(online=False) == [watch]
    assert pushed(online=False) == []
    assert pushed(online=False, lock_held=True) == [
        ("system.service_down", {"service": "personalscraper-watch, pipeline"}, "/system")
    ]
    assert pushed(logs=_log_errors(logs, 3)) == [("system.service_down.log_errors", {"count": 3}, "/system")]
    assert pushed(logs=_log_errors(logs, 7)) == []
    assert pushed() == []
    assert pushed(logs=logs) == [("system.service_down.log_errors", {"count": 7}, "/system")]
    assert pushed(online=False) == [watch]
