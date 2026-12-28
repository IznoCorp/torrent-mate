"""The ``rg`` guard refuses what can read the 14 GB video fixture, and nothing else.

It used to refuse every ``rg`` with no type or glob filter: 864 refusals in one week, for
searches that git and ``.rgignore`` already keep out of the fixture.

Every test drives the hook as Claude Code does: a subprocess, the payload on stdin.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
HOOK = ROOT / ".claude" / "hooks" / "block_rg_without_filter.py"


def refused(command: str) -> bool:
    """Whether the hook refuses the command."""
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
    done = subprocess.run([sys.executable, str(HOOK)], input=payload, capture_output=True, text=True, check=True)
    return json.loads(done.stdout).get("decision") == "block"


@pytest.mark.parametrize(
    "command",
    [
        "rg -uu foo",
        "rg foo -nuu src",
        "rg --hidden --no-ignore foo",
        "rg --no-ignore-vcs foo",
        "rg --unrestricted foo",
        "rg foo tests/e2e/perf/.fixture",
        "cd /repo && /opt/homebrew/bin/rg -u 'a|b'",
        "rg -u foo --type-not log",
        "rg foo -t py; rg -uu bar",
    ],
)
def test_a_search_that_can_read_the_videos_is_refused(command: str) -> None:
    """The exclusions turned off, or the fixture named, with no filter."""
    assert refused(command)


@pytest.mark.parametrize(
    "command",
    [
        "rg foo",
        "rg -n 'a|b' personalscraper tests",
        "git log --oneline | rg fix",
        "rg foo src | sort -u",
        "sort -u names.txt | rg foo",
        "rg -tlua foo",
        "rg -uu foo -g '*.py'",
        "rg -t py foo tests/e2e/perf/.fixture",
        "rg -uu --files",
        "echo 'rg -uu foo'",
        "ls -la",
    ],
)
def test_any_other_command_passes(command: str) -> None:
    """A plain search, a filtered one, one that lists names, and other commands' flags."""
    assert not refused(command)


def test_the_repository_still_excludes_the_fixture() -> None:
    """What lets a plain search through: the fixture stays out by ``.rgignore``."""
    assert "tests/e2e/perf/.fixture/" in (ROOT / ".rgignore").read_text().splitlines()
