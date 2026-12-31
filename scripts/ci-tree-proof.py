#!/usr/bin/env python3
"""Name the pull request's CI run that already tested develop's new commit, if one did.

One whole CI per wave, at the entry into develop (the operator, 2026-12-31): the run of the
push on develop is dropped when the code is exactly the same as the code the pull request's
run tested. This script is the one place that decides it, asked twice:

- `rely`, by the `changes` job of a push to develop (`.github/workflows/ci.yml`): it writes
  `proof=<run url>` to the step output, and every other job then stands down; when it writes
  nothing, the whole CI runs.
- `verify --commit <sha> --tree <tree>`, by `scripts/promote.sh`, before a deployment: the
  short run's green proves nothing by itself, so the whole proof is read again.

The proof: the commit is the merge of a pull request into develop; that head's git tree is the
commit's; and a `ci.yml` pull request run at that head recorded that it tested the same tree
(step « Tested tree <tree> » of `test-plan`: a pull request checks out a merge commit, so the
head alone proves nothing), planned the whole suite (« Plan mode whole »), read every scope as
a push does (« Scopes whole » of `changes`, the label `full-suite`), ran every job to success,
judged the coverage threshold (or left it to the whole runs, when it skipped proved files), and
nothing since contradicts it. Anything else, an answer that
cannot be read included, is a doubt, and a doubt runs the tests.

The API is read through `gh api` (`GH` overrides the command), which the runner and a
machine signed in both have; `{owner}/{repo}` is filled by `gh` (`GH_REPO` on the runner).
"""

from __future__ import annotations

import argparse
import json
import os
import runpy
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

# The sister script of the label gate: the same « whole list » and « contradiction » rules.
_LABEL = runpy.run_path(str(Path(__file__).with_name("ci-label-proof.py")))
whole_list = _LABEL["whole_list"]
contradicts = _LABEL["contradicts"]

_REPOSITORY = "{owner}/{repo}"
_API = f"repos/{_REPOSITORY}"
_THRESHOLD_STEP = "Check coverage against pyproject threshold"
# A run that skipped proved files computes no figure: the nightly run judges it.
_DEFERRED_STEP = "Coverage threshold left to the whole runs"
# An API read that fails, or a merge not yet linked to its pull request, is asked again.
_READS = 3
_READ_PAUSE = 2.0
# A label written at a merge starts a short run at the head: the push run waits for it, 4 minutes.
_ROUNDS = 16
_ROUND_PAUSE = 15.0


class Doubt(Exception):
    """The proof does not stand; the message says what is missing."""


def gh_api(path: str) -> Any:
    """Read one GitHub API resource through `gh`.

    Args:
        path: The path under the API root, query included.

    Returns:
        The decoded answer.
    """
    command = [os.environ.get("GH") or "gh", "api", path]
    return json.loads(subprocess.run(command, check=True, capture_output=True, text=True, timeout=60).stdout)


def _retried(get: Callable[[str], Any], pause: Callable[[float], None], path: str, *, filled: bool = False) -> Any:
    """Read a path, asking again when the read fails (or answers nothing yet).

    Args:
        get: Reads an API path.
        pause: Sleeps.
        path: The path.
        filled: True when an empty answer is worth asking again.

    Returns:
        The answer.

    Raises:
        Exception: Whatever the last read raised.
    """
    for attempt in range(1, _READS + 1):
        try:
            answer = get(path)
        except Exception:
            if attempt == _READS:
                raise
        else:
            if answer or not filled or attempt == _READS:
                return answer
        pause(_READ_PAUSE * attempt)
    raise AssertionError("unreachable")


def _ended_runs(
    get: Callable[[str], Any], pause: Callable[[float], None], head: str, rounds: int
) -> list[dict[str, Any]]:
    """The `ci.yml` runs at a head, once none of them is still going.

    Args:
        get: Reads an API path.
        pause: Sleeps.
        head: The pull request's head.
        rounds: How many times to wait for a run still going.

    Returns:
        The runs, all completed.

    Raises:
        Doubt: The list is not this head's, or a run never ended.
    """
    path = f"{_API}/actions/workflows/ci.yml/runs?head_sha={head}&per_page=100"
    for waited in range(rounds + 1):
        runs = whole_list(_retried(get, pause, path), "workflow_runs")
        if any(run["head_sha"] != head for run in runs):
            raise Doubt("the run list is not this head's")
        going = [run for run in runs if run["status"] != "completed"]
        if not going:
            return runs
        if waited < rounds:
            pause(_ROUND_PAUSE)
    raise Doubt(f"a run at the head {head} is still running: {going[0]['html_url']}")


def _missing(jobs: list[dict[str, Any]], tree: str) -> list[str]:
    """What keeps a run's jobs from proving `tree`.

    Args:
        jobs: The run's jobs, each at its latest attempt.
        tree: Develop's tree.

    Returns:
        The reasons, empty when they prove it.
    """

    def has(job: str, step: str) -> bool:
        return any(
            found["name"] == job
            and any(s["name"] == step and s.get("conclusion") == "success" for s in found.get("steps") or [])
            for found in jobs
        )

    missing = [f"{job['name']}: {job.get('conclusion')}" for job in jobs if job.get("conclusion") != "success"]
    if not has("test-plan", f"Tested tree {tree}"):
        missing.append("it tested another tree, or did not say which")
    if not has("test-plan", "Plan mode whole"):
        missing.append("it did not plan the whole suite")
    if not has("changes", "Scopes whole"):
        missing.append("it did not read every scope (no full-suite label)")
    if not (has("coverage-merge", _THRESHOLD_STEP) or has("coverage-merge", _DEFERRED_STEP)):
        missing.append("its coverage threshold was never judged")
    names = [job["name"] for job in jobs]
    if "test" not in names or not any(name.startswith("test-shard") for name in names):
        missing.append("no test-shard and test jobs")
    return missing


