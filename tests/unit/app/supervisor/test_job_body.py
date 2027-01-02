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

from personalscraper.acquire.events import SuggestionsChanged
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.jobs import (
    backfill_ids,
    catalogue,
    coherence,
    cross_seed_sweep,
    health_check,
    index,
    old_traces,
    owed_retry,
    plex_watchlist,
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
from personalscraper.core.app_store import ensure_app_schema
from personalscraper.core.event_bus import Event, EventBus
from personalscraper.core.run_history_port import RunErrorCode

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
    test_config.app_db_path.parent.mkdir(parents=True, exist_ok=True)
    ensure_app_schema(test_config.app_db_path)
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
    conn = sqlite3.connect(str(config.app_db_path))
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
        ("owed-retry", owed_retry, "owed-retry", {}),
        ("plex-watchlist-refresh", plex_watchlist, "plex-watchlist-refresh", {}),
        ("old-traces", old_traces, "old-traces", {}),
        ("coherence-check", coherence, "coherence-check", {}),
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


@pytest.mark.parametrize(
    ("job", "module"),
    [
        ("index-full", index),
        ("index-enrich", index),
        ("backfill-ids", backfill_ids),
        ("suggestions-refresh", suggestions),
        ("health-check", health_check),
        ("seed-sweep", seed_sweep),
        ("seed-purge", seed_purge),
        ("library-catalogue-refresh", catalogue),
        ("cross-seed-sweep", cross_seed_sweep),
        ("owed-retry", owed_retry),
        ("plex-watchlist-refresh", plex_watchlist),
        ("old-traces", old_traces),
        ("coherence-check", coherence),
    ],
)
def test_what_a_job_says_reaches_the_open_applications_once(
    store: AppStore, config: Config, monkeypatch: pytest.MonkeyPatch, job: str, module: ModuleType
) -> None:
    """The worker streams the job's bus while the body runs, and closes the stream after.

    ``seed-sweep`` streams its own bus: streamed here too, each of its events would be told twice.
    """
    streamed: list[object] = []

    class Publisher:
        """Records what the bus carries, until it is closed."""

        def __init__(self, bus: EventBus) -> None:
            """Listen to *bus*."""
            self._subscription = bus.subscribe(Event, streamed.append)
            self._bus = bus

        def close(self) -> None:
            """Listen no more, and say so."""
            self._bus.unsubscribe(self._subscription)
            streamed.append("closed")

    def build(bus: EventBus, _web: object, *, origin: str) -> Publisher:
        """Stand for ``build_redis_publisher``."""
        streamed.append(origin)
        return Publisher(bus)

    monkeypatch.setattr("personalscraper.subscribers.redis_stream.build_redis_publisher", build)
    said = SuggestionsChanged(account_ids=("account-a",))

    def run(_config: object, _settings: object, *, event_bus: EventBus, **_more: object) -> JobResult:
        """Say one thing."""
        event_bus.emit(said)
        return JobResult(0)

    monkeypatch.setattr(module, "run", run)
    assert _run(store, config, job)[0] == 0
    assert streamed == ([] if job == "seed-sweep" else ["worker", said, "closed"])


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


def test_a_failed_job_carries_the_code_the_interface_words(
    store: AppStore, config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """« the job exited 1 » alone was the Run page's whole failure: the row carries ``job_failed`` and the code."""
    _stub(monkeypatch, seed_sweep, JobResult(1))

    _, uid = _run(store, config, "seed-sweep")

    row, _steps = _row(config, uid)
    assert (row["outcome"], row["error_code"], json.loads(row["error_params"])) == ("error", "job_failed", {"code": 1})


def test_a_failed_health_check_says_what_it_found(
    store: AppStore, config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The check's failed run names its findings, with the anomaly lines kept as the technical text."""
    found = JobResult(
        1,
        {"anomalies": 2},
        error_code=RunErrorCode.HEALTH_ANOMALIES,
        error_params={"count": 2, "services": "torrentmate-supervisor", "disks": "Disk2"},
        error="torrentmate-supervisor: not registered in PM2\nlibrary disk not mounted: Disk2",
    )
    _stub(monkeypatch, health_check, found)

    code, uid = _run(store, config, "health-check")

    row, steps = _row(config, uid)
    assert code == 1
    assert (row["outcome"], row["error_code"]) == ("error", "health_anomalies")
    assert json.loads(row["error_params"]) == {"count": 2, "services": "torrentmate-supervisor", "disks": "Disk2"}
    assert row["error"] == "torrentmate-supervisor: not registered in PM2\nlibrary disk not mounted: Disk2"
    assert [(step["status"], step["counts"]) for step in steps] == [("error", {"anomalies": 2})]


def test_an_exception_closes_its_row_with_a_code_and_keeps_its_text(
    store: AppStore, config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An invalid providers' configuration and any other exception are coded; the text stays in ``error``."""
    from personalscraper.api.metadata.registry import RegistryConfigError

    def invalid(*_: object, **__: object) -> JobResult:
        raise RegistryConfigError([])

    def broken(*_: object, **__: object) -> JobResult:
        raise RuntimeError("the body broke")

    monkeypatch.setattr(suggestions, "run", invalid)
    monkeypatch.setattr(seed_sweep, "run", broken)

    _, refused = _run(store, config, "suggestions-refresh")
    _, crashed = _run(store, config, "seed-sweep")

    row, _steps = _row(config, refused)
    assert (row["error_code"], json.loads(row["error_params"])) == ("config_invalid", {})
    assert row["error"].startswith("RegistryConfigError")
    row, _steps = _row(config, crashed)
    assert (row["error_code"], json.loads(row["error_params"])) == ("engine_error", {"kind": "RuntimeError"})
    assert row["error"] == "the body broke"


def test_a_rescrape_the_engine_refused_is_a_failed_task_never_an_unexpected_error(config: Config) -> None:
    """A rescrape that refuses on purpose raises its exit code: the row words that, not a broken engine."""
    from personalscraper.app.supervisor.execution import _RescrapeFailed

    uid = "0f0f0f0f-0000-4000-8000-000000000001"
    run_row = worker.request_run_row(uid)  # type: ignore[arg-type] — a uid's text

    with pytest.raises(_RescrapeFailed), run_row(config, "library-rescrape"):
        raise _RescrapeFailed(1)

    row, _steps = _row(config, uid)
    assert (row["outcome"], row["error_code"]) == ("error", "job_failed")
    assert json.loads(row["error_params"]) == {"code": 1}


def test_a_scan_that_left_a_disk_unread_is_incomplete_and_its_request_is_done(
    store: AppStore, config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exit 4 of the scheduled scan is no failure (row 824): the row says ``incomplete``, the worker exits 0."""
    _stub(monkeypatch, index, JobResult(4, incomplete=True))

    code, uid = _run(store, config, "index-full")

    row, _steps = _row(config, uid)
    assert code == 0
    assert (row["outcome"], row["error"], row["error_code"]) == ("incomplete", None, None)


@pytest.fixture
def told(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    """Record what the worker tells of a scheduled job's outcome, in place of the push wiring.

    Args:
        monkeypatch: The test's patcher.

    Returns:
        ``("failed" | "rearmed", job)`` per call.
    """
    from personalscraper.app.notifications import wiring

    calls: list[tuple[str, str]] = []
    monkeypatch.setattr(wiring, "push_job_failed", lambda _c, _s, job, **_cause: calls.append(("failed", job)))
    monkeypatch.setattr(wiring, "rearm_job_failed", lambda _config, job: calls.append(("rearmed", job)))
    return calls


def test_a_scheduled_job_that_fails_is_pushed(
    store: AppStore, config: Config, monkeypatch: pytest.MonkeyPatch, told: list[tuple[str, str]]
) -> None:
    """Preprod reading of 2026-12-25: a search, a detection or a sweep that died was said by no push."""
    _stub(monkeypatch, seed_sweep, JobResult(1))

    _run(store, config, "seed-sweep")

    assert told == [("failed", "seed-sweep")]


def test_a_request_whose_options_cannot_be_read_still_returns_its_code(told: list[tuple[str, str]]) -> None:
    """The push is a side signal: a request that cannot say its job tells nothing, and never raises."""

    class _Unreadable:
        """A scheduled request whose options are malformed."""

        kind = RunKind.JOB
        uid = "run-unreadable"

        @property
        def asked_job(self) -> object:
            """Fail as ``json.loads`` does on malformed options.

            Raises:
                ValueError: Always.
            """
            raise ValueError("malformed options")

    nothing: Any = None
    request: Any = _Unreadable()

    worker._tell_scheduled_outcome(nothing, nothing, request, 1)

    assert told == []


def test_a_scheduled_job_that_raises_is_pushed(
    store: AppStore, config: Config, monkeypatch: pytest.MonkeyPatch, told: list[tuple[str, str]]
) -> None:
    """A body that dies of an exception failed as much as one that answered a failing code."""

    def boom(_config: object, _settings: object, **_kwargs: Any) -> JobResult:
        raise RuntimeError("the body broke")

    monkeypatch.setattr(health_check, "run", boom)

    _run(store, config, "health-check")

    assert told == [("failed", "health-check")]


def test_a_health_check_that_found_anomalies_pushed_its_own_findings_and_is_not_pushed_as_failed(
    store: AppStore, config: Config, monkeypatch: pytest.MonkeyPatch, told: list[tuple[str, str]]
) -> None:
    """The check tells what it found itself (``system.service_down`` and its variants): one push, not two."""
    found = JobResult(1, {"anomalies": 1}, error_code=RunErrorCode.HEALTH_ANOMALIES, error_params={"count": 1})
    _stub(monkeypatch, health_check, found)

    _run(store, config, "health-check")

    assert told == []


def test_a_scheduled_job_that_succeeds_lets_its_next_failure_be_pushed(
    store: AppStore, config: Config, monkeypatch: pytest.MonkeyPatch, told: list[tuple[str, str]]
) -> None:
    """One push per failure streak: the success ends the streak."""
    _stub(monkeypatch, seed_sweep, JobResult(0))

    _run(store, config, "seed-sweep")

    assert told == [("rearmed", "seed-sweep")]


def test_a_job_a_person_launched_pushes_nothing(
    store: AppStore, config: Config, monkeypatch: pytest.MonkeyPatch, told: list[tuple[str, str]]
) -> None:
    """Its launcher watches it on its own screen."""
    _stub(monkeypatch, seed_sweep, JobResult(1))
    request = RunRequest.ask(RunKind.JOB, RunTrigger.WEB, ScheduledJob("seed-sweep"), AccountId("account-a"), 100.0)
    store.runs.insert(request)
    request.admit(os.getpid(), 100.0)
    store.runs.save(request)

    worker.run_request(request.uid, config=config, settings=object(), store=store)  # type: ignore[arg-type]

    assert told == []


@pytest.mark.parametrize(
    ("result", "outcome"),
    [
        ({}, "success"),
        ({"warned": True, "error": "[RULE] line"}, "warned"),
        ({"incomplete": True}, "incomplete"),
    ],
)
def test_a_checks_report_is_kept_on_its_row_whatever_its_outcome(
    store: AppStore, config: Config, monkeypatch: pytest.MonkeyPatch, result: dict[str, Any], outcome: str
) -> None:
    """A check that ran keeps what it found on its row: warned, incomplete or success, never a failure."""
    said = JobResult(0, error_code=RunErrorCode.COHERENCE_CHECKED, error_params={"count": 1}, **result)
    _stub(monkeypatch, coherence, said)

    code, uid = _run(store, config, "coherence-check")

    assert code == 0
    row, _steps = _row(config, uid)
    assert (row["outcome"], row["error_code"], json.loads(row["error_params"]), row["error"]) == (
        outcome,
        "coherence_checked",
        {"count": 1},
        result.get("error"),
    )
