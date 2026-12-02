"""Dispatch package — move staged media to permanent storage disks.

Resolves the destination disk for each item (movies replace, TV shows merge,
new media targets the disk with the most free space) and performs the move
via rsync with idempotent staging (``crash_recovery.DISPATCH_TMP_PREFIX``).
Orphan recovery of interrupted staging is the single-owner
``crash_recovery.sweep_orphans``.

:func:`media_ref_from_nfo`, the provider ids a medium's NFO names, and :func:`covered_episodes`, the
episodes a release's name covers, are read from here outside the package.
"""

from personalscraper.dispatch._identity import media_ref_from_nfo

__all__ = ["covered_episodes", "media_ref_from_nfo"]


def covered_episodes(name: str, *, marked_only: bool = False) -> tuple[tuple[int, int], ...]:
    """Every episode a release or file name covers, as the dispatch reads it (``S01E04``, ``S01E01E02``, spans).

    Args:
        name: The release's or the file's name.
        marked_only: Read only the ``SxxExx`` marker, not the bare ``NxM`` fallback (a resolution is no episode).

    Returns:
        The ``(season, episode)`` pairs, in order; empty when the name carries no episode (a season pack).
    """
    from personalscraper.dispatch._item import _covered_episodes  # noqa: PLC0415 — the template pulls the engine in

    return _covered_episodes(name, marked_only=marked_only)
