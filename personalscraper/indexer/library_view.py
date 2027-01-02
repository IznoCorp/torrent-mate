"""The library as the v1 application reads it: one read-only view over ``library.db``.

The application never opens ``library.db`` itself: :class:`LibraryIndex` opens a reader
(read-only at the file and at the connection), and :class:`LibraryReader` answers every
question the library and media reads ask — a page of the listing, the categories, the
recent strip, the holders of a provider id, their folders and episodes, the disks.

A row is LIVE when at least one of its files is not tombstoned, and IDENTIFIED when it
carries at least one provider id: the listings serve only rows that are both (a row with
no id is repaired upstream, never served unidentified).

A page is filtered, ordered, counted and cut in SQL. The French collation and the
accent-insensitive search are derived keys SQLite cannot compute, so the reader registers
them on its connection: ``tm_fold(text)`` (:func:`fold`), ``tm_has_ids(json)`` (the
« identified » rule, :func:`parse_ids`), ``tm_arrived`` (:data:`Arrived`) and the collation ``tm_french``
(:func:`french_key`). The « missing » order crosses ``acquire.db``: it stays in the
application, over :meth:`LibraryReader.live_items`.

The reader also answers what the system and maintenance pages read of the same file: the index's health
figures and the last scan. The history of the runs is not the index's: it is read from ``app.db``
(``personalscraper.app.history.run_reader``).
"""

from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from types import TracebackType
from typing import ContextManager, Final, Literal

from personalscraper.core.identity import ItemId, MediaRef
from personalscraper.core.languages import language_code
from personalscraper.core.media_types import (
    MEDIA_FOLDER_DEPTH,
    VIDEO_EXTENSIONS,
    is_extras_path,
    is_sample_path,
    is_trailer_path,
    media_folder_of,
)
from personalscraper.core.path_forms import fold_text
from personalscraper.core.sqlite import connect_read_only, rows_at_once
from personalscraper.core.title_search import best_rank, folded, says_something
from personalscraper.core.track_titles import SaidLanguage, said_by_title
from personalscraper.core.visible_text import visible
from personalscraper.indexer.duplicates import (
    DuplicateGroup,
    IndexCopy,
    find_provider_id_duplicates,
    item_copies,
    shows_with_files_side_by_side,
)
from personalscraper.indexer.episode_files import EpisodeFile, UnplacedFile, episode_files, unplaced_files
from personalscraper.indexer.merkle import BULK_CHANGE_FROZEN_EVENT
from personalscraper.indexer.ownership import LIVE_FILES_SQL, VIDEO_WITH_CONTENT_SQL, bound_id
from personalscraper.indexer.repos import item_repo
from personalscraper.indexer.repos.unidentified_repo import list_all
from personalscraper.nfo_utils import INVALID_UNIQUEID_VALUES

__all__ = [
    "LIBRARY_PAGE_SIZE",
    "audio_language",
    "MEDIA_FOLDER_DEPTH",
    "IndexFigures",
    "IndexItem",
    "IndexUnavailable",
    "LibraryIndex",
    "LibraryReader",
    "ListingIndex",
    "ListingMark",
    "ListingOrder",
    "ListingPage",
    "ScanRecord",
    "folder_holders",
    "french_key",
    "index_letter",
    "live_episode_pairs",
    "live_folders",
    "mounted_media_folders",
    "parse_ids",
    "read_holders",
    "shown_language",
]

#: Rows one page of the listing carries (the maquette's page size).
LIBRARY_PAGE_SIZE: Final[int] = 24

# How long a read waits on a writer's checkpoint before failing (the canonical set's value).
_BUSY_TIMEOUT_MS: Final[int] = 5000

#: The language MediaInfo gives a track of these containers that names none, as it writes it: read as written, it is
#: three letters long.
_DEFAULTED_LANGUAGE: Final = "en"
_DEFAULTING_CONTAINERS: Final[frozenset[str]] = frozenset({".mkv", ".webm"})


# The order a row's ids are written in: TVDB first for a show, TMDB for a movie,
# IMDb last — the order the wire's ``ids`` object is read in.
_ID_PROVIDERS: Final[tuple[str, ...]] = ("tvdb", "tmdb", "imdb")

# Whether a row has a live file: a movie through its release, a show through
# season → episode → release (the paths ``indexer/ownership.py`` reads).
_LIVE_SQL: Final[str] = (
    "(EXISTS (SELECT 1 FROM media_release r JOIN media_file f ON f.release_id = r.id"
    " WHERE r.item_id = m.id AND f.deleted_at IS NULL)"
    " OR EXISTS (SELECT 1 FROM season s JOIN episode e ON e.season_id = s.id"
    " JOIN media_release r ON r.episode_id = e.id JOIN media_file f ON f.release_id = r.id"
    " WHERE s.item_id = m.id AND f.deleted_at IS NULL))"
)

# A row the listings serve: live and identified (``tm_has_ids`` is registered by the reader).
_LISTED_SQL: Final[str] = f"{_LIVE_SQL} AND tm_has_ids(m.external_ids_json)"

# A row the library lists apart, for being held under no provider id at all, and the System screen counts.
_UNIDENTIFIED_SQL: Final[str] = f"{_LIVE_SQL} AND NOT tm_has_ids(m.external_ids_json)"

# The title every screen says: the folder's, as the NFO spells it (the folder cannot hold a colon, row 413).
_TITLE_SQL: Final[str] = item_repo.shown_title_sql("m")

# Every title a row is known by, the shown one first: the folder's spelling, the original one, and the other titles of
# the sheet (its translations), one a line: « The Wire » finds « Sur écoute », whose card says the title of its folder.
_TITLES_SQL: Final[str] = (
    f"SELECT m.id, {_TITLE_SQL}, m.title, m.original_title,"
    " (SELECT o.value FROM item_attribute o"
    f" WHERE o.item_id = m.id AND o.key = '{item_repo._ATTR_OTHER_TITLES}') FROM media_item m"
)

_COLUMNS: Final[str] = (
    f"m.id, m.kind, {_TITLE_SQL} AS title, m.title AS stored_title, m.title_sort, m.original_title,"
    f" {item_repo.shown_year_sql('m')} AS year,"
    " m.category_id, m.overview, m.external_ids_json, m.canonical_provider, m.poster_url, m.artwork_json,"
    " m.date_created, m.date_provider_read,"
    " (SELECT CAST(r.value AS INTEGER) FROM item_attribute r"
    f" WHERE r.item_id = m.id AND r.key = '{item_repo._ATTR_REIDENTIFIED_AT}') AS reidentified_at"
)

#: When a title last received a video, epoch seconds, by its kind, its media folder and its
#: ``external_ids_json``; 0 when nothing says. ``library.db`` does not know it: who composes the index gives it.
Arrived = Callable[[str, str | None, str | None], float]

# The instant « recent » follows: the last video filed, never before the row entered the index.
_ARRIVED_SQL: Final[str] = (
    "MAX(m.date_created, CAST(tm_arrived(m.kind, (SELECT a.value FROM item_attribute a"
    " WHERE a.item_id = m.id AND a.key = 'dispatch_path'), m.external_ids_json) AS INTEGER))"
)

# The journal's path for a row removed from the index, whose id the digits after it are.
_INDEX_ROW_PREFIX: Final[str] = "index:media_item/"

# The title the A → Z order compares: the one the card says, never one the reader cannot see; a row with no
# displayed title of its own keeps its sort title, the title when that is empty.
_SORT_TITLE_SQL: Final[str] = (
    "COALESCE((SELECT NULLIF(a.value, '') FROM item_attribute a"
    f" WHERE a.item_id = m.id AND a.key = '{item_repo._ATTR_DISPLAY_TITLE}'),"
    " NULLIF(m.title_sort, ''), m.title)"
)

