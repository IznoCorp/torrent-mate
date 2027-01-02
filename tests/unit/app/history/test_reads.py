"""The history's reads (K8 DESIGN § 2.3): one query for a page, the quiet passes left out, the reason codes."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from personalscraper.app.errors import AppUnavailable
from personalscraper.app.history import run_reader
from personalscraper.app.history.reads import RunErrorCode, RunHistory
from personalscraper.app.history.run_reader import PipelineStepRecord, RunHistoryIndex, RunRow
from personalscraper.app.tunnels.blocks import PARAM_STEP_REASON, step_reason_json
from personalscraper.core.app_store import ensure_app_schema
from personalscraper.pipeline_history import PipelineRunWriter
from personalscraper.reports.reasons import StepReason, StepReasonCode
from tests.unit.app.library.world import FixtureIndex


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    """A migrated ``app.db``, which holds ``pipeline_run`` (k9 P17a).

    Args:
        tmp_path: The test's temporary directory.

    Returns:
        Its path.
    """
    path = tmp_path / "app.db"
    ensure_app_schema(path)
    return path


def _row(
    db_path: Path,
    uid: str,
    *,
    started_at: float,
    outcome: str = "success",
    kind: str = "pipeline",
    command: str | None = None,
    steps: list[dict[str, Any]] | None = None,
    ended_at: float | None = None,
    options_json: str | None = None,
    error: str | None = None,
    output_tail: str | None = None,
) -> None:
    """Insert one ``pipeline_run`` row.

    Args:
        db_path: ``app.db``.
        uid: The run's uid.
        started_at: When it started, epoch seconds.
        outcome: How it ended, or ``running``.
        kind: ``pipeline`` or ``maintenance``.
        command: A maintenance run's command.
        steps: Its ``steps_json`` entries.
        ended_at: When it ended; 10 s after its start when not given and it ended.
        options_json: Its options.
        error: Its recorded error.
        output_tail: Its output's tail.
    """
    if ended_at is None and outcome != "running":
        ended_at = started_at + 10
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            "INSERT INTO pipeline_run (run_uid, trigger, dry_run, started_at, ended_at, outcome, steps_json, error,"
            " kind, command, options_json, output_tail) VALUES (?, 'web', 0, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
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
            ),
        )
        conn.commit()
    finally:
        conn.close()


def test_twenty_rows_are_read_in_one_query(db_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A page of twenty runs, their counts and their total, costs one statement on the history."""
    for index in range(25):
        _row(db_path, f"run-{index:02d}", started_at=1000.0 + index, steps=[{"name": "sort", "status": "success"}])
    statements: list[str] = []
    opened = run_reader.connect_read_only

    def traced(*args: Any, **kwargs: Any) -> sqlite3.Connection:
        """Open the connection and record every statement it runs.

        Returns:
            The connection.
        """
        conn = opened(*args, **kwargs)
        conn.set_trace_callback(statements.append)
        return conn

    monkeypatch.setattr(run_reader, "connect_read_only", traced)

    page = RunHistory(db_path).page(limit=20)

    assert (len(page.runs), page.total, page.degraded) == (20, 25, False)
    assert len([statement for statement in statements if "pipeline_run" in statement]) == 1


def test_a_quiet_success_is_left_out_a_quiet_failure_listed_and_the_total_counts_what_is_listed(
    db_path: Path,
) -> None:
    """The hourly passes that succeeded stay out of the list and of its total; every other run is in it."""
    _row(db_path, "run", started_at=1000.0)
    _row(db_path, "sweep-ok", started_at=1001.0, kind="maintenance", command="seed-sweep")
    _row(db_path, "check-ok", started_at=1002.0, kind="maintenance", command="health-check")
    _row(db_path, "sweep-bad", started_at=1003.0, kind="maintenance", command="seed-sweep", outcome="error")
    _row(db_path, "check-cut", started_at=1004.0, kind="maintenance", command="health-check", outcome="killed")
    _row(db_path, "grab", started_at=1005.0, kind="maintenance", command="grab")

    history = RunHistory(db_path)
    page = history.page()

    assert [run.run_uid for run in page.runs] == ["grab", "check-cut", "sweep-bad", "run"]
    assert page.total == 4
    past = history.page(limit=2, offset=10)
    assert (past.runs, past.total) == ((), 4)


