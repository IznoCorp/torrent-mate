"""``--back``: what v1 ingested since the switchover, added to v0's ingest tracker, and nothing else."""

from __future__ import annotations

import hashlib
import json
import os
import socket
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.reprise.back import carry_back
from personalscraper.app.reprise.refusals import Refusal, RepriseRefused
from personalscraper.app.store.store import build_app_store
from personalscraper.app.supervisor.model import RunKind, RunOptions, RunRequest, RunTrigger, TunnelAction, TunnelJob
from personalscraper.app.supervisor.supervisor import pid_alive
from personalscraper.cli import app as cli_app
from personalscraper.conf.models.config import Config
from personalscraper.ingest.tracker import tracker_file
from personalscraper.lock import tunnel_locks_dir_for
from tests.conftest import make_cli_runner
from tests.unit.app.reprise.conftest import World
from tests.unit.app.reprise.world import OWNER_ID

SINCE = datetime(2024, 3, 1, 12, 0)
NOW = datetime(2024, 3, 3, 8, 0, 5)


def _entry(name: str, date: str) -> dict[str, str]:
    """An entry of an ingest tracker.

    Args:
        name: The torrent's name.
        date: When it was ingested.

    Returns:
        The entry.
    """
    return {"name": name, "action": "copied", "date": date}


def _files(folder: Path) -> dict[str, str]:
    """The sum of every file of a folder.

    Args:
        folder: The folder.

    Returns:
        Name to sha256.
    """
    return {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in sorted(folder.iterdir())}


def _tunnel_run(config: Config, pid: int) -> None:
    """Leave a tunnel request running under a worker's pid.

    Args:
        config: v1's configuration.
        pid: The worker's.
    """
    store = build_app_store(config)
    request = RunRequest.ask(
        RunKind.TUNNEL,
        RunTrigger.SYSTEM,
        TunnelJob(TunnelAction.START, "invented-tunnel"),
        AccountId(OWNER_ID),
        time.time(),
    )
    store.runs.insert(request)
    request.admit(pid, time.time())
    assert store.runs.save(request)
    store.close()


def _pipeline_run(config: Config, pid: int | None) -> None:
    """Leave a pipeline-lane request running: admitted by the supervisor, its worker *pid* started or not.

    Args:
        config: v1's configuration.
        pid: The worker's; ``None`` when it has not started.
    """
    store = build_app_store(config)
    request = RunRequest.ask(RunKind.PIPELINE, RunTrigger.WEB, RunOptions(), AccountId(OWNER_ID), time.time())
    store.runs.insert(request)
    request.admit(pid, time.time())
    assert store.runs.save(request)
    store.close()


@pytest.fixture
def switched(ready: World) -> World:
    """v0's tracker as it stood, and v1's after some ingests.

    Args:
        ready: The world.

    Returns:
        The same world.
    """
    ready.v0.ingested(old=_entry("Old", "2024-01-01T00:00:00"), both=_entry("Both", "2024-01-01T00:00:00"))
    tracker_file(ready.config.paths.data_dir).write_text(
        json.dumps(
            {
                "old": _entry("Old", "2024-01-01T00:00:00"),
                "both": _entry("Both, again", "2024-03-02T00:00:00"),
                "before": _entry("Before", "2024-03-01T11:59:59"),
                "at": _entry("At", "2024-03-01T12:00:00"),
                "after": {**_entry("After", "2024-03-02T09:00:00"), "dest_path": "/invented/in/After"},
                "undated": {"name": "Undated", "action": "copied"},
            }
        ),
        encoding="utf-8",
    )
    return ready


def test_back_adds_what_v1_ingested_since_after_a_copy(switched: World) -> None:
    """The entries since the date and the undated one; v0's own entry of a hash is kept."""
    before = _files(switched.v0.root)
    original = switched.v0.tracker.read_bytes()

    back = carry_back(switched.config, switched.v0.root, since=SINCE, now=NOW)

    assert back.added == ("After", "At", "Undated")
    assert back.already_there == 1
    assert back.copy is not None
    assert back.copy.parent == switched.config.paths.data_dir
    assert back.copy.read_bytes() == original
    held = json.loads(switched.v0.tracker.read_text(encoding="utf-8"))
    assert sorted(held) == ["after", "at", "both", "old", "undated"]
    assert held["both"] == _entry("Both", "2024-01-01T00:00:00")
    assert held["after"]["dest_path"] == "/invented/in/After"
    after = _files(switched.v0.root)
    assert sorted(after) == sorted(before)
    assert {name for name in after if after[name] != before[name]} == {"ingested_torrents.json"}


def test_back_twice_writes_once(switched: World) -> None:
    """The second finds every hash there: no write, no copy."""
    carry_back(switched.config, switched.v0.root, since=SINCE, now=NOW)
    written = (switched.v0.tracker.read_bytes(), switched.v0.tracker.stat().st_mtime_ns)

    back = carry_back(switched.config, switched.v0.root, since=SINCE, now=datetime(2024, 3, 3, 9, 0))

    assert (back.added, back.already_there, back.copy) == ((), 4, None)
    assert (switched.v0.tracker.read_bytes(), switched.v0.tracker.stat().st_mtime_ns) == written
    assert len(list(switched.config.paths.data_dir.glob("reprise-back-*"))) == 1


