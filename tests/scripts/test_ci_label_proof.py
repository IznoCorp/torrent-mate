"""A label that changes nothing of what the CI must do must not replay a CI that passed.

The label dispatches `ci.yml` again at the same head, so every required check went back
to pending for the length of a full CI, to say what an earlier run had already said
(torrent-mate#1083). `scripts/ci-label-proof.py` names the earlier run the label's run
may rely on; the `changes` job then filters nothing, and every job reports green with no
heavy step. The checks are required, so every doubt must replay.

Leaving draft replayed it too, on the very head the draft's run had passed (torrent-mate#1821,
2026-12-31): it looks for the proof like a label. What a run was asked (`full-suite`,
`coverage-rollback`) is recorded in a step's name, and a run asked something else is no proof.

Only `full-suite`, `coverage-rollback` and, on a draft, `run-ci-on-draft` change what the CI must
do: each replaces the head's run. Every other label waits for the head's
run in the pull request's concurrency group and relies on it; in a group of its own it found
that run still going and replayed the whole CI beside it.
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "ci-label-proof.py"
WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"
HEAD = "a" * 40
CURRENT = 900
TITLE = "fix: a pull request"
PASSED = {"changes": "success", "lint": "success", "test": "success"}
SKIPPED = dict.fromkeys(PASSED, "skipped")
ASKED = "Asked full-suite=false every-test=false coverage-rollback=false base=prod whole="


def _load() -> ModuleType:
    """Import the script by path (its file name has dashes).

    Returns:
        The loaded module.
    """
    spec = importlib.util.spec_from_file_location("ci_label_proof", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run(
    run_id: int,
    hour: int,
    conclusion: str | None = "success",
    jobs: dict[str, str] | None = None,
    ended: int | None = None,
    attempt: int = 1,
    job_hours: dict[str, int] | None = None,
    status: str | None = None,
    asked: str | None = ASKED,
) -> dict[str, Any]:
    """One workflow run as the API lists it, with its jobs kept aside.

    Args:
        run_id: The run's id.
        hour: The hour its latest attempt started.
        conclusion: Its conclusion, or None while it is still running.
        jobs: Its jobs' conclusions by name; all passed by default.
        ended: The hour it was last updated; the starting hour by default.
        attempt: Its latest attempt.
        job_hours: The hour a job's kept result started, when a re-run carried it over;
            the run's starting hour by default.
        status: Its status when it is neither completed nor in progress (`pending`: waiting
            in the concurrency group).
        asked: What it recorded it was asked; None for a run older than that record.

    Returns:
        The run.
    """
    return {
        "id": run_id,
        "head_sha": HEAD,
        "display_title": TITLE,
        "run_attempt": attempt,
        "status": status or ("completed" if conclusion else "in_progress"),
        "conclusion": conclusion,
        "run_started_at": f"2026-01-01T{hour:02d}:00:00Z",
        "updated_at": f"2026-01-01T{hour if ended is None else ended:02d}:30:00Z",
        "html_url": f"https://example.test/runs/{run_id}",
        "jobs": PASSED if jobs is None else jobs,
        "job_hours": job_hours or {},
        "asked": asked,
        "hour": hour,
    }


def _api(runs: list[dict[str, Any]]) -> Callable[[str], Any]:
    """A fake API answering the run list (the current run included) and each run's jobs.

    Args:
        runs: The earlier runs at the head.

    Returns:
        The reader the script calls with a path.
    """
    listed = [*runs, _run(CURRENT, 23, None, {})]

    def get(path: str) -> Any:
        if "/workflows/ci.yml/runs?" in path:
            assert f"head_sha={HEAD}" in path
            return {"total_count": len(listed), "workflow_runs": listed}
        run_id = int(path.split("/actions/runs/")[1].split("/")[0])
        run = next(run for run in listed if run["id"] == run_id)
        jobs = [
            {
                "name": name,
                "conclusion": conclusion,
                "steps": [{"name": run["asked"], "conclusion": conclusion}]
                if name == "changes" and run["asked"]
                else [],
                "started_at": f"2026-01-01T{run['job_hours'].get(name, run['hour']):02d}:00:00Z",
            }
            for name, conclusion in run["jobs"].items()
        ]
        return {"total_count": len(jobs), "jobs": jobs}

    return get


def _proof(get: Callable[[str], Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, attempt: str = "1") -> str:
    """Run the script's entry point and read what it handed the workflow.

    Args:
        get: The fake API.
        tmp_path: Where the step output goes.
        monkeypatch: Sets the runner's environment.
        attempt: The current run's attempt.

    Returns:
        The step output, empty when the CI must run.
    """
    output = tmp_path / "output"
    output.write_text("", encoding="utf-8")
    for name, value in {
        "GITHUB_REPOSITORY": "owner/name",
        "GITHUB_RUN_ID": str(CURRENT),
        "GITHUB_RUN_ATTEMPT": attempt,
        "GITHUB_OUTPUT": str(output),
        "HEAD_SHA": HEAD,
        "ASKED": ASKED,
    }.items():
        monkeypatch.setenv(name, value)
    assert _load().main(get) == 0
    return output.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "runs",
    [
        pytest.param([_run(1, 10)], id="one-green-run"),
        pytest.param([_run(2, 9, "failure"), _run(1, 10)], id="red-then-green"),
        pytest.param([_run(1, 10), _run(2, 11, jobs=SKIPPED)], id="green-then-a-run-that-ran-no-job"),
        # Two labels in a row: the second run waits in the pull request's concurrency group.
        pytest.param([_run(1, 10), _run(2, 11, None, {}, status="pending")], id="another-label's-run-waiting-behind"),
        # Three labels in a row: the third's run took the place of the second's, which GitHub
        # cancelled while it waited, before it ran a job.
        pytest.param([_run(1, 10), _run(2, 11, "cancelled", {})], id="another-label's-run-cancelled-while-it-waited"),
        # A label's run that relied on the green one: green without having run a job.
        pytest.param(
            [_run(1, 10), _run(2, 11, jobs={"changes": "success", "lint": "skipped", "test": "skipped"})],
            id="green-then-a-label's-run-that-relied",
        ),
        # A draft opened then given `run-ci-on-draft`: the `opened` run, all skipped,
        # ended after the real one had started (torrent-mate#1091).
        pytest.param(
            [_run(2, 9, "skipped", jobs=SKIPPED, ended=10), _run(1, 10)],
            id="a-draft's-skipped-run-ending-after-the-green-started",
        ),
    ],
)
def test_a_standing_success_is_relied_on(
    runs: list[dict[str, Any]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The label's run names the green run instead of replaying it."""
    assert _proof(_api(runs), tmp_path, monkeypatch) == "proof=https://example.test/runs/1\n"