def _proof(
    get: Callable[[str], Any], commit: str, tree: str, pause: Callable[[float], None], rounds: int
) -> dict[str, Any]:
    """The proof, its readings unguarded (see `proof`).

    Args:
        get: Reads an API path.
        commit: Develop's commit.
        tree: Its tree.
        pause: Sleeps.
        rounds: How many times to wait for a run still going.

    Returns:
        `run` (the run relied on), `pull` (its number), `head`.

    Raises:
        Doubt: The proof does not stand.
    """
    pulls = [
        pull
        for pull in _retried(get, pause, f"{_API}/commits/{commit}/pulls", filled=True)
        if pull.get("merge_commit_sha") == commit and pull.get("merged_at") and pull["base"]["ref"] == "develop"
    ]
    if not pulls:
        raise Doubt(f"{commit} is no merged pull request into develop")
    number, head = pulls[0]["number"], pulls[0]["head"]["sha"]
    head_tree = _retried(get, pause, f"{_API}/git/commits/{head}")["tree"]["sha"]
    if head_tree != tree:
        raise Doubt(f"#{number}: the head's tree {head_tree} is not develop's {tree} (not up to date at its merge)")
    runs = _ended_runs(get, pause, head, rounds)
    passed = sorted(
        (run for run in runs if run["event"] == "pull_request" and run["conclusion"] == "success"),
        key=lambda run: run["run_started_at"],
        reverse=True,
    )
    reasons = []
    for run in passed:
        path = f"{_API}/actions/runs/{run['id']}/jobs?filter=latest&per_page=100"
        jobs = whole_list(_retried(get, pause, path), "jobs")
        missing = _missing(jobs, tree)
        if missing:
            reasons.append(f"run {run['id']}: {', '.join(missing)}")
            continue
        since = min(job["started_at"] for job in jobs)
        for other in runs:
            if other["conclusion"] not in ("success", "skipped") and contradicts(get, _REPOSITORY, other, since):
                raise Doubt(f"#{number}: {other['html_url']} ({other['conclusion']}) contradicts run {run['id']}")
        return {"run": run, "pull": number, "head": head}
    raise Doubt(f"#{number}: no successful whole run at its head {head}" + "".join(f"; {r}" for r in reasons))


def proof(
    get: Callable[[str], Any],
    commit: str,
    tree: str,
    pause: Callable[[float], None] = time.sleep,
    rounds: int = _ROUNDS,
) -> dict[str, Any]:
    """The pull request run that already tested develop's commit.

    Args:
        get: Reads an API path.
        commit: Develop's commit.
        tree: Its tree, read from git by the caller.
        pause: Sleeps.
        rounds: How many times to wait for a run still going at the head.

    Returns:
        `run` (the run relied on), `pull` (its number), `head`.

    Raises:
        Doubt: The proof does not stand, whatever the reason.
    """
    try:
        return _proof(get, commit, tree, pause, rounds)
    except Doubt:
        raise
    except Exception as error:  # whatever the API answered, a doubt runs the tests
        raise Doubt(f"the API could not be read ({error!r})") from error


def rely(get: Callable[[str], Any], tree: str, pause: Callable[[float], None] = time.sleep) -> int:
    """Write the run a push to develop relies on to the step output, or nothing.

    Args:
        get: Reads an API path.
        tree: The pushed commit's tree.
        pause: Sleeps.

    Returns:
        Always 0: a doubt means the CI runs, not that the job fails.
    """
    # Both ask for a real run.
    if os.environ["GITHUB_RUN_ATTEMPT"] != "1":
        print("This is a re-run: the CI runs.")
        return 0
    if os.environ.get("CI_WHOLE_SUITE", "").strip().lower() == "true":
        print("The repository variable CI_WHOLE_SUITE is true: the CI runs.")
        return 0
    try:
        found = proof(get, os.environ["GITHUB_SHA"], tree, pause)
    except Doubt as doubt:
        print(f"The CI runs: {doubt}")
        return 0
    url = found["run"]["html_url"]
    print(f"Tree {tree} already passed the whole CI as #{found['pull']} (head {found['head']}): {url}")
    run = found["run"]
    # Only a run of this repository's own branches hands its test proofs to develop.
    head = (run.get("head_repository") or {}).get("full_name")
    own = head is not None and head == (run.get("repository") or {}).get("full_name")
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        output.write(f"proof={url}\n")
        if own:
            output.write(f"artifacts={run['id']}\n")
    return 0


def main(argv: list[str] | None = None) -> int:
    """Run `rely` or `verify`.

    Args:
        argv: The arguments; the process's by default.

    Returns:
        0; 1 when `verify` finds no proof.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("rely")
    verify = commands.add_parser("verify")
    verify.add_argument("--commit", required=True)
    verify.add_argument("--tree", required=True)
    args = parser.parse_args(argv)
    if args.command == "rely":
        revision = f"{os.environ['GITHUB_SHA']}^{{tree}}"
        tree = subprocess.run(["git", "rev-parse", revision], check=True, capture_output=True, text=True).stdout.strip()
        return rely(gh_api, tree)
    try:
        # A deployment does not wait: a run still going at the head is said, and asked again later.
        found = proof(gh_api, args.commit, args.tree, rounds=0)
    except Doubt as doubt:
        print(doubt)
        return 1
    print(f"CI run {found['run']['id']} ({found['run']['html_url']}) of #{found['pull']}, same tree")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
