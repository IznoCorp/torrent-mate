"""Sort step entry point — run_sort() function.

Coordinates NameCleaner and Sorter to sort all items from the ingest
directory ({ingest_dir}/) into categorized subdirectories under the staging
root. Returns a StepReport for the pipeline.
The lock is managed by the CLI caller, not by this module.

staging_dir and ingest_dir come from Config.paths. Functions accept an
explicit ``staging_dir`` parameter; when config is provided, ingest_dir is
resolved via staging_path(config, find_ingest_dir(config)).
"""

from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING

from personalscraper.api.torrent._base import scoped, triage_skip_reason
from personalscraper.conf.models.config import Config
from personalscraper.conf.sandbox_guard import assert_all_within_sandbox
from personalscraper.conf.staging import find_ingest_dir, staging_path
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus
from personalscraper.core.media_types import FileType
from personalscraper.logger import get_logger
from personalscraper.models import SortResult, StepReport
from personalscraper.namesakes import ids_agree, ids_contradict
from personalscraper.pipeline_events import ItemProgressed
from personalscraper.pipeline_protocol import record
from personalscraper.reports.reasons import ReasonParam, StepReason, StepReasonCode, staging_relative
from personalscraper.reports.sort import SortDetails
from personalscraper.reports.sort import SortResult as SortResultPayload
from personalscraper.sorter.cleaner import NameCleaner
from personalscraper.sorter.sorter import Sorter

if TYPE_CHECKING:
    from personalscraper.api.torrent._contracts import TorrentLister
    from personalscraper.core.destruction_port import DestructionPort
    from personalscraper.core.provenance_port import StagingProvenanceWriter

log = get_logger("sorter.run")

#: The provenance kinds of a TV grab: an episode, or a whole season pack.
_SHOW_KINDS = frozenset({"episode", "season"})


def provenance_type_hint(provenance: "StagingProvenanceWriter") -> Callable[[Path], FileType | None]:
    """Build the sorter's lookup of the type a tracked item is KNOWN to be.

    A follow-driven grab recorded what it fetched. When every open grab the item holds is
    a movie it is a movie; when every one is an episode or a season it is a show; with no
    tracked grab, or grabs of both kinds, there is no answer and the name decides. The
    name alone filed « The Holy Boy » (2025), grabbed as a movie, with the shows.

    Args:
        provenance: The advisory provenance registry (its ``kinds_under`` read).

    Returns:
        A lookup mapping an item path to ``FileType.MOVIE`` / ``FileType.TVSHOW`` or None.
    """

    def _hint(item: Path) -> FileType | None:
        try:
            kinds = provenance.kinds_under(str(item))
        except Exception as exc:  # noqa: BLE001 — advisory: a failed read leaves the name to decide
            log.warning("sort_provenance_kind_failed", name=item.name, error=str(exc))
            return None
        if kinds == {"movie"}:
            return FileType.MOVIE
        if kinds and kinds <= _SHOW_KINDS:
            return FileType.TVSHOW
        return None

    return _hint


def provenance_other_work(provenance: "StagingProvenanceWriter") -> Callable[[Path, Path], str | None]:
    """Build the sorter's reading of whether an item and a staged folder were grabbed for two works.

    Two shows of one title whose releases state no year are told apart by nothing else (« Scrubs » of 2001 and of 2026,
    both followed). An item or a folder no grab is recorded of says nothing, and its name decides.

    Args:
        provenance: The advisory provenance registry (its ``refs_under`` read).

    Returns:
        A lookup giving, for an item and a folder of two works, the item's own mark (« tvdb-76156 »); ``""`` when both
        were grabbed for one work; ``None`` when nothing says.
    """

    def _other(item: Path, folder: Path) -> str | None:
        try:
            ours, theirs = provenance.refs_under(str(item)), provenance.refs_under(str(folder))
        except Exception as exc:  # noqa: BLE001 — advisory: a failed read leaves the name to decide
            log.warning("sort_provenance_ref_failed", name=item.name, error=str(exc))
            return None
        if len(ours) != 1 or not theirs:
            return None
        own = next(iter(ours))
        if all(ids_agree(own, one) for one in theirs):
            return ""
        if not all(ids_contradict(own, one) for one in theirs):
            return None
        named = (("tvdb", own.tvdb_id), ("tmdb", own.tmdb_id), ("imdb", own.imdb_id))
        return next(f"{provider}-{value}" for provider, value in named if value is not None)

    return _other


