"""Integration tests for PipelineRunWriter wiring inside ``Pipeline.run()``.

Verifies the three lifecycle hook points (pipe-control sub-phase 1.3b):

- **Insert**: after ``PipelineStarted``, a row is written with
  ``outcome='running'`` and ``steps_json='[]'``.
- **Update per step**: after ``StepCompleted`` / ``StepErrored``,
  ``steps_json`` accumulates one entry per step.
- **Finalize**: after ``PipelineEnded``, ``outcome`` is set to
  ``'success'`` / ``'killed'`` / ``'error'`` and ``ended_at`` is non-null.

The writer is **injected** (plan-drift: cleaner DI than the plan's
"open DB + pass conn"). These tests build a ``PipelineRunWriter`` against
a temporary ``library.db`` and pass it as ``history_writer=``.
"""

from __future__ import annotations

import json
import sqlite3
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.api.metadata.registry import ProviderRegistry
from personalscraper.core.app_context import AppContext
from personalscraper.core.event_bus import EventBus
from personalscraper.core.sqlite._pragmas import apply_pragmas
from personalscraper.models import StepReport
from personalscraper.pipeline import Pipeline, _PipelineInterrupted
from personalscraper.pipeline_history import PipelineRunWriter
from personalscraper.pipeline_protocol import StepContext
from personalscraper.pipeline_steps import VerifyStep
from personalscraper.reports.reasons import StepReason, StepReasonCode
from personalscraper.trailers.state import TrailerStepFailed
from personalscraper.verify.verifier import VerifyResult

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

PIPELINE_RUN_DDL = """
CREATE TABLE pipeline_run (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    run_uid      TEXT    UNIQUE NOT NULL,
    trigger      TEXT    NOT NULL,
    dry_run      INTEGER NOT NULL DEFAULT 0,
    started_at   REAL    NOT NULL,
    ended_at     REAL,
    outcome      TEXT,
    steps_json   TEXT,
    error        TEXT,
    pid          INTEGER,
    kind         TEXT    NOT NULL DEFAULT 'pipeline',
    command      TEXT    NULL,
    options_json TEXT    NULL,
    output_tail  TEXT    NULL
)
"""

NINE_STEP_NAMES = (
    "ingest",
    "sort",
    "clean",
    "scrape",
    "cleanup",
    "enforce",
    "verify",
    "trailers",
    "dispatch",
)


def _create_db(db_path: Path) -> None:
    """Create a SQLite database with the ``pipeline_run`` table."""
    conn = sqlite3.connect(str(db_path), isolation_level=None)
    apply_pragmas(conn)
    conn.executescript(PIPELINE_RUN_DDL)
    conn.commit()
    conn.close()


def _fetch_row(db_path: Path, run_uid: str) -> dict | None:
    """Return the ``pipeline_run`` row as a dict, or ``None``."""
    conn = sqlite3.connect(str(db_path), isolation_level=None)
    apply_pragmas(conn)
    row = conn.execute(
        "SELECT run_uid, trigger, dry_run, started_at, ended_at, outcome, steps_json, error, pid "
        "FROM pipeline_run WHERE run_uid = ?",
        (run_uid,),
    ).fetchone()
    conn.close()
    if row is None:
        return None
    return {
        "run_uid": row[0],
        "trigger": row[1],
        "dry_run": row[2],
        "started_at": row[3],
        "ended_at": row[4],
        "outcome": row[5],
        "steps_json": row[6],
        "error": row[7],
        "pid": row[8],
    }


def _stub_app() -> AppContext:
    """Minimal :class:`AppContext` with a real :class:`EventBus`."""
    config = MagicMock()
    config.disks = []
    config.paths.staging_dir = MagicMock()
    ingest_entry = MagicMock()
    ingest_entry.id = 97
    ingest_entry.role = "ingest"
    config.staging_dirs = [ingest_entry]
    # A REAL empty dir — not a MagicMock: PauseController builds
    # ``data_dir / "pipeline.pause"`` and calls ``.exists()`` on it. A MagicMock
    # path makes ``.exists()`` truthy, so ``checkpoint()`` loops forever thinking
    # the pipeline is paused. An empty real dir has no sentinel → immediate no-op.
    config.paths.data_dir = Path(tempfile.mkdtemp())
    settings = MagicMock()
    return AppContext(
        config=config,
        settings=settings,
        event_bus=EventBus(),
        provider_registry=MagicMock(spec=ProviderRegistry),
    )


