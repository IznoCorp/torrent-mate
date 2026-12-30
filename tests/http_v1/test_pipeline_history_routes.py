"""The history on v1 (K8 DESIGN § 2.3): ``readPipelineHistory``, a page of runs, and ``readRun``, one in full.

The times go out in ISO 8601 UTC. A page that cannot be read answers ``degraded``; one run that
cannot be read is refused, never « not found ».
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from personalscraper.acquire.domain import FollowedSeries, WantedItem
from personalscraper.acquire.refusals import RefusalCause, SearchRefusals
from personalscraper.acquire.store import build_acquire_store
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.accounts.rights import Right
from personalscraper.app.history.reads import QUIET_COMMANDS
from personalscraper.app.store.store import build_app_store
from personalscraper.app.supervisor.model import (
    AcquisitionJob,
    JobKind,
    RunKind,
    RunRequest,
    RunTrigger,
    TunnelAction,
    TunnelJob,
)
from personalscraper.app.tunnels.blocks import PARAM_STEP_REASON, step_reason_json
from personalscraper.app.tunnels.model import Rung, Tunnel, TunnelId
from personalscraper.conf.models.config import Config
from personalscraper.core.app_store import ensure_app_schema
from personalscraper.core.identity import MediaRef
from personalscraper.reports.reasons import StepReason, StepReasonCode

_VIEW = frozenset({Right.SYSTEM_VIEW})
# 2026-08-14T05:08:00+00:00.
_START = 1_786_684_080.0


@pytest.fixture
def library(test_config: Config) -> Path:
    """The environment's ``app.db`` (the run history's store), migrated.

    Args:
        test_config: The synthetic configuration.

    Returns:
        The store's path.
    """
    path = test_config.app_db_path
    path.parent.mkdir(parents=True, exist_ok=True)
    ensure_app_schema(path)
    return path


def _row(
    db_path: Path,
    uid: str,
    *,
    started_at: float = _START,
    outcome: str = "success",
    kind: str = "pipeline",
    command: str | None = None,
    steps: list[dict[str, Any]] | None = None,
    options_json: str | None = None,
    error: str | None = None,
    output_tail: str | None = None,
    error_code: str | None = None,
    error_params: str | None = None,
) -> None:
    """Insert one ``pipeline_run`` row, ended 10 s after its start unless it still runs.

    Args:
        db_path: ``app.db``.
        uid: The run's uid.
        started_at: When it started, epoch seconds.
        outcome: How it ended, or ``running``.
        kind: ``pipeline`` or ``maintenance``.
        command: Its command.
        steps: Its ``steps_json`` entries.
        options_json: Its options.
        error: Its recorded error.
        output_tail: Its output's tail.
        error_code: The code of a failure the engine composed.
        error_params: That code's facts, as a JSON object.
    """
    ended_at = None if outcome == "running" else started_at + 10
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            "INSERT INTO pipeline_run (run_uid, trigger, dry_run, started_at, ended_at, outcome, steps_json, error,"
            " kind, command, options_json, output_tail, error_code, error_params)"
            " VALUES (?, 'web', 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                uid,
                started_at,
                ended_at,
                outcome,
                json.dumps(steps or []),
                error,
                kind,
                command,
                options_json,
                output_tail,
                error_code,
                error_params,
            ),
        )
        conn.commit()
    finally:
        conn.close()


def _uids(client: TestClient, query: str = "") -> tuple[list[str], int]:
    """The uids of a page, and the total.

    Args:
        client: The signed-in client.
        query: The query string, with its ``?``.

    Returns:
        ``(uids, total)``.
    """
    response = client.get(f"/pipeline/history{query}")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["degraded"] is False
    return [run["runUid"] for run in body["runs"]], body["total"]


class TestReadTheHistory:
    """``GET /pipeline/history``."""

    def test_a_run_as_the_list_carries_it(self, v1_client: Callable[..., TestClient], library: Path) -> None:
        """Its times in ISO UTC, its counts, the failing step, how many it blocked."""
        steps = [
            {"name": "ingest", "status": "success", "success_count": 3, "skip_count": 1},
            {"name": "verify", "status": "success", "counts": {"blocked": 2}},
            {"name": "dispatch", "status": "error", "error_count": 1},
        ]
        _row(library, "run-1", outcome="error", steps=steps)

        response = v1_client(rights=_VIEW).get("/pipeline/history")

        assert response.status_code == 200
        body = response.json()
        assert (body["total"], body["degraded"]) == (1, False)
        run = body["runs"][0]
        assert run["startedAt"] == "2026-08-14T05:08:00+00:00"
        assert run["endedAt"] == "2026-08-14T05:08:10+00:00"
        assert (run["runUid"], run["trigger"], run["dryRun"], run["outcome"]) == ("run-1", "web", False, "error")
        assert (run["kind"], run["command"], run["durationS"]) == ("pipeline", None, 10.0)
        assert (run["failedStep"], run["blockedCount"], run["subject"]) == ("dispatch", 2, None)
        assert run["steps"][0] == {
            "name": "ingest",
            "status": "success",
            "successCount": 3,
            "skipCount": 1,
            "errorCount": None,
            "unmatchedCount": None,
            "counts": None,
            "endedAfterRun": False,
            "endedAt": None,
        }

    def test_a_run_still_going_has_no_end(self, v1_client: Callable[..., TestClient], library: Path) -> None:
        """``running``, no end and no duration."""
        _row(library, "run-1", outcome="running")

        run = v1_client(rights=_VIEW).get("/pipeline/history").json()["runs"][0]

        assert (run["outcome"], run["endedAt"], run["durationS"], run["failedStep"]) == ("running", None, None, None)

    def test_a_mediums_passage_names_it(self, v1_client: Callable[..., TestClient], library: Path) -> None:
        """A tunnel's row carries its title as ``subject``, and names no command."""
        _row(library, "run-1", command="tunnel", options_json=json.dumps({"subject": "A Film"}))

        run = v1_client(rights=_VIEW).get("/pipeline/history").json()["runs"][0]

        assert (run["subject"], run["command"]) == ("A Film", None)

    def test_a_climbing_tunnel_is_listed_on_its_rung(
        self, v1_client: Callable[..., TestClient], library: Path, test_config: Config
    ) -> None:
        """D22, through the services as the process builds them: a tunnel request running in ``app.db``."""
        _row(library, "run-1")
        tunnel = Tunnel(
            id=TunnelId("tunnel-1"),
            created_at=int(_START),
            updated_at=int(_START),
            release_name="A.Show.S04.1080p",
            season=4,
        )
        tunnel.advance(Rung.DISPATCH, int(_START) + 60)
        request = RunRequest.ask(
            RunKind.TUNNEL,
            RunTrigger.SYSTEM,
            TunnelJob(TunnelAction.START, tunnel.id),
            AccountId("account-admin"),
            _START + 30,
        )
        with closing(build_app_store(test_config)) as store:
            store.tunnels.save(tunnel)
            store.runs.insert(request)
            request.admit(None, _START + 40)
            store.runs.save(request)

        body = v1_client(rights=_VIEW).get("/pipeline/history").json()

        live = body["runs"][0]
        assert ([run["runUid"] for run in body["runs"]], body["total"]) == ([request.uid, "run-1"], 2)
        assert (live["outcome"], live["season"], live["release"]) == ("running", 4, "A.Show.S04.1080p")
        assert [(step["name"], step["status"]) for step in live["steps"]] == [("dispatch", "running")]

    def test_a_page_is_a_slice_of_the_total(self, v1_client: Callable[..., TestClient], library: Path) -> None:
        """``limit`` and ``offset`` cut, the total does not move."""
        for index in range(5):
            _row(library, f"run-{index}", started_at=_START + index)
        client = v1_client(rights=_VIEW)

        assert _uids(client, "?limit=2&offset=1") == (["run-3", "run-2"], 5)
        assert _uids(client, "?offset=9") == ([], 5)

    @pytest.mark.parametrize(
        ("query", "expected"),
        [
            ("", ["run-2", "run-1", "run-0"]),
            ("?sort=-started_at", ["run-2", "run-1", "run-0"]),
            ("?sort=started_at", ["run-0", "run-1", "run-2"]),
        ],
        ids=["default", "newest", "oldest"],
    )
    def test_both_sorts(
        self, v1_client: Callable[..., TestClient], library: Path, query: str, expected: list[str]
    ) -> None:
        """Newest first unless asked otherwise."""
        for index in range(3):
            _row(library, f"run-{index}", started_at=_START + index)

        assert _uids(v1_client(rights=_VIEW), query) == (expected, 3)

    @pytest.mark.parametrize(
        ("query", "expected"),
        [
            ("", ["command", "pass"]),
            ("?kind=all", ["command", "pass"]),
            ("?kind=pipeline", ["pass"]),
            ("?kind=maintenance", ["command"]),
        ],
        ids=["default", "all", "pipeline", "maintenance"],
    )
    def test_the_three_kinds(
        self, v1_client: Callable[..., TestClient], library: Path, query: str, expected: list[str]
    ) -> None:
        """Each keeps its own, and counts only them."""
        _row(library, "pass", started_at=_START)
        _row(library, "command", started_at=_START + 1, kind="maintenance", command="library-gc")

        assert _uids(v1_client(rights=_VIEW), query) == (expected, len(expected))

    def test_a_quiet_pass_that_succeeded_is_not_listed(
        self, v1_client: Callable[..., TestClient], library: Path
    ) -> None:
        """A failed one is."""
        command = sorted(QUIET_COMMANDS)[0]
        _row(library, "quiet", kind="maintenance", command=command)
        _row(library, "failed", kind="maintenance", command=command, outcome="error")

        assert _uids(v1_client(rights=_VIEW)) == (["failed"], 1)

    def test_a_history_that_cannot_be_read_is_degraded(
        self, v1_client: Callable[..., TestClient], library: Path
    ) -> None:
        """200 with ``degraded``, never a short list passing for a whole one."""
        with sqlite3.connect(library) as conn:
            conn.execute("DROP TABLE pipeline_run")
        conn.close()

        response = v1_client(rights=_VIEW).get("/pipeline/history")

        assert response.status_code == 200
        assert response.json() == {"runs": [], "total": 0, "degraded": True}

    @pytest.mark.parametrize("query", ["?sort=ended_at", "?kind=other", "?limit=many"])
    def test_a_parameter_outside_the_contract_is_invalid(
        self, v1_client: Callable[..., TestClient], query: str
    ) -> None:
        """400 ``request.invalid``."""
        response = v1_client(rights=_VIEW).get(f"/pipeline/history{query}")

        assert (response.status_code, response.json()["code"]) == (400, "request.invalid")

    def test_it_asks_the_right_to_view_the_system(self, v1_client: Callable[..., TestClient]) -> None:
        """``pipeline.control`` alone does not read."""
        response = v1_client(rights=frozenset({Right.PIPELINE_CONTROL})).get("/pipeline/history")

        assert (response.status_code, response.json()["code"]) == (403, "right.missing")


