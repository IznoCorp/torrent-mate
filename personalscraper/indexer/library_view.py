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
« identified » rule, :func:`parse_ids`) and the collation ``tm_french``
(:func:`french_key`). The « missing » order crosses ``acquire.db``: it stays in the
application, over :meth:`LibraryReader.live_items`.

The reader also answers what the system and maintenance pages read of the same file: the history of
``pipeline_run``, the index's health figures and the last scan.
"""

from __future__ import annotations

import json
import sqlite3
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from types import TracebackType
from typing import ContextManager, Final, Literal

from personalscraper.core.identity import ItemId, MediaRef
from personalscraper.core.sqlite import connect_read_only
from personalscraper.indexer.duplicates import DuplicateGroup, IndexCopy, find_provider_id_duplicates, item_copies
from personalscraper.indexer.repos import item_repo
from personalscraper.reports.reasons import StepReason, StepReasonCode

__all__ = [
    "LIBRARY_PAGE_SIZE",
    "MEDIA_FOLDER_DEPTH",
    "IndexFigures",
    "IndexItem",
    "IndexUnavailable",
    "LibraryIndex",
    "LibraryReader",
    "ListingOrder",
    "ListingPage",
    "PipelineStepRecord",
    "RunRow",
    "ScanRecord",
    "folder_holders",
    "fold",
    "french_key",
    "live_episode_pairs",
    "live_folders",
    "matches",
    "mounted_media_folders",
    "parse_ids",
    "read_holders",
]

#: Rows one page of the listing carries (the maquette's page size).
LIBRARY_PAGE_SIZE: Final[int] = 24

# How long a read waits on a writer's checkpoint before failing (the canonical set's value).
_BUSY_TIMEOUT_MS: Final[int] = 5000

# Placeholder ids historical scrapes leaked into NFOs; they name no medium.
_PLACEHOLDER_IDS: Final[frozenset[str]] = frozenset({"", "0", "none"})

# The order a row's ids are written in: TVDB first for a show, TMDB for a movie,
# IMDb last — the order the wire's ``ids`` object is read in.
_ID_PROVIDERS: Final[tuple[str, ...]] = ("tvdb", "tmdb", "imdb")

# Ligatures French titles carry that Unicode decomposition does not split.
_LIGATURES: Final[Mapping[str, str]] = {"œ": "oe", "æ": "ae"}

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

# The title every screen says: the one the NFO names (the folder cannot spell a colon), else the stored
# one. Row 413: the library and the filed sheet said the folder's, the follow and the sheet before
# filing the provider's.
_TITLE_SQL: Final[str] = (
    "COALESCE((SELECT NULLIF(a.value, '') FROM item_attribute a"
    f" WHERE a.item_id = m.id AND a.key = '{item_repo._ATTR_DISPLAY_TITLE}'), m.title)"
)

_COLUMNS: Final[str] = (
    f"m.id, m.kind, {_TITLE_SQL} AS title, m.title AS stored_title, m.title_sort, m.original_title, m.year,"
    " m.category_id, m.overview, m.external_ids_json, m.canonical_provider, m.poster_url, m.artwork_json,"
    " m.date_created, m.date_provider_read"
)

# The sort title as :class:`IndexItem` reads it: the title when the sort title is empty.
_SORT_TITLE_SQL: Final[str] = "COALESCE(NULLIF(m.title_sort, ''), m.title)"

# Every live file of the given items, with the disk and directory it lies in
# (movie releases and episode releases alike).
_LIVE_FOLDERS_SQL: Final[str] = (
    "SELECT r.item_id, f.path_id FROM media_file f JOIN media_release r ON r.id = f.release_id"
    " WHERE f.deleted_at IS NULL AND r.item_id IN ({ids})"
    " UNION ALL"
    " SELECT s.item_id, f.path_id FROM media_file f JOIN media_release r ON r.id = f.release_id"
    " JOIN episode e ON e.id = r.episode_id JOIN season s ON s.id = e.season_id"
    " WHERE f.deleted_at IS NULL AND s.item_id IN ({ids})"
)

# Every item's live files, whatever the item: the rule of ``_LIVE_FOLDERS_SQL`` over the
# whole index (a release of an episode holds no ``item_id`` of its own).
_ALL_LIVE_FOLDERS_SQL: Final[str] = (
    "SELECT r.item_id AS item_id, f.path_id AS path_id FROM media_file f"
    " JOIN media_release r ON r.id = f.release_id WHERE f.deleted_at IS NULL AND r.item_id IS NOT NULL"
    " UNION ALL"
    " SELECT s.item_id, f.path_id FROM media_file f JOIN media_release r ON r.id = f.release_id"
    " JOIN episode e ON e.id = r.episode_id JOIN season s ON s.id = e.season_id"
    " WHERE f.deleted_at IS NULL"
)

#: A disk holds ``<category folder>/<media folder>[/<sub folder>]``: the media folder
#: is the directory's first two segments (as ``indexer/duplicates.py`` reads it).
MEDIA_FOLDER_DEPTH: Final[int] = 2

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
    " WHERE mf.deleted_at IS NULL"
)


# The columns of a run as a list reads it; its error, its error's code and its output are read with one run only.
_RUN_COLUMNS: Final[str] = (
    "id, run_uid, trigger, dry_run, started_at, ended_at, outcome, kind, command, options_json, steps_json"
)


class IndexUnavailable(Exception):
    """library.db is absent, unopenable or not a database."""


class ListingOrder(StrEnum):
    """The listing's orders SQL computes, by their wire values."""

    RECENT = "recent"
    AZ = "az"


