"""A maintenance action run inside the worker: the runner's engine, under the request's uid (K8, T-2).

The worker builds the command's argv from v1's typed catalogue, runs it as its child, keeps its output
(a dry run's whole, a real run's tail) and finalizes the ``pipeline_run`` row. A live write is a request of
the pipeline lane, whose admission is its exclusion; the child knows it by the request's uid in its environment
and the worker being its parent (``cli_helpers.write_hold``), and takes nothing. A SIGTERM of the worker
stops the child first, closes the row ``killed``, then leaves as :class:`ActionKilled`. What must not run
(an action outside the catalogue, a dry run the command has no flag for, a live write the supervisor did not
admit, a destructive real run whose ask had no fresh successful dry run) is refused on its row, no child started.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from types import FrameType, TracebackType
from typing import TYPE_CHECKING, Any, Final

from personalscraper.app._runner_engine import (
    OUTCOME_ERROR,
    OUTCOME_KILLED,
    RING_BUFFER_BYTES,
    RingBuffer,
    RunnerSpec,
    get_redis,
    kill_child_group,
    run_spawn_stream,
)
from personalscraper.app.maintenance.actions import CATALOGUE, ActionRisk, CatalogueAction, dry_run_succeeded
from personalscraper.app.maintenance.registry import MaintenanceAction, canonical_options_json
from personalscraper.app.supervisor.model import Lane
from personalscraper.core.run_history_port import FINDINGS_EXIT, INCOMPLETE_EXIT, RunHistoryUnavailable
from personalscraper.logger import TRIAL_ENV, get_logger
from personalscraper.pipeline_history import PipelineRunWriter

if TYPE_CHECKING:
    from personalscraper.conf.models.config import Config

log = get_logger("app.maintenance.execution")

#: The exit codes by which an action's command says it deferred or could not read everything, per
#: action: such a run is ``incomplete``, never ``error`` (a repair that deferred items did not fail).
_INCOMPLETE_CODES: Final[dict[str, frozenset[int]]] = {
    "library-index": frozenset({INCOMPLETE_EXIT}),
    "library-repair": frozenset({INCOMPLETE_EXIT}),
}

#: The checks that say by :data:`FINDINGS_EXIT` that they found something: such a run is ``warned``.
_CHECKS: Final = frozenset({"library-doctor", "library-status", "library-ghost-audit"})

#: Seconds a stopped child is given to end after its SIGTERM before its group is SIGKILLed.
KILL_GRACE_S: Final = 10.0

#: The variable the command reads the run's uid from, to write its counts on that row.
_RUN_UID_ENV: Final = "PERSONALSCRAPER_RUN_UID"

#: A SIGTERM handler as :func:`signal.signal` hands it back.
type _SignalHandler = Callable[[int, FrameType | None], Any] | int | signal.Handlers | None


class ActionKilled(BaseException):
    """A SIGTERM stopped the action: its child is gone and its row is closed ``killed``.

    A ``BaseException``, so the engine's ``except Exception`` never takes it for a stream failure.
    """


class _KillSwitch:
    """The worker's SIGTERM while an action runs: raised once there is a child to stop, once.

    One that lands before the child is spawned is kept and raised as the child appears, so no child
    is left behind.
    """

    def __init__(
        self, child: dict[str, subprocess.Popen[str]], on_child: Callable[[int], object] | None = None
    ) -> None:
        """Arm nothing yet.

        Args:
            child: The engine's holder of the live child.
            on_child: Told the child's process id as it is spawned, before any stop is raised.
        """
        self._child = child
        self._on_child = on_child
        self._pending = False
        self._fired = False
        self._previous: _SignalHandler = None

    def __enter__(self) -> _KillSwitch:
        """Install the handler.

        Returns:
            Itself.
        """
        self._previous = signal.signal(signal.SIGTERM, self._on_sigterm)
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, traceback: TracebackType | None
    ) -> None:
        """Restore the previous handler.

        Args:
            exc_type: What unwound the block, if anything.
            exc: Its value.
            traceback: Its traceback.
        """
        signal.signal(signal.SIGTERM, self._previous)

    def spawned(self, proc: subprocess.Popen[str]) -> None:
        """Record the child's pid, then raise a stop that was asked before the child existed.

        The pid is recorded first: a child stopped at once is still a child that was spawned.

        Args:
            proc: The child.

        Raises:
            ActionKilled: One was pending.
        """
        if self._on_child is not None:
            self._on_child(proc.pid)
        if self._pending:
            self._fire()

    def _on_sigterm(self, _signum: int, _frame: FrameType | None) -> None:
        """Raise when there is a child, else keep the stop for it.

        Args:
            _signum: The signal.
            _frame: The frame it interrupted.

        Raises:
            ActionKilled: The first time a child is there.
        """
        if self._fired:
            return
        if "proc" not in self._child:
            self._pending = True
            return
        self._fire()

    def _fire(self) -> None:
        """Raise, and ignore any later signal so the stop is never cut short.

        Raises:
            ActionKilled: Always.
        """
        self._fired = True
        raise ActionKilled


def _stop_child(proc: subprocess.Popen[str]) -> None:
    """Stop the child's process group and wait for the child to be gone.

    Args:
        proc: The child, the leader of its own session.
    """
    kill_child_group(proc)
    try:
        proc.wait(timeout=KILL_GRACE_S)
    except subprocess.TimeoutExpired:
        log.warning("maintenance_action_sigkill", pid=proc.pid)
        os.killpg(proc.pid, signal.SIGKILL)
        proc.wait()


# Each maintenance action uses one of two CLI conventions for dry-run:
#
#   "flag"  — the CLI has a ``--dry-run`` flag (default ``False``).
#             DRY_RUN=1 → append ``--dry-run``.
#             DRY_RUN=0 → nothing (already the default).
#
#   "apply" — the CLI has an ``--apply`` flag; the **absence** of ``--apply``
#             means dry-run (safe default).
#             DRY_RUN=1 → nothing (default is dry-run).
#             DRY_RUN=0 → append ``--apply``.
#
# Derived by reading each library-* source file.

_DRY_RUN_STYLE: dict[str, str] = {
    # ── "flag" commands (--dry-run) ──────────────────────────────────────
    "library-index": "flag",
    "library-scan": "flag",
    "library-backfill-ids": "flag",
    "library-init-canonical": "flag",
    "library-repair": "flag",
    "library-reconcile": "flag",
    "library-gc": "flag",
    "library-rescrape": "flag",
    "library-refresh-path": "flag",
    "library-retire-ghost-items": "flag",
    # ── "apply" commands (--apply, absent=dr) ─────────────────────────────
    "library-clean": "apply",
    "library-validate": "apply",
    "library-fix-nfo": "apply",
    "library-fix-orphan-files": "apply",
    "library-fix-season-counts": "apply",
    "library-dedup-titles": "apply",
    "library-fix-canonical-provider": "apply",
    "library-relink": "apply",
    "library-merge-duplicate-items": "apply",
    "library-remove-phantom-rows": "apply",
    "library-idless": "apply",
    "library-keep-best-copy": "apply",
    "library-fix-nfo-language": "apply",
    "library-name-subtitles": "apply",
    "library-recategorize": "apply",
}


def _optional_flags(action: MaintenanceAction, options: dict[str, Any]) -> list[str]:
    """Render the optional (non-required) options that were supplied as CLI flags.

    Args:
        action: The resolved maintenance action from the registry.
        options: The decoded options.

    Returns:
        The ``--name`` / ``--name value`` tokens, in registry order.
    """
    flags: list[str] = []
    for opt in action.options:
        if opt.required:
            continue
        if opt.name not in options:
            continue
        value = options[opt.name]
        if opt.type == "bool":
            if value is True:
                flags.append(f"--{opt.name}")
            # bool False → omit
        else:
            # str / int / enum
            flags.extend([f"--{opt.name}", str(value)])
    return flags


def _dry_run_flags(action: MaintenanceAction, dry_run: bool) -> list[str]:
    """Render the dry-run (or apply) flags the action's dry-run style asks for.

    Args:
        action: The resolved maintenance action from the registry.
        dry_run: ``True`` when ``PERSONALSCRAPER_MAINT_DRY_RUN`` is ``"1"``.

    Returns:
        The flag tokens; empty when the action does not support a dry run.
    """
    flags: list[str] = []
    # ── Dry-run flag ─────────────────────────────────────────────────────
    if action.dry_run == "supported":
        style = _DRY_RUN_STYLE.get(action.id, "flag")
        if style == "flag" and dry_run:
            flags.append("--dry-run")
        elif style == "apply" and not dry_run:
            # library-validate enforces ``--apply requires --fix`` (Finding B):
            # an apply run must emit BOTH flags, otherwise the CLI exits 1. The
            # bare (dry-run) invocation stays the validation report.
            if action.id == "library-validate":
                flags.append("--fix")
            flags.append("--apply")
    return flags


def _build_argv(
    action: MaintenanceAction,
    options_json: str,
    dry_run: bool,
) -> list[str]:
    """Build the ``library-*`` CLI argument list from validated options.

    Args:
        action: The resolved maintenance action from the registry.
        options_json: Canonical JSON string of validated options.
        dry_run: ``True`` when ``PERSONALSCRAPER_MAINT_DRY_RUN`` is ``"1"``.

    Returns:
        A command-line argument list starting with ``sys.executable``, suitable
        for ``subprocess.Popen``.

    Raises:
        SystemExit: 2 when *options_json* is not valid JSON.
    """
    try:
        options: dict[str, Any] = json.loads(options_json)
    except json.JSONDecodeError as exc:
        log.error(
            "maintenance_runner_bad_options_json",
            options_json=options_json,
            error=str(exc),
        )
        sys.exit(2)

    argv: list[str] = [sys.executable, "-m", "personalscraper", action.id]

    # Collect positional (required) values — registry convention: required ⇒
    # positional argument (no --flag prefix). They are appended LAST, after a
    # ``--`` separator (Finding H), so a value that starts with ``-`` can never
    # be reparsed as a flag by click.
    positionals: list[str] = []
    for opt in action.options:
        if not opt.required:
            continue
        value = options.get(opt.name)
        if value is None:
            log.error(
                "maintenance_runner_missing_required_option",
                command=action.id,
                option=opt.name,
            )
            sys.exit(2)
        positionals.append(str(value))

    argv.extend(_optional_flags(action, options))
    argv.extend(_dry_run_flags(action, dry_run))

    # ── Positional separator (Finding H) ─────────────────────────────────
    if positionals:
        argv.append("--")
        argv.extend(positionals)

    return argv


def _refusal(
    action: CatalogueAction | None, *, dry_run: bool, admitted: bool, db_path: Path, asked_at: float
) -> str | None:
    """Why this action must not run, if it must not.

    Args:
        action: The catalogue's action; ``None`` when it knows none of that id.
        dry_run: The mode asked.
        admitted: Whether the worker runs a pipeline-lane request the supervisor admitted: the writer's
            exclusion is the admission's, so a live write of another lane is refused.
        db_path: ``app.db``, where the runs' history is.
        asked_at: The moment of the ask.

    Returns:
        The reason, or ``None``.
    """
    if action is None:
        return "unknown maintenance action"
    if dry_run:
        # Without a dry-run flag the command would write for real.
        return None if action.dry_run else "the action has no dry run"
    if action.risk is not ActionRisk.RO and not admitted:
        return "a live write needs its admission"
    if action.risk is ActionRisk.DESTRUCTIVE:
        try:
            previewed = dry_run_succeeded(db_path, action.id, asked_at=asked_at)
        except RunHistoryUnavailable:
            return "the runs' history cannot be read"
        if not previewed:
            return "no successful dry run of the action in the 30 minutes before it was asked"
    return None


def run_action(
    config: Config,
    *,
    run_uid: str,
    action_id: str,
    dry_run: bool,
    trigger: str,
    lane: Lane,
    asked_at: float,
    options: Mapping[str, str | int | bool] | None = None,
    on_child: Callable[[int], object] | None = None,
) -> int:
    """Run one maintenance action as a child of this process, its row under *run_uid*.

    Args:
        config: Loaded configuration (the library store, the live stream).
        run_uid: The request's uid, the row's.
        action_id: The action's id in v1's catalogue.
        dry_run: Preview the action without modifying anything.
        trigger: The request's trigger, the row's.
        lane: The lane of the request the caller runs: a live write is admitted only from the pipeline lane,
            where the admission is the exclusion.
        asked_at: The moment the run was asked, which a destructive real run's dry run is read against.
        options: The action's own options a hand command asked with; none for the interface's ask, which
            runs the whole action. The dry run a destructive real run needs is always the whole action's.
        on_child: Told the child's process id as soon as it is spawned, before its first line is read
            (the worker records it on the request, which a worker killed outright leaves behind).

    Returns:
        0 when the command succeeded, ended ``incomplete`` (it deferred) or ``warned`` (it found
        something); 1 otherwise (it failed or it was refused).

    Raises:
        ActionKilled: A SIGTERM stopped the action.
    """
    db_path = config.app_db_path
    writer = PipelineRunWriter(db_path)
    options_json = canonical_options_json(dict(options or {}))
    writer.insert(
        run_uid,
        trigger=trigger,
        dry_run=dry_run,
        pid=os.getpid(),
        kind="maintenance",
        command=action_id,
        options_json=options_json,
        if_absent=True,
    )
    action = CATALOGUE.get(action_id)
    refusal = _refusal(action, dry_run=dry_run, admitted=lane is Lane.PIPELINE, db_path=db_path, asked_at=asked_at)
    if action is None or refusal is not None:
        log.error("maintenance_action_refused", run_uid=run_uid, command=action_id, reason=refusal)
        writer.finalize(run_uid, OUTCOME_ERROR, error=refusal)
        return 1

    env = {**os.environ, _RUN_UID_ENV: run_uid}
    if dry_run and action.risk is ActionRisk.DESTRUCTIVE:
        env[TRIAL_ENV] = "1"
        # A forced colour would put escape sequences in what the operator reads.
        env.pop("FORCE_COLOR", None)
    child: dict[str, subprocess.Popen[str]] = {}
    incomplete = _INCOMPLETE_CODES.get(action.id, frozenset())
    warned = frozenset({FINDINGS_EXIT}) if action.id in _CHECKS else frozenset()

    # A dry run's output is the list a real deletion is confirmed on, and a read-only command's is all it does: a tail
    # of either would pass for the whole, and a result longer than the cap, on its one line, would leave nothing.
    whole = dry_run or action.risk is ActionRisk.RO
    ring = RingBuffer(None if whole else RING_BUFFER_BYTES)
    with _KillSwitch(child, on_child) as switch:
        try:
            run_spawn_stream(
                RunnerSpec(
                    writer=writer,
                    run_uid=run_uid,
                    kind="maintenance",
                    command=action.id,
                    options_json=options_json,
                    dry_run=dry_run,
                    argv=_build_argv(action.command, options_json, dry_run),
                    child=child,
                    ring=ring,
                    redis=get_redis(config.web),
                    stream_key=config.web.stream_key,
                    stream_maxlen=config.web.stream_maxlen,
                    event_prefix="maintenance_action",
                    log_context={"command": action.id},
                    env=env,
                    on_spawn=switch.spawned,
                    incomplete_codes=incomplete,
                    warned_codes=warned,
                )
            )
        except SystemExit as exit_:
            # The engine ends a detached runner by exiting; here its code is the action's. A child's
            # own code is never handed on: its 3 would read as the worker's items held. A run that
            # deferred is done as far as its request goes: its row says ``incomplete``.
            return 0 if exit_.code == 0 or exit_.code in incomplete | warned else 1
        except ActionKilled:
            _stop_child(child["proc"])
            writer.finalize(run_uid, OUTCOME_KILLED, output_tail=ring.to_str())
            log.warning("maintenance_action_killed", run_uid=run_uid, command=action.id)
            raise
        except Exception as exc:
            if "proc" in child:
                _stop_child(child["proc"])
            writer.finalize(run_uid, OUTCOME_ERROR, error=str(exc) or type(exc).__name__, output_tail=ring.to_str())
            raise
