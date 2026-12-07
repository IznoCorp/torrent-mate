#!/usr/bin/env python3
"""Name the earlier CI run a status label's run may rely on, if one stands.

`.github/workflows/ci.yml` calls this on a Ready/Not Ready label, added or removed,
whose head may already have passed. It writes `proof=<run url>` to the step output only
when a run of that workflow at the same head ran every job to success and nothing since
contradicts it. Anything else (no such run, one still running, a later red or cancelled
one, an answer it cannot read) writes nothing, and the CI runs: its checks are
required, so a doubt is never green.

The one run still running that is relied alongside is the other one of a Ready/Not Ready
swap. If that run's own lookup failed it is replaying the CI, and its `changes` job may
not have said so yet when it is read here. This is accepted: the head's proof is still a
full green run.
"""

from __future__ import annotations

import os
import runpy
from collections.abc import Callable
from pathlib import Path
from typing import Any

# The API reader and the refusal of a partial list are harness-full's lookup's own.
_SHARED = runpy.run_path(str(Path(__file__).with_name("harness-label-proof.py")))
read_api = _SHARED["read_api"]
whole_list = _SHARED["whole_list"]


def may_be_the_swap(get: Callable[[str], Any], repository: str, pending: dict[str, Any], proof: dict[str, Any]) -> bool:
    """Whether a pending status label's run can be relying on this proof, with nothing red yet.

    Such a run also replays the CI in full (its head had not passed when it started), and
    then it is a real test of the head, still running.

    Args:
        get: Reads an API path.
        repository: `owner/name`.
        pending: The run still running.
        proof: The green run about to be relied on.

    Returns:
        True when it started after the proof had ended and no job of it has gone wrong.
    """
    if pending["run_started_at"] < proof["updated_at"]:
        return False
    jobs = whole_list(get(f"repos/{repository}/actions/runs/{pending['id']}/jobs?filter=latest&per_page=100"), "jobs")
    return all(job["conclusion"] in (None, "success", "skipped") for job in jobs)


def standing_success(get: Callable[[str], Any], repository: str, head: str, current: int) -> dict[str, Any] | None:
    """The latest run at this head whose jobs all passed, unless something since contradicts it.

    Each run is read at its latest attempt. A status label's run is never the proof: one
    that relied on another run is green without having run anything. « Since » is the
    start of the oldest result the proof rests on: a partial re-run moves the run's own
    start, not that of the jobs it carries over.

    Args:
        get: Reads an API path.
        repository: `owner/name`.
        head: The pull request's head sha.
        current: This run's id, which is not its own proof.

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
    # The `run-name` ci.yml gives a status label's run.
    status_label = f"CI status label at {head}"
    # Swapping Ready and Not Ready starts two runs at once: the other one, pending on its
    # first attempt, is no doubt by itself, or each would replay because of the other.
    swapped = [
        run
        for run in runs
        if run["id"] != current
        and run["status"] != "completed"
        and run["display_title"] == status_label
        and run["run_attempt"] == 1
    ]
    others = [run for run in runs if run["id"] != current and run not in swapped]
    if any(run["status"] != "completed" for run in others):
        return None
    passed = [run for run in others if run["conclusion"] == "success" and run["display_title"] != status_label]
    for run in sorted(passed, key=lambda run: run["run_started_at"], reverse=True):
        jobs = whole_list(get(f"repos/{repository}/actions/runs/{run['id']}/jobs?filter=latest&per_page=100"), "jobs")
        # A draft's jobs are skipped.
        if jobs and all(job["conclusion"] == "success" for job in jobs):
            since = min(job["started_at"] for job in jobs)
            # A skipped run ran no job, so it saw nothing red: a draft's `opened` run ends
            # after the run `run-ci-on-draft` starts.
            contradicted = any(
                other["conclusion"] not in ("success", "skipped") and other["updated_at"] >= since for other in others
            )
            if contradicted or not all(may_be_the_swap(get, repository, pending, run) for pending in swapped):
                return None
            return run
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
            get, os.environ["GITHUB_REPOSITORY"], os.environ["HEAD_SHA"], int(os.environ["GITHUB_RUN_ID"])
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