def media_root_for(destination: Path, staging_dir: Path) -> Path:
    """Return the MEDIA FOLDER a sorted item now lives in.

    The provenance seed must name the unit the scrape works on — the media
    folder — not the file inside it. The sorter always places an item under a
    per-media folder (``001-MOVIES/The Odyssey (2026)/release.mp4``,
    ``002-TVSHOWS/Star Trek Strange New Worlds/release.dir``), except for a movie
    DIRECTORY, which becomes the media folder itself. So the media folder is
    always the first component under the category dir.

    Without this, a single-file movie recorded its FILE path, the scrape's
    provenance resolver looked the folder up, missed, and silently free-matched
    by title — which is how « The Odyssey » (2026) reached 27 candidates and a
    tie at 1.0 despite its TMDB id being known since the grab.

    Falls back to ``destination`` unchanged when it is not under ``staging_dir``
    or is not deep enough to have a media folder (a file dropped straight into a
    category dir is its own unit).

    Args:
        destination: The sorted item's destination path.
        staging_dir: The staging root the category dirs live under.

    Returns:
        The media folder path, or ``destination`` when there is none.
    """
    try:
        rel = destination.relative_to(staging_dir)
    except ValueError:
        # Not under the staging root — nothing to reason about, keep as-is.
        return destination
    # parts[0] is the category dir (001-MOVIES, …); parts[1] is the media folder.
    return staging_dir / rel.parts[0] / rel.parts[1] if len(rel.parts) > 1 else destination


