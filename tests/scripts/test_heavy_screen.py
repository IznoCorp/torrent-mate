"""Tests for `scripts/heavy.sh` while the operator is at the screen (2027-01-01: he could not click).

A Parsec session (`HEAVY_PARSEC`, or a file saying 1 or 0 so a session can arrive under a run) keeps
cores for him, lowers the load ceiling and suspends the most recent runs that no longer fit; every run
starts at a low priority. Private queue home, fixed signals, `sleep`s only.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from tests.scripts.test_heavy_lock import SCRIPT, environment, running, wait_for


def heavy(home: Path, *arguments: str, **signals: str) -> subprocess.CompletedProcess[str]:
    """One call of the script on a machine of 8 cores, to its end.

    Args:
        home: The script's private home.
        *arguments: Its command line.
        **signals: Overrides of the environment.

    Returns:
        The finished process.
    """
    return subprocess.run(
        ["sh", str(SCRIPT), *arguments],
        env=environment(home, capacity="8", **{"HEAVY_MAX_WAIT_SECONDS": "3", **signals}),
        capture_output=True,
        text=True,
        timeout=40,
        check=False,
    )


@pytest.fixture
def holders() -> object:
    """Live processes that hold running entries.

    Yields:
        A function starting one more.
    """
    started: list[subprocess.Popen[bytes]] = []

    def one() -> int:
        started.append(subprocess.Popen(["sleep", "120"]))
        return started[-1].pid

    yield one
    for process in started:
        process.kill()
        process.wait()


@pytest.mark.parametrize(("parsec", "reserve"), [("1", "parsec 3"), ("0", "parsec 0")])
def test_a_session_keeps_three_cores(tmp_path: Path, parsec: str, reserve: str) -> None:
    """One core for the screen's encoder was too little; nobody there, nothing kept."""
    said = heavy(tmp_path / "home", "--budget", HEAVY_PARSEC=parsec).stdout

    assert reserve in said, said


@pytest.mark.parametrize(("parsec", "code"), [("1", 75), ("0", 0)])
def test_two_test_runs_at_most_while_he_is_there(tmp_path: Path, holders: object, parsec: str, code: int) -> None:
    """A third run of two cores waits while the operator is there, and starts when he is not."""
    home = tmp_path / "home"
    for name in ("first", "second"):
        running(home, holders(), name, "test", "2")

    result = heavy(home, "third", "true", HEAVY_PARSEC=parsec)

    assert result.returncode == code, result.stderr


def test_one_play_fits_while_he_is_there(tmp_path: Path) -> None:
    """A play declares four cores: it still runs."""
    result = heavy(tmp_path / "home", "play", "true", HEAVY_PARSEC="1", HEAVY_COST="4")

    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(("parsec", "code"), [("1", 75), ("0", 0)])
def test_the_load_ceiling_is_lower_while_he_is_there(tmp_path: Path, parsec: str, code: int) -> None:
    """A load of 5.5 admits a run only when nobody is at the screen."""
    result = heavy(tmp_path / "home", "tester", "true", HEAVY_PARSEC=parsec, HEAVY_LOAD="5.5")

    assert result.returncode == code, result.stderr
    assert ("load 5.5, wants 5 or below" in result.stderr) == (parsec == "1"), result.stderr


def test_a_run_starts_at_a_low_priority(tmp_path: Path) -> None:
    """The interface goes first: niced, and clamped to the utility class where macOS offers it."""
    tools = tmp_path / "bin"
    tools.mkdir()
    (tools / "taskpolicy").write_text(
        f'#!/bin/sh\necho "$1 $2" > "{tmp_path}/policy"\nshift 2\nexec "$@"\n', encoding="utf-8"
    )
    (tools / "taskpolicy").chmod(0o755)

    result = heavy(
        tmp_path / "home",
        "tester",
        "sh",
        "-c",
        f'ps -o nice= -p $$ > "{tmp_path}/nice"',
        PATH=f"{tools}:{os.environ['PATH']}",
    )

    assert result.returncode == 0, result.stderr
    assert int((tmp_path / "nice").read_text(encoding="utf-8")) >= 15
    assert (tmp_path / "policy").read_text(encoding="utf-8") == "-c utility\n"


def state(pid_file: Path) -> str:
    """A process's state as `ps` letters it, `T` for stopped.

    Args:
        pid_file: Where the process wrote its pid.

    Returns:
        The state, empty when the process is gone.
    """
    pid = pid_file.read_text(encoding="utf-8").strip()
    return subprocess.run(["ps", "-o", "stat=", "-p", pid], capture_output=True, text=True, check=False).stdout.strip()


def sleeping_run(home: Path, pid_file: Path, who: str, cost: str, parsec: Path) -> subprocess.Popen[str]:
    """An admitted run that sleeps, watched every second.

    Args:
        home: The script's private home.
        pid_file: Where the command writes its pid.
        who: The run's name.
        cost: Its cost in cores.
        parsec: The file saying whether a session is active.

    Returns:
        The running script.
    """
    process = subprocess.Popen(
        ["sh", str(SCRIPT), who, "sh", "-c", f'echo $$ > "{pid_file}"; exec sleep 60'],
        env=environment(home, capacity="8", HEAVY_PARSEC=str(parsec), HEAVY_COST=cost, HEAVY_WATCH_SECONDS="1"),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    assert wait_for(lambda: pid_file.exists() and pid_file.read_text(encoding="utf-8").strip() != ""), who
    return process


def test_the_most_recent_run_is_suspended_when_he_arrives_and_resumed(tmp_path: Path) -> None:
    """Six cores admitted, four left to runs: the newer stops, the older goes on; he leaves, both run."""
    home, parsec = tmp_path / "home", tmp_path / "parsec"
    parsec.write_text("0\n", encoding="utf-8")
    older, newer = tmp_path / "older", tmp_path / "newer"
    runs = [sleeping_run(home, older, "older", "3", parsec)]
    try:
        # The two admissions in different seconds: the order is the admission's.
        assert not wait_for(lambda: False, 1.2)
        runs.append(sleeping_run(home, newer, "newer", "3", parsec))

        parsec.write_text("1\n", encoding="utf-8")
        assert wait_for(lambda: state(newer).startswith("T")), "the newer run was never suspended"
        assert not state(older).startswith("T"), "the older run was suspended"

        parsec.write_text("0\n", encoding="utf-8")
        assert wait_for(lambda: state(newer) != "" and not state(newer).startswith("T")), "never resumed"
    finally:
        for run in runs:
            run.terminate()
        for run in runs:
            run.wait(timeout=30)


def test_the_oldest_run_is_never_suspended(tmp_path: Path) -> None:
    """One run larger than what is left goes on: suspended, nothing would ever end it."""
    home, parsec = tmp_path / "home", tmp_path / "parsec"
    parsec.write_text("0\n", encoding="utf-8")
    alone = tmp_path / "alone"
    run = sleeping_run(home, alone, "alone", "6", parsec)
    try:
        parsec.write_text("1\n", encoding="utf-8")
        assert not wait_for(lambda: state(alone).startswith("T"), 5)
    finally:
        run.terminate()
        run.wait(timeout=30)
