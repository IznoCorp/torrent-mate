"""The nightly run tests everything once a night, and its seconds have one writer.

`.github/workflows/nightly.yml` runs the whole Python suite and the browser lane on develop,
keeps each test file's seconds over five nights, and names what became slow. ci.yml reads
those seconds and never writes them, so no two runs can overwrite a night.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github" / "workflows"
NIGHTLY: dict[Any, Any] = yaml.safe_load((WORKFLOWS / "nightly.yml").read_text(encoding="utf-8"))
CI: dict[Any, Any] = yaml.safe_load((WORKFLOWS / "ci.yml").read_text(encoding="utf-8"))
JOBS: dict[str, Any] = NIGHTLY["jobs"]


def _runs(job: dict[str, Any]) -> str:
    """A job's commands.

    Args:
        job: The job.

    Returns:
        Them, in one string.
    """
    return " ".join(" ".join(step.get("run", "").split()) for step in job["steps"])


def _uses(jobs: dict[str, Any], action: str) -> list[str]:
    """The jobs that use an action.

    Args:
        jobs: A workflow's jobs.
        action: The action, without its version.

    Returns:
        Their names, once per step.
    """
    return [
        name for name, job in jobs.items() for step in job["steps"] if step.get("uses", "").startswith(action + "@")
    ]


def test_it_runs_every_night_outside_the_machines_reboot_and_by_hand() -> None:
    """One cron, never between 04:00 and 05:30 in Paris, summer (UTC+2) or winter (UTC+1)."""
    triggers = NIGHTLY[True]
    assert "workflow_dispatch" in triggers
    minute, hour = (int(part) for part in triggers["schedule"][0]["cron"].split()[:2])
    for offset in (1, 2):
        local = ((hour + offset) % 24) * 60 + minute
        assert not 4 * 60 <= local <= 5 * 60 + 30
    assert NIGHTLY["concurrency"] == {"group": "nightly", "cancel-in-progress": False}


def test_it_runs_the_whole_suite_and_the_browser_lane_and_records_nothing() -> None:
    """Every shard of a schedule plan, and the three browser shards; no recorder, no narrowing."""
    assert "choose-tests.py plan --out test-plan --event schedule" in _runs(JOBS["plan"])
    assert 'python -m pytest "@test-plan/shard-$SHARD.txt"' in _runs(JOBS["shard"])
    assert JOBS["app-e2e"]["strategy"]["matrix"]["shard"] == [1, 2, 3]
    assert "python -m pytest -m app_e2e tests/app_e2e" in _runs(JOBS["app-e2e"])
    assert not re.search(r"impact|--impact-record|-k |--lf", (WORKFLOWS / "nightly.yml").read_text(encoding="utf-8"))
    assert JOBS["times"]["needs"] == ["shard", "app-e2e"] and JOBS["times"]["if"] == "!cancelled()"
    assert "choose-tests.py times --history test-times.json" in _runs(JOBS["times"])
    assert "--warn" not in _runs(JOBS["times"])


def test_the_nightly_alone_writes_the_seconds() -> None:
    """A develop push and a pull request read the history and save none, so no night is lost to a race."""
    assert _uses(JOBS, "actions/cache/save") == ["times"]
    saved = [
        step["with"]["key"]
        for job in CI["jobs"].values()
        for step in job["steps"]
        if step.get("uses", "").startswith("actions/cache/save@")
    ]
    assert not [key for key in saved if "test-times" in key]
    assert set(_uses(CI["jobs"], "actions/cache/restore")) >= {"test-plan", "test-shard"}
    assert "times --history test-times.json --warn junit.xml" in _runs(CI["jobs"]["test-shard"])
    assert "--times test-times.json" in _runs(CI["jobs"]["test-plan"])
