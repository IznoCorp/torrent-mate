"""Verify step runner: entry point for the verify pipeline step.

Instantiates the Verifier, processes movies and TV shows, and
converts VerifyResult lists to StepReport.
"""

from dataclasses import asdict
from pathlib import Path

from personalscraper.conf.environment import is_sandboxed
from personalscraper.conf.models.config import Config
from personalscraper.conf.sandbox_guard import assert_all_within_sandbox
from personalscraper.conf.staging import find_by_file_type, folder_name
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus
from personalscraper.core.media_types import FileType
from personalscraper.logger import get_logger
from personalscraper.models import StepReport
from personalscraper.naming_patterns import PATTERNS
from personalscraper.pipeline_events import ItemProgressed
from personalscraper.pipeline_protocol import record
from personalscraper.reports.reasons import ReasonParam, StepReason, StepReasonCode
from personalscraper.reports.verify import VerifyDetails, VerifyIssue
from personalscraper.verify.events import VerifyItemDone
from personalscraper.verify.verifier import Verifier, VerifyResult

log = get_logger("verify.run")


def _has_items_to_verify(settings: Settings, config: Config) -> bool:
    """Check if any media folders exist in category directories.

    Used for fast-skip: if no media folders exist, the entire
    verify phase is skipped.

    Args:
        settings: Pipeline configuration.
        config: Application config for category-based dir name resolution.

    Returns:
        True if at least one media folder exists.
    """
    staging = config.paths.staging_dir
    for dir_name in (
        folder_name(find_by_file_type(config, FileType.MOVIE)),
        folder_name(find_by_file_type(config, FileType.TVSHOW)),
    ):
        cat_dir = staging / dir_name
        if not cat_dir.exists():
            continue
        for item in cat_dir.iterdir():
            if item.is_dir() and not item.name.startswith("."):
                return True
    return False


