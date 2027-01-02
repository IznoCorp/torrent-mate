"""``health-check`` pushes what it found to the ``system.view`` accounts: one push a run."""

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
from personalscraper.app.jobs import health_check as health_job
from personalscraper.app.notifications import wiring
from personalscraper.app.notifications.push_memory import UNTIL_REARMED_S, component_entry, push_memory_of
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
        report: What the channel answers.
    """

    def __init__(self) -> None:
        """Start with nothing sent."""
        self.sent: list[PushMessage] = []
        self.report = DispatchReport(delivered=1)

    def notify_account(self, account_id: str, message: PushMessage) -> DispatchReport:
        """Record the fan-out.

        Args:
            account_id: The account.
            message: The message.

        Returns:
            :attr:`report`.
        """
        self.sent.append(message)
        return self.report


def _admin(config: Config) -> None:
    """Give the current environment's ``app.db`` one Admin account.

    Args:
        config: The synthetic configuration.
    """
    store = build_app_store(config)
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


@pytest.fixture
def push(test_config: Config, monkeypatch: pytest.MonkeyPatch) -> _Push:
    """Give the environment one Admin account, and a fake channel where the relay takes its own.

    Args:
        test_config: The synthetic configuration.
        monkeypatch: To replace the channel.

    Returns:
        The fake.
    """
    _admin(test_config)
    fake = _Push()
    monkeypatch.setattr(wiring, "push_channel_of", lambda store, service_account_file, memory: fake)
    return fake


def _pm2(*, online: bool) -> Callable[..., MagicMock]:
    """Fake ``pm2 jlist``.

    Args:
        online: Whether the watch daemon runs.

    Returns:
        The stand-in for ``subprocess.run``.
    """
    # One PM2 runs every environment's daemon.
    names = ("torrentmate-supervisor", "personalscraper-preprod-watch", "torrentmate-supervisor-dev")
    entries = [{"name": name, "pid": 12 if online else None, "pm2_env": {"status": "online"}} for name in names]
    return lambda *args, **kwargs: MagicMock(stdout=json.dumps(entries))


def _set_a_stuck_run(test_config: Config, *, stuck: bool) -> None:
    """Settle every running request, then store a pipeline run admitted two hours ago when *stuck*.

    Its worker is this process, which lives and beats: the run is a writer that has held too long.

    Args:
        test_config: The synthetic configuration.
        stuck: Whether such a run is left running.
    """
    import time

    from personalscraper.app.accounts.ids import AccountId
    from personalscraper.app.supervisor.model import RunKind, RunOptions, RunRequest, RunTrigger, Settlement

    store = build_app_store(test_config)
    try:
        for running in store.runs.running():
            running.settle(Settlement.INTERRUPTED, time.time())
            assert store.runs.save(running)
        if stuck:
            admitted = time.time() - 2 * 3600
            request = RunRequest.ask(RunKind.PIPELINE, RunTrigger.WEB, RunOptions(), AccountId("a"), admitted - 1)
            request.admit(os.getpid(), admitted)
            store.runs.insert(request)
            assert store.runs.touch_heartbeat(request.uid, time.time())
    finally:
        store.close()


def _run(
    test_config: Config,
    logs: Path,
    *args: str,
    online: bool = True,
    lock_held: bool = False,
    pm2: Callable[..., MagicMock] | None = None,
) -> int:
    """Run ``health-check`` over faked PM2, log directory and writer.

    Args:
        test_config: The synthetic configuration.
        logs: The log directory read.
        *args: Extra command-line arguments.
        online: Whether the watch daemon runs.
        lock_held: Whether a pipeline run, admitted two hours ago, still writes.
        pm2: Stands in for ``subprocess.run`` in place of *online*'s answer.

    Returns:
        The exit code.
    """
    from tests.conftest import make_cli_runner

    _set_a_stuck_run(test_config, stuck=lock_held)
    with (
        patch("personalscraper.conf.loader.resolve_config_path", return_value=test_config.paths.data_dir / "c.json5"),
        patch("personalscraper.conf.loader.load_config", return_value=test_config),
        patch("personalscraper.cli.configure_logging"),
        patch("subprocess.run", pm2 or _pm2(online=online)),
        patch.object(hc, "LOGS_DIR", logs),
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

    assert _said(push) == [("system.service_down", {"service": "supervisor, pipeline"}, "/system")]


def test_pm2_unread_is_pm2_not_answering(test_config: Config, push: _Push, tmp_path: Path) -> None:
    """``pm2 jlist`` failing: PM2 is the service said down."""
    assert _run(test_config, tmp_path / "absent", pm2=MagicMock(side_effect=OSError("no pm2"))) == 1

    assert _said(push) == [("system.service_down", {"service": "PM2"}, "/system")]


@pytest.mark.usefixtures("library_disks_mounted")
def test_log_errors_are_pushed_with_their_count(test_config: Config, push: _Push, tmp_path: Path) -> None:
    """Errors in the log alone: their number, never worded as a service that does not answer."""
    assert _run(test_config, _log_errors(tmp_path / "logs", 7)) == 1

    assert _said(push) == [("system.service_down.log_errors", {"count": 7}, "/system")]


@pytest.mark.usefixtures("library_disks_mounted")
def test_a_log_that_cannot_be_read_is_pushed(test_config: Config, push: _Push, tmp_path: Path) -> None:
    """The log is there and cannot be read."""
    logs = tmp_path / "logs"
    (logs / "personalscraper.json").mkdir(parents=True)

    assert _run(test_config, logs) == 1

    assert _said(push) == [("system.service_down.log_unreadable", {}, "/system")]


@pytest.mark.usefixtures("library_disks_mounted")
@pytest.mark.parametrize(("args", "online"), [(("--no-alert",), False), ((), True)])
def test_nothing_is_pushed_without_an_anomaly_or_under_no_alert(
    test_config: Config, push: _Push, tmp_path: Path, args: tuple[str, ...], online: bool
) -> None:
    """``--no-alert`` silences the push, and a healthy run says nothing."""
    _run(test_config, tmp_path / "absent", *args, online=online)

    assert push.sent == []


def _full_disk(config: Config, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Config:
    """Fake one storage disk, on the volume ``Medias1``, 50 GiB free for a floor of 100.

    Args:
        config: The synthetic configuration.
        tmp_path: Where the fake volume lives.
        monkeypatch: To fake the mount and the free space.

    Returns:
        The configuration holding that disk alone.
    """
    volume = tmp_path / "Medias1"
    (volume / "medias").mkdir(parents=True)
    disk = config.disks[0].model_copy(update={"path": volume / "medias"})
    usage = SimpleNamespace(total=1000 * 1024**3, used=950 * 1024**3, free=50 * 1024**3)
    monkeypatch.setattr("personalscraper.core.sqlite._fs_probe._is_mount_root", lambda path: path == str(volume))
    monkeypatch.setattr("shutil.disk_usage", lambda path: usage)
    return config.model_copy(update={"disks": [disk]})


_FULL_DISK = ("system.disk_full", {"disk": "Medias1"}, "/system")


def test_a_full_disk_is_pushed_naming_its_volume(
    test_config: Config, push: _Push, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A disk under its floor reaches the devices under the name of its volume, never its path."""
    config = _full_disk(test_config, tmp_path, monkeypatch)

    assert _run(config, tmp_path / "absent") == 0

    assert _said(push) == [_FULL_DISK]


