"""Provider-id duplicates in the index (read only).

A medium is identified by its canonical provider id (TVDB for a show, TMDB for a
movie, TMDB for a show whose ``canonical_provider`` says so — Q15). The index never
merges two rows that hold the same id; this module names them:

* an id held by two or more ``media_item`` rows (typically an old row that holds
  the files and a 0-file phantom beside it), or
* an id held by one row whose live files lie in two or more media folders
  (« Friends » / « Friends [UNCUT] », or the same folder copied on two disks: a folder
  is keyed by its disk and its NFC name).

Nothing here writes. :func:`find_provider_id_duplicates` is the report the CLI action
``library-duplicates-by-id`` prints; :func:`item_copies` reads, for one row of such a
group, each media folder's files and their streams (``library-keep-best-copy``).
"""

from __future__ import annotations

import sqlite3
import unicodedata
from dataclasses import dataclass, field

from personalscraper.core.media_types import MEDIA_FOLDER_DEPTH
from personalscraper.core.sqlite import rows_at_once
from personalscraper.indexer.repos import item_repo
from personalscraper.nfo_utils import INVALID_UNIQUEID_VALUES

# The id a row is identified by, as ``(provider, series id text)``; NULL when the row
# carries none. Mirrors ``item_repo._canonical_series_id``: a show is keyed by TVDB
# unless its ``canonical_provider`` says TMDB, a movie by TMDB.
_PROVIDER_SQL = "CASE WHEN kind = 'show' AND canonical_provider IS NOT 'tmdb' THEN 'tvdb' ELSE 'tmdb' END"
_PROVIDER_ID_SQL = (
    "CAST(CASE WHEN kind = 'show' AND canonical_provider IS NOT 'tmdb' "
    "THEN json_extract(external_ids_json, '$.tvdb.series_id') "
    "ELSE json_extract(external_ids_json, '$.tmdb.series_id') END AS TEXT)"
)


# Live (non tombstoned) files of every item, movie releases and episode releases alike.
_LIVE_FILES_SQL = """
SELECT r.item_id AS item_id, d.label AS disk, p.rel_path AS rel_path
FROM media_file f
JOIN media_release r ON r.id = f.release_id
JOIN path p ON p.id = f.path_id
JOIN disk d ON d.id = p.disk_id
WHERE f.deleted_at IS NULL AND r.item_id IS NOT NULL
UNION ALL
SELECT s.item_id, d.label, p.rel_path
FROM media_file f
JOIN media_release r ON r.id = f.release_id
JOIN episode e ON e.id = r.episode_id
JOIN season s ON s.id = e.season_id
JOIN path p ON p.id = f.path_id
JOIN disk d ON d.id = p.disk_id
WHERE f.deleted_at IS NULL
"""


@dataclass(frozen=True)
class DuplicateRow:
    """One ``media_item`` row of a duplicate group.

    Attributes:
        item_id: ``media_item.id``.
        title: The title every screen says of the row (:func:`~.repos.item_repo.shown_title_sql`).
        live_files: Number of non-deleted ``media_file`` rows of the item.
        folders: Distinct media folders holding the item's live files, sorted, each
            as ``"<disk label>:<category>/<media folder>"`` (NFC): the same folder on
            two disks is two folders.
        external_ids_json: ``media_item.external_ids_json``: every id the row holds, of any provider.
    """

    item_id: int
    title: str
    live_files: int
    folders: tuple[str, ...]
    external_ids_json: str | None = field(default=None, compare=False)


@dataclass(frozen=True)
class DuplicateGroup:
    """A provider id that names two rows or two media folders.

    Attributes:
        provider: ``"tvdb"`` or ``"tmdb"``.
        provider_id: The provider's series id, as text.
        kind: ``"movie"`` or ``"show"``.
        rows: The rows holding the id, by ``item_id``.
    """

    provider: str
    provider_id: str
    kind: str
    rows: tuple[DuplicateRow, ...]


# Every live file of one item, with its disk and, for an episode's file, its numbers.
_ITEM_FILES_SQL = """
SELECT f.id, f.filename, f.size_bytes, p.rel_path, d.id, d.label, d.mount_path, d.is_mounted, s.number, e.number,
       f.mtime_ns,
       f.enriched_at IS NULL
         OR f.enriched_at < (f.mtime_ns / 1000000000)
         OR f.enriched_at < (COALESCE(f.ctime_ns, 0) / 1000000000),
       f.enriched_at IS NULL OR f.enriched_at < (f.mtime_ns / 1000000000),
       f.enriched_at
FROM media_file f
JOIN media_release r ON r.id = f.release_id
LEFT JOIN episode e ON e.id = r.episode_id
LEFT JOIN season s ON s.id = e.season_id
JOIN path p ON p.id = f.path_id
JOIN disk d ON d.id = p.disk_id
WHERE f.deleted_at IS NULL AND (r.item_id = ? OR s.item_id = ?)
ORDER BY d.id, p.rel_path, f.filename
"""