# Every item's live files, whatever the item: the rule of ``LIVE_FILES_SQL`` over the
# whole index (a release of an episode holds no ``item_id`` of its own).
_ALL_LIVE_FOLDERS_SQL: Final[str] = (
    "SELECT r.item_id AS item_id, f.path_id AS path_id FROM media_file f"
    " JOIN media_release r ON r.id = f.release_id WHERE f.deleted_at IS NULL AND r.item_id IS NOT NULL"
    " UNION ALL"
    " SELECT s.item_id, f.path_id FROM media_file f JOIN media_release r ON r.id = f.release_id"
    " JOIN episode e ON e.id = r.episode_id JOIN season s ON s.id = e.season_id"
    " WHERE f.deleted_at IS NULL"
)

# Path segments that name no folder of their own: a media folder spelt with one of them is
# not one.
_NOT_A_NAME: Final[frozenset[str]] = frozenset({"", ".", ".."})

# Every live (season, episode) pair of every show row, a multi-episode file owning its
# whole span — the rule of ``indexer/ownership.py``'s ``_OWNED_PAIRS_TMPL``, read for the
# whole library in one query instead of one per show and provider id.
_LIVE_PAIRS_SQL: Final[str] = (
    "SELECT DISTINCT s.item_id, s.number, e2.number FROM season s"
    " JOIN episode e ON e.season_id = s.id"
    " JOIN media_release mr ON mr.episode_id = e.id"
    " LEFT JOIN episode ee ON ee.id = mr.episode_end_id"
    " JOIN episode e2 ON e2.season_id = s.id"
    " AND e2.number BETWEEN e.number AND COALESCE(ee.number, e.number)"
    " JOIN media_file mf ON mf.release_id = mr.id"
    " WHERE mf.deleted_at IS NULL AND " + VIDEO_WITH_CONTENT_SQL.format(alias="mf")
)


#: The size in the middle of the live films' (``movie``) or episodes' (``episode``) releases: half are larger.
_TYPICAL_SIZE_SQL: Final[str] = (
    "WITH sized AS (SELECT SUM(mf.size_bytes) AS bytes FROM media_release mr"
    " JOIN media_file mf ON mf.release_id = mr.id"
    " WHERE mf.deleted_at IS NULL AND {owner} AND " + VIDEO_WITH_CONTENT_SQL.format(alias="mf") + " GROUP BY mr.id)"
    " SELECT bytes FROM sized ORDER BY bytes LIMIT 1 OFFSET (SELECT COUNT(*) / 2 FROM sized)"
)


class IndexUnavailable(Exception):
    """library.db is absent, unopenable or not a database."""


class ListingOrder(StrEnum):
    """The listing's orders SQL computes, by their wire values."""

    RECENT = "recent"
    AZ = "az"
    YEAR = "year"
    KIND = "kind"


#: The orders a landmark runs through: a month for the last received, a letter for a title.
MARKED_ORDERS: Final[frozenset[ListingOrder]] = frozenset({ListingOrder.RECENT, ListingOrder.AZ})


@dataclass(frozen=True)
class ListingMark:
    """Where one letter, or one month, starts in an ordered listing.

    Attributes:
        value: ``"A"`` to ``"Z"``, ``"#"`` for a title no Latin letter opens, or a month ``YYYY-MM``.
        position: The rank of its first row in the listing, zero based.
    """

    value: str
    position: int


@dataclass(frozen=True)
class ListingIndex:
    """The marks of an ordered listing, and how many rows it holds.

    Attributes:
        matching: How many rows the question matches: what the positions are positions in.
        marks: The marks, in the listing's own order. ``"#"`` may open and close an A to Z.
    """

    matching: int
    marks: tuple[ListingMark, ...]


@dataclass(frozen=True)
class IndexItem:
    """One ``media_item`` row, as the library's reads use it.

    Attributes:
        item_id: ``media_item.id``.
        kind: ``"movie"`` or ``"show"``.
        title: The title every screen says: the folder's, as the NFO spells it.
        title_sort: The sort title (French articles stripped).
        original_title: The original-language title, or ``None``.
        year: The year, or ``None``.
        category_id: The engine's leaf category id.
        overview: The NFO's synopsis, or ``None``.
        ids: The provider ids, TVDB/TMDB as integers, IMDb as text; placeholders dropped.
        canonical_provider: The provider that drove the canonical scrape, or ``None``.
        poster_url: The provider poster URL the NFO names, or ``None``.
        has_local_poster: Whether the artwork inventory saw a poster file in the folder.
        date_created: When the medium's folder entered the library, epoch seconds.
        date_provider_read: When the provider data was last read (the NFO's mtime), or ``None``.
        stored_title: The stored title (the folder's spelling, without what the filesystem refuses);
            ``None`` when the caller built no row from the index.
        reidentified_at: When a correction made the folder this medium's, epoch seconds; ``None`` when none did.
    """

    item_id: ItemId
    kind: Literal["movie", "show"]
    title: str
    title_sort: str
    original_title: str | None
    year: int | None
    category_id: str
    overview: str | None
    ids: Mapping[str, int | str]
    canonical_provider: str | None
    poster_url: str | None
    has_local_poster: bool
    date_created: int
    date_provider_read: float | None
    stored_title: str | None = None
    reidentified_at: int | None = None

    @property
    def known_since(self) -> int:
        """When the library first held this very medium: at its correction, for one held as another before."""
        return max(self.date_created, self.reidentified_at or 0)

    @property
    def local_poster(self) -> bool:
        """Whether the poster to show is the folder's own: one on disk, whatever URL the NFO names."""
        return self.has_local_poster

    def media_ref(self) -> MediaRef | None:
        """The row's ids as a :class:`MediaRef`, or ``None`` when it carries none."""
        if not self.ids:
            return None
        tvdb, tmdb, imdb = self.ids.get("tvdb"), self.ids.get("tmdb"), self.ids.get("imdb")
        return MediaRef(
            tvdb_id=tvdb if isinstance(tvdb, int) else None,
            tmdb_id=tmdb if isinstance(tmdb, int) else None,
            imdb_id=imdb if isinstance(imdb, str) else None,
        )


@dataclass(frozen=True)
class ScanRecord:
    """One ``scan_run`` row.

    Attributes:
        mode: The scan's mode.
        status: ``running``, ``ok``, ``failed`` or ``aborted``.
        started_at: When it started, epoch seconds.
        frozen: What the bulk-change guard's sample counted (``gone``, ``changed``, ``unreadable``,
            ``asked``) when it froze this scan; ``None`` for a scan it did not freeze.
    """

    mode: str
    status: str
    started_at: float
    frozen: Mapping[str, int] | None = None


def _marks(values: Collection[object]) -> str:
    """The placeholders of an ``IN`` list.

    Args:
        values: What it holds.

    Returns:
        One mark per value; an empty text for none, which SQLite takes as an empty list.
    """
    return ", ".join("?" for _ in values)


@dataclass(frozen=True)
class IndexFigures:
    """The figures of the index's health, as counts.

    Attributes:
        items: ``media_item`` rows.
        movies: Those that are movies.
        shows: Those that are shows.
        files: Files not tombstoned.
        nfo_invalid: Items whose NFO is invalid.
        nfo_missing: Items with no NFO.
        repair_pending: Repairs waiting.
        outbox_pending: Index writes waiting.
        outbox_oldest_at: When the oldest write still waiting was published, epoch seconds; ``None`` when
            none waits.
        soft_deleted: Tombstoned files.
        unidentified: The titles :meth:`LibraryReader.unidentified_items` lists: live, held under no provider id at
            all (an IMDb id is one), and the library folders the index refused for holding none.
        without_french: Live files whose every audio track names its language, none of them French.
        audio_unnamed: Live files with no French track either, one of whose tracks names no language.
    """

    items: int
    movies: int
    shows: int
    files: int
    nfo_invalid: int
    nfo_missing: int
    repair_pending: int
    outbox_pending: int
    soft_deleted: int
    unidentified: int
    without_french: int
    audio_unnamed: int
    outbox_oldest_at: int | None = None


