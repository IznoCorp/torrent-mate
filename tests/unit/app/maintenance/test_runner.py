"""Unit tests for :func:`personalscraper.app.maintenance.runner.main`.

Sub-phase 3.3 — covers the runner lifecycle: env reading, pipeline_run row
insert/finalize, CLI argv building, output streaming (ring buffer + Redis),
and fail-soft behaviour.

Mocking: ``subprocess.Popen`` (fake stdout + rc), ``redis.Redis.from_url``
(mock client), ``load_config`` (temp DB path). Uses a real on-disk SQLite DB
with the pipeline_run schema (migrations 011 + 012) so row assertions are
against a genuine sqlite3 connection.
"""

from __future__ import annotations

import json
import os
import sqlite3
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from personalscraper.core.sqlite._pragmas import apply_pragmas

# ---------------------------------------------------------------------------
# Helpers — DB setup (migrations 011 + 012)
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
    output_tail  TEXT    NULL,
    error_code   TEXT    NULL,
    error_params TEXT    NULL
);

CREATE INDEX idx_pipeline_run_started ON pipeline_run(started_at);
CREATE INDEX idx_pipeline_run_kind ON pipeline_run(kind);
"""


def _create_db(db_path: Path) -> None:
    """Create an on-disk SQLite DB with the ``pipeline_run`` table."""
    conn = sqlite3.connect(str(db_path), isolation_level=None)
    apply_pragmas(conn)
    conn.executescript(PIPELINE_RUN_DDL)
    conn.commit()
    conn.close()


def _select_row(db_path: Path, run_uid: str) -> dict | None:
    """Return the ``pipeline_run`` row as a dict, or ``None``."""
    conn = sqlite3.connect(str(db_path), isolation_level=None)
    apply_pragmas(conn)
    conn.row_factory = sqlite3.Row
    row = conn.execute("SELECT * FROM pipeline_run WHERE run_uid = ?", (run_uid,)).fetchone()
    conn.close()
    if row is None:
        return None
    return dict(row)


def _make_mock_config(tmp_path: Path) -> MagicMock:
    """Build a mock ``Config`` with a real DB path and dummy web config.

    ``paths.data_dir`` must be a real directory (not a ``MagicMock``): the
    runner resolves ``data_dir / "pipeline.lock"`` for the R11 lock-ownership
    logic, and ``acquire_lock`` performs real filesystem operations on it.
    """
    db_path = tmp_path / "library.db"
    _create_db(db_path)
    config = MagicMock()
    config.indexer.db_path = db_path
    config.paths.data_dir = tmp_path
    config.web.enabled = True
    config.web.redis_url = "redis://127.0.0.1:6379/0"
    config.web.stream_key = "test:events"
    config.web.stream_maxlen = 10000
    return config


def _set_runner_env(run_uid: str, command: str, options_json: str, dry_run: bool) -> None:
    """Set the four mandatory env vars for the runner."""
    os.environ["PERSONALSCRAPER_RUN_UID"] = run_uid
    os.environ["PERSONALSCRAPER_MAINT_COMMAND"] = command
    os.environ["PERSONALSCRAPER_MAINT_OPTIONS_JSON"] = options_json
    os.environ["PERSONALSCRAPER_MAINT_DRY_RUN"] = "1" if dry_run else "0"


def _clear_runner_env() -> None:
    """Remove the runner env vars."""
    for var in (
        "PERSONALSCRAPER_RUN_UID",
        "PERSONALSCRAPER_MAINT_COMMAND",
        "PERSONALSCRAPER_MAINT_OPTIONS_JSON",
        "PERSONALSCRAPER_MAINT_DRY_RUN",
    ):
        os.environ.pop(var, None)


def _fake_popen(stdout_lines: list[str], returncode: int = 0) -> MagicMock:
    """Return a mock ``Popen`` instance with configurable stdout and rc."""
    mock_proc = MagicMock()
    mock_proc.stdout = stdout_lines
    mock_proc.wait.return_value = returncode
    return mock_proc


# ---------------------------------------------------------------------------
# Tests — env validation
# ---------------------------------------------------------------------------


class TestEnvValidation:
    """Runner exits 2 when mandatory env vars are missing."""

    def test_missing_all_env_exits_2(self, tmp_path: Path) -> None:
        """When no env vars are set, the runner exits with code 2."""
        _clear_runner_env()
        with pytest.raises(SystemExit) as exc_info:
            from personalscraper.app.maintenance.runner import _read_mandatory_env

            _read_mandatory_env()
        assert exc_info.value.code == 2

    def test_partial_env_exits_2(self, tmp_path: Path) -> None:
        """When only some env vars are set, the runner exits with code 2."""
        _clear_runner_env()
        os.environ["PERSONALSCRAPER_RUN_UID"] = "test-uid"
        with pytest.raises(SystemExit) as exc_info:
            from personalscraper.app.maintenance.runner import _read_mandatory_env

            _read_mandatory_env()
        assert exc_info.value.code == 2
        _clear_runner_env()


# ---------------------------------------------------------------------------
# Tests — action resolution
# ---------------------------------------------------------------------------


class TestActionResolution:
    """Runner exits 2 when the command is not in the registry."""

    def test_unknown_action_exits_2(self) -> None:
        """An action not in REGISTRY causes exit code 2."""
        from personalscraper.app.maintenance.runner import _resolve_action

        with pytest.raises(SystemExit) as exc_info:
            _resolve_action("library-nonexistent")
        assert exc_info.value.code == 2

    def test_known_action_returns_entry(self) -> None:
        """A known action returns the matching MaintenanceAction."""
        from personalscraper.app.maintenance.runner import _resolve_action

        action = _resolve_action("library-clean")
        assert action.id == "library-clean"
        assert action.risk == "destructive"


# ---------------------------------------------------------------------------
# Tests — CLI argv building
# ---------------------------------------------------------------------------


class TestBuildArgv:
    """CLI argument vector covers positional, flags, bool, and dry-run styles."""

    def test_base_argv_starts_with_executable_and_module(self) -> None:
        """The argv always starts with [sys.executable, -m, personalscraper, <id>]."""
        from personalscraper.app.maintenance.runner import _build_argv, _resolve_action

        action = _resolve_action("library-gc")
        argv = _build_argv(action, "{}", dry_run=False)
        assert argv[0] == sys.executable
        assert argv[1] == "-m"
        assert argv[2] == "personalscraper"
        assert argv[3] == "library-gc"

    def test_positional_required_option(self) -> None:
        """Required options become positional arguments (no --flag prefix)."""
        from personalscraper.app.maintenance.runner import _build_argv, _resolve_action

        action = _resolve_action("library-search")  # query is required
        argv = _build_argv(action, json.dumps({"query": "hello world"}), dry_run=False)
        assert "hello world" in argv
        assert "--query" not in argv

    def test_optional_str_flag(self) -> None:
        """Optional str options become --name value."""
        from personalscraper.app.maintenance.runner import _build_argv, _resolve_action

        action = _resolve_action("library-clean")  # disk is optional str
        argv = _build_argv(action, json.dumps({"disk": "Disk1"}), dry_run=False)
        idx = argv.index("--disk")
        assert argv[idx + 1] == "Disk1"

    def test_optional_bool_true_appends_flag(self) -> None:
        """Bool True → --flag; bool False → omitted."""
        from personalscraper.app.maintenance.runner import _build_argv, _resolve_action

        action = _resolve_action("library-backfill-ids")  # ids-only is optional bool
        argv = _build_argv(action, json.dumps({"ids-only": True}), dry_run=False)
        assert "--ids-only" in argv

    def test_optional_bool_false_omitted(self) -> None:
        """Bool False → not present in argv."""
        from personalscraper.app.maintenance.runner import _build_argv, _resolve_action

        action = _resolve_action("library-backfill-ids")
        argv = _build_argv(action, json.dumps({"ids-only": False}), dry_run=False)
        assert "--ids-only" not in argv

    def test_dry_run_flag_style_adds_flag(self) -> None:
        """Flag-style commands add --dry-run when DRY_RUN=1."""
        from personalscraper.app.maintenance.runner import _build_argv, _resolve_action

        action = _resolve_action("library-index")  # flag style
        argv = _build_argv(action, "{}", dry_run=True)
        assert "--dry-run" in argv

    def test_dry_run_flag_style_omits_when_false(self) -> None:
        """Flag-style commands omit --dry-run when DRY_RUN=0 (already default)."""
        from personalscraper.app.maintenance.runner import _build_argv, _resolve_action

        action = _resolve_action("library-index")
        argv = _build_argv(action, "{}", dry_run=False)
        assert "--dry-run" not in argv

    def test_dry_run_apply_style_omits_when_dry(self) -> None:
        """Apply-style commands add nothing when DRY_RUN=1 (default is dry-run)."""
        from personalscraper.app.maintenance.runner import _build_argv, _resolve_action

        action = _resolve_action("library-clean")  # apply style
        argv = _build_argv(action, "{}", dry_run=True)
        assert "--apply" not in argv

    def test_dry_run_apply_style_adds_apply_when_not_dry(self) -> None:
        """Apply-style commands add --apply when DRY_RUN=0."""
        from personalscraper.app.maintenance.runner import _build_argv, _resolve_action

        action = _resolve_action("library-clean")
        argv = _build_argv(action, "{}", dry_run=False)
        assert "--apply" in argv

    def test_merge_duplicate_items_previews_unless_applied(self) -> None:
        """``library-merge-duplicate-items`` is apply-style, like its siblings: no flag previews."""
        from personalscraper.app.maintenance.runner import _build_argv, _resolve_action

        action = _resolve_action("library-merge-duplicate-items")
        assert "--apply" not in _build_argv(action, "{}", dry_run=True)
        assert "--dry-run" not in _build_argv(action, "{}", dry_run=True)
        assert "--apply" in _build_argv(action, "{}", dry_run=False)

    def test_unsupported_dry_run_omits_all_flags(self) -> None:
        """When dry_run='unsupported', no dry-run/apply flag is added."""
        from personalscraper.app.maintenance.runner import _build_argv, _resolve_action

        action = _resolve_action("library-status")  # dry_run='unsupported'
        argv_true = _build_argv(action, "{}", dry_run=True)
        argv_false = _build_argv(action, "{}", dry_run=False)
        assert "--dry-run" not in argv_true
        assert "--apply" not in argv_true
        assert "--dry-run" not in argv_false
        assert "--apply" not in argv_false

    # ── Finding B — library-validate apply requires --fix ──────────────────

    def test_library_validate_apply_emits_fix_and_apply(self) -> None:
        """library-validate apply run emits BOTH --fix and --apply (Finding B).

        The CLI enforces ``--apply requires --fix``; without --fix the apply
        run exits 1, so a dashboard apply of library-validate always failed.
        """
        from personalscraper.app.maintenance.runner import _build_argv, _resolve_action

        action = _resolve_action("library-validate")
        apply_argv = _build_argv(action, "{}", dry_run=False)
        assert "--fix" in apply_argv
        assert "--apply" in apply_argv

    def test_library_validate_dry_run_emits_neither_flag(self) -> None:
        """library-validate dry-run (the bare validation report) emits neither flag."""
        from personalscraper.app.maintenance.runner import _build_argv, _resolve_action

        action = _resolve_action("library-validate")
        dry_argv = _build_argv(action, "{}", dry_run=True)
        assert "--fix" not in dry_argv
        assert "--apply" not in dry_argv

    def test_other_apply_command_does_not_get_fix(self) -> None:
        """A non-validate apply-style command (library-clean) gets --apply but NOT --fix."""
        from personalscraper.app.maintenance.runner import _build_argv, _resolve_action

        action = _resolve_action("library-clean")
        apply_argv = _build_argv(action, "{}", dry_run=False)
        assert "--apply" in apply_argv
        assert "--fix" not in apply_argv

    # ── Finding H — positional flag-injection hardening ────────────────────

    def test_required_positional_placed_after_double_dash(self) -> None:
        """A required value beginning with '-' is passed after ``--`` (Finding H).

        The ``--`` sentinel prevents click from reparsing a positional value
        like ``--config=/x`` as an option.
        """
        from personalscraper.app.maintenance.runner import _build_argv, _resolve_action

        action = _resolve_action("library-search")  # query is a required positional
        argv = _build_argv(action, json.dumps({"query": "--config=/x"}), dry_run=False)
        assert "--" in argv
        assert "--config=/x" in argv
        assert argv.index("--") < argv.index("--config=/x")

    def test_no_double_dash_when_no_positionals(self) -> None:
        """Commands without required positionals get no bare ``--`` sentinel."""
        from personalscraper.app.maintenance.runner import _build_argv, _resolve_action

        action = _resolve_action("library-clean")  # no required positionals
        argv = _build_argv(action, "{}", dry_run=True)
        assert "--" not in argv


# ---------------------------------------------------------------------------
# Tests — ring buffer
# ---------------------------------------------------------------------------


class TestRingBuffer:
    """Append-only ring buffer with byte-cap eviction."""

    def test_append_then_to_str(self) -> None:
        """Appended lines are concatenated in FIFO order."""
        from personalscraper.app.maintenance.runner import _RingBuffer

        rb = _RingBuffer(max_bytes=1024)
        rb.append("line1\n")
        rb.append("line2\n")
        assert rb.to_str() == "line1\nline2\n"

    def test_eviction_when_over_cap(self) -> None:
        """Oldest lines are evicted when total size exceeds max_bytes."""
        from personalscraper.app.maintenance.runner import _RingBuffer

        rb = _RingBuffer(max_bytes=20)
        rb.append("a" * 10 + "\n")  # 11 bytes
        rb.append("b" * 10 + "\n")  # 11 bytes, total 22 → first line evicted
        rb.append("c" * 5 + "\n")  # 6 bytes
        result = rb.to_str()
        # First 11-byte line should be gone.
        assert "a" * 10 not in result
        assert "b" * 10 in result


# ---------------------------------------------------------------------------
# Tests — full runner lifecycle (integration-style with mocks)
# ---------------------------------------------------------------------------


class TestRunnerLifecycle:
    """End-to-end runner tests with mocked subprocess and Redis."""

    RUN_UID = "abc123def456"
    COMMAND = "library-gc"
    OPTIONS_JSON = json.dumps({"older-than-days": 60}, sort_keys=True, separators=(",", ":"))

    @pytest.fixture(autouse=True)
    def _env_setup_teardown(self) -> None:
        """Set mandatory env vars before each test and clean up after."""
        _set_runner_env(self.RUN_UID, self.COMMAND, self.OPTIONS_JSON, dry_run=False)
        yield
        _clear_runner_env()

    # ------------------------------------------------------------------
    # Row lifecycle
    # ------------------------------------------------------------------

    def test_insert_creates_row_with_kind_command_options_json(self, tmp_path: Path) -> None:
        """After insert() the row has kind='maintenance', command, options_json."""
        mock_config = _make_mock_config(tmp_path)
        db_path = mock_config.indexer.db_path
        mock_proc = _fake_popen(["output line\n"], returncode=0)

        with (
            patch("personalscraper.app.maintenance.runner.load_config", return_value=mock_config),
            patch("personalscraper.app.maintenance.runner.subprocess.Popen", return_value=mock_proc),
            patch("personalscraper.app.maintenance.runner._get_redis", return_value=None),
            pytest.raises(SystemExit) as exc_info,
        ):
            from personalscraper.app.maintenance.runner import main

            main()

        assert exc_info.value.code == 0
        row = _select_row(db_path, self.RUN_UID)
        assert row is not None
        assert row["kind"] == "maintenance"
        assert row["command"] == self.COMMAND
        assert row["options_json"] == self.OPTIONS_JSON
        assert row["trigger"] == "web"
        assert row["pid"] is not None

    def test_final_outcome_success_on_rc_0(self, tmp_path: Path) -> None:
        """Exit code 0 → outcome='success'."""
        mock_config = _make_mock_config(tmp_path)
        db_path = mock_config.indexer.db_path
        mock_proc = _fake_popen(["ok\n"], returncode=0)

        with (
            patch("personalscraper.app.maintenance.runner.load_config", return_value=mock_config),
            patch("personalscraper.app.maintenance.runner.subprocess.Popen", return_value=mock_proc),
            patch("personalscraper.app.maintenance.runner._get_redis", return_value=None),
            pytest.raises(SystemExit) as exc_info,
        ):
            from personalscraper.app.maintenance.runner import main

            main()

        assert exc_info.value.code == 0
        row = _select_row(db_path, self.RUN_UID)
        assert row["outcome"] == "success"
        assert row["ended_at"] is not None
        assert row["error"] is None

    def test_final_outcome_error_on_rc_1_with_error_tail(self, tmp_path: Path) -> None:
        """Exit code 1 → outcome='error' with error tail."""
        mock_config = _make_mock_config(tmp_path)
        db_path = mock_config.indexer.db_path
        stderr_output = ["Traceback (most recent call last):\n", "ValueError: bad input\n"]
        mock_proc = _fake_popen(stderr_output, returncode=1)

        with (
            patch("personalscraper.app.maintenance.runner.load_config", return_value=mock_config),
            patch("personalscraper.app.maintenance.runner.subprocess.Popen", return_value=mock_proc),
            patch("personalscraper.app.maintenance.runner._get_redis", return_value=None),
            pytest.raises(SystemExit) as exc_info,
        ):
            from personalscraper.app.maintenance.runner import main

            main()

        assert exc_info.value.code == 1
        row = _select_row(db_path, self.RUN_UID)
        assert row["outcome"] == "error"
        assert row["ended_at"] is not None
        assert row["error"] is not None
        assert "ValueError" in row["error"]

    # ------------------------------------------------------------------
    # output_tail
    # ------------------------------------------------------------------

    def test_output_tail_stored_on_success(self, tmp_path: Path) -> None:
        """The full output is stored as output_tail on success."""
        mock_config = _make_mock_config(tmp_path)
        db_path = mock_config.indexer.db_path
        lines = [f"line {i:04d}\n" for i in range(10)]
        mock_proc = _fake_popen(lines, returncode=0)

        with (
            patch("personalscraper.app.maintenance.runner.load_config", return_value=mock_config),
            patch("personalscraper.app.maintenance.runner.subprocess.Popen", return_value=mock_proc),
            patch("personalscraper.app.maintenance.runner._get_redis", return_value=None),
            pytest.raises(SystemExit) as exc_info,
        ):
            from personalscraper.app.maintenance.runner import main

            main()

        assert exc_info.value.code == 0
        row = _select_row(db_path, self.RUN_UID)
        assert row["output_tail"] is not None
        assert "line 0000" in row["output_tail"]
        assert "line 0009" in row["output_tail"]

    def test_output_tail_truncated_to_64_kib(self, tmp_path: Path) -> None:
        """When output exceeds 64 KiB, only the tail is retained."""
        mock_config = _make_mock_config(tmp_path)
        db_path = mock_config.indexer.db_path

        # Generate ~100 KiB of output (1000 lines × ~100 bytes each).
        lines = [f"LINE[{i:06d}] " + "X" * 90 + "\n" for i in range(1000)]
        mock_proc = _fake_popen(lines, returncode=0)

        with (
            patch("personalscraper.app.maintenance.runner.load_config", return_value=mock_config),
            patch("personalscraper.app.maintenance.runner.subprocess.Popen", return_value=mock_proc),
            patch("personalscraper.app.maintenance.runner._get_redis", return_value=None),
            pytest.raises(SystemExit) as exc_info,
        ):
            from personalscraper.app.maintenance.runner import main

            main()

        assert exc_info.value.code == 0
        row = _select_row(db_path, self.RUN_UID)
        output_tail = row["output_tail"]
        assert output_tail is not None
        assert len(output_tail) <= 64 * 1024
        # Early lines should be gone.
        assert "LINE[000000]" not in output_tail
        # Late lines should be present.
        assert "LINE[000999]" in output_tail

    # ------------------------------------------------------------------
    # Redis
    # ------------------------------------------------------------------

    def test_redis_publish_called_per_line(self, tmp_path: Path) -> None:
        """Each output line triggers an XADD call to Redis."""
        mock_config = _make_mock_config(tmp_path)
        lines = ["a\n", "b\n", "c\n"]
        mock_proc = _fake_popen(lines, returncode=0)
        mock_redis = MagicMock()

        with (
            patch("personalscraper.app.maintenance.runner.load_config", return_value=mock_config),
            patch("personalscraper.app.maintenance.runner.subprocess.Popen", return_value=mock_proc),
            patch("personalscraper.app.maintenance.runner._get_redis", return_value=mock_redis),
            pytest.raises(SystemExit) as exc_info,
        ):
            from personalscraper.app.maintenance.runner import main

            main()

        assert exc_info.value.code == 0
        assert mock_redis.xadd.call_count == 3

        # Verify the envelope shape for the first call.
        first_call_args = mock_redis.xadd.call_args_list[0]
        # call_args = ((stream_key, fields_dict), {maxlen: ..., approximate: ...})
        pos_args, kwargs = first_call_args
        fields = pos_args[1]  # second positional arg is the fields dict
        envelope = json.loads(fields["envelope"])
        assert envelope["_type"] == "maintenance.run_log"
        assert envelope["data"]["run_uid"] == self.RUN_UID
        assert envelope["data"]["line"] == "a\n"
        assert envelope["data"]["seq"] == 0
        assert fields["type"] == "maintenance.run_log"
        assert kwargs["maxlen"] == 10000

    def test_redis_failure_does_not_crash_runner(self, tmp_path: Path) -> None:
        """When Redis raises, the runner still completes and finalizes the row."""
        mock_config = _make_mock_config(tmp_path)
        db_path = mock_config.indexer.db_path
        mock_proc = _fake_popen(["output\n"], returncode=0)
        mock_redis = MagicMock()
        mock_redis.xadd.side_effect = ConnectionError("redis down")

        with (
            patch("personalscraper.app.maintenance.runner.load_config", return_value=mock_config),
            patch("personalscraper.app.maintenance.runner.subprocess.Popen", return_value=mock_proc),
            patch("personalscraper.app.maintenance.runner._get_redis", return_value=mock_redis),
            pytest.raises(SystemExit) as exc_info,
        ):
            from personalscraper.app.maintenance.runner import main

            main()

        assert exc_info.value.code == 0
        row = _select_row(db_path, self.RUN_UID)
        assert row["outcome"] == "success"
        assert row["output_tail"] == "output\n"

    def test_redis_disabled_config_skips_publish(self, tmp_path: Path) -> None:
        """When web.enabled is False, no Redis connection is created."""
        mock_config = _make_mock_config(tmp_path)
        mock_config.web.enabled = False
        mock_proc = _fake_popen(["output\n"], returncode=0)

        with (
            patch("personalscraper.app.maintenance.runner.load_config", return_value=mock_config),
            patch("personalscraper.app.maintenance.runner.subprocess.Popen", return_value=mock_proc),
            pytest.raises(SystemExit) as exc_info,
        ):
            from personalscraper.app.maintenance.runner import main

            main()
        assert exc_info.value.code == 0
        # If we got here without error, the test passes — Redis was never
        # touched because _get_redis returns None when web.enabled=False.

    # ------------------------------------------------------------------
    # Config failure
    # ------------------------------------------------------------------

    def test_config_load_failure_exits_2(self, tmp_path: Path) -> None:
        """When load_config raises, the runner exits with code 2."""
        with (
            patch("personalscraper.app.maintenance.runner.load_config", side_effect=RuntimeError("no config")),
            pytest.raises(SystemExit) as exc_info,
        ):
            from personalscraper.app.maintenance.runner import main

            main()
        assert exc_info.value.code == 2

    # ------------------------------------------------------------------
    # Popen OSError
    # ------------------------------------------------------------------

    def test_popen_oserror_finalizes_error_and_exits_2(self, tmp_path: Path) -> None:
        """When Popen raises OSError, the row is finalized with error and exit 2."""
        mock_config = _make_mock_config(tmp_path)
        db_path = mock_config.indexer.db_path

        with (
            patch("personalscraper.app.maintenance.runner.load_config", return_value=mock_config),
            patch("personalscraper.app.maintenance.runner.subprocess.Popen", side_effect=OSError("spawn failed")),
            patch("personalscraper.app.maintenance.runner._get_redis", return_value=None),
            pytest.raises(SystemExit) as exc_info,
        ):
            from personalscraper.app.maintenance.runner import main

            main()

        assert exc_info.value.code == 2
        row = _select_row(db_path, self.RUN_UID)
        assert row["outcome"] == "error"
        assert "spawn failed" in row["error"]


# ---------------------------------------------------------------------------
# Tests — Finding A: the row is never left 'running' on failure / SIGTERM
# ---------------------------------------------------------------------------


class TestRunnerFinalizeGuards:
    """Finding A — insert→stream→finalize is guarded; the row never stays 'running'."""

    RUN_UID = "guard-uid-000111"
    COMMAND = "library-gc"
    OPTIONS_JSON = json.dumps({"older-than-days": 30}, sort_keys=True, separators=(",", ":"))

    @pytest.fixture(autouse=True)
    def _env_setup_teardown(self) -> None:
        """Set mandatory env vars before each test and clean up after."""
        _set_runner_env(self.RUN_UID, self.COMMAND, self.OPTIONS_JSON, dry_run=False)
        yield
        _clear_runner_env()

    def test_stream_exception_finalizes_error_not_running(self, tmp_path: Path) -> None:
        """An exception raised mid-stream finalizes the row 'error', never 'running'."""
        from personalscraper.app.maintenance import runner as runner_mod

        mock_config = _make_mock_config(tmp_path)
        db_path = mock_config.indexer.db_path
        mock_proc = _fake_popen(["l1\n", "l2\n", "l3\n"], returncode=0)

        original_append = runner_mod._RingBuffer.append
        state = {"n": 0}

        def boom(self: runner_mod._RingBuffer, line: str) -> None:
            state["n"] += 1
            if state["n"] == 2:
                raise RuntimeError("mid-stream boom")
            original_append(self, line)

        with (
            patch("personalscraper.app.maintenance.runner.load_config", return_value=mock_config),
            patch("personalscraper.app.maintenance.runner.subprocess.Popen", return_value=mock_proc),
            patch("personalscraper.app.maintenance.runner._get_redis", return_value=None),
            patch.object(runner_mod._RingBuffer, "append", boom),
            pytest.raises(SystemExit) as exc_info,
        ):
            runner_mod.main()

        assert exc_info.value.code == 1
        row = _select_row(db_path, self.RUN_UID)
        assert row is not None
        assert row["outcome"] == "error"
        assert row["outcome"] != "running"
        assert row["ended_at"] is not None

    def test_sigterm_handler_registered_and_finalizes_killed(self, tmp_path: Path) -> None:
        """The runner installs a SIGTERM handler that kills the child + finalizes 'killed'."""
        import signal as _signal

        from personalscraper.app.maintenance import runner as runner_mod

        mock_config = _make_mock_config(tmp_path)
        db_path = mock_config.indexer.db_path
        mock_proc = _fake_popen(["out\n"], returncode=0)

        captured: dict[int, object] = {}

        def fake_signal(sig: int, handler: object) -> None:
            captured[sig] = handler

        with (
            patch("personalscraper.app.maintenance.runner.load_config", return_value=mock_config),
            patch("personalscraper.app.maintenance.runner.subprocess.Popen", return_value=mock_proc),
            patch("personalscraper.app.maintenance.runner._get_redis", return_value=None),
            patch("personalscraper.app.maintenance.runner.signal.signal", fake_signal),
            pytest.raises(SystemExit) as exc_info,
        ):
            runner_mod.main()

        # main() completes normally, but the SIGTERM handler was registered.
        assert exc_info.value.code == 0
        assert _signal.SIGTERM in captured
        handler = captured[_signal.SIGTERM]
        assert callable(handler)

        # Invoke the captured handler to simulate a SIGTERM delivery.
        with (
            patch("personalscraper.app.maintenance.runner.os._exit") as mock_exit,
            patch("personalscraper.app.maintenance.runner._kill_child_group") as mock_kill,
        ):
            handler(_signal.SIGTERM, None)

        mock_kill.assert_called_once()
        mock_exit.assert_called_once_with(143)
        row = _select_row(db_path, self.RUN_UID)
        assert row is not None
        assert row["outcome"] == "killed"

    def test_main_does_not_leak_sigterm_handler_into_worker(self, tmp_path: Path) -> None:
        """Regression: an in-process ``main()`` must not leave a ``SIGTERM`` handler installed.

        ``main()`` registers a handler that calls ``os._exit``; leaked into a
        pytest-xdist worker it fires when xdist / the CI runner later sends the
        worker ``SIGTERM`` at shutdown, killing it abruptly (green locally, but
        it cancels the whole ``test`` job on Linux CI: "runner received a
        shutdown signal"). The dir-level autouse ``conftest`` fixture neutralizes
        ``signal.signal`` so the worker's disposition survives — this asserts it.
        """
        import signal as _signal

        from personalscraper.app.maintenance import runner as runner_mod

        mock_config = _make_mock_config(tmp_path)
        mock_proc = _fake_popen(["ok\n"], returncode=0)

        before = _signal.getsignal(_signal.SIGTERM)
        with (
            patch("personalscraper.app.maintenance.runner.load_config", return_value=mock_config),
            patch("personalscraper.app.maintenance.runner.subprocess.Popen", return_value=mock_proc),
            patch("personalscraper.app.maintenance.runner._get_redis", return_value=None),
            pytest.raises(SystemExit),
        ):
            runner_mod.main()

        after = _signal.getsignal(_signal.SIGTERM)
        assert after == before, (
            "main() leaked a SIGTERM handler into the worker — the conftest signal.signal neutralization is not active"
        )


class TestKillChildGroup:
    """``_kill_child_group`` — the pgid<=1 broadcast guard (CI incident 2026-07-08).

    ``killpg(pgrp<=1, sig)`` is undefined per POSIX; glibc/Linux rewrites pgrp 1
    into ``kill(-1, sig)`` — a SIGTERM broadcast to every process the user owns.
    A ``MagicMock`` pid coerces to 1 via ``__index__``, so the unguarded call
    SIGTERM'd the whole GitHub Actions runner from a test (PR #230: five
    consecutive "runner has received a shutdown signal" kills at 91-94%).
    """

    def test_mock_pid_never_reaches_killpg(self) -> None:
        """A non-int pid (MagicMock) must fall back to terminate(), not killpg."""
        from personalscraper.app.maintenance import runner as runner_mod

        proc = MagicMock()
        # Reproduce the incident precondition: MagicMock pid coerces to int 1.
        assert proc.pid.__index__() == 1

        with patch("personalscraper.app.maintenance.runner.os.killpg") as mock_killpg:
            runner_mod._kill_child_group(proc)

        mock_killpg.assert_not_called()
        proc.terminate.assert_called_once()

    def test_pgid_one_never_signalled(self) -> None:
        """A resolved pgid of 1 must never be signalled (Linux broadcast)."""
        from personalscraper.app.maintenance import runner as runner_mod

        proc = MagicMock()
        proc.pid = 4242

        with (
            patch("personalscraper.app.maintenance.runner.os.getpgid", return_value=1),
            patch("personalscraper.app.maintenance.runner.os.killpg") as mock_killpg,
        ):
            runner_mod._kill_child_group(proc)

        mock_killpg.assert_not_called()
        proc.terminate.assert_called_once()

    def test_pid_one_never_resolved(self) -> None:
        """A pid <= 1 is rejected before getpgid ever runs."""
        from personalscraper.app.maintenance import runner as runner_mod

        proc = MagicMock()
        proc.pid = 1

        with (
            patch("personalscraper.app.maintenance.runner.os.getpgid") as mock_getpgid,
            patch("personalscraper.app.maintenance.runner.os.killpg") as mock_killpg,
        ):
            runner_mod._kill_child_group(proc)

        mock_getpgid.assert_not_called()
        mock_killpg.assert_not_called()
        proc.terminate.assert_called_once()

    def test_real_child_group_still_killed(self) -> None:
        """A legitimate pid > 1 with a sane pgid still gets the group SIGTERM."""
        import signal as _signal

        from personalscraper.app.maintenance import runner as runner_mod

        proc = MagicMock()
        proc.pid = 4242

        with (
            patch("personalscraper.app.maintenance.runner.os.getpgid", return_value=4242),
            patch("personalscraper.app.maintenance.runner.os.killpg") as mock_killpg,
        ):
            runner_mod._kill_child_group(proc)

        mock_killpg.assert_called_once_with(4242, _signal.SIGTERM)
        proc.terminate.assert_not_called()

    def test_terminate_quietly_logs_warning_on_failure(self) -> None:
        """When proc.terminate() raises, a warning is logged (best-effort cleanup).

        ``_terminate_quietly`` now lives in the shared engine (re-exported here),
        so it logs via the engine's logger with the generic ``runner_*`` event.
        """
        from personalscraper.app import _runner_engine as engine_mod
        from personalscraper.app.maintenance import runner as runner_mod

        proc = MagicMock()
        proc.terminate.side_effect = OSError("no such process")

        with patch.object(engine_mod.log, "warning") as mock_warning:
            runner_mod._terminate_quietly(proc)

        mock_warning.assert_called_once()
        args, kwargs = mock_warning.call_args
        assert args[0] == "runner_terminate_failed"
        assert kwargs["error"] == "no such process"


# ---------------------------------------------------------------------------
# Tests — R11: pipeline.lock held for the child's lifetime
# ---------------------------------------------------------------------------


class TestRunnerPipelineLock:
    """R11 — live write/destructive actions hold ``pipeline.lock``; others don't.

    DESIGN (maint-dash §4): no write action runs without the lock. The runner
    acquires it for every live (non-dry-run) write/destructive action whose CLI
    does not self-acquire (``_CLI_SELF_LOCKING``), and releases it on every
    exit path (success, error, spawn failure, SIGTERM).
    """

    RUN_UID = "lock-uid-000111"
    WRITE_COMMAND = "library-gc"  # risk=write, CLI does NOT self-acquire
    SELF_LOCKING_COMMAND = "library-clean"  # destructive, CLI acquires on --apply
    RO_COMMAND = "library-status"  # risk=ro, no options
    OPTIONS_JSON = "{}"

    @pytest.fixture(autouse=True)
    def _env_teardown(self) -> None:
        """Clear the runner env vars after each test (tests set their own)."""
        yield
        _clear_runner_env()

    def _run_main(self, mock_config: MagicMock, mock_proc: MagicMock) -> SystemExit:
        """Invoke ``main()`` with config/Popen/Redis patched; return the exit."""
        from personalscraper.app.maintenance import runner as runner_mod

        with (
            patch("personalscraper.app.maintenance.runner.load_config", return_value=mock_config),
            patch(
                "personalscraper.app.maintenance.runner.subprocess.Popen",
                return_value=mock_proc,
            ),
            patch("personalscraper.app.maintenance.runner._get_redis", return_value=None),
            pytest.raises(SystemExit) as exc_info,
        ):
            runner_mod.main()
        return exc_info.value

    def test_write_live_run_acquires_and_releases_lock(self, tmp_path: Path) -> None:
        """A live write action acquires the lock before spawn and releases after."""
        _set_runner_env(self.RUN_UID, self.WRITE_COMMAND, self.OPTIONS_JSON, dry_run=False)
        mock_config = _make_mock_config(tmp_path)
        mock_proc = _fake_popen(["ok\n"], returncode=0)

        with (
            patch(
                "personalscraper.app.maintenance.runner.acquire_pipeline_lock",
                return_value=True,
            ) as mock_acquire,
            patch("personalscraper.app.maintenance.runner.release_lock") as mock_release,
        ):
            exit_exc = self._run_main(mock_config, mock_proc)

        assert exit_exc.code == 0
        # Routed through acquire_pipeline_lock (global lock + scrape-dir fail-closed
        # check) with the pipeline.lock path and the <data_dir>/locks/scrape/ dir.
        mock_acquire.assert_called_once_with(tmp_path / "pipeline.lock", tmp_path / "locks" / "scrape")
        mock_release.assert_called_once_with(tmp_path / "pipeline.lock")

    def test_lock_held_queues_visibly_then_times_out(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """A held lock QUEUES (visible step) and only a passed deadline errors.

        Red-on-old: the runner used to finalize 'error' ("Pipeline lock held")
        immediately — a busy refusal (§6). Now it waits in the visible queue
        ('queue' step, status ``waiting_pipeline_lock``); with a tiny
        ``PERSONALSCRAPER_MAINT_QUEUE_TIMEOUT`` the deadline passes and the
        row is finalized 'error' with the English line and the ``queue_timeout`` code. The lock file holds
        this test process's live pid, so the REAL ``acquire_lock`` refuses it.
        """
        _set_runner_env(self.RUN_UID, self.WRITE_COMMAND, self.OPTIONS_JSON, dry_run=False)
        monkeypatch.setenv("PERSONALSCRAPER_MAINT_QUEUE_TIMEOUT", "0.05")
        mock_config = _make_mock_config(tmp_path)
        (tmp_path / "pipeline.lock").write_text(str(os.getpid()))

        from personalscraper.app.maintenance import runner as runner_mod

        with (
            patch("personalscraper.app.maintenance.runner.load_config", return_value=mock_config),
            patch("personalscraper.app.maintenance.runner.subprocess.Popen") as mock_popen,
            patch("personalscraper.app.maintenance.runner._get_redis", return_value=None),
            patch("personalscraper.app.run_queue.time.sleep"),
            pytest.raises(SystemExit) as exc_info,
        ):
            runner_mod.main()

        assert exc_info.value.code == 1
        mock_popen.assert_not_called()
        row = _select_row(mock_config.indexer.db_path, self.RUN_UID)
        assert row is not None
        assert row["outcome"] == "error"
        assert row["error_code"] == "queue_timeout"
        assert row["error"].isascii(), f"the recorded line is English, got {row['error']!r}"
        # The wait was VISIBLE: a 'queue' step landed on the run row.
        steps = json.loads(row["steps_json"])
        queue_steps = [s for s in steps if s.get("name") == "queue"]
        assert queue_steps, f"expected a visible queue step, got {steps!r}"
        assert queue_steps[0]["status"] == "waiting_pipeline_lock"
        # The pre-existing lock is left untouched (owned by the other process).
        assert (tmp_path / "pipeline.lock").read_text() == str(os.getpid())

    def test_lock_freed_during_queue_proceeds(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """The queue hands over as soon as the atomic claim succeeds.

        ``acquire_pipeline_lock`` fails once (lock held) then succeeds — the
        runner writes the queue step, closes it truthfully, spawns the CLI and
        releases the lock on exit.
        """
        _set_runner_env(self.RUN_UID, self.WRITE_COMMAND, self.OPTIONS_JSON, dry_run=False)
        monkeypatch.delenv("PERSONALSCRAPER_MAINT_QUEUE_TIMEOUT", raising=False)
        mock_config = _make_mock_config(tmp_path)
        mock_proc = _fake_popen(["ok\n"], returncode=0)

        with (
            patch(
                "personalscraper.app.maintenance.runner.acquire_pipeline_lock",
                side_effect=[False, True],
            ) as mock_acquire,
            patch("personalscraper.app.maintenance.runner.release_lock") as mock_release,
            patch("personalscraper.app.run_queue.time.sleep"),
        ):
            exit_exc = self._run_main(mock_config, mock_proc)

        assert exit_exc.code == 0
        assert mock_acquire.call_count == 2
        mock_release.assert_called_once_with(tmp_path / "pipeline.lock")
        row = _select_row(mock_config.indexer.db_path, self.RUN_UID)
        assert row is not None
        assert row["outcome"] == "success"
        steps = json.loads(row["steps_json"])
        queue_steps = [s for s in steps if s.get("name") == "queue"]
        assert [s["status"] for s in queue_steps] == ["waiting_pipeline_lock", "done"]

    def test_self_locking_action_does_not_acquire(self, tmp_path: Path) -> None:
        """A live self-locking CLI (library-clean --apply) is never double-locked.

        The runner must leave the lock to the child — acquiring it here would
        make the child's own ``acquire_lock`` observe the runner's live pid and
        exit 1 ("Another instance is running").
        """
        _set_runner_env(self.RUN_UID, self.SELF_LOCKING_COMMAND, self.OPTIONS_JSON, dry_run=False)
        mock_config = _make_mock_config(tmp_path)
        mock_proc = _fake_popen(["ok\n"], returncode=0)

        with patch("personalscraper.app.maintenance.runner.acquire_pipeline_lock") as mock_acquire:
            exit_exc = self._run_main(mock_config, mock_proc)

        assert exit_exc.code == 0
        mock_acquire.assert_not_called()

    def test_dry_run_does_not_acquire(self, tmp_path: Path) -> None:
        """A dry-run of a write action is read-only — no lock is taken."""
        _set_runner_env(self.RUN_UID, self.WRITE_COMMAND, self.OPTIONS_JSON, dry_run=True)
        mock_config = _make_mock_config(tmp_path)
        mock_proc = _fake_popen(["ok\n"], returncode=0)

        with patch("personalscraper.app.maintenance.runner.acquire_pipeline_lock") as mock_acquire:
            exit_exc = self._run_main(mock_config, mock_proc)

        assert exit_exc.code == 0
        mock_acquire.assert_not_called()

    def test_ro_action_does_not_acquire(self, tmp_path: Path) -> None:
        """A read-only action never touches the pipeline lock."""
        _set_runner_env(self.RUN_UID, self.RO_COMMAND, self.OPTIONS_JSON, dry_run=False)
        mock_config = _make_mock_config(tmp_path)
        mock_proc = _fake_popen(["ok\n"], returncode=0)

        with patch("personalscraper.app.maintenance.runner.acquire_pipeline_lock") as mock_acquire:
            exit_exc = self._run_main(mock_config, mock_proc)

        assert exit_exc.code == 0
        mock_acquire.assert_not_called()

    def test_sigterm_handler_releases_lock(self, tmp_path: Path) -> None:
        """The SIGTERM handler releases the lock (os._exit bypasses the finally)."""
        import signal as _signal

        from personalscraper.app.maintenance import runner as runner_mod

        _set_runner_env(self.RUN_UID, self.WRITE_COMMAND, self.OPTIONS_JSON, dry_run=False)
        mock_config = _make_mock_config(tmp_path)
        mock_proc = _fake_popen(["ok\n"], returncode=0)

        captured: dict[int, object] = {}

        def fake_signal(sig: int, handler: object) -> None:
            captured[sig] = handler

        with (
            patch("personalscraper.app.maintenance.runner.load_config", return_value=mock_config),
            patch(
                "personalscraper.app.maintenance.runner.subprocess.Popen",
                return_value=mock_proc,
            ),
            patch("personalscraper.app.maintenance.runner._get_redis", return_value=None),
            patch("personalscraper.app.maintenance.runner.signal.signal", fake_signal),
            patch(
                "personalscraper.app.maintenance.runner.acquire_pipeline_lock",
                return_value=True,
            ),
            patch("personalscraper.app.maintenance.runner.release_lock") as mock_release,
            pytest.raises(SystemExit),
        ):
            runner_mod.main()

        # main() completed → the finally released once.
        mock_release.assert_called_once_with(tmp_path / "pipeline.lock")

        # Invoke the captured handler: it must release again before os._exit.
        # (Re-patch release_lock — the first patch context has exited, and the
        # handler resolves the name from the module namespace at call time.)
        handler = captured[_signal.SIGTERM]
        with (
            patch("personalscraper.app.maintenance.runner.os._exit"),
            patch("personalscraper.app.maintenance.runner._kill_child_group"),
            patch("personalscraper.app.maintenance.runner.release_lock") as mock_release_sigterm,
        ):
            handler(_signal.SIGTERM, None)

        mock_release_sigterm.assert_called_once_with(tmp_path / "pipeline.lock")
