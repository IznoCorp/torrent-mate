"""Library media-item validation checks — standalone verify module.

Wraps :class:`verify.checker.MediaChecker` and the registry ``apply_fixes``
helper to produce per-item validation results. Kept standalone (NOT inlined
into ``checker.py``) to respect the 1000-LOC hard ceiling on that module and to
enable future registration in the Check plugin system.

Checks NFO, artwork, naming, structure conformity on storage disks.
Supports --fix mode for local corrections (empty dirs, NTFS names, dir naming).
Distinction with enforce: enforce = staging (``paths.staging_dir``),
validate = library (configured storage disks).

``validate_library`` accepts a ``Config`` object and resolves folder names
from ``config.category(id).folder_name``. TV detection uses ``TV_CATEGORY_IDS``.

Dataclasses ``ValidationItem`` and ``LibraryValidationResult`` live here
(DESIGN §4.6 — verify is the producer/consumer).

Moved from the legacy library validator module during lib-fold Phase 5.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from personalscraper.conf.models.config import Config
    from personalscraper.core.destruction_port import DestructionPort

import personalscraper.verify.checks  # noqa: F401 — trigger plugin registration
from personalscraper.conf.ids import TV_CATEGORY_IDS
from personalscraper.core.sqlite._fs_probe import is_mounted
from personalscraper.core.unread import Unread, UnreadReason
from personalscraper.indexer.destructive_journal import OP_DELETE, OP_MOVE
from personalscraper.indexer.repos import item_repo
from personalscraper.logger import get_logger
from personalscraper.naming_patterns import NamingPatterns
from personalscraper.nfo_utils import parse_title_year
from personalscraper.text_utils import sanitize_filename
from personalscraper.verify.checker import MediaChecker
from personalscraper.verify.checks.base import (
    CheckContext,
    CheckResult,
    CheckStage,
    FixAction,
    IndexableCheck,
    IndexContext,
    Severity,
)
from personalscraper.verify.checks.registry import apply_fixes, registry

log = get_logger("library.validator")

# Module-level single source of truth for the library fix policy (mirrors
# ``_VERIFY_FIX_POLICY`` in verifier.py). The library validator fixes the full
# structural triplet, unlike verify which is limited to ``dir_naming``.
_LIBRARY_FIX_POLICY = frozenset({"dir_naming", "no_empty_dirs", "ntfs_safe_names"})


# --- Validation models ---

_VALID_VALIDATION_STATUSES = {"valid", "fixed", "issues"}


@dataclass
class ValidationItem:
    """Validation result for a single library item.

    Attributes:
        path: Absolute path to media directory (str for JSON).
        disk: Disk name.
        category: Category name.
        media_type: "movie" or "tvshow".
        title: Media title.
        year: Release year.
        status: "valid", "fixed", or "issues" (has quality problems).
        errors: List of error check names that failed.
        warnings: List of warning check names that failed.
        fixes_applied: List of fixes that were applied (if --fix --apply).
    """

    path: str
    disk: str
    category: str
    media_type: str
    title: str
    year: int | None
    status: str
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    fixes_applied: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        """Enforce status/errors/fixes_applied consistency."""
        if self.status not in _VALID_VALIDATION_STATUSES:
            raise ValueError(f"status must be one of {_VALID_VALIDATION_STATUSES}, got '{self.status}'")
        if self.status == "fixed" and not self.fixes_applied:
            raise ValueError("status='fixed' requires non-empty fixes_applied")
        if self.status == "valid" and (self.errors or self.fixes_applied):
            raise ValueError("status='valid' must have empty errors and fixes_applied")
        if self.status == "issues" and not (self.errors or self.warnings):
            raise ValueError("status='issues' requires non-empty errors or warnings")


@dataclass
class Correction:
    """What a run corrected in one medium's folder, or would correct when it applies nothing.

    Attributes:
        title: The medium, as its folder names it before the run.
        year: Its year, when the folder says one.
        removed: The empty folders taken out, each by its path inside the medium's.
        renamed: The folder or files renamed, each its name before and after.
    """

    title: str
    year: int | None
    removed: list[str] = field(default_factory=list)
    renamed: list[tuple[str, str]] = field(default_factory=list)

    def add(self, check: str, actions: list[FixAction], media_dir: Path) -> None:
        """Take in what one check's fix did.

        Args:
            check: The check.
            actions: What its fix did, or would do.
            media_dir: The medium's folder as the fix met it.
        """
        for action in actions:
            if check == "no_empty_dirs":
                self.removed.append(str(action.old_path.relative_to(media_dir)))
            else:
                # A file's trial names no new path: its safe name is the one the rename gives it.
                new = action.new_path.name if action.new_path else sanitize_filename(action.old_path.name)
                self.renamed.append((action.old_path.name, new))


@dataclass
class LibraryValidationResult:
    """Top-level container for library_validation.json."""

    validated_at: str
    disk_filter: str | None
    category_filter: str | None
    total_items: int
    valid_count: int
    fixed_count: int
    issues_count: int
    items: list[ValidationItem] = field(default_factory=list)


def _classify_results(
    checks: list[CheckResult],
) -> tuple[list[str], list[str]]:
    """Split check results into errors and warnings.

    Args:
        checks: List of CheckResult from MediaChecker.

    Returns:
        Tuple of (error names, warning names) for failed checks.
    """
    errors = [c.name for c in checks if not c.passed and c.severity == Severity.ERROR]
    warnings = [c.name for c in checks if not c.passed and c.severity == Severity.WARNING]
    return errors, warnings


def validate_from_index(
    conn: sqlite3.Connection,
    disk_filter: str | None = None,
    category_filter: str | None = None,
    only: frozenset[str] | None = None,
) -> LibraryValidationResult:
    """Cheap validate path that reads NFO + artwork status from the indexer DB.

    Skips every filesystem walk: each ``media_item`` row already carries
    ``nfo_status`` (from the enrich pass NFO presence check) and
    ``artwork_json`` (from the enrich pass artwork inventory). This mode
    surfaces missing / invalid NFO and missing poster + landscape, and
    nothing else.

    Trade-offs vs :func:`validate_library` (the FS-direct path):

    - **Misses structural issues** — ``no_empty_dirs``, ``ntfs_safe_names``,
      ``dir_naming``, ``video_present``, ``not_sample``, ``streamdetails``,
      ``season_structure``, ``season_posters`` checks all need the actual
      filesystem and are not run here.
    - **Stale data risk** — if files moved on disk since the last enrich
      pass, the index still reports the old state. Run
      ``library-index --mode enrich`` first to refresh.
    - **No ``--fix`` support** — fixes act on the filesystem; a fast
      pre-screen has no business mutating disks.

    Use as a quick health check between full validates, or to drive
    follow-up scoping for ``library-rescrape``.

    Args:
        conn: Open SQLite connection on the indexer DB.
        disk_filter: Restrict to items on a specific disk (matches
            ``item_attribute.dispatch_disk``).
        category_filter: Restrict to a single ``media_item.category_id``.
        only: Optional allow-set of check names restricting the run to the
            named DISPATCH-stage checks. ``None`` (default) runs every
            indexable check — byte-identical to the pre-filter behavior.

    Returns:
        :class:`LibraryValidationResult` populated from the index.
    """
    start = datetime.now(tz=UTC).isoformat()
    conn.row_factory = sqlite3.Row

    rows = conn.execute(
        f"""
        SELECT mi.id, mi.kind, {item_repo.shown_title_sql("mi")} AS title,
               {item_repo.shown_year_sql("mi")} AS year, mi.category_id,
               mi.nfo_status, mi.artwork_json,
               ia_disk.value AS disk_label,
               ia_path.value AS dispatch_path
          FROM media_item mi
     LEFT JOIN item_attribute ia_disk
            ON ia_disk.item_id = mi.id AND ia_disk.key = 'dispatch_disk'
     LEFT JOIN item_attribute ia_path
            ON ia_path.item_id = mi.id AND ia_path.key = 'dispatch_path'
      ORDER BY mi.title_sort, mi.id
        """  # noqa: S608 — a fixed expression, no input in it
    ).fetchall()

    items: list[ValidationItem] = []
    valid_count = 0
    issues_count = 0

    for row in rows:
        if disk_filter is not None and row["disk_label"] != disk_filter:
            continue
        if category_filter is not None and row["category_id"] != category_filter:
            continue

        media_type = "tvshow" if row["kind"] == "show" else "movie"

        errors: list[str] = []
        warnings: list[str] = []

        ictx = IndexContext(row=row, media_type=media_type, category=row["category_id"])
        for check in registry.checks_for_filtered(CheckStage.DISPATCH, media_type, only):
            if not isinstance(check, IndexableCheck):
                continue
            results = check.from_index(row, ictx)
            if results is None:
                continue
            for r in results:
                if not r.passed:
                    if r.severity.value == "error":
                        errors.append(r.name)
                    else:
                        warnings.append(r.name)

        if errors or warnings:
            status = "issues"
            issues_count += 1
        else:
            status = "valid"
            valid_count += 1

        items.append(
            ValidationItem(
                path=str(row["dispatch_path"] or ""),
                disk=str(row["disk_label"] or ""),
                category=row["category_id"],
                media_type=media_type,
                title=row["title"],
                year=row["year"],
                status=status,
                errors=errors,
                warnings=warnings,
            )
        )

    conn.row_factory = None

    return LibraryValidationResult(
        validated_at=start,
        disk_filter=disk_filter,
        category_filter=category_filter,
        total_items=len(items),
        valid_count=valid_count,
        fixed_count=0,
        issues_count=issues_count,
        items=items,
    )


def validate_library(
    config: Config,
    disk_filter: str | None = None,
    category_filter: str | None = None,
    fix: bool = False,
    apply: bool = False,
    only: frozenset[str] | None = None,
    deletions: list[str] | None = None,
    corrections: list[Correction] | None = None,
    unread: list[Unread] | None = None,
    run_uid: str | None = None,
    journal: DestructionPort | None = None,
    tried: dict[str, set[str]] | None = None,
) -> LibraryValidationResult:
    """Validate all library items on storage disks.

    Iterates ``config.disks``, resolves folder names from
    ``config.category(id).folder_name``, and validates media directories.
    TV detection uses ``TV_CATEGORY_IDS`` from ``conf/ids``.

    Args:
        config: Config with disk and category definitions.
        disk_filter: Only validate this disk (by disk.id). None = all.
        category_filter: Only validate this category_id. None = all.
        fix: If True, attempt to fix locally fixable issues.
        apply: If True (with fix), actually execute fixes. False = dry-run.
        only: Optional allow-set of check names restricting the run to the
            named DISPATCH-stage checks. ``None`` (default) runs every check —
            byte-identical to the pre-filter behavior.
        deletions: When given, receives the folders the ``no_empty_dirs`` fix removes — those it
            would remove unless the run fixes and applies, with or without ``fix``.
        corrections: When given, receives what the fixes did to each medium, or would do unless the run fixes
            and applies, with or without ``fix``; a medium left with another defect is among them.
        unread: When given, receives the disks and folders the walk could not read.
        run_uid: The ``pipeline_run`` uid of the run that asked the fixes, written on every journal
            row so a row can be tied to its run; ``None`` outside a run (a command typed by hand).
        journal: The destructive journal, given by the composition root, that an applied fix is recorded in;
            ``None`` only for a report that applies nothing.
        tried: When given, receives, by folder, the faults a run that fixes without applying leaves out of the
            result as if fixed: nothing was changed, so they still stand.

    Returns:
        LibraryValidationResult with per-item validation status.

    Raises:
        ValueError: *fix* and *apply* without a *journal*: a deletion or a rename must leave its trace.
    """
    if fix and apply and journal is None:
        raise ValueError("an applied fix is journalled: it needs the destructive journal")
    from personalscraper.indexer.scanner._modes._item_stage import _category_dirs_on_disk

    patterns = NamingPatterns()
    checker = MediaChecker(patterns, config)
    items: list[ValidationItem] = []
    valid_count = 0
    fixed_count = 0
    issues_count = 0
    start = datetime.now(tz=UTC).isoformat()

    unread = [] if unread is None else unread

    for disk in config.disks:
        if disk_filter and disk.id != disk_filter:
            continue
        if not is_mounted(disk.path):
            log.warning("library_validate_disk_not_mounted", disk=disk.id, path=str(disk.path))
            unread.append(Unread(disk.id, UnreadReason.DISK_NOT_MOUNTED))
            continue

        # A disk's ``categories`` gate where NEW media go, not what exists on it: walk
        # every video category folder present, as the scan does.
        try:
            category_dirs = _category_dirs_on_disk(config, disk)
        except OSError as exc:
            log.warning("library_validate_fs_error", path=str(disk.path), error=str(exc))
            unread.append(Unread(str(disk.path), UnreadReason.FOLDER))
            continue
        for category_id, category_dir in category_dirs:
            if category_filter and category_id != category_filter:
                continue

            is_series = category_id in TV_CATEGORY_IDS

            try:
                media_dirs = sorted(category_dir.iterdir())
            except OSError as exc:
                log.warning("library_validate_fs_error", media_dir=str(category_dir), exc_info=True, error=str(exc))
                unread.append(Unread(str(category_dir), UnreadReason.FOLDER))
                continue

            for media_dir in media_dirs:
                if not media_dir.is_dir() or media_dir.name.startswith("."):
                    continue

                title, year = parse_title_year(media_dir.name)

                try:
                    if is_series:
                        checks = checker.check_tvshow(media_dir, only)
                    else:
                        checks = checker.check_movie(media_dir, only)
                except OSError as exc:
                    log.warning("library_validate_fs_error", media_dir=str(media_dir), exc_info=True, error=str(exc))
                    unread.append(Unread(str(media_dir), UnreadReason.FOLDER))
                    items.append(
                        ValidationItem(
                            path=str(media_dir),
                            disk=disk.id,
                            category=category_id,
                            media_type="tvshow" if is_series else "movie",
                            title=title,
                            year=year,
                            status="issues",
                            errors=[f"os_error: {exc}"],
                        )
                    )
                    issues_count += 1
                    continue

                errors, warnings = _classify_results(checks)
                fixes_applied: list[str] = []
                fixed_error_names: set[str] = set()

                # --- Apply fixes if requested ---
                # Replaces the three legacy manual fix blocks (dir_naming, plus
                # the empty-dir and NTFS-name helpers) with apply_fixes()
                # governed by _LIBRARY_FIX_POLICY. Fixes run per failed check so
                # we can bind each FixAction back to its originating check name
                # for the remaining_errors filter (legacy used check NAMES).
                correction = Correction(title=title, year=year)
                if errors and (fix or deletions is not None or corrections is not None):
                    ctx = CheckContext(
                        media_dir=media_dir,
                        media_type="tvshow" if is_series else "movie",
                        stage=CheckStage.DISPATCH,
                        config=config,
                        patterns=patterns,
                        dry_run=not (fix and apply),
                    )
                    # Isolate the fix loop per-item: an unexpected OSError while
                    # applying a fix (e.g. a rename racing a concurrent mount
                    # unmount) must NOT abort the whole disk scan. Mirror the
                    # read-path ``except OSError`` posture and verify_all_*'s
                    # per-item isolation — record whatever fixes already landed,
                    # mark the item ``issues`` with a ``fix_error`` tag, and move
                    # on to the next media dir.
                    try:
                        for c in checks:
                            if c.passed or not c.fixable or c.name not in _LIBRARY_FIX_POLICY:
                                continue
                            # Without ``fix`` the report still names what the fixes would do, by their own
                            # selection: the context is then a dry run, and nothing moves.
                            met = ctx.media_dir
                            actions = apply_fixes(ctx, [c], _LIBRARY_FIX_POLICY)
                            correction.add(c.name, actions, met)
                            if deletions is not None and c.name == "no_empty_dirs":
                                deletions.extend(str(a.old_path) for a in actions)
                            if not fix or not actions:
                                continue
                            fixes_applied.extend(a.description for a in actions)
                            if apply and c.name == "no_empty_dirs":
                                assert journal is not None  # checked at entry: an applied fix is journalled
                                for a in actions:
                                    journal.record(
                                        op=OP_DELETE,
                                        path=a.old_path,
                                        actor="maintenance",
                                        detail="library-validate: empty folder removed",
                                        run_uid=run_uid,
                                    )
                            # The other two fixes rename; a rename left undone yields no action.
                            elif apply:
                                assert journal is not None  # checked at entry
                                for a in actions:
                                    journal.record(
                                        op=OP_MOVE,
                                        path=a.old_path,
                                        actor="maintenance",
                                        detail=f"library-validate: {a.old_path} -> {a.new_path}",
                                        run_uid=run_uid,
                                    )
                            # A name is "fixed" only when its check produced ≥1 action
                            # (mirrors the legacy ``if empty_fixes:`` / per-action guards).
                            fixed_error_names.add(c.name)
                            for a in actions:
                                # Thread the renamed media dir forward (dir_naming) so
                                # the ValidationItem records the post-rename path, and
                                # keep ctx pointing at the new dir for later fixes.
                                if a.new_path and apply and a.old_path == media_dir:
                                    media_dir = a.new_path
                                    ctx.media_dir = media_dir
                    except OSError as exc:
                        # WHAT LANDED BEFORE IT IS STILL SAID: the folder deleted is gone whatever failed after.
                        if corrections is not None and (correction.removed or correction.renamed):
                            corrections.append(correction)
                        log.warning(
                            "library_fix_error",
                            media_dir=str(media_dir),
                            exc_info=True,
                            error=str(exc),
                        )
                        unread.append(Unread(str(media_dir), UnreadReason.FOLDER))
                        items.append(
                            ValidationItem(
                                path=str(media_dir),
                                disk=disk.id,
                                category=category_id,
                                media_type="tvshow" if is_series else "movie",
                                title=title,
                                year=year,
                                status="issues",
                                errors=[*errors, f"fix_error: {exc}"],
                                warnings=warnings,
                                fixes_applied=fixes_applied,
                            )
                        )
                        issues_count += 1
                        continue

                if corrections is not None and (correction.removed or correction.renamed):
                    corrections.append(correction)

                if tried is not None and fixed_error_names and not apply:
                    tried[str(media_dir)] = fixed_error_names

                # Determine final status
                remaining_errors = [e for e in errors if e not in fixed_error_names]
                if fixes_applied and not remaining_errors:
                    status = "fixed"
                    fixed_count += 1
                elif not remaining_errors:
                    status = "valid"
                    valid_count += 1
                else:
                    status = "issues"
                    issues_count += 1

                items.append(
                    ValidationItem(
                        path=str(media_dir),
                        disk=disk.id,
                        category=category_id,
                        media_type="tvshow" if is_series else "movie",
                        title=title,
                        year=year,
                        status=status,
                        errors=remaining_errors,
                        warnings=warnings,
                        fixes_applied=fixes_applied,
                    )
                )

    return LibraryValidationResult(
        validated_at=start,
        disk_filter=disk_filter,
        category_filter=category_filter,
        total_items=len(items),
        valid_count=valid_count,
        fixed_count=fixed_count,
        issues_count=issues_count,
        items=items,
    )
