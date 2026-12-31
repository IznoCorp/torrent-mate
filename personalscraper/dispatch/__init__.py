"""Dispatch package — move staged media to permanent storage disks.

Resolves the destination disk for each item (movies replace, TV shows merge,
new media targets the disk with the most free space) and performs the move
via rsync with idempotent staging (``crash_recovery.DISPATCH_TMP_PREFIX``).
Orphan recovery of interrupted staging is the single-owner
``crash_recovery.sweep_orphans``.

:func:`media_ref_from_nfo`, the provider ids a medium's NFO names, is read from here outside the package,
and so is :func:`folder_size_gb`.
"""

from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

from personalscraper.dispatch._identity import media_ref_from_nfo, read_media_ref, record_folder_medium

__all__ = [
    "copied_already_gb",
    "filesystem_type",
    "folder_size_gb",
    "linking",
    "media_ref_from_nfo",
    "read_media_ref",
    "record_folder_medium",
]


def copied_already_gb(destination: Path) -> float:
    """What a filing cut short left copied beside its destination, which the next one goes on from.

    Args:
        destination: The library folder the medium goes to.

    Returns:
        Its size in GB; ``0.0`` when nothing waits there.
    """
    from personalscraper.dispatch._transfer import dir_size_gb  # noqa: PLC0415 — the template pulls the engine in
    from personalscraper.dispatch.crash_recovery import dispatch_tmp_dir, merge_tmp_dir, replace_tmp_dirs  # noqa: PLC0415

    stages = (dispatch_tmp_dir(destination), merge_tmp_dir(destination), replace_tmp_dirs(destination)[0])
    return sum(dir_size_gb(stage) for stage in stages if stage.is_dir())


def folder_size_gb(folder: Path) -> float:
    """What a folder weighs, as the filing counts it when it looks for room.

    Args:
        folder: The folder.

    Returns:
        Its size in GB.
    """
    from personalscraper.dispatch._transfer import dir_size_gb  # noqa: PLC0415 — the template pulls the engine in

    return dir_size_gb(folder)


@contextmanager
def linking(allow_copy: bool) -> Generator[None]:
    """File the block's transfers by hard link (:func:`personalscraper.dispatch._transfer.linking`).

    Args:
        allow_copy: Copy what cannot be linked. Otherwise such a transfer fails, and nothing moves.

    Yields:
        Once, the mode in place.
    """
    from personalscraper.dispatch import _transfer  # noqa: PLC0415 — the template pulls the engine in

    with _transfer.linking(allow_copy):
        yield


def filesystem_type(path: Path) -> str:
    """The type of the volume an existing path is on, as the engine names it.

    Args:
        path: The path.

    Returns:
        Its type.
    """
    from personalscraper.core.sqlite import probe_mount  # noqa: PLC0415 — nothing else here needs it
    from personalscraper.indexer._fs_capability import resolve_capability  # noqa: PLC0415 — pulls the engine in

    mount = probe_mount(str(path))
    return resolve_capability(str(path), None if mount is None else mount.fs_type).fs_type
