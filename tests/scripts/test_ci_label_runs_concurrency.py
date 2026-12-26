"""A label that changes nothing never cancels the CI run of its head, and a push is never cancelled.

`ci.yml` and `harness-full.yml` dispatch on `labeled`/`unlabeled` so that the label exemptions read the
label set from the payload. Every event of a pull request shares the pull request's concurrency group: a
label event WAITS there for the head's run instead of starting beside it, and cancels in progress only
when its label changes what CI must do. A Ready/Not Ready label used to cancel the green run of the same
head when it shared the group and cancelled; then it ran every job a second time in a group of its own.

A push to develop is never cancelled: its group is its commit, and only a pull request event cancels in
progress. With one group per ref, every merge cancelled the develop run of the merge before it, and the
merged pull requests were never tested together.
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
#: The labels that change what each workflow must do: the only label events that cancel in progress.
CHANGING_LABELS = {"ci": ("run-ci-on-draft", "full-suite", "coverage-rollback"), "harness-full": ()}


def _concurrency(prefix: str) -> dict[str, str]:
    """The concurrency block of one workflow.

    Args:
        prefix: The workflow's concurrency group prefix, which names its file.

    Returns:
        Its group and its cancel-in-progress expression.
    """
    workflow = yaml.safe_load(WORKFLOWS[prefix].read_text(encoding="utf-8"))
    return {name: " ".join(str(value).split()) for name, value in workflow["concurrency"].items()}


@pytest.mark.parametrize("prefix", sorted(WORKFLOWS))
def test_a_label_event_waits_in_the_pull_requests_group(prefix: str) -> None:
    """The group is the pull request's for every event: a label event has none of its own.

    Args:
        prefix: The workflow's concurrency group prefix, which names its file.
    """
    assert _concurrency(prefix)["group"] == f"{prefix}-${{{{ github.event.pull_request.number || github.sha }}}}"


@pytest.mark.parametrize("prefix", sorted(WORKFLOWS))
def test_only_a_label_that_changes_the_run_cancels_in_progress(prefix: str) -> None:
    """A label event cancels the head's run only for a label that changes what CI must do.

    Args:
        prefix: The workflow's concurrency group prefix, which names its file.
    """
    cancels = _concurrency(prefix)["cancel-in-progress"]

    assert "github.event.action != 'labeled'" in cancels
    named = [label for label in ("run-ci-on-draft", "full-suite", "coverage-rollback") if f"'{label}'" in cancels]
    assert tuple(named) == CHANGING_LABELS[prefix]


@pytest.mark.parametrize("prefix", sorted(WORKFLOWS))
def test_a_push_run_is_never_cancelled(prefix: str) -> None:
    """Only a pull request event cancels in progress; a push's group is its own commit.

    Args:
        prefix: The workflow's concurrency group prefix, which names its file.
    """
    concurrency = _concurrency(prefix)
    assert concurrency["cancel-in-progress"].startswith("${{ github.event_name == 'pull_request' && ")
    assert "github.ref" not in concurrency["group"]
    assert "github.sha" in concurrency["group"]