@dataclass(frozen=True)
class IndexStream:
    """One stream of a file, as the index stores it.

    Attributes:
        kind: ``"video"``, ``"audio"`` or ``"subtitle"``.
        codec: The container's codec id, or ``None``.
        lang: The language code, or ``None``.
        width: Frame width in pixels, or ``None``.
        height: Frame height in pixels, or ``None``.
        is_atmos: Whether Dolby Atmos was detected.
        forced: Whether a subtitle is flagged forced.
        duration_ms: Its duration in milliseconds, or ``None``.
        channels: An audio track's channels, or ``None``.
        title: Its title, or ``None``. Shown, never compared: what chooses between two copies reads ``lang`` alone.
        lang_ietf: Its newer language field where ``lang`` is left out, or ``None``. Shown likewise.
    """

    kind: str
    codec: str | None
    lang: str | None
    width: int | None
    height: int | None
    is_atmos: bool
    forced: bool
    duration_ms: int | None
    channels: int | None = None
    title: str | None = None
    lang_ietf: str | None = None


@dataclass(frozen=True)
class IndexFile:
    """One live file of a copy.

    Attributes:
        file_id: ``media_file.id``.
        name: Its path below the media folder (NFC).
        size_bytes: Its indexed size.
        season: Its season number, ``None`` when it is no episode's file.
        episode: Its first episode number, ``None`` likewise.
        streams: Its streams, in order.
        mtime_ns: Its indexed modification time.
        stale: Whether its streams were never read, or predate that time or its change time:
            they may describe a file since replaced. A copy carries its source's modification
            time over, so a replacing file can look older than the enrichment; never its
            change time. ``library-keep-best-copy`` reads such a video again before judging it.
        unread: Whether a pass still has to read it: never read, or written since. A mere rename is not one.
        read_at: When its streams were read, epoch seconds; ``None`` when never. A change time on the disk later
            than it, which the index may not have seen, says they may describe a file since replaced.
    """

    file_id: int
    name: str
    size_bytes: int
    season: int | None
    episode: int | None
    streams: tuple[IndexStream, ...]
    mtime_ns: int
    stale: bool
    unread: bool = False
    read_at: int | None = None


@dataclass(frozen=True)
class IndexCopy:
    """One media folder holding live files of an item.

    Attributes:
        disk_id: ``disk.id``.
        disk_label: ``disk.label``.
        mount_path: The disk's root, or ``None``.
        mounted: Whether the index says the disk is mounted.
        folder: ``<category>/<media folder>`` (NFC).
        spellings: The folder as the index spells it, each distinct spelling once.
        files: Its live files.
    """

    disk_id: int
    disk_label: str
    mount_path: str | None
    mounted: bool
    folder: str
    spellings: tuple[str, ...]
    files: tuple[IndexFile, ...]


def item_copies(conn: sqlite3.Connection, item_id: int) -> list[IndexCopy]:
    """Read one item's live files grouped by the media folder (and disk) holding them.

    Args:
        conn: Open connection on the indexer database (read only use).
        item_id: ``media_item.id``.

    Returns:
        One :class:`IndexCopy` per ``(disk, media folder)``, ordered by disk id then folder.
    """
    disks: dict[tuple[int, str], tuple[str, str | None, bool]] = {}
    spellings: dict[tuple[int, str], dict[str, None]] = {}
    files: dict[tuple[int, str], list[IndexFile]] = {}
    for row in conn.execute(_ITEM_FILES_SQL, (item_id, item_id)).fetchall():
        file_id, filename, size, rel_path, disk_id, label, mount, mounted, season, episode, mtime_ns = row[:11]
        stale, unread, read_at = row[11:]
        parts = rel_path.strip("/").split("/")
        spelling = "/".join(parts[:MEDIA_FOLDER_DEPTH])
        key = (disk_id, unicodedata.normalize("NFC", spelling))
        disks[key] = (label, mount, bool(mounted))
        spellings.setdefault(key, {})[spelling] = None
        streams = tuple(
            IndexStream(kind, codec, lang, width, height, bool(atmos), bool(forced), duration, channels, title, ietf)
            for kind, codec, lang, width, height, atmos, forced, duration, channels, title, ietf in conn.execute(
                "SELECT kind, codec, lang, width, height, is_atmos, forced, duration_ms, channels, title, lang_ietf"
                " FROM media_stream"
                " WHERE file_id = ? ORDER BY idx",
                (file_id,),
            )
        )
        name = unicodedata.normalize("NFC", "/".join([*parts[MEDIA_FOLDER_DEPTH:], filename]))
        files.setdefault(key, []).append(
            IndexFile(file_id, name, size, season, episode, streams, mtime_ns, bool(stale), bool(unread), read_at)
        )
    return [
        IndexCopy(key[0], *disks[key][:2], disks[key][2], key[1], tuple(spellings[key]), tuple(files[key]))
        for key in sorted(files)
    ]


