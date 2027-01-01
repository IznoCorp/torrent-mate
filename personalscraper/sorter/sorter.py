"""Main sorting orchestrator for the pipeline sort step.

Processes all items from a source directory (typically {ingest_dir}/), detects
their type, cleans their names, and moves them into the correct category
subdirectory ({movies_dir}/, {tvshows_dir}/, etc.) under a destination root.
Returns a list of SortResult for reporting and downstream pipeline steps.
"""

import os
import shutil
from collections.abc import Callable, Mapping
from functools import partial
from pathlib import Path
from types import MappingProxyType

from personalscraper.conf.models.config import Config
from personalscraper.conf.sandbox_guard import assert_all_within_sandbox
from personalscraper.conf.staging import folder_name
from personalscraper.core.destruction_port import DestructionPort
from personalscraper.core.event_bus import EventBus
from personalscraper.core.media_types import FileType
from personalscraper.dispatch._identity import replace_identity_conflict
from personalscraper.dispatch._whole import shorter_replace
from personalscraper.dispatch.crash_recovery import SORT_PARKED_PREFIX
from personalscraper.indexer.destructive_journal import FAILED_PREFIX, INTENT_PREFIX, OP_DELETE
from personalscraper.logger import get_logger
from personalscraper.models import SortResult
from personalscraper.naming_patterns import merge_landings_in
from personalscraper.pipeline_events import ItemProgressed
from personalscraper.reports.reasons import StepReasonCode
from personalscraper.sorter.cleaner import NameCleaner
from personalscraper.sorter.file_type import detect_dir_type, detect_file_type
from personalscraper.sorter.strategies import (
    DefaultStrategy,
    MovieStrategy,
    SortingStrategy,
    TVShowStrategy,
)

log = get_logger("sorter")

#: The types the name markers decide between, the only ones a grab's kind may correct.
_VIDEO_TYPES = frozenset({FileType.MOVIE, FileType.TVSHOW})

#: The actor of the sort's destructive journal rows.
_JOURNAL_ACTOR = "sort"

#: The message of a replace refused because the identity of the staged film is not proven (the reason is logged).
REPLACE_UNPROVEN = "already exists at destination, identity not proven"
REPLACE_MERGE_LANDING = "Already exists at destination, holds a merge landing to check by hand"
REPLACE_UNLISTED = "Already exists at destination, cannot be listed, what it holds is unknown"

#: The message of a move its ``admit`` refused: the destination is not the one the caller holds.
DESTINATION_REFUSED = "destination refused: not the folder held"

#: The code of each triage reason a name is left alone for (``triage_skip_reason``).
_TRIAGE_SKIP_CODES = {
    "seed_pure": StepReasonCode.SORT_SEED_PURE,
    "not_own": StepReasonCode.SORT_NOT_OWN,
    "seed_only": StepReasonCode.SORT_SEED_ONLY,
    "ratio": StepReasonCode.SORT_RATIO,
}


def _get_strategy(file_type: FileType) -> SortingStrategy:
    """Return the appropriate strategy for a file type.

    Args:
        file_type: The detected media type.

    Returns:
        A SortingStrategy instance for the given type.
    """
    if file_type == FileType.MOVIE:
        return MovieStrategy()
    if file_type == FileType.TVSHOW:
        return TVShowStrategy()
    return DefaultStrategy(file_type)


