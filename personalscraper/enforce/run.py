"""Enforce step runner: entry point for the enforce pipeline step.

Executes three sub-components in order:
1. file_sanitizer — NTFS filenames, .DS_Store, resource forks
2. structure_validator — NFO count, artwork, season structure
3. coherence_checker — genre, IDs, sort↔process consistency

Each component works on the state left by the previous one.
"""

from pathlib import Path

from personalscraper.conf.models.config import Config
from personalscraper.conf.sandbox_guard import assert_all_within_sandbox
from personalscraper.config import Settings
from personalscraper.core.destruction_port import DestructionPort
from personalscraper.core.event_bus import EventBus
from personalscraper.enforce._items import require_media_item
from personalscraper.enforce.coherence_checker import check_coherence
from personalscraper.enforce.file_sanitizer import SanitizeResult, sanitize_files
from personalscraper.enforce.structure_validator import validate_structure
from personalscraper.logger import get_logger
from personalscraper.models import StepReport
from personalscraper.pipeline_events import ItemProgressed
from personalscraper.reports.enforce import EnforceDetails
from personalscraper.reports.reasons import ReasonParam, StepReason, StepReasonCode

log = get_logger("enforce.run")

#: The code of each action the sanitizer reports, ``skipped`` and ``name_collision`` apart.
_SANITIZE_CODES = {
    "renamed": StepReasonCode.ENFORCE_NAME_SANITIZED,
    "deleted_ds_store": StepReasonCode.ENFORCE_DS_STORE_REMOVED,
    "deleted_resource_fork": StepReasonCode.ENFORCE_RESOURCE_FORK_REMOVED,
    "error": StepReasonCode.ENFORCE_SANITIZE_FAILED,
}


def _kept_by_collisions(sanitize_results: list[SanitizeResult]) -> frozenset[Path]:
    """Every path a sanitized-name collision of this pass kept, as listed before AND after the pass's renames.

    The sanitizer records a collision under the folder's name of the moment, then renames the folders
    bottom-up: a kept file of a folder renamed in the same pass is listed by the later steps under the new
    folder name. Both spellings are kept, so a failed folder rename still protects the file (wave 3).

    Args:
        sanitize_results: The sanitizer's results for this pass.

    Returns:
        Both sides of each collision, under the old and the renamed parent chain.
    """
    collided = [r for r in sanitize_results if r.action == "name_collision"]
    if not collided:
        return frozenset()
    renamed = {r.path: r.path.parent / r.new_name for r in sanitize_results if r.action == "renamed" and r.new_name}
    sides = [r.path for r in collided] + [r.path.parent / r.new_name for r in collided if r.new_name]
    kept: set[Path] = set(sides)
    for side in sides:
        # Rebuild the path component by component, each folder under the name the pass gave it.
        old, new = Path(side.anchor), Path(side.anchor)
        for part in side.parts[1:]:
            old = old / part
            new = new / (renamed[old].name if old in renamed else part)
        kept.add(new)
    return frozenset(kept)