def run_verify(
    settings: Settings,
    config: Config,
    dry_run: bool = False,
    fix: bool = True,
    movies_only: bool = False,
    tvshows_only: bool = False,
    only: frozenset[str] | None = None,
    *,
    event_bus: EventBus,
) -> tuple[StepReport, list[VerifyResult]]:
    """Run the verify pipeline step.

    Args:
        settings: Pipeline configuration.
        config: Config passed to the Verifier for classifier-backed
            category resolution.
        dry_run: If True, preview without modifying files.
        fix: If True, attempt automatic corrections.
        movies_only: Process only {movies_dir}/.
        tvshows_only: Process only {tvshows_dir}/.
        only: Optional allow-set of check names restricting the run to the
            named DISPATCH-stage checks. ``None`` (default) runs every check —
            byte-identical to the pre-filter behavior.
        event_bus: Required in-process EventBus. Each per-item lifecycle
            transition emits an ``ItemProgressed`` event and a
            ``VerifyItemDone`` event on the bus, plus a structured
            ``verify_item_done`` log line (machine telemetry).

    Returns:
        Tuple of (StepReport, dispatchable VerifyResult list).

    Raises:
        SandboxGuardError: In a sandbox, the staging tree is outside the sandbox's marked,
            mounted roots. Nothing is touched.
    """
    # Sandbox guard (a no-op in prod): no write or purge outside the sandbox's own roots.
    # The category folders are resolved only in a sandbox: in prod the guard must cost
    # nothing and raise nothing (a production config may have no entry for a category).
    staging = config.paths.staging_dir
    if is_sandboxed():
        assert_all_within_sandbox(
            config,
            staging,
            staging / folder_name(find_by_file_type(config, FileType.MOVIE)),
            staging / folder_name(find_by_file_type(config, FileType.TVSHOW)),
        )
    # Fast-skip: no media folders to verify
    if not _has_items_to_verify(settings, config):
        log.info("verify_fast_skip")
        return StepReport(name="verify"), []

    verifier = Verifier(
        settings=settings,
        patterns=PATTERNS,
        config=config,
        dry_run=dry_run,
        fix=fix,
        only=only,
    )

    all_results: list[VerifyResult] = []

    if not tvshows_only:
        movies_dir = staging / folder_name(find_by_file_type(config, FileType.MOVIE))
        if movies_dir.exists():
            all_results.extend(verifier.verify_all_movies(movies_dir))

    if not movies_only:
        tvshows_dir = staging / folder_name(find_by_file_type(config, FileType.TVSHOW))
        if tvshows_dir.exists():
            all_results.extend(verifier.verify_all_tvshows(tvshows_dir))

    report = StepReport(name="verify")
    for r in all_results:
        # Structured machine-telemetry log — one line per item regardless of
        # whether the caller subscribed to the EventBus. This is the primary
        # observability channel for verify (MUST-10 / DEV #6).
        log.info(
            "verify_item_done",
            item=r.media_path.name,
            status=r.status,
            errors=list(r.errors),
            checks_passed=r.checks_passed,
            checks_total=r.checks_total,
        )
        # Domain event on the bus — allows pipeline-monitor and other
        # subscribers to capture structured verify outcomes (DEV #6 / DEV #40).
        event_bus.emit(
            VerifyItemDone(
                item=r.media_path.name,
                status=r.status,
                errors=list(r.errors),
                checks_passed=r.checks_passed,
                checks_total=r.checks_total,
                error_codes=list(r.error_codes),
            )
        )
        # ItemProgressed lifecycle: ``started`` then the terminal transition.
        # The terminal ``record`` call also drives the report counters (replaces
        # the former report-conversion aggregation).
        event_bus.emit(ItemProgressed(step="verify", item=r.media_path.name, status="started"))
        _record_verify_terminal(report, event_bus, r)

    # Typed details payload (STEP_REPORT_CONTRACT: VerifyDetails). Flattened to a
    # JSON-safe dict here so the report is self-consistent on the standalone CLI
    # path too (the pipeline re-validates it in ``Pipeline._with_details_payload``).
    report.details_payload = asdict(_build_verify_details(all_results))

    dispatchable = Verifier.get_dispatchable(all_results)

    return report, dispatchable


def verify_one(
    path: Path,
    settings: Settings,
    config: Config,
    dry_run: bool = False,
    fix: bool = True,
    *,
    event_bus: EventBus,
) -> VerifyResult:
    """Verify one staged medium: the verify step's kernel for a tunnel.

    What :func:`run_verify` does for each folder, on this one alone: the checks (and their fixes),
    the ``verify_item_done`` line, the ``VerifyItemDone`` event and the item's ``started`` and
    terminal events.

    Args:
        path: The medium folder, directly under the movie or TV category.
        settings: Pipeline configuration.
        config: Config for the classifier-backed category resolution.
        dry_run: If True, preview without modifying files.
        fix: If True, attempt automatic corrections.
        event_bus: The bus the item's events go to.

    Returns:
        The medium's verify result; ``media_path`` is where it is after a fix renamed it.

    Raises:
        SandboxGuardError: In a sandbox, the folder is outside the sandbox's marked, mounted
            roots. Nothing is touched.
        ValueError: ``path`` is not a medium of the movie or TV category.
    """
    # Sandbox guard (a no-op in prod): a tunnel bypasses run_verify's, so the kernel judges its folder.
    assert_all_within_sandbox(config, path)
    staging = config.paths.staging_dir
    verifier = Verifier(settings=settings, patterns=PATTERNS, config=config, dry_run=dry_run, fix=fix)
    if path.parent == staging / folder_name(find_by_file_type(config, FileType.MOVIE)):
        result = verifier.verify_movie(path)
    elif path.parent == staging / folder_name(find_by_file_type(config, FileType.TVSHOW)):
        result = verifier.verify_tvshow(path)
    else:
        raise ValueError(f"not a staged movie or TV medium: {path}")
    log.info(
        "verify_item_done",
        item=result.media_path.name,
        status=result.status,
        errors=list(result.errors),
        checks_passed=result.checks_passed,
        checks_total=result.checks_total,
    )
    event_bus.emit(
        VerifyItemDone(
            item=result.media_path.name,
            status=result.status,
            errors=list(result.errors),
            checks_passed=result.checks_passed,
            checks_total=result.checks_total,
            error_codes=list(result.error_codes),
        )
    )
    event_bus.emit(ItemProgressed(step="verify", item=result.media_path.name, status="started"))
    _record_verify_terminal(StepReport(name="verify"), event_bus, result)
    return result


