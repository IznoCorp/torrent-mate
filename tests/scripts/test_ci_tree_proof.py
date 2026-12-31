"""One whole CI per tree: develop's push run relies on the pull request's, or runs whole.

`scripts/ci-tree-proof.py` names the pull request's CI run that already tested develop's new
commit: the same git tree, the whole suite, every scope read, every job green. The `changes`
job of a push asks it, and `scripts/promote.sh` asks it again before a deployment. Each way of
being in doubt must be refused: a refusal runs the tests, a wrong « yes » deploys untested code.
"""

from __future__ import annotations

import importlib.util
import json
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "ci-tree-proof.py"
COMMIT = "c" * 40
HEAD = "a" * 40
TREE = "7" * 40
OTHER = "9" * 40
_API = "repos/{owner}/{repo}"
PULLS = f"{_API}/commits/{COMMIT}/pulls"
RUNS = f"{_API}/actions/workflows/ci.yml/runs?head_sha={HEAD}&per_page=100"
HEAD_COMMIT = f"{_API}/git/commits/{HEAD}"
THRESHOLD_STEP = "Check coverage against pyproject threshold"


def _load() -> ModuleType:
    """Import the script by path (its file name has dashes).

    Returns:
        The loaded module.
    """
    spec = importlib.util.spec_from_file_location("ci_tree_proof", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def jobs_path(run_id: int) -> str:
    """The API path of a run's jobs.

    Args:
        run_id: The run.

    Returns:
        The path.
    """
    return f"{_API}/actions/runs/{run_id}/jobs?filter=latest&per_page=100"


def whole_jobs(tested: str = TREE) -> list[dict[str, Any]]:
    """The jobs of a whole, green pull request run that recorded what it tested.

    Args:
        tested: The tree its `test-plan` recorded.

    Returns:
        The jobs.
    """

    def job(name: str, *steps: str) -> dict[str, Any]:
        return {
            "name": name,
            "conclusion": "success",
            "started_at": "2026-12-30T10:00:00Z",
            "steps": [{"name": step, "conclusion": "success"} for step in steps],
        }

    return [
        job("changes", "Scopes whole"),
        job("lint"),
        job("test-plan", f"Tested tree {tested}", "Plan mode whole"),
        *[job(f"test-shard ({n})") for n in range(1, 5)],
        job("test"),
        job("app-e2e"),
        job("coverage-merge", THRESHOLD_STEP),
    ]


def run(run_id: int = 11, **changes: Any) -> dict[str, Any]:
    """A workflow run at the head, as the API lists it.

    Args:
        run_id: Its id.
        **changes: Fields that differ from a completed, green pull request run.

    Returns:
        The run.
    """
    return {
        "id": run_id,
        "head_sha": HEAD,
        "event": "pull_request",
        "status": "completed",
        "conclusion": "success",
        "run_started_at": "2026-12-30T10:00:00Z",
        "updated_at": "2026-12-30T10:30:00Z",
        "html_url": f"https://github.test/actions/runs/{run_id}",
        **changes,
    }


def answers() -> dict[str, Any]:
    """The API of a commit whose pull request proved it: one merged PR, one whole green run.

    Returns:
        Path to answer.
    """
    pull = {
        "number": 42,
        "merge_commit_sha": COMMIT,
        "merged_at": "2026-12-30T11:00:00Z",
        "base": {"ref": "develop"},
        "head": {"sha": HEAD},
    }
    jobs = whole_jobs()
    return {
        PULLS: [pull],
        HEAD_COMMIT: {"tree": {"sha": TREE}},
        RUNS: {"total_count": 1, "workflow_runs": [run()]},
        jobs_path(11): {"total_count": len(jobs), "jobs": jobs},
    }


def reader(data: dict[str, Any]) -> Callable[[str], Any]:
    """An API reader over `data`; a path it does not hold cannot be read.

    Args:
        data: Path to answer.

    Returns:
        The reader.
    """

    def get(path: str) -> Any:
        if path not in data:
            raise OSError(f"HTTP 502 {path}")
        return json.loads(json.dumps(data[path]))

    return get


def _job(data: dict[str, Any], name: str) -> dict[str, Any]:
    """The job of run 11 named `name`.

    Args:
        data: The API.
        name: The job's name.

    Returns:
        The job.
    """
    return next(job for job in data[jobs_path(11)]["jobs"] if job["name"] == name)


def _drop_step(data: dict[str, Any], job: str, step: str) -> None:
    """Remove a step from a job of run 11.

    Args:
        data: The API.
        job: The job's name.
        step: The step's name.
    """
    _job(data, job)["steps"] = [s for s in _job(data, job)["steps"] if s["name"] != step]


def _later(data: dict[str, Any], **changes: Any) -> None:
    """Add a later run at the head, with one job.

    Args:
        data: The API.
        **changes: The later run's fields.
    """
    later = run(12, run_started_at="2026-12-30T10:40:00Z", updated_at="2026-12-30T10:50:00Z", **changes)
    data[RUNS] = {"total_count": 2, "workflow_runs": [later, run()]}
    data[jobs_path(12)] = {
        "total_count": 1,
        "jobs": [{"name": "changes", "conclusion": later["conclusion"], "started_at": "x", "steps": []}],
    }


def test_the_run_that_tested_the_same_tree_is_the_proof() -> None:
    """The whole, green pull request run at the head, of the same tree: relied on and named."""
    found = _load().proof(reader(answers()), COMMIT, TREE)
    assert (found["run"]["id"], found["pull"], found["head"]) == (11, 42, HEAD)


def _set(path: str, value: Any) -> Callable[[dict[str, Any]], None]:
    """A change that replaces one answer.

    Args:
        path: The API path.
        value: Its new answer.

    Returns:
        The change.
    """
    return lambda data: data.__setitem__(path, value)


REFUSALS: list[tuple[str, Callable[[dict[str, Any]], None], str]] = [
    ("a-direct-push", _set(PULLS, []), "no merged pull request"),
    ("a-pr-into-prod", lambda d: d[PULLS][0]["base"].update(ref="prod"), "no merged pull request"),
    ("another-commit", lambda d: d[PULLS][0].update(merge_commit_sha=OTHER), "no merged pull request"),
    ("the-head-is-another-tree", _set(HEAD_COMMIT, {"tree": {"sha": OTHER}}), "the head's tree"),
    (
        "the-run-tested-another-tree",
        lambda d: d[jobs_path(11)].update(jobs=whole_jobs(tested=OTHER)),
        "tested another tree",
    ),
    ("no-tree-recorded", lambda d: _drop_step(d, "test-plan", f"Tested tree {TREE}"), "tested another tree"),
    ("no-full-suite-label", lambda d: _drop_step(d, "changes", "Scopes whole"), "did not read every scope"),
    ("a-related-plan", lambda d: _drop_step(d, "test-plan", "Plan mode whole"), "did not plan the whole suite"),
    ("a-skipped-job", lambda d: _job(d, "app-e2e").update(conclusion="skipped"), "app-e2e: skipped"),
    ("a-red-job", lambda d: _job(d, "test-shard (2)").update(conclusion="failure"), "test-shard (2): failure"),
    ("coverage-never-judged", lambda d: _drop_step(d, "coverage-merge", THRESHOLD_STEP), "coverage"),
    ("a-red-run", lambda d: d[RUNS]["workflow_runs"][0].update(conclusion="failure"), "no successful"),
    ("a-push-run-only", lambda d: d[RUNS]["workflow_runs"][0].update(event="push"), "no successful"),
    ("no-run", _set(RUNS, {"total_count": 0, "workflow_runs": []}), "no successful"),
    ("another-heads-runs", lambda d: d[RUNS]["workflow_runs"][0].update(head_sha=OTHER), "not this head's"),
    ("a-later-red-run", lambda d: _later(d, conclusion="failure"), "contradicts"),
    ("a-later-cut-run", lambda d: _later(d, conclusion="cancelled"), "contradicts"),
    ("a-run-that-never-ends", lambda d: _later(d, status="in_progress", conclusion=None), "still running"),
    ("a-partial-job-list", lambda d: d[jobs_path(11)].update(total_count=99), "could not be read"),
    ("pulls-unreadable", lambda d: d.pop(PULLS), "could not be read"),
    ("head-unreadable", lambda d: d.pop(HEAD_COMMIT), "could not be read"),
    ("runs-unreadable", lambda d: d.pop(RUNS), "could not be read"),
    ("jobs-unreadable", lambda d: d.pop(jobs_path(11)), "could not be read"),
    ("an-answer-of-another-shape", _set(RUNS, []), "could not be read"),
]


@pytest.mark.parametrize(("change", "said"), [pytest.param(c, s, id=i) for i, c, s in REFUSALS])
def test_every_doubt_is_refused_with_its_reason(change: Callable[[dict[str, Any]], None], said: str) -> None:
    """Anything short of the proof raises, and says what was missing.

    Args:
        change: What differs from a proven commit.
        said: The words of the refusal.
    """
    script = _load()
    data = answers()
    change(data)
    with pytest.raises(script.Doubt) as refused:
        script.proof(reader(data), COMMIT, TREE, pause=lambda _: None)
    assert said in str(refused.value)


def test_a_label_run_still_going_at_the_merge_is_waited_for() -> None:
    """The label written at a merge starts a run at the head: it ends in seconds, so it is awaited."""
    data = answers()
    _later(data, status="in_progress", conclusion=None)
    pauses: list[float] = []

    def pause(seconds: float) -> None:
        pauses.append(seconds)
        data[RUNS]["workflow_runs"][0].update(status="completed", conclusion="success")

    assert _load().proof(reader(data), COMMIT, TREE, pause=pause)["run"]["id"] == 11
    assert pauses


def test_an_answer_that_fails_once_is_asked_again() -> None:
    """A passing API error, or a merge GitHub has not linked yet, costs a retry, not a whole run."""
    data = answers()
    good = reader(data)
    calls: list[str] = []

    def get(path: str) -> Any:
        calls.append(path)
        if calls.count(path) == 1:
            if path == PULLS:
                return []
            raise OSError("HTTP 502")
        return good(path)

    assert _load().proof(get, COMMIT, TREE, pause=lambda _: None)["run"]["id"] == 11


def _rely(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, data: dict[str, Any], **env: str) -> str:
    """Run the script's `rely` command as the `changes` job of a push does.

    Args:
        tmp_path: Where the step output goes.
        monkeypatch: Sets the runner's environment.
        data: The API.
        **env: Variables that differ from a first attempt with no switch.

    Returns:
        What it wrote to the step output.
    """
    out = tmp_path / "output"
    out.write_text("", encoding="utf-8")
    variables = {"GITHUB_RUN_ATTEMPT": "1", "CI_WHOLE_SUITE": "", "GITHUB_SHA": COMMIT, **env}
    for name, value in {**variables, "GITHUB_OUTPUT": str(out)}.items():
        monkeypatch.setenv(name, value)
    script = _load()
    assert script.rely(reader(data), TREE, pause=lambda _: None) == 0
    return out.read_text(encoding="utf-8")


def test_a_push_writes_the_run_it_relies_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The proof is written for the jobs to stand down, and the log says which run and why."""
    assert _rely(tmp_path, monkeypatch, answers()) == "proof=https://github.test/actions/runs/11\n"
    said = capsys.readouterr().out
    assert "#42" in said and TREE in said and "runs/11" in said


@pytest.mark.parametrize(
    "env",
    [{"GITHUB_RUN_ATTEMPT": "2"}, {"CI_WHOLE_SUITE": "true"}],
    ids=["re-run-all-jobs", "the-repository-switch"],
)
def test_a_push_asked_to_run_whole_relies_on_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, env: dict[str, str]
) -> None:
    """« Re-run all jobs » and `CI_WHOLE_SUITE` both ask for a real run."""
    assert _rely(tmp_path, monkeypatch, answers(), **env) == ""


def test_a_push_in_doubt_writes_nothing_and_says_why(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """No output: every job of the push run runs."""
    data = answers()
    data[PULLS] = []
    assert _rely(tmp_path, monkeypatch, data) == ""
    assert "no merged pull request" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("head", "handed"),
    [
        pytest.param("IznoCorp/torrent-mate", "artifacts=11\n", id="a branch of this repository"),
        pytest.param("someone/torrent-mate", "", id="a fork"),
    ],
)
def test_only_a_run_of_this_repository_hands_its_test_proofs_to_develop(
    head: str, handed: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A fork's run may be relied on as a CI run; the test proofs it wrote never reach develop's cache."""
    data = answers()
    for listed in next(value for key, value in data.items() if "head_sha" in key)["workflow_runs"]:
        listed["repository"] = {"full_name": "IznoCorp/torrent-mate"}
        listed["head_repository"] = {"full_name": head}
    written = _rely(tmp_path, monkeypatch, data)
    assert written == f"proof=https://github.test/actions/runs/11\n{handed}"
