"""Run-history writer for the ``pipeline_run`` table of ``app.db`` (k9 P17a).

Writes a durable, queryable record of every pipeline execution — one row per
run with per-step timing data stored as a JSON array in ``steps_json``.

The writer is **fail-soft**: every method wraps its DB work in a try/except,
logs a warning on failure, and never raises.  A history-write error must
never abort the pipeline.  It never creates an empty DB itself: a missing file is brought to the
current schema once per process through
:func:`~personalscraper.core.app_store.connect_for_write` (under the short migration lock), and a store
that cannot be ensured is the named ``core.app_store.unavailable`` error, logged once.

Each method opens a short-lived ``sqlite3`` connection (open → write →
commit → close), matching the indexer's connection conventions (WAL pragmas
applied via :func:`personalscraper.core.sqlite._pragmas.apply_pragmas`).

Usage inside ``Pipeline.run()``::

    from personalscraper.pipeline_history import PipelineRunWriter

    writer = PipelineRunWriter(db_path)
    writer.insert(run_uid, trigger="web", dry_run=False, pid=os.getpid())
    # ... after each step ...
    writer.update_step(run_uid, "ingest", started_at, ended_at, "success")
    # ... at end ...
    writer.finalize(run_uid, "success")

Maintenance actions (S3 maint-dash) supply ``kind``, ``command``,
``options_json``, and ``output_tail`` — all defaulted so existing S2 callers
are unaffected::

    writer = PipelineRunWriter(db_path)
    writer.insert(run_uid, trigger="web", dry_run=False, pid=os.getpid(),
                  kind="maintenance", command="library-clean",
                  options_json='{"only":"actors"}')
    # ...
    writer.finalize(run_uid, "success", output_tail="...[last 64 KiB]...")
"""

from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Mapping, Sequence
from dataclasses import asdict
from pathlib import Path

from personalscraper.core.app_store import AppStoreUnavailable, connect_for_write
from personalscraper.core.run_history_port import RunErrorCode, RunHistoryUnavailable
from personalscraper.core.sqlite import connect_read_only
from personalscraper.core.terminal_text import strip_ansi
from personalscraper.logger import get_logger
from personalscraper.reports.reasons import PROBLEM_CODES, StepReason, StepReasonCode

log = get_logger("pipeline_history")

#: Max per-step reason codes persisted into ``steps_json`` (§8). A run with thousands of
#: per-item reasons would otherwise bloat the row; the raw log tail (``output_tail``) keeps
#: the exhaustive detail.
_MAX_PERSISTED_REASONS = 20

#: Close a ``running`` row now (v1's statements, torrent-mate#1204, plus the optional ``error`` text).
_CLOSE_NOW_SQL = (
    "UPDATE pipeline_run SET ended_at = ?, outcome = ?, error = COALESCE(error, ?) "
    "WHERE run_uid = ? AND outcome = 'running'"
)

#: Close a ``running`` row at its last sign of life: the latest end of its steps, else its start
#: (``json_each`` refuses a malformed text, hence the ``CASE``).
_CLOSE_AT_LAST_SIGN_SQL = (
    "UPDATE pipeline_run SET ended_at = MAX(started_at, COALESCE((SELECT MAX(json_extract(step.value, '$.ended_at'))"
    " FROM json_each(CASE WHEN json_valid(steps_json) THEN steps_json ELSE '[]' END) AS step), started_at)),"
    " outcome = ?, error = COALESCE(error, ?) WHERE run_uid = ? AND outcome = 'running'"
)

#: ``finalize`` without a code: the shape every caller before the coded errors writes, byte for byte.
_FINALIZE_SQL = "UPDATE pipeline_run SET ended_at = ?, outcome = ?, error = ?, output_tail = ? WHERE run_uid = ?"

#: ``finalize`` with a code and its facts, written in the same statement as the error text.
_FINALIZE_CODED_SQL = (
    "UPDATE pipeline_run SET ended_at = ?, outcome = ?, error = ?, output_tail = ?, error_code = ?, error_params = ? "
    "WHERE run_uid = ?"
)


