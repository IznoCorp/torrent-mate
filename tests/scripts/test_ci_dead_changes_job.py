"""A `changes` job that fails or is cancelled must not leave a required check satisfied.

`changes` is not a required check. When it died, the jobs of `ci.yml` that need it were
skipped, and `coverage-merge` went green doing nothing: both satisfy a required check.
`changes` now writes `read` in
its last step, and every job that filters its steps on it runs and fails without it.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"
JOBS: dict[str, Any] = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]
DEAD = "needs.changes.outputs.read != 'true'"
# `guards` and `secrets` filter nothing by path: a dead `changes` leaves them running in full.
FILTERED = [name for name in JOBS if name not in ("changes", "guards", "secrets")]


def test_changes_says_it_read_only_when_every_step_before_passed() -> None:
    """The word is the last step's, so a failed, timed out or cancelled job never writes it."""
    last = JOBS["changes"]["steps"][-1]
    assert JOBS["changes"]["outputs"]["read"] == "${{ steps.read.outputs.read }}"
    assert last["id"] == "read"
    assert "if" not in last and "continue-on-error" not in last
    assert last["run"] == 'echo "read=true" >> "$GITHUB_OUTPUT"'


@pytest.mark.parametrize("name", FILTERED)
def test_a_filtered_job_runs_when_changes_died(name: str) -> None:
    """Skipped would satisfy the required check, so no dependency's result may skip it.

    With `changes` alive, a job that waits for others still stands down on their red.
    """
    job = JOBS[name]
    condition = " ".join(job["if"].split())
    assert condition.startswith("(") and "&& !cancelled()" in condition, condition
    others = [need for need in job["needs"] if need != "changes"]
    # They run past a red or skipped dependency: `test` and `app-e2e` to be red themselves (a skipped
    # required check passes the branch rule), `coverage-merge` to stand down green with nothing to merge,
    # `test-proofs` to keep the proofs of the green shards and drop those of a red one.
    if name in ("app-e2e", "coverage-merge", "test", "test-proofs"):
        assert "always() && !cancelled()" in condition
    elif others:
        passed = " && ".join(f"needs.{need}.result == 'success'" for need in others)
        assert condition.endswith(f"&& !cancelled() && ({DEAD} || {passed})"), condition
    else:
        assert condition.endswith(") && !cancelled()"), condition


@pytest.mark.parametrize("changes", ["failure", "cancelled"])
@pytest.mark.parametrize("name", FILTERED)
def test_a_filtered_job_fails_when_changes_died_and_says_why(name: str, changes: str) -> None:
    """Its filtered steps would all stand down, which is a green check over nothing."""
    guard = next(step for step in JOBS[name]["steps"] if step.get("if") == DEAD)
    # Only the re-run guard may precede it: it fails too, and nothing else has run yet.
    assert JOBS[name]["steps"].index(guard) == 1
    assert "continue-on-error" not in guard
    assert guard["env"]["CHANGES"] == "${{ needs.changes.result }}"
    done = subprocess.run(
        ["bash", "-e", "-c", guard["run"]],
        env={**os.environ, "CHANGES": changes},
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 1, done.stdout
    assert f"The changes job ended '{changes}'" in done.stdout