def test_a_date_with_a_zone_is_read_in_local_time(switched: World) -> None:
    """v1's tracker holds local times."""
    aware = SINCE.astimezone().astimezone(timezone.utc)

    assert carry_back(switched.config, switched.v0.root, since=aware, now=NOW).added == ("After", "At", "Undated")


@pytest.mark.parametrize(
    ("break_", "refusal"),
    [
        ("v0 running", Refusal.PIPELINE_RUNNING),
        ("v1 supervising", Refusal.SUPERVISOR_RUNNING),
        ("v1 batch running", Refusal.WORKER_RUNNING),
        ("v1 tunnel locked", Refusal.WORKER_RUNNING),
        ("v1 tunnel admitted", Refusal.WORKER_RUNNING),
        ("v1 run admitted, worker not started", Refusal.WORKER_RUNNING),
        ("v1 run left by a dead worker", Refusal.WORKER_RUNNING),
        ("wrong folder", Refusal.WRONG_ENVIRONMENT),
        ("v0 tracker missing", Refusal.SOURCE_MISSING),
        ("v0 tracker broken", Refusal.SOURCE_UNREADABLE),
        ("v1 tracker broken", Refusal.SOURCE_UNREADABLE),
    ],
)
def test_back_refuses_and_writes_nothing(switched: World, break_: str, refusal: Refusal) -> None:
    """Either version still running, a wrong folder, or a tracker that cannot be read."""
    if break_ == "v0 running":
        (switched.v0.root / "pipeline.lock").write_text(str(os.getpid()), encoding="utf-8")
    elif break_ == "v1 supervising":
        store = build_app_store(switched.config)
        store.lease.claim(os.getpid(), socket.gethostname(), time.time(), 60.0, pid_alive)
        store.close()
    elif break_ == "v1 batch running":
        (switched.config.paths.data_dir / "pipeline.lock").write_text(str(os.getpid()), encoding="utf-8")
    elif break_ == "v1 tunnel locked":
        locks = tunnel_locks_dir_for(switched.config.paths.data_dir)
        locks.mkdir(parents=True)
        (locks / "invented.lock").write_text(str(os.getpid()), encoding="utf-8")
    elif break_ == "v1 tunnel admitted":
        # Admitted, its worker alive, before it holds its folder's lock.
        _tunnel_run(switched.config, os.getpid())
    elif break_ == "v1 run admitted, worker not started":
        # The window the old file never covered: admitted, no pipeline.lock yet.
        _pipeline_run(switched.config, None)
    elif break_ == "v1 run left by a dead worker":
        # Not settled while v1 is stopped: it still counts as a writer.
        _pipeline_run(switched.config, 999_999_999)
    elif break_ == "wrong folder":
        (switched.config.paths.data_dir / ".tm-environment").unlink()
    elif break_ == "v0 tracker missing":
        switched.v0.tracker.unlink()
    elif break_ == "v0 tracker broken":
        switched.v0.tracker.write_text("[", encoding="utf-8")
    else:
        tracker_file(switched.config.paths.data_dir).write_text("[", encoding="utf-8")
    before = _files(switched.v0.root)

    with pytest.raises(RepriseRefused) as caught:
        carry_back(switched.config, switched.v0.root, since=SINCE, now=NOW)

    assert caught.value.code is refusal
    assert _files(switched.v0.root) == before
    assert list(switched.config.paths.data_dir.glob("reprise-back-*")) == []


def test_a_tunnel_left_running_by_a_dead_worker_refuses_nothing(switched: World) -> None:
    """Nobody is left to ingest, and nothing settles the request while v1 is stopped."""
    _tunnel_run(switched.config, 999_999_999)

    assert carry_back(switched.config, switched.v0.root, since=SINCE, now=NOW).added


def test_the_command_goes_back(switched: World) -> None:
    """It names what it added and where the copy is."""
    result = make_cli_runner().invoke(
        cli_app, ["reprise", "--from", str(switched.v0.root), "--back", "--since", "2024-03-01T12:00:00"]
    )

    assert result.exit_code == 0, result.output
    assert "After" in result.output
    assert "reprise-back-" in result.output
    assert "after" in json.loads(switched.v0.tracker.read_text(encoding="utf-8"))
    assert list(switched.config.paths.data_dir.glob("reprise-*.md")) == []


@pytest.mark.parametrize(
    "options",
    [
        ["--back"],
        ["--since", "2024-03-01"],
        ["--back", "--since", "yesterday"],
        ["--back", "--since", "2024-03-01", "--apply"],
    ],
)
def test_the_options_that_do_not_go_together(switched: World, options: list[str]) -> None:
    """A usage error, and v0's tracker as it was."""
    before = switched.v0.tracker.read_bytes()

    result = make_cli_runner().invoke(cli_app, ["reprise", "--from", str(switched.v0.root), *options])

    assert result.exit_code == 2, result.output
    assert switched.v0.tracker.read_bytes() == before
