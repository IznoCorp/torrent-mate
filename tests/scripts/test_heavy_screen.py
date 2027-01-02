"""A run of `scripts/heavy.sh` leaves the screen to the operator (2027-01-01: he could not click).

Private queue home, fixed signals, as in `test_heavy_lock.py`.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from tests.scripts.test_heavy_lock import SCRIPT, environment, running


def test_a_run_starts_at_a_low_priority(tmp_path: Path) -> None:
    """The interface goes first: niced, and clamped to the utility class where macOS offers it."""
    tools = tmp_path / "bin"
    tools.mkdir()
    (tools / "taskpolicy").write_text(
        f'#!/bin/sh\necho "$1 $2" > "{tmp_path}/policy"\nshift 2\nexec "$@"\n', encoding="utf-8"
    )
    (tools / "taskpolicy").chmod(0o755)

    result = subprocess.run(
        ["sh", str(SCRIPT), "tester", "sh", "-c", f"sh -c 'ps -o nice= -p $$ > \"{tmp_path}/nice\"'"],
        env=environment(tmp_path / "home", PATH=f"{tools}:{os.environ['PATH']}"),
        capture_output=True,
        text=True,
        timeout=40,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    # Read in a child of the run's command: the priority is inherited.
    assert int((tmp_path / "nice").read_text(encoding="utf-8")) >= 15
    assert (tmp_path / "policy").read_text(encoding="utf-8") == "-c utility\n"


def test_low_priority_runs_share_the_cores_until_none_is_idle(tmp_path: Path) -> None:
    """Runs of 7 cores on 8 leave room for 2 more at a load of 9.5; the cores really idle still decide."""
    home = tmp_path / "home"
    signals = environment(home, capacity="8", HEAVY_MAX_WAIT_SECONDS="3", HEAVY_LOAD="9.5")
    del signals["HEAVY_SHARED_CORES"]

    def demand(idle: str) -> int:
        return subprocess.run(
            ["sh", str(SCRIPT), "--class", "test", "tester", "true"],
            env={**signals, "HEAVY_IDLE_CORES": idle},
            capture_output=True,
            timeout=40,
            check=False,
        ).returncode

    holder = subprocess.Popen(["sleep", "60"])
    try:
        running(home, holder.pid, "three runs", "test", "7")
        assert demand(idle="2") == 0
        assert demand(idle="1") == 75
    finally:
        holder.kill()
        holder.wait()


@pytest.mark.parametrize(("cores", "free"), [("8", "of 11"), ("14", "of 14"), ("unreadable", "of 11")])
def test_the_budget_is_the_size_of_the_machine_it_runs_on(tmp_path: Path, cores: str, free: str) -> None:
    """Named by nobody, the capacity is the machine's; only a small one holds cores beyond its own."""
    tools = tmp_path / "tools"
    tools.mkdir()
    (tools / "sysctl").write_text(f"#!/bin/sh\necho {cores}\n", encoding="utf-8")
    (tools / "sysctl").chmod(0o755)
    signals = environment(tmp_path / "home", PATH=f"{tools}:{os.environ['PATH']}")
    del signals["HEAVY_CAPACITY_CORES"], signals["HEAVY_SHARED_CORES"]

    said = subprocess.run(
        ["sh", str(SCRIPT), "--budget"], env=signals, capture_output=True, text=True, timeout=40, check=True
    ).stdout

    assert said.strip().endswith(free)