@dataclass(frozen=True)
class IndexItem:
    """One ``media_item`` row, as the library's reads use it.

    Attributes:
        item_id: ``media_item.id``.
        kind: ``"movie"`` or ``"show"``.
        title: The title every screen says: the NFO's, else the stored one.
        title_sort: The sort title (French articles stripped).
        original_title: The original-language title, or ``None``.
        year: The year, or ``None``.
        category_id: The engine's leaf category id.
        overview: The NFO's synopsis, or ``None``.
        ids: The provider ids, TVDB/TMDB as integers, IMDb as text; placeholders dropped.
        canonical_provider: The provider that drove the canonical scrape, or ``None``.
        poster_url: The provider poster URL the NFO names, or ``None``.
        has_local_poster: Whether the artwork inventory saw a poster file in the folder.
        date_created: When the row entered the index, epoch seconds.
        date_provider_read: When the provider data was last read (the NFO's mtime), or ``None``.
        stored_title: The stored title (the folder's spelling, without what the filesystem refuses),
            which the search matches beside ``title``; ``None`` when the caller built no row from the index.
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

    @property
    def local_poster(self) -> bool:
        """Whether the poster to show is the folder's own: none from the provider, one on disk."""
        return self.poster_url is None and self.has_local_poster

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
class PipelineStepRecord:
    """What one step of a run recorded in ``steps_json``: its outcome, its counts, its times, its reasons.

    Attributes:
        name: The step.
        status: How it ended (``success``, ``error``…), ``None`` when the entry names none.
        success_count: What it did, ``None`` when the entry does not hold it.
        skip_count: What it skipped, likewise.
        error_count: What failed, likewise.
        unmatched_count: What the scraper could not match, likewise.
        counts: Its own tally keyed by what it counted, ``None`` when it holds none.
        started_at: When it started, epoch seconds, ``None`` when not recorded.
        ended_at: When it ended, likewise.
        reasons: Why it did what it did, as codes; ``None`` when the entry stores no code.
    """

    name: str
    status: str | None = None
    success_count: int | None = None
    skip_count: int | None = None
    error_count: int | None = None
    unmatched_count: int | None = None
    counts: dict[str, int] | None = None
    started_at: float | None = None
    ended_at: float | None = None
    reasons: tuple[StepReason, ...] | None = None


@dataclass(frozen=True)
class RunRow:
    """One ``pipeline_run`` row, whatever its kind and wherever it stands.

    Attributes:
        run_uid: The run's uid.
        trigger: What started it.
        dry_run: Whether it only previewed.
        started_at: When it started, epoch seconds.
        ended_at: When it ended; ``None`` while it runs.
        outcome: How it ended, or ``running``; ``None`` when the row says nothing.
        kind: ``pipeline`` or ``maintenance``.
        command: The command it ran; ``None`` for a pipeline run.
        options_json: What it was asked, as recorded.
        steps: The steps it recorded, in order.
        error: The error as recorded; read with one run only.
        output_tail: The tail of its output; read with one run only.
        error_code: The code of a failure the engine composed (a timeout), as recorded; ``None``
            for an exception; read with one run only.
        error_params: The facts of that code, a JSON object as recorded; read with one run only.
    """

    run_uid: str
    trigger: str
    dry_run: bool
    started_at: float
    ended_at: float | None
    outcome: str | None
    kind: str
    command: str | None
    options_json: str | None
    steps: tuple[PipelineStepRecord, ...]
    error: str | None = None
    output_tail: str | None = None
    error_code: str | None = None
    error_params: str | None = None


