#!/usr/bin/env python3
"""Name the earlier CI run a label's run may rely on, if one stands.

`.github/workflows/ci.yml` calls this when a pull request leaves draft, and on a label, added
or removed, that does not change what the CI must do (any but `full-suite`,
`every-test`, `coverage-rollback` and, on a draft, `run-ci-on-draft`): the head may already have passed.
It writes `proof=<run url>` to the step output only when a run of that workflow at the same
head was asked the same thing (its step « Asked … »), ran every job to success, and nothing
since contradicts it. Anything else (no such run, one running beside this one, a later red one
or one cancelled after a job of it had started, an answer it cannot read) writes nothing,
and the CI runs: its checks are required, GitHub reads the latest check suite of the
workflow at the head, and a skipped job counts as passed, so a doubt is never green.

The label's run waits for the head's run in the pull request's concurrency group, so the
run it reads has ended.
"""

from __future__ import annotations

import json
import os
import urllib.request
from collections.abc import Callable
from typing import Any


def read_api(path: str) -> Any:
    """Read one GitHub API resource with the job's token.

    Args:
        path: The path under the API root, query included.

    Returns:
        The decoded answer.
    """
    request = urllib.request.Request(
        f"{os.environ.get('GITHUB_API_URL', 'https://api.github.com')}/{path}",
        headers={"Authorization": f"Bearer {os.environ['GH_TOKEN']}", "Accept": "application/vnd.github+json"},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


def whole_list(answer: Any, key: str) -> list[dict[str, Any]]:
    """The list an answer carries, refused when it is only a page of it.

    Args:
        answer: A listing answer.
        key: The field holding the list.

    Returns:
        The list.

    Raises:
        ValueError: The answer holds fewer entries than it counts.
    """
    entries = answer[key]
    if len(entries) != answer["total_count"]:
        raise ValueError(f"{key}: {len(entries)} read of {answer['total_count']}")
    return entries


def contradicts(get: Callable[[str], Any], repository: str, run: dict[str, Any], since: str) -> bool:
    """Whether an ended run puts a proof in doubt.

    A run GitHub cancelled while it waited in the pull request's concurrency group (a
    newer label's run took its place) started no job: it saw nothing of the head, and
    counting it replayed everything at the third label in a row. A run cancelled after a
    job had started is a doubt: it may have been about to go red.

    Args:
        get: Reads an API path.
        repository: `owner/name`.
        run: A completed run that is not a success.
        since: The start of the oldest result the proof rests on.

    Returns:
        False when it ended before the proof began, or was cancelled with no job started.
    """
    if run["updated_at"] < since:
        return False
    if run["conclusion"] != "cancelled":
        return True
    return bool(whole_list(get(f"repos/{repository}/actions/runs/{run['id']}/jobs?filter=latest&per_page=100"), "jobs"))


def _asked_the_same(jobs: list[dict[str, Any]], asked: str) -> bool:
    """Whether a run was asked what this event asks: the labels that change the CI, as it recorded them.

    Args:
        jobs: The run's jobs.
        asked: The name of the step this event would record.

    Returns:
        True when its `changes` job recorded the same.
    """
    return any(
        job["name"] == "changes"
        and any(step["name"] == asked and step.get("conclusion") == "success" for step in job.get("steps") or [])
        for job in jobs
    )


def standing_success(
    get: Callable[[str], Any], repository: str, head: str, current: int, asked: str
) -> dict[str, Any] | None:
    """The latest run at this head whose jobs all passed, unless something since contradicts it.

    Each run is read at its latest attempt. A label's run that relied on another run is
    never the proof: its jobs were skipped, it ran nothing. « Since » is the
    start of the oldest result the proof rests on: a partial re-run moves the run's own
    start, not that of the jobs it carries over.

    Args:
        get: Reads an API path.
        repository: `owner/name`.
        head: The pull request's head sha.
        current: This run's id, which is not its own proof.
        asked: What this event asks, as a run records it.

    Returns:
        The run, or None when the CI must run.

    Raises:
        ValueError: The listing is partial, or is not the one asked for.
    """
    runs = whole_list(
        get(f"repos/{repository}/actions/workflows/ci.yml/runs?head_sha={head}&per_page=100"),
        "workflow_runs",
    )
    # A listing without the run that is reading it is stale: a newer red could be missing too.
    if current not in [run["id"] for run in runs] or any(run["head_sha"] != head for run in runs):
        raise ValueError("the run list is not this head's")
    # A run waiting in the pull request's concurrency group has run nothing yet and will read
    # the head's runs itself when its turn comes: it is no doubt. Two labels in a row would
    # otherwise each replay the CI because of the other.
    others = [run for run in runs if run["id"] != current and run["status"] != "pending"]
    if any(run["status"] != "completed" for run in others):
        return None
    passed = [run for run in others if run["conclusion"] == "success"]
    for run in sorted(passed, key=lambda run: run["run_started_at"], reverse=True):
        jobs = whole_list(get(f"repos/{repository}/actions/runs/{run['id']}/jobs?filter=latest&per_page=100"), "jobs")
        # A draft's jobs are skipped.
        if jobs and all(job["conclusion"] == "success" for job in jobs) and _asked_the_same(jobs, asked):
            since = min(job["started_at"] for job in jobs)
            # A skipped run ran no job, so it saw nothing red: a draft's `opened` run ends
            # after the run `run-ci-on-draft` starts.
            contradicted = any(
                other["conclusion"] not in ("success", "skipped") and contradicts(get, repository, other, since)
                for other in others
            )
            return None if contradicted else run
    return None


def main(get: Callable[[str], Any] = read_api) -> int:
    """Write the run relied on to the step output, or nothing.

    Args:
        get: Reads an API path.

    Returns:
        Always 0: a failure to read means the CI runs, not that the job fails.
    """
    # « Re-run all jobs » asks for a real run, and this run's own red attempt is not listed apart.
    if os.environ["GITHUB_RUN_ATTEMPT"] != "1":
        print("This is a re-run: the CI runs.")
        return 0
    try:
        run = standing_success(
            get,
            os.environ["GITHUB_REPOSITORY"],
            os.environ["HEAD_SHA"],
            int(os.environ["GITHUB_RUN_ID"]),
            os.environ["ASKED"],
        )
        url = run and run["html_url"]
    except Exception as error:  # whatever the API answered, a doubt replays
        print(f"The earlier runs could not be read ({error!r}): the CI runs.")
        return 0
    if not url:
        print("No CI success stands at this head: the CI runs.")
        return 0
    print(f"This head already passed CI: {url}")
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        output.write(f"proof={url}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
