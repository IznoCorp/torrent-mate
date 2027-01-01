"""Scrape step runner: entry point for the scrape pipeline step.

Instantiates API clients, creates the Scraper orchestrator, and
processes movies and TV shows. Converts ScrapeResult list to StepReport
for the pipeline framework.

Lock is acquired at the CLI level, not here.
"""

import json
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import UUID

from personalscraper.conf.models.config import Config
from personalscraper.conf.sandbox_guard import assert_all_within_sandbox
from personalscraper.conf.staging import find_by_file_type, folder_name
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus, current_run_uid
from personalscraper.core.filing_port import FiledRecords, JourneysToo, NoFiledRecords
from personalscraper.core.image_file import image_state
from personalscraper.core.media_types import VIDEO_EXTENSIONS, FileType
from personalscraper.logger import get_logger
from personalscraper.models import StepReport
from personalscraper.naming_patterns import PATTERNS, SEASON_DIR_RE, series_title
from personalscraper.nfo_utils import is_nfo_complete as _is_nfo_complete
from personalscraper.pipeline_events import ItemProgressed
from personalscraper.reports.reasons import QUESTION_UNWRITTEN, ReasonParam, StepReason, StepReasonCode
from personalscraper.reports.scrape import ScrapeDetails
from personalscraper.scraper.existing_validator import lacks_background
from personalscraper.scraper.scraper import Scraper, ScrapeResult, verify_tvshow_scrape_drift

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from personalscraper.acquire.store import ConcreteAcquireStore
    from personalscraper.api.metadata.registry import ProviderRegistry
    from personalscraper.core.decision_port import DecisionPort
    from personalscraper.core.destruction_port import DestructionPort
    from personalscraper.core.identity import MediaRef
    from personalscraper.core.provenance_port import StagingProvenanceWriter
    from personalscraper.scraper.decision_candidate import DecisionCandidate

log = get_logger("run")


def lookup_ref_for_folder(prov_index: "dict[str, MediaRef]", folder: Path) -> "MediaRef | None":
    """Resolve the provenance seed for a media folder, tolerating a deeper path.

    The index is keyed on ``current_path``, which the sorter now records as the
    media folder — but rows written before that, or by any producer that tracked
    the file rather than its folder, sit one level deeper. An exact lookup alone
    silently misses those and the scrape free-matches by title, which is how a
    single-file movie whose TMDB id was known since the grab ended up ambiguous
    across 27 candidates (« The Odyssey », 2026-08-06).

    So: exact match first, then any indexed path that lives UNDER ``folder``. The
    fallback is deliberately not a prefix-string test — it compares path parts,
    so ``…/The Odyssey (2026)`` never swallows ``…/The Odyssey (2026) Remastered``.
    Unicode forms are normalised (macFUSE yields NFD, the DB stores NFC).

    Args:
        prov_index: The ``{current_path: MediaRef}`` snapshot.
        folder: The media folder the scrape is about to identify.

    Returns:
        The seed :class:`MediaRef`, or ``None`` on a genuine miss.
    """
    import unicodedata  # noqa: PLC0415 — stdlib, only needed on this path

    def _norm(text: str) -> str:
        return unicodedata.normalize("NFC", text)

    target = _norm(str(folder))
    exact = prov_index.get(str(folder)) or prov_index.get(target)
    if exact is not None:
        return exact
    target_parts = Path(target).parts
    for raw_path, ref in prov_index.items():
        candidate_parts = Path(_norm(raw_path)).parts
        if len(candidate_parts) > len(target_parts) and candidate_parts[: len(target_parts)] == target_parts:
            return ref
    return None


def _has_unscraped_items(settings: Settings, config: Config) -> bool:
    """Check if any media folder needs scraping or artwork recovery.

    Returns True if at least one folder has:
    - No valid NFO (needs full scrape), OR
    - Valid NFO but missing essential artwork — poster or landscape
      (needs artwork recovery)

    Uses _parse_folder_name for consistent title extraction,
    matching the same parsing logic as Scraper.scrape_movie/scrape_tvshow.

    Args:
        settings: Pipeline configuration (API keys and thresholds).
        config: Application config for staging path and dir name resolution.

    Returns:
        True if at least one folder needs work.
    """
    from personalscraper.scraper.scraper import _parse_folder_name

    movies_dir_name = folder_name(find_by_file_type(config, FileType.MOVIE))
    tvshows_dir_name = folder_name(find_by_file_type(config, FileType.TVSHOW))
    staging = config.paths.staging_dir
    for dir_name in (movies_dir_name, tvshows_dir_name):
        cat_dir = staging / dir_name
        if not cat_dir.exists():
            continue
        for folder in cat_dir.iterdir():
            if not folder.is_dir() or folder.name.startswith("."):
                continue
            if dir_name == movies_dir_name:
                title, _ = _parse_folder_name(folder.name)
                nfo_name = PATTERNS.format("movie_nfo", Title=title)
                nfo_path = folder / nfo_name
                if not _is_nfo_complete(nfo_path):
                    return True
                # Check essential artwork (poster + background)
                poster = PATTERNS.format("movie_poster", Title=title)
                if image_state(folder / poster).replaceable:
                    return True
                if lacks_background(folder):
                    return True
            else:
                nfo_path = folder / PATTERNS.tvshow_nfo
                if not _is_nfo_complete(nfo_path):
                    return True
                # Drift check: even with a complete NFO + both artworks,
                # re-scraping is required when the folder or episodes no
                # longer match what the current scraper would produce
                # (folder rename policy, legacy title-less episodes,
                # missing episode NFOs).
                is_valid, reason = verify_tvshow_scrape_drift(folder, nfo_path, PATTERNS)
                if not is_valid:
                    log.info("show_rescrape_drift_detected", directory=folder.name, reason=reason)
                    return True
                if lacks_background(folder):
                    return True
    return False


