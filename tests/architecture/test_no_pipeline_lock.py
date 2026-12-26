"""The global ``pipeline.lock`` file's code is gone (pipeline-lock-prep P9, DESIGN § 2.10).

The exclusion of the staging and the library is the supervisor's admission, recorded in ``app.db``, and the
narrow locks of the parallel work (item, disk, library folder). No code takes, reads or names the global file,
with one exception: v0's own readers, which look at *v0's* data folder, not this version's, and leave with
the reprise (``app/reprise/plan.py``) and the release preflight (``scripts/release_preflight.py``).

Two readings hold it:

- the literal ``pipeline.lock`` and the names of the file's machinery appear in no tracked Python file but
  those two readers and their tests;
- the detached-runner queue (``app/run_queue.py``) is gone, and no module imports it.
"""

from __future__ import annotations

import ast
import subprocess
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]

#: What names the file, or the machinery that took it.
_FORBIDDEN = ("pipeline.lock", "acquire_pipeline_lock", "PARENT_LOCK_ENV", "command_under_parent_lock")

#: v0's readers, and the tests that hold them: they read v0's file in v0's data folder.
_V0_READERS = frozenset(
    {
        "personalscraper/app/reprise/plan.py",
        "scripts/release_preflight.py",
        "tests/scripts/test_release_preflight.py",
        "tests/scripts/test_switchover_settings.py",
        "tests/unit/app/reprise/test_back.py",
        "tests/unit/app/reprise/test_refusals.py",
        # This file names what it forbids.
        "tests/architecture/test_no_pipeline_lock.py",
    }
)

_QUEUE_MODULE = "personalscraper.app.run_queue"


def _tracked_python() -> list[str]:
    """List the repository's tracked Python files that still exist.

    Returns:
        Their paths, relative to the repository's root.
    """
    out = subprocess.run(["git", "ls-files", "*.py"], cwd=_ROOT, capture_output=True, text=True, check=True).stdout
    return [path for path in out.splitlines() if (_ROOT / path).is_file()]


def test_no_python_file_names_the_global_lock_but_v0_readers() -> None:
    """The literal and the names of the file's machinery appear in no tracked ``.py`` but v0's readers."""
    offenders = []
    for path in _tracked_python():
        if path in _V0_READERS:
            continue
        text = (_ROOT / path).read_text(encoding="utf-8")
        found = [name for name in _FORBIDDEN if name in text]
        if found:
            offenders.append(f"{path}: {', '.join(found)}")
    assert not offenders, "the global lock is gone, these files still name it:\n" + "\n".join(offenders)


def test_run_queue_is_gone_and_imported_by_no_module() -> None:
    """``app/run_queue.py`` no longer exists and no tracked module imports it."""
    assert not (_ROOT / "personalscraper/app/run_queue.py").exists()
    importers = []
    for path in _tracked_python():
        tree = ast.parse((_ROOT / path).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module is not None and node.level == 0:
                names = [node.module, *(f"{node.module}.{alias.name}" for alias in node.names)]
            if any(name == _QUEUE_MODULE or name.startswith(_QUEUE_MODULE + ".") for name in names):
                importers.append(path)
                break
    assert not importers, f"modules still import the run queue: {importers}"
