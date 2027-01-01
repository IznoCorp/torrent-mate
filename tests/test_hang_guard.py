"""A browser test that goes round for ever is ended, its stack said (the operator's machine, 2027-01-01)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]

#: A call that goes round as Playwright's does, deaf to the signals a limit would send.
_STUCK = """
import signal
from tests._hang_guard import ended_when_stuck

signal.signal(signal.SIGTERM, lambda *_: None)

def goes_round():
    while True:
        pass

with ended_when_stuck(0.5, stacks_to=2):
    goes_round()
"""

_DONE = """
import time
from tests._hang_guard import ended_when_stuck

with ended_when_stuck(0.2, stacks_to=2):
    pass
time.sleep(0.5)
print("went on")
"""


def _run(program: str) -> subprocess.CompletedProcess[str]:
    """Run a program from the repository's root.

    Args:
        program: Its text.

    Returns:
        How it ended.
    """
    return subprocess.run([sys.executable, "-c", program], cwd=_ROOT, capture_output=True, text=True, timeout=30)


def test_a_test_that_goes_round_is_ended_and_says_where() -> None:
    """The process ends by itself, and names the call that held it."""
    ended = _run(_STUCK)

    assert ended.returncode != 0
    assert "goes_round" in ended.stderr


def test_a_test_that_ends_in_time_is_left_alone() -> None:
    """Nothing is ended once the block is behind."""
    assert _run(_DONE).stdout == "went on\n"
