"""A label that changes nothing, on a head that already passed, costs no runner: its jobs are skipped.

`scripts/ci-label-proof.py` already let such a label's run rely on an earlier green run,
but only the STEPS stood down: all thirteen other jobs still queued for a runner to report green
in three seconds, twice per swap (torrent-mate#1478: 28 queued jobs for one minute of work). The
`changes` job looks the proof up once and writes `relied`; every other job carries, in its
JOB-level `if`, `needs.changes.outputs.relied != github.run_attempt`, so GitHub skips it with no
runner when `relied` is this attempt's number, and runs it for every other value.

The checks are required: a job added without the condition would queue again, and a condition
that stood a job down on a doubt would let a red head turn green by a label. Both are pinned here.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml
from test_ci_label_proof import _api, _proof, _run

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"
CLAUSE = "needs.changes.outputs.relied != github.run_attempt"
# The condition every job opens with: the draft gate and the clause in ONE parenthesised group,
# so the clause is a conjunct of the group the other jobs' conditions all start from, and the
# rest of the condition (`always()`, `!cancelled()`, the dependencies' results) stays as it was.
GATE = (
    "((github.event_name == 'push' || github.event.pull_request.draft == false || "
    "(github.event.action == 'labeled' && "
    """contains(fromJSON('["run-ci-on-draft", "full-suite", "every-test", "coverage-rollback"]'), """
    "github.event.label.name) && "
    "contains(github.event.pull_request.labels.*.name, 'run-ci-on-draft'))) && " + CLAUSE + ") && "
)
# The checks develop's branch ruleset requires of a pull request (rulesets/24360523, read
# 2026-12-28).
REQUIRED_HERE = {
    "licenses",
    "lint",
    "secrets",
    "security",
    "typecheck",
    "design-gaps",
    "coverage-merge",
    "test",
    "frontend",
    "app-e2e",
    "app-e2e-shard",
    "guards",
}


def _jobs() -> dict[str, Any]:
    """The parsed workflow's jobs.

    Returns:
        The jobs by key.
    """
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]


def _condition(job: str) -> str:
    """A job's `if` on one line.

    Args:
        job: The job's key.

    Returns:
        The condition, its folded line breaks collapsed.
    """
    return " ".join(str(_jobs()[job].get("if", "")).split())


def _stands_down(relied: str, attempt: int) -> bool:
    """What the clause says, with GitHub's loose comparison of a string and a number.

    GitHub reads a string as a number to compare it with one (an empty string is 0), so the
    job output `'1'` equals attempt 1 and `''` equals nothing.

    Args:
        relied: The `changes` job's `relied` output.
        attempt: `github.run_attempt`.

    Returns:
        True when the job is skipped.
    """
    return not (float(relied or 0) != attempt)


OTHER_JOBS = [name for name in _jobs() if name != "changes"]


@pytest.mark.parametrize("job", OTHER_JOBS)
def test_every_job_but_changes_stands_down_at_job_level_on_a_relied_head(job: str) -> None:
    """A job without the clause queues for a runner on every label of a green head.

    Args:
        job: The job's key.
    """
    condition = _condition(job)
    assert condition.startswith(GATE), (
        f"the `{job}` job does not open with the draft gate and `{CLAUSE}` in one group, so it takes a "
        f"runner on a label whose head already passed. Its `if` reads: {condition!r}"
    )
    assert condition.count(CLAUSE) == 1, condition


def test_the_job_that_looks_for_the_proof_never_waits_for_itself() -> None:
    """`changes` writes `relied`; a clause on it would read an output that does not exist yet."""
    assert "relied" not in _condition("changes")
    assert _jobs()["changes"].get("needs") is None


@pytest.mark.parametrize("job", OTHER_JOBS)
def test_the_clause_reads_the_changes_job(job: str) -> None:
    """The clause is evaluated before any step: it needs `changes` among the job's needs.

    Args:
        job: The job's key.
    """
    assert "changes" in _jobs()[job]["needs"]


def test_the_job_level_condition_is_the_one_gate_not_a_step_condition() -> None:
    """The decision is `relied` alone: no job reads the proof step or its URL itself."""
    for name, job in _jobs().items():
        if name == "changes":
            continue
        for step in job["steps"]:
            assert "steps.proof" not in step.get("if", ""), (name, step)


@pytest.mark.parametrize(
    ("relied", "attempt", "stands_down"),
    [
        pytest.param("1", 1, True, id="a-proof-on-the-first-attempt-stands-every-job-down"),
        pytest.param("", 1, False, id="no-proof-runs-every-job"),
        pytest.param("1", 2, False, id="a-re-run-runs-and-its-first-step-refuses"),
        pytest.param("", 2, False, id="a-re-run-with-no-proof-runs"),
    ],
)
def test_only_a_proof_on_this_attempt_stands_a_job_down(relied: str, attempt: int, stands_down: bool) -> None:
    """The clause's truth table; any doubt (an empty `relied`) is a job that runs.

    Args:
        relied: The `changes` job's `relied` output.
        attempt: `github.run_attempt`.
        stands_down: Whether the job is skipped.
    """
    assert _stands_down(relied, attempt) is stands_down


def test_relied_is_empty_unless_a_proof_step_wrote_one() -> None:
    """The output is the attempt number only when the label's or the tree's proof is not empty."""
    output = _jobs()["changes"]["outputs"]["relied"]
    assert output == "${{ (steps.proof.outputs.proof || steps.tree_proof.outputs.proof) && github.run_attempt || '' }}"


@pytest.mark.parametrize(
    "runs",
    [
        pytest.param([_run(1, 10, "failure")], id="the-only-run-is-red"),
        pytest.param([_run(1, 10), _run(2, 11, "failure")], id="green-then-red"),
        pytest.param([_run(2, 9, "failure", ended=11), _run(1, 10)], id="a-red-ending-after-the-green-started"),
        pytest.param([_run(1, 10, "cancelled")], id="the-only-run-is-cancelled"),
        pytest.param([_run(1, 10, None)], id="the-only-run-is-still-going"),
        pytest.param([], id="the-head-never-ran"),
    ],
)
def test_a_head_that_did_not_pass_never_stands_a_job_down(
    runs: list[dict[str, Any]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The proof script writes nothing, so `relied` is empty and every job runs.

    Args:
        runs: The earlier runs at the head, none of them a standing success.
        tmp_path: Where the step output goes.
        monkeypatch: Sets the runner's environment.
    """
    proof = _proof(_api(runs), tmp_path, monkeypatch)
    assert proof == ""
    relied = "1" if proof else ""
    assert _stands_down(relied, 1) is False


def test_a_required_check_is_a_job_that_reports_a_conclusion() -> None:
    """A required name that is no job of this workflow would sit « expected » for ever."""
    assert REQUIRED_HERE <= set(_jobs())
    for name in REQUIRED_HERE:
        assert _condition(name), f"`{name}` has no job-level condition: it would never report skipped"


def test_a_standing_down_job_reports_even_when_its_dependencies_were_skipped() -> None:
    """A job that reads other jobs' results with `always()` or `!cancelled()` must still evaluate.

    Without one of them, a job whose `needs` were skipped is skipped for THAT reason, which a
    required check can read as « expected » instead of skipped.
    """
    for name in OTHER_JOBS:
        condition = _condition(name)
        assert "!cancelled()" in condition, f"{name}: {condition!r}"