class _NoOpStep:
    """PipelineStep stub returning a clean :class:`StepReport`."""

    def __init__(self, name: str, *, raises: bool = False) -> None:
        self.name = name
        self._raises = raises

    def __call__(self, ctx: StepContext) -> StepReport | tuple[StepReport, list]:
        if self._raises:
            raise RuntimeError(f"boom in {self.name}")
        if self.name == "verify":
            return StepReport(name=self.name, success_count=1), []
        return StepReport(name=self.name, success_count=1)


def _step_registry(*, raise_on: str | None = None) -> dict[str, _NoOpStep]:
    """Build a full 9-step no-op registry; optionally one step raises."""
    return {name: _NoOpStep(name, raises=(name == raise_on)) for name in NINE_STEP_NAMES}


def _run_with_writer(
    pipeline: Pipeline,
    registry: dict[str, _NoOpStep],
    history_writer: PipelineRunWriter,
    *,
    dry_run: bool = False,
    trigger_reason: str = "test",
    continue_on_trailer_error: bool = False,
) -> None:
    """Run the pipeline with stub steps, injecting the history writer."""
    with (
        patch("personalscraper.pipeline.ensure_staging_tree"),
        patch.object(Pipeline, "_check_temp_empty_gate"),
        patch.object(Pipeline, "_recover_from_previous_run", return_value=0),
        patch("personalscraper.pipeline.apply_step_overrides", return_value=registry),
    ):
        pipeline.run(
            dry_run=dry_run,
            trigger_reason=trigger_reason,
            history_writer=history_writer,
            continue_on_trailer_error=continue_on_trailer_error,
        )


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


class TestHistoryWriterInsert:
    """After ``PipelineStarted``, a row is inserted with ``outcome='running'``."""

    def test_insert_creates_row_with_running_outcome(self) -> None:
        """A no-op run creates one ``pipeline_run`` row with ``outcome='running'``.

        At insert time, finalized to ``'success'`` at the end.
        """
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "library.db"
            _create_db(db_path)

            app = _stub_app()
            writer = PipelineRunWriter(db_path)
            pipeline = Pipeline(app)

            _run_with_writer(pipeline, _step_registry(), writer)

            # The row was inserted by the wiring — we need to find it.
            # The run_uid is stashed on the pipeline instance.
            run_uid = pipeline._run_uid
            assert run_uid is not None

            row = _fetch_row(db_path, run_uid)
            assert row is not None
            assert row["trigger"] == "test"
            assert row["dry_run"] == 0
            assert row["pid"] is not None
            assert row["outcome"] == "success"
            assert row["ended_at"] is not None

    def test_insert_stores_trigger_reason(self) -> None:
        """The ``trigger_reason`` kwarg is stored in the ``trigger`` column."""
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "library.db"
            _create_db(db_path)

            app = _stub_app()
            writer = PipelineRunWriter(db_path)
            pipeline = Pipeline(app)

            _run_with_writer(pipeline, _step_registry(), writer, trigger_reason="cron")

            row = _fetch_row(db_path, pipeline._run_uid)
            assert row is not None
            assert row["trigger"] == "cron"

    def test_dry_run_still_records_row(self) -> None:
        """A ``--dry-run`` invocation still creates a history row."""
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "library.db"
            _create_db(db_path)

            app = _stub_app()
            writer = PipelineRunWriter(db_path)
            pipeline = Pipeline(app)

            _run_with_writer(pipeline, _step_registry(), writer, dry_run=True)

            row = _fetch_row(db_path, pipeline._run_uid)
            assert row is not None
            assert row["dry_run"] == 1
            assert row["outcome"] == "success"

    def test_no_writer_is_no_op(self) -> None:
        """When ``history_writer`` is ``None`` (the default), ``_run_uid`` stays ``None``.

        And no DB interaction happens — the pipeline runs normally.
        """
        app = _stub_app()
        pipeline = Pipeline(app)

        _run_with_writer(pipeline, _step_registry(), None)  # type: ignore[arg-type]

        # Pipeline completed without error; _run_uid is always set once
        # run() starts (set unconditionally before the writer check).
        assert pipeline._run_uid is not None