def _needs_repair(category_dir: Path, file_type: FileType) -> bool:
    """Check if any item in category needs repair beyond NFO/artwork.

    Quick filesystem-only check (no API calls). Returns True if any
    item has unorganized episodes, residual NFOs, or root-level MKV
    duplicates.

    Args:
        category_dir: Path to the movies or TV shows staging directory.
        file_type: FileType.MOVIE or FileType.TVSHOW — determines which
            checks to apply. Passed explicitly by callers to avoid
            substring heuristics on directory names.

    Returns:
        True if at least one item needs repair.
    """
    if not category_dir.exists():
        return False

    is_movies = file_type == FileType.MOVIE

    for folder in category_dir.iterdir():
        if not folder.is_dir() or folder.name.startswith("."):
            continue

        if is_movies:
            # Detect duplicate NFOs (e.g. clean + raw release-group NFO)
            nfo_count = sum(1 for f in folder.iterdir() if f.suffix.lower() == ".nfo")
            if nfo_count > 1:
                return True
        else:
            # TV show checks
            has_season_dirs = any(d.is_dir() and SEASON_DIR_RE.match(d.name) for d in folder.iterdir())

            for item in folder.iterdir():
                # Root-level video when season dirs exist → misplaced episode
                if has_season_dirs and item.is_file() and item.suffix.lstrip(".").lower() in VIDEO_EXTENSIONS:
                    return True

                # Any non-season, non-hidden subdir is a residual torrent dir
                # (may contain videos, NFO residuals, or be empty)
                if item.is_dir() and not item.name.startswith(".") and not SEASON_DIR_RE.match(item.name):
                    return True

            # Residual episode NFOs at root (tvshow.nfo is expected)
            root_nfos = [
                f for f in folder.iterdir() if f.is_file() and f.suffix.lower() == ".nfo" and f.name != "tvshow.nfo"
            ]
            if root_nfos:
                return True

    return False


def _build_follow_tvdb_resolver(config: Config) -> "Callable[[Path], int | None] | None":
    """Build the scrape-follow-id provenance resolver from the acquire queue.

    Reads the grabbed wanted snapshot + follow titles ONCE (they stay ``grabbed``
    for the whole scrape step — the reconcile runs post-dispatch) and closes over
    them, so each show dir is resolved in-memory without re-opening the store.

    Args:
        config: The loaded config (its ``acquire`` sub-config locates the store).

    Returns:
        A ``show_dir -> tvdb_id | None`` callable, or ``None`` (free match) when
        nothing is grabbed or the store cannot be read (fail-soft, never blocks).
    """
    from personalscraper.acquire.store import build_acquire_store  # noqa: PLC0415
    from personalscraper.scraper.follow_provenance import resolve_followed_tvdb  # noqa: PLC0415

    # Only touch the acquire store when it is configured with a real path — guards
    # against a non-configured/mock acquire config (opening it would create a
    # spurious DB file). In production db_path is always a real Path.
    db_path = getattr(config.acquire, "db_path", None)
    if not isinstance(db_path, (str, Path)):
        return None

    try:
        store = build_acquire_store(config.acquire)
        try:
            grabbed = store.wanted.list_grabbed()
            follow_titles = {f.id: f.title for f in store.follow.list_all() if f.id is not None and f.kind == "show"}
            follow_years = _read_follow_years(db_path)
            # Provenance (#30): {current_path: media_ref} snapshot — the DETERMINISTIC
            # identity seed recorded at grab, kept live through sort. Read once here,
            # like the #29 grabbed snapshot below it.
            prov_index = store.provenance.path_ref_index()
        finally:
            store.close()
    except Exception as exc:  # noqa: BLE001 — fail-soft: free match if store unavailable
        log.warning("scrape_follow_resolver_build_failed", error=str(exc))
        return None

    if not grabbed and not prov_index:
        return None

    def _resolver(show_dir: Path) -> int | None:
        # Provenance FIRST — a deterministic hash→folder→identity link beats the
        # title/episode inference. Only its tvdb feeds the tvshow forced path here;
        # a provenance miss (or a tmdb-only movie ref) falls through to #29.
        ref = lookup_ref_for_folder(prov_index, show_dir)
        if ref is not None and ref.tvdb_id is not None:
            return ref.tvdb_id
        return resolve_followed_tvdb(show_dir, grabbed, follow_titles, follow_years)

    return _resolver


