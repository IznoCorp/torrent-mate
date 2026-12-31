"""Repository for the ``media_item`` and ``item_attribute`` tables.

Provides CRUD operations for media items and their flexible attributes.
All write methods emit structlog events following the ``indexer.{component}.{action}``
convention (DESIGN §6.6).

Only raw ``sqlite3`` is used — no ORM.
"""

from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from personalscraper._fs_utils import name_key, name_variants
from personalscraper.core.listed_absent import listed_absent
from personalscraper.core.sqlite import is_mounted
from personalscraper.indexer.schema import ItemAttributeRow, MediaItemRow
from personalscraper.logger import get_logger
from personalscraper.nfo_utils import INVALID_UNIQUEID_VALUES

log = get_logger("indexer.item")

# Regex matching a trailing " (YYYY)" suffix on a title string.
# Accepts 0+ whitespace before the opening paren so that ``"Movie  (2020)"``,
# ``"Movie (2020)"``, and ``"Movie(2020)"`` all canonicalise to ``"Movie"``.
# Used by ``_canonical_title`` to normalise lookup keys.
_CANONICAL_RE = re.compile(r"\s*\(\d{4}\)$")

# Provider family → JSON path into ``media_item.external_ids_json`` for the
# series-level id. Whitelist used by :func:`find_by_external_id`: the provider
# name is interpolated into the ``json_extract`` path (which SQLite cannot
# parameterise), so only these keys may ever reach the SQL string — an unknown
# provider returns ``None`` rather than risking an injected path.
_EXTERNAL_ID_JSON_PATHS: dict[str, str] = {
    "tvdb": "$.tvdb.series_id",
    "tmdb": "$.tmdb.series_id",
    "imdb": "$.imdb.series_id",
}


def _canonical_title(title: str) -> str:
    """Strip a trailing `` (YYYY)`` suffix from *title* if present.

    Normalises both the stored title (post-migration 007) and the lookup key
    so that ``_upsert_media_item`` deduplicates by the base title regardless of
    whether the caller includes a release year in the title string.
    See migration 007 (``007_media_item_dedup.sql``) and DEV #53 for the
    dedup rationale.

    Args:
        title: Raw title, which may or may not end with `` (2020)``.

    Returns:
        The title without the trailing year suffix.
    """
    stripped = _CANONICAL_RE.sub("", title)
    return name_key(stripped)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


class MissingProviderIdError(Exception):
    """A ``media_item`` was about to be created holding no TVDB, TMDB or IMDB id."""


def holds_provider_id(external_ids_json: str | None) -> bool:
    """Return whether an ``external_ids_json`` value names at least one provider id.

    Args:
        external_ids_json: The column value; malformed or empty reads as no id.

    Returns:
        ``True`` when the TVDB, TMDB or IMDB series id is set and is not a placeholder.
    """
    try:
        ids = json.loads(external_ids_json or "{}")
        values = [str((ids.get(provider) or {}).get("series_id") or "") for provider in _EXTERNAL_ID_JSON_PATHS]
    except (json.JSONDecodeError, AttributeError):
        return False
    return any(value.strip().lower() not in INVALID_UNIQUEID_VALUES for value in values)


def _set_row_factory(conn: sqlite3.Connection) -> None:
    """Set ``conn.row_factory = sqlite3.Row`` before any SELECT.

    Args:
        conn: Open SQLite connection to configure.
    """
    conn.row_factory = sqlite3.Row


def _row_to_item(row: sqlite3.Row) -> MediaItemRow:
    """Convert a ``sqlite3.Row`` from ``media_item`` to a :class:`MediaItemRow`.

    Args:
        row: A row fetched with ``conn.row_factory = sqlite3.Row``.

    Returns:
        Populated :class:`MediaItemRow` instance.
    """
    return MediaItemRow(
        id=row["id"],
        kind=row["kind"],
        title=row["title"],
        title_sort=row["title_sort"],
        original_title=row["original_title"],
        year=row["year"],
        category_id=row["category_id"],
        external_ids_json=row["external_ids_json"],
        ratings_json=row["ratings_json"],
        canonical_provider=row["canonical_provider"],
        nfo_status=row["nfo_status"],
        artwork_json=row["artwork_json"],
        date_created=row["date_created"],
        date_modified=row["date_modified"],
        date_metadata_refreshed=row["date_metadata_refreshed"],
        is_locked=row["is_locked"],
        preferred_lang=row["preferred_lang"],
        overview=row["overview"],
        poster_url=row["poster_url"],
        date_provider_read=row["date_provider_read"],
    )


def _row_to_attr(row: sqlite3.Row) -> ItemAttributeRow:
    """Convert a ``sqlite3.Row`` from ``item_attribute`` to an :class:`ItemAttributeRow`.

    Args:
        row: A row fetched with ``conn.row_factory = sqlite3.Row``.

    Returns:
        Populated :class:`ItemAttributeRow` instance.
    """
    return ItemAttributeRow(
        item_id=row["item_id"],
        key=row["key"],
        value=row["value"],
    )


# ---------------------------------------------------------------------------
# media_item table operations
# ---------------------------------------------------------------------------


