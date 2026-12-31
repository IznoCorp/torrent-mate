"""The browser lane dealt to several machines: every test runs on exactly one, and the required check reads them all."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import cast
from unittest.mock import MagicMock

import pytest
import yaml

from tests.app_e2e.conftest import pytest_collection_modifyitems

ROOT = Path(__file__).resolve().parents[2]
JOBS = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))["jobs"]


def _kept(shard: str, tests: list[SimpleNamespace], monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """What the lane's conftest leaves of collected tests on one shard.

    Args:
        shard: ``APP_E2E_SHARD``.
        tests: What pytest collected.
        monkeypatch: Pytest's.

    Returns:
        The numbers of the tests kept.
    """
    monkeypatch.setenv("APP_E2E_SHARD", shard)
    items = list(tests)
    pytest_collection_modifyitems(MagicMock(), cast("list[pytest.Item]", items))
    return [item.number for item in items]


def test_the_shards_of_the_workflow_hold_every_browser_test_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """A test no shard keeps would never run, and the check would stay green."""
    shards = JOBS["app-e2e-shard"]["strategy"]["matrix"]["shard"]
    steps = JOBS["app-e2e-shard"]["steps"]
    asked = {step["env"]["APP_E2E_SHARD"] for step in steps if "APP_E2E_SHARD" in step.get("env", {})}
    assert asked == {f"${{{{ matrix.shard }}}}/{len(shards)}"}
    assert shards == list(range(1, len(shards) + 1))
    tests = [SimpleNamespace(path=ROOT / "tests" / "app_e2e" / "test_x.py", number=number) for number in range(20)]

    dealt = [_kept(f"{shard}/{len(shards)}", tests, monkeypatch) for shard in shards]

    assert sorted(number for part in dealt for number in part) == list(range(20))
    assert max(map(len, dealt)) - min(map(len, dealt)) <= 1


def test_the_required_check_reads_every_shard() -> None:
    """The branch rule names ``app-e2e``: it runs whatever the shards ended, and is red unless all of them passed."""
    gate = JOBS["app-e2e"]
    assert "app-e2e-shard" in gate["needs"]
    assert "always()" in gate["if"]
    assert any(
        "needs.app-e2e-shard.result" in str(step.get("env")) and "exit 1" in step["run"] for step in gate["steps"]
    )
