"""One whole CI per tree: what `ci.yml` must record, and what a push that relies on it still does.

`scripts/ci-tree-proof.py` (its refusals in `test_ci_tree_proof.py`) reads three things a pull
request run records in step names, and its green jobs. A pull request labelled `full-suite` must
therefore read every scope as a push does: a job whose steps stood down on the path filter reads
as success and tested nothing. A push that relies on such a run stops after `changes`, which
still writes the caches only develop's runs can share with every pull request.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml
from test_ci_tree_proof import THRESHOLD_STEP

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
JOBS: dict[str, Any] = WORKFLOW["jobs"]
LABELLED = "contains(github.event.pull_request.labels.*.name, 'full-suite')"
RELYING = "steps.tree_proof.outputs.proof != ''"
SCOPES = [name for name in JOBS["changes"]["outputs"] if name not in ("docs_only", "relied", "read")]


def _flat(text: str) -> str:
    """A block scalar on one line.

    Args:
        text: The value.

    Returns:
        One line.
    """
    return " ".join(text.split())


def _step(job: str, **wanted: str) -> dict[str, Any]:
    """The step of a job whose field holds `wanted`.

    Args:
        job: The job.
        **wanted: One field and the text it must contain.

    Returns:
        The step.
    """
    ((field, text),) = wanted.items()
    return next(step for step in JOBS[job]["steps"] if text in step.get(field, ""))


@pytest.mark.parametrize("scope", SCOPES)
def test_the_full_suite_label_reads_every_scope(scope: str) -> None:
    """The wave's one run does what develop's push would do, job by job.

    Args:
        scope: An output of `changes` the jobs filter their steps on.
    """
    assert f"{LABELLED} && 'true'" in _flat(JOBS["changes"]["outputs"][scope])


def test_the_full_suite_label_is_never_docs_only() -> None:
    """`docs_only` narrows: under the label it is false, as on a push."""
    assert f"{LABELLED} && 'false'" in _flat(JOBS["changes"]["outputs"]["docs_only"])


def test_the_run_records_that_it_read_every_scope() -> None:
    """The step's name is the record the proof reads; it succeeds under the label alone."""
    step = _step("changes", name="Scopes whole")
    assert step["name"] == "Scopes whole" and step["if"] == LABELLED
    assert "continue-on-error" not in step


def test_the_run_records_the_tree_it_tested() -> None:
    """Read from the checkout, a pull request's merge commit, never supposed from its head."""
    steps = JOBS["test-plan"]["steps"]
    read = _step("test-plan", id="tree")
    record = _step("test-plan", name="Tested tree")
    assert record["name"] == "Tested tree ${{ steps.tree.outputs.tree }}"
    checkout = _step("test-plan", uses="actions/checkout@")
    assert steps.index(checkout) < steps.index(read) < steps.index(record)
    assert "ref" not in checkout.get("with", {})
    assert "rev-parse 'HEAD^{tree}'" in read["run"]
    assert read["if"] == record["if"] == checkout["if"]


def test_the_tree_step_writes_the_checkouts_tree(tmp_path: Path) -> None:
    """The command itself, run as the runner runs it."""
    out = tmp_path / "output"
    subprocess.run(
        ["bash", "-e", "-c", _step("test-plan", id="tree")["run"]],
        cwd=ROOT,
        env={**os.environ, "GITHUB_OUTPUT": str(out)},
        check=True,
    )
    tree = subprocess.run(["git", "rev-parse", "HEAD^{tree}"], cwd=ROOT, capture_output=True, text=True, check=True)
    assert out.read_text(encoding="utf-8") == f"tree={tree.stdout}"


def test_the_coverage_step_the_proof_asks_for_exists() -> None:
    """A renamed step would refuse every proof; develop would run twice for ever."""
    assert _step("coverage-merge", name=THRESHOLD_STEP)["name"] == THRESHOLD_STEP


def test_a_push_asks_for_the_proof_in_its_first_job() -> None:
    """`changes` asks, with the whole commit checked out, and a failure to ask runs the CI."""
    step = _step("changes", id="tree_proof")
    assert step["if"] == "github.event_name == 'push'"
    assert step["run"] == "python3 scripts/ci-tree-proof.py rely"
    assert step["continue-on-error"] is True
    assert step["env"] == {
        "GH_TOKEN": "${{ github.token }}",
        "GH_REPO": "${{ github.repository }}",
        "CI_WHOLE_SUITE": "${{ vars.CI_WHOLE_SUITE }}",
    }
    checkouts = [s for s in JOBS["changes"]["steps"] if s.get("if") == "github.event_name == 'push'"]
    assert checkouts[0]["uses"].startswith("actions/checkout@")


def test_a_push_that_relies_stands_every_other_job_down() -> None:
    """The same output as the label gate: every job already carries its clause."""
    assert JOBS["changes"]["outputs"]["relied"] == (
        "${{ (steps.proof.outputs.proof || steps.tree_proof.outputs.proof) && github.run_attempt || '' }}"
    )


def test_a_push_that_relies_still_writes_the_shared_caches() -> None:
    """A cache saved by a pull request serves it alone: develop's run is the one every PR reads."""
    warming = [step for step in JOBS["changes"]["steps"] if step.get("if") == RELYING]
    assert warming and all(step.get("continue-on-error") is True for step in warming)
    assert any(step.get("uses") == "./.github/actions/locked-install" for step in warming)
    # Every npm cache key another job reads.
    wanted = {
        _flat(step["with"]["cache-dependency-path"])
        for name, job in JOBS.items()
        if name != "changes"
        for step in job["steps"]
        if step.get("uses", "").startswith("actions/setup-node@")
    }
    saved = {
        _flat(step["with"]["cache-dependency-path"])
        for step in warming
        if step.get("uses", "").startswith("actions/setup-node@")
    }
    assert saved == wanted


def test_nothing_more_than_reading_is_permitted() -> None:
    """The proof reads pull requests, commits and runs."""
    assert set(WORKFLOW["permissions"].values()) == {"read"}
    assert not any("permissions" in job for job in JOBS.values())