class Sorter:
    """Main sorting orchestrator.

    Processes all items from a source directory, detecting their type,
    cleaning names, and sorting them into subdirectories under a
    destination root.

    Attributes:
        cleaner: NameCleaner instance for filename parsing.
        dry_run: If True, log actions without moving files.
        config: Loaded Config for staging_dirs and path resolution.
        destruction: The destructive journal a replace's removal of the old staged film is traced in.
    """

    def __init__(
        self,
        config: Config,
        cleaner: NameCleaner | None = None,
        dry_run: bool = False,
        *,
        destruction: DestructionPort | None = None,
        other_work: Callable[[Path, Path], str | None] | None = None,
    ) -> None:
        """Initialize the sorter.

        Args:
            config: Loaded Config instance (required) for staging_dirs lookup.
            cleaner: NameCleaner instance. Created if not provided.
            dry_run: If True, simulate moves without actually moving.
            destruction: The destructive journal: a replace's removal of the old film is recorded intent
                first, then closed. ``None`` records nothing.
            other_work: Tells, for an item and a staged folder, whether they were grabbed for two works or for one
                (:func:`~personalscraper.sorter.run.provenance_other_work`); ``None`` leaves the names to say it.
        """
        self.config = config
        self.cleaner = cleaner or NameCleaner()
        self.dry_run = dry_run
        self._destruction = destruction
        self._other_work = other_work

    def process(
        self,
        source_dir: Path,
        dest_root: Path | None = None,
        *,
        skip_names: Mapping[str, str] = MappingProxyType({}),
        bus: EventBus,
        type_hint: Callable[[Path], FileType | None] | None = None,
    ) -> list[SortResult]:
        """Sort all items from source_dir into type subdirectories under dest_root.

        Iterates over direct children of source_dir (files and directories),
        skipping known sorted directories and hidden files. skip_dirs is derived
        from self.config.staging_dirs to stay in sync with config.json5.
        Each item is processed independently — errors on one item don't stop
        processing of others.

        F8 real lifecycle: an ``ItemProgressed(status="started")`` is emitted on
        *bus* for each item BEFORE that item's work runs (the ``sort_item`` move
        or the triage skip). The terminal ``ItemProgressed`` + report counters
        are recorded by ``run_sort`` from the returned results.

        Args:
            source_dir: Directory to scan for unsorted items (e.g. {ingest_dir}/).
            dest_root: Root directory for category subdirectories
                ({movies_dir}/, {tvshows_dir}/, etc.). Defaults to source_dir
                for backward compat.
            skip_names: Item name -> triage skip reason (``seed_pure`` unscoped;
                ``not_own`` or ``seed_only`` under a scope) for the names to
                genuinely exclude from sorting (triage guard). Any direct child
                whose ``name`` is a key is never passed to ``sort_item`` — it is
                reported as a ``skipped`` SortResult carrying its reason as
                ``message`` and left untouched in the source directory. Default
                empty mapping = byte-identical behavior for callers that do not
                opt into the guard.
            bus: Required in-process EventBus. Each processed item emits its
                ``started`` event here before its work executes.
            type_hint: Optional lookup of the type an item is KNOWN to be (the kind
                its grab recorded). A non-None answer is filed as is, over the name
                heuristics; ``None`` (or no lookup) leaves the detection to decide.

        Returns:
            List of SortResult for each processed item.
        """
        if dest_root is None:
            dest_root = source_dir

        results: list[SortResult] = []

        if not source_dir.exists():
            log.warning("sort_source_missing", source=str(source_dir))
            return results

        # Sort the items list to get deterministic ordering
        items = sorted(source_dir.iterdir(), key=lambda p: p.name)

        # Derive skip_dirs from staging_dirs entries so that the set stays in
        # sync with config.json5 without any hardcoding.
        skip_dirs = frozenset(folder_name(entry) for entry in self.config.staging_dirs)

        for item in items:
            # Skip sorted directories and hidden files
            if item.name in skip_dirs or item.name.startswith("."):
                continue
            # Real "started" lifecycle: emit before the item's work (F8).
            bus.emit(ItemProgressed(step="sort", item=item.name, status="started"))
            # Seed-pure guard: genuinely exclude opted-in names. sort_item is
            # never called, so the item is not moved — it is reported as a
            # skipped result and left in the source directory for seeding.
            if item.name in skip_names:
                reason = skip_names[item.name]
                log.info("sort.seed_pure_skipped", name=item.name, reason=reason)
                results.append(
                    SortResult(
                        source=item,
                        destination=item,
                        media_type="",
                        title=item.name,
                        year=None,
                        season=None,
                        episode=None,
                        status="skipped",
                        message=reason,
                        code=_TRIAGE_SKIP_CODES.get(reason),
                    )
                )
                continue
            known_type = type_hint(item) if type_hint is not None else None
            if known_type is None:
                result = self.sort_item(item, dest_root)
            else:
                result = self.sort_item(item, dest_root, known_type=known_type)
            results.append(result)

        return results

    def sort_item(
        self,
        item: Path,
        dest_root: Path,
        *,
        known_type: FileType | None = None,
        admit: Callable[[Path], bool] | None = None,
    ) -> SortResult:
        """Sort a single file or directory.

        Detects type, determines destination via strategy, then moves
        the item (or logs in dry-run mode).

        Args:
            item: Path to the file or directory to sort.
            dest_root: Root directory where category subdirectories live.
            known_type: The type the item is known to be (its grab's kind). When given
                and the detection reads a movie or a show, it is filed as that type; a
                disagreement is logged, since it is the name that was wrong. A type read
                from the extension (app, ebook, audio, other) stands.
            admit: Judges the destination the strategy chose, before anything moves: ``False``
                refuses the move (``skipped``, :data:`DESTINATION_REFUSED`). A tunnel's sort passes
                one, so the item lands only in the media folder whose lock it holds.

        Returns:
            SortResult with source, destination, type, and status.
        """
        try:
            # Detect type
            if item.is_dir():
                file_type = detect_dir_type(item)
            else:
                file_type = detect_file_type(item)
            # The grab kind only settles movie against show, the call the name markers
            # make: a type read from the extension (an installer, a book) stands.
            if known_type is not None and file_type in _VIDEO_TYPES and known_type != file_type:
                log.info(
                    "sort_type_from_provenance",
                    source=str(item),
                    detected=file_type.value,
                    known=known_type.value,
                )
                file_type = known_type
            return self._place_item(item, dest_root, file_type, admit=admit)
        except Exception as exc:
            log.error("sort_item_error", source=str(item), exc_info=True, error=str(exc))
            return SortResult(
                source=item,
                destination=Path(),
                media_type="unknown",
                title=item.name,
                year=None,
                season=None,
                episode=None,
                status="error",
                message=str(exc),
                code=StepReasonCode.SORT_FAILED,
                error_class=type(exc).__name__,
            )

    def reclass_item(self, item: Path, dest_root: Path, file_type: FileType) -> SortResult:
        """Place *item* into the category for an OPERATOR-CHOSEN *file_type*.

        Rescues an item the sort mis-typed into 098-AUTRES: the operator picks the
        real type (movie/tvshow) and the item is placed exactly as a normal sort
        would — cleaned to ``Title (Year)`` for movies — so it later scrapes and
        dispatches under the right name (dispatch derives the on-disk folder from the
        *staging* folder name, so a raw release name must not survive the move).
        Reuses :meth:`_place_item`, so there is one move implementation, never a
        parallel one.

        Args:
            item: The staging folder to reclass (currently under 098-AUTRES).
            dest_root: The staging root under which the category dirs live.
            file_type: The operator-chosen type (``FileType.MOVIE`` / ``TVSHOW``).

        Returns:
            A :class:`SortResult` describing the move (``status='moved'`` on success,
            or ``'error'`` when the move fails).
        """
        try:
            return self._place_item(item, dest_root, file_type)
        except Exception as exc:
            log.error("reclass_item_error", source=str(item), exc_info=True, error=str(exc))
            return SortResult(
                source=item,
                destination=Path(),
                media_type="unknown",
                title=item.name,
                year=None,
                season=None,
                episode=None,
                status="error",
                message=str(exc),
                code=StepReasonCode.SORT_FAILED,
                error_class=type(exc).__name__,
            )

    def _replace(self, item: Path, dest_path: Path) -> None:
        """Replace the staged film at *dest_path* by *item*, crash-safe: park the old, move the new, remove the old.

        The old film is parked beside it as ``.tmp_sort_old_<name>`` (:data:`SORT_PARKED_PREFIX`), a hidden
        name every staging reader skips. A move that fails puts it back when its place is free; when the move
        left a partial folder there, the old film stays parked and the crash-recovery sweep reports it, so
        neither copy is ever deleted. The removal of the parked film runs after the move succeeded, and its
        failure leaves it parked: the film is in place, the sort is done.

        Args:
            item: The proven-identical folder to move into place.
            dest_path: The staged film folder it replaces.

        Raises:
            OSError: The old film could not be parked, or the move failed (the old film is then back in
                place, or left parked beside a partial destination).
        """
        backup = dest_path.parent / f"{SORT_PARKED_PREFIX}{dest_path.name}"
        os.rename(dest_path, backup)
        try:
            shutil.move(str(item), str(dest_path))
        except OSError:
            if not dest_path.exists():
                os.rename(backup, dest_path)
            else:
                log.error("sort_replace_backup_left", backup=str(backup), dest=str(dest_path))
            raise
        self._remove_backup(backup, dest_path.name)

    def _remove_backup(self, backup: Path, name: str) -> None:
        """Remove the parked old film once the new one is in place, journaled intent first.

        Args:
            backup: The parked old film.
            name: The film folder's name, for the journal.
        """
        detail = f"replaced staged film {name}"
        if self._destruction is not None:
            self._destruction.record(op=OP_DELETE, path=backup, actor=_JOURNAL_ACTOR, detail=f"{INTENT_PREFIX}{detail}")
        try:
            shutil.rmtree(backup)
        except OSError as exc:
            # The new film is in place: the sort succeeded. What is left of the old one is reported
            # by the next crash-recovery sweep (``old_tmp_left``).
            log.error("sort_replace_backup_removal_failed", backup=str(backup), error=str(exc))
            if self._destruction is not None:
                self._destruction.record(
                    op=OP_DELETE, path=backup, actor=_JOURNAL_ACTOR, detail=f"{FAILED_PREFIX}{detail}"
                )
            return
        if self._destruction is not None:
            self._destruction.record(op=OP_DELETE, path=backup, actor=_JOURNAL_ACTOR, detail=detail)

    def _place_item(
        self, item: Path, dest_root: Path, file_type: FileType, *, admit: Callable[[Path], bool] | None = None
    ) -> SortResult:
        """Compute the destination for *file_type* and move *item* there.

        The shared core of :meth:`sort_item` (detected type) and :meth:`reclass_item`
        (operator-forced type). Raises on an I/O error; callers wrap it to return an
        ``error`` :class:`SortResult`.

        Args:
            item: The file or directory to place.
            dest_root: Root directory where category subdirectories live.
            file_type: The resolved media type deciding the destination category.
            admit: Judges the final destination before anything moves; ``False`` refuses the move.

        Returns:
            A :class:`SortResult` (``moved`` / ``skipped`` / ``dry-run``).

        Raises:
            SandboxGuardError: In a sandbox, *item* or its destination is outside
                the sandbox's marked, mounted roots. Nothing is moved or replaced.
        """
        # Get destination via strategy
        strategy = _get_strategy(file_type)
        other_work = None if self._other_work is None else partial(self._other_work, item)
        dest_dir = strategy.get_destination(item.name, dest_root, self.cleaner, self.config, other_work=other_work)

        # Extract metadata for the SortResult
        title = self.cleaner.clean(item.name)
        year = self.cleaner.extract_year(item.name)
        season, episode = self.cleaner.extract_season_episode(item.name)

        # Compute final destination path
        if file_type == FileType.MOVIE and item.is_dir():
            # Directory movies: move the whole dir into {movies_dir}/
            dest_path = dest_dir
        else:
            # Files, TV shows, and all other types go INTO the target dir
            dest_path = dest_dir / item.name

        if admit is not None and not admit(dest_path):
            # Judged on the strategy's own answer, after its fuzzy match of the existing folders.
            log.warning("sort_item_destination_refused", source=str(item), dest=str(dest_path))
            return SortResult(
                source=item,
                destination=dest_path,
                media_type=file_type.value,
                title=title,
                year=year,
                season=season,
                episode=episode,
                status="skipped",
                message=DESTINATION_REFUSED,
                code=StepReasonCode.SORT_DESTINATION_REFUSED,
            )

        # Movie dirs replace existing; everything else skips
        is_movie_dir_replace = item.is_dir() and file_type == FileType.MOVIE and dest_path.exists()
        if dest_path.exists() and not is_movie_dir_replace:
            log.warning("sort_item_exists", dest=str(dest_path))
            return SortResult(
                source=item,
                destination=dest_path,
                media_type=file_type.value,
                title=title,
                year=year,
                season=season,
                episode=episode,
                status="skipped",
                message="Already exists at destination",
                code=StepReasonCode.SORT_ALREADY_EXISTS,
            )

        if is_movie_dir_replace:
            # A staged film may be the only copy of a download: it is replaced only when both folders'
            # provider ids are read and equal, the dispatch guard's own readers (§7), never on a name, and
            # only by a film as whole as it: the filing's own reading too.
            unproven = replace_identity_conflict(item, dest_path) or shorter_replace(item, dest_path)
            if unproven is not None:
                log.warning("sort_replace_refused", source=str(item), dest=str(dest_path), reason=unproven)
                return SortResult(
                    source=item,
                    destination=dest_path,
                    media_type=file_type.value,
                    title=title,
                    year=year,
                    season=season,
                    episode=episode,
                    status="skipped",
                    message=REPLACE_UNPROVEN,
                    code=StepReasonCode.SORT_ALREADY_EXISTS,
                )

        landings = merge_landings_in(dest_path) if is_movie_dir_replace else []
        if landings != []:
            # A landing an interrupted merge left may hold the only copy: the folder holding it is never replaced
            # whole, nor one that cannot be listed, each said with its own reason (wave 3, W3).
            if landings is None:
                log.warning("sort_replace_unlisted", source=str(item), dest=str(dest_path))
            else:
                log.warning("sort_replace_merge_landing", source=str(item), dest=str(dest_path), landings=landings)
            return SortResult(
                source=item,
                destination=dest_path,
                media_type=file_type.value,
                title=title,
                year=year,
                season=season,
                episode=episode,
                status="skipped",
                message=REPLACE_UNLISTED if landings is None else REPLACE_MERGE_LANDING,
                code=(
                    StepReasonCode.SORT_FOLDER_UNLISTED if landings is None else StepReasonCode.SORT_MERGE_LANDING_KEPT
                ),
            )

        if self.dry_run:
            action = "replace" if is_movie_dir_replace else "move"
            log.info("sort_dry_run", action=action, source=str(item), dest=str(dest_path))
            return SortResult(
                source=item,
                destination=dest_path,
                media_type=file_type.value,
                title=title,
                year=year,
                season=season,
                episode=episode,
                status="dry-run",
                message=None,
            )

        # Sandbox guard (a no-op in prod): a move or a replace stays inside the sandbox's own roots.
        assert_all_within_sandbox(self.config, item, dest_path)
        dest_path.parent.mkdir(parents=True, exist_ok=True)

        if is_movie_dir_replace:
            self._replace(item, dest_path)
        else:
            shutil.move(str(item), str(dest_path))

        log.info("sort_item_moved", source=str(item), dest=str(dest_path))
        return SortResult(
            source=item,
            destination=dest_path,
            media_type=file_type.value,
            title=title,
            year=year,
            season=season,
            episode=episode,
            status="moved",
            message=None,
        )
