"""Sanitize filenames for NTFS compatibility and remove macOS metadata.

Renames files/directories containing NTFS-illegal characters,
removes .DS_Store and ._ resource fork files. Processes directories
bottom-up to handle nested renames correctly.
"""

from dataclasses import dataclass
from pathlib import Path

from personalscraper._fs_utils import is_apple_double
from personalscraper.conf.models.config import Config
from personalscraper.conf.sandbox_guard import assert_all_within_sandbox
from personalscraper.conf.staging import find_by_file_type, folder_name
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus
from personalscraper.core.folder_renames import rename_folder
from personalscraper.core.media_types import FileType
from personalscraper.enforce._items import media_folders
from personalscraper.logger import get_logger
from personalscraper.pipeline_events import ItemProgressed
from personalscraper.text_utils import sanitize_filename

log = get_logger("enforce.sanitizer")

_FILENAME_ILLEGAL_CHARS = set('<>:"/\\|?*')


@dataclass
class SanitizeResult:
    """Result of sanitizing a single file or directory."""

    path: Path
    action: str  # "renamed", "name_collision", "deleted_ds_store",
    #              "deleted_resource_fork", "skipped"
    old_name: str | None = None
    new_name: str | None = None


def _has_illegal_chars(name: str) -> bool:
    """Check if a filename contains NTFS-illegal characters.

    Args:
        name: Filename or directory name to check.

    Returns:
        True if name contains at least one NTFS-illegal character.
    """
    return any(c in _FILENAME_ILLEGAL_CHARS for c in name)


def _name_taken(path: Path) -> bool:
    """Tell whether *path* is not a free place to rename a file to.

    An entry that cannot be stat-ed for another reason than being absent counts as taken:
    what cannot be seen is never overwritten.

    Args:
        path: The place.

    Returns:
        ``False`` only when the place is known to be free.
    """
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return True


def sanitize_files(
    settings: Settings,
    config: Config,
    dry_run: bool = False,
    *,
    bus: EventBus,
    item: Path | None = None,
) -> list[SanitizeResult]:
    """Sanitize all filenames in staging categories.

    Processes {movies_dir}/ and {tvshows_dir}/ recursively.
    Renames NTFS-illegal characters, removes .DS_Store and ._ files.

    F8 real lifecycle: an ``ItemProgressed(status="started")`` is emitted on
    *bus* for each file/dir BEFORE its sanitize mutation (delete/rename) runs.
    The terminal ``ItemProgressed`` + report counters are recorded by
    ``run_enforce`` from the returned results.

    Args:
        settings: Pipeline configuration (reserved for future use).
        config: Application config used to resolve staging_dir and category folder names.
        dry_run: If True, log actions without modifying filesystem.
        bus: Required in-process EventBus for the per-item ``started`` events.
        item: One medium folder to sanitize alone — everything under it, not its
            own name; ``None`` (default) sanitizes both categories whole.

    Returns:
        List of SanitizeResult for each action taken.

    Raises:
        SandboxGuardError: In a sandbox, a category directory is outside the
            sandbox's marked, mounted roots.
    """
    results: list[SanitizeResult] = []
    staging = config.paths.staging_dir

    for dir_name in (
        folder_name(find_by_file_type(config, FileType.MOVIE)),
        folder_name(find_by_file_type(config, FileType.TVSHOW)),
    ):
        cat_dir = staging / dir_name
        if not cat_dir.exists():
            continue
        # Sandbox guard (a no-op in prod): the sanitizer deletes and renames under *cat_dir*.
        assert_all_within_sandbox(config, cat_dir)
        if item is None:
            results.extend(_sanitize_directory(cat_dir, dry_run, bus))
        else:
            for folder in media_folders(cat_dir, item):
                results.extend(_sanitize_directory(folder, dry_run, bus))

    return results