def _build_provenance_movie_resolver(config: Config) -> "Callable[[Path], int | None] | None":
    """Build the MOVIE scrape-identity resolver from the provenance registry (#30 / ACC-05).

    Movies have no #29 episode-inference fallback (that is TV-only), so this is a
    pure provenance lookup: ``movie_dir -> tmdb_id`` recorded at grab, kept live
    through sort. ``None`` when nothing is tracked or the store cannot be read
    (fail-soft → the scrape free-matches by title+year exactly as today).
    """
    from personalscraper.acquire.store import build_acquire_store  # noqa: PLC0415

    db_path = getattr(config.acquire, "db_path", None)
    if not isinstance(db_path, (str, Path)):
        return None
    try:
        store = build_acquire_store(config.acquire)
        try:
            prov_index = store.provenance.path_ref_index()
        finally:
            store.close()
    except Exception as exc:  # noqa: BLE001 — fail-soft: free match if store unavailable
        log.warning("scrape_movie_provenance_build_failed", error=str(exc))
        return None

    if not prov_index:
        return None

    def _resolver(movie_dir: Path) -> int | None:
        ref = lookup_ref_for_folder(prov_index, movie_dir)
        return ref.tmdb_id if (ref is not None and ref.tmdb_id is not None) else None

    return _resolver


def _build_held_ids(config: Config) -> dict[str, frozenset[tuple[str, int]] | None]:
    """Read the provider ids of what the library holds, keyed by media kind.

    Args:
        config: The loaded config (its ``indexer`` sub-config locates the library's index).

    Returns:
        ``{"movie": {(provider, id), ...}, "tvshow": {...}}``: empty where there is no index yet, ``None`` for each
        kind when it could not be read. An index whose scan did not end answers with what it holds.
    """
    from personalscraper.indexer.ownership import IndexerOwnershipChecker  # noqa: PLC0415

    db_path = getattr(config.indexer, "db_path", None)
    if not isinstance(db_path, (str, Path)):
        return {}
    checker = IndexerOwnershipChecker(Path(db_path))
    try:
        library = checker.live_titles()
    finally:
        checker.close()
    if library.unknown == "unreadable":
        log.warning("scrape_held_ids_unread")
        return {"movie": None, "tvshow": None}
    ids: dict[str, set[tuple[str, int]]] = {"movie": set(), "tvshow": set()}
    for kind, provider, one in library.ids:
        if provider != "imdb" and one.isdigit():
            ids["movie" if kind == "movie" else "tvshow"].add((provider, int(one)))
    return {kind: frozenset(pairs) for kind, pairs in ids.items()}


def _candidate_row(candidate: "DecisionCandidate") -> dict[str, Any]:
    """Write one candidate as the queue stores it.

    Args:
        candidate: The candidate.

    Returns:
        Its fields; ``held`` only when it is, for a version without that field refuses the whole candidate.
    """
    return candidate.model_dump(exclude=None if candidate.held else {"held"})


def _build_followed_ids(config: Config) -> dict[str, frozenset[tuple[str, int]]]:
    """Read the provider ids the operator follows or grabbed, keyed by media kind.

    A download the operator follows can tie with same-titled entries (the Odyssey
    case, 2026-12-12: three « The Odyssey » 2026 at 1.0); these ids let the scrape take
    the followed one instead of queuing a decision. Sources: the ACTIVE follows
    and the ``grabbed`` wanted rows (a grab with no provenance row still names
    its media).

    Args:
        config: The loaded config (its ``acquire`` sub-config locates the store).

    Returns:
        ``{"movie": {(provider, id), ...}, "tvshow": {...}}``; empty when the store
        is not configured or cannot be read (fail-soft: every tie is then queued).
    """
    from personalscraper.acquire.store import build_acquire_store  # noqa: PLC0415

    db_path = getattr(config.acquire, "db_path", None)
    if not isinstance(db_path, (str, Path)):
        return {}
    try:
        store = build_acquire_store(config.acquire)
        try:
            refs = [("movie" if f.kind == "movie" else "tvshow", f.media_ref) for f in store.follow.list_active()]
            refs += [("movie" if w.kind == "movie" else "tvshow", w.media_ref) for w in store.wanted.list_grabbed()]
        finally:
            store.close()
    except Exception as exc:  # noqa: BLE001 — fail-soft: ties are queued as before
        log.warning("scrape_followed_ids_build_failed", error=str(exc))
        return {}
    ids: dict[str, set[tuple[str, int]]] = {"movie": set(), "tvshow": set()}
    for kind, ref in refs:
        if ref.tmdb_id is not None:
            ids[kind].add(("tmdb", ref.tmdb_id))
        if ref.tvdb_id is not None:
            ids[kind].add(("tvdb", ref.tvdb_id))
    return {kind: frozenset(pairs) for kind, pairs in ids.items()}


def _open_provenance_store(config: Config) -> "ConcreteAcquireStore | None":
    """Open a LIVE acquire store for provenance writes during the scrape (fail-soft).

    Unlike the resolver builders (which read a snapshot and close), the scrape needs
    a store held open so ``move_path`` can keep ``current_path`` live as each folder
    is renamed to its canonical name (review A/B). ``None`` when the store is not
    configured or cannot be opened — the scrape then simply records no rename move.
    The caller MUST ``close()`` it.
    """
    from personalscraper.acquire.store import build_acquire_store  # noqa: PLC0415

    db_path = getattr(config.acquire, "db_path", None)
    if not isinstance(db_path, (str, Path)):
        return None
    try:
        return build_acquire_store(config.acquire)
    except Exception as exc:  # noqa: BLE001 — fail-soft: no rename tracking if unavailable
        log.warning("scrape_provenance_store_open_failed", error=str(exc))
        return None


