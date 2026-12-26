"""A label on a head that already passed harness-full must not replay the shards.

A Ready/Not Ready label dispatches `harness-full.yml` again at the same head, and the
four shards took 30 to 45 minutes to say what an earlier run had already said
(torrent-mate#1072). `scripts/harness-label-proof.py` names the earlier run the label's
run may rely on. The check is required, so every doubt must replay: the script writes
its output only for a success whose shards really ran and that nothing since contradicts.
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
SCRIPT = ROOT / "scripts" / "harness-label-proof.py"
WORKFLOW = ROOT / ".github" / "workflows" / "harness-full.yml"
HEAD = "a" * 40
CURRENT = 900
SHARDS_PASSED = {f"harness-full (shard {n}/4)": "success" for n in range(1, 5)}
SHARDS_SKIPPED = {"harness-full (shard ${{ matrix.shard }}/4)": "skipped"}


def _load() -> ModuleType:
    """Import the script by path (its file name has dashes).

    Returns:
        The loaded module.
    """
    spec = importlib.util.spec_from_file_location("harness_label_proof", SCRIPT)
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
    job_hours: dict[str, int] | None = None,
    status: str | None = None,
) -> dict[str, Any]:
    """One workflow run as the API lists it, with its jobs kept aside.

    Args:
        run_id: The run's id.
        hour: The hour its latest attempt started.
        conclusion: Its conclusion, or None while it is still running.
        jobs: Its jobs' conclusions by name; the four shards passed by default.
        ended: The hour it was last updated; the starting hour by default.
        job_hours: The hour a job's kept result started, when a re-run carried it over;
            the run's starting hour by default.
        status: Its status when it is neither completed nor in progress (`pending`: waiting
            in the concurrency group).

    Returns:
        The run.
    """
    return {
        "id": run_id,
        "head_sha": HEAD,
        "status": status or ("completed" if conclusion else "in_progress"),
        "conclusion": conclusion,
        "run_started_at": f"2026-01-01T{hour:02d}:00:00Z",
        "updated_at": f"2026-01-01T{hour if ended is None else ended:02d}:30:00Z",
        "html_url": f"https://example.test/runs/{run_id}",
        "jobs": SHARDS_PASSED if jobs is None else jobs,
        "job_hours": job_hours or {},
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
        if "/workflows/harness-full.yml/runs?" in path:
            assert f"head_sha={HEAD}" in path
            return {"total_count": len(listed), "workflow_runs": listed}
        run_id = int(path.split("/actions/runs/")[1].split("/")[0])
        run = next(run for run in listed if run["id"] == run_id)
        jobs = [
            {
                "name": name,
                "conclusion": conclusion,
                "started_at": f"2026-01-01T{run['job_hours'].get(name, run['hour']):02d}:00:00Z",
            }
            for name, conclusion in run["jobs"].items()
        ]
        return {"total_count": len(jobs), "jobs": jobs}

    return get


def _proof(
    get: Callable[[str], Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    attempt: str = "1",
) -> str:
    """Run the script's entry point and read what it handed the workflow.

    Args:
        get: The fake API.
        tmp_path: Where the step output goes.
        monkeypatch: Sets the runner's environment.
        attempt: The current run's attempt.

    Returns:
        The step output, empty when the shards must run.
    """
    output = tmp_path / "output"
    output.write_text("", encoding="utf-8")
    for name, value in {
        "GITHUB_REPOSITORY": "owner/name",
        "GITHUB_RUN_ID": str(CURRENT),
        "GITHUB_RUN_ATTEMPT": attempt,
        "GITHUB_OUTPUT": str(output),
        "HEAD_SHA": HEAD,
    }.items():
        monkeypatch.setenv(name, value)
    assert _load().main(get) == 0
    return output.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "runs",
    [
        pytest.param([_run(1, 10)], id="one-green-run"),
        pytest.param([_run(2, 9, "failure"), _run(1, 10)], id="red-then-green"),
        pytest.param(
            [_run(1, 10), _run(2, 11, jobs=SHARDS_SKIPPED)],
            id="green-then-a-run-that-ran-no-shard",
        ),
        # Two labels in a row: the second run waits in the pull request's concurrency group.
        pytest.param([_run(1, 10), _run(2, 11, None, {}, status="pending")], id="another-label's-run-waiting-behind"),
        # Three labels in a row: the third's run took the place of the second's, which GitHub
        # cancelled while it waited, before it ran a job.
        pytest.param([_run(1, 10), _run(2, 11, "cancelled", {})], id="another-label's-run-cancelled-while-it-waited"),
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
        # Beside this one, not behind it: a dispatch runs in the commit's group.
        pytest.param([_run(1, 10), _run(2, 11, None, status="queued")], id="one-queued-beside"),
        # Older than the green run, so the contradiction rule alone would not refuse it.
        pytest.param([_run(2, 9, None), _run(1, 10)], id="an-older-one-still-pending"),
        pytest.param([_run(1, 10), _run(2, 11, "failure")], id="green-then-red"),
        pytest.param([_run(1, 10), _run(2, 11, "cancelled")], id="green-then-cancelled"),
        pytest.param([_run(1, 10), _run(2, 11, "skipped")], id="green-then-skipped"),
        pytest.param([_run(2, 9, "failure", ended=11), _run(1, 10)], id="red-ending-after-the-green-started"),
        # One job of the green run re-run after the red: the shards' results predate it.
        pytest.param(
            [
                _run(2, 11, "failure"),
                _run(1, 12, job_hours={f"harness-full (shard {n}/4)": 10 for n in range(2, 5)}),
            ],
            id="red-buried-by-a-partial-re-run-of-an-older-green",
        ),
        pytest.param([_run(1, 10, jobs=SHARDS_SKIPPED)], id="draft-run-with-skipped-jobs"),
        pytest.param(
            [_run(1, 10, jobs={**SHARDS_PASSED, "harness-full (shard 3/4)": "skipped"})],
            id="one-shard-did-not-run",
        ),
        pytest.param([{**_run(1, 10), "head_sha": "b" * 40}], id="another-head-in-the-answer"),
    ],
)
def test_every_doubt_replays_the_shards(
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
        pytest.param(
            lambda path: {**_api([_run(1, 10)])(path), "total_count": 101},
            id="list-truncated",
        ),
    ],
)
def test_an_api_answering_oddly_replays_the_shards(
    get: Callable[[str], Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The script neither fails the job nor relies on a half-read answer."""
    assert _proof(get, tmp_path, monkeypatch) == ""


