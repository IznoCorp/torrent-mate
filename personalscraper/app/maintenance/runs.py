"""``MaintenanceRuns``: v1's maintenance actions, listed and asked of the supervisor (K8).

An ask is refused in this order: the right (``pipeline.control``, and ``library.delete`` for a
destructive action run for real), an identical request waiting or running, a destructive real run
without a fresh successful dry run, and an action that deletes files while the deletion journal does
not answer. A busy machine is never a refusal: the request waits, ``queued``. In a sandbox the
engine's own root guard still holds the command, and the worker reads the dry run again
(:mod:`~personalscraper.app.maintenance.execution`).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from personalscraper.app.accounts.actor import Actor
from personalscraper.app.accounts.authorise import authorise, requires
from personalscraper.app.accounts.rights import AnyOf, Right
from personalscraper.app.errors import AppBadRequest, AppConflict, AppNotFound, AppUnavailable, RefusalCode
from personalscraper.app.maintenance.actions import CATALOGUE, ActionRisk, CatalogueAction, dry_run_succeeded
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor.model import MaintenanceJob, RunKind, RunRequest, RunTrigger
from personalscraper.app.supervisor.service import RunAsked, RunService
from personalscraper.core.run_history_port import RunHistoryUnavailable
from personalscraper.indexer.destructive_journal import journal_reachable

#: The actions that remove files from the disks, each deletion traced in the journal.
_DELETES_FILES: Final = frozenset({"library-clean", "library-keep-best-copy"})


@dataclass(frozen=True)
class ListedAction:
    """One action of the catalogue, as it stands now.

    Attributes:
        action: The action.
        unavailable: Why it cannot run at all now (``maintenance.duplicate``: every mode it offers
            already waits or runs; ``instance.forbidden_write``: this instance refuses it), else ``None``.
    """

    action: CatalogueAction
    unavailable: RefusalCode | None


def _maintenance_job(request: RunRequest) -> MaintenanceJob | None:
    """The maintenance action a request asks, if it asks one.

    Args:
        request: A request of the queue.

    Returns:
        Its action and mode, or ``None`` for any other request.
    """
    if request.kind not in (RunKind.MAINTENANCE, RunKind.JOB):
        return None
    job = request.asked_job
    return job if isinstance(job, MaintenanceJob) else None


def _unavailable(action: CatalogueAction, taken: set[MaintenanceJob | None], forbidden: bool) -> RefusalCode | None:
    """Why no run of an action would be accepted now.

    Args:
        action: The action.
        taken: The maintenance runs waiting or running.
        forbidden: Whether this instance forbids running an action at all.

    Returns:
        The code, or ``None`` when one of its modes can be asked.
    """
    if forbidden:
        return RefusalCode.INSTANCE_FORBIDDEN_WRITE
    modes = (False, True) if action.dry_run else (False,)
    if all(MaintenanceJob(action.id, mode) in taken for mode in modes):
        return RefusalCode.MAINTENANCE_DUPLICATE
    return None


class MaintenanceRuns:
    """Lists the maintenance actions and asks their runs."""

    def __init__(
        self,
        *,
        runs: RunService,
        store: AppStore,
        db_path: Path,
    ) -> None:
        """Build the service; nothing is opened until the first call.

        Args:
            runs: The queue's one enqueue.
            store: The environment's ``app.db``, the queue's.
            db_path: ``app.db``: the runs' history and the deletion journal.
        """
        self._runs = runs
        self._store = store
        self._db_path = db_path

    @requires("readMaintenanceActions")
    def list(self, actor: Actor) -> tuple[ListedAction, ...]:
        """The catalogue, each action with why it cannot run now.

        Args:
            actor: Who reads; needs the right to view the system.

        Returns:
            Every action, in the catalogue's order.

        Raises:
            AppForbidden: ``right.missing``.
        """
        with self._store.snapshot():
            open_requests = (*self._store.runs.running(), *self._store.runs.queued())
        taken = {_maintenance_job(request) for request in open_requests}
        forbidden = Right.PIPELINE_CONTROL in actor.ceiling.forbidden
        return tuple(ListedAction(action, _unavailable(action, taken, forbidden)) for action in CATALOGUE.values())

    @requires("runMaintenanceAction")
    def run(
        self,
        actor: Actor,
        action: str,
        *,
        dry_run: bool | None,
        options: Mapping[str, str | int | bool] | None = None,
        trigger: RunTrigger = RunTrigger.WEB,
    ) -> RunAsked:
        """Ask one run of an action.

        Args:
            actor: Who asks; needs the right to pilot the pipeline, and to delete from the library for
                a destructive action run for real.
            action: The action's id.
            dry_run: Preview the action without modifying anything; ``None`` (nobody named a mode) is the
                preview when the action has one, and the run itself for a read-only action.
            options: The action's own options a hand command typed; the interface sends none.
            trigger: What the ask comes from: the interface by default, ``cli`` for a hand command.

        Returns:
            The queued request.

        Raises:
            AppForbidden: ``right.missing``, ``instance.forbidden_write`` or ``instance.read_only``.
            AppNotFound: ``maintenance.action_unknown``.
            AppBadRequest: ``request.invalid``, a dry run of an action that has none, or no mode named for
                a writing action that has none.
            AppConflict: ``maintenance.duplicate`` or ``maintenance.dry_run_first``.
            AppUnavailable: ``maintenance.journal_unavailable``, or ``library.unavailable`` when the
                runs' history cannot be read.
        """
        listed = CATALOGUE.get(action)
        if listed is None:
            raise AppNotFound("No maintenance action carries that id.", code=RefusalCode.MAINTENANCE_ACTION_UNKNOWN)
        if dry_run is None:
            # A mode nobody named is the preview: a real run is asked, never obtained by an empty body.
            # A read-only action has nothing to preview and writes nothing, so it runs.
            if not listed.dry_run and listed.risk is not ActionRisk.RO:
                raise AppBadRequest(
                    "The action has no dry run: its real run must be asked.", code=RefusalCode.REQUEST_INVALID
                )
            dry_run = listed.dry_run
        if dry_run and not listed.dry_run:
            raise AppBadRequest("The action has no dry run.", code=RefusalCode.REQUEST_INVALID)
        if listed.risk is ActionRisk.DESTRUCTIVE and not dry_run:
            authorise(actor, AnyOf(frozenset({Right.LIBRARY_DELETE})))
        # ASKED BEFORE THE ASK'S TRANSACTION: the probe writes to ``app.db`` on a connection of its own, so
        # under that transaction it only waits out its busy timeout on this very request, holding every other
        # write of the application meanwhile, and reads « busy » as writable.
        untraceable = not dry_run and listed.id in _DELETES_FILES and not journal_reachable(self._db_path)
        return self._runs.ask_maintenance(
            actor,
            listed.command,
            dry_run=dry_run,
            options=options,
            trigger=trigger,
            guard=lambda asked_at: self._guard(listed, dry_run, asked_at, untraceable=untraceable),
        )

    def _guard(self, action: CatalogueAction, dry_run: bool, asked_at: float, *, untraceable: bool) -> None:
        """Refuse a destructive real run that was not previewed, or whose deletions could not be traced.

        Args:
            action: The action.
            dry_run: The mode asked.
            asked_at: The moment of the ask.
            untraceable: Whether the run deletes files and the journal cannot take a row.

        Raises:
            AppConflict: ``maintenance.dry_run_first``.
            AppUnavailable: ``maintenance.journal_unavailable`` or ``library.unavailable``.
        """
        if dry_run:
            return
        if action.risk is ActionRisk.DESTRUCTIVE:
            try:
                previewed = dry_run_succeeded(self._db_path, action.id, asked_at=asked_at)
            except RunHistoryUnavailable as exc:
                raise AppUnavailable("The runs' history cannot be read.", code=RefusalCode.LIBRARY_UNAVAILABLE) from exc
            if not previewed:
                raise AppConflict(
                    "A successful dry run of this action is required first.",
                    code=RefusalCode.MAINTENANCE_DRY_RUN_FIRST,
                )
        if untraceable:
            raise AppUnavailable(
                "The deletion journal does not answer.", code=RefusalCode.MAINTENANCE_JOURNAL_UNAVAILABLE
            )