@dataclass(frozen=True)
class ScanRecord:
    """One ``scan_run`` row.

    Attributes:
        mode: The scan's mode.
        status: ``running``, ``ok``, ``failed`` or ``aborted``.
        started_at: When it started, epoch seconds.
    """

    mode: str
    status: str
    started_at: float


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
        soft_deleted: Tombstoned files.
        unidentified: Items with no canonical provider.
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


@dataclass(frozen=True)
class PipelineRunRecord:
    """One settled pipeline run, as ``pipeline_run`` holds it.

    Attributes:
        run_uid: The run's uid.
        trigger: What started it.
        started_at: When it started, epoch seconds.
        ended_at: When it ended, epoch seconds.
        outcome: How it ended (``success``, ``error``, ``killed``…).
        steps: The steps it recorded, in the order it ran them.
    """

    run_uid: str
    trigger: str
    started_at: float
    ended_at: float
    outcome: str
    steps: tuple[PipelineStepRecord, ...]


def _count(value: object) -> int | None:
    """A count of a ``steps_json`` entry; anything but an integer is no count.

    Args:
        value: The entry's value.

    Returns:
        The integer; ``None`` for a missing or malformed one.
    """
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _moment(value: object) -> float | None:
    """A time of a ``steps_json`` entry; anything but a number is no time.

    Args:
        value: The entry's value.

    Returns:
        The epoch seconds; ``None`` for a missing or malformed one.
    """
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) else None


def _reasons(value: object) -> tuple[StepReason, ...] | None:
    """The reason codes of a ``steps_json`` entry; a code or a parameter of no known shape is left out.

    Args:
        value: The entry's ``reason_codes``.

    Returns:
        The reasons; ``None`` when the entry stores no list of them.
    """
    if not isinstance(value, list):
        return None
    reasons: list[StepReason] = []
    for stored in value:
        if not isinstance(stored, dict) or not isinstance(stored.get("params"), dict):
            continue
        try:
            reasons.append(StepReason(StepReasonCode(str(stored.get("code"))), stored["params"]))
        except (ValueError, TypeError):
            continue
    return tuple(reasons)


def _step_record(entry: dict[str, object], name: str) -> PipelineStepRecord:
    """One ``steps_json`` entry as a record; a malformed value is read as absent.

    Args:
        entry: The entry.
        name: Its step's name, already read.

    Returns:
        The record.
    """
    status = entry.get("status")
    raw_counts = entry.get("counts")
    counts = (
        {key: value for key, value in raw_counts.items() if isinstance(key, str) and _count(value) is not None}
        if isinstance(raw_counts, dict)
        else None
    )
    return PipelineStepRecord(
        name=name,
        status=status if isinstance(status, str) else None,
        success_count=_count(entry.get("success_count")),
        skip_count=_count(entry.get("skip_count")),
        error_count=_count(entry.get("error_count")),
        unmatched_count=_count(entry.get("unmatched_count")),
        counts=counts or None,
        started_at=_moment(entry.get("started_at")),
        ended_at=_moment(entry.get("ended_at")),
        reasons=_reasons(entry.get("reason_codes")),
    )


def _step_records(steps_json: str | None) -> tuple[PipelineStepRecord, ...]:
    """The steps of a ``steps_json`` array; a malformed one records none, an entry with no name is skipped.

    Args:
        steps_json: The column, ``None`` for a run that recorded no step.

    Returns:
        The records, in order.
    """
    if not steps_json:
        return ()
    try:
        steps = json.loads(steps_json)
    except ValueError:
        return ()
    if not isinstance(steps, list):
        return ()
    return tuple(
        _step_record(step, step["name"])
        for step in steps
        if isinstance(step, dict) and isinstance(step.get("name"), str)
    )