def run_sort(
    settings: Settings,
    staging_dir: Path,
    config: Config,
    dry_run: bool = False,
    *,
    event_bus: EventBus,
    torrent_client: "TorrentLister | None" = None,
    provenance: "StagingProvenanceWriter | None" = None,
    destruction: "DestructionPort | None" = None,
) -> StepReport:
    """Sort all items from the ingest directory into type subdirectories.

    Instantiates NameCleaner and Sorter, processes the ingest directory
    (e.g. {ingest_dir}/) and sorts items into category subdirectories
    ({movies_dir}/, {tvshows_dir}/, etc.) under the staging root.

    Fast-skip: returns immediately if the ingest dir has no items to sort.

    Args:
        settings: Pipeline settings (retained for API compatibility; thresholds).
        staging_dir: Absolute path to the staging area (from Config.paths).
        config: Loaded Config instance (required) for staging_dirs and path resolution.
        dry_run: If True, simulate moves without actually moving.
        event_bus: Required in-process EventBus. Each per-item lifecycle
            transition emits an ``ItemProgressed`` event on the bus.
        torrent_client: Optional torrent client exposing ``get_completed()``
            (a :class:`TorrentLister`). Consulted only when
            ``config.sort.verify_seed_pure`` is True to build the set of
            completed-torrent names the triage leaves alone (seed-pure
            unscoped; under a scope, not the instance's or seed-only — see
            ``triage_skip_reason``), which the sort genuinely excludes.
            ``None`` (or the flag off) leaves the guard inert — the sort
            proceeds with an empty skip set. The query is fail-soft: any
            client error logs a warning and keeps the skip set empty. Note: the
            standalone ``personalscraper sort`` command does NOT wire a client
            (the seed-pure sort guard is pipeline-only by design — DESIGN §4.2),
            so the flag has effect only on the full-pipeline path.
        provenance: Optional advisory provenance writer (the acquire store's
            ``staging_provenance`` sub-store, injected via the core port). Its
            recorded grab kind types a tracked item over the name heuristics, and
            it keeps the live folder path in sync as each item moves ingest_dir →
            category dir, so the scrape can resolve identity by path (#30).
            Best-effort + no-op for an item nothing is recorded of; ``None`` ⇒
            neither read nor recorded.
        destruction: The destructive journal the removal of a replaced staged film is traced in
            (``None`` records nothing).

    Returns:
        StepReport with counts and per-item details.

    Raises:
        SandboxGuardError: In a sandbox, the staging tree is outside the sandbox's marked,
            mounted roots. Nothing is touched.
    """
    ingest_dir = staging_path(config, find_ingest_dir(config))
    # Sandbox guard (a no-op in prod): no write or purge outside the sandbox's own roots.
    assert_all_within_sandbox(config, staging_dir, ingest_dir)

    # Fast-skip: nothing to sort
    if not _has_unsorted_items(ingest_dir):
        log.info("sort_fast_skip", ingest_dir=str(ingest_dir))
        return StepReport(name="sort")

    cleaner = NameCleaner()
    sorter = Sorter(
        config=config,
        cleaner=cleaner,
        dry_run=dry_run,
        destruction=destruction,
        other_work=None if provenance is None else provenance_other_work(provenance),
    )

    # Seed-pure sort guard (opt-in): genuinely exclude the completed torrents the
    # triage leaves alone from the sort. Guarded by config.sort.verify_seed_pure and the
    # presence of a torrent client; fail-soft so the guard never aborts the sort.
    skip_names: dict[str, str] = {}
    guard_on = getattr(config, "sort", None) is not None and config.sort.verify_seed_pure
    if guard_on and torrent_client is None:
        # The operator asked for the guard but no client is built (none active, or the active one is
        # disabled): say so, since the sort proceeds without it.
        log.warning(
            "sort.seed_pure_guard_off",
            reason="no_torrent_client",
            consequence="sort proceeds without the seed-pure guard; ingest-skip remains the authoritative guardrail",
        )
    if guard_on and torrent_client is not None:
        try:
            scope = config.torrent.active_scope()
            completed = scoped(torrent_client.get_completed(), scope)
            # seed-pure unscoped; under a scope, what is not the instance's and its own seed-only ones.
            # Each name keeps the predicate's reason so the skip is reported as what it is.
            for t in completed:
                reason = triage_skip_reason(t, scope)
                if reason is not None:
                    skip_names[t.name] = reason
            if skip_names:
                log.info("sort.seed_pure_guard_active", skipping=sorted(skip_names))
        except Exception as exc:  # noqa: BLE001 — guard must never abort the sort
            log.warning(
                "sort.seed_pure_guard_failed",
                error=str(exc),
                error_type=type(exc).__name__,
                consequence=(
                    "sort proceeds with empty seed-pure skip set; ingest-skip remains the authoritative guardrail"
                ),
            )

    # Sort processes ingest_dir ({ingest_dir}/) → categorized dirs at staging root.
    # ``Sorter.process`` emits the per-item ``started`` events (F8) as it works.
    type_hint = provenance_type_hint(provenance) if provenance is not None else None
    results = sorter.process(
        ingest_dir, dest_root=staging_dir, skip_names=skip_names, bus=event_bus, type_hint=type_hint
    )

    # Terminal per-item progress + report counters via the shared reporter.
    report = StepReport(name="sort")
    for r in results:
        _record_sort_terminal(report, event_bus, r, staging_dir)
        # Provenance (advisory / best-effort): keep the live folder path in sync as
        # sort moves each item ingest_dir → category dir, so the scrape resolves
        # identity by path (#30). No-op for an item nothing is recorded of.
        if provenance is not None and not dry_run and r.status == "moved":
            try:
                # Record the MEDIA FOLDER, not the file inside it — that is the
                # unit the scrape resolves identity by (#30).
                provenance.move_path(str(r.source), str(media_root_for(r.destination, staging_dir)))
            except Exception as exc:  # noqa: BLE001 — advisory: never fails sort
                log.warning("sort_provenance_move_failed", name=r.source.name, error=str(exc))

    # Typed details payload (STEP_REPORT_CONTRACT): partition the sort results
    # by terminal status. ``dry-run`` counts as a (previewed) move, mirroring
    # the counter mapping in ``_record_sort_terminal``. Flattened to a JSON-safe
    # dict here so the report is self-consistent on the standalone CLI path too
    # (the pipeline path re-validates it in ``Pipeline._with_details_payload``).
    report.details_payload = asdict(_build_sort_details(results))

    # After sort consumes files from the ingest dir, prune any
    # ``dest_path`` recorded inside that dir from the ingest tracker.
    # Without this, the tracker keeps a stale path forever and the
    # state-validator agent would flag every successful sort as a
    # phantom-tracker-entry false positive.
    if not dry_run and report.success_count:
        try:
            from personalscraper.ingest.tracker import IngestTracker  # noqa: PLC0415

            tracker = IngestTracker(config.paths.data_dir / "ingested_torrents.json")
            pruned = tracker.prune_consumed_dest_paths(ingest_dir)
            if pruned:
                log.info("sort_tracker_pruned", removed=pruned)
        except Exception as exc:  # noqa: BLE001 — tracker is best-effort
            log.warning("sort_tracker_prune_failed", error=str(exc))

    log.info(
        "sort_complete",
        moved=report.success_count,
        skipped=report.skip_count,
        errors=report.error_count,
    )
    return report


