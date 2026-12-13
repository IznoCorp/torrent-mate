"""v0 is gone in one block: no ``personalscraper.web``, no ``frontend/``, no v0 command (K9 P16).

v1's switchover deletes v0 whole (k9 DESIGN § 6): its package, its application, its tests,
its commands and everything that builds, checks or runs them. Three readings hold it:

- no tracked file lies under v0's folders;
- no tracked Python module imports ``personalscraper.web``;
- nothing that builds, checks or runs the project (Make, CI, the git hooks, ``pyproject.toml``,
  PM2's ecosystem) names ``frontend/`` or ``personalscraper/web``.

A comment that cites a past path with ``git show <sha>:frontend/...`` reads history and is not v0.
"""

from __future__ import annotations

import ast
import re
import subprocess
from pathlib import Path

from typer.main import get_command

_ROOT = Path(__file__).resolve().parents[2]

#: v0's folders: its package, its application and its tests.
_V0_FOLDERS = ("personalscraper/web/", "frontend/", "tests/web/")

#: The files that build, check or run the project.
_WIRING = (
    "Makefile",
    "pyproject.toml",
    "ecosystem.config.js",
    "hooks/",
    "scripts/pre-push",
    ".github/workflows/",
)

#: A path into v0's application or package, not a word ending in ``frontend``.
_V0_PATH = re.compile(r"(?<![\w-])(?:frontend/|personalscraper/web\b)")

#: v0's commands, gone with it.
_V0_COMMANDS = ("watch", "watch-now", "schedule")


def _tracked() -> list[str]:
    """List the repository's tracked files.

    Returns:
        Their paths, relative to the repository's root.
    """
    out = subprocess.run(["git", "ls-files"], cwd=_ROOT, capture_output=True, text=True, check=True).stdout
    return out.splitlines()


def _imports_v0(source: str) -> bool:
    """Say whether a module imports ``personalscraper.web`` in any form.

    Args:
        source: The module's source.

    Returns:
        True when an ``import`` or ``from`` names ``personalscraper.web`` or a module under it.
    """
    for node in ast.walk(ast.parse(source)):
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module is not None and node.level == 0:
            names = [node.module, *(f"{node.module}.{alias.name}" for alias in node.names)]
        if any(name == "personalscraper.web" or name.startswith("personalscraper.web.") for name in names):
            return True
    return False


def test_no_file_lies_under_v0s_folders() -> None:
    """No tracked file is under ``personalscraper/web/``, ``frontend/`` or ``tests/web/``."""
    left = [path for path in _tracked() if path.startswith(_V0_FOLDERS)]
    assert left == [], f"v0's files are still tracked: {left[:10]} (+{max(len(left) - 10, 0)})"


def test_no_module_imports_v0() -> None:
    """No tracked Python module imports ``personalscraper.web``."""
    importers = [
        path for path in _tracked() if path.endswith(".py") and _imports_v0((_ROOT / path).read_text(encoding="utf-8"))
    ]
    assert importers == [], f"modules still importing personalscraper.web: {importers}"


def test_nothing_that_builds_or_runs_names_v0() -> None:
    """Make, CI, the hooks, ``pyproject.toml`` and PM2's ecosystem name no path of v0."""
    named = [
        f"{path}:{number}"
        for path in _tracked()
        if path.startswith(_WIRING) and (_ROOT / path).is_file()
        for number, line in enumerate((_ROOT / path).read_text(encoding="utf-8").splitlines(), start=1)
        if _V0_PATH.search(line)
    ]
    assert named == [], f"wiring still naming v0: {named}"


def test_v0s_commands_are_gone() -> None:
    """The CLI has no ``watch``, ``watch-now`` nor ``schedule``, and ``web`` is v1's one command, with no subcommand."""
    from personalscraper.cli import app

    root = get_command(app)
    commands = root.commands  # type: ignore[attr-defined]
    assert [name for name in _V0_COMMANDS if name in commands] == []
    assert not hasattr(commands["web"], "commands"), "web is still a group (set-password, serve-v1)"
