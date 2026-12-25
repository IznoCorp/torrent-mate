"""Maintenance's actions on v1 (K8 DESIGN § 2.4): the catalogue read, and one run asked.

``readMaintenanceActions`` and ``runMaintenanceAction``. A run is queued whatever the machine does:
``{state: queued, uid}``. Each refusal answers its own code, and a replayed ``Idempotency-Key``
answers the first uid without queueing again.
"""

from __future__ import annotations

import os
import sqlite3
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from personalscraper.app.accounts.ceiling import InstanceCeiling
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.accounts.rights import WRITE_RIGHTS, Right
from personalscraper.app.maintenance.actions import CATALOGUE, ActionRisk
from personalscraper.app.services import AppServices
from personalscraper.app.supervisor.ids import RunUid
from personalscraper.app.supervisor.model import (
    MaintenanceJob,
    RunKind,
    RunRequest,
    RunTrigger,
    TunnelAction,
    TunnelJob,
)
from personalscraper.conf.models.config import Config
from personalscraper.core.app_store import ensure_app_schema
from personalscraper.indexer.db import ensure_library_schema

_VIEW = frozenset({Right.SYSTEM_VIEW})
_PILOT = frozenset({Right.PIPELINE_CONTROL})
_PILOT_AND_DELETE = frozenset({Right.PIPELINE_CONTROL, Right.LIBRARY_DELETE})
#: A ceiling forbidding ``library.delete`` alone.
_NO_DELETE = InstanceCeiling(forbidden=frozenset({Right.LIBRARY_DELETE}), read_only=False)


def _services(client: TestClient) -> AppServices:
    """The services the client's application runs on.

    Args:
        client: The test client.

    Returns:
        Its services.
    """
    return client.app.state.services  # type: ignore[attr-defined,no-any-return]


def _run(client: TestClient, action: str, *, dry_run: bool | None = None, key: str | None = None) -> Any:
    """Ask one run of an action.

    Args:
        client: The signed-in client.
        action: The action's id.
        dry_run: The mode; ``None`` sends an empty body.
        key: The ``Idempotency-Key``, if any.

    Returns:
        The response.
    """
    body = {} if dry_run is None else {"dryRun": dry_run}
    headers = {} if key is None else {"Idempotency-Key": key}
    return client.post(f"/maintenance/actions/{action}/run", json=body, headers=headers)


def _queued(client: TestClient) -> tuple[RunRequest, ...]:
    """The requests waiting in the queue.

    Args:
        client: The client.

    Returns:
        Them.
    """
    return _services(client).app_store.runs.queued()


def _previewed(config: Config, action: str) -> None:
    """Write the row of a successful dry run of *action* that has just ended.

    Args:
        config: The configuration, its ``app`` store migrated.
        action: The action's id.
    """
    now = time.time()
    conn = sqlite3.connect(str(config.app_db_path))
    try:
        conn.execute(
            "INSERT INTO pipeline_run (run_uid, pid, trigger, dry_run, started_at, ended_at, outcome, kind, command,"
            " options_json) VALUES (?, 1, 'web', 1, ?, ?, 'success', 'maintenance', ?, '{}')",
            (os.urandom(16).hex(), now - 1, now, action),
        )
        conn.commit()
    finally:
        conn.close()