@pytest.mark.parametrize(
    "untaken", [DispatchReport(failed=1), DispatchReport(revoked=1), DispatchReport()], ids=["refused", "dead", "none"]
)
def test_a_full_disk_whose_push_no_device_took_is_asked_again_at_the_next_pass(
    test_config: Config, push: _Push, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, untaken: DispatchReport
) -> None:
    """The crossing is remembered once the push was taken, not before."""
    config = _full_disk(test_config, tmp_path, monkeypatch)
    push.report = untaken
    _run(config, tmp_path / "absent")
    _run(config, tmp_path / "absent")
    assert _said(push) == [_FULL_DISK, _FULL_DISK]

    push.sent.clear()
    push.report = DispatchReport(delivered=1)
    _run(config, tmp_path / "absent")
    _run(config, tmp_path / "absent")

    assert _said(push) == [_FULL_DISK]


def test_a_full_disk_is_asked_again_when_no_relay_could_be_attached(
    test_config: Config, push: _Push, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A pass that could not push leaves the crossing to the next one."""
    config = _full_disk(test_config, tmp_path, monkeypatch)
    with monkeypatch.context() as broken:
        broken.setattr(wiring, "build_app_store", MagicMock(side_effect=OSError("app.db unreachable")))
        _run(config, tmp_path / "absent")
    assert push.sent == []

    _run(config, tmp_path / "absent")

    assert _said(push) == [_FULL_DISK]


def test_a_dev_pass_never_consumes_prods_disk_crossing(
    test_config: Config, push: _Push, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two environments sharing a ``data_dir`` each signal the crossing to their own accounts."""
    test_config.paths.staging_dir.mkdir(parents=True, exist_ok=True)
    staging = str(test_config.paths.staging_dir)
    usage = SimpleNamespace(total=1000 * 1024**3, used=995 * 1024**3, free=5 * 1024**3)
    monkeypatch.setattr("personalscraper.core.sqlite._fs_probe._is_mount_root", lambda path: path == staging)
    monkeypatch.setattr("shutil.disk_usage", lambda path: usage)
    full = ("system.disk_full", {"disk": test_config.paths.staging_dir.name}, "/system")
    monkeypatch.setattr(hc, "_check_unmounted_disks", lambda *_args: [])
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "dev")
    _admin(test_config)
    _run(test_config, tmp_path / "absent")
    assert _said(push) == [full]

    push.sent.clear()
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "prod")
    _run(test_config, tmp_path / "absent")

    assert _said(push) == [full]


