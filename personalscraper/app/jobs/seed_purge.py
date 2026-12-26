"""The ``seed-purge`` job: the preprod's purge of its torrents whose seed obligation is met."""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

from personalscraper.acquire.preprod_purge import (
    PurgeDecision,
    PurgeJournal,
    PurgeStage,
    PurgeVerdict,
    purge_preprod_downloads,
)
from personalscraper.api.torrent import TorrentClientError
from personalscraper.app.jobs.base import JobBoundary, JobResult, job_boundary
from personalscraper.conf.environment import Environment, StoreName, current_environment, is_sandboxed, store_path
from personalscraper.conf.sandbox_guard import SandboxGuardError
from personalscraper.core.event_bus import EventBus, current_run_uid
from personalscraper.i18n import t
from personalscraper.indexer.destructive_journal import (
    INTENT_PREFIX,
    OP_DELETE,
    UNKNOWN_PREFIX,
    journal_reachable,
    record_destruction,
    record_destruction_strict,
)
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.app.supervisor.execution import RunRecorder
    from personalscraper.conf.models.config import Config
    from personalscraper.config import Settings

# The seed commands' logger: the purge's lines keep the name they are read by.
log = get_logger("cli.seed")

DEFAULT_MAX_PURGED = 20

#: ``destructive_op.actor`` of the preprod purge's journal rows.
_PURGE_ACTOR = "preprod-purge"
#: What the intent and ``unknown`` rows say of the act.
_PURGE_DETAIL = "torrent and files removed from the client"


def environment_refusal() -> str | None:
    """Why this environment may not purge, if it may not.

    Returns:
        The refusal in words in prod, else ``None``: every sandbox (the preprod, dev) purges
        its own torrents, prod never.
    """
    env = current_environment()
    if is_sandboxed(env):
        return None
    log.error("seed_purge_not_sandbox", env=env.value)
    return t("cli_acquisition.seed.purge.not_sandbox", env=env.value)


def _purge_journal(app_db: Path) -> PurgeJournal:
    """Build the purge's destruction journal over the environment's ``app`` store.

    The intent is written BEFORE the client's delete and raises when it cannot be: the purge then
    keeps the torrent. The row that closes it (the act's own, or ``unknown:`` when the delete
    raised) is best-effort: an intent no row closes reads as an act stopped part-way.

    Args:
        app_db: The environment's ``app`` store (``Config.app_db_path``).

    Returns:
        A callable recording one ``delete`` row, actor ``preprod-purge``, per content path and stage.
    """
    run_uid = current_run_uid()

    def journal(path: Path, stage: PurgeStage) -> None:
        if stage == "intent":
            detail = f"{INTENT_PREFIX}{_PURGE_DETAIL}"
            record_destruction_strict(
                app_db, op=OP_DELETE, path=path, actor=_PURGE_ACTOR, detail=detail, run_uid=run_uid
            )
            return
        if not app_db.is_file():
            log.warning("seed_purge_journal_unavailable", db_path=str(app_db), path=str(path))
            return
        detail_after = f"{UNKNOWN_PREFIX}{_PURGE_DETAIL}" if stage == "unknown" else None
        record_destruction(app_db, op=OP_DELETE, path=path, actor=_PURGE_ACTOR, detail=detail_after, run_uid=run_uid)

    return journal


def run(
    config: Config,
    settings: Settings,
    *,
    event_bus: EventBus,
    row: RunRecorder | None,
    dry_run: bool = False,
    max_purged: int = DEFAULT_MAX_PURGED,
    step_boundary: JobBoundary | None = None,
    purge: Callable[..., list[PurgeDecision]] = purge_preprod_downloads,
    resolve_store: Callable[[Path, StoreName, Environment], Path] = store_path,
    on_refusal: Callable[[str], None] | None = None,
    on_report: Callable[[list[PurgeDecision], int, int], None] | None = None,
) -> JobResult:
    """Delete the preprod's torrents whose seed obligation is met, keep every other.

    Refused in prod before the client is built.

    Args:
        config: Loaded configuration.
        settings: Loaded settings.
        event_bus: Hears what the purge emits.
        row: The caller's run row, or ``None`` (a dry run records none).
        dry_run: Decide and report only; nothing is deleted, released or journaled.
        max_purged: The most torrents this run deletes.
        step_boundary: Opens the context; ``None`` opens ``per_step_boundary``.
        purge: The purge itself.
        resolve_store: Names the ``app`` store the journal is written in.
        on_refusal: Told why the purge did not run, in words.
        on_report: Told every decision, then how many were purged and kept.

    Returns:
        Code 0 with the purged and kept figures; 2 with none in prod, without the
        journal's database, or when the client scope is refused; 1 with none when no torrent
        client or acquire store is configured, or the client cannot list its torrents.
    """

    def refused(message: str, code: int) -> JobResult:
        if on_refusal is not None:
            on_refusal(message)
        return JobResult(code)

    outside = environment_refusal()
    if outside is not None:
        return refused(outside, 2)
    # No purge without its journal: checked before the client is built, dry run included,
    # so the operator's dry run shows the refusal a real run would meet.
    app_db = resolve_store(config.paths.data_dir, StoreName.APP, current_environment())
    if not journal_reachable(app_db):
        log.error("seed_purge_no_journal", db_path=str(app_db))
        return refused(t("cli_acquisition.seed.purge.no_journal", path=str(app_db)), 2)
    with job_boundary(step_boundary, config, settings, event_bus=event_bus, build_torrent_client=True) as app_context:
        store = app_context.acquire.store if app_context.acquire is not None else None
        if app_context.torrent_client is None or store is None:
            log.error(
                "seed_purge_not_configured",
                has_client=app_context.torrent_client is not None,
                has_store=store is not None,
            )
            return refused(t("cli_acquisition.seed.sweep.not_configured"), 1)
        try:
            decisions = purge(
                store,
                app_context.torrent_client,
                config,
                now=int(time.time()),
                dry_run=dry_run,
                max_purged=max_purged,
                event_bus=app_context.event_bus,
                journal=_purge_journal(app_db),
            )
        except SandboxGuardError as exc:
            log.error("seed_purge_refused", reason=str(exc))
            return refused(t("cli_acquisition.seed.purge.refused", reason=str(exc)), 2)
        except TorrentClientError as exc:
            log.error("seed_purge_client_error", error=str(exc))
            return refused(t("cli_acquisition.seed.purge.client_error", error=str(exc)), 1)
        purged = sum(1 for d in decisions if d.verdict is PurgeVerdict.PURGED)
        kept = len(decisions) - purged
        if on_report is not None:
            on_report(decisions, purged, kept)
        # §5 « résultat chiffré »: the pass's numbers on its pipeline_run row, so Système shows
        # the purge's last run like the other scheduled jobs.
        counts = {"purged": purged, "kept": kept}
        if row is not None:
            row.record_counts(counts)
    return JobResult(0, counts)