def _sanitize_directory(root: Path, dry_run: bool, bus: EventBus) -> list[SanitizeResult]:
    """Sanitize all files and dirs under root, bottom-up.

    Files are processed first (deleting .DS_Store, ._*, renaming illegal
    names). Directories are then processed deepest-first so that a parent
    directory rename does not invalidate already-computed child paths.

    Args:
        root: Directory to scan.
        dry_run: Preview mode — report but do not modify filesystem.
        bus: Required in-process EventBus. A ``started`` event is emitted for
            each acted-on file/dir before its mutation (F8).

    Returns:
        List of SanitizeResult for each action taken or planned.
    """
    results: list[SanitizeResult] = []

    all_files = []
    all_dirs = []
    for item in root.rglob("*"):
        if item.is_file():
            all_files.append(item)
        elif item.is_dir():
            all_dirs.append(item)

    # Sort dirs by depth descending (deepest first) for bottom-up rename
    all_dirs.sort(key=lambda p: len(p.parts), reverse=True)
    # The names this pass renames onto, filled in dry run too: a dry run renames nothing, so the disk
    # alone would show a second name sanitizing alike a free place, where the real run sees a collision.
    claimed: set[Path] = set()

    # 1. Process files
    for f in all_files:
        if f.name == ".DS_Store":
            bus.emit(ItemProgressed(step="enforce", item=f.name, status="started"))
            if not dry_run:
                try:
                    f.unlink()
                except OSError as exc:
                    log.warning("enforce_sanitize_delete_failed", name=f.name, exc_info=True, error=str(exc))
                    results.append(SanitizeResult(path=f, action="error", old_name=f.name))
                    continue
            results.append(SanitizeResult(path=f, action="deleted_ds_store", old_name=f.name))
            continue

        if is_apple_double(f.name):
            bus.emit(ItemProgressed(step="enforce", item=f.name, status="started"))
            if not dry_run:
                try:
                    f.unlink()
                except OSError as exc:
                    log.warning("enforce_sanitize_delete_failed", name=f.name, exc_info=True, error=str(exc))
                    results.append(SanitizeResult(path=f, action="error", old_name=f.name))
                    continue
            results.append(SanitizeResult(path=f, action="deleted_resource_fork", old_name=f.name))
            continue

        if _has_illegal_chars(f.name):
            bus.emit(ItemProgressed(step="enforce", item=f.name, status="started"))
            sanitized = sanitize_filename(f.name)
            target = f.parent / sanitized
            if target in claimed or _name_taken(target):
                # The sanitized name is taken: a collision to report, never a file to delete or
                # overwrite. Two files of one name may hold two different releases.
                log.warning("enforce_sanitize_name_collision", name=f.name, sanitized=sanitized)
                results.append(SanitizeResult(path=f, action="name_collision", old_name=f.name, new_name=sanitized))
            else:
                if not dry_run:
                    try:
                        f.rename(target)
                    except OSError as exc:
                        log.warning("enforce_sanitize_rename_failed", name=f.name, exc_info=True, error=str(exc))
                        results.append(
                            SanitizeResult(
                                path=f,
                                action="error",
                                old_name=f.name,
                                new_name=sanitized,
                            )
                        )
                        continue
                claimed.add(target)
                results.append(
                    SanitizeResult(
                        path=f,
                        action="renamed",
                        old_name=f.name,
                        new_name=sanitized,
                    )
                )

    # 2. Process directories (bottom-up so child renames don't orphan parents)
    for d in all_dirs:
        # Path may no longer exist if a parent was already renamed
        if not d.exists():
            continue
        if _has_illegal_chars(d.name):
            sanitized = sanitize_filename(d.name)
            target = d.parent / sanitized
            if target in claimed or _name_taken(target):
                # Same rule as a file: a taken name is a collision to report, never a merge or an overwrite.
                bus.emit(ItemProgressed(step="enforce", item=d.name, status="started"))
                log.warning("enforce_sanitize_dir_name_collision", name=d.name, sanitized=sanitized)
                results.append(SanitizeResult(path=d, action="name_collision", old_name=d.name, new_name=sanitized))
            else:
                bus.emit(ItemProgressed(step="enforce", item=d.name, status="started"))
                if not dry_run:
                    try:
                        rename_folder(d, target)
                    except OSError as exc:
                        log.warning("enforce_sanitize_dir_rename_failed", name=d.name, exc_info=True, error=str(exc))
                        results.append(SanitizeResult(path=d, action="error", old_name=d.name, new_name=sanitized))
                        continue
                claimed.add(target)
                results.append(
                    SanitizeResult(
                        path=d,
                        action="renamed",
                        old_name=d.name,
                        new_name=sanitized,
                    )
                )

    return results