def filed_records(config: Config, store: "ConcreteAcquireStore | None") -> FiledRecords | None:
    """What is recorded of the library's folders, which a scrape in place moves with the folder it renames.

    Args:
        config: The configuration, naming ``acquire.db`` or not.
        store: The store opened for the scrape (:func:`_open_provenance_store`).

    Returns:
        The store's, with the journeys' of ``app.db``;
        :class:`~personalscraper.core.filing_port.NoFiledRecords` when no store is configured;
        ``None`` when the one configured could not be opened: what a folder owes is then unknown.
    """
    if store is not None:
        return JourneysToo(store.seed, config.app_db_path)
    configured = isinstance(getattr(config.acquire, "db_path", None), (str, Path))
    return None if configured else NoFiledRecords()


def _read_follow_years(db_path: "str | Path") -> dict[int, int | None]:
    """Read ``followed_id -> year`` from the acquire DB (year guard input).

    Fail-soft: any error (missing column on an un-migrated DB, unreadable file)
    yields an empty map, which simply disables the year guard.
    """
    import sqlite3  # noqa: PLC0415

    from personalscraper.core.sqlite._pragmas import apply_pragmas  # noqa: PLC0415

    years: dict[int, int | None] = {}
    try:
        conn = sqlite3.connect(str(db_path))
        try:
            apply_pragmas(conn)
            for row in conn.execute("SELECT id, year FROM followed_series"):
                years[int(row[0])] = int(row[1]) if row[1] is not None else None
        finally:
            conn.close()
    except sqlite3.Error as exc:
        log.debug("scrape_follow_years_read_failed", error=str(exc))
    return years


def run_scrape(
    settings: Settings,
    config: Config,
    dry_run: bool = False,
    interactive: bool = False,
    movies_only: bool = False,
    tvshows_only: bool = False,
    *,
    event_bus: EventBus,
    registry: "ProviderRegistry",
    journal: "DestructionPort",
    decisions: "DecisionPort | None" = None,
) -> StepReport:
    """Run the scrape pipeline step.

    Instantiates the Scraper orchestrator using the registry injected at
    pipeline boot (sub-phase 1.1) and processes movies and/or TV shows
    from the staging directory. Provider clients (TMDB / TVDB) are owned
    by the registry — this function no longer constructs them.

    Args:
        settings: Pipeline configuration with API keys and thresholds.
        config: Config for staging path, dir name resolution, and
            classifier-based categorisation. Each scraped item is
            classified and ``ScrapeResult.category_id`` is set.
            Items with no matching category are skipped.
        dry_run: If True, preview operations without writing files.
        interactive: If True, prompt user for ambiguous matches.
        movies_only: If True, process only {movies_dir}/.
        tvshows_only: If True, process only {tvshows_dir}/.
        event_bus: Required in-process EventBus. Each per-item
            lifecycle transition emits an ``ItemProgressed`` event on the bus.
        registry: Required :class:`ProviderRegistry` from the pipeline boot
            sequence. Owns provider instantiation and exposes capability-
            keyed access (DESIGN §6.1 / §6.2).
        journal: The destructive journal the scraper records each merge, removal and overwrite in.
        decisions: The decision queue's writer, given by the composition root; ``None`` files no
            decision (a preview, or a caller that has none).

    Returns:
        StepReport with success/skip/error counts and details.

    Raises:
        SandboxGuardError: In a sandbox, the staging tree is outside the sandbox's marked,
            mounted roots. Nothing is touched.
    """
    staging = config.paths.staging_dir
    movies_dir_name = folder_name(find_by_file_type(config, FileType.MOVIE))
    tvshows_dir_name = folder_name(find_by_file_type(config, FileType.TVSHOW))
    # Sandbox guard (a no-op in prod): no write or purge outside the sandbox's own roots.
    assert_all_within_sandbox(config, staging, staging / movies_dir_name, staging / tvshows_dir_name)

    # Fast-skip: nothing to scrape and no structural repairs needed
    try:
        needs_movie_repair = _needs_repair(staging / movies_dir_name, FileType.MOVIE)
    except OSError as exc:
        log.warning("scrape_repair_check_failed", category="movies", error=str(exc))
        needs_movie_repair = True
    try:
        needs_tvshow_repair = _needs_repair(staging / tvshows_dir_name, FileType.TVSHOW)
    except OSError as exc:
        log.warning("scrape_repair_check_failed", category="tvshows", error=str(exc))
        needs_tvshow_repair = True
    if not _has_unscraped_items(settings, config) and not needs_movie_repair and not needs_tvshow_repair:
        log.info("scrape_fast_skip")
        return StepReport(name="scrape")

    # Live provenance store held open for the scrape: when a scrape renames a tracked
    # folder to its canonical name, the orchestrator calls provenance.move_path so
    # current_path stays live for the dispatch record (review A/B). Fail-soft.
    prov_store = _open_provenance_store(config)
    scraper = Scraper(
        settings=settings,
        patterns=PATTERNS,
        dry_run=dry_run,
        interactive=interactive,
        config=config,
        event_bus=event_bus,
        registry=registry,
        journal=journal,
        # scrape-follow-id: force the followed series' TVDB id (anti-split) when a
        # staging show came from the wanted queue. None ⇒ free match (unchanged).
        follow_tvdb_resolver=_build_follow_tvdb_resolver(config),
        # #30 / ACC-05: force a followed MOVIE's TMDB id from the provenance registry.
        follow_movie_resolver=_build_provenance_movie_resolver(config),
        # A tie between same-titled candidates goes to the one the operator follows.
        followed_ids=_build_followed_ids(config),
        held_ids=_build_held_ids(config),
        provenance=prov_store.provenance if prov_store is not None else None,
        # F3 run-linkage: stamp the scraping run onto each item's provenance row.
        run_uid=current_run_uid(),
    )

    all_results: list[ScrapeResult] = []

    try:
        # Process movies
        if not tvshows_only:
            movies_dir = staging / movies_dir_name
            if movies_dir.exists():
                all_results.extend(scraper.process_movies(movies_dir))

        # Process TV shows
        if not movies_only:
            tvshows_dir = staging / tvshows_dir_name
            if tvshows_dir.exists():
                all_results.extend(scraper.process_tvshows(tvshows_dir))
    finally:
        if prov_store is not None:
            prov_store.close()

    # Written before anything is said of them: an event « queued for decision » tells a screen to read the question.
    _write_decisions(all_results, config, dry_run, decisions)

    # Emit per-folder progress events
    for r in all_results:
        _emit_scrape_events(r, event_bus)

    # Convert to StepReport
    return _build_scrape_report(all_results)


