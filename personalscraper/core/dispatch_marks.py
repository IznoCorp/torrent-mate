"""The names of what the application leaves on a library disk while it works: never a medium.

One home, below every layer: the dispatch writes these folders and files and sweeps them
(:mod:`personalscraper.dispatch.crash_recovery`, :mod:`personalscraper.dispatch.copy_hold`), the indexer
walks past them. One is not a dispatch's: the empty file an emptied category folder holds while Plex scans it
(:mod:`personalscraper.app.library.category_folders`). A name added here is skipped by every walk of the indexer.
"""

from __future__ import annotations

from pathlib import PurePosixPath
from typing import Final

#: Prefix of the staged-commit temp directory created during a dispatch move.
#: Hidden (dot-prefixed) and placed beside the category folders, never inside
#: one: a category folder is what a Plex library section scans, and Plex's
#: folder watcher indexed the old in-category stage as a film or a show,
#: keeping a dead « Tmp Dispatch <title> » item after the rename (row 131).
DISPATCH_TMP_PREFIX: Final = ".tmp_dispatch_"
#: Prefix of the stage before row 131, ``<category>/_tmp_dispatch_<name>``: a
#: crash under older code can still leave one, so the sweep keeps removing it.
LEGACY_DISPATCH_TMP_PREFIX: Final = "_tmp_dispatch_"
#: Prefix of the new copy a film replace writes before its swap, and of the
#: original it parks during the swap. Both sit beside the category folders under
#: a hidden name, for the same reason as :data:`DISPATCH_TMP_PREFIX` (row 134).
#: Neither is swept automatically: after a crash mid-swap the parked copy
#: may be the only copy of the original.
REPLACE_NEW_PREFIX: Final = ".tmp_replace_new_"
REPLACE_OLD_PREFIX: Final = ".tmp_replace_old_"
#: Prefix of the record of a copy, a file beside the category folders as the stages are.
COPY_RECORD_PREFIX: Final = ".tmp_copy_"
#: Name of the merge-backup snapshot directory left inside a media folder.
MERGE_BACKUP_NAME: Final = ".merge_backup"
#: Name of the empty file put in an emptied category folder for the time of a Plex scan.
PLEX_SCAN_MARK: Final = ".tmp_plex_scan"

#: The prefixes no file or folder of a medium carries.
DISPATCH_PREFIXES: Final = (
    DISPATCH_TMP_PREFIX,
    LEGACY_DISPATCH_TMP_PREFIX,
    REPLACE_NEW_PREFIX,
    REPLACE_OLD_PREFIX,
    COPY_RECORD_PREFIX,
    PLEX_SCAN_MARK,
)


def is_dispatch_mark(name: str) -> bool:
    """Whether an entry of a library disk is the application's own, never a medium's.

    Args:
        name: The entry's bare name.

    Returns:
        Whether it is.
    """
    return name == MERGE_BACKUP_NAME or name.startswith(DISPATCH_PREFIXES)


def inside_dispatch_mark(rel_path: str) -> bool:
    """Whether a path of a library disk is one of these entries, or lies inside one.

    Args:
        rel_path: The path, relative to its disk.

    Returns:
        Whether one of its names is a dispatch's own.
    """
    return any(is_dispatch_mark(part) for part in PurePosixPath(rel_path).parts)


__all__ = [
    "COPY_RECORD_PREFIX",
    "DISPATCH_PREFIXES",
    "DISPATCH_TMP_PREFIX",
    "LEGACY_DISPATCH_TMP_PREFIX",
    "MERGE_BACKUP_NAME",
    "PLEX_SCAN_MARK",
    "REPLACE_NEW_PREFIX",
    "REPLACE_OLD_PREFIX",
    "inside_dispatch_mark",
    "is_dispatch_mark",
]