def insert(conn: sqlite3.Connection, row: MediaItemRow) -> int:
    """Insert a new media item and return the assigned rowid.

    Args:
        conn: Open SQLite connection.
        row: :class:`MediaItemRow` to insert.  The ``id`` field is ignored.

    Returns:
        The ``rowid`` (= ``id``) of the newly inserted row.

    Raises:
        sqlite3.IntegrityError: On constraint violation.
    """
    cursor = conn.execute(
        """
        INSERT INTO media_item (
            kind, title, title_sort, original_title, year, category_id,
            external_ids_json, ratings_json, canonical_provider,
            nfo_status, artwork_json,
            date_created, date_modified, date_metadata_refreshed,
            is_locked, preferred_lang,
            overview, poster_url, date_provider_read
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            row.kind,
            row.title,
            row.title_sort,
            row.original_title,
            row.year,
            row.category_id,
            row.external_ids_json,
            row.ratings_json,
            row.canonical_provider,
            row.nfo_status,
            row.artwork_json,
            row.date_created,
            row.date_modified,
            row.date_metadata_refreshed,
            row.is_locked,
            row.preferred_lang,
            row.overview,
            row.poster_url,
            row.date_provider_read,
        ),
    )
    rowid: int = cursor.lastrowid  # type: ignore[assignment]
    log.info("indexer.item.insert", title=row.title, kind=row.kind, rowid=rowid)
    return rowid


def get_by_id(conn: sqlite3.Connection, id: int) -> MediaItemRow | None:
    """Fetch a media item row by its primary key.

    Args:
        conn: Open SQLite connection.
        id: Primary key value.

    Returns:
        :class:`MediaItemRow` if found, ``None`` otherwise.
    """
    _set_row_factory(conn)
    row = conn.execute(
        "SELECT id, kind, title, title_sort, original_title, year, category_id, "
        "external_ids_json, ratings_json, canonical_provider, nfo_status, artwork_json, "
        "date_created, date_modified, date_metadata_refreshed, is_locked, preferred_lang, "
        "overview, poster_url, date_provider_read "
        "FROM media_item WHERE id = ?",
        (id,),
    ).fetchone()
    if row is None:
        return None
    return _row_to_item(row)


def find_by_external_id(
    conn: sqlite3.Connection,
    provider: str,
    series_id: str,
    kind: str,
) -> tuple[MediaItemRow, str, str] | None:
    """Find a media item by an external provider series id + dispatch attrs.

    Mirrors :func:`find_by_normalized_name` (identical return shape and
    ``item_attribute`` JOIN for the dispatch disk/path) but matches on a
    provider id stored in ``external_ids_json`` rather than the normalized
    title. The dispatch lookup uses this to recognise a show/movie already on
    disk under a *different* folder name (localized title, wrong year) as the
    same item, keying on the canonical provider id instead of the spelling —
    closing the "same TVDB id, two folders" split.

    The match is filtered by ``kind`` (a movie and a show never share an
    identity) and, on ties, returns the most-recently-modified row (consistent
    with :func:`find_by_normalized_name`).

    Args:
        conn: Open SQLite connection.
        provider: Provider family — one of ``"tvdb"``, ``"tmdb"``, ``"imdb"``.
            Any other value returns ``None`` (whitelist guard).
        series_id: The provider's series id, in string form.
        kind: ``'movie'`` or ``'show'``.

    Returns:
        A ``(MediaItemRow, dispatch_disk, dispatch_path)`` triple when found,
        or ``None`` when no matching item exists or ``provider`` is unknown.
    """
    json_path = _EXTERNAL_ID_JSON_PATHS.get(provider)
    if json_path is None:
        return None
    # Never match on a placeholder id (``0``/``None``): it would join every
    # unrelated row carrying the same leaked value and cause a false dispatch.
    if series_id.strip().lower() in INVALID_UNIQUEID_VALUES:
        return None
    _set_row_factory(conn)
    # Fetch up to two rows to detect (and surface) an ambiguous id — two on-disk
    # folders sharing one provider id, e.g. a pre-existing split.
    rows = conn.execute(
        "SELECT m.id, m.kind, m.title, m.title_sort, m.original_title, m.year, m.category_id, "
        "m.external_ids_json, m.ratings_json, m.canonical_provider, m.nfo_status, m.artwork_json, "
        "m.date_created, m.date_modified, m.date_metadata_refreshed, m.is_locked, m.preferred_lang, "
        "m.overview, m.poster_url, m.date_provider_read, "
        "a1.value AS dispatch_disk, a2.value AS dispatch_path "
        "FROM media_item m "
        "LEFT JOIN item_attribute a1 ON a1.item_id = m.id AND a1.key = ? "
        "LEFT JOIN item_attribute a2 ON a2.item_id = m.id AND a2.key = ? "
        f"WHERE CAST(json_extract(m.external_ids_json, '{json_path}') AS TEXT) = CAST(? AS TEXT) "
        "AND m.kind = ? "
        "ORDER BY m.date_modified DESC "
        "LIMIT 2",
        (_ATTR_DISPATCH_DISK, _ATTR_DISPATCH_PATH, series_id, kind),
    ).fetchall()
    if not rows:
        return None
    if len(rows) > 1:
        # Newest-modified wins (consistent with find_by_normalized_name), but
        # log the ambiguity so the operator can reconcile the duplicate folders.
        log.warning(
            "indexer.dispatch.external_id_ambiguous",
            provider=provider,
            series_id=series_id,
            kind=kind,
            matched=len(rows),
        )
    row = rows[0]
    item = _row_to_item(row)
    dispatch_disk: str = row["dispatch_disk"] or ""
    dispatch_path: str = row["dispatch_path"] or ""
    return (item, dispatch_disk, dispatch_path)


def _canonical_series_id(row: MediaItemRow) -> tuple[str, str] | None:
    """Return the ``(provider, series_id)`` pair that identifies *row*.

    A show is identified by its TVDB id unless its ``canonical_provider`` says
    TMDB; a movie by its TMDB id. A missing, malformed or placeholder id yields
    ``None`` (the caller falls back to the title).

    Args:
        row: The incoming :class:`MediaItemRow`.

    Returns:
        The provider family and its series id as a string, or ``None``.
    """
    if row.kind == "show" and row.canonical_provider != "tmdb":
        provider = "tvdb"
    else:
        provider = "tmdb"
    try:
        ids = json.loads(row.external_ids_json or "{}")
    except (json.JSONDecodeError, TypeError):
        return None
    family = ids.get(provider) if isinstance(ids, dict) else None
    series_id = family.get("series_id") if isinstance(family, dict) else None
    if series_id is None:
        return None
    text = str(series_id).strip()
    if text.lower() in INVALID_UNIQUEID_VALUES:
        return None
    return provider, text


def get_by_canonical_id(conn: sqlite3.Connection, row: MediaItemRow) -> MediaItemRow | Literal["ambiguous"] | None:
    """Find the one ``media_item`` row holding *row*'s canonical provider id.

    The canonical id is the TVDB id for a show (the TMDB id when its
    ``canonical_provider`` says ``tmdb``) and the TMDB id for a movie; only rows
    of the same ``kind`` match. Two or more holders are a known duplicate: the
    ambiguity is logged with their ids and never resolved here.

    Args:
        conn: Open SQLite connection.
        row: The incoming :class:`MediaItemRow`.

    Returns:
        The single holding row; ``"ambiguous"`` when two or more rows hold the
        id; ``None`` when *row* carries no usable id or no row holds it.
    """
    key = _canonical_series_id(row)
    if key is None:
        return None
    provider, series_id = key
    json_path = _EXTERNAL_ID_JSON_PATHS[provider]
    _set_row_factory(conn)
    rows = conn.execute(
        "SELECT id, kind, title, title_sort, original_title, year, category_id, "
        "external_ids_json, ratings_json, canonical_provider, nfo_status, artwork_json, "
        "date_created, date_modified, date_metadata_refreshed, is_locked, preferred_lang, "
        "overview, poster_url, date_provider_read "
        "FROM media_item "
        f"WHERE CAST(json_extract(external_ids_json, '{json_path}') AS TEXT) = CAST(? AS TEXT) "
        "AND kind = ? "
        "ORDER BY id",
        (series_id, row.kind),
    ).fetchall()
    if not rows:
        return None
    if len(rows) > 1:
        log.warning(
            "indexer.upsert.external_id_ambiguous",
            provider=provider,
            series_id=series_id,
            kind=row.kind,
            item_ids=[r["id"] for r in rows],
        )
        return "ambiguous"
    return _row_to_item(rows[0])


def _get_holder_at_dispatch_path(
    conn: sqlite3.Connection, row: MediaItemRow, dispatch_path: str
) -> MediaItemRow | None:
    """Pick, among the holders of *row*'s ambiguous canonical id, the one in *dispatch_path*.

    A re-scan of one holder's folder must update that holder: its stored title
    may carry « (YYYY) », which the title path misses, and a phantom row would
    then be inserted in its folder. The folder is the holder's
    ``item_attribute(dispatch_path)``, compared on :func:`dispatch_path_key`, so
    an NFD or case variant of the stored path still finds its holder.

    Args:
        conn: Open SQLite connection.
        row: The incoming :class:`MediaItemRow` (its canonical id has two or more holders).
        dispatch_path: The incoming media folder, as the caller stores it.

    Returns:
        The one holder whose ``dispatch_path`` matches *dispatch_path*; ``None``
        when none or several do.
    """
    key = _canonical_series_id(row)
    if key is None:
        return None
    provider, series_id = key
    json_path = _EXTERNAL_ID_JSON_PATHS[provider]
    _set_row_factory(conn)
    rows = conn.execute(
        "SELECT m.id, m.kind, m.title, m.title_sort, m.original_title, m.year, m.category_id, "
        "m.external_ids_json, m.ratings_json, m.canonical_provider, m.nfo_status, m.artwork_json, "
        "m.date_created, m.date_modified, m.date_metadata_refreshed, m.is_locked, m.preferred_lang, "
        "m.overview, m.poster_url, m.date_provider_read, a.value AS dispatch_path "
        "FROM media_item m "
        "JOIN item_attribute a ON a.item_id = m.id AND a.key = ? "
        f"WHERE CAST(json_extract(m.external_ids_json, '{json_path}') AS TEXT) = CAST(? AS TEXT) "
        "AND m.kind = ?",
        (_ATTR_DISPATCH_PATH, series_id, row.kind),
    ).fetchall()
    path_key = dispatch_path_key(dispatch_path)
    holders = [r for r in rows if dispatch_path_key(str(r["dispatch_path"])) == path_key]
    if len(holders) != 1:
        return None
    return _row_to_item(holders[0])


# ---------------------------------------------------------------------------
# item_attribute table operations
# ---------------------------------------------------------------------------


def upsert_attr(conn: sqlite3.Connection, row: ItemAttributeRow) -> int:
    """Upsert a flex attribute, replacing ``value`` on conflict.

    Args:
        conn: Open SQLite connection.
        row: :class:`ItemAttributeRow` to upsert.

    Returns:
        The ``rowid`` of the upserted row.
    """
    cursor = conn.execute(
        """
        INSERT INTO item_attribute (item_id, key, value)
        VALUES (?, ?, ?)
        ON CONFLICT(item_id, key) DO UPDATE SET value = excluded.value
        """,
        (row.item_id, row.key, row.value),
    )
    rowid: int = cursor.lastrowid  # type: ignore[assignment]
    if row.key == _ATTR_DISPATCH_PATH and row.value:
        # A folder is one item's own or another's second one, never both.
        forget_second_folder(conn, row.value)
    log.info("indexer.item.upsert_attr", item_id=row.item_id, key=row.key, rowid=rowid)
    return rowid


def get_attr(conn: sqlite3.Connection, item_id: int, key: str) -> ItemAttributeRow | None:
    """Fetch a single flex attribute by ``(item_id, key)``.

    Args:
        conn: Open SQLite connection.
        item_id: FK of the owning media item.
        key: Attribute key string.

    Returns:
        :class:`ItemAttributeRow` if found, ``None`` otherwise.
    """
    _set_row_factory(conn)
    row = conn.execute(
        "SELECT item_id, key, value FROM item_attribute WHERE item_id = ? AND key = ?",
        (item_id, key),
    ).fetchone()
    if row is None:
        return None
    return _row_to_attr(row)


# ---------------------------------------------------------------------------
# Dispatch-layer helpers
# ---------------------------------------------------------------------------

#: Attribute key for the config-level disk identifier stored by the dispatch
#: layer (e.g. ``"drive_a"``).  This is distinct from ``disk.label`` in the
#: DB, which is the volume display name.  The dispatch layer stores config IDs
#: so it can map back to ``DiskConfig`` objects without a secondary DB lookup.
_ATTR_DISPATCH_DISK = "dispatch_disk"

#: Attribute key for the full filesystem path of the media item root directory
#: as seen by the dispatch layer (e.g. ``"/Volumes/Disk1/movies/Inception (2010)"``).
_ATTR_DISPATCH_PATH = "dispatch_path"
#: The same key, for a service of the application that writes an item.
ATTR_DISPATCH_PATH = _ATTR_DISPATCH_PATH

#: Attribute key for the NFC-normalized, lowercased title used as the dispatch
#: lookup key.  Stored as an attribute so that cross-filesystem Unicode
#: normalization differences (APFS precomposed vs NTFS decomposed) are resolved
#: at write time rather than at query time (SQLite's ``lower()`` is ASCII-only
#: and does not perform Unicode NFC normalization).
_ATTR_DISPATCH_NORM_TITLE = "dispatch_normalized_title"

#: Attribute key for the folder's title as its NFO spells it (colon included): the one every screen says.
#: ``media_item.title`` stays the folder's, which the filesystem forces to drop what it refuses (row 413).
#: ``NULL`` when the NFO names another title: the folder bears the one the person chose, and it is said.
#: Read by ``library_view`` ahead of ``title``.
_ATTR_DISPLAY_TITLE = "display_title"

#: Attribute key for the year the same NFO names, when the folder names none: one medium is shown under one
#: identity, never its sheet's year beside its folder's title. ``media_item.year`` stays the folder's.
_ATTR_DISPLAY_YEAR = "display_year"

#: Attribute key for the other titles the NFO names (its title when the folder says another, its original title),
#: one a line: a search finds the medium by them, no screen says them.
_ATTR_OTHER_TITLES = "other_titles"

#: Attribute key for the instant a correction made the folder this medium's (epoch seconds). ``media_item.date_created``
#: keeps the date the video entered the library, which says nothing of what the new medium was already asked for.
_ATTR_REIDENTIFIED_AT = "reidentified_at"


def shown_title_sql(item: str) -> str:
    """Spell the title every screen says of an item: the one its NFO spells whole, else the stored one.

    A query whose title a person reads selects this, never ``media_item.title`` alone: one medium has one title,
    whichever screen, report or journal names it.

    Args:
        item: The name ``media_item`` has in the query.

    Returns:
        The SQL expression.
    """
    return (
        f"COALESCE((SELECT NULLIF(shown.value, '') FROM item_attribute shown"
        f" WHERE shown.item_id = {item}.id AND shown.key = '{_ATTR_DISPLAY_TITLE}'), {item}.title)"
    )


def shown_year_sql(item: str) -> str:
    """Spell the year every screen says of an item: the stored one, else the one its NFO names.

    Args:
        item: The name ``media_item`` has in the query.

    Returns:
        The SQL expression.
    """
    return (
        f"COALESCE({item}.year, (SELECT CAST(NULLIF(dated.value, '') AS INTEGER) FROM item_attribute dated"
        f" WHERE dated.item_id = {item}.id AND dated.key = '{_ATTR_DISPLAY_YEAR}'))"
    )


#: Prefix of the attribute keys that record the OTHER folders of an item: the same provider id read from the
#: NFO of a folder that is not the item's own (:data:`_ATTR_DISPATCH_PATH`). One key per folder, its value the path.
_ATTR_SECOND_FOLDER_PREFIX = "second_folder:"


def _merge_external_ids(existing_json: str | None, incoming_json: str | None) -> str:
    """Merge provider-id families, the incoming (NFO-derived) side winning.

    An NFO id correction must propagate to an existing row (live incident
    2026-07-15: « New Girl » kept tmdb=248682 — Rabe Rudi — forever after the
    NFO was fixed, so every rescrape downloaded the wrong artwork), while an
    id-less caller (dispatch media-index path, ``"{}"``) must never clobber
    backfilled families. Per-family overlay gives both: incoming families
    replace their counterpart, families the incoming side lacks survive.

    Args:
        existing_json: The stored ``external_ids_json`` (may be ``None``).
        incoming_json: The caller's ``external_ids_json`` (may be ``None``).

    Returns:
        The merged JSON string (``"{}"`` when both sides are empty).
    """

    def _load(raw: str | None) -> dict[str, object]:
        if not raw:
            return {}
        try:
            parsed = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            return {}
        return parsed if isinstance(parsed, dict) else {}

    existing = _load(existing_json)
    incoming = _load(incoming_json)
    if not incoming:
        return existing_json if (existing and existing_json) else "{}"
    return json.dumps({**existing, **incoming})


def _provider_ids(raw: str | None) -> dict[str, str]:
    """Flatten an ``external_ids_json`` to ``"family.key" → id``, empty values dropped.

    Args:
        raw: The stored JSON, or ``None``.

    Returns:
        The ids, e.g. ``{"tmdb.series_id": "97546"}``.
    """
    try:
        parsed = json.loads(raw) if raw else {}
    except (json.JSONDecodeError, TypeError):
        return {}
    flat: dict[str, str] = {}
    for family, value in parsed.items() if isinstance(parsed, dict) else ():
        if isinstance(value, dict):
            flat.update({f"{family}.{key}": str(v) for key, v in value.items() if v not in (None, "")})
        elif value not in (None, ""):
            flat[str(family)] = str(value)
    return flat


def _same_work(owner: MediaItemRow, row: MediaItemRow) -> bool:
    """Return whether *row* may update *owner*: same kind, year-compatible, no conflicting id.

    Year-compatible is the rule of :func:`get_by_title_kind_year`: equal, or
    either side unknown. A provider naming one id on *owner* and another on
    *row* means two works sharing a folder, whatever the kind and year say.

    Args:
        owner: The stored row.
        row: The incoming row.

    Returns:
        ``True`` when both describe the same work.
    """
    if owner.kind != row.kind or not (owner.year is None or row.year is None or owner.year == row.year):
        return False
    owner_ids = _provider_ids(owner.external_ids_json)
    return all(owner_ids.get(key, value) == value for key, value in _provider_ids(row.external_ids_json).items())


@dataclass(frozen=True)
class ItemMatch:
    """The row an incoming one updates, as :func:`match_existing` found it.

    Attributes:
        row: The stored row, ``None`` when the incoming one is a new medium.
        matched_by: What found it: ``"provider_id"``, ``"dispatch_path"``, ``"folder_owner"`` or ``"title"``.
    """

    row: MediaItemRow | None
    matched_by: str


def _left_its_folder(conn: sqlite3.Connection, item_id: int, dispatch_path: str | None) -> bool:
    """Whether a stored row's folder became the one being written: a correction, not a second folder.

    Args:
        conn: Open SQLite connection.
        item_id: The stored row.
        dispatch_path: The media folder being written, or ``None``.

    Returns:
        ``True`` when the row records that very folder, or one its mounted disk no longer lists.
    """
    recorded = get_attr(conn, item_id, _ATTR_DISPATCH_PATH)
    if dispatch_path is None or recorded is None or not recorded.value:
        return False
    if dispatch_path_key(recorded.value) == dispatch_path_key(dispatch_path):
        return True
    mounts = [str(row[0]) for row in conn.execute("SELECT mount_path FROM disk WHERE mount_path IS NOT NULL")]
    mount = next((Path(one) for one in mounts if Path(recorded.value).is_relative_to(one)), None)
    return mount is not None and is_mounted(mount) and listed_absent(Path(recorded.value), mount)


def match_existing(
    conn: sqlite3.Connection, row: MediaItemRow, *, existing_id: int | None = None, dispatch_path: str | None = None
) -> ItemMatch:
    """Find the stored row an incoming one names, writing nothing: the lookup of :func:`upsert`, whose rules it holds.

    Args:
        conn: Open SQLite connection.
        row: The incoming row.
        existing_id: PK of the row owning the caller's media folder, or ``None``.
        dispatch_path: The media folder being written, or ``None``.

    Returns:
        The match.
    """
    canonical = _canonical_title(row.title)
    by_id = get_by_canonical_id(conn, row)
    if isinstance(by_id, MediaItemRow) and by_id.year is not None and row.year is not None and by_id.year != row.year:
        # One id, two explicit years: folding them would leave one row whose year and
        # dispatch target contradict each other, so the title path keeps them
        # apart as before — the same year-compatibility rule it applies.
        named = {
            "title": canonical,
            "kind": row.kind,
            "item_id": by_id.id,
            "stored_year": by_id.year,
            "incoming_year": row.year,
        }
        if _left_its_folder(conn, by_id.id, dispatch_path):
            log.info("indexer.upsert.corrected_folder_new_row", **named)
        else:
            log.warning("indexer.upsert.external_id_year_mismatch", **named)
        by_id = None
    matched_by = "provider_id"
    if by_id == "ambiguous":
        by_id = _get_holder_at_dispatch_path(conn, row, dispatch_path) if dispatch_path else None
        matched_by = "dispatch_path"
    existing = by_id if isinstance(by_id, MediaItemRow) else None
    if existing is None and existing_id is not None:
        existing = get_by_id(conn, existing_id)
        if existing is not None and not _same_work(existing, row):
            # The folder's owner is another work (another kind, a remake with
            # another explicit year, or another provider id sharing the path):
            # updating it would overwrite that row with this one. The title
            # lookup below decides instead.
            log.info(
                "indexer.item.folder_owner_mismatch",
                owner_id=existing.id,
                owner_kind=existing.kind,
                owner_year=existing.year,
                kind=row.kind,
                year=row.year,
            )
            existing = None
        if existing is not None:
            matched_by = "folder_owner"
    if existing is None:
        matched_by = "title"
        existing = get_by_title_kind_year(conn, canonical, row.kind, row.year)
        if existing is not None and existing.id != existing_id and not _same_work(existing, row):
            # The same title, kind and year, and a provider naming another id on each side, in another
            # folder than the row's own: two films (a remake sharing its original's year, a homonym) that
            # nothing but their ids tells apart (K2). The folder's own row is not concerned: one folder
            # holds one film, so another id on it is the NFO's correction and updates that row.
            log.info(
                "indexer.item.title_match_id_conflict",
                owner_id=existing.id,
                title=canonical,
                kind=row.kind,
                year=row.year,
            )
            existing = None
    return ItemMatch(existing, matched_by)


def upsert(
    conn: sqlite3.Connection,
    row: MediaItemRow,
    *,
    existing_id: int | None = None,
    dispatch_path: str | None = None,
    match: ItemMatch | None = None,
) -> int:
    """Insert or update a :class:`MediaItemRow`, found by provider id, then by its folder's owner, then by title.

    The existing row is first looked up by the incoming row's canonical provider
    id (:func:`get_by_canonical_id`): when exactly one row of the same kind holds
    it and its year is compatible (equal, or either side ``NULL``), that row is
    updated, whatever its stored title — a stored « Title (YYYY) » no longer lets
    a canonical-title phantom be inserted beside it. When the incoming row
    carries no id, when no row holds it, or when the single holder has another
    explicit year (logged), the folder owner then the title path below run. When two or
    more rows hold it (a known duplicate, logged and never merged), the one
    holder whose ``dispatch_path`` attribute equals the caller's *dispatch_path*
    is updated — a re-scan of its own folder, whose stored title may carry
    « (YYYY) » that the title path would miss; with no *dispatch_path*, or none
    or several holders in that folder, the folder owner then the title path run.

    A row found by id keeps its stored title, unless it is also the caller's
    folder owner (*existing_id*): the folder's own row is healed to the
    canonical title whichever lookup found it.

    The title path never takes another folder's row for the incoming one when a provider names another id
    on each side (:func:`_same_work`): two films of the same title, kind and year are two rows, told apart by their ids
    (K2, ``UNIQUE(title, kind, year)`` went with the baseline).

    The title path performs a SELECT-then-UPDATE-or-INSERT keyed by the canonicalised title
    (:func:`_canonical_title` strips a trailing `` (YYYY)``), the kind, and a
    *year-compatible* match (see :func:`get_by_title_kind_year`).  A remake and
    its original share a base title but carry *different explicit* years, so they
    stay distinct rows — preventing the dispatch_path collision where the revival
    (e.g. ``"Scrubs (2026)"``) would otherwise collapse into the original
    (``"Scrubs (2001)"``) and inherit its on-disk folder.  The DEV #53 case
    (``"Inception (2010)"`` vs ``"Inception"``, one side year-less) still merges.

    When a year-compatible row already exists, ``category_id`` and
    ``date_modified`` are refreshed, and ``date_metadata_refreshed`` is updated
    via ``COALESCE(?, date_metadata_refreshed)`` — a non-None value (a scanner
    valid-NFO re-scan carrying the scan epoch) overwrites it, while a None value
    (e.g. the dispatch re-index path, which does not pass a scan epoch) PRESERVES
    the existing timestamp rather than clobbering it. ``overview``,
    ``poster_url`` and ``date_provider_read`` follow the same COALESCE rule: a
    re-scan that read no NFO keeps the facts already stored. Otherwise a new
    row is inserted with the canonicalised title.

    When no provider id matched and *existing_id* names a row (the caller
    already knows which item owns the media folder — see
    :func:`find_id_by_dispatch_path`), that row is updated whatever its stored
    title, and its title is healed to the canonical one. Matching by title
    alone split a folder in two whenever the stored title had drifted (a
    year-suffixed title written by the dispatch re-index): the year-stripped
    lookup missed it and a second row was inserted on the same
    ``dispatch_path``. The owner is reused only when it is the same work
    (same kind, year-compatible, no provider naming another id): a remake
    sharing the path with its original falls back to the title lookup rather
    than overwrite the other row.

    Args:
        conn: Open SQLite connection.
        row: :class:`MediaItemRow` to upsert.  The ``id`` field is ignored;
            ``title`` may carry a trailing `` (YYYY)`` suffix which will be
            stripped before storage.  ``year`` disambiguates same-title remakes.
        existing_id: PK of the row owning the caller's media folder, updated
            when no provider id matched, bypassing the title lookup; ``None``,
            an id that no longer exists, or a row of another work (kind,
            explicit year, provider id) keeps the title lookup.
        dispatch_path: The media folder being written, as the caller stores it
            in ``item_attribute(dispatch_path)``; only consulted when the
            canonical id is ambiguous (compared on :func:`dispatch_path_key`). ``None`` when the caller has no folder.
        match: What :func:`match_existing` already found for this very row; ``None`` looks it up here.

    Returns:
        The ``rowid`` (= ``id``) of the inserted or updated row.
    """
    canonical = _canonical_title(row.title)
    if match is None:
        match = match_existing(conn, row, existing_id=existing_id, dispatch_path=dispatch_path)
    existing, matched_by = match.row, match.matched_by
    matched_by_id = existing is not None and matched_by in ("provider_id", "dispatch_path")
    if existing is not None and existing.id == existing_id and existing.title != canonical:
        # The folder's own row is healed to the canonical title, whichever
        # lookup found it; a row found by id outside the folder keeps its
        # stored title.
        conn.execute("UPDATE media_item SET title = ? WHERE id = ?", (canonical, existing.id))
    if existing is not None:
        # A year-less incoming item is ambiguous only when it matched an
        # *explicit*-year row (no year-less row existed to absorb it) while
        # several explicit-year remakes share its canonical title — then it
        # could belong to any of them. When a year-less row exists it merges
        # into that one deterministically (unambiguous), so no warning fires.
        # A match by provider id is not a guess: no warning either.
        if not matched_by_id and row.year is None and existing.year is not None:
            siblings: int = conn.execute(
                "SELECT COUNT(*) FROM media_item WHERE title = ? AND kind = ?",
                (canonical, row.kind),
            ).fetchone()[0]
            if siblings > 1:
                log.warning(
                    "indexer.item.ambiguous_yearless_match",
                    title=canonical,
                    kind=row.kind,
                    candidates=siblings,
                    merged_into=existing.id,
                )
        # ``artwork_json`` / ``nfo_status`` refresh on every re-scan (COALESCE:
        # a caller that does not compute them — e.g. the dispatch media-index
        # path — passes None and PRESERVES the stored value). They used to be
        # written at INSERT only, so an item whose artwork changed after its
        # first indexing kept a stale artwork_json forever (prod: 28 items
        # reported poster-less while their posters sat on disk).
        if existing.year is None and row.year is not None:
            # Heal a year-less survivor by backfilling the first explicit year
            # seen, so a later *different*-year remake splits into its own row
            # instead of being absorbed by the NULL-year "merge magnet".
            conn.execute(
                "UPDATE media_item SET category_id = ?, date_modified = ?, year = ?,"
                " artwork_json = COALESCE(?, artwork_json),"
                " nfo_status = COALESCE(?, nfo_status),"
                " external_ids_json = ?,"
                " date_metadata_refreshed = COALESCE(?, date_metadata_refreshed),"
                " overview = COALESCE(?, overview),"
                " poster_url = COALESCE(?, poster_url),"
                " date_provider_read = COALESCE(?, date_provider_read) WHERE id = ?",
                (
                    row.category_id,
                    row.date_modified,
                    row.year,
                    row.artwork_json,
                    row.nfo_status,
                    _merge_external_ids(existing.external_ids_json, row.external_ids_json),
                    row.date_metadata_refreshed,
                    row.overview,
                    row.poster_url,
                    row.date_provider_read,
                    existing.id,
                ),
            )
        else:
            conn.execute(
                "UPDATE media_item SET category_id = ?, date_modified = ?,"
                " artwork_json = COALESCE(?, artwork_json),"
                " nfo_status = COALESCE(?, nfo_status),"
                " external_ids_json = ?,"
                " date_metadata_refreshed = COALESCE(?, date_metadata_refreshed),"
                " overview = COALESCE(?, overview),"
                " poster_url = COALESCE(?, poster_url),"
                " date_provider_read = COALESCE(?, date_provider_read) WHERE id = ?",
                (
                    row.category_id,
                    row.date_modified,
                    row.artwork_json,
                    row.nfo_status,
                    _merge_external_ids(existing.external_ids_json, row.external_ids_json),
                    row.date_metadata_refreshed,
                    row.overview,
                    row.poster_url,
                    row.date_provider_read,
                    existing.id,
                ),
            )
        log.info(
            "indexer.item.upsert_update",
            title=canonical,
            kind=row.kind,
            id=existing.id,
            matched_by=matched_by,
        )
        return existing.id
    if not holds_provider_id(row.external_ids_json):
        raise MissingProviderIdError(canonical)
    cursor = conn.execute(
        """
        INSERT INTO media_item (
            kind, title, title_sort, original_title, year, category_id,
            external_ids_json, ratings_json, canonical_provider,
            nfo_status, artwork_json,
            date_created, date_modified, date_metadata_refreshed,
            is_locked, preferred_lang,
            overview, poster_url, date_provider_read
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            row.kind,
            canonical,
            row.title_sort,
            row.original_title,
            row.year,
            row.category_id,
            row.external_ids_json,
            row.ratings_json,
            row.canonical_provider,
            row.nfo_status,
            row.artwork_json,
            row.date_created,
            row.date_modified,
            row.date_metadata_refreshed,
            row.is_locked,
            row.preferred_lang,
            row.overview,
            row.poster_url,
            row.date_provider_read,
        ),
    )
    rowid: int = cursor.lastrowid  # type: ignore[assignment]
    log.info("indexer.item.upsert_insert", title=canonical, kind=row.kind, rowid=rowid)
    return rowid


