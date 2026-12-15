"""A ``run`` that loses the race for the right to write ends cleanly, and the right it takes is the lease's.

Before the lease took over from ``pipeline.lock``, a run that lost the file race wrote a terminal row for
the uid a spawner promised, so that the uid resolved. The guard (``cli_helpers.write_hold``) leaves the uid
to the queue: a request the supervisor answers is a row of its own, and a run that was refused never was
one. What stays true, and is held here, is the command's own end: another writer's lease is a busy exit 1
with the friendly sentence, nothing runs, and the lease is left as it was.
"""

from __future__ import annotations

import os
import time
from collections.abc import Iterator
from unittest.mock import patch

import pytest
from typer.testing import CliRunner

from personalscraper.app.store.store import AppStore, build_app_store
from personalscraper.app.supervisor.ids import RunUid
from personalscraper.app.supervisor.model import COMMAND_HOLDER, LEASE_TTL_S
from personalscraper.cli import app
from personalscraper.conf.models.config import Config
from personalscraper.run_reaper import pid_alive

runner = CliRunner()

_EXECUTE_RUN = "personalscraper.commands.pipeline.execute_run"
_UID_ENV = "PERSONALSCRAPER_RUN_UID"


@pytest.fixture
def store(test_config: Config) -> Iterator[AppStore]:
    """The environment's ``app.db``.

    Args:
        test_config: The synthetic configuration.

    Yields:
        The store.
    """
    app_store = build_app_store(test_config)
    try:
        yield app_store
    finally:
        app_store.close()


def _held_by_another_command(store: AppStore) -> None:
    """Put the lease of a command that is running (another process, a live pid) in the store.

    Args:
        store: The store.
    """
    claimed = store.lease.claim(
        os.getppid(),
        os.uname().nodename,
        time.time(),
        LEASE_TTL_S,
        pid_alive,
        holder_kind=COMMAND_HOLDER,
        holder_command="sort",
    )
    assert claimed is not None


def test_a_run_that_finds_another_commands_lease_is_busy_and_runs_nothing(
    store: AppStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exit 1 with the friendly sentence; ``execute_run`` is never reached; the lease stays the other's."""
    monkeypatch.delenv(_UID_ENV, raising=False)
    _held_by_another_command(store)

    with patch(_EXECUTE_RUN, return_value=0) as executed:
        result = runner.invoke(app, ["run"])

    assert result.exit_code == 1, result.output
    assert "Another instance is running" in result.output
    executed.assert_not_called()
    lease = store.lease.read()
    assert lease is not None and lease.holder_command == "sort"


def test_a_promised_uid_of_a_run_that_lost_the_race_leaves_no_row(
    store: AppStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The uid a spawner promised stays unanswered: the refusal writes no request for it."""
    monkeypatch.setenv(_UID_ENV, "a1b2c3d4" * 4)
    _held_by_another_command(store)

    with patch(_EXECUTE_RUN, return_value=0):
        result = runner.invoke(app, ["run"])

    assert result.exit_code == 1, result.output
    assert store.runs.get(RunUid("a1b2c3d4" * 4)) is None


def test_a_run_holds_the_lease_while_it_executes_and_gives_it_back(
    store: AppStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The lease is the command's own for the run's whole life, under its name, and gone after."""
    monkeypatch.delenv(_UID_ENV, raising=False)
    seen: list[tuple[str, str | None]] = []

    def _execute(*_args: object, **_kwargs: object) -> int:
        """Read the lease from inside the run."""
        lease = store.lease.read()
        assert lease is not None
        seen.append((lease.holder_kind, lease.holder_command))
        return 0

    with patch(_EXECUTE_RUN, side_effect=_execute):
        result = runner.invoke(app, ["run"])

    assert result.exit_code == 0, result.output
    assert seen == [(COMMAND_HOLDER, "run")]
    assert store.lease.read() is None