class TestHistoryWriterUpdateStep:
    """After each ``StepCompleted`` / ``StepErrored``, ``steps_json`` grows."""

    def test_all_nine_steps_recorded(self) -> None:
        """A clean 9-step run records 9 entries in ``steps_json``."""
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "library.db"
            _create_db(db_path)

            app = _stub_app()
            writer = PipelineRunWriter(db_path)
            pipeline = Pipeline(app)

            _run_with_writer(pipeline, _step_registry(), writer)

            row = _fetch_row(db_path, pipeline._run_uid)
            assert row is not None
            steps = json.loads(row["steps_json"])
            assert len(steps) == 9
            step_names = [s["name"] for s in steps]
            assert step_names == list(NINE_STEP_NAMES)
            for s in steps:
                if s["name"] == "dispatch":
                    # No verified items → dispatch is synthesized as "skipped".
                    assert s["status"] == "skipped"
                else:
                    assert s["status"] == "success"
                assert s["started_at"] <= s["ended_at"]

    def test_step_summary_threaded_into_steps_json(self) -> None:
        """webui-ux 2.2: the StepReport summary is persisted per step.

        The no-op steps return ``StepReport(success_count=1)``, so every
        recorded step carries ``success_count=1`` in ``steps_json``. The
        synthesized (skipped) dispatch step carries its own ``skip_count=1``.
        A crashing step records ``error_count=1``.
        """
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "library.db"
            _create_db(db_path)

            app = _stub_app()
            writer = PipelineRunWriter(db_path)
            pipeline = Pipeline(app)

            _run_with_writer(pipeline, _step_registry(raise_on="scrape"), writer)

            row = _fetch_row(db_path, pipeline._run_uid)
            assert row is not None
            steps = json.loads(row["steps_json"])
            by_name = {s["name"]: s for s in steps}

            # A clean no-op step: success_count=1 threaded through.
            assert by_name["ingest"]["success_count"] == 1
            assert by_name["ingest"]["error_count"] == 0
            assert by_name["ingest"]["unmatched_count"] == 0
            # The crashing scrape step: error_count=1 from the error path.
            assert by_name["scrape"]["error_count"] == 1
            assert by_name["scrape"]["success_count"] == 0
            # Synthesized dispatch (no verified items): skip_count=1.
            assert by_name["dispatch"]["skip_count"] == 1

    def test_error_step_recorded_as_error(self) -> None:
        """A crashing non-critical step (scrape) is recorded with status 'error'."""
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "library.db"
            _create_db(db_path)

            app = _stub_app()
            writer = PipelineRunWriter(db_path)
            pipeline = Pipeline(app)
            registry = _step_registry(raise_on="scrape")

            _run_with_writer(pipeline, registry, writer)

            row = _fetch_row(db_path, pipeline._run_uid)
            assert row is not None
            steps = json.loads(row["steps_json"])
            # scrape errored, but all 9 steps still ran (error is non-critical)
            assert len(steps) == 9
            scrape_entry = next(s for s in steps if s["name"] == "scrape")
            assert scrape_entry["status"] == "error"
            # All other steps are success, except dispatch (synthesized as "skipped").
            for s in steps:
                if s["name"] not in ("scrape", "dispatch"):
                    assert s["status"] == "success"
                elif s["name"] == "dispatch":
                    assert s["status"] == "skipped"

    def test_verify_blocked_count_is_stored_in_steps_json(self) -> None:
        """What verify blocked is stored as ``counts.blocked`` of its step entry.

        The real verify step runs (only its ``Verifier`` is faked), so the count travels
        from ``run_verify`` to the stored row.
        """
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "library.db"
            _create_db(db_path)

            app = _stub_app()
            writer = PipelineRunWriter(db_path)
            pipeline = Pipeline(app)
            blocked = [
                VerifyResult(media_path=Path(tmp) / name, media_type="movie", status="blocked")
                for name in ("first", "second")
            ]

            with (
                patch("personalscraper.verify.run.Verifier") as verifier,
                patch("personalscraper.verify.run._has_items_to_verify", return_value=True),
                patch("personalscraper.verify.run.find_by_file_type"),
                patch("personalscraper.verify.run.folder_name", return_value="movies"),
            ):
                verifier.return_value.verify_all_movies.return_value = blocked
                verifier.return_value.verify_all_tvshows.return_value = []
                verifier.get_dispatchable.return_value = []
                _run_with_writer(pipeline, {**_step_registry(), "verify": VerifyStep()}, writer)

            row = _fetch_row(db_path, pipeline._run_uid)
            assert row is not None
            verify_entry = next(s for s in json.loads(row["steps_json"]) if s["name"] == "verify")
            assert verify_entry["counts"] == {"blocked": 2}
            assert verify_entry["skip_count"] == 2

    def test_step_timestamps_are_epoch_not_monotonic(self) -> None:
        """R12 — steps_json timestamps are Unix-epoch, never ``time.monotonic()``.

        The renderer (``GET /api/pipeline/history/{run_uid}``) decodes each
        step's ``started_at``/``ended_at`` with ``datetime.fromtimestamp``, so
        a monotonic value (seconds since boot) displays as ~1970. Every entry
        — success, error AND the synthesized skipped dispatch — must carry an
        epoch timestamp (> 2020-01-01), consistent with the run-level columns.
        """
        import time as _time

        epoch_2020 = 1577836800.0  # 2020-01-01T00:00:00Z

        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "library.db"
            _create_db(db_path)

            app = _stub_app()
            writer = PipelineRunWriter(db_path)
            pipeline = Pipeline(app)
            # One erroring step so BOTH update_step call sites are exercised.
            registry = _step_registry(raise_on="scrape")

            before = _time.time()
            _run_with_writer(pipeline, registry, writer)
            after = _time.time()

            row = _fetch_row(db_path, pipeline._run_uid)
            assert row is not None
            steps = json.loads(row["steps_json"])
            assert len(steps) == 9
            for s in steps:
                assert s["started_at"] > epoch_2020, f"step {s['name']!r} started_at={s['started_at']} is not epoch"
                assert before <= s["started_at"] <= after
                assert before <= s["ended_at"] <= after
                assert s["started_at"] <= s["ended_at"]