@pytest.mark.usefixtures("library_disks_mounted")
def test_a_persisting_finding_is_pushed_again_only_when_it_changes_or_after_a_healthy_pass(
    test_config: Config, push: _Push, tmp_path: Path
) -> None:
    """The same finding every hour is one push; another service or kind is a new one; a healthy pass re-arms."""
    logs = tmp_path / "logs"
    watch = ("system.service_down", {"service": "supervisor"}, "/system")

    def pushed(**kwargs: object) -> list[tuple[str, dict[str, object], str]]:
        push.sent.clear()
        _run(test_config, kwargs.pop("logs", tmp_path / "absent"), **kwargs)  # type: ignore[arg-type]
        return _said(push)

    assert pushed(online=False) == [watch]
    assert pushed(online=False) == []
    assert pushed(online=False, lock_held=True) == [
        ("system.service_down", {"service": "supervisor, pipeline"}, "/system")
    ]
    assert pushed(logs=_log_errors(logs, 3)) == [("system.service_down.log_errors", {"count": 3}, "/system")]
    assert pushed(logs=_log_errors(logs, 7)) == []
    assert pushed() == []
    assert pushed(logs=logs) == [("system.service_down.log_errors", {"count": 7}, "/system")]
    assert pushed(online=False) == [watch]


@pytest.mark.usefixtures("library_disks_mounted")
@pytest.mark.parametrize(
    ("lock_held", "errors", "said"),
    [
        (False, 0, []),
        (True, 0, [("system.service_down", {"service": "pipeline"}, "/system")]),
        (False, 2, [("system.service_down.log_errors", {"count": 2}, "/system")]),
    ],
)
def test_a_daemon_the_component_watch_already_pushed_is_not_pushed_again(
    test_config: Config,
    push: _Push,
    tmp_path: Path,
    lock_held: bool,
    errors: int,
    said: list[tuple[str, dict[str, object], str]],
) -> None:
    """One outage, one push: the engine the watch pushed is left out, what else was found still is."""
    push_memory_of(test_config).remember(component_entry("supervisor"), True, UNTIL_REARMED_S)
    logs = _log_errors(tmp_path / "logs", errors) if errors else tmp_path / "absent"

    assert _run(test_config, logs, online=False, lock_held=lock_held) == 1

    assert _said(push) == said


def test_another_component_the_watch_pushed_leaves_the_daemon_to_the_check(
    test_config: Config, push: _Push, tmp_path: Path
) -> None:
    """Only the same component is one outage."""
    push_memory_of(test_config).remember(component_entry("web"), True, UNTIL_REARMED_S)

    assert _run(test_config, tmp_path / "absent", online=False) == 1

    assert _said(push) == [("system.service_down", {"service": "supervisor"}, "/system")]


def _mounted(config: Config, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Config, set[str]]:
    """Fake the configuration's three storage disks as three volumes, all mounted.

    Args:
        config: The synthetic configuration.
        tmp_path: Where the fake volumes live.
        monkeypatch: To fake the mount.

    Returns:
        The configuration with its disks moved onto the volumes, and the set of mount roots, which a
        test empties of a volume to unmount it.
    """
    roots: set[str] = set()
    disks = []
    for disk in config.disks:
        volume = tmp_path / f"vol_{disk.id}"
        (volume / "medias").mkdir(parents=True)
        roots.add(str(volume))
        disks.append(disk.model_copy(update={"path": volume / "medias"}))
    usage = SimpleNamespace(total=1000 * 1024**3, used=0, free=1000 * 1024**3)
    monkeypatch.setattr("personalscraper.core.sqlite._fs_probe._is_mount_root", lambda path: path in roots)
    monkeypatch.setattr("shutil.disk_usage", lambda path: usage)
    return config.model_copy(update={"disks": disks}), roots


