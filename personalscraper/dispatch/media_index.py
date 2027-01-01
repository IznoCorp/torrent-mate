"""Thin SQLite-backed wrapper for cross-disk media tracking.

Wraps ``personalscraper.indexer`` repositories for dispatcher lookups and
updates. The SQLite DB is the only persistence layer used by dispatch.

On first run (empty DB), ``__init__`` triggers an automatic full rebuild
when a ``Config`` is supplied and auto-rebuild is enabled.  Subsequent
``__init__`` calls that find existing ``media_item`` rows skip the rebuild.

IndexEntry.category and IndexEntry.disk always store canonical IDs
(e.g. ``"movies"``, ``"drive_a"``).
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from personalscraper._fs_utils import name_key
from personalscraper.conf.ids import BUILTIN_CATEGORY_IDS, NON_VIDEO_CATEGORY_IDS
from personalscraper.core.event_bus import EventBus
from personalscraper.core.identity import keys_of
from personalscraper.core.same_medium import Medium, Sameness, compare
from personalscraper.core.sqlite._fs_probe import is_mounted
from personalscraper.indexer.db import ensure_library_schema, open_db
from personalscraper.indexer.own_folder import own_folder_keys
from personalscraper.indexer.repos import item_repo, unidentified_repo
from personalscraper.indexer.repos.item_repo import (
    _ATTR_DISPATCH_DISK,
    _ATTR_DISPATCH_NORM_TITLE,
    _ATTR_DISPATCH_PATH,
)
from personalscraper.indexer.scanner._modes._item_stage import (
    _nfo_metadata_for_dir,
    build_item_row,
    idless_reason,
    media_dirs_in,
    note_unidentified,
    scan_and_stage_dir,
    valid_nfo_identity,
)
from personalscraper.indexer.schema import ItemAttributeRow, MediaItemKind, MediaItemRow
from personalscraper.logger import get_logger
from personalscraper.nfo_utils import INVALID_UNIQUEID_VALUES, parse_title_year

if TYPE_CHECKING:
    from personalscraper.conf.models.categories import CategoryConfig
    from personalscraper.conf.models.config import Config
    from personalscraper.conf.models.disks import DiskConfig

log = get_logger("media_index")

# Categories that represent TV-like content (episodic/serialized)
_SERIES_CATEGORY_IDS = frozenset(
    {
        "tv_shows",
        "tv_shows_animation",
        "tv_shows_documentary",
        "anime",
        "tv_programs",
    }
)


def _normalize_key(name: str) -> str:
    """Normalize a media name for index lookup.

    Applies NFC Unicode normalization, folds the NTFS/macFUSE U+F025 stand-in to
    « ? », lowercases, and strips whitespace.
    NFC is required because staging (APFS/HFS) and NTFS disks may store
    the same visual name with different byte sequences (e.g. ``e`` with a grave
    accent as precomposed U+00E8 vs. decomposed ``e`` + U+0300). Without
    normalization the index would grow two keys for the same show.

    Args:
        name: Media directory name.

    Returns:
        Normalized key string.
    """
    return name_key(name).lower().strip()


def _target_year_matches(dispatch_path: str, item_year: int | None) -> bool:
    """Whether a stored dispatch target's folder year is compatible with the item.

    Defense-in-depth for the dispatch_path collision: a stale ``dispatch_path``
    attribute may point at a *different-year* folder than the matched item
    (e.g. a ``Scrubs (2026)`` row whose stored path is ``.../Scrubs (2001)``).
    Returns ``False`` only when BOTH the folder name and the item carry an
    *explicit* year and they differ — year-less targets / items pass through
    unchanged, mirroring the year-compatible dedup rule so a legitimate
    year-unknown folder is never rejected.

    Args:
        dispatch_path: Stored dispatch target path (may be empty).
        item_year: Release year of the matched media item, or ``None``.

    Returns:
        ``True`` when the target is acceptable; ``False`` when its folder year
        contradicts ``item_year``.
    """
    if not dispatch_path:
        return True
    _title, path_year = parse_title_year(Path(dispatch_path).name)
    return not (path_year is not None and item_year is not None and path_year != item_year)


def _media_type_to_kind(media_type: str) -> MediaItemKind:
    """Map dispatch ``media_type`` to indexer DB ``kind`` value.

    Args:
        media_type: Dispatch layer value — ``"movie"`` or ``"tvshow"``.

    Returns:
        Indexer DB value — ``"movie"`` or ``"show"``.
    """
    return "show" if media_type == "tvshow" else "movie"


def _kind_to_media_type(kind: str) -> str:
    """Map indexer DB ``kind`` value back to dispatch ``media_type``.

    Args:
        kind: Indexer DB value — ``"movie"`` or ``"show"``.

    Returns:
        Dispatch layer value — ``"movie"`` or ``"tvshow"``.
    """
    return "tvshow" if kind == "show" else "movie"


@dataclass
class IndexEntry:
    """A single media entry in the index.

    Category stores a category_id (e.g. "movies"), disk stores a disk_id
    (e.g. "drive_a" or "disk_1").

    Attributes:
        name: Original directory name.
        disk: Disk identifier (disk_id from Config, e.g. "drive_a").
        category: Category ID (e.g. "movies").
        path: Full path on disk.
        media_type: "movie" or "tvshow".
        last_updated: ISO datetime of last update.
    """

    name: str
    disk: str
    category: str
    path: str
    media_type: str
    last_updated: str = field(default_factory=lambda: datetime.now(UTC).isoformat())


def _may_still_exist(path: Path) -> bool:
    """Return whether *path* is a folder, or cannot be told not to be one.

    Args:
        path: A media folder.

    Returns:
        ``False`` only when the filesystem answers that no folder is there.
    """
    try:
        return path.is_dir()
    except OSError:
        return True


class MediaIndex:
    """Indexer-backed dispatcher cache of all media across storage disks.

    Wraps ``personalscraper.indexer`` SQLite repositories.  Provides the
    lookup the former JSON-file implementation gave, by identity,
    delegating storage to ``media_item`` + ``item_attribute`` rows.

    ``load()`` and ``save()`` are intentional no-ops: the DB has its own
    lifecycle; explicit flushes are not needed.

    On first run (empty DB), if a ``Config`` is passed the constructor
    triggers an automatic full rebuild so that dispatch decisions are
    immediately accurate.  Subsequent instantiations with rows present
    skip the rebuild.

    The class implements the context manager protocol so it can be used
    with ``with MediaIndex(...) as idx:`` to guarantee the underlying
    SQLite connection is closed when the block exits.
    """

    def __init__(
        self,
        db_path: Path,
        *,
        config: Config | None = None,
        auto_rebuild: bool = True,
        event_bus: EventBus,
    ) -> None:
        """Open the configured indexer database.

        When *config* is supplied, ``config.indexer.db_path`` is the source of
        truth. Without *config*, *db_path* is used directly.

        If the DB is empty (no ``media_item`` rows) and ``config`` is
        supplied, a full rebuild is triggered automatically so that
        dispatch decisions are accurate from the very first run.

        Args:
            db_path: Path to the SQLite indexer database.
            config: Optional Config used for the automatic first-run rebuild.
                If None and the DB is empty, a warning is logged and the
                rebuild is skipped (manual rebuild required).
            auto_rebuild: Whether to rebuild an empty DB during construction.
                Dry-run callers disable this and wrap any preview rebuild in a
                rollbackable savepoint.
            event_bus: Required :class:`EventBus` forwarded to ``open_db`` so
                its pre-open free-space guard emits ``DiskFullWarning`` on
                the run's subscriber-wired bus.
        """
        configured_db_path = getattr(getattr(config, "indexer", None), "db_path", None)
        if isinstance(configured_db_path, Path):
            db_path = configured_db_path
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._db_path = db_path
        # Migrate under the indexer's lock before opening: one path for every library DB migration.
        ensure_library_schema(db_path)
        self._conn = open_db(db_path, event_bus=event_bus)

        log.info("indexer.dispatch.opened", db_path=str(db_path))

        # First-run detection: trigger an automatic rebuild when the DB is empty.
        row_count = self._conn.execute("SELECT COUNT(*) FROM media_item").fetchone()
        is_empty = (row_count[0] if row_count else 0) == 0

        if is_empty and auto_rebuild:
            if config is not None:
                log.info("indexer.config.no_index", message="Empty DB detected; triggering automatic rebuild.")
                self.rebuild(config.disks, categories=config.categories)
            else:
                log.warning(
                    "indexer.config.no_index",
                    message=("Empty DB detected but no Config provided to MediaIndex; manual rebuild required."),
                )
        elif is_empty:
            log.info("indexer.config.no_index", message="Empty DB detected; automatic rebuild disabled.")

    # ------------------------------------------------------------------
    # Connection lifecycle
    # ------------------------------------------------------------------

    def close(self) -> None:
        """Close the underlying SQLite connection.

        Safe to call multiple times: subsequent calls are no-ops.  After
        ``close()`` the instance must not be used for any further queries.
        """
        if not hasattr(self, "_conn"):
            return
        try:
            self._conn.close()
        except Exception as exc:  # noqa: BLE001 — defensive; log and swallow
            log.warning("media_index.close_error", error=str(exc), error_type=type(exc).__name__)

    def __enter__(self) -> MediaIndex:
        """Enter the context manager.

        Returns:
            This ``MediaIndex`` instance.
        """
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: object,
    ) -> None:
        """Exit the context manager and close the connection.

        Args:
            exc_type: Exception type, if any was raised inside the ``with`` block.
            exc_val: Exception instance, if any.
            exc_tb: Traceback object, if any.
        """
        self.close()

    def __del__(self) -> None:
        """Defensive finalizer: close the connection if the caller forgets.

        Called by the garbage collector when no more references exist.
        Should not be relied upon in production code — prefer the ``with``
        statement or an explicit ``close()`` call instead.
        """
        try:
            self.close()
        except Exception:  # noqa: BLE001 — __del__ must never raise
            pass

    def begin_preview(self) -> None:
        """Start a rollbackable preview transaction for dry-run index writes."""
        self._conn.execute("SAVEPOINT media_index_preview")

    def rollback_preview(self) -> None:
        """Rollback and release the dry-run preview transaction if active."""
        self._conn.execute("ROLLBACK TO SAVEPOINT media_index_preview")
        self._conn.execute("RELEASE SAVEPOINT media_index_preview")

    def find(self, name: str, media_type: str, media_dir: Path | None = None) -> IndexEntry | None:
        """Find the indexed folder of a medium, by its identity (:mod:`~personalscraper.core.same_medium`).

        A film found is REPLACED and a show is MERGED into, so a namesake is never one. In order: (1) a row sharing a
        provider id with the staged folder's NFO and agreeing on every provider both name, whatever its title; (2)
        the one row whose folder bears the very same name, unless an id or the year says it is another medium (the
        dispatch's identity guard then judges the two NFOs); (3) the one row whose kind, year and title agree, no
        provider being common. Anything else is not known: ``None``.

        Args:
            name: Media directory name to search.
            media_type: ``"movie"`` or ``"tvshow"`` to filter results.
            media_dir: Optional staging directory of the item being dispatched, whose NFO gives its ids.

        Returns:
            Matching IndexEntry, or None if not found.
        """
        kind = _media_type_to_kind(media_type)
        wanted = self._wanted(name, kind, media_dir)
        key = _normalize_key(name)

        proven: list[tuple[int, IndexEntry]] = []
        named: list[tuple[int, IndexEntry]] = []
        alike: list[tuple[int, IndexEntry]] = []
        for row, disk, path in item_repo.list_all_dispatch_items(self._conn):
            if row.kind != kind:
                continue
            held = item_repo.medium_of(row)
            if held.year is None:
                held = replace(held, year=parse_title_year(Path(path).name)[1])
            verdict = compare(wanted, held)
            same_folder = _normalize_key(Path(path).name) == key
            if verdict is Sameness.OTHER or not (verdict is not Sameness.UNKNOWN or same_folder):
                continue
            if not _target_year_matches(path, row.year):
                # A stored target folder of another year than its row is a stale attribute: never merged into.
                log.warning(
                    "indexer.dispatch.stale_target_rejected",
                    name=name,
                    media_type=media_type,
                    match_type="external_id" if verdict is Sameness.SAME else "exact",
                    title=row.title,
                    dispatch_path=path,
                    item_year=row.year,
                )
                continue
            entry = IndexEntry(
                name=row.title,
                disk=disk,
                category=row.category_id,
                path=path,
                media_type=media_type,
                last_updated=datetime.fromtimestamp(row.date_modified, tz=UTC).isoformat(),
            )
            bucket = proven if verdict is Sameness.SAME else named if same_folder else alike
            bucket.append((row.date_modified, entry))

        if proven:
            # Several rows recording one id are one medium in two folders: the newest is filed into.
            found, how = max(proven, key=lambda one: one[0])[1], "external_id"
        elif len(named) == 1:
            found, how = named[0][1], "exact"
        elif len(alike) == 1 and not named:
            found, how = alike[0][1], "title_year"
        else:
            log.info("indexer.dispatch.lookup_miss", name=name, media_type=media_type, alike=len(named) + len(alike))
            return None
        log.info(
            "indexer.dispatch.lookup_hit",
            name=name,
            media_type=media_type,
            match_type=how,
            title=found.name,
            disk=found.disk,
            category=found.category,
        )
        return found

    def _wanted(self, name: str, kind: MediaItemKind, media_dir: Path | None) -> Medium:
        """Say which medium a folder being filed holds: its name's title and year, its NFO's ids.

        Args:
            name: The folder's name.
            kind: Indexer kind (``"movie"`` or ``"show"``).
            media_dir: The staging folder, or ``None``.

        Returns:
            The medium.
        """
        title, year = parse_title_year(name)
        ids: frozenset[str] = frozenset()
        if media_dir is not None and media_dir.is_dir():
            meta, _status = _nfo_metadata_for_dir(media_dir, parse_title_year(media_dir.name)[0], kind == "show")
            ids = keys_of(
                {
                    provider: value
                    for provider in ("tvdb", "tmdb", "imdb")
                    # A placeholder id (« 0 », « None ») would join every unrelated row carrying it.
                    if (value := meta.get(f"{provider}_id"))
                    and str(value).strip().lower() not in INVALID_UNIQUEID_VALUES
                }
            )
        return Medium(kind, ids, (title,), year)

    def add(self, entry: IndexEntry) -> None:
        """Add or update an entry in the index.

        The row updated is the one :func:`item_repo.upsert` finds for it: by its
        provider id, by the folder it already owns, or alike in title, year and
        kind; otherwise a new row is inserted. A namesake's row is never taken.

        Writes three ``item_attribute`` rows:
        ``dispatch_normalized_title``, ``dispatch_disk``, and ``dispatch_path``; and the title and
        the year the folder's valid NFO names (``display_title``, ``display_year``), as a scan does:
        without them the medium just filed was called by its folder, which cannot hold a colon, until
        a later pass read it.

        Args:
            entry: Index entry to add (must use current canonical IDs).
        """
        now_ts = int(time.time())
        kind = _media_type_to_kind(entry.media_type)
        norm_key = _normalize_key(entry.name)

        # Insert a *rich* row via the shared :mod:`_item_stage` primitives
        # so dispatch never re-introduces the NULL-canonical-provider
        # degradation (lib-fold Phase 3, single-creator decision #4): the
        # provider is derived deterministically from the on-disk NFO's
        # provider IDs, not hard-coded NULL. When the destination directory
        # exists (the production run path, where ``entry.path`` is a real
        # post-move folder) its NFO is read; otherwise blank metadata yields
        # a deterministic ``canonical_provider`` of ``None`` *only when no ID
        # is present* — the correct rich-row result, not the prior bug.
        media_dir = Path(entry.path)
        is_tvshow = kind == "show"
        if media_dir.is_dir():
            # Resolve the NFO basename the same way ``scan_and_stage_dir``
            # does: the movie NFO is ``<year-stripped-title>.nfo``, so the
            # lookup title must be the parsed folder title (``parse_title_year``)
            # — NOT ``entry.name`` (which still carries the `` (YYYY)`` suffix
            # and would miss the on-disk ``The Godfather.nfo`` file, yielding a
            # spurious ``nfo_status="missing"`` + NULL canonical_provider).
            # (lib-fold PR#31 review M5.)
            nfo_title, _nfo_year = parse_title_year(media_dir.name)
            meta, nfo_status = _nfo_metadata_for_dir(media_dir, nfo_title, is_tvshow)
        else:
            meta = {
                "tmdb_id": None,
                "imdb_id": None,
                "tvdb_id": None,
                "canonical_provider": None,
                "ratings": [],
                "overview": None,
                "poster_url": None,
                "date_provider_read": None,
            }
            nfo_status = "missing"
        row = build_item_row(
            title=entry.name,
            kind=kind,
            # Parse the trailing ``(YYYY)`` (matching the scanner's
            # ``scan_and_stage_dir``) rather than a first-4-digit-anywhere
            # scan: a title with a year in its body (e.g. "Blade Runner 2049
            # (2017)") must store the release year 2017, not 2049, so
            # ``media_item.year`` stays consistent with the year the dispatch
            # guard parses from the folder name.
            year=parse_title_year(entry.name)[1],
            category_id=entry.category,
            tvdb_id=meta["tvdb_id"],
            tmdb_id=meta["tmdb_id"],
            imdb_id=meta["imdb_id"],
            nfo_default=meta["canonical_provider"],
            nfo_status=nfo_status,
            ratings=meta["ratings"],
            overview=meta["overview"],
            poster_url=meta["poster_url"],
            date_provider_read=meta["date_provider_read"],
        )
        row["date_created"] = now_ts
        row["date_modified"] = now_ts
        # The item already carrying this folder owns it, whatever its stored
        # title, once no provider id has matched: a title-only upsert missed
        # a drifted row and inserted a second item on the same dispatch_path.
        # ``upsert`` reuses the owner only when it is the same work (kind,
        # compatible year, no conflicting provider id).
        owner_id = item_repo.find_id_by_dispatch_path(self._conn, entry.path)
        try:
            item_id = item_repo.upsert(self._conn, MediaItemRow(**row), existing_id=owner_id, dispatch_path=entry.path)
        except item_repo.MissingProviderIdError:
            note_unidentified(self._conn, media_dir, entry.disk, kind, idless_reason(nfo_status), now_ts)
            return
        unidentified_repo.forget(self._conn, entry.path)

        # Write dispatch-specific attributes (upsert replaces on conflict).
        for key, value in (
            (_ATTR_DISPATCH_NORM_TITLE, norm_key),
            (_ATTR_DISPATCH_DISK, entry.disk),
            (_ATTR_DISPATCH_PATH, entry.path),
        ):
            item_repo.upsert_attr(self._conn, ItemAttributeRow(item_id=item_id, key=key, value=value))
        for key, named in valid_nfo_identity(Path(entry.path), kind == "show").items():
            item_repo.upsert_attr(self._conn, ItemAttributeRow(item_id=item_id, key=key, value=named))

    def rebuild(
        self,
        disk_configs: list[DiskConfig],
        categories: dict[str, CategoryConfig] | None = None,
    ) -> int:
        """Rebuild the index by scanning all mounted disks.

        Deletes all dispatch-attributed items from the DB, then re-walks each
        disk directory and re-stages each media dir via the shared
        ``_item_stage.scan_and_stage_dir`` (full rich rows — seasons, episodes,
        ``item_issue``). A row holding no provider id, and a row whose folder is
        there but cannot be staged back, are kept.

        Every category directory present on a disk is walked, whatever the
        disk's ``categories`` (they gate where NEW media go, not what is indexed).
        Resolves each on-disk category directory to a canonical category ID.
        When ``categories`` is supplied, the reverse map ``folder_name → id``
        is used first — required whenever the disk layout uses configurable
        French folder names (``series``, ``films``, ``emissions``) that differ
        from the canonical IDs.  Falls back to treating the directory name as
        the category ID for backward compatibility.

        Args:
            disk_configs: List of DiskConfig objects (Pydantic, from conf.models).
            categories: Optional categories dict (``id → CategoryConfig``)
                used to resolve on-disk ``folder_name`` back to the canonical
                category ID.

        Returns:
            Total number of entries indexed.
        """
        before = [(row, path) for row, _disk, path in item_repo.list_all_dispatch_items(self._conn)]
        own = own_folder_keys(self._conn)
        # A row holding no provider id is never removed: the walk could not create it again.
        kept = {row.id for row, _path in before if not item_repo.holds_provider_id(row.external_ids_json)}
        while True:
            doomed = [(row, path) for row, path in before if row.id not in kept]
            if not doomed:
                # Nothing to remove: no transaction, so no write lock held over the walk.
                staged = self._stage_disks(disk_configs, categories, own)
                break
            self._conn.execute("SAVEPOINT media_index_rebuild")
            for item_row, _path in doomed:
                item_repo.remove_by_id(self._conn, item_row.id)
            staged = self._stage_disks(disk_configs, categories, own)
            # A removed row whose folder is there but was not staged back (a missing
            # or half-written NFO, an I/O error) is restored and kept by a new pass.
            lost = {
                row.id
                for row, path in doomed
                if path and item_repo.dispatch_path_key(path) not in staged and _may_still_exist(Path(path))
            }
            if lost:
                self._conn.execute("ROLLBACK TO SAVEPOINT media_index_rebuild")
            self._conn.execute("RELEASE SAVEPOINT media_index_rebuild")
            if not lost:
                break
            kept |= lost

        log.info("index_rebuilt", entries=len(staged))
        return len(staged)

    def _stage_disks(
        self,
        disk_configs: list[DiskConfig],
        categories: dict[str, CategoryConfig] | None,
        own: frozenset[str],
    ) -> list[str]:
        """Stage every media folder of the mounted disks into the index.

        Args:
            disk_configs: List of DiskConfig objects.
            categories: Categories dict used to resolve a folder name back to its id.
            own: The key of every folder recorded as a medium's own before the rebuild.

        Returns:
            The :func:`item_repo.dispatch_path_key` of each folder staged.
        """
        # Build folder_name → category_id reverse map (one-shot per rebuild).
        folder_to_id: dict[str, str] = {}
        if categories:
            for cid, cat in categories.items():
                folder_to_id[cat.folder_name.lower()] = cid

        now_ts = int(time.time())
        staged: list[str] = []
        found: list[tuple[DiskConfig, str, MediaItemKind, Path]] = []
        for config in disk_configs:
            if not is_mounted(config.path):
                log.info("disk_not_mounted", disk=config.id)
                continue

            for category_dir in config.path.iterdir():
                if not category_dir.is_dir() or category_dir.name.startswith("."):
                    continue

                # Resolve dir name → canonical category ID. The disk's own
                # ``categories`` are NOT a filter here: they gate where NEW media
                # go, and a disk frozen to ``["audiobooks"]`` still holds series
                # whose new episodes land there — dropping them from a rebuild
                # loses every such item until the next full scan.
                resolved_id = folder_to_id.get(category_dir.name.lower())
                if resolved_id is None and (
                    category_dir.name in config.categories or category_dir.name in BUILTIN_CATEGORY_IDS
                ):
                    resolved_id = category_dir.name
                if resolved_id is None:
                    continue

                if resolved_id in NON_VIDEO_CATEGORY_IDS:
                    continue  # non-video categories (audiobooks) aren't dispatch-tracked

                kind: MediaItemKind = "show" if resolved_id in _SERIES_CATEGORY_IDS else "movie"

                found.extend((config, resolved_id, kind, media_dir) for media_dir in media_dirs_in(category_dir))

        # A medium's own folder is staged before any other folder naming its id: the rows went with the rebuild, and
        # the folder they recorded must come back as theirs.
        found.sort(key=lambda one: item_repo.dispatch_path_key(str(one[3])) not in own)
        for config, resolved_id, kind, media_dir in found:
            # Per-directory OSError guard: a single unreadable dir
            # (documented macFUSE/NTFS ghost-inode hazard) must NOT
            # abort the whole dispatch index build. Mirrors the sibling
            # ``_item_stage.stage_library_items`` try/except → warn →
            # continue (lib-fold PR#31 review M1).
            try:
                # Delegate to the shared item stage — produces rich rows
                # (canonical_provider derived from the NFO, seasons,
                # issues and the three dispatch_* flex attributes)
                # identical to ``library-index --mode full`` (lib-fold
                # single-creator cutover). Prior to this, the
                # per-directory write went through ``add()`` and
                # persisted a NULL canonical provider.
                item_id = scan_and_stage_dir(
                    self._conn,
                    media_dir,
                    disk_cfg=config,
                    category_id=resolved_id,
                    kind=kind,
                    now_s=now_ts,
                    disks=disk_configs,
                )
                if item_id is None:
                    continue
                staged.append(item_repo.dispatch_path_key(str(media_dir)))
                if item_repo.find_id_by_second_folder(self._conn, str(media_dir)) == item_id:
                    continue  # The medium is looked up by the name of its own folder.
                # Dispatch rows key on the FULL folder name (incl. year)
                # so the dispatch exact-match lookup (``find`` →
                # ``_normalize_key``) and ``add()`` dedup find them.
                # ``scan_and_stage_dir`` stores the YEAR-STRIPPED indexer
                # norm_title (golden/library-index parity); dispatch
                # overrides it here to its own full-name convention so a
                # later ``add()`` of the same item dedups instead of
                # inserting a duplicate ``media_item`` (lib-fold PR#31
                # review M2).
                item_repo.upsert_attr(
                    self._conn,
                    ItemAttributeRow(
                        item_id=item_id,
                        key=_ATTR_DISPATCH_NORM_TITLE,
                        value=_normalize_key(media_dir.name),
                    ),
                )
            except OSError:
                log.warning("dispatch_rebuild_item_error", media_dir=str(media_dir), exc_info=True)
                continue

        return staged

    @property
    def count(self) -> int:
        """Number of dispatch-attributed entries in the index."""
        # Count via the DB: number of items with dispatch_normalized_title attribute.
        row = self._conn.execute(
            "SELECT COUNT(*) FROM item_attribute WHERE key = ?",
            (_ATTR_DISPATCH_NORM_TITLE,),
        ).fetchone()
        return int(row[0]) if row else 0
