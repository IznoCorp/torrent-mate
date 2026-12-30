"""Dispatch package — move staged media to permanent storage disks.

Resolves the destination disk for each item (movies replace, TV shows merge,
new media targets the disk with the most free space) and performs the move
via rsync with idempotent staging (``crash_recovery.DISPATCH_TMP_PREFIX``).
Orphan recovery of interrupted staging is the single-owner
``crash_recovery.sweep_orphans``.

:func:`media_ref_from_nfo`, the provider ids a medium's NFO names, and :func:`covered_episodes`, the
episodes a release's name covers, are read from here outside the package, and so is :func:`folder_size_gb`.
"""

from pathlib import Path
from typing import Literal, overload

from personalscraper.dispatch._identity import media_ref_from_nfo, read_media_ref, record_folder_medium

__all__ = ["covered_episodes", "folder_size_gb", "media_ref_from_nfo", "read_media_ref", "record_folder_medium"]


@overload
def covered_episodes(name: str, *, marked_only: Literal[True]) -> tuple[tuple[int, int], ...]: ...


@overload
def covered_episodes(name: str, *, marked_only: bool = False) -> tuple[tuple[int, int], ...] | None: ...


def covered_episodes(name: str, *, marked_only: bool = False) -> tuple[tuple[int, int], ...] | None:
    """Every episode a release or file name covers, as the dispatch reads it (``S01E04``, ``S01E01E02``, spans).

    « Unknown » is told from « no episode », as v0's ``_covered_episodes`` does: a name that
    spells its episodes out (« Saison 1 Episode 1 & Episode 2 ») covers an unknown set, ``None``; a name
    that carries no episode (a season pack) covers none, an empty tuple. A caller falls back to what the
    sort read from the files (``carried``) on either.

    Args:
        name: The release's or the file's name.
        marked_only: Read only the ``SxxExx`` marker, not the bare ``NxM`` fallback (a resolution is no
            episode) nor the spelled-out form: the answer is then never ``None``, a spelled-out name an
            empty tuple.

    Returns:
        The ``(season, episode)`` pairs, in order; empty when the name carries no episode; ``None`` when
        it spells them out, its coverage unknown.
    """
    from personalscraper.dispatch._item import _covered_episodes  # noqa: PLC0415 — the template pulls the engine in

    return _covered_episodes(name, marked_only=marked_only)


def folder_size_gb(folder: Path) -> float:
    """What a folder weighs, as the filing counts it when it looks for room.

    Args:
        folder: The folder.

    Returns:
        Its size in GB.
    """
    from personalscraper.dispatch._transfer import dir_size_gb  # noqa: PLC0415 — the template pulls the engine in

    return dir_size_gb(folder)
