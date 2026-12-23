"""A label event must never cancel the CI run of a push, nor be cancelled by one.

`ci.yml` and `harness-full.yml` dispatch on `labeled`/`unlabeled` so that the label
exemptions read the label set from the payload. Both cancel in progress within their
concurrency group; when a label event shared the pull request's group, a Ready/Not
Ready label cancelled the green run of the same head. A label event now takes a group
of its own, suffixed with its run id, and every other event keeps the pull request's.

A push to develop is never cancelled: its group is its commit, and only a pull request
event cancels in progress. With one group per ref, every merge cancelled the develop run
of the merge before it, and the merged pull requests were never tested together.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = {
    "ci": ROOT / ".github" / "workflows" / "ci.yml",
    "harness-full": ROOT / ".github" / "workflows" / "harness-full.yml",
}
LABEL_SUFFIX = (
    "${{ (github.event.action == 'labeled' || github.event.action == 'unlabeled')"
    " && format('-label-{0}', github.run_id) || '' }}"
)


@pytest.mark.parametrize("prefix", sorted(WORKFLOWS))
def test_a_label_event_runs_in_a_concurrency_group_of_its_own(prefix: str) -> None:
    """The group is the pull request's for every event, plus a per-run suffix for a label event.

    Args:
        prefix: The workflow's concurrency group prefix, which names its file.
    """
    workflow = yaml.safe_load(WORKFLOWS[prefix].read_text(encoding="utf-8"))
    concurrency = workflow["concurrency"]
    assert concurrency["group"] == (f"{prefix}-${{{{ github.event.pull_request.number || github.sha }}}}{LABEL_SUFFIX}")


@pytest.mark.parametrize("prefix", sorted(WORKFLOWS))
def test_a_push_run_is_never_cancelled(prefix: str) -> None:
    """Only a pull request event cancels in progress; a push's group is its own commit.

    Args:
        prefix: The workflow's concurrency group prefix, which names its file.
    """
    workflow = yaml.safe_load(WORKFLOWS[prefix].read_text(encoding="utf-8"))
    concurrency = workflow["concurrency"]
    assert concurrency["cancel-in-progress"] == "${{ github.event_name == 'pull_request' }}"
    assert "github.ref" not in concurrency["group"]
    assert "github.sha" in concurrency["group"]