def test_the_list_pages_sorts_and_filters_by_kind(db_path: Path) -> None:
    """Oldest or newest first, a page of each, and one kind alone."""
    _row(db_path, "a", started_at=1000.0)
    _row(db_path, "b", started_at=1001.0, kind="maintenance", command="grab")
    _row(db_path, "c", started_at=1002.0)
    history = RunHistory(db_path)

    assert [run.run_uid for run in history.page(ascending=True, limit=2).runs] == ["a", "b"]
    assert [run.run_uid for run in history.page(limit=2, offset=1).runs] == ["b", "a"]
    pipeline = history.page(kind="pipeline")
    assert ([run.run_uid for run in pipeline.runs], pipeline.total) == (["c", "a"], 2)
    maintenance = history.page(kind="maintenance")
    assert ([run.run_uid for run in maintenance.runs], maintenance.total) == (["b"], 1)


def test_the_list_is_in_the_order_the_runs_ended(db_path: Path) -> None:
    """Each line says when its run ended: a long one started first comes after those it outlasted."""
    _row(db_path, "long", started_at=1000.0, ended_at=5000.0, kind="maintenance", command="library-scan")
    _row(db_path, "short", started_at=2000.0, ended_at=2010.0, kind="maintenance", command="grab")
    _row(db_path, "running", started_at=6000.0, ended_at=None, outcome="running")

    assert [run.run_uid for run in RunHistory(db_path).page().runs] == ["running", "long", "short"]


def test_a_row_says_its_counts_its_failed_step_its_blocked_media_and_its_subject(db_path: Path) -> None:
    """The first step in error, the blocked media of every step, and a tunnel's title."""
    _row(
        db_path,
        "tunnel",
        started_at=1000.0,
        ended_at=1090.0,
        outcome="error",
        command="tunnel",
        options_json=json.dumps({"subject": "Some Film"}),
        steps=[
            {"name": "sort", "status": "success", "success_count": 2, "skip_count": 1, "counts": {"detected": 3}},
            {"name": "scrape", "status": "error", "error_count": 1, "unmatched_count": 4},
            {"name": "verify", "status": "error", "counts": {"blocked": 2}},
            {"name": "dispatch", "status": "success", "counts": {"blocked": 1}},
        ],
    )

    (run,) = RunHistory(db_path).page().runs

    assert (run.failed_step, run.blocked_count, run.subject) == ("scrape", 3, "Some Film")
    assert (run.kind, run.command, run.outcome, run.duration_s) == ("pipeline", None, "error", 90.0)
    sort, scrape = run.steps[0], run.steps[1]
    assert (sort.success_count, sort.skip_count, sort.counts) == (2, 1, {"detected": 3})
    assert (scrape.error_count, scrape.unmatched_count) == (1, 4)


def test_a_run_with_nothing_special_has_no_failed_step_and_no_subject(db_path: Path) -> None:
    """A running maintenance run: no end, no duration, its command, nothing blocked."""
    _row(db_path, "live", started_at=1000.0, outcome="running", kind="maintenance", command="library-gc")

    (run,) = RunHistory(db_path).page().runs

    assert (run.failed_step, run.blocked_count, run.subject) == (None, 0, None)
    assert (run.outcome, run.ended_at, run.duration_s, run.command) == ("running", None, None, "library-gc")