def get_by_title_kind_year(
    conn: sqlite3.Connection,
    title: str,
    kind: str,
    year: int | None,
) -> MediaItemRow | None:
    """Fetch a media item by ``(title, kind)`` with *year-compatible* matching.

    Canonicalises *title* (strips a trailing `` (YYYY)``) then matches a row of
    the same ``(canonical_title, kind)`` whose ``year`` is **compatible** with
    *year*: equal, or either side ``NULL``.  A remake and its original share a
    base title but carry *different explicit* years, so they never match each
    other here — this is what keeps ``"Scrubs (2026)"`` (tvdb 465690) from
    collapsing into ``"Scrubs (2001)"`` (tvdb 76156) and inheriting the wrong
    dispatch folder.  The DEV #53 case (``"Inception (2010)"`` vs ``"Inception"``,
    one side ``NULL``) still merges.  On ties the exact-year row wins, then a
    year-less row, then the most-recently-modified.

    Args:
        conn: Open SQLite connection.
        title: Display title, possibly with a trailing `` (YYYY)`` suffix.
        kind: ``'movie'`` or ``'show'``.
        year: Release year of the item being looked up, or ``None`` when unknown.

    Returns:
        :class:`MediaItemRow` if a year-compatible row exists, ``None`` otherwise.
    """
    canonical = _canonical_title(title)
    spellings = sorted(name_variants(canonical))
    placeholders = ", ".join("?" * len(spellings))
    _set_row_factory(conn)
    row = conn.execute(
        "SELECT id, kind, title, title_sort, original_title, year, category_id, "
        "external_ids_json, ratings_json, canonical_provider, nfo_status, artwork_json, "
        "date_created, date_modified, date_metadata_refreshed, is_locked, preferred_lang, "
        "overview, poster_url, date_provider_read "
        "FROM media_item "
        # Rows stored before the U+F025 fold keep the private-use spelling: match both.
        f"WHERE title IN ({placeholders}) AND kind = ? "
        # Year-compatible: the incoming year is unknown, the stored year is
        # unknown, or they match exactly.  Two *different explicit* years never
        # match — that is the remake / revival split.
        "AND (? IS NULL OR year IS NULL OR year = ?) "
        # Prefer an exact-year row, then a year-less row, then the newest.
        "ORDER BY (year IS NOT ?), date_modified DESC "
        "LIMIT 1",
        (*spellings, kind, year, year, year),
    ).fetchone()
    if row is None:
        return None
    return _row_to_item(row)