def _emit_scrape_events(r: ScrapeResult, event_bus: EventBus) -> None:
    """Emit one scraped folder's ``ItemProgressed`` events: ``started``, then its outcome.

    After :func:`_write_decisions`: a folder whose question could not be written is said failed, never queued.

    Args:
        r: The folder's scrape result.
        event_bus: The bus the events go to.
    """
    item_name = r.media_path.name
    event_bus.emit(ItemProgressed(step="scrape", item=item_name, status="started"))
    if r.question_unwritten:
        event_bus.emit(
            ItemProgressed(step="scrape", item=item_name, status="failed", details={"error": QUESTION_UNWRITTEN})
        )
    elif is_enqueued(r):
        # Every item that lands in the scrape-arbiter decision queue emits
        # a single ``queued_for_decision`` event, whatever its action
        # (``queued_for_decision`` for mid_band/ambiguous, or the additive
        # ``skipped_low_confidence`` for below_threshold). The WS badge and
        # the DESIGN §4 "emitted per enqueued item" contract both key on
        # this status — a below_threshold item must surface it too (F16).
        event_bus.emit(
            ItemProgressed(
                step="scrape",
                item=item_name,
                status="queued_for_decision",
                details={
                    "trigger": r.decision_trigger or "",
                    "confidence": r.match.confidence if r.match else 0.0,
                    "candidates_count": len(r.decision_candidates or []),
                },
            )
        )
    elif r.action in ("scraped", "artwork_recovered"):
        event_bus.emit(
            ItemProgressed(
                step="scrape",
                item=item_name,
                status="matched",
                details={
                    "action": r.action,
                    "provider": r.match.source if r.match else "",
                    "confidence": r.match.confidence if r.match else 0.0,
                },
            )
        )
    elif r.action == "skipped_low_confidence":
        # Not enqueued (defensive — after F11 every below_threshold item is
        # enqueued): a genuine unmatched skip with no decision row.
        event_bus.emit(
            ItemProgressed(
                step="scrape",
                item=item_name,
                status="skipped_low_confidence",
                details={
                    "provider": r.match.source if r.match else "",
                    "confidence": r.match.confidence if r.match else 0.0,
                },
            )
        )
    elif r.action in ("skipped_already_done", "skipped_no_category"):
        event_bus.emit(
            ItemProgressed(
                step="scrape",
                item=item_name,
                status="skipped",
                details={"action": r.action},
            )
        )
    elif r.action == "error":
        event_bus.emit(
            ItemProgressed(
                step="scrape",
                item=item_name,
                status="failed",
                details={"error": r.error or ""},
            )
        )