@dataclass(frozen=True)
class UnidentifiedItem:
    """One library folder no provider id names: on no listing, served apart.

    Attributes:
        item_id: The primary key of its row; ``None`` for a folder the index refused one, its scan's word kept.
        kind: ``"movie"`` or ``"show"``.
        title: The title every screen says of it.
        folder: Its media folder as the index holds it (``dispatch_path``), or ``None`` when none is recorded.
        disk: The configured id of the disk it is on, or ``None`` when none is recorded.
        disk_away: Whether that disk is not there: what was seen of the folder last still stands.
    """

    item_id: int | None
    kind: str
    title: str
    folder: str | None
    disk: str | None = None
    disk_away: bool = False


@dataclass(frozen=True)
class ListingPage:
    """One page of the listing, with its three counts.

    Attributes:
        items: The page's rows.
        total: The library's count when nothing filters, else ``matching``.
        matching: How many rows the question matches — what the page is a page of.
        loaded: How many rows the library holds, whatever is filtered.
    """

    items: tuple[IndexItem, ...]
    total: int
    matching: int
    loaded: int


def parse_ids(external_ids_json: str | None) -> dict[str, int | str]:
    """Map a row's ``external_ids_json`` to the wire's ids.

    Args:
        external_ids_json: ``{"tvdb": {"series_id": "391101", …}, …}``.

    Returns:
        ``{"tvdb": 391101, "tmdb": 113985, "imdb": "tt11685912"}`` in that order, without
        placeholders, malformed values or absent providers.
    """
    try:
        raw = json.loads(external_ids_json or "{}")
    except json.JSONDecodeError:
        return {}
    ids: dict[str, int | str] = {}
    if not isinstance(raw, dict):
        return ids
    for provider in _ID_PROVIDERS:
        entry = raw.get(provider)
        value = entry.get("series_id") if isinstance(entry, dict) else None
        if value is None or str(value).strip().lower() in INVALID_UNIQUEID_VALUES:
            continue
        text = str(value).strip()
        if provider == "imdb":
            ids[provider] = text
        elif text.isdigit():
            ids[provider] = int(text)
    return ids


def audio_language(filename: str, lang: str | None) -> str | None:
    """The language an audio track names, as its file writes it.

    AN ENGLISH NOBODY WROTE IS NO ENGLISH: MediaInfo gives ``en`` to a Matroska track that names no language, where a
    written English is ``eng``.

    Args:
        filename: The video's name.
        lang: The track's language, as the index holds it.

    Returns:
        Its code; ``None`` when the file names none.
    """
    if lang == _DEFAULTED_LANGUAGE and Path(filename).suffix.lower() in _DEFAULTING_CONTAINERS:
        return None
    return language_code(lang)


def shown_language(filename: str, lang: str | None, ietf: str | None, title: str | None) -> SaidLanguage:
    """The language a track is SHOWN in: what its file writes, in one language field or the other, else its title.

    FOR WHAT A PERSON READS, NEVER FOR WHAT DECIDES. A title is somebody's words: what keeps, deletes, refuses or
    searches a file reads :func:`audio_language`, for which such a track still names nothing.

    Args:
        filename: The video's name.
        lang: The track's language, as the index holds it.
        ietf: Its newer language field, or ``None``.
        title: Its title; ``None`` or empty when it has none.

    Returns:
        The language; a title is read only when neither field names one.
    """
    code = audio_language(filename, lang) or language_code(ietf)
    return SaidLanguage(code) if code is not None else said_by_title(title)


def _has_poster(artwork_json: str | None) -> bool:
    """Read the poster flag of an ``artwork_json`` inventory.

    Args:
        artwork_json: ``{"poster": true, …}`` or ``None``.

    Returns:
        Whether a poster file was seen.
    """
    try:
        inventory = json.loads(artwork_json or "{}")
    except json.JSONDecodeError:
        return False
    return isinstance(inventory, dict) and inventory.get("poster") is True


def _to_item(raw: sqlite3.Row) -> IndexItem:
    """Build an :class:`IndexItem` from a ``_COLUMNS`` row.

    Args:
        raw: The row, read with ``sqlite3.Row`` as its factory.

    Returns:
        The item.
    """
    read = raw["date_provider_read"]
    return IndexItem(
        item_id=ItemId(raw["id"]),
        kind="show" if raw["kind"] == "show" else "movie",
        title=raw["title"],
        title_sort=raw["title_sort"] or raw["title"],
        original_title=raw["original_title"],
        year=raw["year"],
        category_id=raw["category_id"],
        overview=raw["overview"] or None,
        ids=parse_ids(raw["external_ids_json"]),
        canonical_provider=raw["canonical_provider"],
        poster_url=raw["poster_url"] or None,
        has_local_poster=_has_poster(raw["artwork_json"]),
        date_created=raw["date_created"],
        date_provider_read=float(read) if read is not None else None,
        stored_title=raw["stored_title"],
        reidentified_at=raw["reidentified_at"],
    )


def read_holders(
    conn: sqlite3.Connection, provider: str, provider_id: str, kind: Literal["movie", "show"] | None = None
) -> list[IndexItem]:
    """Read every row, live or not, carrying one provider id, of one kind.

    TMDB's movie and TV id spaces are distinct, so one number can be held by a film and by
    a show; they are no duplicate of each other (the ``(kind, provider, id)`` grouping of
    ``indexer/duplicates.py``). A TVDB id names a show; a TMDB or an IMDb id names the movie
    holders when any exist, else the show holders — a caller that knows the kind asks for it.

    Args:
        conn: An open connection to ``library.db``, with ``sqlite3.Row`` as its row factory.
        provider: ``"tvdb"``, ``"tmdb"`` or ``"imdb"``.
        provider_id: The id at that provider, as text.
        kind: The kind wanted; ``None`` takes the one the id names.

    Returns:
        The holding rows of that kind, by ``id``.
    """
    rows = conn.execute(
        f"SELECT {_COLUMNS} FROM media_item m"
        # Bare, as the index of each provider's ids covers it: under a cast, every card asked the whole library.
        f" WHERE json_extract(m.external_ids_json, '$.{provider}.series_id') IN (?, ?)"
        " ORDER BY m.id",
        bound_id(provider_id),
    ).fetchall()
    holders = [_to_item(row) for row in rows]
    shows = [row for row in holders if row.kind == "show"]
    movies = [] if provider == "tvdb" else [row for row in holders if row.kind == "movie"]
    if kind is not None:
        return movies if kind == "movie" else shows
    return movies or shows


def live_folders(conn: sqlite3.Connection, item_ids: Sequence[ItemId]) -> dict[ItemId, set[str]]:
    """Name the distinct media folders holding each item's live files.

    Args:
        conn: An open connection to ``library.db``.
        item_ids: The ``media_item`` ids asked about.

    Returns:
        ``{item_id: {"<disk id>:<category>/<media folder>", …}}`` for the items with live
        files (NFC names: macOS lists in NFD, the index may hold both).
    """
    if not item_ids:
        return {}
    marks = ", ".join("?" for _ in item_ids)
    query = (
        "SELECT x.item_id, p.disk_id, p.rel_path FROM (" + LIVE_FILES_SQL.format(ids=marks) + ") x"
        " JOIN path p ON p.id = x.path_id"
    )
    folders: dict[ItemId, set[str]] = {}
    for item_id, disk_id, rel_path in conn.execute(query, [*item_ids, *item_ids]):
        parts = unicodedata.normalize("NFC", rel_path).strip("/").split("/")
        folders.setdefault(item_id, set()).add(f"{disk_id}:{'/'.join(parts[:MEDIA_FOLDER_DEPTH])}")
    return folders