class TestReadOneRun:
    """``GET /pipeline/history/{runUid}``."""

    def test_a_run_in_full(self, v1_client: Callable[..., TestClient], library: Path) -> None:
        """Each step's times and reason codes, the error, the options and the output."""
        steps = [
            {
                "name": "ingest",
                "status": "success",
                "started_at": _START,
                "ended_at": _START + 4,
                "success_count": 1,
                "reason_codes": [{"code": "step.ingest.copied", "params": {"name": "A.Film.mkv"}}],
            },
            {
                "name": "sort",
                "status": "error",
                "started_at": _START + 4,
                "ended_at": _START + 5,
                "reason_codes": [{"code": "step.more", "params": {"count": 3}}],
            },
            {"name": "clean", "status": "success"},
        ]
        _row(
            library,
            "run-1",
            outcome="error",
            kind="maintenance",
            command="library-gc",
            steps=steps,
            error="OSError: boom",
            options_json="{}",
            output_tail="last line",
        )

        response = v1_client(rights=_VIEW).get("/pipeline/history/run-1")

        assert response.status_code == 200
        body = response.json()
        assert (body["runUid"], body["outcome"], body["kind"], body["command"]) == (
            "run-1",
            "error",
            "maintenance",
            "library-gc",
        )
        assert (body["startedAt"], body["endedAt"]) == ("2026-08-14T05:08:00+00:00", "2026-08-14T05:08:10+00:00")
        assert (body["error"], body["optionsJson"], body["outputTail"]) == ("OSError: boom", "{}", "last line")
        ingest, failed, clean = body["steps"]
        assert (ingest["startedAt"], ingest["endedAt"], ingest["elapsedS"]) == (
            "2026-08-14T05:08:00+00:00",
            "2026-08-14T05:08:04+00:00",
            4.0,
        )
        assert ingest["reasons"] == [{"code": "step.ingest.copied", "params": {"name": "A.Film.mkv"}}]
        assert failed["status"] == "error"
        # A count stays an integer: the interface words « 3 », never « 3.0 ».
        assert '"params":{"count":3}' in response.text
        assert (clean["startedAt"], clean["endedAt"], clean["elapsedS"], clean["reasons"]) == (None, None, None, None)

    def test_a_check_still_running_serves_its_figures_and_why_media_are_not_taken(
        self, v1_client: Callable[..., TestClient], library: Path, test_config: Config
    ) -> None:
        """One taken, one the size ceiling refused, one its search did not reach: nothing null, no row named."""
        with closing(build_acquire_store(test_config.acquire)) as store:
            ref = MediaRef(tvdb_id=9_300_001)
            followed = store.follow.add(FollowedSeries(media_ref=ref, title="Quiet Harbour", added_at=1))
            taken, refused, waiting = (
                store.wanted.add(
                    WantedItem(
                        media_ref=ref,
                        kind="episode",
                        status="pending",
                        enqueued_at=1,
                        followed_id=followed,
                        season=1,
                        episode=number,
                    )
                )
                for number in (1, 2, 3)
            )
        over = SearchRefusals(raw=2, causes={RefusalCause.OVER_SIZE: 2}, accepted_audio=("VF",), max_release_size_gb=5)
        with closing(sqlite3.connect(test_config.acquire.db_path)) as conn, conn:
            conn.execute(
                "UPDATE wanted SET status = 'grabbed', grabbed_hash = ?, last_search_at = 5 WHERE id = ?",
                ("a" * 40, taken),
            )
            conn.execute(
                "UPDATE wanted SET last_search_at = 5, last_search_outcome = 'all_filtered', last_search_found = 0,"
                " last_search_refusals_json = ? WHERE id = ?",
                (over.to_json(), refused),
            )
        step = {
            "name": "follow-detect",
            "status": "success",
            "counts": {"enqueued": 3},
            "wanted_ids": [taken, refused, waiting],
        }
        _row(library, "check", outcome="running", kind="maintenance", command="follow-detect", steps=[step])

        (served,) = v1_client(rights=_VIEW).get("/pipeline/history/check").json()["steps"]

        assert served["counts"] == {"enqueued": 3, "available": 1, "grabbed": 1, "unsearched": 1}
        assert served["notTaken"] == [
            {
                "count": 1,
                "refusals": {
                    "rawCount": 2,
                    "acceptedAudio": ["VF"],
                    "causes": [{"cause": "over_size", "count": 2}],
                    "maxReleaseSizeDecimalGigabytes": 5,
                },
            }
        ]

    def test_a_failure_the_engine_composed_is_a_code_with_its_facts(
        self, v1_client: Callable[..., TestClient], library: Path
    ) -> None:
        """The interface words ``errorCode`` and ``errorParams``; ``error`` is the English line of the log."""
        _row(
            library,
            "timed-out",
            outcome="error",
            kind="maintenance",
            command="library-gc",
            error="Step library-gc interrupted after 600s",
            error_code="step_timeout",
            error_params='{"step": "library-gc", "seconds": 600}',
        )

        body = v1_client(rights=_VIEW).get("/pipeline/history/timed-out").json()

        assert body["errorCode"] == "step_timeout"
        assert body["errorParams"] == {"step": "library-gc", "seconds": 600}
        assert body["error"] == "Step library-gc interrupted after 600s"

    def test_a_failure_that_said_why_serves_one_typed_reason_and_facts_without_the_key(
        self, v1_client: Callable[..., TestClient], library: Path
    ) -> None:
        """Row 949: ``failedReason`` is the typed field; the reserved key never reaches ``errorParams``."""
        said = StepReason(StepReasonCode.DISPATCH_IDENTITY_UNVERIFIED, {"name": "Dune (2021)", "cause": "no_id"})
        stored = {"action": "skipped", "reason": "raw English", PARAM_STEP_REASON: step_reason_json(said)}
        _row(
            library,
            "passage",
            outcome="error",
            error="dispatch skipped: raw English",
            error_code="dispatch_refused",
            error_params=json.dumps(stored),
        )

        body = v1_client(rights=_VIEW).get("/pipeline/history/passage").json()

        assert body["failedReason"] == {
            "code": "step.dispatch.identity_unverified",
            "params": {"name": "Dune (2021)", "cause": "no_id"},
        }
        assert body["errorParams"] == {"action": "skipped", "reason": "raw English"}
        assert PARAM_STEP_REASON not in json.dumps(body)

    def test_a_failure_with_no_reason_serves_none(self, v1_client: Callable[..., TestClient], library: Path) -> None:
        """A row stored before the reason existed serves ``failedReason`` null and its facts as stored."""
        _row(
            library,
            "old",
            outcome="error",
            error="dispatch skipped: disk full",
            error_code="dispatch_refused",
            error_params='{"action": "skipped", "reason": "disk full"}',
        )

        body = v1_client(rights=_VIEW).get("/pipeline/history/old").json()

        assert body["failedReason"] is None
        assert body["errorParams"] == {"action": "skipped", "reason": "disk full"}

    def test_an_exception_has_no_code(self, v1_client: Callable[..., TestClient], library: Path) -> None:
        """An exception's text stays in ``error`` verbatim; the code and its facts are ``null``."""
        _row(library, "raised", outcome="error", kind="maintenance", command="library-gc", error="OSError: boom")

        body = v1_client(rights=_VIEW).get("/pipeline/history/raised").json()

        assert (body["error"], body["errorCode"], body["errorParams"]) == ("OSError: boom", None, None)

    def test_a_code_no_reader_knows_is_served_as_none(
        self, v1_client: Callable[..., TestClient], library: Path
    ) -> None:
        """A row written by a newer build does not fail the read: its code is left out, its text stays."""
        _row(library, "newer", outcome="error", error="Some line", error_code="no_such_code", error_params="{}")

        body = v1_client(rights=_VIEW).get("/pipeline/history/newer").json()

        assert (body["error"], body["errorCode"], body["errorParams"]) == ("Some line", None, None)

    def test_an_unknown_run_is_not_found(self, v1_client: Callable[..., TestClient], library: Path) -> None:
        """404 ``run.not_found``: the route exists, it is the run that does not (row 536 D18)."""
        response = v1_client(rights=_VIEW).get("/pipeline/history/no-such-run")

        body = response.json()
        assert (response.status_code, body["code"]) == (404, "run.not_found")
        assert body["detail"] == "No run carries that identifier."

    def test_a_queued_run_reads_as_queued(
        self, v1_client: Callable[..., TestClient], library: Path, test_config: Config
    ) -> None:
        """Row 536 D18: the run an ask just named is read before the supervisor admits it, and it is queued.

        It was answered ``route.unknown`` until its ``pipeline_run`` row existed, so the screen that asked for
        it read a missing route for a run that was only waiting.
        """
        request = RunRequest.ask(
            RunKind.ACQUISITION,
            RunTrigger.WEB,
            AcquisitionJob(kind=JobKind.DETECT),
            AccountId("account-admin"),
            _START,
        )
        with closing(build_app_store(test_config)) as store:
            store.runs.insert(request)

        response = v1_client(rights=_VIEW).get(f"/pipeline/history/{request.uid}")

        assert response.status_code == 200, response.text
        body = response.json()
        assert (body["runUid"], body["outcome"], body["endedAt"], body["steps"]) == (request.uid, "queued", None, [])
        assert (body["kind"], body["command"], body["trigger"]) == ("maintenance", "follow-detect", "web")
        assert body["startedAt"] == "2026-08-14T05:08:00+00:00"

    def test_a_queued_run_is_not_listed(
        self, v1_client: Callable[..., TestClient], library: Path, test_config: Config
    ) -> None:
        """Only the read of one run knows the queue: a page lists runs, and a waiting ask is not one yet."""
        request = RunRequest.ask(
            RunKind.ACQUISITION, RunTrigger.WEB, AcquisitionJob(kind=JobKind.DETECT), AccountId("account-admin"), _START
        )
        with closing(build_app_store(test_config)) as store:
            store.runs.insert(request)

        body = v1_client(rights=_VIEW).get("/pipeline/history").json()

        assert (body["runs"], body["total"]) == ([], 0)

    def test_a_request_that_settled_with_no_row_is_not_found(
        self, v1_client: Callable[..., TestClient], library: Path, test_config: Config
    ) -> None:
        """A request given up before it ran left no run: it is not found, never queued."""
        request = RunRequest.ask(
            RunKind.ACQUISITION, RunTrigger.WEB, AcquisitionJob(kind=JobKind.DETECT), AccountId("account-admin"), _START
        )
        with closing(build_app_store(test_config)) as store:
            store.runs.insert(request)
            request.abandon(_START + 2)
            store.runs.save(request)

        response = v1_client(rights=_VIEW).get(f"/pipeline/history/{request.uid}")

        assert (response.status_code, response.json()["code"]) == (404, "run.not_found")

    def test_a_history_that_cannot_be_read_is_unavailable(
        self, v1_client: Callable[..., TestClient], library: Path
    ) -> None:
        """503 ``library.unavailable``, never « not found »."""
        with sqlite3.connect(library) as conn:
            conn.execute("DROP TABLE pipeline_run")
        conn.close()

        response = v1_client(rights=_VIEW).get("/pipeline/history/run-1")

        assert (response.status_code, response.json()["code"]) == (503, "library.unavailable")

    def test_it_asks_the_right_to_view_the_system(self, v1_client: Callable[..., TestClient]) -> None:
        """``pipeline.control`` alone does not read."""
        response = v1_client(rights=frozenset({Right.PIPELINE_CONTROL})).get("/pipeline/history/run-1")

        assert (response.status_code, response.json()["code"]) == (403, "right.missing")