def _write_decisions(
    results: list[ScrapeResult],
    config: Config,
    dry_run: bool,
    decisions: "DecisionPort | None",
    *,
    reopen: bool = False,
) -> None:
    """Write the scraped folders a decision must settle to the scrape-arbiter queue.

    Args:
        results: The scrape results, in scrape order.
        config: Loaded config locating the app store (the decisions) and the acquire store.
        dry_run: A preview writes nothing.
        decisions: The decision queue's writer; ``None`` files nothing.
        reopen: A decision a person settled is asked again; never on the batch path.
    """
    # Enqueue ambiguous / mid-band / below-threshold items into the
    # scrape-arbiter decision queue so the operator can later resolve them
    # through the web UI (§5).  The DecisionWriter is fail-soft — a DB
    # failure never aborts the pipeline, it marks the result
    # ``question_unwritten`` and the tunnel stops on it.
    #
    # dry-run must NOT touch the DB (F47/F51): a preview classifies items
    # identically but the standing operator rule is "always --dry-run first",
    # so persisting rows / flipping pending→superseded during a preview would
    # mutate durable state before the operator approved the real run.
    if dry_run:
        log.debug("scrape_arbiter_skip_dry_run", reason="dry-run does not mutate the decision queue")
    elif decisions is None:
        log.debug("scrape_arbiter_skip_no_writer", reason="no decision writer was given")
    else:
        from personalscraper.core.event_bus import current_correlation_id
        from personalscraper.scraper.scraper import _parse_folder_name

        # Correlate every enqueued/refreshed row with the run that produced it
        # (DESIGN §3 run_uid contract, F08/F15). The pipeline binds the
        # correlation ContextVar to str(run_id); the row stores the hex form
        # to match ``pipeline_run.run_uid``.
        run_uid: str | None = None
        _corr = current_correlation_id.get()
        if _corr:
            try:
                run_uid = UUID(str(_corr)).hex
            except (ValueError, TypeError):
                run_uid = None

        writer = decisions
        # F2 (decisions-spine): mirror each 'awaiting' verdict onto the provenance spine
        # so the acquisition timeline shows the item needs resolution. ADVISORY — a fresh
        # store (apart from the scrape's own, which the batch has closed by now), path-keyed on
        # current_path, a no-op on an untracked manual item. Best-effort: a failure here
        # never affects the authoritative DecisionWriter.upsert.
        prov_resolution = _open_provenance_store(config)
        try:
            for r in results:
                if is_enqueued(r):
                    title, year = _parse_folder_name(r.media_path.name)
                    if r.media_type == "tvshow":
                        title = series_title(title)
                    candidates_json = (
                        json.dumps([_candidate_row(c) for c in r.decision_candidates])
                        if r.decision_candidates
                        else "[]"
                    )
                    decision_id = writer.upsert(
                        staging_path=r.media_path,
                        media_kind=r.media_type,
                        extracted_title=title,
                        extracted_year=year,
                        trigger=r.decision_trigger or "mid_band",
                        candidates_json=candidates_json,
                        run_uid=run_uid,
                        reopen=reopen,
                    )
                    if decision_id is None:
                        # Nobody will be asked: the folder is said failed, never awaiting an answer.
                        r.question_unwritten = True
                        continue
                    if prov_resolution is not None:
                        prov_resolution.provenance.set_resolution(
                            str(r.media_path),
                            state="awaiting",
                            resolved_at=int(time.time()),
                            decision_id=decision_id,
                            trigger=r.decision_trigger or "mid_band",
                        )
            writer.mark_superseded_orphans()
        finally:
            if prov_resolution is not None:
                prov_resolution.close()


@dataclass
class ScrapeContext:
    """What ``scrape_item`` needs around the folder it scrapes.

    Attributes:
        scraper: The scrape orchestrator (its registry, resolvers and provenance
            writer built by the caller, who also closes what it opened).
        config: Loaded config naming the staging categories, the library index
            and the acquire store.
        event_bus: The bus the folder's ``ItemProgressed`` events go to.
        dry_run: A preview: no decision is written.
        provenance: The live provenance writer, which a forced scrape's rename is moved in
            (:func:`scrape_item_forced`); ``None`` without an acquire store.
        decisions: The decision queue's writer, given by the composition root; ``None`` files no decision.
        reopens: The folder's decision, dismissed before, is asked again when the scrape needs one.
    """

    scraper: Scraper
    config: Config
    event_bus: EventBus
    dry_run: bool = False
    provenance: "StagingProvenanceWriter | None" = None
    decisions: "DecisionPort | None" = None
    reopens: bool = False


@contextmanager
def open_scrape_context(
    settings: Settings,
    config: Config,
    dry_run: bool = False,
    *,
    event_bus: EventBus,
    registry: "ProviderRegistry",
    journal: "DestructionPort",
    decisions: "DecisionPort | None" = None,
) -> "Iterator[ScrapeContext]":
    """Build the scraper :func:`scrape_item` runs in, as :func:`run_scrape` builds its own.

    The same orchestrator: the registry, the followed series' and films' id resolvers, the live
    provenance store (held open for the block, closed after) and the run's uid. Never
    interactive: a tunnel has no terminal.

    Args:
        settings: Pipeline configuration with the thresholds.
        config: Config for the staging, the classifier and the stores.
        dry_run: A preview: no file written, no decision.
        event_bus: The bus the scrape's events go to.
        registry: The provider registry of the boundary.
        journal: The destructive journal the scraper records each merge, removal and overwrite in.
        decisions: The decision queue's writer, given by the composition root.

    Yields:
        The scrape context, its provenance store open.
    """
    prov_store = _open_provenance_store(config)
    try:
        scraper = Scraper(
            settings=settings,
            patterns=PATTERNS,
            dry_run=dry_run,
            interactive=False,
            config=config,
            event_bus=event_bus,
            registry=registry,
            journal=journal,
            follow_tvdb_resolver=_build_follow_tvdb_resolver(config),
            follow_movie_resolver=_build_provenance_movie_resolver(config),
            followed_ids=_build_followed_ids(config),
            held_ids=_build_held_ids(config),
            provenance=prov_store.provenance if prov_store is not None else None,
            run_uid=current_run_uid(),
            filings=filed_records(config, prov_store),
        )
        yield ScrapeContext(
            scraper=scraper,
            config=config,
            event_bus=event_bus,
            dry_run=dry_run,
            provenance=prov_store.provenance if prov_store is not None else None,
            decisions=decisions,
        )
    finally:
        if prov_store is not None:
            prov_store.close()