def dispatch_path_key(path: str) -> str:
    """Return the comparison key of a media folder path: NFC, then casefolded.

    The dispatch writes a path NFC; an HFS+ walk reads it back NFD; the volume
    is case-insensitive, so a case variant names the same folder. Byte-wise,
    all three differ and the folder's owner is missed.

    Args:
        path: A ``dispatch_path`` as stored or as walked.

    Returns:
        The key two spellings of one folder share.
    """
    return unicodedata.normalize("NFC", path).casefold()


def _like_skeleton(path: str) -> str:
    r"""Return a ``LIKE`` pattern every spelling of *path* matches (``ESCAPE '\'``).

    ASCII characters stay literal (``LIKE`` already folds ASCII case); each run
    of non-ASCII characters becomes ``%``, which also covers the base letter
    plus combining mark an NFD spelling holds. The pattern only narrows the
    candidates: :func:`dispatch_path_key` decides.

    Args:
        path: The path looked up.

    Returns:
        The pattern.
    """
    parts: list[str] = []
    for char in unicodedata.normalize("NFC", path):
        if not char.isascii():
            if not parts or parts[-1] != "%":
                parts.append("%")
        elif char in "%_\\":
            parts.append("\\" + char)
        else:
            parts.append(char)
    return "".join(parts)