def sort_one(
    item: Path,
    config: Config,
    dry_run: bool = False,
    *,
    event_bus: EventBus,
    provenance: "StagingProvenanceWriter | None" = None,
    admit: Callable[[Path], bool] | None = None,
    destruction: "DestructionPort | None" = None,
) -> SortResult:
    """Sort one item out of the ingest directory: the sort step's kernel for a tunnel.

    What :func:`run_sort` does for each item, on this one alone: its ``started`` and terminal
    events, the move into its category, the provenance moved with it and the ingest tracker
    pruned of the path it left. The seed-pure guard is not consulted: a tunnel's release passed
    the ingest's triage already.

    Args:
        item: The file or folder, directly under the ingest directory.
        config: Loaded Config for the categories and the staging root.
        dry_run: If True, simulate the move.
        event_bus: The bus the item's events go to.
        provenance: Optional advisory provenance writer, kept on the item's live folder.
        admit: Judges the destination before anything moves (:meth:`Sorter.sort_item`).
        destruction: The destructive journal a replaced staged film's removal is traced in, or ``None``.

    Returns:
        The item's sort result; a ``moved`` one's media folder is
        ``media_root_for(result.destination, config.paths.staging_dir)``.

    Raises:
        SandboxGuardError: In a sandbox, the item is outside the sandbox's marked, mounted
            roots. Nothing is touched.
    """
    staging_dir = config.paths.staging_dir
    # Sandbox guard (a no-op in prod): a tunnel bypasses run_sort's, so the kernel judges its item.
    assert_all_within_sandbox(config, staging_dir, item)
    sorter = Sorter(
        config=config,
        cleaner=NameCleaner(),
        dry_run=dry_run,
        destruction=destruction,
        other_work=None if provenance is None else provenance_other_work(provenance),
    )
    event_bus.emit(ItemProgressed(step="sort", item=item.name, status="started"))
    # The kind the item's grab recorded types it before its name does, as ``run_sort`` does for a batch.
    known_type = provenance_type_hint(provenance)(item) if provenance is not None else None
    result = sorter.sort_item(item, staging_dir, known_type=known_type, admit=admit)
    _record_sort_terminal(StepReport(name="sort"), event_bus, result, staging_dir)
    if not dry_run and result.status == "moved":
        follow_sorted(result.source, media_root_for(result.destination, staging_dir), config, provenance=provenance)
    return result


def follow_sorted(
    source: Path, media_root: Path, config: Config, *, provenance: "StagingProvenanceWriter | None"
) -> None:
    """Name the folder a sorted item is in on what is recorded of it; done again, it changes nothing.

    Never raises: the item is moved already.

    Args:
        source: Where it was, under the ingest directory.
        media_root: Its media folder.
        config: Loaded Config.
        provenance: The provenance writer; ``None`` without one.
    """
    if provenance is not None:
        try:
            provenance.move_path(str(source), str(media_root))
        except Exception as exc:  # noqa: BLE001 — advisory: never fails the sort
            log.warning("sort_provenance_move_failed", name=source.name, error=str(exc))
    try:
        from personalscraper.ingest.tracker import IngestTracker  # noqa: PLC0415

        tracker = IngestTracker(config.paths.data_dir / "ingested_torrents.json")
        tracker.prune_consumed_dest_paths(staging_path(config, find_ingest_dir(config)))
    except Exception as exc:  # noqa: BLE001 — the tracker is best-effort
        log.warning("sort_tracker_prune_failed", error=str(exc))


