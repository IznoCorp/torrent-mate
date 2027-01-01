"""Tests for the bounds of `scripts/heavy.sh`: no wait and no run lasts for ever, no demand plays twice.

Private queue home, fixed signals, and no process but shells and `sleep`s, as in
`test_heavy_lock.py`. The « check » of the identical-demand tests is a shell script named `pytest`
that notes its run, sleeps and answers a status.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tests.scripts.test_heavy_lock import SCRIPT, environment, running, wait_for

FAKE_CHECK = """#!/bin/sh
echo run >> "{folder}/runs"
sleep "$(cat "{folder}/seconds")"
exit "$(cat "{folder}/status")"
"""


@pytest.fixture
def sleeper() -> object:
    """A live process that holds a running entry.

    Yields:
        The process.
    """
    process = subprocess.Popen(["sleep", "120"])
    yield process
    process.kill()
    process.wait()


def demand(home: Path, *command: str, cwd: Path | None = None, **signals: str) -> subprocess.Popen[str]:
    """Starts one demand on a machine of 4 cores, which holds one test run at a time.

    Args:
        home: The script's private home.
        *command: The command.
        cwd: Where to run it.
        **signals: Overrides of the environment.

    Returns:
        The running script.
    """
    return subprocess.Popen(
        ["sh", str(SCRIPT), "tester", *command],
        env=environment(home, capacity="4", **signals),
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def ended(process: subprocess.Popen[str], seconds: float = 40) -> tuple[int, str]:
    """A demand's exit code and what it said.

    Args:
        process: The running script.
        seconds: How long it may take.

    Returns:
        The exit code and the standard error.
    """
    try:
        _, said = process.communicate(timeout=seconds)
    finally:
        if process.poll() is None:
            process.terminate()
            process.communicate(timeout=20)
    return process.returncode, said


def test_a_wait_beyond_the_limit_gives_up_with_a_clear_line(tmp_path: Path, sleeper: object) -> None:
    """A demand the budget never admits leaves, says why, and takes its ticket with it."""
    home = tmp_path / "home"
    running(home, sleeper.pid, "holder", "test", "2")

    code, said = ended(demand(home, "true", HEAVY_MAX_WAIT_SECONDS="4"))

    assert code == 75, said
    assert "GAVE UP" in said and "4 s" in said, said
    assert not list((home / "queue").glob("*"))


def test_a_demand_whose_launcher_is_dead_leaves_the_queue(tmp_path: Path, sleeper: object) -> None:
    """The shell that asked is gone: nobody waits for the answer any more."""
    home = tmp_path / "home"
    running(home, sleeper.pid, "holder", "test", "2")
    log = tmp_path / "heavy.log"
    launcher = subprocess.Popen(
        ["sh", "-c", f'sh "{SCRIPT}" tester true > /dev/null 2>&1 & exec sleep 60'],
        env=environment(home, capacity="4"),
    )
    try:
        assert wait_for(lambda: list((home / "queue").glob("*"))), "the demand never queued"
    finally:
        launcher.kill()
        launcher.wait()

    assert wait_for(lambda: not list((home / "queue").glob("*"))), "the orphaned demand is still queued"
    assert "its launcher is gone" in log.read_text(encoding="utf-8")


def test_a_run_beyond_its_maximum_time_is_ended(tmp_path: Path) -> None:
    """The watcher ends a run that stands still, and the script says so."""
    code, said = ended(demand(tmp_path / "home", "sleep", "60", HEAVY_MAX_RUN_SECONDS="3"))

    assert code == 75, said
    assert "STOPPING tester's run" in said and "3 s" in said, said
    assert not list((tmp_path / "home" / "running").glob("*"))


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    """A repository with a fake check beside it, green after three seconds.

    Args:
        tmp_path: The test's directory.

    Returns:
        The repository.
    """
    repository = tmp_path / "repository"
    repository.mkdir()
    (repository / "a.py").write_text("A = 1\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=repository, check=True, timeout=30)
    tool = tmp_path / "bin" / "pytest"
    tool.parent.mkdir()
    tool.write_text(FAKE_CHECK.replace("{folder}", str(tmp_path)), encoding="utf-8")
    tool.chmod(0o755)
    (tmp_path / "seconds").write_text("4\n", encoding="utf-8")
    (tmp_path / "status").write_text("0\n", encoding="utf-8")
    return repository


def two_demands(tmp_path: Path, checkout: Path, change: str = "", *arguments: str) -> tuple[list[int], str, int]:
    """Two demands of the fake check, the second asked while the first runs.

    Args:
        tmp_path: The test's directory.
        checkout: The repository.
        change: A file written between the two demands, empty for none.
        *arguments: Arguments of the second demand alone.

    Returns:
        Both exit codes, what the second said, and how many times the check ran.
    """
    home = tmp_path / "home"
    tool = str(tmp_path / "bin" / "pytest")
    first = demand(home, tool, cwd=checkout)
    assert wait_for((tmp_path / "runs").exists), "the first check never started"
    if change:
        (checkout / change).write_text("changed\n", encoding="utf-8")
    second = demand(home, tool, *arguments, cwd=checkout)
    first_code, _ = ended(first)
    second_code, said = ended(second)
    return [first_code, second_code], said, len((tmp_path / "runs").read_text(encoding="utf-8").splitlines())


def test_an_identical_demand_waits_and_takes_the_first_result(tmp_path: Path, checkout: Path) -> None:
    """Same tree, same diff, same command: the check is played once."""
    codes, said, played = two_demands(tmp_path, checkout)

    assert codes == [0, 0]
    assert played == 1
    assert "not played again" in said, said


def test_a_demand_on_a_changed_tree_is_played(tmp_path: Path, checkout: Path) -> None:
    """An uncommitted file between the two demands is another demand."""
    codes, _, played = two_demands(tmp_path, checkout, change="b.py")

    assert codes == [0, 0]
    assert played == 2


def test_another_command_is_played(tmp_path: Path, checkout: Path) -> None:
    """One argument more is another demand."""
    codes, _, played = two_demands(tmp_path, checkout, "", "-q")

    assert codes == [0, 0]
    assert played == 2


def test_a_red_first_result_is_not_taken(tmp_path: Path, checkout: Path) -> None:
    """A doubt runs: the second plays a check the first saw red, and reads its own failures."""
    (tmp_path / "status").write_text("1\n", encoding="utf-8")

    codes, _, played = two_demands(tmp_path, checkout)

    assert codes == [1, 1]
    assert played == 2


def test_a_command_that_is_no_check_is_played_twice(tmp_path: Path) -> None:
    """A command whose result is more than its exit code is never taken for another."""
    home = tmp_path / "home"
    command = ["sh", "-c", f'echo run >> "{tmp_path}/runs"; sleep 2']
    first = demand(home, *command)
    assert wait_for((tmp_path / "runs").exists)
    second = demand(home, *command)

    assert (ended(first)[0], ended(second)[0]) == (0, 0)
    assert len((tmp_path / "runs").read_text(encoding="utf-8").splitlines()) == 2


def test_a_result_is_not_taken_once_the_waiters_tree_has_moved(tmp_path: Path, checkout: Path) -> None:
    """Edited while waiting: the first's green says nothing of the files as they are now."""
    home = tmp_path / "home"
    tool = str(tmp_path / "bin" / "pytest")
    first = demand(home, tool, cwd=checkout)
    assert wait_for((tmp_path / "runs").exists), "the first check never started"
    second = demand(home, tool, cwd=checkout)
    assert wait_for(lambda: len(list((home / "demands").glob("*"))) == 2), "the second never asked"
    (checkout / "b.py").write_text("B = 1\n", encoding="utf-8")

    assert (ended(first)[0], ended(second)[0]) == (0, 0)
    assert len((tmp_path / "runs").read_text(encoding="utf-8").splitlines()) == 2