def capped_reason_codes(reasons: list[StepReason]) -> list[dict[str, object]]:
    """Shape the reason codes of a step for ``steps_json``, saying what the cap cut.

    Args:
        reasons: The step's reasons, in the order it gave them.

    Returns:
        One ``{code, params}`` object per reason, those that say a problem first,
        :data:`_MAX_PERSISTED_REASONS` at most; past it, the last one is ``step.more`` counting
        the reasons left out.
    """
    reasons = sorted(reasons, key=lambda reason: reason.code not in PROBLEM_CODES)
    if len(reasons) > _MAX_PERSISTED_REASONS:
        kept = _MAX_PERSISTED_REASONS - 1
        reasons = [*reasons[:kept], StepReason(StepReasonCode.MORE, {"count": len(reasons) - kept})]
    return [asdict(reason) for reason in reasons]


class _DbMissing(Exception):
    """The run-history DB file does not exist: a named condition, never a file created empty."""


class PipelineRunWriter:
    """Durable run-history writer for the ``pipeline_run`` table.

    Opens a short-lived ``sqlite3`` connection for each method call so that
    a DB failure never affects the pipeline's main loop.  All methods are
    fail-soft — they catch and log exceptions without re-raising.

    Args:
        db_path: Path to the environment's ``app`` store (``Config.app_db_path``).
    """

    def __init__(self, db_path: Path) -> None:
        """Store the DB path.

        Args:
            db_path: Path to the ``app`` store.
        """
        self._db_path = db_path

    def _connect(self) -> sqlite3.Connection:
        """Open the existing DB for writing — never create it empty.

        :func:`~personalscraper.core.app_store.connect_for_write` brings a missing file to the current
        schema once per process, under the short migration lock: a plain ``sqlite3.connect`` would
        create an EMPTY file that every write then fails on. A store that cannot be ensured is logged
        once there as ``core.app_store.unavailable`` and refused silently afterwards.

        Returns:
            An open connection, with the newer-schema guard and the PRAGMAs applied.

        Raises:
            _DbMissing: The DB file does not exist and could not be ensured.
            sqlite3.Error: The DB cannot be opened or used (:class:`~personalscraper.core.app_store.AppStoreUnavailable`
                is one).
        """
        try:
            return connect_for_write(self._db_path)
        except AppStoreUnavailable as exc:
            if self._db_path.exists():
                raise  # a file that cannot be used is a failure of the write, logged as such by the caller
            raise _DbMissing(str(self._db_path)) from exc

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def insert(
        self,
        run_uid: str,
        trigger: str,
        dry_run: bool,
        pid: int,
        kind: str = "pipeline",
        command: str | None = None,
        options_json: str | None = None,
        if_absent: bool = False,
    ) -> None:
        """Insert a new row into ``pipeline_run`` with ``outcome="running"``.

        The *kind*, *command*, and *options_json* parameters are additive
        (migration 012) and defaulted so existing S2 callers are unchanged.

        Args:
            run_uid: Unique run identifier (UUID string).
            trigger: How the run was triggered (``'cli'``, ``'web'``, ``'cron'``).
            dry_run: ``True`` if this is a dry run.
            pid: OS process ID of the pipeline process.
            kind: Run kind discriminator (``'pipeline'`` or ``'maintenance'``).
            command: CLI command name for maintenance actions (``None`` for
                pipeline runs).
            options_json: Canonical JSON of the action options (``None`` for
                pipeline runs).
            if_absent: When ``True`` use ``INSERT OR IGNORE`` so a row already
                present (e.g. reserved synchronously by the maintenance POST
                handler before the runner started) is not duplicated and the
                ``run_uid`` UNIQUE constraint never raises. S2 callers keep the
                default (plain ``INSERT``).
        """
        started_at = time.time()
        dry_run_int = 1 if dry_run else 0
        verb = "INSERT OR IGNORE INTO" if if_absent else "INSERT INTO"
        try:
            conn = self._connect()
            conn.execute(
                f"{verb} pipeline_run "
                "(run_uid, trigger, dry_run, started_at, outcome, steps_json, pid, "
                "kind, command, options_json) "
                "VALUES (?, ?, ?, ?, 'running', '[]', ?, ?, ?, ?)",
                (run_uid, trigger, dry_run_int, started_at, pid, kind, command, options_json),
            )
            conn.commit()
        except _DbMissing:
            pass  # already logged once by _connect as core.app_store.unavailable
        except Exception:
            log.warning(
                "pipeline_history.insert_failed",
                run_uid=run_uid,
                trigger=trigger,
                dry_run=dry_run,
                pid=pid,
                kind=kind,
                command=command,
                exc_info=True,
            )
        finally:
            try:
                conn.close()
            except Exception:
                pass

    def insert_settled(
        self,
        run_uid: str,
        *,
        trigger: str,
        started_at: float,
        ended_at: float,
        outcome: str,
        steps: list[dict[str, object]],
        command: str,
        options_json: str,
        error: str | None = None,
        error_code: RunErrorCode | None = None,
        error_params: Mapping[str, str | int] | None = None,
    ) -> bool:
        """Insert a pipeline run already ended, in one statement: no reader ever sees it ``running``.

        A row already there under *run_uid* stands. Fail-soft — never raises.

        Args:
            run_uid: Unique run identifier.
            trigger: How the run was triggered.
            started_at: When it started, epoch seconds.
            ended_at: When it ended, epoch seconds.
            outcome: Final outcome (``'success'``, ``'error'``, or ``'killed'``).
            steps: Its ``steps_json`` entries, in order.
            command: The command it is recorded under.
            options_json: What it says it was asked.
            error: The error message when ``outcome`` is ``'error'``.
            error_code: The code of a failure the engine itself composed, as :meth:`finalize` writes it.
            error_params: The facts the code's words need; ignored without a code.

        Returns:
            Whether the statement committed, a row already there included; ``False`` when it was refused.
        """
        try:
            conn = self._connect()
            conn.execute(
                "INSERT OR IGNORE INTO pipeline_run "
                "(run_uid, trigger, dry_run, started_at, ended_at, outcome, steps_json, error, "
                "kind, command, options_json, error_code, error_params) "
                "VALUES (?, ?, 0, ?, ?, ?, ?, ?, 'pipeline', ?, ?, ?, ?)",
                (
                    run_uid,
                    trigger,
                    started_at,
                    ended_at,
                    outcome,
                    json.dumps(steps),
                    error,
                    command,
                    options_json,
                    # A line kept in a JSON mark comes back as its plain string: read it as the code.
                    None if error_code is None else RunErrorCode(error_code).value,
                    None if error_code is None else json.dumps(dict(error_params or {})),
                ),
            )
            conn.commit()
            return True
        except _DbMissing:
            return False  # already logged once by _connect as core.app_store.unavailable
        except Exception:
            log.warning("pipeline_history.insert_settled_failed", run_uid=run_uid, outcome=outcome, exc_info=True)
            return False
        finally:
            try:
                conn.close()
            except Exception:
                pass

    def update_pid(self, run_uid: str, pid: int) -> None:
        """Set the ``pid`` column for an existing run row (idempotent).

        Used by the maintenance flow to claim ownership of a row: the POST
        handler reserves the row with a placeholder pid, then updates it to the
        spawned runner's pid; the runner also refreshes it to its own pid at
        startup. When the row is absent the ``UPDATE`` affects zero rows, which
        is harmless. Fail-soft — never raises.

        Args:
            run_uid: Unique run identifier.
            pid: OS process ID to store in the row.
        """
        try:
            conn = self._connect()
            conn.execute(
                "UPDATE pipeline_run SET pid = ? WHERE run_uid = ?",
                (pid, run_uid),
            )
            conn.commit()
        except _DbMissing:
            pass  # already logged once by _connect as core.app_store.unavailable
        except Exception:
            log.warning(
                "pipeline_history.update_pid_failed",
                run_uid=run_uid,
                pid=pid,
                exc_info=True,
            )
        finally:
            try:
                conn.close()
            except Exception:
                pass

    def update_step(
        self,
        run_uid: str,
        step_name: str,
        started_at: float,
        ended_at: float,
        status: str,
        *,
        success_count: int | None = None,
        skip_count: int | None = None,
        error_count: int | None = None,
        unmatched_count: int | None = None,
        counts: dict[str, int] | None = None,
        reason_codes: list[StepReason] | None = None,
        wanted_ids: Sequence[int] | None = None,
    ) -> None:
        """Append a step timing record to the row's ``steps_json`` array.

        Reads the current ``steps_json`` value for the given ``run_uid``,
        appends a new entry ``{name, started_at, ended_at, status}``, and
        writes the updated array back.

        The five keyword-only summary parameters (webui-ux Phase 2.2) are
        additive and optional. When supplied they are folded into the same
        ``steps_json`` entry so the persisted last-run report can surface the
        interpreted per-step counts after the live WS stream is gone. Each is
        omitted from the entry when ``None`` (or, for ``counts``, empty), so
        legacy rows and callers that pass only the timing fields keep the exact
        prior entry shape — every reader must default-parse missing keys.

        Args:
            run_uid: Unique run identifier.
            step_name: Name of the pipeline step (e.g. ``'ingest'``).
            started_at: Unix-epoch timestamp (``time.time()``) when the step
                started.
            ended_at: Unix-epoch timestamp (``time.time()``-based) when the
                step completed.
            status: Step outcome (``'success'`` or ``'error'``).
            success_count: :class:`~personalscraper.models.StepReport`
                ``success_count`` for this step, or ``None`` to omit.
            skip_count: StepReport ``skip_count`` for this step, or ``None``.
            error_count: StepReport ``error_count`` for this step, or ``None``.
            unmatched_count: Length of StepReport ``unmatched_paths`` for this
                step (folders the scraper could not confidently match), or
                ``None`` to omit.
            counts: A small StepReport ``counts`` sub-category dict (e.g.
                ``{"downloaded": 3, "bot_detected": 1}``), or ``None``/empty to
                omit.
            reason_codes: The step's :class:`~personalscraper.reports.reasons.StepReason`
                list: WHY a step skipped / deferred / errored, as codes the interface words
                in the reader's language. Persisted (capped at :data:`_MAX_PERSISTED_REASONS`,
                the cut said by ``step.more``) so the operator sees the "why" after the live
                WS stream is gone (§8). ``None``/empty omits the key. No sentence is stored.
            wanted_ids: The wanted rows a detection opened, which its figures are read from later
                (:mod:`personalscraper.app.history.detected`); ``None``/empty omits the key.
        """
        entry: dict[str, object] = {
            "name": step_name,
            "started_at": started_at,
            "ended_at": ended_at,
            "status": status,
        }
        # Fold the StepReport summary into the entry only when present so the
        # persisted shape stays byte-identical for timing-only callers/rows.
        if success_count is not None:
            entry["success_count"] = success_count
        if skip_count is not None:
            entry["skip_count"] = skip_count
        if error_count is not None:
            entry["error_count"] = error_count
        if unmatched_count is not None:
            entry["unmatched_count"] = unmatched_count
        if counts:
            entry["counts"] = counts
        if wanted_ids:
            entry["wanted_ids"] = list(wanted_ids)
        if reason_codes:
            # Capped so a pathological run (thousands of per-item reasons) cannot bloat
            # steps_json; the raw log tail keeps the full detail.
            entry["reason_codes"] = capped_reason_codes(reason_codes)
        try:
            conn = self._connect()
            row = conn.execute(
                "SELECT steps_json FROM pipeline_run WHERE run_uid = ?",
                (run_uid,),
            ).fetchone()
            if row is None:
                log.warning(
                    "pipeline_history.update_step_missing_run",
                    run_uid=run_uid,
                    step_name=step_name,
                )
                return
            current_raw = row[0]
            try:
                steps = json.loads(current_raw) if current_raw else []
            except (json.JSONDecodeError, TypeError):
                log.warning(
                    "pipeline_history.update_step_bad_json",
                    run_uid=run_uid,
                    step_name=step_name,
                )
                steps = []
            steps.append(entry)
            conn.execute(
                "UPDATE pipeline_run SET steps_json = ? WHERE run_uid = ?",
                (json.dumps(steps), run_uid),
            )
            conn.commit()
        except _DbMissing:
            pass  # already logged once by _connect as core.app_store.unavailable
        except Exception:
            log.warning(
                "pipeline_history.update_step_failed",
                run_uid=run_uid,
                step_name=step_name,
                exc_info=True,
            )
        finally:
            try:
                conn.close()
            except Exception:
                pass

    def finalize(
        self,
        run_uid: str,
        outcome: str,
        error: str | None = None,
        output_tail: str | None = None,
        *,
        error_code: RunErrorCode | None = None,
        error_params: Mapping[str, str | int] | None = None,
    ) -> None:
        """Finalize a pipeline run by setting ``ended_at`` and ``outcome``.

        The *output_tail* parameter stores the last 64 KiB of command output for maintenance
        actions. *error_code* and *error_params* are written beside the error text, which stays
        the English line of the log.

        Args:
            run_uid: Unique run identifier.
            outcome: Final outcome (``'success'``, ``'error'``, or ``'killed'``).
            error: Optional error message when ``outcome`` is ``'error'``.
            output_tail: Optional tail of the command output (last 64 KiB) for
                maintenance actions.
            error_code: The code of a failure the engine itself composed (a timeout);
                ``None`` for an exception or a child's output, which stay in *error*.
            error_params: The facts the code's words need (``seconds``, ``step``); ignored
                without a code.
        """
        ended_at = time.time()
        # WHAT A PERSON READS: a child's colours are escapes on a screen that is no terminal (row 536 D19).
        error = None if error is None else strip_ansi(error)
        output_tail = None if output_tail is None else strip_ansi(output_tail)
        try:
            conn = self._connect()
            if error_code is None:
                conn.execute(_FINALIZE_SQL, (ended_at, outcome, error, output_tail, run_uid))
            else:
                conn.execute(
                    _FINALIZE_CODED_SQL,
                    (
                        ended_at,
                        outcome,
                        error,
                        output_tail,
                        error_code.value,
                        json.dumps(dict(error_params or {})),
                        run_uid,
                    ),
                )
            conn.commit()
        except _DbMissing:
            pass  # already logged once by _connect as core.app_store.unavailable
        except Exception:
            log.warning(
                "pipeline_history.finalize_failed",
                run_uid=run_uid,
                outcome=outcome,
                exc_info=True,
            )
        finally:
            try:
                conn.close()
            except Exception:
                pass

    def close_abandoned(
        self,
        run_uid: str,
        outcome: str,
        *,
        at_last_sign: bool = False,
        error: str | None = None,
    ) -> bool:
        """Close the row of a run whose process died before finalizing it.

        Only a row still ``running`` is written: what the process recorded itself stands. A store
        that does not exist holds no row, so none is created. Fail-soft — never raises.

        Args:
            run_uid: Unique run identifier.
            outcome: Final outcome (``'success'``, ``'error'``, or ``'killed'``).
            at_last_sign: End it at its last sign of life — the latest end of its steps, else its
                start — instead of now: a row found long after its process died would otherwise
                read a run of days.
            error: Optional text recorded in the row's ``error`` column, kept when the row already
                carries one (the stale-run reaper says why it closed the row).

        Returns:
            ``True`` when this call closed the row.
        """
        if not self._db_path.exists():
            return False
        params: tuple[object, ...]
        if at_last_sign:
            statement, params = _CLOSE_AT_LAST_SIGN_SQL, (outcome, error, run_uid)
        else:
            statement, params = _CLOSE_NOW_SQL, (time.time(), outcome, error, run_uid)
        try:
            conn = self._connect()
            closed = conn.execute(statement, params).rowcount
            conn.commit()
            return closed > 0
        except _DbMissing:
            return False  # already logged once by _connect as core.app_store.unavailable
        except Exception:
            log.warning("pipeline_history.close_abandoned_failed", run_uid=run_uid, outcome=outcome, exc_info=True)
            return False
        finally:
            try:
                conn.close()
            except Exception:
                pass

    def _read(self, sql: str, params: tuple[object, ...]) -> list[tuple[object, ...]]:
        """Run one read of ``pipeline_run`` on a read-only connection (``mode=ro``, ``query_only``).

        It can neither write nor create the store: a store that does not exist holds no row.

        Args:
            sql: The statement.
            params: Its parameters.

        Returns:
            The rows; none when the store does not exist.

        Raises:
            RunHistoryUnavailable: The store cannot be read (locked past the busy timeout, corrupt, unmigrated).
        """
        if not self._db_path.exists():
            return []
        try:
            conn = connect_read_only(self._db_path, isolation_level=None)
        except sqlite3.Error as exc:
            raise RunHistoryUnavailable(str(exc)) from exc
        try:
            conn.execute("PRAGMA busy_timeout=5000")
            return [tuple(row) for row in conn.execute(sql, params).fetchall()]
        except sqlite3.Error as exc:
            raise RunHistoryUnavailable(str(exc)) from exc
        finally:
            conn.close()

    def running_runs(self) -> list[tuple[str, int | None]]:
        """Read every row still ``running`` with its process id — a read that raises, as :meth:`outcome`.

        Returns:
            ``(run_uid, pid)`` per row; none when the store does not exist.

        Raises:
            RunHistoryUnavailable: If the store cannot be read (locked past the busy timeout, corrupt, unmigrated).
        """
        rows = self._read("SELECT run_uid, pid FROM pipeline_run WHERE outcome = 'running' ORDER BY started_at, id", ())
        return [(str(uid), None if pid is None else int(str(pid))) for uid, pid in rows]

    def running_commands(self) -> list[tuple[str, str | None, int | None, str | None]]:
        """Read every real run still ``running`` with what it runs — a read that raises, as :meth:`outcome`.

        Returns:
            ``(run_uid, command, pid, options_json)`` per row; a dry run is left out.

        Raises:
            RunHistoryUnavailable: If the store cannot be read.
        """
        rows = self._read(
            "SELECT run_uid, command, pid, options_json FROM pipeline_run WHERE outcome = 'running' AND dry_run = 0", ()
        )
        return [
            (
                str(uid),
                None if command is None else str(command),
                None if pid is None else int(str(pid)),
                None if options is None else str(options),
            )
            for uid, command, pid, options in rows
        ]

    def outcome(self, run_uid: str) -> str | None:
        """Read the outcome of one run's row — a read of this writer that raises, as :meth:`running_runs`.

        A supervisor settling a silent worker must tell « no row » from « unreadable now »: a
        locked or broken store is retried, never taken for a missing row, so this read is not
        fail-soft. It is read-only (``mode=ro`` and ``query_only``): it can neither write nor create
        the store, and a store that does not exist holds no row.

        Args:
            run_uid: Unique run identifier.

        Returns:
            The row's ``outcome`` (``'running'`` while unfinished); ``None`` when no row has that uid.

        Raises:
            RunHistoryUnavailable: If the store cannot be read (locked past the busy timeout, corrupt, unmigrated).
        """
        rows = self._read("SELECT outcome FROM pipeline_run WHERE run_uid = ?", (run_uid,))
        return None if not rows or rows[0][0] is None else str(rows[0][0])