def _run_row(row: sqlite3.Row) -> RunRow:
    """A ``pipeline_run`` row selected with ``_RUN_COLUMNS``, with or without its error and output.

    Args:
        row: The row.

    Returns:
        The run.
    """
    columns = row.keys()
    return RunRow(
        run_uid=str(row["run_uid"]),
        trigger=str(row["trigger"]),
        dry_run=bool(row["dry_run"]),
        started_at=float(row["started_at"]),
        ended_at=_moment(row["ended_at"]),
        outcome=None if row["outcome"] is None else str(row["outcome"]),
        kind=str(row["kind"]),
        command=None if row["command"] is None else str(row["command"]),
        options_json=None if row["options_json"] is None else str(row["options_json"]),
        steps=_step_records(row["steps_json"]),
        error=row["error"] if "error" in columns else None,
        output_tail=row["output_tail"] if "output_tail" in columns else None,
        error_code=row["error_code"] if "error_code" in columns else None,
        error_params=row["error_params"] if "error_params" in columns else None,
    )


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
        if value is None or str(value).strip().lower() in _PLACEHOLDER_IDS:
            continue
        text = str(value).strip()
        if provider == "imdb":
            ids[provider] = text
        elif text.isdigit():
            ids[provider] = int(text)
    return ids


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
        f" WHERE CAST(json_extract(m.external_ids_json, '$.{provider}.series_id') AS TEXT) = ?"
        " ORDER BY m.id",
        (provider_id,),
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
        "SELECT x.item_id, p.disk_id, p.rel_path FROM (" + _LIVE_FOLDERS_SQL.format(ids=marks) + ") x"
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
        "SELECT DISTINCT d.mount_path, p.rel_path FROM (" + _LIVE_FOLDERS_SQL.format(ids="?") + ") x"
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
    for item_id, season, episode in conn.execute(_LIVE_PAIRS_SQL):
        pairs.setdefault(item_id, set()).add((int(season), int(episode)))
    return pairs


def fold(text: str) -> str:
    """Fold a title for comparison: accents and case dropped, ligatures spelt out.

    Args:
        text: Any title, NFC or NFD.

    Returns:
        The folded text (« Élite » → « elite », « Œdipe » → « oedipe »).
    """
    decomposed = unicodedata.normalize("NFD", text)
    bare = "".join(char for char in decomposed if not unicodedata.combining(char)).casefold()
    return "".join(_LIGATURES.get(char, char) for char in bare)


def french_key(title: str) -> tuple[str, str]:
    """The French collation key of a title, without ``locale``.

    The primary level ignores accents and case (« Élite » sorts between « Eagle » and
    « Eternals »); the secondary level puts the unaccented spelling first (« cote »
    before « côte »).

    Args:
        title: The title to order.

    Returns:
        ``(folded, NFC casefolded)``.
    """
    return fold(title), unicodedata.normalize("NFC", title).casefold()


def matches(item: IndexItem, query: str) -> bool:
    """Whether an item's title, stored title or original title contains the question, ignoring accents and case.

    Args:
        item: The item.
        query: The search text; blank matches every item.

    Returns:
        Whether it matches.
    """
    wanted = fold(query.strip())
    if not wanted:
        return True
    return any(
        text is not None and wanted in fold(text) for text in (item.title, item.stored_title, item.original_title)
    )