def scrape_item(path: Path, ctx: ScrapeContext) -> ScrapeResult:
    """Scrape one staged medium: the scrape step's kernel for a tunnel.

    Scrapes the folder through the orchestrator's per-folder kernel (the one
    ``process_movies`` / ``process_tvshows`` loop over), then emits its
    ``ItemProgressed`` events and writes its decision when it needs one —
    what ``run_scrape`` does for every folder after its scrape.

    Args:
        path: The medium folder, directly under the movie or TV category.
        ctx: The scraper, config and bus it runs in.

    Returns:
        The folder's scrape result.

    Raises:
        SandboxGuardError: In a sandbox, the folder is outside the sandbox's marked,
            mounted roots. Nothing is touched.
        ValueError: ``path`` is not a medium of the movie or TV category.
    """
    # Sandbox guard (a no-op in prod): a tunnel bypasses run_scrape's, so the kernel judges its folder.
    assert_all_within_sandbox(ctx.config, path)
    staging = ctx.config.paths.staging_dir
    if path.parent == staging / folder_name(find_by_file_type(ctx.config, FileType.MOVIE)):
        result = ctx.scraper.scrape_movie_folder(path)
    elif path.parent == staging / folder_name(find_by_file_type(ctx.config, FileType.TVSHOW)):
        result = ctx.scraper.scrape_tvshow_folder(path)
    else:
        raise ValueError(f"not a staged movie or TV medium: {path}")
    _write_decisions([result], ctx.config, ctx.dry_run, ctx.decisions, reopen=ctx.reopens)
    _emit_scrape_events(result, ctx.event_bus)
    return result


def scrape_item_forced(
    path: Path, media_kind: str, provider: str, provider_id: int, ctx: ScrapeContext
) -> ScrapeResult:
    """Scrape one medium with the identity an operator chose: the tunnel path's resolve (K4b DESIGN § 2.10).

    The same forced write as ``scrape-resolve`` (``scrape_movie_forced`` / ``scrape_tvshow_forced``:
    folder and file renames, NFOs, artwork), with no match and no decision written — the decision is
    already resolved. It runs on a staged medium as on a filed one's library folder (« Corriger »,
    ruling O-11 A). The forced scrape does not move the provenance's ``current_path`` across its
    rename as the automatic one does: it is moved here, fail-soft.

    Args:
        path: The medium's folder.
        media_kind: ``movie`` or ``tvshow``.
        provider: ``tmdb`` or ``tvdb`` (a film is TMDB's).
        provider_id: The provider's id of the chosen medium.
        ctx: The scraper, config and bus it runs in.

    Returns:
        The folder's scrape result; ``action`` ``error`` with its ``error`` when the provider failed.

    Raises:
        SandboxGuardError: In a sandbox, the folder is outside the sandbox's marked, mounted roots.
            Nothing is touched.
    """
    assert_all_within_sandbox(ctx.config, path)
    if media_kind == "movie":
        result = ctx.scraper.scrape_movie_forced(path, provider_id)
    else:
        result = ctx.scraper.scrape_tvshow_forced(path, provider, provider_id)
    if ctx.provenance is not None and result.action != "error" and result.media_path != path:
        try:
            ctx.provenance.move_path(str(path), str(result.media_path))
        except Exception:  # advisory: the spine's path is caught up by its next scan
            log.warning("scrape_forced_provenance_move_failed", path=str(path), exc_info=True)
    _emit_scrape_events(result, ctx.event_bus)
    return result


def record_engine_decision(folder: Path, result: ScrapeResult, decisions: "DecisionPort") -> None:
    """Record a scrape's clean match as a decision the engine settled: the tunnel path only (ruling O-3 A).

    Only a match the scrape made now (``scraped`` with its match): a folder already scraped, or
    restored from the index, was identified by no match of this run. The batch path never calls it
    (:func:`_write_decisions` writes only what an operator must settle). Fail-soft, as the writer.

    Args:
        folder: The folder as it was scraped, before any rename (the decision's key).
        result: The scrape's result.
        decisions: The decision queue's writer, given by the composition root.
    """
    from personalscraper.scraper.decision_candidate import DecisionCandidate
    from personalscraper.scraper.scraper import _parse_folder_name

    match = result.match
    if result.action != "scraped" or match is None:
        return
    try:
        candidates = [
            DecisionCandidate.model_validate(
                {
                    "provider": match.source,
                    "provider_id": match.api_id,
                    "title": match.api_title,
                    "year": match.api_year,
                    "score": match.confidence,
                }
            ).model_dump()
        ]
    except ValueError:  # a provider the decisions do not name: the identity is kept, no candidate
        candidates = []
    title, year = _parse_folder_name(folder.name)
    if result.media_type == "tvshow":
        title = series_title(title)
    decisions.record_engine_match(
        folder, result.media_type, title, year, json.dumps(candidates), match.source, match.api_id, None
    )


def is_enqueued(r: ScrapeResult) -> bool:
    """Return ``True`` when *r* must be written to the scrape-arbiter queue.

    A result is enqueued iff a decision trigger was assigned (``below_threshold``
    / ``mid_band`` / ``ambiguous``) and the item was not recovered from the
    local DB.  This is the single source of truth shared by the per-item event
    emission, the ``DecisionWriter.upsert`` loop, and the ``StepReport`` count,
    so a below-threshold item with zero candidates (F11) is enqueued while a
    ``restored_from_db`` item (F10) is not.

    Args:
        r: The scrape result to classify.

    Returns:
        ``True`` when the item belongs in the decision queue.
    """
    return r.decision_trigger is not None and r.action != "restored_from_db"


