"""A run of `scripts/heavy.sh` leaves the screen to the operator (2027-01-01: he could not click).

Private queue home, fixed signals, as in `test_heavy_lock.py`.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from tests.scripts.test_heavy_lock import SCRIPT, environment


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