def _second_folder_attr(path: str) -> str:
    """Return the attribute key that records *path* as a medium's second folder.

    Args:
        path: The media folder, in any spelling.

    Returns:
        The key, one per folder (:func:`dispatch_path_key`).
    """
    return f"{_ATTR_SECOND_FOLDER_PREFIX}{dispatch_path_key(path)}"


def record_second_folder(conn: sqlite3.Connection, item_id: int, path: str) -> None:
    """Record that a folder holds the medium of an item whose own folder is another one.

    Args:
        conn: Open SQLite connection.
        item_id: The item.
        path: The second folder.
    """
    key = _second_folder_attr(path)
    conn.execute("DELETE FROM item_attribute WHERE key = ? AND item_id <> ?", (key, item_id))
    upsert_attr(conn, ItemAttributeRow(item_id=item_id, key=key, value=path))


def forget_second_folder(conn: sqlite3.Connection, path: str) -> None:
    """Drop what :func:`record_second_folder` wrote of a folder, whichever item holds it.

    Args:
        conn: Open SQLite connection.
        path: The folder.
    """
    conn.execute("DELETE FROM item_attribute WHERE key = ?", (_second_folder_attr(path),))


def second_folders(conn: sqlite3.Connection) -> list[tuple[int, str]]:
    """List every second folder recorded.

    Args:
        conn: Open SQLite connection.

    Returns:
        ``(item_id, folder)`` pairs.
    """
    rows = conn.execute(
        "SELECT item_id, value FROM item_attribute WHERE key >= ? AND key < ? AND value IS NOT NULL",
        (_ATTR_SECOND_FOLDER_PREFIX, _ATTR_SECOND_FOLDER_PREFIX[:-1] + chr(ord(_ATTR_SECOND_FOLDER_PREFIX[-1]) + 1)),
    )
    return [(int(row[0]), str(row[1])) for row in rows]


