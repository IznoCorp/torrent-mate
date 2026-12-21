"""``waiting_request``: the line of a run that no ``pipeline_run`` row names yet (row 536 D18).

An ask is answered with the uid of its request, and the run's row is written once a worker takes the
request. Between the two a screen reading that uid is told what the request is: queued while it waits,
running once it is admitted, whatever it will be (a pass, a maintenance command, a pipeline run). The
requests are real rows of a migrated ``app.db``; each test names one state and one kind.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import closing

import pytest

from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.history.passages import waiting_request
from personalscraper.app.store.store import AppStore, build_app_store
from personalscraper.app.supervisor.model import (
    AcquisitionJob,
    JobKind,
    MaintenanceJob,
    RunKind,
    RunOptions,
    RunRequest,
    RunTrigger,
)
from personalscraper.conf.models.config import Config

_ASKED = 1_786_684_080.0
_ADMITTED = _ASKED + 7.0
_WHO = AccountId("account-admin")


@pytest.fixture
def store(test_config: Config) -> Iterator[AppStore]:
    """The environment's ``app.db``, migrated and empty."""
    test_config.app_db_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(build_app_store(test_config)) as opened:
        yield opened


def test_a_queued_acquisition_pass_is_a_queued_line_of_its_command(store: AppStore) -> None:
    """Asked, not admitted: ``queued``, from the ask's own instant, named by the pass's command."""
    request = RunRequest.ask(RunKind.ACQUISITION, RunTrigger.WEB, AcquisitionJob(kind=JobKind.DETECT), _WHO, _ASKED)
    store.runs.insert(request)

    line = waiting_request(store, request.uid)

    assert line is not None
    assert (line.run_uid, line.outcome, line.kind, line.command) == (
        request.uid,
        "queued",
        "maintenance",
        "follow-detect",
    )
    assert (line.dry_run, line.started_at, line.ended_at, line.trigger) == (False, _ASKED, None, "web")


def test_an_admitted_maintenance_command_is_running_with_its_dry_run(store: AppStore) -> None:
    """Admitted, its worker has written no row yet: ``running`` from the admission, the command and blank run read."""
    request = RunRequest.ask(
        RunKind.MAINTENANCE, RunTrigger.WEB, MaintenanceJob(action="library-clean", dry_run=True), _WHO, _ASKED
    )
    request.admit(None, _ADMITTED)
    store.runs.insert(request)

    line = waiting_request(store, request.uid)

    assert line is not None
    assert (line.outcome, line.kind, line.command, line.dry_run) == ("running", "maintenance", "library-clean", True)
    assert line.started_at == _ADMITTED


def test_a_queued_job_request_reads_its_maintenance_action(store: AppStore) -> None:
    """A scheduled maintenance job is a ``job`` request carrying the same action: named and not blank."""
    request = RunRequest.ask(
        RunKind.JOB, RunTrigger.SCHEDULE, MaintenanceJob(action="library-status", dry_run=False), _WHO, _ASKED
    )
    store.runs.insert(request)

    line = waiting_request(store, request.uid)

    assert line is not None
    assert (line.outcome, line.command, line.dry_run, line.started_at) == ("queued", "library-status", False, _ASKED)


def test_a_queued_pipeline_run_is_a_pipeline_line_with_no_command(store: AppStore) -> None:
    """The pipeline is ``kind=pipeline`` and names no command."""
    request = RunRequest.ask(RunKind.PIPELINE, RunTrigger.WEB, RunOptions(), _WHO, _ASKED)
    store.runs.insert(request)

    line = waiting_request(store, request.uid)

    assert line is not None
    assert (line.outcome, line.kind, line.command, line.dry_run) == ("queued", "pipeline", None, False)


def test_a_uid_no_request_holds_is_no_line(store: AppStore) -> None:
    """Nothing waits under an unknown uid: the read is a 404, not a queued run."""
    assert waiting_request(store, "no-such-request") is None


def test_a_settled_request_is_no_line(store: AppStore) -> None:
    """A request given up before it ran left no run: it is not a waiting one."""
    request = RunRequest.ask(RunKind.ACQUISITION, RunTrigger.WEB, AcquisitionJob(kind=JobKind.DETECT), _WHO, _ASKED)
    store.runs.insert(request)
    request.abandon(_ASKED + 2)
    store.runs.save(request)

    assert waiting_request(store, request.uid) is None