def test_one_run_answers_its_steps_with_their_reason_codes(db_path: Path) -> None:
    """The reasons the run stored as codes, with each step's times; the error and the output as recorded."""
    writer = PipelineRunWriter(db_path)
    writer.insert("run", trigger="web", dry_run=True, pid=1)
    writer.update_step(
        "run",
        "sort",
        1000.0,
        1004.0,
        "success",
        success_count=1,
        reason_codes=[StepReason(StepReasonCode.SORT_MOVED, {"name": "Some Film", "destination": "movies"})],
    )
    writer.finalize("run", "error", error="RuntimeError: boom", output_tail="the tail")

    detail = RunHistory(db_path).run("run")

    assert detail is not None
    assert (detail.dry_run, detail.error, detail.output_tail) == (True, "RuntimeError: boom", "the tail")
    (step,) = detail.steps
    assert (step.started_at, step.ended_at) == (1000.0, 1004.0)
    assert step.reasons == (StepReason(StepReasonCode.SORT_MOVED, {"name": "Some Film", "destination": "movies"}),)


def test_a_failure_the_engine_composed_answers_its_code_and_its_facts(db_path: Path) -> None:
    """The writer records the code beside the English line; the read answers both, the facts as a mapping."""
    writer = PipelineRunWriter(db_path)
    writer.insert("run", trigger="web", dry_run=False, pid=1)
    writer.finalize(
        "run",
        "error",
        error="Step x interrupted after 30s",
        error_code=RunErrorCode.STEP_TIMEOUT,
        error_params={"step": "x", "seconds": 30},
    )

    detail = RunHistory(db_path).run("run")

    assert detail is not None
    assert (detail.error, detail.error_code, detail.error_params) == (
        "Step x interrupted after 30s",
        RunErrorCode.STEP_TIMEOUT,
        {"step": "x", "seconds": 30},
    )


def _finalized(db_path: Path, params: dict[str, str]) -> None:
    """Record a run that failed with a refused dispatch and these stored facts.

    Args:
        db_path: ``app.db``.
        params: The facts stored beside the code.
    """
    writer = PipelineRunWriter(db_path)
    writer.insert("run", trigger="web", dry_run=False, pid=1)
    writer.finalize(
        "run", "error", error="dispatch skipped", error_code=RunErrorCode.DISPATCH_REFUSED, error_params=params
    )


def test_a_row_holding_a_step_reason_serves_it_typed_and_its_facts_without_the_key(db_path: Path) -> None:
    """Row 949: the reason rides in the stored facts under one reserved key; the read lifts it out."""
    said = StepReason(StepReasonCode.DISPATCH_IDENTITY_UNVERIFIED, {"name": "Dune (2021)", "cause": "no_id"})
    stored = {"action": "skipped", "reason": "raw English", PARAM_STEP_REASON: step_reason_json(said)}
    _finalized(db_path, stored)

    detail = RunHistory(db_path).run("run")

    assert detail is not None
    assert detail.failed_reason == said
    assert detail.error_params == {"action": "skipped", "reason": "raw English"}


@pytest.mark.parametrize(
    "kept",
    ['{"code": "step.no.such_code", "params": {}}', "not json", '{"params": {}}'],
)
def test_a_stored_reason_that_does_not_read_serves_none_and_never_the_raw_text(db_path: Path, kept: str) -> None:
    """An unknown code or an unreadable text is no reason, and the reserved key is never served among the facts."""
    stored = {"action": "skipped", "reason": "raw English", PARAM_STEP_REASON: kept}
    _finalized(db_path, stored)

    detail = RunHistory(db_path).run("run")

    assert detail is not None
    assert detail.failed_reason is None
    assert detail.error_params == {"action": "skipped", "reason": "raw English"}


def test_a_row_stored_before_the_reason_serves_as_it_did(db_path: Path) -> None:
    """A row with no reserved key: its facts as stored, no reason."""
    _finalized(db_path, {"action": "skipped", "reason": "disk full"})

    detail = RunHistory(db_path).run("run")

    assert detail is not None
    assert (detail.failed_reason, detail.error_params) == (None, {"action": "skipped", "reason": "disk full"})


