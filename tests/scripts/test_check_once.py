"""Tests for `scripts/check_once.py` and `scripts/tree_state.py`: one check per tree.

Each test works in a small repository of its own, with a fake tool that only appends a line to a
file, and a private queue home for the stamps.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "check_once.py"

sys.path.insert(0, str(ROOT / "scripts"))

from tree_state import is_pure_check  # noqa: E402

FAKE_TOOL = """#!/bin/sh
[ "$1" = --version ] && { cat "{folder}/version"; exit 0; }
echo run >> "{folder}/runs"
exit "$(cat "{folder}/status")"
"""


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """A repository holding one source file, and beside it a fake tool.

    Args:
        tmp_path: The test's directory.

    Returns:
        The repository.
    """
    repository = tmp_path / "repository"
    (repository / "personalscraper").mkdir(parents=True)
    (repository / "personalscraper" / "a.py").write_text("A = 1\n", encoding="utf-8")
    (repository / ".gitignore").write_text("local.py\n", encoding="utf-8")
    for command in (["init", "-q"], ["add", "-A"]):
        subprocess.run(["git", *command], cwd=repository, check=True, timeout=30)
    tool = tmp_path / "fake-tool"
    tool.write_text(FAKE_TOOL.replace("{folder}", str(tmp_path)), encoding="utf-8")
    tool.chmod(0o755)
    (tmp_path / "version").write_text("fake 1\n", encoding="utf-8")
    (tmp_path / "status").write_text("0\n", encoding="utf-8")
    return repository


def check(project: Path) -> subprocess.CompletedProcess[str]:
    """One check of the project through the wrapper.

    Args:
        project: The repository.

    Returns:
        The finished process.
    """
    tool = str(project.parent / "fake-tool")
    return subprocess.run(
        [sys.executable, str(SCRIPT), tool, "--", tool, "."],
        cwd=project,
        env={**os.environ, "HEAVY_HOME": str(project.parent / "home")},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def runs(project: Path) -> int:
    """How many times the fake tool checked.

    Args:
        project: The repository.

    Returns:
        The count.
    """
    log = project.parent / "runs"
    return len(log.read_text(encoding="utf-8").splitlines()) if log.exists() else 0


def test_the_same_tree_is_not_checked_twice_committed_or_not(project: Path) -> None:
    """A second check of an unchanged tree is skipped and says so; committing it changes no tree."""
    assert check(project).returncode == 0
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.org", "commit", "-qm", "c"],
        cwd=project,
        check=True,
        timeout=30,
    )

    second = check(project)

    assert second.returncode == 0, second.stderr
    assert "already green" in second.stdout
    assert runs(project) == 1


@pytest.mark.parametrize(
    "change",
    [
        pytest.param(("repository/personalscraper/a.py", "A = 2\n"), id="uncommitted"),
        pytest.param(("repository/personalscraper/b.py", "B = 1\n"), id="untracked"),
        pytest.param(("repository/personalscraper/local.py", "L = 1\n"), id="ignored-source"),
        pytest.param(("version", "fake 2\n"), id="tool-version"),
    ],
)
def test_a_change_of_the_tree_or_of_the_tool_is_checked(project: Path, change: tuple[str, str]) -> None:
    """Anything the check could read differently is checked again."""
    assert check(project).returncode == 0
    (project.parent / change[0]).write_text(change[1], encoding="utf-8")

    assert check(project).returncode == 0

    assert runs(project) == 2


def test_a_red_check_leaves_no_stamp(project: Path) -> None:
    """A failed check runs again, and keeps its exit code."""
    (project.parent / "status").write_text("3\n", encoding="utf-8")

    assert check(project).returncode == 3
    assert check(project).returncode == 3
    assert runs(project) == 2


def test_the_checkouts_own_index_is_left_alone(project: Path) -> None:
    """Naming the tree stages nothing."""
    (project / "personalscraper" / "b.py").write_text("B = 1\n", encoding="utf-8")

    check(project)

    status = subprocess.run(
        ["git", "status", "--porcelain"], cwd=project, capture_output=True, text=True, check=True, timeout=30
    )
    assert "?? personalscraper/b.py" in status.stdout


@pytest.mark.parametrize(
    ("command", "pure"),
    [
        ("python -m pytest tests/a.py -n 2", True),
        (".venv/bin/python -m pytest tests/a.py", True),
        ("uv run --locked --extra dev mypy personalscraper/", True),
        ("npx vitest run", True),
        ("npm run typecheck", True),
        ("make lint", True),
        ("npm run build", False),
        ("python -m pytest --junit-xml=r.xml", False),
        ("python -m pytest -m app_e2e tests/app_e2e", False),
        ("ruff check --fix .", False),
        ("ruff format .", False),
        ("sleep 30", False),
        ("python scripts/play.py", False),
    ],
)
def test_only_a_pure_check_is_ever_taken_for_another(command: str, pure: bool) -> None:
    """A command that writes, plays or reads outside its checkout is always run."""
    assert is_pure_check(command.split()) is pure


@pytest.mark.parametrize(
    ("script", "pure"),
    [
        ("cd webui/design && npx vitest run", True),
        ("npx vitest run > out.log", False),
        ("cd webui/design && npm test && npm run build", False),
    ],
)
def test_a_shell_line_is_pure_only_when_it_holds_one_check(script: str, pure: bool) -> None:
    """A `sh -c` line is read when it is one check, after at most a `cd`."""
    assert is_pure_check(["sh", "-c", script]) is pure


@pytest.mark.parametrize("script", ["scripts/pre-push", "Makefile"])
def test_the_push_hook_and_make_lint_check_through_the_stamp(script: str) -> None:
    """Ruff and mypy of the push and of `make lint` skip a tree already green."""
    lines = [
        line
        for line in (ROOT / script).read_text(encoding="utf-8").splitlines()
        if "--extra dev ruff" in line or "--extra dev mypy" in line
    ]

    assert len(lines) == 3
    through = re.compile(r"scripts/check_once\.py (?:ruff|mypy) -- |\bonce (?:ruff|mypy) ")
    assert all(through.search(line) for line in lines), lines


def test_a_checkout_without_the_wrapper_still_pushes(tmp_path: Path) -> None:
    """Git runs one hook for every worktree: one cut before the wrapper checks directly."""
    script = (ROOT / "scripts" / "pre-push").read_text(encoding="utf-8")
    function = script[script.index("once() {") : script.index("\n}\n", script.index("once() {")) + 3]

    result = subprocess.run(
        ["bash", "-c", f"{function}once ruff echo direct"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )

    assert (result.returncode, result.stdout) == (0, "direct\n"), result.stderr
