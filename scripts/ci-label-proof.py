#!/usr/bin/env python3
"""Name the earlier CI run a label's run may rely on, if one stands.

`.github/workflows/ci.yml` calls this on a label, added or removed, that does not change
what the CI must do (any but `run-ci-on-draft`, `full-suite`, `coverage-rollback`), and
whose head may already have passed. It writes `proof=<run url>` to the step output only
when a run of that workflow at the same head ran every job to success and nothing since
contradicts it. Anything else (no such run, one running beside this one, a later red one
or one cancelled after a job of it had started, an answer it cannot read) writes nothing,
and the CI runs: its checks are required, GitHub reads the latest check suite of the
workflow at the head, and a skipped job counts as passed, so a doubt is never green.

The label's run waits for the head's run in the pull request's concurrency group, so the
run it reads has ended.
"""

from __future__ import annotations

import os
import runpy
from collections.abc import Callable
from pathlib import Path
from typing import Any

# The API reader, the refusal of a partial list and what counts as a doubt are
# harness-full's lookup's own.
_SHARED = runpy.run_path(str(Path(__file__).with_name("harness-label-proof.py")))
read_api = _SHARED["read_api"]
whole_list = _SHARED["whole_list"]
contradicts = _SHARED["contradicts"]


def standing_success(get: Callable[[str], Any], repository: str, head: str, current: int) -> dict[str, Any] | None:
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
        if jobs and all(job["conclusion"] == "success" for job in jobs):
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