class TestHistoryWriterFinalize:
    """After ``PipelineEnded``, ``ended_at`` is set and ``outcome`` reflects the run."""

    def test_finalize_sets_success_outcome(self) -> None:
        """A clean run is finalized with ``outcome='success'``."""
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "library.db"
            _create_db(db_path)

            app = _stub_app()
            writer = PipelineRunWriter(db_path)
            pipeline = Pipeline(app)

            _run_with_writer(pipeline, _step_registry(), writer)

            row = _fetch_row(db_path, pipeline._run_uid)
            assert row is not None
            assert row["outcome"] == "success"
            assert row["ended_at"] is not None
            assert row["error"] is None

    def test_finalize_on_interrupted_run(self) -> None:
        """A pipeline interrupted mid-run is finalized as 'killed'.

        Simulates a mid-run kill by patching ``_check_shutdown_requested``
        to raise ``_PipelineInterrupted`` at the ``before_sort`` boundary,
        which fires after ingest completes.  A pre-run ``request_shutdown``
        call is NOT sufficient — ``run()`` resets ``_shutdown_requested``
        at its start, so the flag would be clobbered.
        """
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "library.db"
            _create_db(db_path)

            app = _stub_app()
            writer = PipelineRunWriter(db_path)
            pipeline = Pipeline(app)

            def _kill_at_sort(self: object, boundary: str) -> None:
                if boundary == "before_sort":
                    raise _PipelineInterrupted("test_kill")

            with (
                patch("personalscraper.pipeline.ensure_staging_tree"),
                patch.object(Pipeline, "_check_temp_empty_gate"),
                patch.object(Pipeline, "_recover_from_previous_run", return_value=0),
                patch("personalscraper.pipeline.apply_step_overrides", return_value=_step_registry()),
                patch.object(Pipeline, "_check_shutdown_requested", _kill_at_sort),
            ):
                pipeline.run(
                    trigger_reason="test",
                    history_writer=writer,
                )

            row = _fetch_row(db_path, pipeline._run_uid)
            assert row is not None
            assert row["outcome"] == "killed"
            assert row["ended_at"] is not None

    def test_shutdown_during_the_last_step_is_killed(self, tmp_path: Path) -> None:
        """A signal landing during dispatch, the last step, finalizes ``killed``, never ``success``.

        A supervisor restart signals the worker mid-dispatch (its rsync cut, code 20): no step
        boundary follows the last step, so the row read ``success`` and the adopting supervisor
        settled the run ``success`` (row 407, run fd4dc0d5).
        """
        db_path = tmp_path / "library.db"
        _create_db(db_path)
        pipeline = Pipeline(_stub_app())
        registry = _step_registry()

        def _signalled_dispatch(ctx: StepContext) -> StepReport:
            """The signal lands mid-copy: the rsync dies, the step ends with its item in error."""
            pipeline.request_shutdown(reason="signal_SIGINT")
            return StepReport(name="dispatch", error_count=1)

        def _verified_one(ctx: StepContext) -> tuple[StepReport, list[Path]]:
            """One verified folder, so dispatch runs instead of being skipped."""
            return StepReport(name="verify", success_count=1), [tmp_path / "The Rookie (2018)"]

        registry["verify"] = _verified_one  # type: ignore[assignment]
        registry["dispatch"] = _signalled_dispatch  # type: ignore[assignment]

        _run_with_writer(pipeline, registry, PipelineRunWriter(db_path))

        row = _fetch_row(db_path, pipeline._run_uid)
        assert row is not None
        assert row["outcome"] == "killed"