def find_id_by_second_folder(conn: sqlite3.Connection, path: str) -> int | None:
    """Return the item a folder is recorded as a second folder of.

    Args:
        conn: Open SQLite connection.
        path: The folder, in any spelling.

    Returns:
        The ``media_item.id``, or ``None``.
    """
    row = conn.execute("SELECT item_id FROM item_attribute WHERE key = ?", (_second_folder_attr(path),)).fetchone()
    return int(row[0]) if row is not None else None


def hold_one_id(first: str | None, second: str | None) -> bool:
    """Say whether two ``external_ids_json`` name one same provider id.

    Args:
        first: The one.
        second: The other.

    Returns:
        ``True`` when a provider gives the same id on both sides.
    """
    ours, theirs = _provider_ids(first), _provider_ids(second)
    return any(theirs.get(provider) == value for provider, value in ours.items())


def ids_by_dispatch_path(conn: sqlite3.Connection, dispatch_path: str) -> list[int]:
    """Return every item recording a media folder as its own.

    Args:
        conn: Open SQLite connection.
        dispatch_path: The folder, in any spelling.

    Returns:
        Their ids.
    """
    key = dispatch_path_key(dispatch_path)
    rows = conn.execute(
        "SELECT item_id, value FROM item_attribute WHERE key = ? AND value LIKE ? ESCAPE '\\'",
        (_ATTR_DISPATCH_PATH, _like_skeleton(dispatch_path)),
    ).fetchall()
    return [int(row[0]) for row in rows if dispatch_path_key(str(row[1])) == key]