def test_an_exception_answers_no_code(db_path: Path) -> None:
    """A finalize without a code leaves the columns empty: the text is the exception's, verbatim."""
    writer = PipelineRunWriter(db_path)
    writer.insert("run", trigger="web", dry_run=False, pid=1)
    writer.finalize("run", "error", error="RuntimeError: boom")

    detail = RunHistory(db_path).run("run")

    assert detail is not None
    assert (detail.error, detail.error_code, detail.error_params) == ("RuntimeError: boom", None, None)


def test_a_row_without_reason_codes_answers_none(db_path: Path) -> None:
    """A run recorded before reasons were codes: the sentences are not served as reasons."""
    _row(db_path, "old", started_at=1000.0, steps=[{"name": "sort", "status": "success", "reasons": ["a sentence"]}])

    detail = RunHistory(db_path).run("old")

    assert detail is not None
    assert detail.steps[0].reasons is None


def test_a_code_or_a_parameter_no_reader_knows_is_left_out(db_path: Path) -> None:
    """A stored entry that is no reason of today's code does not fail the read."""
    codes = [
        {"code": "step.sort.gone", "params": {}},
        {"code": "step.sort.moved", "params": {"name": {"nested": 1}}},
        "text",
        {"code": "step.skipped", "params": {}},
    ]
    _row(db_path, "run", started_at=1000.0, steps=[{"name": "sort", "status": "success", "reason_codes": codes}])

    detail = RunHistory(db_path).run("run")

    assert detail is not None
    assert detail.steps[0].reasons == (StepReason(StepReasonCode.SKIPPED),)


def test_an_unknown_run_is_none(db_path: Path) -> None:
    """No row, no run."""
    assert RunHistory(db_path).run("nothing") is None


def test_an_unreadable_history_is_degraded_in_the_list_and_refused_for_one_run(tmp_path: Path) -> None:
    """A list that could not be read says so; one run is refused, never « not found »."""
    history = RunHistory(tmp_path / "absent.db")

    page = history.page()

    assert (page.runs, page.total, page.degraded) == ((), 0, True)
    with pytest.raises(AppUnavailable):
        history.run("run")


def _tunnel_steps(*stays: tuple[str, float, float]) -> list[dict[str, Any]]:
    """A tunnel passage's ``steps_json``: each rung done between its two instants.

    Args:
        *stays: ``(rung, entered, left)``.

    Returns:
        The entries.
    """
    return [
        {"name": name, "status": "success", "success_count": 1, "started_at": entered, "ended_at": left}
        for name, entered, left in stays
    ]


def test_a_tunnel_passage_lasts_its_rungs_never_the_wait_between_them(db_path: Path) -> None:
    """D21: ingested, then refused at its sibling's medium lock for 15 min: the duration is its rungs' 2 min 12."""
    _row(
        db_path,
        "waited",
        started_at=1000.0,
        ended_at=2032.0,
        command="tunnel",
        options_json=json.dumps({"subject": "A Show"}),
        steps=_tunnel_steps(("ingest", 1000.0, 1000.0), ("sort", 1900.0, 1902.0), ("dispatch", 1902.0, 2032.0)),
    )

    (run,) = RunHistory(db_path).page().runs

    assert run.duration_s == 132.0


def test_tunnel_passages_name_their_season_and_release_and_are_listed_by_their_filing(db_path: Path) -> None:
    """D22: two seasons of one show opened together are told apart, the one filed last listed first."""
    for uid, season, filed in (("s04", 4, 1300.0), ("s08", 8, 1100.0)):
        _row(
            db_path,
            uid,
            started_at=1000.0 + season,
            ended_at=filed,
            command="tunnel",
            options_json=json.dumps({"subject": "A Show", "season": season, "release": f"A.Show.S0{season}.1080p"}),
            steps=_tunnel_steps(("ingest", 1000.0 + season, filed)),
        )

    runs = RunHistory(db_path).page().runs

    assert [(run.run_uid, run.season, run.release) for run in runs] == [
        ("s04", 4, "A.Show.S04.1080p"),
        ("s08", 8, "A.Show.S08.1080p"),
    ]


