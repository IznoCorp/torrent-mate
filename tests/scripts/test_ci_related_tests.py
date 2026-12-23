"""The `test` check passes only when every shard its plan asked for passed.

`.github/workflows/ci.yml` runs the Python tests in three jobs: `test-plan` chooses
(scripts/choose-tests.py), `test-shard` runs one matrix leg per shard, and `test` — the
required check, its name read by develop's branch rules and scripts/promote.sh — says
whether the plan was honoured. A skipped required check would satisfy the branch rule, so
`test` runs whatever its dependencies ended and is red unless the shards passed.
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


def _flat(text: str) -> str:
    """A condition with its folded line breaks collapsed.

    Args:
        text: The condition.

    Returns:
        One line.
    """
    return " ".join(text.split())


def _verdict(plan: str, mode: str, shards: str) -> subprocess.CompletedProcess[str]:
    """Run the `test` job's verdict step as the runner would.

    Args:
        plan: `needs.test-plan.result`.
        mode: The plan's mode (empty when it gave none).
        shards: `needs.test-shard.result`.

    Returns:
        The finished step.
    """
    step = next(step for step in JOBS["test"]["steps"] if step.get("name") == "Every shard the plan asked for passed")
    env = {**os.environ, "PLAN": plan, "MODE": mode, "LINE": f"the plan line ({mode})", "SHARDS": shards}
    return subprocess.run(["bash", "-e", "-c", step["run"]], env=env, capture_output=True, text=True, check=False)


@pytest.mark.parametrize(
    ("plan", "mode", "shards", "code", "said"),
    [
        pytest.param("success", "related", "success", 0, "Every shard passed", id="shards-passed"),
        pytest.param("success", "whole", "success", 0, "Every shard passed", id="whole-passed"),
        pytest.param("success", "related", "failure", 1, "test-shard ended 'failure'", id="a-shard-failed"),
        pytest.param("success", "whole", "skipped", 1, "test-shard ended 'skipped'", id="shards-skipped"),
        pytest.param("success", "whole", "cancelled", 1, "test-shard ended 'cancelled'", id="a-shard-cancelled"),
        pytest.param("failure", "", "skipped", 1, "test-plan job ended 'failure'", id="plan-failed"),
        pytest.param("cancelled", "", "skipped", 1, "test-plan job ended 'cancelled'", id="plan-cancelled"),
        pytest.param("success", "", "success", 1, "with no plan", id="plan-gave-no-mode"),
        pytest.param("success", "none", "success", 0, "The plan runs no test", id="plan-runs-nothing"),
        pytest.param("success", "relied", "success", 0, "relied run's", id="label-relies"),
    ],
)
def test_the_required_check_is_red_unless_the_plan_was_honoured(
    plan: str, mode: str, shards: str, code: int, said: str
) -> None:
    """A shard failed, skipped or cancelled, or no plan at all: red, and it says why."""
    done = _verdict(plan, mode, shards)
    assert done.returncode == code, done.stdout
    assert said in done.stdout
    if mode:
        assert f"the plan line ({mode})" in done.stdout


def test_the_required_check_runs_whatever_its_dependencies_ended() -> None:
    """`always()`: a red or skipped shard must not skip `test`, which would pass the branch rule."""
    job = JOBS["test"]
    assert job["name"] == "test"
    assert set(job["needs"]) == {"changes", "test-plan", "test-shard"}
    assert _flat(job["if"]).endswith("&& always() && !cancelled()")


def test_a_relied_label_run_mirrors_the_relied_runs_test() -> None:
    """A label event with nothing new to run waits for the earlier run's `test` and takes its verdict."""
    steps = JOBS["test"]["steps"]
    wait = next(step for step in steps if step.get("name") == "The relied run's test passed")
    assert wait["if"] == "needs.changes.outputs.relied == '' && needs.test-plan.outputs.mode == 'relied'"
    assert wait["run"] == 'python3 scripts/choose-tests.py wait --run "$RELIED_RUN"'
    assert wait["env"]["RELIED_RUN"] == "${{ needs.test-plan.outputs.relied_run }}"


def test_the_plan_reads_the_diff_the_labels_and_the_event() -> None:
    """The chooser gets the whole history, the base, the head, the labels and the label action."""
    steps = JOBS["test-plan"]["steps"]
    checkout = next(step for step in steps if step.get("uses", "").startswith("actions/checkout@"))
    assert checkout["with"]["fetch-depth"] == 0
    plan = next(step for step in steps if step.get("id") == "plan")
    command = _flat(plan["run"])
    assert command.startswith("python3 scripts/choose-tests.py plan --out test-plan")
    for option in ("--event", "--action", "--base-ref", "--labels", "--base", "--head"):
        assert f"{option} " in command
    assert plan["env"]["ACTION"] == "${{ github.event.action }}"
    assert plan["env"]["LABELS"] == "${{ join(github.event.pull_request.labels.*.name, ',') }}"
    # The step whose name records the mode, read back by a later label event at this head.
    assert any(step.get("name") == "Plan mode ${{ steps.plan.outputs.mode }}" for step in steps)
    assert JOBS["test-plan"]["outputs"]["relied_run"] == "${{ steps.plan.outputs.relied_run }}"


def test_each_shard_runs_its_own_list_and_reports_its_coverage_and_times() -> None:
    """One leg per shard, none cancelled by another's red; `["none"]` when the plan runs nothing."""
    job = JOBS["test-shard"]
    assert job["strategy"]["fail-fast"] is False
    assert job["strategy"]["matrix"]["shard"] == "${{ fromJSON(needs.test-plan.outputs.shards || '[\"none\"]') }}"
    run = next(step["run"] for step in job["steps"] if "pytest" in step.get("run", ""))
    assert 'python -m pytest "@test-plan/shard-$SHARD.txt"' in run and "--junitxml=junit.xml" in run
    names = [step.get("with", {}).get("name") for step in job["steps"]]
    assert "coverage-${{ matrix.shard }}" in names and "junit-${{ matrix.shard }}" in names


def test_coverage_is_judged_on_the_whole_suite_only() -> None:
    """A related run's coverage is partial: the threshold and the upload read the combined shards of a whole run."""
    steps = JOBS["coverage-merge"]["steps"]
    check = next(step for step in steps if step.get("name") == "Check coverage against pyproject threshold")
    assert "needs.test.outputs.mode == 'whole'" in check["if"]
    assert "coverage combine coverage-*/coverage.dat" in check["run"]
    download = next(step for step in steps if step.get("uses", "").startswith("actions/download-artifact@"))
    assert download["with"]["pattern"] == "coverage-*"
    assert JOBS["test"]["outputs"]["mode"] == "${{ needs.test-plan.outputs.mode }}"


def test_the_plan_reads_the_repository_switch() -> None:
    """The repository variable `CI_WHOLE_SUITE` reaches the chooser: one switch, no pull request."""
    plan = next(step for step in JOBS["test-plan"]["steps"] if step.get("id") == "plan")
    assert plan["env"]["CI_WHOLE_SUITE"] == "${{ vars.CI_WHOLE_SUITE }}"