def ids_filed_nowhere_but_below(conn: sqlite3.Connection, folder: str) -> list[int]:
    """Return every item recording a folder as its own that has no live file filed anywhere else.

    For a folder that is gone: the rows of what was in it stay until a scan strikes them, so only a file filed
    elsewhere keeps its item.

    Args:
        conn: Open SQLite connection.
        folder: The folder, as the item records it.

    Returns:
        Their ids.
    """
    below = f"{folder}/"
    rows = conn.execute(
        "SELECT a.item_id FROM item_attribute a WHERE a.key = ? AND a.value = ? AND NOT EXISTS"
        " (SELECT 1 FROM media_release r JOIN media_file f ON f.release_id = r.id"
        " JOIN path p ON p.id = f.path_id JOIN disk d ON d.id = p.disk_id"
        " LEFT JOIN episode e ON e.id = r.episode_id LEFT JOIN season s ON s.id = e.season_id"
        " WHERE f.deleted_at IS NULL AND (r.item_id = a.item_id OR s.item_id = a.item_id)"
        " AND substr(d.mount_path || '/' || p.rel_path || '/', 1, ?) != ?)",
        (_ATTR_DISPATCH_PATH, folder, len(below), below),
    ).fetchall()
    return [int(row[0]) for row in rows]


def name_by_folder(conn: sqlite3.Connection, item_id: int, title: str, year: int | None) -> None:
    """Name an item by the folder that becomes its own: a medium's title is its folder's.

    What the NFO of the folder it leaves added to its title goes too. The next scan of the folder reads its NFO.

    Args:
        conn: Open SQLite connection.
        item_id: The item.
        title: The title the folder names.
        year: The year it names; ``None`` leaves the one the item has.
    """
    canonical = _canonical_title(title)
    conn.execute(
        "UPDATE media_item SET title = ?, year = COALESCE(?, year) WHERE id = ?",
        (canonical, year, item_id),
    )
    conn.execute(
        "UPDATE item_attribute SET value = ? WHERE item_id = ? AND key = ?",
        (name_key(title).lower().strip(), item_id, _ATTR_DISPATCH_NORM_TITLE),
    )
    conn.execute(
        "DELETE FROM item_attribute WHERE item_id = ? AND key IN (?, ?, ?)",
        (item_id, _ATTR_DISPLAY_TITLE, _ATTR_DISPLAY_YEAR, _ATTR_OTHER_TITLES),
    )


def withdraw_folder(conn: sqlite3.Connection, path: str, item_id: int, external_ids_json: str | None) -> None:
    """Take a folder back from the other items recording it as their own, when its NFO names another medium than them.

    A folder is one medium's. An item still recording it would keep its files, and deleting that item would delete
    the folder. The next folder scanned that names the item's id becomes its own. An item whose ids do not contradict
    the folder's is left as it is.

    Args:
        conn: Open SQLite connection.
        path: The folder, in any spelling.
        item_id: The item the folder is recorded for.
        external_ids_json: The ids its NFO names.
    """
    named = _provider_ids(external_ids_json)
    for other in ids_by_dispatch_path(conn, path):
        row = get_by_id(conn, other) if other != item_id else None
        if row is None or hold_one_id(row.external_ids_json, external_ids_json):
            continue
        if named.keys().isdisjoint(_provider_ids(row.external_ids_json)):
            continue
        conn.execute(
            "DELETE FROM item_attribute WHERE item_id = ? AND key IN (?, ?, ?)",
            (other, _ATTR_DISPATCH_PATH, _ATTR_DISPATCH_DISK, _ATTR_DISPATCH_NORM_TITLE),
        )
        log.info("indexer.item.folder_withdrawn", item_id=other, folder=path, given_to=item_id)


def find_id_by_dispatch_path(conn: sqlite3.Connection, dispatch_path: str) -> int | None:
    """Return the id of the item that owns a media folder, by its ``dispatch_path``.

    A folder is one work: the item carrying its ``dispatch_path`` is the one a
    re-scan of that folder must update. Should several rows carry it (a split
    left by an older build), the oldest wins — the one the merge keeps. Paths
    compare on :func:`dispatch_path_key`, so an NFD or case variant of the
    stored path finds its owner.

    Args:
        conn: Open SQLite connection.
        dispatch_path: Absolute path of the media folder, in any spelling.

    Returns:
        The owning ``media_item.id``, or ``None`` when no item carries the path.
    """
    return min(ids_by_dispatch_path(conn, dispatch_path), default=None)


