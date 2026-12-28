"""Dataclass row types and Pydantic JSON-column models for the indexer database.

Every table in the indexer schema (§6.2) is represented by a frozen dataclass
whose fields exactly mirror the column list.  JSON columns are stored as ``str``
in the dataclass (raw wire format) and validated via the companion Pydantic
models when the application *writes* a JSON column.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, TypeAlias

from pydantic import BaseModel, ConfigDict

# ---------------------------------------------------------------------------
# Literal aliases for stringly-typed enum columns
# ---------------------------------------------------------------------------
# These are the exact string sets enforced by SQLite ``CHECK`` constraints
# on the corresponding columns (see ``indexer/migrations/*.sql``).  Using
# :data:`typing.Literal` here is purely additive at runtime — call sites
# that already pass valid strings keep working — but it lets ``mypy`` /
# pyright catch typos in code that constructs these rows.

#: ``media_item.kind`` discriminator.
MediaItemKind: TypeAlias = Literal["movie", "show"]
#: ``media_item.nfo_status``; ``None`` means "not yet checked".
NfoStatus: TypeAlias = Literal["missing", "invalid", "valid"]
#: ``index_outbox.source`` — originating subsystem.
OutboxSource: TypeAlias = Literal["dispatch", "scraper", "trailers", "scanner", "pending_op"]
#: ``index_outbox.op`` — supported operation types.
OutboxOp: TypeAlias = Literal["move", "nfo_write", "artwork_write", "trailer_download"]
#: ``index_outbox.status`` — drainer lifecycle.
OutboxStatus: TypeAlias = Literal["pending", "done", "failed", "deferred"]
#: ``scan_run.mode``.
ScanMode: TypeAlias = Literal["quick", "incremental", "enrich", "full", "verify", "repair"]
#: ``scan_run.status``.
ScanStatus: TypeAlias = Literal["running", "ok", "failed", "aborted"]
#: ``repair_queue.scope``.
RepairScope: TypeAlias = Literal["file", "item", "release", "subtree", "path", "disk"]
#: ``repair_queue.status``.
RepairQueueStatus: TypeAlias = Literal["pending", "running", "done", "failed"]
#: ``deleted_item.kind`` — what was soft-deleted.
DeletedKind: TypeAlias = Literal["item", "file", "release"]
#: ``media_stream.kind``.
StreamKind: TypeAlias = Literal["video", "audio", "subtitle"]

# ---------------------------------------------------------------------------
# Convention checker
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Row dataclasses — one per table, frozen + kw_only for immutable construction
# ---------------------------------------------------------------------------


@dataclass(frozen=True, kw_only=True)
class DiskRow:
    """Row type for the ``disk`` table.

    Args:
        id: Primary key (auto-assigned by SQLite on insert; 0 = unset).
        uuid: Volume UUID from ``diskutil info -plist``.
        label: Display label, e.g. "Disk1".
        mount_path: Configured scan root for the disk (i.e. ``DiskConfig.path``).
            This is the directory the scanner walks and where ``rel_path`` values
            are computed against. It may be a **subdirectory** of the actual OS
            mount point (e.g. ``/Volumes/Disk1/medias`` while the volume mounts at
            ``/Volumes/Disk1``); the indexer resolves the underlying mount root on
            demand via :func:`personalscraper.indexer.merkle._resolve_volume_root`
            so ``diskutil`` calls and the per-disk sentinel file land at the
            volume root rather than the configured subdir. ``None`` when the
            disk has never been observed mounted.
        last_seen_at: Unix epoch seconds; ``None`` = never seen.
        merkle_root: xxh3_64 hex (16 chars); ``None`` until first scan.
        is_mounted: 0 or 1.
        unreachable_strikes: Consecutive scans where disk was unreachable.
    """

    id: int
    uuid: str
    label: str
    mount_path: str | None
    last_seen_at: int | None
    merkle_root: str | None
    is_mounted: int
    unreachable_strikes: int


@dataclass(frozen=True, kw_only=True)
class PathRow:
    """Row type for the ``path`` table.

    Args:
        id: Primary key.
        disk_id: FK → ``disk.id``.
        rel_path: Directory path relative to disk mount, e.g. ``001-MOVIES/Inception (2010)``.
        dir_mtime_ns: Directory mtime in nanoseconds; ``None`` = not yet captured.
        last_walked_at: Unix epoch seconds of last walk; ``None`` = never walked.
    """

    id: int
    disk_id: int
    rel_path: str
    dir_mtime_ns: int | None
    last_walked_at: int | None


@dataclass(frozen=True, kw_only=True)
class MediaItemRow:
    """Row type for the ``media_item`` table.

    Args:
        id: Primary key.
        kind: ``'movie'`` or ``'show'``.
        title: Display title.
        title_sort: Sort title (French articles stripped).
        original_title: Original-language title; ``None`` if same as title.
        year: Release year; ``None`` if unknown.
        category_id: Logical category ID from config.
        external_ids_json: JSON string for the hierarchical provider IDs
            (see :class:`ExternalIds` Pydantic model). Replaces the
            legacy flat ``tmdb_id`` / ``imdb_id`` / ``tvdb_id`` columns
            removed by migration 005 (provider-ids feature).
        ratings_json: JSON string for the per-source ratings collection
            (see :class:`Ratings` Pydantic model). ``None`` when the
            scraper has not yet collected any rating.
        canonical_provider: ``'tvdb'`` or ``'tmdb'`` — the family that
            drove the canonical scrape. ``None`` for pre-migration rows
            that never re-scraped under the new flow.
        nfo_status: ``'missing'``, ``'invalid'``, or ``'valid'``; ``None`` if unchecked.
        artwork_json: Raw JSON string (validated by :class:`ArtworkInventory`).
        date_created: Unix epoch seconds of first index entry.
        date_modified: Unix epoch seconds of last index update.
        date_metadata_refreshed: Unix epoch seconds of last TMDB/TVDB scrape; ``None`` = never.
        is_locked: 1 to skip auto-rescrape, 0 otherwise.
        preferred_lang: BCP-47 language code, default ``'fr'``.
        overview: The NFO's ``<plot>``; ``None`` when absent or not read yet.
        poster_url: The NFO's first ``<thumb aspect="poster">`` URL; ``None``
            when absent or not read yet.
        date_provider_read: The NFO file's mtime, epoch seconds — when the
            provider data was last read; ``None`` when no NFO was read.
    """

    id: int
    kind: MediaItemKind
    title: str
    title_sort: str
    original_title: str | None
    year: int | None
    category_id: str
    external_ids_json: str
    ratings_json: str | None
    canonical_provider: str | None
    nfo_status: NfoStatus | None
    artwork_json: str | None
    date_created: int
    date_modified: int
    date_metadata_refreshed: int | None
    is_locked: int
    preferred_lang: str
    overview: str | None = None
    poster_url: str | None = None
    date_provider_read: float | None = None  # the NFO file's mtime, epoch seconds


@dataclass(frozen=True, kw_only=True)
class ItemAttributeRow:
    """Row type for the ``item_attribute`` table.

    Args:
        item_id: FK → ``media_item.id`` (part of composite PK).
        key: Attribute key, e.g. ``'trailer_found'``.
        value: Attribute value as string; ``None`` allowed.
    """

    item_id: int
    key: str
    value: str | None


@dataclass(frozen=True, kw_only=True)
class SeasonRow:
    """Row type for the ``season`` table.

    Args:
        id: Primary key.
        item_id: FK → ``media_item.id``.  Must reference a ``kind='show'`` row
            (enforced by trigger ``trg_season_requires_show``).
        number: Season number (0 = specials).
        episode_count: Cached count of episodes in this season. Maintained by
            triggers ``trg_season_episode_count_after_{insert,delete,update}`` (migration 008) —
            INSERT/DELETE/season_id-UPDATE on ``episode`` auto-updates this column.
        has_poster: 1 if a season poster file exists, 0 otherwise.
        episodes_with_nfo: Cached count of episodes with a valid NFO.
    """

    id: int
    item_id: int
    number: int
    episode_count: int
    has_poster: int
    episodes_with_nfo: int


@dataclass(frozen=True, kw_only=True)
class EpisodeRow:
    """Row type for the ``episode`` table.

    Args:
        id: Primary key.
        season_id: FK → ``season.id``.
        number: Episode number within the season (0 = pilot/unnumbered).
        title: Episode title; ``None`` if unknown.
    """

    id: int
    season_id: int
    number: int
    title: str | None


@dataclass(frozen=True, kw_only=True)
class MediaFileRow:
    """Row type for the ``media_file`` table.

    ``release_id`` and ``oshash`` are NULLABLE to support the Stage A/Stage B
    split (§11): Stage A inserts file rows before any release exists or any
    content hash is computed. Both columns are populated by Stage B (``enrich``
    mode) once NFOs are parsed and OSHash is computed for non-symlink files.

    Args:
        id: Primary key.
        release_id: FK → ``media_release.id``; ``None`` during Stage A before release
            linkage is performed by the scraper phase.
        path_id: FK → ``path.id``.
        filename: Bare filename (no directory component).
        size_bytes: File size in bytes.
        mtime_ns: File mtime in nanoseconds (``st_mtime_ns``).
        ctime_ns: File ctime in nanoseconds; ``None`` if not captured.
        oshash: OpenSubtitles hash (16-char hex); ``None`` during Stage A before
            fingerprinting and for symlinks (which are never fingerprinted).
        xxh3_partial: Partial xxh3_64 hash; ``None`` until a repair computes it.
        xxh3_full: Full xxh3_64 hash; ``None`` except on manual repair.
        scan_generation: Scan generation counter when this row was last updated.
        last_verified_at: Unix epoch seconds of last successful verification.
        enriched_at: Unix epoch seconds of last enrichment (mediainfo + NFO + artwork); ``None`` = never.
        miss_strikes: Consecutive scans where this file was not found on disk.
        deleted_at: Unix epoch seconds of soft-delete; ``None`` = not deleted.
    """

    id: int
    release_id: int | None
    path_id: int
    filename: str
    size_bytes: int
    mtime_ns: int
    ctime_ns: int | None
    oshash: str | None
    xxh3_partial: str | None
    xxh3_full: str | None
    scan_generation: int
    last_verified_at: int
    enriched_at: int | None
    miss_strikes: int
    deleted_at: int | None


@dataclass(frozen=True, kw_only=True)
class MediaStreamRow:
    """Row type for the ``media_stream`` table.

    Args:
        id: Primary key.
        file_id: FK → ``media_file.id``.
        idx: Stream index within the file (0-based).
        kind: ``'video'``, ``'audio'``, or ``'subtitle'``.
        codec: Codec name, e.g. ``'h264'``; ``None`` if unknown.
        lang: BCP-47 language code; ``None`` if unknown.
        channels: Audio channel count; ``None`` for non-audio streams.
        width: Video width in pixels; ``None`` for non-video streams.
        height: Video height in pixels; ``None`` for non-video streams.
        duration_ms: Stream duration in milliseconds; ``None`` if unknown.
        bitrate: Stream bitrate in bps; ``None`` if unknown.
        hdr_format: HDR standard for video streams (``'HDR10'``, ``'HDR10+'``,
            ``'Dolby Vision'``, ``'HLG'``); ``None`` for SDR or non-video.
        is_atmos: ``True`` when the audio track is encoded with Dolby Atmos
            (TrueHD-Atmos or E-AC-3 JOC); ``None`` for non-audio or
            pre-migration rows.
        is_default: Whether the track is flagged as the default track in its
            container; ``None`` when unknown / pre-migration.
        forced: Whether a subtitle track is flagged as forced; ``None`` for
            non-subtitle or pre-migration rows.
        format: Normalised subtitle format (``'srt'``, ``'pgs'``, ``'ass'``,
            ``'dvd_subtitle'``, ...); ``None`` for non-subtitle or unknown.
        title: The track's title as its container names it (``'French (France) AD'``);
            read from the file only, never stored: ``None`` on a row read from the table.
    """

    id: int
    file_id: int
    idx: int
    kind: StreamKind
    codec: str | None
    lang: str | None
    channels: int | None
    width: int | None
    height: int | None
    duration_ms: int | None
    bitrate: int | None
    hdr_format: str | None = None
    is_atmos: bool | None = None
    is_default: bool | None = None
    forced: bool | None = None
    format: str | None = None
    title: str | None = None


@dataclass(frozen=True, kw_only=True)
class IndexOutboxRow:
    """Row type for the ``index_outbox`` table.

    Args:
        id: Primary key.
        source: Originating subsystem: ``'dispatch'``, ``'scraper'``,
            ``'trailers'``, or ``'scanner'``.
        op: Operation type: ``'move'``, ``'nfo_write'``, ``'artwork_write'``,
            or ``'trailer_download'``.
        payload_json: Raw JSON payload.
        created_at: Unix epoch seconds of event creation.
        processed_at: Unix epoch seconds when drained; ``None`` = pending.
        status: ``'pending'``, ``'done'``, ``'failed'``, or ``'deferred'``.
    """

    id: int
    source: OutboxSource
    op: OutboxOp
    payload_json: str
    created_at: int
    processed_at: int | None
    status: OutboxStatus


@dataclass(frozen=True, kw_only=True)
class PendingOpRow:
    """Row type for the ``pending_op`` table.

    Args:
        id: Primary key.
        disk_id: FK → ``disk.id``.
        op: Operation type string.
        payload_json: Raw JSON payload.
        created_at: Unix epoch seconds of op creation.
        replayed_at: Unix epoch seconds when replayed on remount; ``None`` = not yet replayed.
    """

    id: int
    disk_id: int
    op: str
    payload_json: str
    created_at: int
    replayed_at: int | None


@dataclass(frozen=True, kw_only=True)
class RepairQueueRow:
    """Row type for the ``repair_queue`` table.

    Args:
        id: Primary key.
        scope: Scope of the repair: ``'file'``, ``'item'``, ``'release'``,
            ``'subtree'``, ``'path'``, or ``'disk'``.
        scope_id: Application-managed soft FK, interpretation depends on ``scope``.
        reason: Human-readable reason for the repair.
        payload_json: Optional JSON context.
        enqueued_at: Unix epoch seconds when enqueued.
        status: ``'pending'``, ``'running'``, ``'done'``, or ``'failed'``.
        attempted_at: Unix epoch seconds of last attempt; ``None`` = never attempted.
        attempts: Number of repair attempts made so far.
    """

    id: int
    scope: RepairScope
    scope_id: int | None
    reason: str
    payload_json: str | None
    enqueued_at: int
    status: RepairQueueStatus
    attempted_at: int | None
    attempts: int


@dataclass(frozen=True, kw_only=True)
class ScanRunRow:
    """Row type for the ``scan_run`` table.

    Args:
        id: Primary key.
        generation: Monotonically increasing scan generation number.
        mode: Scan mode: ``'quick'``, ``'incremental'``, ``'enrich'``,
            ``'full'``, ``'verify'``, or ``'repair'``.
        disk_filter: Disk label when scoped to a single disk; ``None`` = all disks.
        started_at: Unix epoch seconds when the scan started.
        finished_at: Unix epoch seconds when the scan finished; ``None`` = still running.
        last_path: Last visited path (for crash-resume); ``None`` if not yet started.
        status: ``'running'``, ``'ok'``, ``'failed'``, or ``'aborted'``.
        stats_json: Raw JSON scan statistics.
    """

    id: int
    generation: int
    mode: ScanMode
    disk_filter: str | None
    started_at: int
    finished_at: int | None
    last_path: str | None
    status: ScanStatus
    stats_json: str | None


@dataclass(frozen=True, kw_only=True)
class ScanEventRow:
    """Row type for the ``scan_event`` table.

    Args:
        id: Primary key.
        scan_id: FK → ``scan_run.id``.
        ts: Unix epoch seconds of the event (high-frequency; named ``ts`` per §6.5).
        item_id: FK → ``media_item.id``; ``None`` if event is file-scoped or global.
        file_id: FK → ``media_file.id``; ``None`` if event is item-scoped or global.
        event: Structured event name, e.g. ``'indexer.scan.checkpoint'``.
        payload_json: Free-form JSON payload per event type; ``None`` if empty.
    """

    id: int
    scan_id: int
    ts: int
    item_id: int | None
    file_id: int | None
    event: str
    payload_json: str | None


@dataclass(frozen=True, kw_only=True)
class DeletedItemRow:
    """Row type for the ``deleted_item`` table.

    Args:
        id: Primary key.
        kind: What was deleted: ``'item'``, ``'file'``, or ``'release'``.
        original_id: PK of the deleted row in its original table.
        deleted_at: Unix epoch seconds of deletion.
        reason: Human-readable reason; ``None`` if not provided.
        payload_json: Row snapshot at delete time.
    """

    id: int
    kind: DeletedKind
    original_id: int
    deleted_at: int
    reason: str | None
    payload_json: str | None


# ---------------------------------------------------------------------------
# Pydantic models for JSON column validation
# ---------------------------------------------------------------------------


class ArtworkInventory(BaseModel):
    """Validates the ``media_item.artwork_json`` column.

    Tracks which artwork types are present for a media item.

    Args:
        poster: Whether a poster image is available.
        fanart: Whether a fanart/backdrop image is available.
        landscape: Whether a landscape thumbnail is available.
        banner: Whether a banner image is available.
        clearlogo: Whether a clearlogo is available.
        clearart: Whether a clearart is available.
        discart: Whether a discart is available.
        characterart: Whether a characterart is available.
    """

    model_config = ConfigDict(extra="forbid")

    poster: bool = False
    fanart: bool = False
    landscape: bool = False
    banner: bool = False
    clearlogo: bool = False
    clearart: bool = False
    discart: bool = False
    characterart: bool = False

    @classmethod
    def from_presence(cls, inventory: dict[str, str | None]) -> ArtworkInventory:
        """Build an inventory from the canonical presence mapping.

        The ONE conversion both scan modes use so ``artwork_json`` is written
        identically regardless of scan path (INDEXER-03). *inventory* is the
        mapping returned by
        :func:`personalscraper.core.artwork_naming.artwork_inventory` /
        :func:`~personalscraper.core.artwork_naming.artwork_inventory_from_names`
        (``kind -> matched filename or None``); a kind is present iff its value
        is not ``None``. Kinds absent from *inventory* default to ``False``.

        Args:
            inventory: Canonical ``kind -> filename|None`` presence mapping.

        Returns:
            The populated :class:`ArtworkInventory`.
        """
        return cls(**{field: inventory.get(field) is not None for field in cls.model_fields})