def _build_verify_details(results: list[VerifyResult]) -> VerifyDetails:
    """Build the typed :class:`VerifyDetails` payload from verify results.

    Partitions by status: ``valid`` → ``verified`` (names), ``fixed`` →
    ``fixed`` (names), ``blocked`` → one :class:`VerifyIssue` per error
    (``code="blocked"``, ``message`` = the error string).

    Args:
        results: Per-item verify results from the Verifier.

    Returns:
        A :class:`VerifyDetails` grouping items by verification outcome.
    """
    details = VerifyDetails()
    for r in results:
        name = r.media_path.name
        if r.status == "valid":
            details.verified.append(name)
        elif r.status == "fixed":
            details.fixed.append(name)
        elif r.status == "blocked":
            for err in r.errors:
                details.issues.append(VerifyIssue(path=name, code="blocked", message=err))
    return details


def _record_verify_terminal(report: StepReport, bus: EventBus, r: VerifyResult) -> None:
    """Record one verify result's terminal ``ItemProgressed`` + report counter.

    Preserves the exact counter/detail/warning + event-payload semantics of the
    former report-conversion helper + event loop:

    * ``valid`` / ``fixed`` → ``success_count``; ``ok`` event with
      ``{status, category}``; detail ``[valid] <name>[cat]`` or
      ``[fixed] <name>[cat] — <fixes>``.
    * ``blocked`` → ``skip_count`` (NOT an error — content awaiting manual
      attention, already excluded from ``dispatchable`` and surfaced in
      ``warnings``), also counted in ``counts["blocked"]``; ``blocked``
      event with ``{errors}``; detail ``[blocked] <name> — <errs>`` +
      warning ``<name>: <errs>``.

    ``error_count`` is never incremented (verify has no error terminal).

    Args:
        report: Verify step report mutated in place.
        bus: Required in-process EventBus.
        r: One verify result.
    """
    name = r.media_path.name
    cat = f" [{r.category}]" if r.category else ""
    if r.status in ("valid", "fixed"):
        params: dict[str, ReasonParam] = {"name": name, "category": r.category or ""}
        if r.status == "valid":
            detail = f"[valid] {name}{cat}"
            reason = StepReason(StepReasonCode.VERIFY_VALID, params)
        else:
            fixes = ", ".join(r.fixes_applied)
            detail = f"[fixed] {name}{cat} — {fixes}"
            reason = StepReason(StepReasonCode.VERIFY_FIXED, {**params, "checks": list(r.fixed_checks)})
        record(
            report,
            bus,
            step="verify",
            item=name,
            status="ok",
            detail=detail,
            reason=reason,
            event_details={"status": r.status, "category": r.category or ""},
        )
    elif r.status == "blocked":
        errs = "; ".join(r.errors)
        record(
            report,
            bus,
            step="verify",
            item=name,
            status="blocked",
            detail=f"[blocked] {name} — {errs}",
            warning=f"{name}: {errs}",
            reason=StepReason(
                StepReasonCode.VERIFY_BLOCKED, {"name": name, "checks": list(dict.fromkeys(r.error_codes))}
            ),
            event_details={"errors": list(r.errors)},
        )
        # skip_count also holds ordinary skips: the history needs the blocked media apart.
        report.counts["blocked"] = report.counts.get("blocked", 0) + 1
