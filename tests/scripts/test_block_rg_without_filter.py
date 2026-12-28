"""The PreToolUse hook that refuses an ``rg`` walking the repository unfiltered.

The perf fixture holds 14 GB of media; an unfiltered walk has taken the machine
down. Each test drives `.claude/hooks/block_rg_without_filter.py` as Claude Code
does — a subprocess, the payload on stdin — and runs nothing it inspects.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parents[2] / ".claude" / "hooks" / "block_rg_without_filter.py"


def refused(command: str) -> bool:
    """Runs the hook on a Bash command.

    Args:
        command: The command Claude would run.

    Returns:
        Whether the hook refuses it.
    """
    result = subprocess.run(
        [sys.executable, str(HOOK)],
        input=json.dumps({"tool_name": "Bash", "tool_input": {"command": command}}),
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    answer: dict[str, object] = json.loads(result.stdout)
    return answer.get("decision") == "block"


@pytest.mark.parametrize(
    "command",
    [
        "rg foo",
        "rg foo .",
        "rg -n foo personalscraper",
        "rg foo tests/e2e/perf/.fixture",
        "rg foo tests/e2e/perf/.fixture/film.mkv",
        "rg foo a.py tests",
        "rg -uuu foo",
        "rg --files",
        "rg --files a.py",
        "cat a.py | rg foo tests",
        "git ls-files | xargs rg foo",
        "git diff | rg foo; rg bar",
        "rg foo a.py && rg bar",
        "cat a.py\nrg foo",
        "true || rg foo",
        "( rg foo )",
        "x=$( rg foo ) && echo $x",
        "if rg -q foo; then echo yes; fi",
        "rg foo $FILES",
        "rg --unknown value foo a.py",
        "rg 'unclosed a.py",
        "/opt/homebrew/bin/rg foo",
        "rg foo 2>/dev/null",
        "rg foo > out.txt",
        "rg -e foo -e bar",
        "timeout 20 rg foo a.py",
    ],
)
def test_refuses_an_rg_that_may_walk_a_directory(command: str) -> None:
    """A walk without a filter is refused, and so is a line the hook cannot read."""
    assert refused(command)


@pytest.mark.parametrize(
    "command",
    [
        "git diff | rg -n foo",
        "git diff | rg -v '^#' | rg -i bar | head -5",
        "git log 2>&1 | rg foo 2>/dev/null",
        "cat a.py |\n  rg foo",
        "rg -n 'def main|class A' personalscraper/cli.py",
        "rg -n foo a.py docs/b.md 2>/dev/null | head -70",
        "rg -n -A 40 foo a.py",
        "rg -nA40 foo a.py",
        "rg -nA 40 foo a.py",
        "rg -e foo -e bar a.py",
        "rg --max-count 3 foo a.py",
        "rg foo src/*.tsx",
        "rg foo Makefile ../Makefile",
        "cd webui && LC_ALL=C rg foo src/a.ts; ls",
        "if rg -q foo a.py; then echo yes; fi",
        "rg foo a.py; rg -t py bar",
        "rg -t py foo",
        "rg foo -g '*.md'",
        "rg --version",
        "echo 'use rg foo'",
        "ls",
    ],
)
def test_passes_an_rg_that_walks_nothing_unfiltered(command: str) -> None:
    """A pipe, named source files, a filter or no `rg` at all pass."""
    assert not refused(command)
