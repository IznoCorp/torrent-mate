"""Staging directory helper functions.

Provides pure functions for computing staging paths from StagingDirConfig
entries, plus ``ensure_staging_tree`` for idempotent filesystem bootstrap.
"""

from __future__ import annotations

import unicodedata
from pathlib import Path
from typing import TYPE_CHECKING

from personalscraper.conf.ids import MOVIE_CATEGORY_IDS, TV_CATEGORY_IDS
from personalscraper.conf.sandbox_guard import assert_within_sandbox
from personalscraper.core.media_types import FileType
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.conf.models.config import Config
    from personalscraper.conf.models.staging import StagingDirConfig

_log = get_logger("staging")


def folder_name(entry: StagingDirConfig) -> str:
    """Compute the on-disk folder name for a staging entry.

    Format: ``f"{entry.id:03d}-{entry.name.upper()}"``.
    The actual folder names are determined by config.staging_dirs entries.

    Args:
        entry: A StagingDirConfig entry from config.staging_dirs.

    Returns:
        The folder name string derived as ``f"{entry.id:03d}-{entry.name.upper()}"``.

    """
    return f"{entry.id:03d}-{entry.name.upper()}"


def staging_path(config: Config, entry: StagingDirConfig) -> Path:
    """Compute the absolute path for a staging subdirectory.

    Args:
        config: The loaded Config instance.
        entry: A StagingDirConfig entry from config.staging_dirs.

    Returns:
        Absolute Path to the staging subdirectory.
    """
    return config.paths.staging_dir / folder_name(entry)


def find_by_file_type(config: Config, file_type: FileType) -> StagingDirConfig:
    """Find the staging entry matching a FileType.

    Args:
        config: The loaded Config instance.
        file_type: The FileType enum member to look up.

    Returns:
        The first StagingDirConfig whose file_type matches.

    Raises:
        KeyError: If no staging entry matches the given file_type.
    """
    for entry in config.staging_dirs:
        if entry.file_type == file_type.value:
            return entry
    raise KeyError(
        f"No staging_dirs entry found for file_type={file_type.value!r}. Check your config.json5 staging_dirs section."
    )


def folder_names_of(config: Config, file_type: FileType) -> frozenset[str]:
    """Name every staging directory that files one kind of file.

    Args:
        config: The loaded Config instance.
        file_type: The FileType enum member to look up.

    Returns:
        The on-disk names (:func:`folder_name`) of each ``staging_dirs`` entry of that file type; empty
        when the configuration has none.
    """
    return frozenset(folder_name(entry) for entry in config.staging_dirs if entry.file_type == file_type.value)


def media_folder_names(config: Config) -> frozenset[str]:
    """Name every staging directory that holds media: those of the films and those of the shows.

    AN ALLOW-LIST, read by everything that walks the staging by itself. Any other directory (books, music,
    applications, what the sort did not recognise, the ingest's own, one whose kind is added later) may hold a
    person's files, which nothing moves, renames nor removes unasked.

    Args:
        config: The loaded Config instance.

    Returns:
        Their on-disk names (:func:`folder_name`).
    """
    return folder_names_of(config, FileType.MOVIE) | folder_names_of(config, FileType.TVSHOW)


def is_staged_medium(config: Config, path: Path) -> bool:
    """Whether a path stands directly under a film or a show directory of the staging.

    Args:
        config: The loaded Config instance.
        path: The path, absolute.

    Returns:
        True when it does.
    """
    return path.parent.parent == config.paths.staging_dir and path.parent.name in media_folder_names(config)


def library_series_of(config: Config) -> dict[str, bool]:
    """Say of every library category folder whether it files series or films.

    Args:
        config: The loaded Config instance.

    Returns:
        By folder name (NFC), true for a series' category and false for a film's; a category that is neither is absent.
    """
    return {
        unicodedata.normalize("NFC", config.category(category_id).folder_name): category_id in TV_CATEGORY_IDS
        for category_id in MOVIE_CATEGORY_IDS | TV_CATEGORY_IDS
    }


def find_ingest_dir(config: Config) -> StagingDirConfig:
    """Return the staging entry designated as the ingest directory.

    The Phase 1 validator guarantees exactly one entry has role='ingest'.

    Args:
        config: The loaded Config instance.

    Returns:
        The StagingDirConfig entry with role='ingest'.

    Raises:
        KeyError: If no entry has role='ingest' (should not happen post-validation).
    """
    for entry in config.staging_dirs:
        if entry.role == "ingest":
            return entry
    raise KeyError(
        "No staging_dirs entry with role='ingest' found. "
        "Config validation should have caught this -- check config.json5."
    )


def ensure_staging_tree(config: Config) -> list[Path]:
    """Create staging_dir root and per-entry subdirectories if absent.

    Idempotent: directories that already exist are silently skipped.
    Emits a single structlog warning listing the paths that were created,
    so the operator is aware of the auto-bootstrap on first run.
    A sandbox creates a directory only inside its own marked, mounted roots.

    Args:
        config: The loaded Config instance. Uses config.paths.staging_dir
            and config.staging_dirs to determine which paths to create.

    Returns:
        List of Path objects that were actually created (empty if all existed).

    Raises:
        SandboxGuardError: In a sandbox, a missing directory is outside its marked,
            mounted roots. A no-op in prod.
    """
    staging_root = config.paths.staging_dir
    created: list[Path] = []

    # Create staging root if missing
    if not staging_root.exists():
        assert_within_sandbox(config, staging_root)
        staging_root.mkdir(parents=True, exist_ok=True)
        created.append(staging_root)

    # Create each configured subdirectory if missing
    for entry in config.staging_dirs:
        subdir = staging_root / folder_name(entry)
        if not subdir.exists():
            assert_within_sandbox(config, subdir)
            subdir.mkdir(parents=True, exist_ok=True)
            created.append(subdir)

    if created:
        _log.warning(
            "staging_tree_created",
            paths=[str(p) for p in created],
            count=len(created),
            message=(
                f"Auto-created {len(created)} staging path(s) under {staging_root}. "
                "This is normal on first run. See config.json5 staging_dirs section."
            ),
        )

    return created