@pytest.fixture
def library(test_config: Config) -> Path:
    """The environment's ``library.db`` and ``app.db`` (the run history), migrated, and its data directory.

    Args:
        test_config: The synthetic configuration.

    Returns:
        The store's path.
    """
    assert test_config.indexer.db_path is not None
    path = Path(test_config.indexer.db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    test_config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    ensure_library_schema(path)
    ensure_app_schema(test_config.app_db_path)
    return path


class TestReadActions:
    """``GET /maintenance/actions``: the catalogue, no word on the wire."""

    def test_every_action_of_the_catalogue_with_its_facts(self, v1_client: Callable[..., TestClient]) -> None:
        """Each entry is its id, its group, its risk, two flags and why it cannot run: here, nothing."""
        response = v1_client(rights=_VIEW).get("/maintenance/actions")

        assert response.status_code == 200
        body = response.json()
        assert [action["id"] for action in body] == list(CATALOGUE)
        assert next(action for action in body if action["id"] == "library-clean") == {
            "id": "library-clean",
            "group": CATALOGUE["library-clean"].group.value,
            "risk": "destructive",
            "long": CATALOGUE["library-clean"].long,
            "dryRun": True,
            "unavailable": None,
        }

    def test_a_run_waiting_in_each_mode_makes_its_action_unavailable(
        self, v1_client: Callable[..., TestClient]
    ) -> None:
        """Both modes of ``library-gc`` queued: ``maintenance.duplicate``."""
        client = v1_client(rights=_VIEW | _PILOT)
        for dry_run in (False, True):
            assert _run(client, "library-gc", dry_run=dry_run).status_code == 200

        listed = {action["id"]: action["unavailable"] for action in client.get("/maintenance/actions").json()}

        assert listed["library-gc"] == {"code": "maintenance.duplicate"}
        assert listed["library-status"] is None

    def test_a_read_only_instance_says_so_on_every_action(self, v1_client: Callable[..., TestClient]) -> None:
        """The read is answered; no action can run there."""
        clone = InstanceCeiling(forbidden=WRITE_RIGHTS, read_only=True)

        body = v1_client(rights=_VIEW, ceiling=clone).get("/maintenance/actions").json()

        assert {action["unavailable"]["code"] for action in body} == {"instance.forbidden_write"}

    def test_it_asks_the_right_to_view_the_system(self, v1_client: Callable[..., TestClient]) -> None:
        """``pipeline.control`` alone does not read."""
        response = v1_client(rights=_PILOT).get("/maintenance/actions")

        assert (response.status_code, response.json()["code"]) == (403, "right.missing")


class TestAskARun:
    """``POST /maintenance/actions/{actionId}/run``: queued, in the lane its mode takes."""

    @pytest.mark.parametrize(
        ("dry_run", "kind", "asked"),
        [(False, RunKind.MAINTENANCE, False), (True, RunKind.JOB, True), (None, RunKind.JOB, True)],
        ids=["real", "dry", "empty-body-is-the-preview"],
    )
    def test_it_answers_the_queued_request(
        self, v1_client: Callable[..., TestClient], dry_run: bool | None, kind: RunKind, asked: bool
    ) -> None:
        """``{state: queued, uid}``, the request under that uid."""
        client = v1_client(rights=_PILOT)

        response = _run(client, "library-gc", dry_run=dry_run)

        assert response.status_code == 200
        body = response.json()
        assert set(body) == {"state", "uid"}
        assert body["state"] == "queued"
        request = _services(client).app_store.runs.get(RunUid(body["uid"]))
        assert request is not None
        assert (request.kind, request.asked_job) == (kind, MaintenanceJob("library-gc", asked))

    def test_while_a_tunnel_runs_the_run_waits_queued(self, v1_client: Callable[..., TestClient]) -> None:
        """A busy machine is never a refusal."""
        client = v1_client(rights=_PILOT)
        tunnel = RunRequest.ask(
            RunKind.TUNNEL,
            RunTrigger.SYSTEM,
            TunnelJob(TunnelAction.START, "tunnel-1"),
            AccountId("account-admin"),
            time.time(),
        )
        store = _services(client).app_store
        store.runs.insert(tunnel)
        tunnel.admit(4001, time.time())
        store.runs.save(tunnel)

        response = _run(client, "library-gc", dry_run=False)

        assert (response.status_code, response.json()["state"]) == (200, "queued")
        assert response.json()["uid"] != tunnel.uid

    def test_a_replayed_key_answers_the_same_uid(self, v1_client: Callable[..., TestClient]) -> None:
        """The first answer again, not the duplicate's refusal, and one request in the queue."""
        client = v1_client(rights=_PILOT)

        first = _run(client, "library-gc", dry_run=False, key="gc-1")
        second = _run(client, "library-gc", dry_run=False, key="gc-1")

        assert (second.status_code, second.json()) == (200, first.json())
        assert len(_queued(client)) == 1


class TestRefusals:
    """Each refusal answers its code and queues nothing."""

    @staticmethod
    def _refused(client: TestClient, action: str, *, dry_run: bool) -> tuple[int, str]:
        """Ask a run that must be refused.

        Args:
            client: The client.
            action: The action.
            dry_run: The mode.

        Returns:
            The status and the code.
        """
        waiting = len(_queued(client))
        response = _run(client, action, dry_run=dry_run)
        assert len(_queued(client)) == waiting, "a refused ask queued a request"
        return response.status_code, response.json()["code"]

    def test_an_unknown_action(self, v1_client: Callable[..., TestClient]) -> None:
        """404 ``maintenance.action_unknown``."""
        refused = self._refused(v1_client(rights=_PILOT), "no-such-action", dry_run=True)

        assert refused == (404, "maintenance.action_unknown")

    def test_the_same_run_already_waiting(self, v1_client: Callable[..., TestClient]) -> None:
        """409 ``maintenance.duplicate``."""
        client = v1_client(rights=_PILOT)
        assert _run(client, "library-gc", dry_run=False).status_code == 200

        assert self._refused(client, "library-gc", dry_run=False) == (409, "maintenance.duplicate")

    def test_a_destructive_run_without_its_dry_run(self, v1_client: Callable[..., TestClient], library: Path) -> None:
        """409 ``maintenance.dry_run_first``."""
        refused = self._refused(v1_client(rights=_PILOT_AND_DELETE), "library-clean", dry_run=False)

        assert refused == (409, "maintenance.dry_run_first")

    def test_a_destructive_run_under_a_ceiling_forbidding_delete(
        self, v1_client: Callable[..., TestClient], test_config: Config, library: Path
    ) -> None:
        """403 ``instance.forbidden_write``, whatever its dry run said; the dry run itself passes."""
        client = v1_client(rights=_PILOT_AND_DELETE, ceiling=_NO_DELETE)
        _previewed(test_config, "library-clean")

        assert self._refused(client, "library-clean", dry_run=False) == (403, "instance.forbidden_write")
        assert _run(client, "library-clean", dry_run=True).status_code == 200

    def test_a_destructive_run_without_the_delete_right(self, v1_client: Callable[..., TestClient]) -> None:
        """403 ``right.missing``."""
        refused = self._refused(v1_client(rights=_PILOT), "library-clean", dry_run=False)

        assert refused == (403, "right.missing")

    def test_without_the_pipeline_right(self, v1_client: Callable[..., TestClient]) -> None:
        """403 ``right.missing``."""
        refused = self._refused(v1_client(rights=_VIEW), "library-gc", dry_run=True)

        assert refused == (403, "right.missing")

    def test_a_deletion_the_journal_cannot_trace(
        self,
        v1_client: Callable[..., TestClient],
        test_config: Config,
        library: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """503 ``maintenance.journal_unavailable``."""
        _previewed(test_config, "library-clean")
        monkeypatch.setattr("personalscraper.app.maintenance.runs.journal_reachable", lambda _db: False)

        refused = self._refused(v1_client(rights=_PILOT_AND_DELETE), "library-clean", dry_run=False)

        assert refused == (503, "maintenance.journal_unavailable")

    def test_a_dry_run_of_an_action_that_has_none(self, v1_client: Callable[..., TestClient]) -> None:
        """400 ``request.invalid``."""
        refused = self._refused(v1_client(rights=_PILOT), "library-verify", dry_run=True)

        assert refused == (400, "request.invalid")

    def test_an_empty_body_never_runs_a_writing_action_that_has_no_preview(
        self, v1_client: Callable[..., TestClient]
    ) -> None:
        """No mode named: a read-only action runs, a writing one with no dry run is refused, never run for real."""
        client = v1_client(rights=_PILOT)
        writing = next(a.id for a in CATALOGUE.values() if not a.dry_run and a.risk is not ActionRisk.RO)
        read_only = next(a.id for a in CATALOGUE.values() if not a.dry_run and a.risk is ActionRisk.RO)

        refused = _run(client, writing)

        assert (refused.status_code, refused.json()["code"]) == (400, "request.invalid")
        assert _queued(client) == ()
        assert _run(client, read_only).status_code == 200
        assert [request.asked_job for request in _queued(client)] == [MaintenanceJob(read_only, False)]

    def test_a_body_naming_something_else(self, v1_client: Callable[..., TestClient]) -> None:
        """400 ``request.invalid``: a misspelt ``dryRun`` never runs for real."""
        client = v1_client(rights=_PILOT)

        response = client.post("/maintenance/actions/library-gc/run", json={"dryrun": True})

        assert (response.status_code, response.json()["code"]) == (400, "request.invalid")
        assert _queued(client) == ()