def run_enforce(
    settings: Settings,
    config: Config,
    dry_run: bool = False,
    only: frozenset[str] | None = None,
    *,
    event_bus: EventBus,
    item: Path | None = None,
    destruction: DestructionPort | None = None,
) -> StepReport:
    """Run the enforce pipeline step.

    Executes sanitize → structure → coherence in order.

    Emits structlog ``enforce_start`` / ``enforce_complete`` events bracketing
    the step; per-component ``enforce_sanitize_filename``, ``enforce_structure_ok``,
    ``enforce_coherence_ok`` events fire inside the loops.

    Args:
        settings: Pipeline configuration.
        config: Config passed to the coherence checker for classifier rules.
        dry_run: If True, preview without modifying filesystem.
        only: Optional allow-set of check names restricting the coherence
            sub-component to the named STAGING-stage checks. ``None`` (default)
            runs every check — byte-identical to the pre-filter behavior. The
            sanitize and structure sub-components are unaffected (they are not
            registry-driven).
        event_bus: Required in-process EventBus. Each per-item
        lifecycle transition emits an ``ItemProgressed`` event on the bus.
        item: One medium folder (directly under the movie or TV category) that
            each sub-component works on alone — a tunnel's enforce rung. ``None``
            (default) enforces the whole staging, as the batch always did.
        destruction: The destructive journal, from the composition root; ``None`` removes no sheet nor image.

    Returns:
        StepReport with enforce counts and details.

    Raises:
        SandboxGuardError: In a sandbox, the staging tree is outside the sandbox's marked,
            mounted roots. Nothing is touched.
        ValueError: ``item`` is not a medium of the movie or TV category. Nothing
            is touched.
    """
    # Sandbox guard (a no-op in prod): no write or purge outside the sandbox's own roots.
    assert_all_within_sandbox(config, config.paths.staging_dir)
    if item is not None:
        require_media_item(config, item)
    log.info("enforce_start", dry_run=dry_run)

    # Each sub-component emits its per-item ``started`` events (F8, real
    # lifecycle) as it works; the terminal transitions + counters are recorded
    # below from the returned results.
    sanitize_results = sanitize_files(settings, config, dry_run, bus=event_bus, item=item)
    # Both sides of a sanitized-name collision were kept on purpose: no later step of this pass removes one.
    structure_results = validate_structure(
        settings,
        config,
        dry_run,
        bus=event_bus,
        item=item,
        kept=_kept_by_collisions(sanitize_results),
        destruction=destruction,
    )
    coherence_results = check_coherence(settings, config, dry_run, only, bus=event_bus, item=item)

    success = 0
    warning_count = 0
    reasons: list[StepReason] = []
    # Typed-payload accumulators (STEP_REPORT_CONTRACT: EnforceDetails). Coherence
    # results only warn (never correct or fail), so they feed neither list.
    corrected: list[str] = []
    already_compliant: list[str] = []
    failed: list[tuple[str, str]] = []

    # Sanitize actions (``started`` already emitted by ``sanitize_files``, F8)
    for sanitize_result in sanitize_results:
        if sanitize_result.action == "name_collision":
            # Neither file is touched: the sanitized name is taken. Reported with both names, counted as skipped.
            log.warning(
                "enforce_sanitize_name_collision_reported",
                name=sanitize_result.old_name,
                new_name=sanitize_result.new_name,
            )
            reasons.append(
                StepReason(
                    StepReasonCode.ENFORCE_NAME_COLLISION,
                    {"name": sanitize_result.old_name or "", "newName": sanitize_result.new_name or ""},
                )
            )
            event_bus.emit(
                ItemProgressed(
                    step="enforce",
                    item=sanitize_result.old_name or "",
                    status="skipped",
                    details={"action": "name_collision", "new_name": sanitize_result.new_name or ""},
                )
            )
        elif sanitize_result.action not in ("skipped",):
            success += 1
            if sanitize_result.action == "error":
                failed.append((sanitize_result.old_name or "", "error"))
            else:
                corrected.append(sanitize_result.old_name or "")
            params: dict[str, ReasonParam] = {"name": sanitize_result.old_name or ""}
            if sanitize_result.action == "renamed":
                params["newName"] = sanitize_result.new_name or ""
            reasons.append(StepReason(_SANITIZE_CODES[sanitize_result.action], params))
            event_bus.emit(
                ItemProgressed(
                    step="enforce",
                    item=sanitize_result.old_name or "",
                    status="fixed",
                    details={
                        "action": sanitize_result.action,
                        "new_name": sanitize_result.new_name or "",
                    },
                )
            )
            log.info(
                "enforce_sanitize_action",
                action=sanitize_result.action,
                old_name=sanitize_result.old_name,
                new_name=sanitize_result.new_name,
            )
            if sanitize_result.action == "renamed":
                log.info(
                    "enforce_sanitize_filename",
                    action=sanitize_result.action,
                    old_name=sanitize_result.old_name,
                    new_name=sanitize_result.new_name,
                )
        else:
            already_compliant.append(sanitize_result.old_name or "")
            event_bus.emit(ItemProgressed(step="enforce", item=sanitize_result.old_name or "", status="skipped"))

    # Structure fixes (``started`` already emitted by ``validate_structure``, F8)
    for structure_result in structure_results:
        item_name = structure_result.path.name
        if structure_result.action == "repaired":
            success += 1
            corrected.append(item_name)
            for fix in structure_result.fixes:
                log.info("enforce_structure_fix", item=item_name, fix=fix)
            reasons.extend(getattr(structure_result, "fix_reasons", []))
            event_bus.emit(
                ItemProgressed(step="enforce", item=item_name, status="fixed", details={"component": "structure"})
            )
        else:
            if structure_result.action == "error":
                failed.append((item_name, "error"))
            else:
                already_compliant.append(item_name)
            event_bus.emit(
                ItemProgressed(
                    step="enforce",
                    item=item_name,
                    status="skipped",
                    details={"component": "structure", "action": structure_result.action},
                )
            )
            log.info("enforce_structure_ok", item=item_name)
        for w in structure_result.warnings:
            log.warning("enforce_structure_warning", item=item_name, warning=w)
        warning_count += len(structure_result.warnings)
        reasons.extend(getattr(structure_result, "reasons", []))

    # Coherence warnings (``started`` already emitted by ``check_coherence``, F8)
    for coherence_result in coherence_results:
        item_name = coherence_result.path.name
        if coherence_result.warnings:
            event_bus.emit(
                ItemProgressed(
                    step="enforce",
                    item=item_name,
                    status="fixed",
                    details={"component": "coherence", "warning_count": len(coherence_result.warnings)},
                )
            )
        else:
            event_bus.emit(
                ItemProgressed(step="enforce", item=item_name, status="skipped", details={"component": "coherence"})
            )
            log.info("enforce_coherence_ok", item=item_name)
        for w in coherence_result.warnings:
            log.warning("enforce_coherence_warning", item=item_name, warning=w)
        warning_count += len(coherence_result.warnings)
        reasons.extend(getattr(coherence_result, "reasons", []))

    skip_count = sum(1 for sr in sanitize_results if sr.action in ("skipped", "name_collision")) + sum(
        1 for sr in structure_results if sr.action == "validated"
    )

    error_count = sum(1 for sr in sanitize_results if sr.action == "error") + sum(
        1 for sr in structure_results if sr.action == "error"
    )

    log.info(
        "enforce_complete",
        success=success,
        skip=skip_count,
        error=error_count,
        warnings=warning_count,
    )

    return StepReport(
        name="enforce",
        success_count=success,
        skip_count=skip_count,
        error_count=error_count,
        reasons=reasons,
        details_payload=EnforceDetails(  # type: ignore[arg-type]  # coerced to dict via StepReport.__post_init__
            corrected=corrected,
            already_compliant=already_compliant,
            failed=failed,
        ),
    )