def test_an_unmounted_library_disk_is_pushed_once_per_outage(
    test_config: Config, push: _Push, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A disk the mount probe refuses is an anomaly: one push over two passes, another after it came back and went."""
    config, roots = _mounted(test_config, tmp_path, monkeypatch)
    assert _run(config, tmp_path / "absent") == 0
    assert push.sent == []
    gone = str(config.disks[1].path.parent)

    roots.remove(gone)
    assert _run(config, tmp_path / "absent") == 1
    assert _run(config, tmp_path / "absent") == 1
    assert _said(push) == [("system.service_down.disk_unmounted", {"disk": "drive_b"}, "/system")]

    roots.add(gone)
    assert _run(config, tmp_path / "absent") == 0
    roots.remove(gone)
    assert _run(config, tmp_path / "absent") == 1

    assert _said(push) == [("system.service_down.disk_unmounted", {"disk": "drive_b"}, "/system")] * 2


def test_several_unmounted_disks_are_one_plural_push_naming_them(
    test_config: Config, push: _Push, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two disks gone are named together under the plural code; the third going is a change, told again."""
    config, roots = _mounted(test_config, tmp_path, monkeypatch)
    roots -= {str(config.disks[0].path.parent), str(config.disks[2].path.parent)}

    assert _run(config, tmp_path / "absent") == 1
    assert _said(push) == [("system.service_down.disks_unmounted", {"disk": "drive_a, drive_c"}, "/system")]

    roots.remove(str(config.disks[1].path.parent))
    assert _run(config, tmp_path / "absent") == 1

    assert _said(push) == [
        ("system.service_down.disks_unmounted", {"disk": "drive_a, drive_c"}, "/system"),
        ("system.service_down.disks_unmounted", {"disk": "drive_a, drive_b, drive_c"}, "/system"),
    ]


def test_another_disk_gone_instead_is_told_without_a_healthy_pass_between(
    test_config: Config, push: _Push, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The set of unmounted disks changing is a new finding: told again, though the outage never ended."""
    config, roots = _mounted(test_config, tmp_path, monkeypatch)
    drive_a, drive_b = (str(disk.path.parent) for disk in config.disks[:2])

    roots.remove(drive_b)
    assert _run(config, tmp_path / "absent") == 1
    roots.add(drive_b)
    roots.remove(drive_a)
    assert _run(config, tmp_path / "absent") == 1

    assert _said(push) == [
        ("system.service_down.disk_unmounted", {"disk": "drive_b"}, "/system"),
        ("system.service_down.disk_unmounted", {"disk": "drive_a"}, "/system"),
    ]


@pytest.mark.usefixtures("library_disks_mounted")
def test_a_finding_that_lasts_is_not_told_again_after_another_came_and_went(
    test_config: Config, push: _Push, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Media incomplete for days, an error in the log one night: one push each, and the first is never repeated."""
    owed = [health_job._Anomaly("2 things owed", "system.service_down.media_owed", owed=2)]
    monkeypatch.setattr(health_job, "check_media_owed", lambda _config: owed)
    logs = _log_errors(tmp_path / "logs", 1)

    for read in (tmp_path / "absent", logs, tmp_path / "absent", tmp_path / "absent"):
        assert _run(test_config, read) == 1

    assert [message.code for message in push.sent] == [
        "system.service_down.media_owed",
        "system.service_down.log_errors",
    ]


def test_a_disk_still_away_is_not_told_again_when_another_comes_back(
    test_config: Config, push: _Push, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two disks gone, one of them back: the other was named already; gone again, the first is told again."""
    config, roots = _mounted(test_config, tmp_path, monkeypatch)
    both = {str(disk.path.parent) for disk in config.disks[:2]}
    roots -= both
    assert _run(config, tmp_path / "absent") == 1

    roots.add(str(config.disks[1].path.parent))
    assert _run(config, tmp_path / "absent") == 1
    assert [message.params for message in push.sent] == [{"disk": "drive_a, drive_b"}]

    roots -= both
    assert _run(config, tmp_path / "absent") == 1
    assert [message.params for message in push.sent] == [{"disk": "drive_a, drive_b"}] * 2