def _running(uid: str, started_at: float) -> RunRow:
    """A tunnel request still climbing, as its source answers it.

    Args:
        uid: The request's uid.
        started_at: When it was admitted.

    Returns:
        Its row.
    """
    return RunRow(
        run_uid=uid,
        trigger="system",
        dry_run=False,
        started_at=started_at,
        ended_at=None,
        outcome="running",
        kind="pipeline",
        command="tunnel",
        options_json=json.dumps({"subject": "A Show", "season": 8, "release": "A.Show.S08.1080p"}),
        steps=(PipelineStepRecord(name="dispatch", status="running", started_at=started_at),),
    )


def test_a_running_tunnel_heads_the_newest_page_on_its_rung_and_is_read_alone(db_path: Path) -> None:
    """D22: a tunnel climbing is the newest line, running, counted and paged as one more; one run answers it."""
    _row(db_path, "a", started_at=1000.0)
    _row(db_path, "b", started_at=1001.0, kind="maintenance", command="grab")
    history = RunHistory(db_path, running=lambda: (_running("live", 2000.0),))

    page = history.page()
    assert ([run.run_uid for run in page.runs], page.total) == (["live", "b", "a"], 3)
    live = page.runs[0]
    assert (live.outcome, live.ended_at, live.duration_s) == ("running", None, None)
    assert (live.subject, live.season, live.release) == ("A Show", 8, "A.Show.S08.1080p")
    assert [(step.name, step.status) for step in live.steps] == [("dispatch", "running")]
    assert [run.run_uid for run in history.page(limit=2, offset=1).runs] == ["b", "a"]
    assert [run.run_uid for run in history.page(ascending=True).runs] == ["a", "b", "live"]
    assert [run.run_uid for run in history.page(kind="maintenance").runs] == ["b"]
    detail = history.run("live")
    assert detail is not None
    assert (detail.outcome, detail.subject) == ("running", "A Show")


def test_an_unreadable_app_db_still_lists_the_rows_and_refuses_one_run_it_would_have_held(db_path: Path) -> None:
    """``app.db`` unread: the page lists ``library.db``'s rows said degraded; one run not there is refused."""
    _row(db_path, "a", started_at=1000.0)

    def unreadable() -> tuple[RunRow, ...]:
        """An ``app.db`` another process holds.

        Raises:
            sqlite3.OperationalError: Always.
        """
        raise sqlite3.OperationalError("database is locked")

    history = RunHistory(db_path, running=unreadable)

    page = history.page()
    assert ([run.run_uid for run in page.runs], page.total, page.degraded) == (["a"], 1, True)
    assert history.run("a") is not None
    with pytest.raises(AppUnavailable):
        history.run("live")


def test_a_passage_names_its_medium_by_the_display_title_not_the_folder_it_was_filed_in(
    tmp_path: Path, db_path: Path
) -> None:
    """Row 426: the subject a passage recorded is a folder name; the history says the title every screen says.

    The folder cannot spell the colon the NFO's title holds, so the same medium read two ways. The list, one
    run and a running line are told alike, a past run's recorded folder included; a subject that is no folder
    (a follow's title, a release's name) and a folder two media hold stay as recorded.
    """
    folder = "The Rookie Le Flic de Los Angeles (2018)"
    index = FixtureIndex(tmp_path / "library.db")
    rookie = index.item("The Rookie Le Flic de Los Angeles", tmdb="79744")
    index.movie_file(rookie, f"series/{folder}")
    index.conn.execute(
        "INSERT INTO item_attribute(item_id, key, value) VALUES (?, 'display_title', ?)",
        (rookie, "The Rookie : Le Flic de Los Angeles"),
    )
    for number in (1, 2):
        twin = index.item(f"Twin {number}", tmdb=str(number))
        index.movie_file(twin, "films/Twin (2020)", disk=number)
    index.conn.close()
    for uid, subject, at in (
        ("rookie", folder, 1000.0),
        ("follow", "Pluto", 1001.0),
        ("twin", "Twin (2020)", 1002.0),
    ):
        _row(db_path, uid, started_at=at, command="tunnel", options_json=json.dumps({"subject": subject}))

    def climbing() -> tuple[RunRow, ...]:
        """The one tunnel request still climbing, filed in the same folder.

        Returns:
            Its running line.
        """
        return (
            RunRow(
                "live", "web", False, 2000.0, None, "running", "pipeline", "tunnel", json.dumps({"subject": folder}), ()
            ),
        )

    history = RunHistory(db_path, index.path, running=climbing)

    subjects = {run.run_uid: run.subject for run in history.page().runs}
    assert subjects == {
        "live": "The Rookie : Le Flic de Los Angeles",
        "rookie": "The Rookie : Le Flic de Los Angeles",
        "follow": "Pluto",
        "twin": "Twin (2020)",
    }
    detail = history.run("rookie")
    assert detail is not None
    assert detail.subject == "The Rookie : Le Flic de Los Angeles"