class TestHistoryWriterCrashedRun:
    """A run in which a step crashed is finalized ``'error'`` and names the first crash.

    The step runner catches a step's exception, so the run's own ``except`` never
    saw it and the history recorded ``'success'`` for a run the CLI exited 1 on.
    """

    @pytest.mark.parametrize(
        ("crashing", "recorded"),
        [("ingest", ("ingest",)), ("sort", ("ingest", "sort"))],
    )
    def test_critical_step_crash_finalizes_error(
        self, tmp_path: Path, crashing: str, recorded: tuple[str, ...]
    ) -> None:
        """A crashed critical step ends the run there, ``'error'``, with its class."""
        db_path = tmp_path / "library.db"
        _create_db(db_path)
        pipeline = Pipeline(_stub_app())

        _run_with_writer(pipeline, _step_registry(raise_on=crashing), PipelineRunWriter(db_path))

        row = _fetch_row(db_path, pipeline._run_uid)
        assert row is not None
        assert row["outcome"] == "error"
        assert row["error"] == f"RuntimeError: boom in {crashing}"
        steps = json.loads(row["steps_json"])
        assert tuple(s["name"] for s in steps) == recorded
        assert steps[-1]["status"] == "error"

    def test_non_critical_step_crash_finalizes_error(self, tmp_path: Path) -> None:
        """A crashed scrape lets the nine steps run and the run is still ``'error'``."""
        db_path = tmp_path / "library.db"
        _create_db(db_path)
        pipeline = Pipeline(_stub_app())

        _run_with_writer(pipeline, _step_registry(raise_on="scrape"), PipelineRunWriter(db_path))

        row = _fetch_row(db_path, pipeline._run_uid)
        assert row is not None
        assert row["outcome"] == "error"
        assert row["error"] == "RuntimeError: boom in scrape"
        assert len(json.loads(row["steps_json"])) == 9

    def test_first_crash_is_the_one_named(self, tmp_path: Path) -> None:
        """Two crashed steps: ``error`` keeps the first one's class and message."""
        db_path = tmp_path / "library.db"
        _create_db(db_path)
        pipeline = Pipeline(_stub_app())
        registry = _step_registry(raise_on="scrape")
        registry["enforce"] = _NoOpStep("enforce", raises=True)

        _run_with_writer(pipeline, registry, PipelineRunWriter(db_path))

        row = _fetch_row(db_path, pipeline._run_uid)
        assert row is not None
        assert row["error"] == "RuntimeError: boom in scrape"

    def test_crash_does_not_leak_into_the_next_run(self, tmp_path: Path) -> None:
        """The same ``Pipeline`` instance records a clean run after a crashed one."""
        db_path = tmp_path / "library.db"
        _create_db(db_path)
        writer = PipelineRunWriter(db_path)
        pipeline = Pipeline(_stub_app())

        _run_with_writer(pipeline, _step_registry(raise_on="scrape"), writer)
        _run_with_writer(pipeline, _step_registry(), writer)

        row = _fetch_row(db_path, pipeline._run_uid)
        assert row is not None
        assert row["outcome"] == "success"
        assert row["error"] is None

    def test_credential_in_crash_message_is_not_persisted(self, tmp_path: Path) -> None:
        """A key carried by a URL in the exception message is redacted in the row."""
        db_path = tmp_path / "library.db"
        _create_db(db_path)
        pipeline = Pipeline(_stub_app())

        def _leaky(ctx: StepContext) -> StepReport:
            raise RuntimeError("GET https://example.invalid/search?api_key=not-a-real-key failed")

        registry = _step_registry()
        registry["scrape"] = _leaky  # type: ignore[assignment]

        _run_with_writer(pipeline, registry, PipelineRunWriter(db_path))

        row = _fetch_row(db_path, pipeline._run_uid)
        assert row is not None
        assert row["error"].startswith("RuntimeError: GET https://example.invalid/search?api_key=")
        assert "not-a-real-key" not in row["error"]

    def test_aborting_trailers_error_marks_its_step(self, tmp_path: Path) -> None:
        """A trailers error that aborts the run is recorded ``'error'`` on its step."""
        db_path = tmp_path / "library.db"
        _create_db(db_path)
        pipeline = Pipeline(_stub_app())
        registry = _step_registry()
        registry["trailers"] = lambda ctx: StepReport(name="trailers", status="error", error_count=1)  # type: ignore[assignment]

        with pytest.raises(TrailerStepFailed):
            _run_with_writer(pipeline, registry, PipelineRunWriter(db_path))

        row = _fetch_row(db_path, pipeline._run_uid)
        assert row is not None
        assert row["outcome"] == "error"
        assert row["error"].startswith("TrailerStepFailed: ")
        steps = json.loads(row["steps_json"])
        assert steps[-1]["name"] == "trailers"
        assert steps[-1]["status"] == "error"

    def test_a_carried_on_trailers_error_marks_its_step(self, tmp_path: Path) -> None:
        """Opting out of the abort lets dispatch run; the trailers step is still ``'error'``."""
        db_path = tmp_path / "library.db"
        _create_db(db_path)
        pipeline = Pipeline(_stub_app())
        registry = _step_registry()
        registry["trailers"] = lambda ctx: StepReport(name="trailers", status="error", error_count=1)  # type: ignore[assignment]

        _run_with_writer(pipeline, registry, PipelineRunWriter(db_path), continue_on_trailer_error=True)

        row = _fetch_row(db_path, pipeline._run_uid)
        assert row is not None
        steps = {s["name"]: s["status"] for s in json.loads(row["steps_json"])}
        assert len(steps) == 9
        assert steps["trailers"] == "error"
        assert steps["dispatch"] != "error"

    @pytest.mark.parametrize(
        ("reason", "error_class"),
        [
            (StepReason(StepReasonCode.CRASHED, {"errorClass": "RuntimeError"}), "RuntimeError"),
            (StepReason(StepReasonCode.TRAILERS_STATE_LOCKED), "TrailerStepFailed"),
        ],
    )
    def test_a_carried_on_trailers_error_finalizes_error(
        self, tmp_path: Path, reason: StepReason, error_class: str
    ) -> None:
        """Dispatch still runs, and the run is ``'error'``, its failing step the trailers."""
        db_path = tmp_path / "library.db"
        _create_db(db_path)
        pipeline = Pipeline(_stub_app())
        registry = _step_registry()
        failed = StepReport(name="trailers", status="error", error_count=1, reasons=[reason])
        registry["trailers"] = lambda ctx: failed  # type: ignore[assignment]

        _run_with_writer(pipeline, registry, PipelineRunWriter(db_path), continue_on_trailer_error=True)

        row = _fetch_row(db_path, pipeline._run_uid)
        assert row is not None
        assert row["outcome"] == "error"
        assert row["error"] == f"{error_class}: trailers step failed"
        steps = json.loads(row["steps_json"])
        assert steps[-1]["name"] == "dispatch"
        assert next(s["name"] for s in steps if s["status"] == "error") == "trailers"

    def test_trailers_items_in_error_stay_success(self, tmp_path: Path) -> None:
        """A trailers step that ran to its end with items in error changes nothing."""
        db_path = tmp_path / "library.db"
        _create_db(db_path)
        pipeline = Pipeline(_stub_app())
        registry = _step_registry()
        partial = StepReport(name="trailers", status="partial", error_count=2)
        registry["trailers"] = lambda ctx: partial  # type: ignore[assignment]

        _run_with_writer(pipeline, registry, PipelineRunWriter(db_path), continue_on_trailer_error=True)

        row = _fetch_row(db_path, pipeline._run_uid)
        assert row is not None
        assert row["outcome"] == "success"
        assert row["error"] is None
        trailers = next(s for s in json.loads(row["steps_json"]) if s["name"] == "trailers")
        assert trailers["status"] == "success"
        assert trailers["error_count"] == 2

    @pytest.mark.parametrize("escaping", [KeyboardInterrupt, SystemExit])
    def test_an_interrupted_run_is_killed(self, tmp_path: Path, escaping: type[BaseException]) -> None:
        """A ``BaseException`` escaping the run (Ctrl-C in a dry run) is not a success."""
        db_path = tmp_path / "library.db"
        _create_db(db_path)
        pipeline = Pipeline(_stub_app())
        registry = _step_registry()

        def _interrupted(ctx: StepContext) -> StepReport:
            raise escaping

        registry["scrape"] = _interrupted  # type: ignore[assignment]

        with pytest.raises(escaping):
            _run_with_writer(pipeline, registry, PipelineRunWriter(db_path), dry_run=True)

        row = _fetch_row(db_path, pipeline._run_uid)
        assert row is not None
        assert row["outcome"] == "killed"

    def test_items_in_error_without_a_crash_stay_success(self, tmp_path: Path) -> None:
        """A step that ran to its end with items in error changes nothing."""
        db_path = tmp_path / "library.db"
        _create_db(db_path)
        pipeline = Pipeline(_stub_app())
        registry = _step_registry()
        registry["scrape"] = lambda ctx: StepReport(name="scrape", error_count=2)  # type: ignore[assignment]

        _run_with_writer(pipeline, registry, PipelineRunWriter(db_path))

        row = _fetch_row(db_path, pipeline._run_uid)
        assert row is not None
        assert row["outcome"] == "success"
        assert row["error"] is None
        scrape = next(s for s in json.loads(row["steps_json"]) if s["name"] == "scrape")
        assert scrape["status"] == "success"
        assert scrape["error_count"] == 2