def folder_holders(conn: sqlite3.Connection, folders: Iterable[str]) -> dict[str, set[ItemId]]:
    """Name every item holding live files in some media folders, on the disks the index says are mounted.

    Args:
        conn: An open connection to ``library.db``.
        folders: Media folders as :func:`live_folders` names them
            (``"<disk id>:<category>/<media folder>"``, NFC).

    Returns:
        ``{folder: {item_id, …}}`` for the folders some item holds live files in (a file in
        a sub folder counts for its media folder); a folder on an unmounted disk holds none.
    """
    wanted = set(folders)
    disks = sorted({int(folder.split(":", 1)[0]) for folder in wanted})
    if not disks:
        return {}
    marks = ", ".join("?" for _ in disks)
    query = (
        "SELECT DISTINCT x.item_id, p.disk_id, p.rel_path FROM (" + _ALL_LIVE_FOLDERS_SQL + ") x"
        " JOIN path p ON p.id = x.path_id JOIN disk d ON d.id = p.disk_id"
        f" WHERE d.is_mounted = 1 AND p.disk_id IN ({marks})"
    )
    holders: dict[str, set[ItemId]] = {}
    for item_id, disk_id, rel_path in conn.execute(query, disks):
        parts = unicodedata.normalize("NFC", rel_path).strip("/").split("/")
        folder = f"{disk_id}:{'/'.join(parts[:MEDIA_FOLDER_DEPTH])}"
        if folder in wanted:
            holders.setdefault(folder, set()).add(item_id)
    return holders


def mounted_media_folders(conn: sqlite3.Connection, item_id: ItemId) -> list[tuple[str, str]]:
    """Name the media folders holding one item's live files on the disks the index says are mounted.

    Args:
        conn: An open connection to ``library.db``.
        item_id: The ``media_item`` id asked about.

    Returns:
        ``[(mount path, "<category>/<media folder>"), …]``, distinct and sorted; the folder is
        the index's own spelling, to be joined to the mount path as it stands. A path that
        does not name a media folder (fewer segments than ``MEDIA_FOLDER_DEPTH``, or an
        empty, ``.`` or ``..`` one among them) holds none: it would name a category or the
        disk itself.
    """
    query = (
        "SELECT DISTINCT d.mount_path, p.rel_path FROM (" + LIVE_FILES_SQL.format(ids="?") + ") x"
        " JOIN path p ON p.id = x.path_id JOIN disk d ON d.id = p.disk_id"
        " WHERE d.is_mounted = 1 AND d.mount_path IS NOT NULL"
    )
    folders: set[tuple[str, str]] = set()
    for mount_path, rel_path in conn.execute(query, (item_id, item_id)):
        segments = rel_path.strip("/").split("/")[:MEDIA_FOLDER_DEPTH]
        if len(segments) == MEDIA_FOLDER_DEPTH and not any(part in _NOT_A_NAME for part in segments):
            folders.add((mount_path, "/".join(segments)))
    return sorted(folders)


def live_episode_pairs(conn: sqlite3.Connection) -> dict[ItemId, set[tuple[int, int]]]:
    """Read the held ``(season, episode)`` pairs of every show row at once.

    Args:
        conn: An open connection to ``library.db``.

    Returns:
        ``{item_id: pairs}`` for the show rows holding at least one live episode.
    """
    pairs: dict[ItemId, set[tuple[int, int]]] = {}
    for item_id, season, episode in rows_at_once(conn, _LIVE_PAIRS_SQL, width=3):
        pairs.setdefault(item_id, set()).add((int(season), int(episode)))
    return pairs


# A French article opening a title, folded: « Le Kid » is filed under K, as a library's shelf is.
# What follows must be a word: « Un + une » keeps its first one.
_LEADING_ARTICLE: Final[re.Pattern[str]] = re.compile(
    r"^(?:(?:les?|la|une?|des)\s+|l\s*[\u0027\u2019]\s*)(?=\w)"  # french-ok: the articles a title opens on
)


def french_key(title: str) -> tuple[str, str]:
    """The French collation key of a title, without ``locale``.

    The primary level ignores accents, case and one leading French article (« Élite » sorts
    between « Eagle » and « Eternals », « Le Kid » under K); the secondary level puts the
    unaccented spelling first (« cote » before « côte »).

    Args:
        title: The title to order.

    Returns:
        ``(folded without its article, NFC casefolded)``.
    """
    # A folder filed before the providers' texts were cleaned may open on a character nobody sees.
    title = visible(title)
    return _LEADING_ARTICLE.sub("", folded(title), count=1), unicodedata.normalize("NFC", title).casefold()


def index_letter(title: str) -> str:
    """The letter a title is filed under in the A to Z order.

    Read off :func:`french_key`, so the letter is never another than the one the order used.

    Args:
        title: The title.

    Returns:
        ``"A"`` to ``"Z"``, or ``"#"`` when no Latin letter opens the key.
    """
    first = french_key(title)[0][:1].upper()
    return first if "A" <= first <= "Z" else "#"


def _tm_has_ids(external_ids_json: str | None) -> int:
    """SQL ``tm_has_ids(json)``: whether the row carries a provider id :func:`parse_ids` keeps.

    Args:
        external_ids_json: ``media_item.external_ids_json``.

    Returns:
        ``1`` when it does, ``0`` otherwise.
    """
    return int(bool(parse_ids(external_ids_json)))


