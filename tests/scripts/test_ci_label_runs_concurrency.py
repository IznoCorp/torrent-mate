"""A label that changes nothing never cancels the CI run of its head, and a push is never cancelled.

`ci.yml` dispatches on `labeled`/`unlabeled` so that the label exemptions read the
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

import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"
#: The labels that change what the workflow must do: the only label events that cancel in progress.
CHANGING_LABELS = ("run-ci-on-draft", "full-suite", "coverage-rollback")


def _concurrency() -> dict[str, str]:
    """The workflow's concurrency block.

    Returns:
        Its group and its cancel-in-progress expression.
    """
    workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    return {name: " ".join(str(value).split()) for name, value in workflow["concurrency"].items()}


def test_a_label_event_waits_in_the_pull_requests_group() -> None:
    """The group is the pull request's for every event: a label event has none of its own."""
    assert _concurrency()["group"] == "ci-${{ github.event.pull_request.number || github.sha }}"


def test_only_a_label_that_changes_the_run_cancels_in_progress() -> None:
    """A label event cancels the head's run only for a label that changes what CI must do."""
    cancels = _concurrency()["cancel-in-progress"]

    assert "github.event.action != 'labeled'" in cancels
    assert [label for label in CHANGING_LABELS if f"'{label}'" in cancels] == list(CHANGING_LABELS)


def test_a_push_run_is_never_cancelled() -> None:
    """Only a pull request event cancels in progress; a push's group is its own commit."""
    concurrency = _concurrency()
    assert concurrency["cancel-in-progress"].startswith("${{ github.event_name == 'pull_request' && ")
    assert "github.ref" not in concurrency["group"]
    assert "github.sha" in concurrency["group"]