def _tm_fold(text: str | None) -> str | None:
    """SQL ``tm_fold(text)``: :func:`fold`, ``NULL`` kept.

    Args:
        text: The column value.

    Returns:
        The folded text, or ``None`` for ``NULL``.
    """
    return fold(text) if text is not None else None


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

    def __init__(self, conn: sqlite3.Connection) -> None:
        """Take an open read-only connection and register the listing's functions on it.

        Args:
            conn: The connection, ``sqlite3.Row`` as its row factory.
        """
        self._conn = conn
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

        conn.create_function("tm_fold", 1, _tm_fold, deterministic=True)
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

        ``RECENT`` is the most recently added first (``date_created``, then ``id``,
        descending); ``AZ`` is the French collation of the sort title, ties in the recent
        order. Reversing flips every key's direction: the whole order read backwards.

        Args:
            categories: The leaf categories to keep; empty keeps every one.
            query: The search text, matched in the displayed title, the stored (folder) title and the
                original title ignoring accents and case; ``None`` or blank matches every row.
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
        clauses: list[str] = []
        params: list[str] = []
        if categories:
            clauses.append(f"m.category_id IN ({', '.join('?' for _ in categories)})")
            params.extend(sorted(categories))
        wanted = fold(query.strip()) if query is not None else ""
        if wanted:
            clauses.append(
                f"(instr(tm_fold({_TITLE_SQL}), ?) > 0 OR instr(tm_fold(m.title), ?) > 0"
                " OR (m.original_title IS NOT NULL AND instr(tm_fold(m.original_title), ?) > 0))"
            )
            params.extend((wanted, wanted, wanted))
        selected = " AND ".join(clauses) or "1"
        down, up = ("ASC", "DESC") if reversed_ else ("DESC", "ASC")
        recent = f"m.date_created {down}, m.id {down}"
        keys = recent if order is ListingOrder.RECENT else f"{_SORT_TITLE_SQL} COLLATE tm_french {up}, {recent}"
        # One read transaction: the counts and the page see the same snapshot even if a
        # writer commits between the two statements.
        self._conn.execute("BEGIN")
        try:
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
        filtered = bool(categories) or bool(query and query.strip())
        return ListingPage(
            items=tuple(_to_item(row) for row in rows),
            total=matching if filtered else loaded,
            matching=matching,
            loaded=loaded,
        )

    def live_items(self) -> list[IndexItem]:
        """Read every live, identified row, the most recently added first.

        Only the orders that cross ``acquire.db`` (« missing », the incomplete list) read
        the whole library this way; a page is :meth:`page`.

        Returns:
            The rows ordered by ``date_created`` descending, then ``id`` descending.
        """
        rows = self._conn.execute(
            f"SELECT {_COLUMNS} FROM media_item m WHERE {_LISTED_SQL} ORDER BY m.date_created DESC, m.id DESC"
        ).fetchall()
        return [_to_item(row) for row in rows]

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

    def recent(self, limit: int) -> list[IndexItem]:
        """Read the most recently added live, identified rows.

        Args:
            limit: How many.

        Returns:
            At most ``limit`` rows, newest first.
        """
        rows = self._conn.execute(
            f"SELECT {_COLUMNS} FROM media_item m WHERE {_LISTED_SQL} ORDER BY m.date_created DESC, m.id DESC LIMIT ?",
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

    def duplicate_groups(self) -> list[DuplicateGroup]:
        """The ids held by two rows or two media folders (:func:`~.duplicates.find_provider_id_duplicates`).

        Returns:
            One group per duplicated id.
        """
        return find_provider_id_duplicates(self._conn)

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

    def run_outcome(self, run_uid: str) -> str | None:
        """The outcome of one run's ``pipeline_run`` row.

        Args:
            run_uid: The run's uid.

        Returns:
            Its ``outcome`` (``'running'`` while unfinished); ``None`` when no row has that uid.
        """
        row = self._conn.execute("SELECT outcome FROM pipeline_run WHERE run_uid = ?", (run_uid,)).fetchone()
        return None if row is None else str(row["outcome"])

    def dry_run_succeeded_since(self, command: str, options_json: str, since: float) -> bool:
        """Whether a maintenance dry run of *command* succeeded and ended at *since* or later.

        Args:
            command: The action's id.
            options_json: The canonical options it ran with.
            since: The earliest end that counts (epoch).

        Returns:
            ``True`` when a ``pipeline_run`` row says so.
        """
        row = self._conn.execute(
            "SELECT 1 FROM pipeline_run WHERE kind = 'maintenance' AND command = ? AND options_json = ? "
            "AND dry_run = 1 AND outcome = 'success' AND ended_at >= ? LIMIT 1",
            (command, options_json, since),
        ).fetchone()
        return row is not None

    def last_pipeline_run(self) -> PipelineRunRecord | None:
        """The newest settled pipeline run: its ``kind`` ``pipeline``, its outcome no longer ``running``.

        Returns:
            The run; ``None`` when none has ended yet.
        """
        row = self._conn.execute(
            "SELECT run_uid, trigger, started_at, ended_at, outcome, steps_json FROM pipeline_run "
            "WHERE kind = 'pipeline' AND outcome IS NOT NULL AND outcome != 'running' AND ended_at IS NOT NULL "
            "ORDER BY started_at DESC, id DESC LIMIT 1"
        ).fetchone()
        if row is None:
            return None
        return PipelineRunRecord(
            run_uid=str(row["run_uid"]),
            trigger=str(row["trigger"]),
            started_at=float(row["started_at"]),
            ended_at=float(row["ended_at"]),
            outcome=str(row["outcome"]),
            steps=_step_records(row["steps_json"]),
        )

    def history_page(
        self, *, kind: str | None, ascending: bool, limit: int, offset: int, quiet_commands: frozenset[str]
    ) -> tuple[tuple[RunRow, ...], int]:
        """Read one page of the history and how many runs it is a page of, in one statement.

        A successful run of a quiet command is in neither; a quiet run that failed, or still runs, is in both.
        A run is placed by its start, a tunnel's passage by its filing.

        Args:
            kind: ``pipeline`` or ``maintenance``; ``None`` keeps both.
            ascending: Oldest first instead of newest first.
            limit: The most rows.
            offset: How many to skip.
            quiet_commands: The commands whose successful runs are left out.

        Returns:
            The page's runs and the total of the listed ones.
        """
        quiet = sorted(quiet_commands)
        way = "ASC" if ascending else "DESC"
        # A tunnel's passage is dated by its filing: its row is written settled, and two seasons of one
        # show opened together are filed one after the other (row 414 D22).
        at = "COALESCE(CASE WHEN command = 'tunnel' THEN ended_at END, started_at)"
        # The count joins the page, so a page past the end still answers the total.
        rows = self._conn.execute(
            f"WITH listed AS (SELECT {_RUN_COLUMNS}, {at} AS listed_at FROM pipeline_run WHERE (? IS NULL OR kind = ?)"
            f" AND NOT (outcome IS 'success' AND COALESCE(command, '') IN ({', '.join('?' for _ in quiet)})))"
            " SELECT counted.total, page.* FROM (SELECT COUNT(*) AS total FROM listed) counted"
            f" LEFT JOIN (SELECT * FROM listed ORDER BY listed_at {way}, id {way} LIMIT ? OFFSET ?) page ON 1"
            f" ORDER BY page.listed_at {way}, page.id {way}",
            (kind, kind, *quiet, limit, offset),
        ).fetchall()
        return tuple(_run_row(row) for row in rows if row["id"] is not None), int(rows[0]["total"])

    def run(self, run_uid: str) -> RunRow | None:
        """One run, with its error and its output.

        Args:
            run_uid: The run's uid.

        Returns:
            It; ``None`` when no row has that uid.
        """
        row = self._conn.execute(
            f"SELECT {_RUN_COLUMNS}, error, output_tail, error_code, error_params FROM pipeline_run WHERE run_uid = ?",
            (run_uid,),
        ).fetchone()
        return None if row is None else _run_row(row)

    def runs_since(self, since: float) -> tuple[int, int, RunRow | None]:
        """How many runs started since an instant failed, out of how many, and the latest that did.

        Args:
            since: The instant, epoch seconds.

        Returns:
            ``(failed, ran, latest failed run or None)``.
        """
        ran, failed = self._conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(outcome IS 'error'), 0) FROM pipeline_run WHERE started_at >= ?", (since,)
        ).fetchone()
        row = self._conn.execute(
            f"SELECT {_RUN_COLUMNS} FROM pipeline_run WHERE started_at >= ? AND outcome = 'error'"
            " ORDER BY started_at DESC, id DESC LIMIT 1",
            (since,),
        ).fetchone()
        return int(failed), int(ran), None if row is None else _run_row(row)

    def running_runs(self) -> list[tuple[str, int | None]]:
        """Every run still ``running``, with the process that wrote it.

        Returns:
            ``(run_uid, pid)`` per row, oldest first; ``pid`` is ``None`` when the row names none.
        """
        rows = self._conn.execute(
            "SELECT run_uid, pid FROM pipeline_run WHERE outcome = 'running' ORDER BY started_at, id"
        ).fetchall()
        return [(str(row["run_uid"]), None if row["pid"] is None else int(row["pid"])) for row in rows]

    def running_run_of_pid(self, pid: int) -> RunRow | None:
        """The newest run still ``running`` under a process id.

        Args:
            pid: The process.

        Returns:
            The run; ``None`` when no running row names it.
        """
        row = self._conn.execute(
            f"SELECT {_RUN_COLUMNS} FROM pipeline_run WHERE outcome = 'running' AND pid = ?"
            " ORDER BY started_at DESC, id DESC LIMIT 1",
            (pid,),
        ).fetchone()
        return None if row is None else _run_row(row)

    def last_run_of(self, command: str) -> RunRow | None:
        """The newest run of a command that wrote for real, over the whole of what it works on.

        A dry run is not one, nor is a run whose options name a follow: it passed over that follow alone.

        Args:
            command: The command, exactly as recorded.

        Returns:
            The run; ``None`` when it never ran.
        """
        row = self._conn.execute(
            f"SELECT {_RUN_COLUMNS} FROM pipeline_run WHERE command = ? AND dry_run = 0"
            # ``json_extract`` raises on a malformed text, hence the ``CASE``.
            " AND (CASE WHEN json_valid(options_json) THEN json_extract(options_json, '$.followed_id') END) IS NULL"
            " ORDER BY started_at DESC, id DESC LIMIT 1",
            (command,),
        ).fetchone()
        return None if row is None else _run_row(row)

    def last_scan(self, mode: str | None = None) -> ScanRecord | None:
        """The newest scan, of one mode or of any.

        Args:
            mode: The mode; ``None`` for any.

        Returns:
            The scan; ``None`` before the first.
        """
        row = self._conn.execute(
            "SELECT mode, status, started_at FROM scan_run WHERE (? IS NULL OR mode = ?)"
            " ORDER BY started_at DESC, id DESC LIMIT 1",
            (mode, mode),
        ).fetchone()
        if row is None:
            return None
        return ScanRecord(mode=str(row["mode"]), status=str(row["status"]), started_at=float(row["started_at"]))

    def index_figures(self) -> IndexFigures:
        """Count what the index holds and what waits on it.

        Returns:
            The figures.
        """
        row = self._conn.execute(
            "SELECT"
            " (SELECT COUNT(*) FROM media_item) AS items,"
            " (SELECT COUNT(*) FROM media_item WHERE kind = 'movie') AS movies,"
            " (SELECT COUNT(*) FROM media_item WHERE kind = 'show') AS shows,"
            " (SELECT COUNT(*) FROM media_file WHERE deleted_at IS NULL) AS files,"
            " (SELECT COUNT(*) FROM media_item WHERE nfo_status = 'invalid') AS nfo_invalid,"
            " (SELECT COUNT(*) FROM media_item WHERE nfo_status = 'missing' OR nfo_status IS NULL) AS nfo_missing,"
            " (SELECT COUNT(*) FROM repair_queue WHERE status = 'pending') AS repair_pending,"
            " (SELECT COUNT(*) FROM index_outbox WHERE status = 'pending') AS outbox_pending,"
            " (SELECT COUNT(*) FROM media_file WHERE deleted_at IS NOT NULL) AS soft_deleted,"
            " (SELECT COUNT(*) FROM media_item WHERE canonical_provider IS NULL) AS unidentified"
        ).fetchone()
        return IndexFigures(**{name: int(row[name]) for name in row.keys()})

    def titles_of_paths(self, paths: Iterable[str]) -> dict[str, str]:
        """Name the medium whose folder holds each path, on the disks the index says are mounted.

        Args:
            paths: Absolute paths.

        Returns:
            ``{path: title}`` for the paths inside the media folder of one item with live files.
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
        if not holders:
            return {}
        marks = ", ".join("?" for _ in holders)
        titles = dict(
            self._conn.execute(
                f"SELECT m.id, {_TITLE_SQL} FROM media_item m WHERE m.id IN ({marks})", list(holders.values())
            )
        )
        return {path: str(titles[holders[folder]]) for path, folder in folders.items() if folder in holders}

    def titles_of_folder_names(self, names: Iterable[str]) -> dict[str, str]:
        """Name the medium held by each media folder name, on the disks the index says are mounted.

        A record that kept a medium by the folder it was filed in (a run's subject) is told in the title
        every screen says (the NFO's, else the stored one), which the folder cannot spell.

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

    def __init__(self, db_path: Path) -> None:
        """Name the index; nothing is opened yet.

        Args:
            db_path: Path of ``library.db``.
        """
        self._db_path = db_path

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
        return LibraryReader(conn)