class TestHistoryWriterEdgeCases:
    """Writer edge-cases: missing DB, writer construction failure."""

    def test_none_writer_does_not_crash_pipeline(self) -> None:
        """``history_writer=None`` (explicit) is a normal no-history run."""
        app = _stub_app()
        pipeline = Pipeline(app)

        _run_with_writer(pipeline, _step_registry(), None)  # type: ignore[arg-type]

        # Run completed without error; _run_uid is always set once run() starts.
        assert pipeline._run_uid is not None

    def test_writer_failure_does_not_abort_pipeline(self) -> None:
        """If the writer's DB is missing, the run still completes (fail-soft)."""
        app = _stub_app()
        writer = PipelineRunWriter(
            db_path=Path("/nonexistent/path/library.db"),
        )
        pipeline = Pipeline(app)

        # The writer methods themselves are fail-soft; the pipeline must not
        # crash even when insert/update/finalize fail internally.
        _run_with_writer(pipeline, _step_registry(), writer)

        # Run completed without error (the writer logged warnings internally).
        assert pipeline._run_uid is not None


class TestHistoryWriterOutputTail:
    """finalize() must persist the captured log tail (universal run journal).

    Regression contract (2026-07-08 "silent run"): pipeline runs — web, cli,
    and safety_net all route through ``Pipeline.run`` — finalized without
    ``output_tail``, so the UI run journal had no durable log to show.
    """

    def test_finalize_persists_output_tail_from_provider(self) -> None:
        """The tail returned by ``output_tail_provider`` lands in the row."""
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "library.db"
            _create_db(db_path)

            app = _stub_app()
            writer = PipelineRunWriter(db_path)
            pipeline = Pipeline(app)

            with (
                patch("personalscraper.pipeline.ensure_staging_tree"),
                patch.object(Pipeline, "_check_temp_empty_gate"),
                patch.object(Pipeline, "_recover_from_previous_run", return_value=0),
                patch("personalscraper.pipeline.apply_step_overrides", return_value=_step_registry()),
            ):
                pipeline.run(
                    trigger_reason="test",
                    history_writer=writer,
                    output_tail_provider=lambda: "captured tail line",
                )

            conn = sqlite3.connect(str(db_path), isolation_level=None)
            apply_pragmas(conn)
            tail = conn.execute(
                "SELECT output_tail FROM pipeline_run WHERE run_uid = ?",
                (pipeline._run_uid,),
            ).fetchone()[0]
            conn.close()
            assert tail == "captured tail line"