def test_a_run_no_row_holds_is_the_queue_s_line_and_an_unread_queue_refuses_it(db_path: Path) -> None:
    """Row 536 D18: a request waiting is told by its uid; the queue unread is refused, never « not found »."""
    waiting = RunRow(
        run_uid="asked",
        trigger="web",
        dry_run=False,
        started_at=1000.0,
        ended_at=None,
        outcome="queued",
        kind="maintenance",
        command="follow-detect",
        options_json=None,
        steps=(),
    )

    def unreadable(run_uid: str) -> RunRow | None:
        """An ``app.db`` another process holds.

        Args:
            run_uid: The uid asked.

        Raises:
            sqlite3.OperationalError: Always.
        """
        raise sqlite3.OperationalError("database is locked")

    held = RunHistory(db_path, waiting=lambda run_uid: waiting if run_uid == "asked" else None)

    detail = held.run("asked")
    assert detail is not None
    assert (detail.outcome, detail.ended_at, detail.command, detail.started_at) == (
        "queued",
        None,
        "follow-detect",
        1000.0,
    )
    assert held.run("other") is None
    assert held.page().runs == ()
    with pytest.raises(AppUnavailable):
        RunHistory(db_path, waiting=unreadable).run("asked")


def test_a_run_stored_with_terminal_escapes_is_read_without_them(db_path: Path) -> None:
    """Row 536 D19: rows written before the output was cleaned on writing still read as text."""
    coloured = "\x1b[2m17:50\x1b[0m [\x1b[32minfo\x1b[0m] indexer.cli.status"
    _row(db_path, "old", started_at=1000.0, kind="maintenance", command="library-status", output_tail=coloured)

    detail = RunHistory(db_path).run("old")

    assert detail is not None
    assert detail.output_tail == "17:50 [info] indexer.cli.status"


def test_the_latest_successful_pass_of_a_quiet_job_is_listed_the_older_ones_are_not(db_path: Path) -> None:
    """The pass the schedulers name as a quiet job's last is in the list: the two agree (row 810)."""
    _row(db_path, "check-old", started_at=1000.0, kind="maintenance", command="health-check")
    _row(db_path, "check-last", started_at=1001.0, kind="maintenance", command="health-check")
    _row(db_path, "sweep-bad", started_at=1002.0, kind="maintenance", command="seed-sweep", outcome="error")
    _row(db_path, "sweep-last", started_at=1003.0, kind="maintenance", command="seed-sweep")

    history = RunHistory(db_path)
    page = history.page()

    assert [run.run_uid for run in page.runs] == ["sweep-last", "sweep-bad", "check-last"]
    assert page.total == 3
    with history._runs.reader() as reader:
        assert {reader.last_run_of(command).run_uid for command in ("health-check", "seed-sweep")} == {  # type: ignore[union-attr]
            "check-last",
            "sweep-last",
        }


