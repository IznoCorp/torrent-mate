"""The browser lane dealt to several machines: every test runs on exactly one, and the required check reads them all."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
JOBS = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))["jobs"]


def _collected(shard: str | None) -> list[str]:
    """What pytest keeps of the lane.

    Args:
        shard: ``APP_E2E_SHARD``; ``None`` leaves it unset.

    Returns:
        The tests' ids.
    """
    env = {name: value for name, value in os.environ.items() if name != "APP_E2E_SHARD"}
    if shard is not None:
        env["APP_E2E_SHARD"] = shard
    listed = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-m",
            "app_e2e",
            "tests/app_e2e",
            "--collect-only",
            "-q",
            "-p",
            "no:cacheprovider",
        ],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return [line for line in listed.stdout.splitlines() if "::" in line]


def test_the_shards_of_the_workflow_hold_every_browser_test_once() -> None:
    """A test no shard keeps would never run, and the check would stay green."""
    pytest.importorskip("playwright")
    shards = JOBS["app-e2e-shard"]["strategy"]["matrix"]["shard"]
    asked = {
        step["env"]["APP_E2E_SHARD"]
        for step in JOBS["app-e2e-shard"]["steps"]
        if "APP_E2E_SHARD" in step.get("env", {})
    }
    assert asked == {f"${{{{ matrix.shard }}}}/{len(shards)}"}

    dealt = [test for shard in shards for test in _collected(f"{shard}/{len(shards)}")]

    assert len(dealt) == len(set(dealt))
    assert sorted(dealt) == sorted(_collected(None))


def test_the_required_check_reads_every_shard() -> None:
    """The branch rule names ``app-e2e``: it runs whatever the shards ended, and is red unless all of them passed."""
    gate = JOBS["app-e2e"]
    assert "app-e2e-shard" in gate["needs"]
    assert "always()" in gate["if"]
    assert any(
        "needs.app-e2e-shard.result" in str(step.get("env")) and "exit 1" in step["run"] for step in gate["steps"]
    )