class _ReportStep:
    """PipelineStep stub returning the report it was given."""

    def __init__(self, report: StepReport) -> None:
        self.name = report.name
        self._report = report

    def __call__(self, ctx: StepContext) -> StepReport:
        return self._report


class TestHistoryWriterReasonCodes:
    """Each step's entry stores ``reason_codes`` beside the ``reasons`` text."""

    @staticmethod
    def _entries(tmp: str, registry: dict) -> dict[str, dict]:
        """Run *registry* into a fresh history and return its step entries by name."""
        db_path = Path(tmp) / "library.db"
        _create_db(db_path)
        pipeline = Pipeline(_stub_app())

        _run_with_writer(pipeline, registry, PipelineRunWriter(db_path))

        row = _fetch_row(db_path, pipeline._run_uid)
        assert row is not None
        return {s["name"]: s for s in json.loads(row["steps_json"])}

    def _ingest_entry(self, tmp: str, report: StepReport) -> dict:
        """Return the stored entry of an ingest step that reported *report*."""
        return self._entries(tmp, {**_step_registry(), "ingest": _ReportStep(report)})["ingest"]

    def test_both_keys_are_stored_and_the_text_is_unchanged(self) -> None:
        """The codes are an addition: ``reasons`` stays the warnings then the details."""
        report = StepReport(
            name="ingest",
            warnings=["A: insufficient disk space"],
            details=["B → copied"],
            reasons=[
                StepReason(StepReasonCode.INGEST_INSUFFICIENT_SPACE, {"name": "A"}),
                StepReason(StepReasonCode.INGEST_COPIED, {"name": "B"}),
            ],
        )
        with tempfile.TemporaryDirectory() as tmp:
            entry = self._ingest_entry(tmp, report)

        assert entry["reasons"] == ["A: insufficient disk space", "B → copied"]
        assert entry["reason_codes"] == [
            {"code": "step.ingest.insufficient_space", "params": {"name": "A"}},
            {"code": "step.ingest.copied", "params": {"name": "B"}},
        ]

    def test_a_step_with_no_reason_stores_none(self) -> None:
        """No code, no key."""
        with tempfile.TemporaryDirectory() as tmp:
            entry = self._ingest_entry(tmp, StepReport(name="ingest", details=["B → copied"]))

        assert "reason_codes" not in entry

    def test_twenty_reasons_are_stored_whole(self) -> None:
        """The cap itself fits: nothing is cut."""
        reasons = [StepReason(StepReasonCode.INGEST_COPIED, {"name": str(i)}) for i in range(20)]
        with tempfile.TemporaryDirectory() as tmp:
            entry = self._ingest_entry(tmp, StepReport(name="ingest", reasons=reasons))

        assert [r["params"]["name"] for r in entry["reason_codes"]] == [str(i) for i in range(20)]

    def test_the_cut_is_said(self) -> None:
        """25 reasons store 19 and ``step.more`` counting the six left out."""
        reasons = [StepReason(StepReasonCode.INGEST_COPIED, {"name": str(i)}) for i in range(25)]
        with tempfile.TemporaryDirectory() as tmp:
            entry = self._ingest_entry(tmp, StepReport(name="ingest", reasons=reasons))

        stored = entry["reason_codes"]
        assert [r["params"]["name"] for r in stored[:-1]] == [str(i) for i in range(19)]
        assert stored[-1] == {"code": "step.more", "params": {"count": 6}}

    def test_a_problem_survives_the_cap(self) -> None:
        """30 valid then one blocked: the blocked one is kept, first, as the text keeps its warnings."""
        reasons = [StepReason(StepReasonCode.VERIFY_VALID, {"name": str(i)}) for i in range(30)]
        reasons.append(StepReason(StepReasonCode.VERIFY_BLOCKED, {"name": "held"}))
        with tempfile.TemporaryDirectory() as tmp:
            entry = self._ingest_entry(tmp, StepReport(name="ingest", reasons=reasons))

        stored = entry["reason_codes"]
        assert stored[0] == {"code": "step.verify.blocked", "params": {"name": "held"}}
        assert [r["params"]["name"] for r in stored[1:-1]] == [str(i) for i in range(18)]
        assert stored[-1] == {"code": "step.more", "params": {"count": 12}}

    def test_a_crash_stores_its_class_and_not_its_message(self) -> None:
        """A crashed step stores ``step.crashed {errorClass}``."""
        with tempfile.TemporaryDirectory() as tmp:
            entry = self._entries(tmp, _step_registry(raise_on="scrape"))["scrape"]

        assert entry["reason_codes"] == [{"code": "step.crashed", "params": {"errorClass": "RuntimeError"}}]

    def test_a_skipped_step_stores_its_reason(self) -> None:
        """The dispatch with nothing verified says it was not run."""
        with tempfile.TemporaryDirectory() as tmp:
            entry = self._entries(tmp, _step_registry())["dispatch"]

        assert entry["reason_codes"] == [{"code": "step.skipped", "params": {}}]