def find_by_normalized_name(
    conn: sqlite3.Connection,
    normalized_name: str,
    kind: str,
) -> tuple[MediaItemRow, str, str] | None:
    """Find a media item by its NFC-normalized title and retrieve dispatch attrs.

    Queries ``media_item`` joined with ``item_attribute`` rows keyed by
    :data:`_ATTR_DISPATCH_NORM_TITLE` (lookup key), :data:`_ATTR_DISPATCH_DISK`,
    and :data:`_ATTR_DISPATCH_PATH`.  The ``normalized_name`` must already be
    NFC-lowercased (the caller is responsible for normalization via
    ``_normalize_key``).

    Using a stored normalized-title attribute (rather than ``lower(m.title)``)
    is intentional: SQLite's ``lower()`` is ASCII-only and cannot perform
    Unicode NFC normalization, so matching NFD-encoded titles stored by
    macFUSE-NTFS disks against NFC queries from APFS would silently fail.

    Args:
        conn: Open SQLite connection.
        normalized_name: NFC-normalized, lowercased title (output of
            ``_normalize_key`` in ``dispatch/media_index.py``).
        kind: ``'movie'`` or ``'show'``.

    Returns:
        A ``(MediaItemRow, dispatch_disk, dispatch_path)`` triple when found,
        or ``None`` when no matching item exists.
    """
    spellings = sorted(name_variants(normalized_name))
    placeholders = ", ".join("?" * len(spellings))
    _set_row_factory(conn)
    row = conn.execute(
        "SELECT m.id, m.kind, m.title, m.title_sort, m.original_title, m.year, m.category_id, "
        "m.external_ids_json, m.ratings_json, m.canonical_provider, m.nfo_status, m.artwork_json, "
        "m.date_created, m.date_modified, m.date_metadata_refreshed, m.is_locked, m.preferred_lang, "
        "m.overview, m.poster_url, m.date_provider_read, "
        "a1.value AS dispatch_disk, a2.value AS dispatch_path "
        "FROM media_item m "
        # Keys stored before the U+F025 fold keep the private-use spelling: match both.
        "INNER JOIN item_attribute anorm ON anorm.item_id = m.id AND anorm.key = ? "
        f"AND anorm.value IN ({placeholders}) "
        "LEFT JOIN item_attribute a1 ON a1.item_id = m.id AND a1.key = ? "
        "LEFT JOIN item_attribute a2 ON a2.item_id = m.id AND a2.key = ? "
        "WHERE m.kind = ? "
        "ORDER BY m.date_modified DESC "
        "LIMIT 1",
        (_ATTR_DISPATCH_NORM_TITLE, *spellings, _ATTR_DISPATCH_DISK, _ATTR_DISPATCH_PATH, kind),
    ).fetchone()
    if row is None:
        return None
    item = _row_to_item(row)
    dispatch_disk: str = row["dispatch_disk"] or ""
    dispatch_path: str = row["dispatch_path"] or ""
    return (item, dispatch_disk, dispatch_path)


def find_items_needing_rescrape(conn: sqlite3.Connection) -> list[tuple[MediaItemRow, str, str]]:
    """Return items with invalid/missing NFO or no metadata refresh, with their filesystem paths.

    Queries ``media_item`` for rows where ``nfo_status != 'valid'`` or
    ``date_metadata_refreshed IS NULL`` and ``is_locked = 0``.  Joins to ``path``
    and ``disk`` to reconstruct the filesystem path.

    Args:
        conn: Open SQLite connection.

    Returns:
        List of ``(MediaItemRow, mount_path, rel_path)`` triples for items that
        need rescraping.  Items without any associated file rows are excluded.
    """
    _set_row_factory(conn)
    rows = conn.execute(
        "SELECT DISTINCT "
        "m.id, m.kind, m.title, m.title_sort, m.original_title, m.year, m.category_id, "
        "m.external_ids_json, m.ratings_json, m.canonical_provider, m.nfo_status, m.artwork_json, "
        "m.date_created, m.date_modified, m.date_metadata_refreshed, m.is_locked, m.preferred_lang, "
        "m.overview, m.poster_url, m.date_provider_read, "
        "d.mount_path AS disk_mount, p.rel_path AS item_rel_path "
        "FROM media_item m "
        "INNER JOIN media_release mr ON mr.item_id = m.id "
        "INNER JOIN media_file mf ON mf.release_id = mr.id "
        "INNER JOIN path p ON p.id = mf.path_id "
        "INNER JOIN disk d ON d.id = p.disk_id "
        "WHERE m.is_locked = 0 "
        "  AND (m.nfo_status != 'valid' OR m.date_metadata_refreshed IS NULL) "
        "ORDER BY m.id",
    ).fetchall()
    result: list[tuple[MediaItemRow, str, str]] = []
    for row in rows:
        item = _row_to_item(row)
        mount_path: str = row["disk_mount"] or ""
        rel_path: str = row["item_rel_path"] or ""
        result.append((item, mount_path, rel_path))
    return result


def remove_by_id(conn: sqlite3.Connection, item_id: int) -> bool:
    """Hard-delete a dispatch-cache media item by primary key.

    Hard-delete is intentional here: its caller (``MediaIndex.rebuild``) operates on **dispatch-attributed** rows
    that act as a transient filesystem cache — they store no independently
    scraped metadata (no seasons, no episodes, no NFO data).  The entire
    purpose of ``rebuild()`` is a clean-slate re-walk from disk, so stale
    rows must be fully removed, not tombstoned.  Soft-delete would require:

    1. A schema migration adding ``deleted_at`` to ``media_item``, and
    2. Filtering ``deleted_at IS NULL`` in every dispatch lookup query.

    Neither is warranted for a cache that is rebuilt from the filesystem on
    demand.  ON DELETE CASCADE propagates the removal to ``item_attribute``
    child rows automatically.

    Args:
        conn: Open SQLite connection.
        item_id: Primary key of the dispatch-attributed media item to remove.

    Returns:
        ``True`` if a row was deleted, ``False`` if no row matched.
    """
    # Hard-delete justified: dispatch cache eviction — rows are ephemeral
    # filesystem-cache entries rebuilt from disk via MediaIndex.rebuild().
    cursor = conn.execute("DELETE FROM media_item WHERE id = ?", (item_id,))
    deleted = cursor.rowcount > 0
    if deleted:
        log.info("indexer.item.remove", id=item_id)
    return deleted


def list_all_dispatch_items(conn: sqlite3.Connection) -> list[tuple[MediaItemRow, str, str]]:
    """List all media items that have dispatch attributes stored.

    Returns all ``media_item`` rows that have :data:`_ATTR_DISPATCH_NORM_TITLE`,
    :data:`_ATTR_DISPATCH_DISK`, and :data:`_ATTR_DISPATCH_PATH` attributes
    set, along with the disk and path attribute values.  Items inserted
    directly by the scanner (without dispatch attrs) are excluded.

    Args:
        conn: Open SQLite connection.

    Returns:
        List of ``(MediaItemRow, dispatch_disk, dispatch_path)`` triples.
    """
    _set_row_factory(conn)
    rows = conn.execute(
        "SELECT m.id, m.kind, m.title, m.title_sort, m.original_title, m.year, m.category_id, "
        "m.external_ids_json, m.ratings_json, m.canonical_provider, m.nfo_status, m.artwork_json, "
        "m.date_created, m.date_modified, m.date_metadata_refreshed, m.is_locked, m.preferred_lang, "
        "m.overview, m.poster_url, m.date_provider_read, "
        "a1.value AS dispatch_disk, a2.value AS dispatch_path "
        "FROM media_item m "
        "INNER JOIN item_attribute anorm ON anorm.item_id = m.id AND anorm.key = ? "
        "INNER JOIN item_attribute a1 ON a1.item_id = m.id AND a1.key = ? "
        "INNER JOIN item_attribute a2 ON a2.item_id = m.id AND a2.key = ? ",
        (_ATTR_DISPATCH_NORM_TITLE, _ATTR_DISPATCH_DISK, _ATTR_DISPATCH_PATH),
    ).fetchall()
    result: list[tuple[MediaItemRow, str, str]] = []
    for row in rows:
        item = _row_to_item(row)
        dispatch_disk: str = row["dispatch_disk"] or ""
        dispatch_path: str = row["dispatch_path"] or ""
        result.append((item, dispatch_disk, dispatch_path))
    return result