class LibraryReader:
    """One read-only connection to ``library.db``, and the questions the library asks of it.

    A context manager: leaving it closes the connection.
    """

    def __init__(self, conn: sqlite3.Connection, arrivals: Callable[[], Arrived] | None = None) -> None:
        """Take an open read-only connection and register the listing's functions on it.

        Args:
            conn: The connection, ``sqlite3.Row`` as its row factory.
            arrivals: Reads what was filed, called once, by the first order that asks it; without it a title
                arrived when it entered the index.
        """
        self._conn = conn
        known: list[Arrived] = []

        def arrived(kind: str, folder: str | None, external_ids_json: str | None) -> float:
            """SQL function ``tm_arrived``: when the title last received a video.

            Args:
                kind: The row's kind.
                folder: Its media folder, if known.
                external_ids_json: Its ids.

            Returns:
                The instant, 0 when nothing says.
            """
            if arrivals is None:
                return 0.0
            if not known:
                known.append(arrivals())
            return known[0](kind, folder, external_ids_json)

        # The collation is called O(n log n) times on a page in ``AZ``: each title's key is
        # computed once per reader.
        keys: dict[str, tuple[str, str]] = {}

        def collate(left: str, right: str) -> int:
            """SQL collation ``tm_french``: compare :func:`french_key`.

            Args:
                left: One sort title.
                right: The other.

            Returns:
                Negative, zero or positive as ``left`` sorts before, with or after ``right``.
            """
            a = keys.get(left) or keys.setdefault(left, french_key(left))
            b = keys.get(right) or keys.setdefault(right, french_key(right))
            return (a > b) - (a < b)

        # How well each row answers the text searched, by its id: set by each read that searches.
        self._answers: dict[int, int] = {}
        conn.create_function("tm_answers", 1, lambda item_id: self._answers.get(item_id))
        conn.create_function("tm_arrived", 3, arrived, deterministic=True)
        conn.create_function("tm_has_ids", 1, _tm_has_ids, deterministic=True)
        conn.create_collation("tm_french", collate)

    def __enter__(self) -> LibraryReader:
        """Hand the reader out.

        Returns:
            This reader.
        """
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        """Close the connection.

        Args:
            exc_type: The exception's type, if the block raised.
            exc: The exception, if the block raised.
            tb: Its traceback, if the block raised.
        """
        self._conn.close()

    def answers(self, query: str) -> dict[int, int]:
        """Rank every row a search finds, by the one rule of every list (:mod:`~personalscraper.core.title_search`).

        Args:
            query: The text searched.

        Returns:
            ``{item_id: rank}``, the best the lowest; the rows it does not find are absent.
        """
        found: dict[int, int] = {}
        for item_id, shown, stored, original, others in self._conn.execute(_TITLES_SQL):
            rank = best_rank((shown, stored, original, *(others or "").split("\n")), query)
            if rank is not None:
                found[int(item_id)] = rank
        return found

    def _selection(self, categories: frozenset[str], query: str | None) -> tuple[str, list[str]]:
        """The SQL condition a listing's question puts on a row, the answers to its search read.

        Args:
            categories: The leaf categories to keep; empty keeps every one.
            query: The search text; ``None``, blank or bare punctuation matches every row.

        Returns:
            The condition and its parameters.
        """
        clauses: list[str] = []
        params: list[str] = []
        if categories:
            clauses.append(f"m.category_id IN ({', '.join('?' for _ in categories)})")
            params.extend(sorted(categories))
        if query is not None and says_something(query):
            self._answers = self.answers(query)
            clauses.append("tm_answers(m.id) IS NOT NULL")
        return " AND ".join(clauses) or "1", params

    @staticmethod
    def _order_keys(order: ListingOrder, reversed_: bool, searched: bool = False) -> str:
        """The ``ORDER BY`` of a listing.

        Args:
            order: The order.
            reversed_: Whether to read it the other way round: every key's direction flips.
            searched: Whether a text is searched: the best answers then come first, whichever the direction, and
                the order asked ranks those that answer as well.

        Returns:
            The keys.
        """
        down, up = ("ASC", "DESC") if reversed_ else ("DESC", "ASC")
        recent = f"{_ARRIVED_SQL} {down}, m.id {down}"
        by_title = f"{_SORT_TITLE_SQL} COLLATE tm_french {up}, {recent}"
        keys = {
            ListingOrder.RECENT: recent,
            ListingOrder.AZ: by_title,
            # NULL is below every year in SQLite: a title without one closes the newest first.
            ListingOrder.YEAR: f"m.year {down}, {by_title}",
            # ``movie`` is before ``show``.
            ListingOrder.KIND: f"m.kind {up}, {by_title}",
        }[order]
        return f"tm_answers(m.id), {keys}" if searched else keys

    def index(self, *, categories: frozenset[str], order: ListingOrder, reversed_: bool) -> ListingIndex:
        """Where each letter, or each month, starts in the listing :meth:`page` cuts into pages.

        The same rows in the same order, so a position is the rank of a row in the pages. ``AZ``
        gives the letters of its sort titles; ``RECENT`` the months rows last received a video
        in, by the machine's own calendar. A search has none: its best answers come first, not a letter's.

        Args:
            categories: The leaf categories to keep; empty keeps every one.
            order: The order, one of :data:`MARKED_ORDERS`.
            reversed_: Whether to read it the other way round.

        Returns:
            The marks and the count of rows.

        Raises:
            ValueError: On an order no landmark runs through.
        """
        if order not in MARKED_ORDERS:
            raise ValueError(f"no landmark runs through the order {order.value}")
        selected, params = self._selection(categories, None)
        mark = f"strftime('%Y-%m', {_ARRIVED_SQL}, 'unixepoch', 'localtime')"
        value = mark if order is ListingOrder.RECENT else _SORT_TITLE_SQL
        rows = self._conn.execute(
            f"SELECT {value} FROM media_item m WHERE {_LISTED_SQL} AND {selected}"
            f" ORDER BY {self._order_keys(order, reversed_)}",
            params,
        ).fetchall()
        marks: list[ListingMark] = []
        for position, (told,) in enumerate(rows):
            said = str(told) if order is ListingOrder.RECENT else index_letter(str(told))
            if not marks or marks[-1].value != said:
                marks.append(ListingMark(said, position))
        return ListingIndex(matching=len(rows), marks=tuple(marks))

    def page(
        self,
        *,
        categories: frozenset[str],
        query: str | None,
        order: ListingOrder,
        reversed_: bool,
        page: int,
        size: int = LIBRARY_PAGE_SIZE,
    ) -> ListingPage:
        """Read one page of the live, identified rows, filtered, ordered and counted in SQL.

        ``RECENT`` is the last to have received a video first (the row's entry when nothing
        was filed since, then ``id``, descending); ``AZ`` is the French collation of the sort title, ties in the recent
        order; ``YEAR`` is the newest year first, a title without one last, and ``KIND`` the films before the shows,
        both with their ties in the ``AZ`` order. Reversing flips every key's direction: the whole order read backwards.

        Args:
            categories: The leaf categories to keep; empty keeps every one.
            query: The search text (:meth:`answers`), the best answers first; ``None``, blank or bare
                punctuation matches every row.
            order: The order.
            reversed_: Whether to read it the other way round.
            page: The page, zero based; a page past the end is empty.
            size: Rows per page.

        Returns:
            The page and its three counts.

        Raises:
            ValueError: On a negative page or a size below one.
        """
        if page < 0 or size < 1:
            raise ValueError(f"page {page} of size {size} names no page")
        searched = says_something(query)
        keys = self._order_keys(order, reversed_, searched)
        # One read transaction: the counts and the page see the same snapshot even if a
        # writer commits between the two statements.
        self._conn.execute("BEGIN")
        try:
            selected, params = self._selection(categories, query)
            loaded, matching = self._conn.execute(
                f"SELECT COUNT(*), COALESCE(SUM({selected}), 0) FROM media_item m WHERE {_LISTED_SQL}", params
            ).fetchone()
            # A page past the end is empty; checked before binding, as an offset beyond
            # SQLite's 64-bit integer would raise ``OverflowError``.
            rows = (
                []
                if page * size >= matching
                else self._conn.execute(
                    f"SELECT {_COLUMNS} FROM media_item m WHERE {_LISTED_SQL} AND {selected}"
                    f" ORDER BY {keys} LIMIT ? OFFSET ?",
                    [*params, size, page * size],
                ).fetchall()
            )
        finally:
            if self._conn.in_transaction:
                self._conn.execute("COMMIT")
        filtered = bool(categories) or searched
        return ListingPage(
            items=tuple(_to_item(row) for row in rows),
            total=matching if filtered else loaded,
            matching=matching,
            loaded=loaded,
        )

    def live_items(self, kind: str | None = None) -> list[IndexItem]:
        """Read every live, identified row, the most recently added first.

        Only the orders that cross ``acquire.db`` (« missing », the incomplete list) read
        the whole library this way; a page is :meth:`page`.

        Args:
            kind: The one kind wanted (``movie`` or ``show``), so the others are not parsed; ``None`` for every kind.

        Returns:
            The rows ordered by arrival descending, then ``id`` descending.
        """
        only, values = ("", ()) if kind is None else (" AND m.kind = ?", (kind,))
        rows = self._conn.execute(
            f"SELECT {_COLUMNS} FROM media_item m WHERE {_LISTED_SQL}{only} ORDER BY {_ARRIVED_SQL} DESC, m.id DESC",
            values,
        ).fetchall()
        return [_to_item(row) for row in rows]

    def title_of(self, item_id: ItemId) -> str | None:
        """The title every screen says of one row.

        Args:
            item_id: Its primary key.

        Returns:
            It; ``None`` when no row has that key.
        """
        row = self._conn.execute(f"SELECT {_TITLE_SQL} FROM media_item m WHERE m.id = ?", (item_id,)).fetchone()
        return None if row is None else str(row[0])

    def nfo_to_review(self, limit: int) -> list[str]:
        """The titles whose sheet is invalid, then those that have none: what the NFO figures count.

        Args:
            limit: How many to name.

        Returns:
            Their titles.
        """
        rows = self._conn.execute(
            f"SELECT {_TITLE_SQL} FROM media_item m"
            " WHERE m.nfo_status IN ('invalid', 'missing') OR m.nfo_status IS NULL"
            " ORDER BY COALESCE(m.nfo_status, 'missing'), COALESCE(m.title_sort, m.title), m.id LIMIT ?",
            (limit,),
        ).fetchall()
        return [str(row[0]) for row in rows]

    def items_removed(self) -> list[tuple[str, dict[str, str], float]]:
        """The media whose row left the index, as their tombstones keep them.

        Returns:
            Each one's kind, its id at each provider, and when it left, epoch seconds.
        """
        removed: list[tuple[str, dict[str, str], float]] = []
        for payload, at in self._conn.execute(
            "SELECT payload_json, deleted_at FROM deleted_item WHERE kind = 'item' AND payload_json IS NOT NULL"
        ):
            held = json.loads(payload)
            row = held.get("snapshot", held)
            ids = json.loads(row.get("external_ids_json") or "{}")
            named = {
                str(provider): str(one["series_id"]) for provider, one in ids.items() if one and one.get("series_id")
            }
            removed.append((str(row.get("kind")), named, float(at)))
        return removed

    def typical_sizes(self) -> tuple[int | None, int | None]:
        """Read what one film and one episode of the library usually weigh: the median of the live releases.

        A figure a person is told before asking for many titles at once. An episode's file holding several
        episodes counts once, whole.

        Returns:
            The bytes of a typical film, then of a typical episode; ``None`` where the library holds none.
        """

        def middle(owner: str) -> int | None:
            """Read one median.

            Args:
                owner: What the releases belong to, as a condition.

            Returns:
                Its bytes, or ``None``.
            """
            row = self._conn.execute(_TYPICAL_SIZE_SQL.replace("{owner}", owner)).fetchone()
            return None if row is None or not row[0] else int(row[0])

        films = "mr.item_id IN (SELECT id FROM media_item WHERE kind = 'movie')"
        return middle(films), middle("mr.episode_id IS NOT NULL")

    def unidentified_items(self) -> list[UnidentifiedItem]:
        """Read the library folders no provider id names, the ones no listing serves.

        Returns:
            The live rows holding none, by sort title then id, each with the media folder the index holds for it;
            then the folders a scan saw and could not index, by title.
        """
        rows = self._conn.execute(
            f"SELECT m.id, m.kind, {_TITLE_SQL} AS title,"
            " (SELECT a.value FROM item_attribute a WHERE a.item_id = m.id AND a.key = 'dispatch_path') AS folder,"
            " (SELECT a.value FROM item_attribute a WHERE a.item_id = m.id AND a.key = 'dispatch_disk') AS disk"
            f" FROM media_item m WHERE {_UNIDENTIFIED_SQL}"
            " ORDER BY COALESCE(m.title_sort, m.title), m.id"
        ).fetchall()
        held = [UnidentifiedItem(int(row[0]), str(row[1]), str(row[2]), row[3] or None, row[4] or None) for row in rows]
        refused = [UnidentifiedItem(None, one.kind, one.title, one.path, one.disk) for one in list_all(self._conn)]
        return held + refused

    def category_counts(self) -> dict[str, int]:
        """Count the live, identified rows of each leaf category.

        Returns:
            ``{category_id: count}`` for the categories holding at least one row.
        """
        return dict(
            self._conn.execute(
                f"SELECT m.category_id, COUNT(*) FROM media_item m WHERE {_LISTED_SQL} GROUP BY m.category_id"
            ).fetchall()
        )

    def items_by_folder(self) -> list[tuple[str, IndexItem]]:
        """Read every live, identified row with the media folder the index holds for it.

        Returns:
            ``(dispatch_path, item)`` for the rows that record one.
        """
        rows = self._conn.execute(
            f"SELECT a.value AS folder, {_COLUMNS} FROM media_item m"
            " JOIN item_attribute a ON a.item_id = m.id AND a.key = 'dispatch_path'"
            f" WHERE {_LISTED_SQL}"
        ).fetchall()
        return [(str(row["folder"]), _to_item(row)) for row in rows]

    def recent(self, limit: int) -> list[IndexItem]:
        """Read the most recently added live, identified rows.

        Args:
            limit: How many.

        Returns:
            At most ``limit`` rows, newest first.
        """
        rows = self._conn.execute(
            f"SELECT {_COLUMNS} FROM media_item m WHERE {_LISTED_SQL} ORDER BY {_ARRIVED_SQL} DESC, m.id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [_to_item(row) for row in rows]

    def holders(self, provider: str, provider_id: str, kind: Literal["movie", "show"] | None = None) -> list[IndexItem]:
        """Every row, live or not, carrying one provider id (:func:`read_holders`).

        Args:
            provider: ``"tvdb"``, ``"tmdb"`` or ``"imdb"``.
            provider_id: The id at that provider, as text.
            kind: The kind wanted; ``None`` takes the one the id names.

        Returns:
            The holding rows of that kind, by ``id``.
        """
        return read_holders(self._conn, provider, provider_id, kind)

    def live_folders(self, item_ids: Sequence[ItemId]) -> dict[ItemId, set[str]]:
        """The media folders of each item's live files (:func:`live_folders`).

        Args:
            item_ids: The ``media_item`` ids asked about.

        Returns:
            ``{item_id: {"<disk id>:<category>/<media folder>", …}}`` for the items with live files.
        """
        return live_folders(self._conn, item_ids)

    def folder_holders(self, folders: Iterable[str]) -> dict[str, set[ItemId]]:
        """Every item holding live files in some media folders (:func:`folder_holders`).

        Args:
            folders: Media folders as :meth:`live_folders` names them.

        Returns:
            ``{folder: {item_id, …}}`` for the folders some item holds live files in.
        """
        return folder_holders(self._conn, folders)

    def mounted_media_folders(self, item_id: ItemId) -> list[tuple[str, str]]:
        """One item's media folders on mounted disks (:func:`mounted_media_folders`).

        Args:
            item_id: The ``media_item`` id asked about.

        Returns:
            ``[(mount path, "<category>/<media folder>"), …]``, distinct and sorted.
        """
        return mounted_media_folders(self._conn, item_id)

    def folders_holding(self, sizes: Collection[int]) -> dict[int, set[Path]]:
        """The media folders holding a video of each of these exact sizes, on a mounted disk or not.

        Args:
            sizes: Sizes in bytes.

        Returns:
            The folders, as the index spells them, of each size it knows a video of.
        """
        rows = self._conn.execute(
            "SELECT f.size_bytes, d.mount_path, p.rel_path, f.filename FROM media_file f"
            " JOIN path p ON p.id = f.path_id JOIN disk d ON d.id = p.disk_id"
            f" WHERE f.deleted_at IS NULL AND d.mount_path IS NOT NULL AND f.size_bytes IN ({_marks(sizes)})",
            tuple(sizes),
        )
        found: dict[int, set[Path]] = {}
        for size, mount, place, name in rows:
            video = Path(name).suffix.lstrip(".").lower() in VIDEO_EXTENSIONS
            if video and len(Path(place).parts) >= MEDIA_FOLDER_DEPTH:
                found.setdefault(size, set()).add(Path(mount) / media_folder_of(Path(place)))
        return found

    def episode_files(self) -> list[EpisodeFile]:
        """Every live episode video, with the numbers the index holds for it (:func:`~.episode_files.episode_files`).

        Returns:
            The files, by show, season, episode then name.
        """
        return episode_files(self._conn)

    def unplaced_files(self) -> list[UnplacedFile]:
        """Every live video of a show that no episode holds (:func:`~.episode_files.unplaced_files`).

        Returns:
            The files, by show, directory then name.
        """
        return unplaced_files(self._conn)

    def duplicate_groups(self) -> list[DuplicateGroup]:
        """The ids held by two rows or two media folders (:func:`~.duplicates.find_provider_id_duplicates`).

        Returns:
            One group per duplicated id.
        """
        return find_provider_id_duplicates(self._conn)

    def shows_with_files_side_by_side(self) -> list[tuple[int, str, str | None, str | None]]:
        """The shows with several files in one directory (:func:`~.duplicates.shows_with_files_side_by_side`).

        Returns:
            ``(item_id, title, external_ids_json, canonical_provider)`` each.
        """
        return shows_with_files_side_by_side(self._conn)

    def item_copies(self, item_id: ItemId) -> list[IndexCopy]:
        """One item's media folders with their files and streams (:func:`~.duplicates.item_copies`).

        Args:
            item_id: The ``media_item`` id asked about.

        Returns:
            One entry per ``(disk, media folder)``.
        """
        return item_copies(self._conn, item_id)

    def live_episode_pairs(self) -> dict[ItemId, set[tuple[int, int]]]:
        """The held ``(season, episode)`` pairs of every show row (:func:`live_episode_pairs`).

        Returns:
            ``{item_id: pairs}`` for the show rows holding at least one live episode.
        """
        return live_episode_pairs(self._conn)

    def any_disk_unmounted(self) -> bool:
        """Whether a disk the index knows is not mounted (``disk.is_mounted = 0``).

        Returns:
            Whether one is.
        """
        return self._conn.execute("SELECT 1 FROM disk WHERE is_mounted = 0 LIMIT 1").fetchone() is not None

    def categories_held(self, root: Path) -> set[str] | None:
        """The category folders of a disk the index holds live files in.

        Args:
            root: The disk's root, as the configuration names it.

        Returns:
            Their names, folded (:func:`~personalscraper.core.path_forms.fold_text`); ``None`` when the index knows no
            disk mounted there.
        """
        wanted = fold_text(str(root).rstrip("/"))
        disks = [
            disk_id
            for disk_id, mounted in self._conn.execute("SELECT id, mount_path FROM disk WHERE is_mounted = 1")
            if mounted is not None and fold_text(str(mounted).rstrip("/")) == wanted
        ]
        if not disks:
            return None
        marks = ", ".join("?" for _ in disks)
        return {
            fold_text(str(rel_path).strip("/").split("/")[0])
            for (rel_path,) in self._conn.execute(
                "SELECT p.rel_path FROM path p WHERE EXISTS (SELECT 1 FROM media_file f WHERE f.path_id = p.id"  # noqa: S608 — marks only
                f" AND f.deleted_at IS NULL) AND p.disk_id IN ({marks})",
                disks,
            )
        }

    def last_scan(self, mode: str | None = None) -> ScanRecord | None:
        """The newest scan, of one mode or of any.

        A ``repair`` run is no scan: draining the outbox writes one to hang its events on, at the end of the scan
        that drains it, and nobody launched it.

        Args:
            mode: The mode; ``None`` for any that walks the library.

        Returns:
            The scan; ``None`` before the first.
        """
        row = self._conn.execute(
            "SELECT id, mode, status, started_at FROM scan_run WHERE mode = COALESCE(?, mode) AND mode <> 'repair'"
            " ORDER BY started_at DESC, id DESC LIMIT 1",
            (mode,),
        ).fetchone()
        if row is None:
            return None
        return ScanRecord(
            mode=str(row["mode"]),
            status=str(row["status"]),
            started_at=float(row["started_at"]),
            frozen=self._freeze_of(int(row["id"])),
        )

    def _freeze_of(self, scan_id: int) -> dict[str, int] | None:
        """What the bulk-change guard counted when it froze a scan.

        Args:
            scan_id: The scan.

        Returns:
            Its sample's counts; ``None`` for a scan the guard did not freeze. A freeze whose record
            cannot be read is still a freeze, with no count.
        """
        row = self._conn.execute(
            "SELECT payload_json FROM scan_event WHERE scan_id = ? AND event = ? ORDER BY id DESC LIMIT 1",
            (scan_id, BULK_CHANGE_FROZEN_EVENT),
        ).fetchone()
        if row is None:
            return None
        try:
            payload = json.loads(row["payload_json"] or "{}")
        except ValueError:
            return {}
        if not isinstance(payload, dict):
            return {}
        return {
            name: int(payload[name])
            for name in ("gone", "changed", "unreadable", "asked")
            if isinstance(payload.get(name), int)
        }

    def index_figures(self) -> IndexFigures:
        """Count what the index holds and what waits on it.

        A TITLE IS COUNTED WHILE A FILE OF IT LIVES (row 760): the library lists the live items alone, and
        the System screen counted every row — an item whose files are all tombstoned stood among its films
        there and on no other screen.

        Returns:
            The figures.
        """
        row = self._conn.execute(
            "SELECT"
            f" (SELECT COUNT(*) FROM media_item m WHERE {_LIVE_SQL}) AS items,"
            f" (SELECT COUNT(*) FROM media_item m WHERE m.kind = 'movie' AND {_LIVE_SQL}) AS movies,"
            f" (SELECT COUNT(*) FROM media_item m WHERE m.kind = 'show' AND {_LIVE_SQL}) AS shows,"
            " (SELECT COUNT(*) FROM media_file WHERE deleted_at IS NULL) AS files,"
            " (SELECT COUNT(*) FROM media_item WHERE nfo_status = 'invalid') AS nfo_invalid,"
            " (SELECT COUNT(*) FROM media_item WHERE nfo_status = 'missing' OR nfo_status IS NULL) AS nfo_missing,"
            " (SELECT COUNT(*) FROM repair_queue WHERE status = 'pending') AS repair_pending,"
            " (SELECT COUNT(*) FROM index_outbox WHERE status = 'pending') AS outbox_pending,"
            " (SELECT COUNT(*) FROM media_file WHERE deleted_at IS NOT NULL) AS soft_deleted,"
            f" (SELECT COUNT(*) FROM media_item m WHERE {_UNIDENTIFIED_SQL})"
            " + (SELECT COUNT(*) FROM unidentified_folder) AS unidentified,"
            " (SELECT MIN(created_at) FROM index_outbox WHERE status = 'pending') AS outbox_oldest_at"
        ).fetchone()
        # Every figure is a count, save the oldest pending write's moment, absent when none waits.
        oldest = row["outbox_oldest_at"]
        counts = {name: int(row[name]) for name in row.keys() if name != "outbox_oldest_at"}
        without_french, unnamed = self._files_without_french()
        return IndexFigures(
            **counts,
            without_french=without_french,
            audio_unnamed=unnamed,
            outbox_oldest_at=None if oldest is None else int(oldest),
        )

    def _files_without_french(self) -> tuple[int, int]:
        """Count the live episodes and films that hold no French audio track, as the index read them.

        THE LANGUAGES ARE FOLDED ONCE, over the few the index holds (``fre``, ``fr-CA``…), and the database's engine
        keeps the files without a French one: a library's tracks never all come up here.

        What a track names is :func:`shown_language`'s to say, as the sheet reads it: an English nobody wrote is none.

        Returns:
            How many hold none for certain, and of how many it cannot be said, a track naming no language. A trailer, a
            sample and an extra are no medium asked for: neither counts them.
        """
        named = [row[0] for row in self._conn.execute("SELECT DISTINCT lang FROM media_stream WHERE kind = 'audio'")]
        french = [lang for lang in named if language_code(lang) == "fr"]
        rows = self._conn.execute(
            # THE FILES WITH A FRENCH TRACK LEAVE FIRST, before any track is gathered: they are nearly all of them.
            # ``+`` keeps to each file's own tracks: by its language, a track is looked for among half the library's.
            "SELECT p.rel_path, f.filename, json_group_array(json_array(s.lang, s.lang_ietf, s.title)) AS tracks"
            " FROM media_file f JOIN media_stream s ON s.file_id = f.id AND +s.kind = 'audio'"
            " JOIN path p ON p.id = f.path_id WHERE f.deleted_at IS NULL AND NOT EXISTS ("
            "SELECT 1 FROM media_stream t WHERE t.file_id = f.id AND +t.kind = 'audio'"
            f" AND +t.lang IN ({_marks(french)})) GROUP BY f.id",
            french,
        )
        without = unsaid = 0
        for folder, filename, tracks in rows:
            medium, file = media_folder_of(Path(folder)), Path(folder, filename)
            if is_trailer_path(medium, file) or is_sample_path(medium, file) or is_extras_path(medium, file):
                continue
            said = {shown_language(filename, *track).code for track in json.loads(tracks)}
            if "fr" in said:
                continue
            if None in said:
                unsaid += 1
            else:
                without += 1
        return without, unsaid

    def _holders_of_paths(self, paths: Iterable[str]) -> dict[str, ItemId]:
        """Name the one item whose media folder holds each path, on the disks the index says are mounted.

        Args:
            paths: Absolute paths.

        Returns:
            ``{path: item id}`` for the paths inside the media folder of exactly one item with live files.
        """
        disks = self._conn.execute(
            "SELECT id, mount_path FROM disk WHERE is_mounted = 1 AND mount_path IS NOT NULL"
        ).fetchall()
        folders: dict[str, str] = {}
        for path in paths:
            for disk_id, mount_path in disks:
                root = mount_path.rstrip("/") + "/"
                if not path.startswith(root):
                    continue
                segments = unicodedata.normalize("NFC", path[len(root) :]).strip("/").split("/")
                if len(segments) >= MEDIA_FOLDER_DEPTH:
                    folders[path] = f"{disk_id}:{'/'.join(segments[:MEDIA_FOLDER_DEPTH])}"
        holders = {
            folder: next(iter(items))
            for folder, items in folder_holders(self._conn, folders.values()).items()
            if len(items) == 1
        }
        return {path: holders[folder] for path, folder in folders.items() if folder in holders}

    def titles_of_paths(self, paths: Iterable[str]) -> dict[str, str]:
        """Name the medium whose folder holds each path, on the disks the index says are mounted.

        Args:
            paths: Absolute paths.

        Returns:
            ``{path: title}`` for the paths inside the media folder of one item with live files.
        """
        holders = self._holders_of_paths(paths)
        if not holders:
            return {}
        items = set(holders.values())
        marks = ", ".join("?" for _ in items)
        titles = dict(
            self._conn.execute(f"SELECT m.id, {_TITLE_SQL} FROM media_item m WHERE m.id IN ({marks})", list(items))
        )
        return {path: str(titles[item]) for path, item in holders.items()}

    def items_of_paths(self, paths: Iterable[str]) -> dict[str, IndexItem]:
        """Read the medium whose folder holds each path, on the disks the index says are mounted.

        Args:
            paths: Absolute paths.

        Returns:
            ``{path: item}`` for the paths inside the media folder of one item with live files.
        """
        holders = self._holders_of_paths(paths)
        if not holders:
            return {}
        items = set(holders.values())
        marks = ", ".join("?" for _ in items)
        rows = self._conn.execute(f"SELECT {_COLUMNS} FROM media_item m WHERE m.id IN ({marks})", list(items))
        held = {item.item_id: item for item in map(_to_item, rows)}
        return {path: held[item] for path, item in holders.items()}

    def kinds_of_paths(self, paths: Iterable[str]) -> dict[str, str]:
        """Say what kind of medium holds each path, on the disks the index says are mounted.

        Args:
            paths: Absolute paths.

        Returns:
            ``{path: kind}`` (``movie`` or ``show``) for the paths inside the media folder of one item with live files.
        """
        holders = self._holders_of_paths(paths)
        if not holders:
            return {}
        items = set(holders.values())
        marks = ", ".join("?" for _ in items)
        kinds = dict(self._conn.execute(f"SELECT m.id, m.kind FROM media_item m WHERE m.id IN ({marks})", list(items)))
        return {path: str(kinds[item]) for path, item in holders.items()}

    def tombstoned_media(
        self, lines: Iterable[tuple[str, float]]
    ) -> dict[tuple[str, float], tuple[str | None, str | None]]:
        """Name the medium a journal line about an index row (``index:media_item/<id>``) was written for.

        The row is gone, so its tombstone names it: the last one of that id at or before the line (an id is
        reused by a re-index, so an older tombstone of the same id is another medium).

        Args:
            lines: ``(path, ts)`` of the journal lines; any path that is not an index row is skipped.

        Returns:
            ``{(path, ts): (title, kind)}`` for each line a tombstone names.
        """
        named: dict[tuple[str, float], tuple[str | None, str | None]] = {}
        for path, ts in lines:
            item_id = path.removeprefix(_INDEX_ROW_PREFIX)
            if item_id == path or not item_id.isdigit():
                continue
            found = self._conn.execute(
                "SELECT payload_json FROM deleted_item WHERE kind = 'item' AND original_id = ? AND deleted_at <= ?"
                " ORDER BY deleted_at DESC, id DESC LIMIT 1",
                (int(item_id), ts),
            ).fetchone()
            snapshot = json.loads(found[0]).get("snapshot", {}) if found and found[0] else {}
            if snapshot.get("title"):
                named[(path, ts)] = (str(snapshot["title"]), snapshot.get("kind"))
        return named

    def titles_of_folder_names(self, names: Iterable[str]) -> dict[str, str]:
        """Name the medium held by each media folder name, on the disks the index says are mounted.

        A record that kept a medium by the folder it was filed in (a run's subject) is told in the title
        every screen says (as the NFO spells it, else the stored one), which the folder cannot hold whole.

        Args:
            names: Media folder names, as spelt on disk (``The Rookie (2018)``).

        Returns:
            ``{name: title}`` for the names exactly one item holds live files under; a name nothing holds,
            or that two items hold, is absent.
        """
        wanted = {unicodedata.normalize("NFC", name): name for name in names if name}
        if not wanted:
            return {}
        # The path column is matched as written (macOS lists in NFD, the index may hold either form), then
        # the segment is compared exactly in NFC.
        spellings = sorted({form for name in wanted for form in (name, unicodedata.normalize("NFD", name))})
        marks = " OR ".join("instr(p.rel_path, ?) > 0" for _ in spellings)
        holders: dict[str, set[ItemId]] = {}
        for item_id, rel_path in self._conn.execute(
            f"SELECT DISTINCT x.item_id, p.rel_path FROM ({_ALL_LIVE_FOLDERS_SQL}) x"
            f" JOIN path p ON p.id = x.path_id JOIN disk d ON d.id = p.disk_id WHERE d.is_mounted = 1 AND ({marks})",
            spellings,
        ):
            parts = unicodedata.normalize("NFC", rel_path).strip("/").split("/")
            if len(parts) >= MEDIA_FOLDER_DEPTH and parts[MEDIA_FOLDER_DEPTH - 1] in wanted:
                holders.setdefault(parts[MEDIA_FOLDER_DEPTH - 1], set()).add(item_id)
        single = {name: next(iter(items)) for name, items in holders.items() if len(items) == 1}
        if not single:
            return {}
        ids = ", ".join("?" for _ in single)
        titles = dict(
            self._conn.execute(
                f"SELECT m.id, {_TITLE_SQL} FROM media_item m WHERE m.id IN ({ids})", list(single.values())
            )
        )
        return {wanted[name]: str(titles[item_id]) for name, item_id in single.items()}


class LibraryIndex:
    """``library.db``, opened read-only for each read (a WAL read takes no lock)."""

    def __init__(self, db_path: Path, arrivals: Callable[[], Arrived] | None = None) -> None:
        """Name the index; nothing is opened yet.

        Args:
            db_path: Path of ``library.db``.
            arrivals: Reads what was filed, for the « recent » order; without it a title arrived when it
                entered the index.
        """
        self._db_path = db_path
        self._arrivals = arrivals

    def reader(self) -> ContextManager[LibraryReader]:
        """Open a reader, at once, to be used as a context manager that closes it.

        Read-only at the file (``mode=ro``: an absent index is an error, never a new empty
        file) and at the connection (``query_only``). A WAL index whose last writer closed
        cleanly has no ``-shm``, and some SQLite builds then refuse ``mode=ro``: the open is
        retried once ``mode=rw`` (never ``rwc``, so an absent file stays an error), still
        ``query_only``, only on « unable to open database file » with the file present
        (:func:`~personalscraper.core.sqlite.connect_read_only`). The core table is read once
        before the reader is handed out, so a file that is not a database is refused here
        rather than by the first query.

        Returns:
            The reader; its connection can take no writer lock.

        Raises:
            IndexUnavailable: When ``library.db`` is absent, cannot be opened or is not a
                database; the ``sqlite3.Error`` is its cause.
        """
        try:
            conn = connect_read_only(self._db_path, isolation_level=None, check_same_thread=False)
        except sqlite3.Error as exc:
            raise IndexUnavailable(str(exc)) from exc
        try:
            # Not the canonical writer PRAGMA set: WAL ``journal_mode`` raises on a read-only
            # connection (``connect_read_only`` already made it ``query_only``).
            conn.execute(f"PRAGMA busy_timeout={_BUSY_TIMEOUT_MS}")
            # The core table, not ``sqlite_master``: a 0-byte or schema-less file opens and passes
            # that, and the first real query then dies on « no such table ».
            conn.execute("SELECT 1 FROM media_item LIMIT 1").fetchone()
        except sqlite3.Error as exc:
            conn.close()
            raise IndexUnavailable(str(exc)) from exc
        conn.row_factory = sqlite3.Row
        return LibraryReader(conn, self._arrivals)