def _record_sort_terminal(report: StepReport, bus: EventBus, r: SortResult, staging_dir: Path) -> None:
    """Record one sort result's terminal ``ItemProgressed`` + report counter.

    Preserves the exact counter/detail/warning + event-payload semantics of the
    former inline loop:

    * ``moved`` → ``success_count``; detail ``<name> -> <dest>``; event
      ``moved`` with ``{destination}``.
    * ``dry-run`` → ``success_count``; detail ``[DRY-RUN] <name> -> <dest>``;
      event ``moved`` with ``{destination, dry_run}``.
    * ``skipped`` → ``skip_count``; warning ``<name>: <message>`` only when a
      message is present (no detail); event ``skipped`` with ``{reason}``.
    * ``error`` → ``error_count``; warning ``ERROR <name>: <message>`` (no
      detail); event ``error`` with ``{error}``.

    Each detail or warning comes with its :class:`StepReason`, a destination
    given as its path inside the staging.

    Args:
        report: Sort step report mutated in place.
        bus: Required in-process EventBus.
        r: One sort result.
        staging_dir: The staging root a destination is named from.
    """
    name = r.source.name
    # Only a move or its preview names a destination.
    moved_params: dict[str, ReasonParam] = {}
    if r.status in ("moved", "dry-run"):
        moved_params = {"name": name, "destination": staging_relative(r.destination, staging_dir)}
    if r.status == "moved":
        record(
            report,
            bus,
            step="sort",
            item=name,
            status="moved",
            reason=StepReason(StepReasonCode.SORT_MOVED, moved_params),
            event_details={"destination": str(r.destination)},
        )
    elif r.status == "dry-run":
        record(
            report,
            bus,
            step="sort",
            item=name,
            status="moved",
            reason=StepReason(StepReasonCode.SORT_WOULD_MOVE, moved_params),
            event_details={"destination": str(r.destination), "dry_run": True},
        )
    elif r.status == "skipped":
        record(
            report,
            bus,
            step="sort",
            item=name,
            status="skipped",
            reason=StepReason(r.code, {"name": name}) if r.code else None,
            event_details={"reason": r.message or ""},
        )
    elif r.status == "error":
        record(
            report,
            bus,
            step="sort",
            item=name,
            status="error",
            reason=StepReason(StepReasonCode.SORT_FAILED, {"name": name, "errorClass": r.error_class or "Exception"}),
            event_details={"error": r.message or ""},
        )


def _build_sort_details(results: list[SortResult]) -> SortDetails:
    """Build the typed :class:`SortDetails` payload from the sort results.

    Converts each domain :class:`personalscraper.models.SortResult` (Path-typed)
    into a JSON-safe :class:`personalscraper.reports.sort.SortResult` and
    partitions by terminal status: ``moved``/``dry-run`` → ``moved``,
    ``skipped`` → ``skipped``, ``error`` → ``errored``.

    Args:
        results: Domain sort results produced by ``Sorter.process``.

    Returns:
        A :class:`SortDetails` with results grouped by outcome.
    """
    details = SortDetails()
    for r in results:
        payload_result = SortResultPayload(
            source=r.source.name,
            destination=str(r.destination) if r.destination is not None else None,
            status=r.status,
            media_type=r.media_type,
            message=r.message,
        )
        if r.status in ("moved", "dry-run"):
            details.moved.append(payload_result)
        elif r.status == "error":
            details.errored.append(payload_result)
        else:
            details.skipped.append(payload_result)
    return details


def _has_unsorted_items(ingest_dir: Path) -> bool:
    """Check if the ingest directory contains non-hidden items to sort.

    Used for fast-skip: if nothing to sort, skip the entire phase.

    Args:
        ingest_dir: Resolved path to the ingest directory ({ingest_dir}/).

    Returns:
        True if there are items to sort.
    """
    if not ingest_dir.exists():
        return False
    return any(not item.name.startswith(".") for item in ingest_dir.iterdir())


def assert_temp_empty(settings: Settings, staging_dir: Path, config: Config) -> list[str]:
    """Check that the ingest directory is empty after sort.

    Ignores hidden files (.gitkeep, .DS_Store, etc.) since these
    are not unsorted media.

    Args:
        settings: Pipeline settings (retained for API compatibility; no longer used for path resolution).
        staging_dir: Absolute path to the staging area (from Config.paths).
        config: Loaded Config instance (required) for ingest_dir resolution.

    Returns:
        List of remaining file/dir names. Empty list means gate passes.
    """
    ingest_dir = staging_path(config, find_ingest_dir(config))
    if not ingest_dir.exists():
        return []
    remaining = [item.name for item in ingest_dir.iterdir() if not item.name.startswith(".")]
    if remaining:
        log.warning(
            "sort_ingest_not_empty",
            remaining_count=len(remaining),
        )
    return remaining