def test_a_check_of_one_accounts_follows_is_not_the_detection_jobs_last_pass(db_path: Path) -> None:
    """It looked at a few follows only: the job's last pass stays the one that looked at all of them."""
    _row(db_path, "whole", started_at=1000.0, kind="maintenance", command="follow-detect")
    _row(
        db_path, "own", started_at=1001.0, kind="maintenance", command="follow-detect", options_json='{"scope": "own"}'
    )

    with RunHistory(db_path)._runs.reader() as reader:
        last = reader.last_run_of("follow-detect")

    assert last is not None and last.run_uid == "whole"


def test_an_acquisition_pass_asked_for_a_follow_names_that_follow(db_path: Path) -> None:
    """A pass records the follow's id, never a title: the list and the run say the follow's title (row 848)."""
    _row(db_path, "prime", started_at=1000.0, kind="maintenance", command="grab", options_json='{"followed_id":7}')
    _row(db_path, "gone", started_at=1001.0, kind="maintenance", command="grab", options_json='{"followed_id":8}')
    _row(db_path, "whole", started_at=1002.0, kind="maintenance", command="grab")
    asked: list[frozenset[int]] = []

    def titles(ids: frozenset[int]) -> dict[int, str]:
        """The title of follow 7 alone; follow 8 was removed.

        Args:
            ids: The follows asked.

        Returns:
            The titles.
        """
        asked.append(ids)
        return {7: "Les Grues de Marbre"} if 7 in ids else {}

    history = RunHistory(db_path, follow_titles=titles)

    assert [(run.run_uid, run.subject) for run in history.page().runs] == [
        ("whole", None),
        ("gone", None),
        ("prime", "Les Grues de Marbre"),
    ]
    assert asked == [frozenset({7, 8})]
    detail = history.run("prime")
    assert detail is not None and detail.subject == "Les Grues de Marbre"


def test_follow_titles_that_cannot_be_read_leave_the_pass_listed_without_a_subject(db_path: Path) -> None:
    """A run is never refused for its subject."""
    _row(db_path, "prime", started_at=1000.0, kind="maintenance", command="grab", options_json='{"followed_id":7}')

    def broken(_ids: frozenset[int]) -> dict[int, str]:
        raise sqlite3.OperationalError("acquire.db is locked")

    page = RunHistory(db_path, follow_titles=broken).page()

    assert [(run.run_uid, run.subject) for run in page.runs] == [("prime", None)]
    assert page.degraded is False


def test_a_run_that_only_deferred_is_served_incomplete_never_failed(db_path: Path) -> None:
    """``incomplete`` is an outcome of its own (row 824): the list, one run, and no failed step."""
    _row(
        db_path,
        "repair",
        started_at=1000.0,
        kind="maintenance",
        command="library-repair",
        outcome="incomplete",
        steps=[{"name": "library-repair", "status": "incomplete", "counts": {"rc": 4}}],
    )
    history = RunHistory(db_path)

    (listed,) = history.page().runs
    detail = history.run("repair")

    assert (listed.outcome, listed.failed_step) == ("incomplete", None)
    assert detail is not None and (detail.outcome, detail.error) == ("incomplete", None)


