"""The worker's job body (K8 P9): a scheduled job through ``app/jobs``, its pass on the request's row.

The job bodies are stubs, save ``seed-purge``, whose refusal outside the preprod is the body's own.
No test reaches PM2, a provider, a torrent client or a push channel.
"""

from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.jobs import (
    backfill_ids,
    catalogue,
    cross_seed_sweep,
    health_check,
    index,
    seed_purge,
    seed_sweep,
    suggestions,
)
from personalscraper.app.jobs.base import JobResult
from personalscraper.app.schedulers.jobs import PASS_JOBS
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor import worker
from personalscraper.app.supervisor.job_execution import SCHEDULED_JOBS
from personalscraper.app.supervisor.model import RunKind, RunRequest, RunTrigger, ScheduledJob
from personalscraper.conf.models.config import Config
from personalscraper.conf.models.schedules import JobId
from personalscraper.indexer.db import ensure_library_schema

_INDEX_FULL = {"mode": "full", "no_budget": True, "wait_for_lock": 600}
_INDEX_ENRICH = {"mode": "enrich", "budget": 1800, "wait_for_lock": 0}


@pytest.fixture
def store(tmp_path: Path) -> Iterator[AppStore]:
    """A fresh ``app.db`` on ``tmp_path``.

    Args:
        tmp_path: The test's temporary directory.

    Yields:
        The store.
    """
    app_store = AppStore(tmp_path / "app.db")
    try:
        yield app_store
    finally:
        app_store.close()


@pytest.fixture
def config(test_config: Config) -> Config:
    """The synthetic configuration, its library store migrated.

    Args:
        test_config: The synthetic configuration.

    Returns:
        The configuration.
    """
    assert test_config.indexer.db_path is not None
    Path(test_config.indexer.db_path).parent.mkdir(parents=True, exist_ok=True)
    ensure_library_schema(Path(test_config.indexer.db_path))
    return test_config


def _run(store: AppStore, config: Config, job: str) -> tuple[int, str]:
    """Run one scheduled job with the worker's own bodies.

    Args:
        store: The store.
        config: The configuration.
        job: The job's id.

    Returns:
        The worker's exit code and the request's uid.
    """
    request = RunRequest.ask(RunKind.JOB, RunTrigger.SCHEDULE, ScheduledJob(job), AccountId("account-a"), 100.0)
    store.runs.insert(request)
    request.admit(os.getpid(), 100.0)
    store.runs.save(request)
    code = worker.run_request(
        request.uid,
        config=config,
        settings=object(),  # type: ignore[arg-type] — handed to a stub body
        store=store,
    )
    return code, request.uid


def _row(config: Config, uid: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """The ``pipeline_run`` row of *uid* and its steps.

    Args:
        config: The configuration.
        uid: The run's uid.

    Returns:
        The row, and its ``steps_json`` entries.
    """
    assert config.indexer.db_path is not None
    conn = sqlite3.connect(str(config.indexer.db_path))
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute("SELECT * FROM pipeline_run WHERE run_uid = ?", (uid,)).fetchone()
    finally:
        conn.close()
    assert row is not None
    return dict(row), json.loads(row["steps_json"])


def _stub(monkeypatch: pytest.MonkeyPatch, module: ModuleType, result: JobResult) -> list[dict[str, Any]]:
    """Put a stub in the place of a job body.

    Args:
        monkeypatch: The test's patcher.
        module: The body's module.
        result: What it answers.

    Returns:
        The keyword arguments of each call.
    """
    calls: list[dict[str, Any]] = []

    def run(_config: object, _settings: object, **kwargs: Any) -> JobResult:
        calls.append(kwargs)
        return result

    monkeypatch.setattr(module, "run", run)
    return calls


def test_every_job_but_the_passes_has_a_body() -> None:
    """A job the scheduler asks as a ``job`` request is one the worker can run."""
    assert set(SCHEDULED_JOBS) == set(JobId) - PASS_JOBS


@pytest.mark.parametrize(
    ("job", "module", "command", "parameters"),
    [
        ("index-full", index, "library-index", _INDEX_FULL),
        ("index-enrich", index, "library-index", _INDEX_ENRICH),
        ("backfill-ids", backfill_ids, "library-backfill-ids", {}),
        ("suggestions-refresh", suggestions, "acquisition-suggestions-refresh", {}),
        ("health-check", health_check, "health-check", {}),
        ("seed-sweep", seed_sweep, "seed-sweep", {}),
        ("seed-purge", seed_purge, "seed-purge", {}),
        ("library-catalogue-refresh", catalogue, "library-catalogue-refresh", {}),
        ("cross-seed-sweep", cross_seed_sweep, "cross-seed-sweep", {}),
    ],
)
def test_each_job_runs_its_body_and_records_its_pass(
    store: AppStore,
    config: Config,
    monkeypatch: pytest.MonkeyPatch,
    job: str,
    module: ModuleType,
    command: str,
    parameters: dict[str, Any],
) -> None:
    """The body is given PM2's parameters and a bus nothing listens to; the row is the request's."""
    calls = _stub(monkeypatch, module, JobResult(0, {"done": 3}))

    code, uid = _run(store, config, job)

    assert code == 0
    (call,) = calls
    bus = call.pop("event_bus")
    # No second push relay nor Redis publisher: a body attaches its own.
    assert not bus._subscribers
    assert call == {"row": None, **parameters}
    row, steps = _row(config, uid)
    assert (row["kind"], row["command"], row["trigger"], row["outcome"]) == (
        "maintenance",
        command,
        "schedule",
        "success",
    )
    assert [(step["name"], step["status"], step["counts"]) for step in steps] == [(command, "success", {"done": 3})]
    assert not (config.paths.data_dir / "pipeline.lock").exists()


@pytest.mark.parametrize("job_code", [1, 2, 3])
def test_a_job_that_fails_never_records_a_successful_step(
    store: AppStore, config: Config, monkeypatch: pytest.MonkeyPatch, job_code: int
) -> None:
    """health-check states its anomalies even on code 1: the step and the row both say ``error``.

    No job code is read as the lock lost.
    """
    _stub(monkeypatch, health_check, JobResult(job_code, {"anomalies": 2}))

    code, uid = _run(store, config, "health-check")

    assert code == 1
    row, steps = _row(config, uid)
    assert (row["outcome"], row["error"]) == ("error", f"the job exited {job_code}")
    assert [(step["status"], step["counts"]) for step in steps] == [("error", {"anomalies": 2})]


def test_a_job_with_no_figure_records_no_step(store: AppStore, config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    """A scan states no counts."""
    _stub(monkeypatch, index, JobResult(0))

    _, uid = _run(store, config, "index-full")

    assert _row(config, uid)[1] == []


def test_a_job_that_raises_closes_its_row_error(
    store: AppStore, config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The worker exits 1 and the row names what was raised."""

    def broken(*_: object, **__: object) -> JobResult:
        raise RuntimeError("the body broke")

    monkeypatch.setattr(seed_sweep, "run", broken)

    code, uid = _run(store, config, "seed-sweep")

    assert code == 1
    row, _steps = _row(config, uid)
    assert (row["outcome"], row["error"]) == ("error", "the body broke")


def test_seed_purge_outside_the_preprod_is_refused_by_its_body(store: AppStore, config: Config) -> None:
    """A configuration may enable the job anywhere: on prod it deletes nothing and its pass fails."""
    code, uid = _run(store, config, "seed-purge")

    assert code == 1
    row, steps = _row(config, uid)
    assert (row["outcome"], row["error"], steps) == ("error", "the job exited 2", [])
