"""Indexer event catalog.

Hosts the indexer-domain event classes emitted by:

- :func:`personalscraper.dispatch.disk_full.signal_full_disks` and
  :func:`personalscraper.indexer.db.check_free_space` →
  :class:`DiskFullWarning` when a disk-check call discovers free
  space below the safety threshold.
- :func:`personalscraper.indexer.scanner.scan` →
  :class:`LibraryScanCompleted` emitted from the function's outer
  ``finally`` block, so every termination path (success, error,
  budget-exhaustion) reports exactly once.

The module is eagerly imported by :mod:`personalscraper.events` so
``Event.__init_subclass__`` registers every concrete class before any
consumer reads it.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from personalscraper.core.event_bus import Event


@dataclass(frozen=True, kw_only=True)
class DiskFullWarning(Event):
    """Emitted when a disk's free space falls below the threshold.

    Attributes:
        disk_path: Filesystem path that triggered the warning (the configured
            staging or storage disk path, or the DB file path for the
            indexer's pre-open check).
        free_bytes: Currently free bytes on the disk hosting ``disk_path``;
            ``None`` when the free space could not be read (only the watcher's
            followed-download alert sends it so).
        threshold_bytes: The floor ``free_bytes`` is under (a configured
            ``thresholds.min_free_space_*_gb``, or ``2 × expected_growth_bytes``).
        items: The followed downloads that wait for room on the disk, each as the
            operator knows it (``Show S03E04``); empty for every other sender.
    """

    disk_path: Path
    free_bytes: int | None
    threshold_bytes: int
    items: tuple[str, ...] = ()


@dataclass(frozen=True, kw_only=True)
class LibraryScanCompleted(Event):
    """Emitted by the indexer scanner at the end of every scan-mode invocation.

    Fires exactly once per ``scan()`` call regardless of exit path
    (success / partial failure / mid-scan exception / pre-item exception)
    — the emit lives in a ``finally`` block. On the failure path, the
    locked formula ``errors = max(scanned - successful, 1)`` guarantees
    ``errors ≥ 1`` so subscribers filtering on ``errors > 0`` always fire.

    Attributes:
        mode: Scan mode string (``"quick"`` | ``"incremental"`` |
            ``"enrich"`` | ``"full"`` | ``"verify"`` | ``"backfill"``).
        scanned: Number of files visited before the scan ended (success
            or exception).
        errors: Count of error conditions encountered. Always ``≥ 0`` on
            the success path; always ``≥ 1`` on the failure path (a scan
            that exits via exception has at least one error: itself).
        elapsed_s: Wall-clock seconds since ``scan()`` was entered
            (``time.monotonic`` delta). Always populated, even on
            failure paths.
    """

    mode: str
    scanned: int
    errors: int
    elapsed_s: float


class ScanSkipReason(StrEnum):
    """Why a disk's post-dispatch index refresh did not happen."""

    DISABLED = "disabled"
    FAILED = "failed"


@dataclass(frozen=True, kw_only=True)
class LibraryScanSkipped(Event):
    """Emitted when a disk touched by dispatch was NOT re-indexed afterwards.

    The post-dispatch incremental scan is what brings the index up to date with
    what dispatch just wrote. When it is disabled (flag or config) or fails, the
    library's counts for that disk are stale; a live consumer must be told rather
    than show them silently.

    Attributes:
        disk: Disk label whose index was not refreshed (``DispatchResult.disk``).
        reason: ``disabled`` (maintenance switched off) or ``failed`` (the
            incremental scan raised or returned a non-zero exit code).
    """

    disk: str
    reason: ScanSkipReason


@dataclass(frozen=True, kw_only=True)
class BackfillStarted(Event):
    """Emitted at the start of a :func:`run_backfill_ids` pass.

    Attributes:
        scope: ``"library"`` for an unscoped pass, otherwise the
            show title passed via ``--show=NAME`` / the post-scrape
            auto-trigger.
        item_count: Number of ``media_item`` rows the pass will visit.
    """

    scope: str
    item_count: int


@dataclass(frozen=True, kw_only=True)
class BackfillItemCompleted(Event):
    """Emitted once per row that the backfill writes to.

    Attributes:
        item_id: ``media_item.id`` of the updated row.
        item_title: Human-readable title for log / UI consumption.
        ids_added: Provider families newly written.
        ratings_added: Rating sources newly written.
    """

    item_id: int
    item_title: str
    ids_added: tuple[str, ...]
    ratings_added: tuple[str, ...]


@dataclass(frozen=True, kw_only=True)
class BackfillSkipped(Event):
    """Emitted once per row the backfill leaves untouched.

    Attributes:
        item_id: ``media_item.id`` of the skipped row.
        item_title: Title for log / UI consumption.
        reason: Short slug describing the skip cause.
    """

    item_id: int
    item_title: str
    reason: str


@dataclass(frozen=True, kw_only=True)
class BackfillCompleted(Event):
    """Emitted once when :func:`run_backfill_ids` returns.

    Attributes:
        scope: Same as :class:`BackfillStarted.scope`.
        scanned: Number of rows visited.
        updated: Rows for which at least one ID or rating was added.
        skipped: Rows that needed no change.
        failed: Rows that errored mid-update (logged, not raised).
        ids_added_count: Total provider IDs newly written.
        ratings_added_count: Total rating entries newly written.
    """

    scope: str
    scanned: int
    updated: int
    skipped: int
    failed: int
    ids_added_count: int
    ratings_added_count: int


@dataclass(frozen=True, kw_only=True)
class LibraryItemsDeleted(Event):
    """Media were deleted from the library on an operator's order: folders, index rows or both.

    Emitted once the deletions of one order are done, never when none of them removed anything.

    Attributes:
        media_count: How many media lost a folder or a row.
    """

    media_count: int


@dataclass(frozen=True, kw_only=True)
class OffCatalogueAnswered(Event):
    """A person answered for files the catalogue does not know: they are right, or are to be asked about again.

    Attributes:
        files: How many files it is about.
    """

    files: int


@dataclass(frozen=True, kw_only=True)
class LibraryEpisodesCorrected(Event):
    """The index now says something new of media the library holds: the pages that show it read it again.

    An episode file renamed as another, put back, or its correction closed; a folder whose medium was corrected; a
    filing, once its files are linked and those it replaced gone; an image or a trailer obtained; a catalogue filled.
    EMITTED ONCE THE INDEX HOLDS IT, never before: a page told too early reads the former state and keeps it.

    Attributes:
        files: How many files or changes, for the log; ``0`` when that is not known.
    """

    files: int


__all__ = [
    "DiskFullWarning",
    "LibraryScanCompleted",
    "LibraryScanSkipped",
    "LibraryItemsDeleted",
    "LibraryEpisodesCorrected",
    "OffCatalogueAnswered",
    "ScanSkipReason",
    "BackfillStarted",
    "BackfillItemCompleted",
    "BackfillSkipped",
    "BackfillCompleted",
]