def _build_scrape_report(results: list[ScrapeResult]) -> StepReport:
    """Build a StepReport from a list of ScrapeResult (scrape finalizer).

    Scrape's per-item ``ItemProgressed`` events are emitted separately in
    ``run_scrape`` (the enqueued/action partition differs from the counter
    partition below — a below-threshold item emits ``queued_for_decision`` yet
    counts as a skip+unmatched), so the report is built by direct construction
    rather than through the shared ``record`` reporter.

    Items with action ``skipped_low_confidence`` are counted separately
    in ``counts["unmatched"]`` so the caller can distinguish between
    intentional skips (already done, no category) and silent match
    failures that may indicate a scraper problem.

    Args:
        results: List of scrape results.

    Returns:
        StepReport with aggregated counts, reasons, and an ``unmatched``
        entry in ``counts`` when at least one item had no confident match.
    """
    success = 0
    skipped = 0
    unmatched = 0
    errors = 0
    unmatched_paths: list[str] = []
    reasons: list[StepReason] = []
    # Typed-payload accumulators (STEP_REPORT_CONTRACT: ScrapeDetails).
    payload = ScrapeDetails()

    for r in results:
        name = r.media_path.name
        if r.question_unwritten:
            errors += 1
            payload.failed.append((name, QUESTION_UNWRITTEN))
            reasons.append(StepReason(StepReasonCode.SCRAPE_FAILED, {"name": name, "cause": QUESTION_UNWRITTEN}))
            unmatched_paths.append(name)  # no match was applied: the cleaning's rename is undone, as for a queued one
        elif r.action == "scraped":
            success += 1
            payload.scraped.append(name)
            reasons.append(
                StepReason(
                    StepReasonCode.SCRAPE_SCRAPED,
                    {
                        "name": name,
                        "nfo": int(r.nfo_written),
                        "artwork": len(r.artwork_downloaded),
                        "episodes": r.episodes_renamed,
                    },
                )
            )
        elif r.action == "artwork_recovered":
            success += 1
            payload.scraped.append(name)
            reasons.append(
                StepReason(
                    StepReasonCode.SCRAPE_ARTWORK_RECOVERED, {"name": name, "artwork": len(r.artwork_downloaded)}
                )
            )
        elif r.action == "repaired":
            success += 1
            payload.scraped.append(name)
            reasons.append(StepReason(StepReasonCode.SCRAPE_REPAIRED, {"name": name}))
        elif r.action == "skipped_low_confidence":
            # Counted as both skipped (for backward compat) and unmatched
            # (distinct observable counter for diagnosis).
            skipped += 1
            unmatched += 1
            payload.skipped_low_confidence.append(name)
            reasons.append(StepReason(StepReasonCode.SCRAPE_UNMATCHED, {"name": name}))
            unmatched_paths.append(name)
        elif r.action == "queued_for_decision":
            reasons.append(StepReason(StepReasonCode.SCRAPE_QUEUED_FOR_DECISION, {"name": name}))
            unmatched_paths.append(name)
        elif r.action == "skipped_already_done":
            skipped += 1
            payload.existing_validated.append(name)
            reasons.append(StepReason(StepReasonCode.SCRAPE_ALREADY_DONE, {"name": name}))
        elif r.action.startswith("skipped"):
            skipped += 1
            reasons.append(
                StepReason(StepReasonCode.SCRAPE_NO_CATEGORY, {"name": name})
                if r.action == "skipped_no_category"
                else StepReason(StepReasonCode.SCRAPE_SKIPPED, {"name": name, "action": r.action})
            )
        elif r.action == "error":
            errors += 1
            payload.failed.append((name, r.error or ""))
            failure: dict[str, ReasonParam] = {"name": name}
            if error_class := getattr(r, "error_class", None):
                failure["errorClass"] = error_class
            code = getattr(r, "code", None) or StepReasonCode.SCRAPE_FAILED
            reasons.append(getattr(r, "refusal", None) or StepReason(code, failure))
        # A result's own warnings are no line of the report: their codes alone carry them there.
        reasons.extend(StepReason(w.code, {"name": name, **w.params}) for w in getattr(r, "reasons", []))

    payload.unmatched_paths = list(unmatched_paths)

    counts: dict[str, int] = {}
    if unmatched:
        counts["unmatched"] = unmatched
    # Count all items enqueued for operator decision — the same predicate the
    # enqueue loop uses (``is_enqueued``): mid_band/ambiguous items plus the
    # additive below_threshold tier, excluding restored-from-DB items. One
    # whose question could not be written waits for nobody: it is an error.
    queued = sum(1 for r in results if is_enqueued(r) and not r.question_unwritten)
    if queued:
        counts["queued_for_decision"] = queued

    return StepReport(
        name="scrape",
        success_count=success,
        skip_count=skipped,
        error_count=errors,
        reasons=reasons,
        counts=counts,
        unmatched_paths=unmatched_paths,
        details_payload=payload,  # type: ignore[arg-type]  # coerced to dict via StepReport.__post_init__
    )