@pytest.mark.parametrize(
    ("command", "kind", "error", "steps", "code", "facts"),
    [
        ("prime", "maintenance", "the pass exited 1", None, RunErrorCode.JOB_FAILED, {"code": 1}),
        ("library-gc", "maintenance", "the job exited 2", None, RunErrorCode.JOB_FAILED, {"code": 2}),
        (
            "health-check",
            "maintenance",
            "the job exited 1",
            [{"name": "health-check", "status": "error", "counts": {"anomalies": 2}}],
            RunErrorCode.HEALTH_ANOMALIES,
            {"count": 2, "unrecorded": 1},
        ),
        (
            "seed-sweep",
            "maintenance",
            "RegistryConfigError — provider config is invalid:\n  [locked_capability_orphan] section=X provider=tvdb",
            None,
            RunErrorCode.CONFIG_INVALID,
            {},
        ),
        ("search", "maintenance", "ValueError — bad", None, RunErrorCode.ENGINE_ERROR, {"kind": "ValueError"}),
        (
            None,
            "pipeline",
            "scrape failed: [Errno 2] No such file",
            None,
            RunErrorCode.SCRAPE_FAILED,
            {"error": "[Errno 2] No such file"},
        ),
        (
            None,
            "pipeline",
            "verify blocked at dispatch: no_empty_dirs",
            None,
            RunErrorCode.VERIFY_BLOCKED_AT_DISPATCH,
            {"status": "blocked", "checks": "no_empty_dirs"},
        ),
        (
            None,
            "pipeline",
            "the NFO of Metropolis (1927) names no id to compare with Plex's match",
            None,
            RunErrorCode.NFO_NO_ID,
            {"folder": "Metropolis (1927)"},
        ),
    ],
)
def test_a_failure_stored_with_its_english_line_alone_answers_the_code_the_line_names(
    db_path: Path,
    command: str | None,
    kind: str,
    error: str,
    steps: list[dict[str, Any]] | None,
    code: RunErrorCode,
    facts: dict[str, Any],
) -> None:
    """A row stored before any code existed still answers the code its English line names.

    Preprod reading of 2026-12-26: the run page of an old failure printed « the job exited 1 » and
    « RegistryConfigError — … » to its reader.
    """
    _row(db_path, "old", started_at=1000.0, outcome="error", kind=kind, command=command, error=error, steps=steps)

    detail = RunHistory(db_path).run("old")

    assert detail is not None
    assert (detail.error_code, detail.error_params) == (code, facts)
    assert detail.error == error


def test_a_child_s_output_stays_an_uncoded_error(db_path: Path) -> None:
    """A text no shape names is data: it is served verbatim, with no code."""
    _row(db_path, "old", started_at=1000.0, outcome="error", kind="maintenance", command="library-gc", error="disk I/O")

    detail = RunHistory(db_path).run("old")

    assert detail is not None
    assert (detail.error, detail.error_code, detail.error_params) == ("disk I/O", None, None)


def _batch(name: str, status: str = "success", **counts: int) -> dict[str, Any]:
    """One step of a batch run, as the pipeline records it.

    Args:
        name: The step.
        status: The status recorded.
        counts: Its counts.

    Returns:
        The ``steps_json`` entry.
    """
    return {"name": name, "status": status, "success_count": 0, "error_count": 0, **counts}


def test_a_batch_run_whose_step_counted_errors_ended_incomplete_wherever_it_is_read(db_path: Path) -> None:
    """Recorded ``success`` over « 1 en erreur », it contradicted itself: the step and the run say it, past rows too."""
    steps = [_batch("sort", success_count=2), _batch("scrape", success_count=1, error_count=1)]
    _row(db_path, "partly", started_at=1000.0, steps=steps)
    history = RunHistory(db_path)

    (listed,) = history.page().runs
    detail = history.run("partly")

    assert detail is not None
    for read in (listed, detail):
        assert read.outcome == "incomplete"
        assert [(step.name, step.status) for step in read.steps] == [("sort", "success"), ("scrape", "incomplete")]
    assert listed.failed_step is None
    with RunHistoryIndex(db_path).reader() as reader:
        last = reader.last_pipeline_run()
    assert last is not None and last.outcome == "incomplete"


@pytest.mark.parametrize("outcome", ["success", "error", "killed"])
def test_a_run_with_no_item_in_error_and_one_that_failed_keep_their_outcome(db_path: Path, outcome: str) -> None:
    """Nothing failed, it stays a success; it crashed or was cut, what its items counted softens nothing."""
    status = "success" if outcome == "success" else "error"
    errors = 0 if outcome == "success" else 1
    _row(db_path, "run", started_at=1000.0, outcome=outcome, steps=[_batch("scrape", status, error_count=errors)])

    (listed,) = RunHistory(db_path).page().runs

    assert (listed.outcome, listed.steps[0].status) == (outcome, status)