# The shows with two live files or more in one directory, where several videos of one episode can lie.
_SIDE_BY_SIDE_SQL = """
SELECT DISTINCT i.id, {title}, i.external_ids_json, i.canonical_provider
FROM media_item i
JOIN (
    SELECT COALESCE(r.item_id, s.item_id) AS item_id
    FROM media_file f
    JOIN media_release r ON r.id = f.release_id
    LEFT JOIN episode e ON e.id = r.episode_id
    LEFT JOIN season s ON s.id = e.season_id
    WHERE f.deleted_at IS NULL
    GROUP BY 1, f.path_id
    HAVING COUNT(*) > 1
) held ON held.item_id = i.id
WHERE i.kind = 'show'
ORDER BY 2, 1
"""


def shows_with_files_side_by_side(conn: sqlite3.Connection) -> list[tuple[int, str, str | None, str | None]]:
    """The shows holding two live files or more in one directory.

    Args:
        conn: Open connection on the indexer database (read only use).

    Returns:
        ``(item_id, shown title, external_ids_json, canonical_provider)``, by title.
    """
    return conn.execute(_SIDE_BY_SIDE_SQL.format(title=item_repo.shown_title_sql("i"))).fetchall()


def _media_folder(disk: str, rel_path: str) -> str:
    """Return the media folder a file's directory lies in, qualified by its disk.

    The name is NFC-normalised: macOS lists folders in NFD, the index may hold both.

    Args:
        disk: ``disk.label`` of the disk holding the file.
        rel_path: ``path.rel_path`` of the file's directory
            (``series/Friends (1994)/Saison 01``).

    Returns:
        The NFC media folder keyed by its disk (``Disk1:series/Friends (1994)``).
    """
    parts = unicodedata.normalize("NFC", rel_path).strip("/").split("/")
    return f"{disk}:{'/'.join(parts[:MEDIA_FOLDER_DEPTH])}"


def find_provider_id_duplicates(conn: sqlite3.Connection) -> list[DuplicateGroup]:
    """Report the ids held by two or more rows, or by one row spread over two media folders.

    Args:
        conn: Open connection on the indexer database (read only use).

    Returns:
        One :class:`DuplicateGroup` per duplicated id, ordered by ``(kind, provider, provider_id)``;
        a group's rows are ordered by ``item_id``. Empty when the index holds none.
    """
    items = conn.execute(
        f"SELECT id, kind, {item_repo.shown_title_sql('media_item')}, {_PROVIDER_SQL}, {_PROVIDER_ID_SQL},"
        " external_ids_json FROM media_item ORDER BY id"
    ).fetchall()

    folders: dict[int, set[str]] = {}
    live_files: dict[int, int] = {}
    for item_id, disk, rel_path in rows_at_once(conn, _LIVE_FILES_SQL, width=3):
        folders.setdefault(item_id, set()).add(_media_folder(disk, rel_path))
        live_files[item_id] = live_files.get(item_id, 0) + 1

    holders: dict[tuple[str, str, str], list[DuplicateRow]] = {}
    for item_id, kind, title, provider, provider_id, external_ids_json in items:
        if provider_id is None or provider_id.strip().lower() in INVALID_UNIQUEID_VALUES:
            continue
        row = DuplicateRow(
            item_id=item_id,
            title=title,
            live_files=live_files.get(item_id, 0),
            folders=tuple(sorted(folders.get(item_id, ()))),
            external_ids_json=external_ids_json,
        )
        holders.setdefault((kind, provider, provider_id.strip()), []).append(row)

    groups: list[DuplicateGroup] = []
    for (kind, provider, provider_id), rows in sorted(holders.items()):
        # Several rows, or one row whose files lie in two media folders.
        if len(rows) > 1 or len(rows[0].folders) > 1:
            groups.append(DuplicateGroup(provider=provider, provider_id=provider_id, kind=kind, rows=tuple(rows)))
    return groups