@pytest.mark.parametrize(
    "runs",
    [
        pytest.param([], id="no-earlier-run"),
        pytest.param([_run(1, 10), _run(2, 11, None)], id="one-pending"),
        # Older than the green run, so the contradiction rule alone would not refuse it.
        pytest.param([_run(2, 9, None), _run(1, 10)], id="an-older-one-still-pending"),
        # Beside this one, not behind it: a run of another group (a dispatch, an older version
        # of the workflow) is a real test of the head, still running.
        pytest.param([_run(1, 10), _run(2, 11, None, status="queued")], id="one-queued-beside"),
        pytest.param([_run(1, 10), _run(2, 11, "failure")], id="green-then-red"),
        pytest.param([_run(1, 10), _run(2, 11, "cancelled")], id="green-then-cancelled"),
        pytest.param([_run(2, 9, "failure", ended=11), _run(1, 10)], id="red-ending-after-the-green-started"),
        # One job of the green run re-run after the red: the others' results predate it.
        pytest.param(
            [_run(2, 11, "failure"), _run(1, 12, attempt=2, job_hours={"lint": 10, "test": 10})],
            id="red-buried-by-a-partial-re-run-of-an-older-green",
        ),
        pytest.param([_run(1, 10, "failure")], id="red-only"),
        pytest.param([_run(1, 10, jobs=SKIPPED)], id="draft-run-with-skipped-jobs"),
        pytest.param([_run(1, 10, jobs={**PASSED, "test": "skipped"})], id="one-job-did-not-run"),
        pytest.param([_run(1, 10, jobs={})], id="no-job-listed"),
        # A label's run that relied is green without having run anything: it proves nothing.
        pytest.param(
            [_run(1, 10, jobs={"changes": "success", "lint": "skipped", "test": "skipped"})],
            id="only-a-run-that-relied",
        ),
        pytest.param([{**_run(1, 10), "head_sha": "b" * 40}], id="another-head-in-the-answer"),
        # What decides what a run tests: a green asked anything else is not this event's.
        pytest.param([_run(1, 10, asked=ASKED.replace("base=prod", "base=develop"))], id="green-for-another-base"),
        pytest.param([_run(1, 10, asked=ASKED + "true")], id="green-under-another-switch"),
        pytest.param([_run(1, 10, asked=ASKED.replace("suite=false", "suite=true"))], id="green-under-another-label"),
        pytest.param([_run(1, 10, asked=None)], id="green-but-it-did-not-say-what-it-was-asked"),
    ],
)
def test_every_doubt_replays_the_ci(
    runs: list[dict[str, Any]], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Anything short of a standing success leaves the output empty."""
    assert _proof(_api(runs), tmp_path, monkeypatch) == ""


def _unreadable(path: str) -> Any:
    """An API that fails.

    Args:
        path: Ignored.

    Raises:
        OSError: Always.
    """
    raise OSError("HTTP 502")


def _without_current(path: str) -> Any:
    """A stale API: its list holds a green run but not the run that is reading it.

    Args:
        path: The path asked for.

    Returns:
        The answer.
    """
    answer = _api([_run(1, 10)])(path)
    if "workflow_runs" not in answer:
        return answer
    runs = [run for run in answer["workflow_runs"] if run["id"] != CURRENT]
    return {"total_count": len(runs), "workflow_runs": runs}


@pytest.mark.parametrize(
    "get",
    [
        pytest.param(_unreadable, id="unreadable"),
        pytest.param(lambda path: {"message": "Not Found"}, id="not-a-run-list"),
        pytest.param(_without_current, id="current-run-not-listed"),
        pytest.param(lambda path: {**_api([_run(1, 10)])(path), "total_count": 101}, id="list-truncated"),
    ],
)
def test_an_api_answering_oddly_replays_the_ci(
    get: Callable[[str], Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The script neither fails the job nor relies on a half-read answer."""
    assert _proof(get, tmp_path, monkeypatch) == ""


def test_a_rerun_replays_the_ci(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The current run is excluded from the proof, its own earlier red attempt with it."""
    assert _proof(_api([_run(1, 10)]), tmp_path, monkeypatch, attempt="2") == ""


def _workflow() -> dict[str, Any]:
    """The parsed `ci.yml`.

    Returns:
        The workflow.
    """
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def _flat(text: str) -> str:
    """A folded expression on one line.

    Args:
        text: The expression.

    Returns:
        The expression, its whitespace collapsed.
    """
    return " ".join(text.split())


# The labels that change what the CI must do, and the event that carries any label.
CHANGING = ("full-suite", "every-test", "coverage-rollback")
LABEL_EVENT = "(github.event.action == 'labeled' || github.event.action == 'unlabeled')"


def test_every_label_that_changes_nothing_looks_for_a_proof() -> None:
    """So does leaving draft; a label that changes the CI re-dispatches it, and the lookup cannot fail its job."""
    workflow = _workflow()
    steps = workflow["jobs"]["changes"]["steps"]
    unchanged = " && ".join(f"github.event.label.name != '{label}'" for label in CHANGING)
    lookup = next(step for step in steps if step.get("id") == "proof")
    checkout = next(step for step in steps if step.get("uses", "").startswith("actions/checkout@"))
    for step in (checkout, lookup):
        assert _flat(step["if"]) == (
            "github.event.action == 'ready_for_review' || "
            f"({LABEL_EVENT} && (github.event.label.name != 'run-ci-on-draft' || "
            f"github.event.pull_request.draft == false) && {unchanged})"
        )
        assert step["continue-on-error"] is True
    assert lookup["run"] == "python3 scripts/ci-label-proof.py"
    recorded = next(step for step in steps if step.get("name", "").startswith("Asked "))
    assert _flat(lookup["env"]["ASKED"]) == _flat(recorded["name"])
    for input_ in (*(f"labels.*.name, '{label}'" for label in CHANGING), "github.base_ref", "vars.CI_WHOLE_SUITE"):
        assert input_ in recorded["name"], input_
    assert recorded["if"] == "github.event_name == 'pull_request'"
    assert workflow["permissions"] == {"contents": "read", "pull-requests": "read", "actions": "read"}
    # No run is told from another by its title any more.
    assert "run-name" not in workflow


def test_a_label_that_changes_nothing_waits_for_the_heads_run_and_cancels_nothing() -> None:
    """One group per pull request: in a group of its own a label's run replayed the CI beside the head's run."""
    concurrency = _workflow()["concurrency"]
    assert concurrency["group"] == "ci-${{ github.event.pull_request.number || github.sha }}"
    changing = " || ".join(f"github.event.label.name == '{label}'" for label in CHANGING)
    assert _flat(concurrency["cancel-in-progress"]) == (
        "${{ github.event_name == 'pull_request' && ( "
        "(github.event.action != 'labeled' && github.event.action != 'unlabeled' && "
        "github.event.action != 'ready_for_review') || "
        f"(github.event.label.name == 'run-ci-on-draft' && github.event.pull_request.draft) || {changing}) }}}}"
    )


def test_the_trigger_still_dispatches_on_a_label() -> None:
    """`run-ci-on-draft`, `full-suite` and `coverage-rollback` are read from the event that carries them."""
    # PyYAML reads the key `on` as the boolean True.
    types = _workflow()[True]["pull_request"]["types"]
    assert set(types) == {"labeled", "unlabeled", "ready_for_review", "opened", "synchronize", "reopened"}


def test_a_relied_head_filters_nothing_and_every_step_stands_down() -> None:
    """A step added without a condition on `changes` would run on every label."""
    jobs = _workflow()["jobs"]
    filters = [step for step in jobs["changes"]["steps"] if step.get("uses", "").startswith("dorny/paths-filter@")]
    ids = [step.get("id") for step in jobs["changes"]["steps"]]
    assert len(filters) == 2
    for step in filters:
        assert step["if"] == "github.event_name == 'pull_request' && steps.proof.outputs.proof == ''"
        assert ids.index("proof") < ids.index(step["id"])
    assert jobs["changes"]["outputs"]["relied"] == (
        "${{ (steps.proof.outputs.proof || steps.tree_proof.outputs.proof) && github.run_attempt || '' }}"
    )
    for name, job in jobs.items():
        if name == "changes":
            continue
        assert "changes" in job["needs"], name
        for step in job["steps"]:
            assert "needs.changes.outputs." in step.get("if", ""), f"{name}: {step}"


@pytest.mark.parametrize("name", [name for name in _workflow()["jobs"] if name != "changes"])
def test_a_job_re_run_alone_does_not_keep_the_old_decision(name: str) -> None:
    """Its `changes` outputs are an earlier attempt's: it runs in full, or it is red."""
    job = _workflow()["jobs"][name]
    first = job["steps"][0]
    if first["if"] == "needs.changes.outputs.relied != github.run_attempt":
        # Nothing here is filtered by path, so the job runs in full on the new attempt.
        assert all("needs.changes.outputs.relied != github.run_attempt" in step["if"] for step in job["steps"])
        # And a `changes` job that dies does not skip it.
        assert "!cancelled()" in job["if"]
        return
    assert first["if"] == "needs.changes.outputs.relied != '' && needs.changes.outputs.relied != github.run_attempt"
    done = subprocess.run(
        ["bash", "-e", "-c", first["run"]], env={**os.environ}, capture_output=True, text=True, check=False
    )
    assert done.returncode == 1, done.stdout