def test_a_rerun_replays_the_shards(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The current run is excluded from the proof, its own earlier red attempt with it."""
    assert _proof(_api([_run(1, 10)]), tmp_path, monkeypatch, attempt="2") == ""


@pytest.mark.parametrize(
    ("proof", "shards", "decided", "code"),
    [
        pytest.param("https://example.test/runs/1", "skipped", "1", 0, id="relies"),
        pytest.param("https://example.test/runs/1", "failure", "1", 1, id="a-red-shard-stays-red"),
        pytest.param("https://example.test/runs/1", "skipped", "0", 1, id="decided-by-an-earlier-attempt"),
        pytest.param("", "skipped", "1", 1, id="no-proof"),
        pytest.param("", "success", "1", 0, id="shards-passed"),
    ],
)
def test_the_required_check_reports_what_it_relies_on(proof: str, shards: str, decided: str, code: int) -> None:
    """The aggregate job is green without shards only on a proof decided in this attempt."""
    done = _aggregate(
        CHANGES="success",
        MAQUETTE="true",
        SHARDS=shards,
        PROOF=proof,
        DECIDED_ATTEMPT=decided,
        ATTEMPT="1",
    )
    assert done.returncode == code, done.stdout
    if proof and code == 0:
        assert proof in done.stdout


def _aggregate(**env: str) -> subprocess.CompletedProcess[str]:
    """Run the required job's shell as the runner does.

    Args:
        env: The step's variables.

    Returns:
        The finished process.
    """
    step = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]["harness-full"]["steps"][0]
    return subprocess.run(
        ["bash", "-e", "-c", step["run"]], env={**os.environ, **env}, capture_output=True, text=True, check=False
    )


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        pytest.param("failure", 1, id="failed"),
        pytest.param("cancelled", 1, id="timed-out-or-cancelled"),
        pytest.param("skipped", 0, id="a-draft"),
    ],
)
def test_the_required_check_is_red_when_the_changes_job_did_not_succeed(changes: str, code: int) -> None:
    """A `changes` job that died names no file list: nothing says the shards had nothing to run.

    A draft skips it on purpose, and keeps today's green.
    """
    jobs = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]
    done = _aggregate(CHANGES=changes, MAQUETTE="", SHARDS="skipped", PROOF="", DECIDED_ATTEMPT="", ATTEMPT="1")
    assert done.returncode == code, done.stdout
    assert jobs["harness-full"]["steps"][0]["env"]["CHANGES"] == "${{ needs.changes.result }}"


def test_the_shards_stand_down_only_on_a_proof_looked_up_for_a_label() -> None:
    """The lookup runs for a label alone, cannot fail its job, and only its output stops the shards."""
    jobs = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]
    lookup = next(step for step in jobs["changes"]["steps"] if step.get("id") == "proof")
    assert "github.event.action == 'labeled'" in lookup["if"]
    assert lookup["continue-on-error"] is True
    assert jobs["changes"]["outputs"]["proof"] == "${{ steps.proof.outputs.proof }}"
    assert "needs.changes.outputs.proof == ''" in " ".join(jobs["shards"]["if"].split())


def test_a_label_waits_for_the_heads_run_and_cancels_nothing() -> None:
    """One group per pull request: in a group of its own a label's run replayed the shards beside the head's run."""
    concurrency = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["concurrency"]
    assert concurrency["group"] == "harness-full-${{ github.event.pull_request.number || github.sha }}"
    assert concurrency["cancel-in-progress"] == (
        "${{ github.event_name == 'pull_request' && github.event.action != 'labeled' }}"
    )
