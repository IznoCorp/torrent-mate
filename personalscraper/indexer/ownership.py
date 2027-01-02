"""Indexer ownership predicate + adapter (RP6).

Public API:
- :func:`is_owned` (Phase 2) — SELECT-only predicate answering "does the
  library contain a live file for this work?" via a chain of EXISTS
  sub-queries.
- :class:`IndexerOwnershipChecker` (Phase 3) — the port implementation of
  ``core.ownership.OwnershipChecker``. Wraps :func:`is_owned` over a
  **lazy, read-only, lock-free** ``library.db`` connection and is
  **fail-soft**: any DB / open error → log + return ``False``.

Import direction: stdlib + ``personalscraper.core`` (port + identity) +
``personalscraper.logger``. ``indexer/`` may import ``core/`` (downward,
allowed). It does NOT import ``acquire/``.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from personalscraper._fs_utils import name_key
from personalscraper.core.identity import MediaRef
from personalscraper.core.media_types import SAMPLE_MAX_BYTES, SIDE_FILE_EXTENSIONS, VIDEO_EXTENSIONS
from personalscraper.core.ownership import LiveTitles, OwnershipUnknown, reason_of
from personalscraper.core.path_forms import is_same_or_under
from personalscraper.core.sqlite import rows_at_once
from personalscraper.logger import get_logger

log = get_logger("indexer.ownership")

#: A full scan that read every disk the config lists. Only the clean path of a scan writes the stats these two
#: clauses test: a budget-exhausted run is also written ``ok`` but carries neither key, so it is partial and
#: never counts. A scan written since ``disks_unfinished`` exists says which listed disks it did not finish:
#: it counts when that list is empty. A completed scan written before it carried only ``disks_skipped`` (the
#: key's presence marks the clean path here, its value is a count of Merkle short-circuits and is never read):
#: it is trusted, so an index of today's shape does not go blind at deploy. Any one such scan since the index
#: was created counts, not only the latest: the rows of a disk unmounted later stay true.
_COMPLETED_FULL_SCAN_SQL = (
    "SELECT 1 FROM scan_run WHERE mode = 'full' AND status = 'ok' AND disk_filter IS NULL"
    " AND finished_at IS NOT NULL"
    " AND (json_type(stats_json, '$.disks_unfinished') = 'array'"
    " OR json_type(stats_json, '$.disks_skipped') IS NOT NULL)"
    " AND COALESCE(json_array_length(stats_json, '$.disks_unfinished'), 0) = 0 LIMIT 1"
)
#: The disks the most recent completed full scan did not finish (the labels the operator can act on).
_LATEST_UNFINISHED_SQL = (
    "SELECT json_extract(stats_json, '$.disks_unfinished') FROM scan_run WHERE mode = 'full' AND status = 'ok'"
    " AND disk_filter IS NULL AND finished_at IS NOT NULL AND json_type(stats_json, '$.disks_unfinished') = 'array'"
    " ORDER BY finished_at DESC, id DESC LIMIT 1"
)


def is_owned(
    conn: sqlite3.Connection,
    *,
    kind: str,
    tvdb_id: int | None,
    tmdb_id: int | None,
    imdb_id: str | None,
    season: int | None = None,
    episode: int | None = None,
) -> bool:
    """Return True iff the library contains a live file for the given work.

    Matches ``media_item`` on the first available provider ID in priority
    order tvdb_id → tmdb_id → imdb_id, then follows the release chain to
    ``media_file`` and checks ``deleted_at IS NULL`` (live-file liveness
    filter). A soft-deleted file does not count as owned.

    Movie path:
        media_item(kind='movie', <provider_id>=?) →
        media_release(item_id) →
        media_file(deleted_at IS NULL)

    Episode path:
        media_item(kind='show', <provider_id>=?) →
        season(number=season) →
        episode(number=episode) →
        media_release(episode_id) →
        media_file(deleted_at IS NULL)

    Args:
        conn: Open, read-capable SQLite connection to the indexer database.
        kind: ``"movie"`` or ``"episode"``.
        tvdb_id: TVDB numeric ID (primary); matched first when not None.
        tmdb_id: TMDB numeric ID (fallback); matched when tvdb_id is None.
        imdb_id: IMDB string ID e.g. ``"tt0000001"`` (last resort).
        season: Season number; required when ``kind="episode"``.
        episode: Episode number; required when ``kind="episode"``.

    Returns:
        ``True`` if a live (non-soft-deleted) file exists for the work.
        ``False`` when the work is not found, has no file, or all files are
        soft-deleted.

    Raises:
        Nothing — callers must never crash on a predicate failure; the
        ``IndexerOwnershipChecker`` adapter (Phase 3) wraps this in a
        try/except for fail-soft behaviour.
    """
    if kind == "movie":
        return _is_owned_movie(conn, tvdb_id=tvdb_id, tmdb_id=tmdb_id, imdb_id=imdb_id)
    if kind == "episode":
        if season is None or episode is None:
            log.warning("is_owned.episode_missing_season_or_episode", kind=kind, season=season, episode=episode)
            return False
        return _is_owned_episode(
            conn, tvdb_id=tvdb_id, tmdb_id=tmdb_id, imdb_id=imdb_id, season=season, episode=episode
        )
    log.warning("is_owned.unknown_kind", kind=kind)
    return False


# ---------------------------------------------------------------------------
# Internal helpers — one per kind
# ---------------------------------------------------------------------------
#
# Provider IDs live in ``media_item.external_ids_json`` (migration 005 dropped
# the flat ``tvdb_id`` / ``tmdb_id`` / ``imdb_id`` columns and consolidated them
# into a hierarchical JSON column ``{provider: {series_id, episode_id}}``).
# THE BARE ``json_extract`` IS WHAT THE INDEXES ``idx_external_ids_{tvdb,tmdb,imdb}``
# COVER: under a ``CAST`` no index answers and each title asked walks the library. So
# the value is the one converted (:func:`bound_id`): an id is stored as text, and a number
# written as a number is found too.
_PROVIDER_CLAUSES: dict[str, str] = {
    name: f"json_extract(mi.external_ids_json, '$.{name}.series_id') IN (?, ?)" for name in ("tvdb", "tmdb", "imdb")
}


#: The largest whole number SQLite holds: a longer one is refused as it is bound.
_LARGEST_NUMBER = 2**63 - 1


def bound_id(value: int | str) -> tuple[int | str, str]:
    """Bind an id to a clause that compares it in both the forms it is stored in, as :data:`_PROVIDER_CLAUSES` does.

    Args:
        value: The id at the provider.

    Returns:
        It as a number where it is one SQLite can hold, then as text.
    """
    text = str(value)
    # The digits are counted first: Python itself refuses to read a number of some thousands of them.
    digits = text.isascii() and text.isdigit() and len(text) <= len(str(_LARGEST_NUMBER))
    return int(text) if digits and int(text) <= _LARGEST_NUMBER else text, text


#: The lightest file of an extension the pipeline does not list that still counts as a video. No feature or
#: episode is lighter; the side files of an unlisted extension the production index holds beside its videos
#: are all far under it (the heaviest, a « .bak » of a picture, weighs 1.3 MB).
_UNLISTED_VIDEO_MIN_BYTES = 10 * 1024 * 1024

#: The longest run of letters and digits read as a file extension, as ``core.media_types`` reads one.
_LONGEST_EXTENSION = 5

#: The stem endings that name a preview clip or a trailer (``core.media_types.is_sample_filename``,
#: ``is_trailer_filename``).
_EXTRA_STEM_ENDINGS = ("-sample", ".sample", "-trailer")


def _held_video_sql() -> str:
    """Write the SQL test of « this file is a held copy », over a ``media_file`` alias ``{alias}``.

    A HELD COPY IS TOLD BY WHAT IT IS NOT. The linker hangs every file of a folder on the release of its
    video: a season folder's « S01E02-thumb.jpg », an « .nfo », a 0-byte placeholder. A release holding
    only those owns nothing: counted as owned, the episode is never taken and the sheet says a season is
    complete that has no video. But listing the video extensions leaves out a real video kept under one
    the pipeline does not handle (« S01E03.divx », a film kept as one « .iso », « .ogm », « .asf »,
    « .m2v »): read not owned, a follow takes it again and the « Incomplets » lens lists it missing.

    So a file is a held copy when it has content, is no preview clip or trailer (named like one AND under
    :data:`~personalscraper.core.media_types.SAMPLE_MAX_BYTES`, the rule of every reader of such a name),
    and either carries an extension the pipeline lists as a video, or carries a readable extension that
    is no side file's (:data:`~personalscraper.core.media_types.SIDE_FILE_EXTENSIONS`) and weighs at
    least :data:`_UNLISTED_VIDEO_MIN_BYTES`. The readable extension and the weight keep out what a list
    of side files never ends: « trailer #1 », « theme.mp3_DOSATTRIB », « S01E01.nfo-orig », a tool's
    leftover of tomorrow.

    ``LIKE`` folds ASCII case, which every extension is; ``GLOB`` does not, so its classes hold both.

    Returns:
        The SQL fragment, ``{alias}`` left to format.
    """
    name = "{alias}.filename"
    size = "{alias}.size_bytes"
    listed = " OR ".join(f"{name} LIKE '%.{extension}'" for extension in sorted(VIDEO_EXTENSIONS))
    side = " OR ".join(f"{name} LIKE '%.{extension}'" for extension in sorted(SIDE_FILE_EXTENSIONS))
    readable = " OR ".join(f"{name} GLOB '*.{'[A-Za-z0-9]' * length}'" for length in range(1, _LONGEST_EXTENSION + 1))
    # The ending is the stem's: one more dot after it and the word belongs to the title
    # (« Free.Sample.2012.x264.mkv » is no sample).
    extra = " OR ".join(
        [f"({name} LIKE '%{ending}.%' AND {name} NOT LIKE '%{ending}.%.%')" for ending in _EXTRA_STEM_ENDINGS]
        + [f"({name} LIKE 'sample.%' AND {name} NOT LIKE 'sample.%.%')"]
    )
    return (
        f"({size} > 0"
        f" AND NOT ({size} < {SAMPLE_MAX_BYTES} AND ({extra}))"
        f" AND (({listed})"
        f" OR ({size} >= {_UNLISTED_VIDEO_MIN_BYTES} AND ({readable}) AND NOT ({side}))))"
    )


#: What makes a file a held copy (:func:`_held_video_sql`): a video with content, under whatever
#: extension, and never a side file, a preview clip or a trailer.
#: ``{alias}`` is the ``media_file`` alias of the query it is written into.
VIDEO_WITH_CONTENT_SQL = _held_video_sql()

_HELD_VIDEO_SQL = VIDEO_WITH_CONTENT_SQL.format(alias="mf")

# Base EXISTS clause for a live file linked to a movie-level media_item.
# ``+mi.kind`` keeps the kind's own index out of the plan: it lists half the library, the id's index one row.
# The {provider_clause} placeholder is replaced by the caller with a concrete
# WHERE fragment from ``_PROVIDER_CLAUSES``.
_MOVIE_EXISTS_TMPL = (
    "SELECT EXISTS("
    "SELECT 1 FROM media_item mi"
    " JOIN media_release mr ON mr.item_id = mi.id"
    " JOIN media_file mf ON mf.release_id = mr.id"
    " WHERE +mi.kind='movie' AND {provider_clause}"
    " AND mf.deleted_at IS NULL AND " + _HELD_VIDEO_SQL + ")"
)

# A release covers episodes e.number .. COALESCE(ee.number, e.number): a
# multi-episode file (« S09E23-24 ») stores its LAST episode in
# ``episode_end_id`` (migration 014) and owns the whole range, not just the
# first episode — the second half of a double finale is owned too.
_EPISODE_EXISTS_TMPL = (
    "SELECT EXISTS("
    "SELECT 1 FROM media_item mi"
    " JOIN season s ON s.item_id = mi.id"
    " JOIN episode e ON e.season_id = s.id"
    " JOIN media_release mr ON mr.episode_id = e.id"
    " LEFT JOIN episode ee ON ee.id = mr.episode_end_id"
    " JOIN media_file mf ON mf.release_id = mr.id"
    " WHERE +mi.kind='show' AND {provider_clause}"
    " AND s.number=? AND ? BETWEEN e.number AND COALESCE(ee.number, e.number)"
    " AND mf.deleted_at IS NULL AND " + _HELD_VIDEO_SQL + ")"
)


# ``e2`` enumerates every episode row the release's span covers (single-episode
# releases collapse to e2 = e via the COALESCE bound).
_OWNED_PAIRS_TMPL = (
    "SELECT DISTINCT s.number, e2.number FROM media_item mi"
    " JOIN season s ON s.item_id = mi.id"
    " JOIN episode e ON e.season_id = s.id"
    " JOIN media_release mr ON mr.episode_id = e.id"
    " LEFT JOIN episode ee ON ee.id = mr.episode_end_id"
    " JOIN episode e2 ON e2.season_id = s.id"
    " AND e2.number BETWEEN e.number AND COALESCE(ee.number, e.number)"
    " JOIN media_file mf ON mf.release_id = mr.id"
    " WHERE +mi.kind='show' AND {provider_clause}"
    " AND mf.deleted_at IS NULL AND " + _HELD_VIDEO_SQL
)


def owned_episode_pairs(
    conn: sqlite3.Connection,
    *,
    tvdb_id: int | None = None,
    tmdb_id: int | None = None,
    imdb_id: str | None = None,
) -> set[tuple[int, int]]:
    """Return every ``(season, episode)`` pair the library owns for one show.

    One query per available provider id (union of the results) — the bulk
    counterpart of the per-episode :func:`is_owned` EXISTS, used by the §5
    truth-table status so a whole series costs one round-trip instead of one
    per aired episode. Live files only (soft-deleted rows never count).

    Args:
        conn: Open connection to ``library.db``.
        tvdb_id: TVDB series id, or ``None``.
        tmdb_id: TMDB series id, or ``None``.
        imdb_id: IMDb series id, or ``None``.

    Returns:
        The set of owned ``(season_number, episode_number)`` pairs (possibly
        empty).
    """
    pairs: set[tuple[int, int]] = set()
    for provider, value in (("tvdb", tvdb_id), ("tmdb", tmdb_id), ("imdb", imdb_id)):
        if value is None:
            continue
        sql = _OWNED_PAIRS_TMPL.format(provider_clause=_PROVIDER_CLAUSES[provider])
        for row in rows_at_once(conn, sql, bound_id(value), width=2):
            pairs.add((int(row[0]), int(row[1])))
    return pairs


def _run_exists(conn: sqlite3.Connection, sql: str, params: tuple[object, ...]) -> bool:
    """Execute a single-row EXISTS query and return the boolean result.

    Args:
        conn: Open SQLite connection.
        sql: SQL SELECT EXISTS(…) string.
        params: Bind parameters.

    Returns:
        ``True`` if EXISTS returns 1, ``False`` otherwise.
    """
    row = conn.execute(sql, params).fetchone()
    return bool(row[0]) if row else False


def _is_owned_movie(
    conn: sqlite3.Connection,
    *,
    tvdb_id: int | None,
    tmdb_id: int | None,
    imdb_id: str | None,
) -> bool:
    """Check movie ownership via the provider-id priority chain.

    Args:
        conn: Open SQLite connection.
        tvdb_id: TVDB ID (tried first).
        tmdb_id: TMDB ID (tried second).
        imdb_id: IMDB ID (tried last).

    Returns:
        ``True`` if a live file exists for any matched movie item.
    """
    if tvdb_id is not None:
        sql = _MOVIE_EXISTS_TMPL.format(provider_clause=_PROVIDER_CLAUSES["tvdb"])
        if _run_exists(conn, sql, bound_id(tvdb_id)):
            return True
    if tmdb_id is not None:
        sql = _MOVIE_EXISTS_TMPL.format(provider_clause=_PROVIDER_CLAUSES["tmdb"])
        if _run_exists(conn, sql, bound_id(tmdb_id)):
            return True
    if imdb_id is not None:
        sql = _MOVIE_EXISTS_TMPL.format(provider_clause=_PROVIDER_CLAUSES["imdb"])
        if _run_exists(conn, sql, bound_id(imdb_id)):
            return True
    return False


def _is_owned_episode(
    conn: sqlite3.Connection,
    *,
    tvdb_id: int | None,
    tmdb_id: int | None,
    imdb_id: str | None,
    season: int,
    episode: int,
) -> bool:
    """Check episode ownership via the provider-id priority chain.

    Args:
        conn: Open SQLite connection.
        tvdb_id: TVDB ID (tried first).
        tmdb_id: TMDB ID (tried second).
        imdb_id: IMDB ID (tried last).
        season: Season number to match.
        episode: Episode number to match.

    Returns:
        ``True`` if a live file exists for the matched episode.
    """
    if tvdb_id is not None:
        sql = _EPISODE_EXISTS_TMPL.format(provider_clause=_PROVIDER_CLAUSES["tvdb"])
        if _run_exists(conn, sql, (*bound_id(tvdb_id), season, episode)):
            return True
    if tmdb_id is not None:
        sql = _EPISODE_EXISTS_TMPL.format(provider_clause=_PROVIDER_CLAUSES["tmdb"])
        if _run_exists(conn, sql, (*bound_id(tmdb_id), season, episode)):
            return True
    if imdb_id is not None:
        sql = _EPISODE_EXISTS_TMPL.format(provider_clause=_PROVIDER_CLAUSES["imdb"])
        if _run_exists(conn, sql, (*bound_id(imdb_id), season, episode)):
            return True
    return False


#: The columns of the ids a title is known by.
_IDS_SQL = (
    " json_extract(mi.external_ids_json, '$.tvdb.series_id'),"
    " json_extract(mi.external_ids_json, '$.tmdb.series_id'),"
    " json_extract(mi.external_ids_json, '$.imdb.series_id')"
)

#: Every live file of the items given, with the directory it lies in: what makes a folder of the library one of an
#: item's (:func:`~personalscraper.indexer.library_view.live_folders`), a film's release and an episode's alike.
LIVE_FILES_SQL = (
    "SELECT r.item_id, f.path_id FROM media_file f JOIN media_release r ON r.id = f.release_id"
    " WHERE f.deleted_at IS NULL AND r.item_id IN ({ids})"
    " UNION ALL"
    " SELECT s.item_id, f.path_id FROM media_file f JOIN media_release r ON r.id = f.release_id"
    " JOIN episode e ON e.id = r.episode_id JOIN season s ON s.id = e.season_id"
    " WHERE f.deleted_at IS NULL AND s.item_id IN ({ids})"
)

#: What makes a show held where a person is told so: its folder. The library lists it and its sheet says it is held
#: even when none of its files is a readable episode, and no other screen may say otherwise.
_SHOW_WITH_FOLDER_SQL = "mi.kind = 'show' AND EXISTS (" + LIVE_FILES_SQL.format(ids="mi.id") + ")"

#: What makes a film held: a live video.
_FILM_WITH_VIDEO_SQL = (
    "mi.kind = 'movie' AND EXISTS (SELECT 1 FROM media_release mr JOIN media_file mf ON mf.release_id = mr.id"
    " WHERE mr.item_id = mi.id AND mf.deleted_at IS NULL AND " + _HELD_VIDEO_SQL + ")"
)

#: Every title the library holds, and the ids it is known by.
_LIVE_TITLES_SQL = (
    f"SELECT mi.kind,{_IDS_SQL} FROM media_item mi WHERE mi.external_ids_json IS NOT NULL"
    f" AND (({_FILM_WITH_VIDEO_SQL}) OR ({_SHOW_WITH_FOLDER_SQL}))"
)

#: The shows of one year held, by their names, for a show no id of the library tells.
_SHOWS_OF_YEAR_SQL = (
    f"SELECT mi.title, mi.original_title,{_IDS_SQL} FROM media_item mi WHERE mi.year = ? AND {_SHOW_WITH_FOLDER_SQL}"
)


@dataclass(frozen=True)
class HeldShow:
    """A show the library holds, as it is named there.

    Attributes:
        names: Its title and its original title, those it has.
        providers: The providers an id of which it is known by.
    """

    names: tuple[str, ...]
    providers: frozenset[str]


# ---------------------------------------------------------------------------
# Port implementation — IndexerOwnershipChecker (Phase 3)
# ---------------------------------------------------------------------------


class IndexerOwnershipChecker:
    """Port implementation of :class:`~personalscraper.core.ownership.OwnershipChecker`.

    Wraps :func:`is_owned` over a **lazy, read-only, lock-free** connection to
    ``library.db``. The connection is NOT opened at construction (no boot I/O,
    no lock taken at the composition root — directly honouring the acquire.db
    lifetime-lock regression lesson): it is opened on the first :meth:`owns`
    call in autocommit + ``PRAGMA query_only=ON`` mode, so reads never take a
    writer lock and never serialise unrelated commands.

    Fail-soft contract (LOAD-BEARING): any exception from opening the database
    or running the predicate is caught, logged, and ``False`` is returned. The
    ownership check must never crash the caller (e.g. a future Follow/Ratio
    grab loop) — an unverifiable lookup degrades to "not owned" (fail-open at
    the policy level), never to a raised exception.

    This adapter lives in ``indexer/`` because it imports ``sqlite3`` +
    :func:`is_owned`; ``acquire/`` depends only on the ``core.ownership`` port
    and receives this implementation injected at the composition root.

    Import direction: imports ``core.ownership`` (port, via duck-typing — no
    runtime import needed) + ``core.identity`` (:class:`MediaRef`) only. Does
    NOT import ``acquire/`` — the allowed downward direction.

    Attributes:
        _db_path: Path to ``library.db`` (resolved by the config layer).
        _conn: Lazily-opened read-only SQLite connection, or ``None`` until the
            first :meth:`owns` call (and after :meth:`close`).
        _closed: ``True`` once :meth:`close` has run (prevents reopen).
        _strict: ``True`` for the engine's checker: an index that cannot be read, is missing, or holds no
            completed full scan raises :class:`OwnershipUnknown` instead of answering ``False`` / the
            empty set.
        _known: ``True`` once a strict checker has seen a completed full scan in the index.
        _opened_file: The device and inode of the file the connection opened: another file under the same
            path (a quarantine's replacement) closes the connection and forgets ``_known``.
    """

    def __init__(
        self, db_path: Path, *, strict: bool = False, owed_folders: Callable[[], Iterable[str]] | None = None
    ) -> None:
        """Initialise an INERT checker for ``db_path`` (no I/O).

        No connection is opened, no lock is taken, and the file is not touched
        until the first :meth:`owns` call.

        Args:
            db_path: Path to ``library.db`` (resolved by the config layer).
                The file need not exist at construction time; a missing or
                broken file surfaces as fail-soft ``False`` at lookup time.
            strict: Raise :class:`OwnershipUnknown` on an unreadable index rather than answer
                ``False`` (the acquisition engine's mode). The default keeps the lenient
                answer the screens read.
            owed_folders: The filed folders the index was not told of yet, copies under way included; ``None``
                for a reader that knows no filing.
        """
        self._owed_folders = owed_folders
        self._db_path = db_path
        self._strict = strict
        self._known = False
        self._conn: sqlite3.Connection | None = None
        self._opened_file: tuple[int, int] | None = None
        self._closed = False

    def _ensure_open(self) -> sqlite3.Connection:
        """Open the read-only, lock-free connection on first access.

        Opens ``library.db`` in autocommit mode (``isolation_level=None``) and
        applies ``PRAGMA query_only=ON`` so the connection can never take a
        writer lock. No ``BEGIN`` is issued and no lifetime lock is held — WAL
        reads are lock-free. After the first call ``self._conn`` stays open and
        subsequent calls return it directly.

        Returns:
            The open read-only :class:`sqlite3.Connection` to ``library.db``.

        Raises:
            RuntimeError: If the checker has already been closed.
            sqlite3.Error: If the database cannot be opened. The caller
                (:meth:`owns`) catches this for the fail-soft contract.
        """
        if self._closed:
            raise RuntimeError("IndexerOwnershipChecker is closed")
        if self._conn is not None and self._file_replaced():
            # THE FILE UNDER THE PATH IS ANOTHER ONE (row 728): a quarantine renamed the index away and put
            # a fresh one in its place. The open connection still reads the renamed file, and a completed
            # scan seen in it says nothing of the new one: both are forgotten, and the new file is read.
            log.warning("indexer.ownership.index_replaced", db_path=str(self._db_path))
            self._conn.close()
            self._conn = None
            self._known = False
        if self._conn is not None:
            return self._conn
        if self._strict and not self._db_path.exists():
            # Never let sqlite create an empty index where none is: that file would read as « owns nothing ».
            raise OwnershipUnknown("index_missing")
        conn = sqlite3.connect(str(self._db_path), isolation_level=None, check_same_thread=False)
        try:
            conn.execute("PRAGMA query_only=ON")
        except Exception:
            conn.close()
            raise
        self._conn = conn
        self._opened_file = self._file_identity()
        log.info("indexer.ownership.opened", db_path=str(self._db_path))
        return conn

    def _file_identity(self) -> tuple[int, int] | None:
        """Name the file now standing under the index's path.

        Returns:
            Its device and inode; ``None`` when no file stands there or it cannot be read.
        """
        try:
            stat = self._db_path.stat()
        except OSError:
            return None
        return (stat.st_dev, stat.st_ino)

    def _file_replaced(self) -> bool:
        """Whether the file under the index's path is no longer the one the connection opened.

        Returns:
            ``True`` when another file, or none, stands there.
        """
        return self._file_identity() != self._opened_file

    def _require_known(self, conn: sqlite3.Connection) -> None:
        """Raise unless the index holds a completed full scan (strict mode only).

        An index answers « owned / not owned » only after a full scan of every disk ran to its end in it. A
        file missing, a fresh schema (new install, or a quarantine's replacement), a scan still running and
        a scan that never completed all leave it unknown. A quick scan and an outbox drain never count.

        Args:
            conn: The open connection.

        Raises:
            OwnershipUnknown: ``index_missing``, ``scan_running``, ``disks_unfinished`` or ``never_scanned``.
        """
        if not self._db_path.exists():
            raise OwnershipUnknown("index_missing")
        if self._known:
            return
        if conn.execute(_COMPLETED_FULL_SCAN_SQL).fetchone() is not None:
            self._known = True
            return
        running = conn.execute("SELECT 1 FROM scan_run WHERE mode = 'full' AND status = 'running' LIMIT 1")
        if running.fetchone() is not None:
            raise OwnershipUnknown("scan_running")
        latest = conn.execute(_LATEST_UNFINISHED_SQL).fetchone()
        if latest is not None:
            labels = sorted(str(entry["label"]) for entry in json.loads(latest[0]))
            raise OwnershipUnknown("disks_unfinished", ", ".join(labels))
        raise OwnershipUnknown("never_scanned")

    def filing_owed(self, folder: Path) -> bool:
        """Say whether the library is still to be told files of a folder (the ``TellsAwaitingIndex`` port).

        A filing owed says so from before its copy until its files are linked. A disk that is not there answers
        nothing either.

        Args:
            folder: A media folder of the library.

        Returns:
            ``True`` while a filing of it is not told to the index, or its disk is absent.

        Raises:
            sqlite3.Error: When the index cannot be read.
        """
        owed = self._owed_folders() if self._owed_folders is not None else ()
        there = name_key(str(folder))
        if any(is_same_or_under(name_key(one), there) or is_same_or_under(there, name_key(one)) for one in owed):
            return True
        conn = self._ensure_open()
        return any(
            is_same_or_under(there, name_key(mount)) and not Path(mount).is_dir()
            for (mount,) in conn.execute("SELECT mount_path FROM disk WHERE mount_path IS NOT NULL")
        )

    def unlinked_videos(self, folder: Path) -> list[str]:
        """The videos of a folder the index gives to no medium (the ``TellsAwaitingIndex`` port).

        What the disk says of the files no record names (maintenance off, a link refused).

        Args:
            folder: A media folder of the library.

        Returns:
            Their file names.

        Raises:
            sqlite3.Error: When the index cannot be read.
            OSError: When the folder cannot be listed.
        """
        from personalscraper.indexer.reidentify import unlinked_videos  # noqa: PLC0415 — the scanner loads here

        return unlinked_videos(self._ensure_open(), folder)

    def owns(
        self,
        media_ref: MediaRef,
        *,
        kind: Literal["movie", "episode"],
        season: int | None = None,
        episode: int | None = None,
    ) -> bool:
        """Return True iff the library contains a live file for this work.

        Opens the read-only connection lazily, then delegates to
        :func:`is_owned`. Any exception — a missing/broken ``library.db``, a
        closed connection, or a predicate error — is caught and logged; ``False``
        is returned instead of propagating (fail-soft, LOAD-BEARING).

        Args:
            media_ref: Provider IDs (tvdb primary, tmdb fallback, imdb last).
            kind: ``"movie"`` or ``"episode"``.
            season: Season number; required when ``kind="episode"``.
            episode: Episode number; required when ``kind="episode"``.

        Returns:
            ``True`` if ownership is confirmed; ``False`` when the work is not found / all
            files are soft-deleted, and — lenient mode only — on any error.

        Raises:
            OwnershipUnknown: In strict mode, when the index is missing, cannot be opened or read, or holds
                no completed full scan.
        """
        try:
            conn = self._ensure_open()
            if self._strict:
                self._require_known(conn)
            return is_owned(
                conn,
                kind=kind,
                tvdb_id=media_ref.tvdb_id,
                tmdb_id=media_ref.tmdb_id,
                imdb_id=media_ref.imdb_id,
                season=season,
                episode=episode,
            )
        except OwnershipUnknown:
            raise
        except Exception as exc:  # noqa: BLE001 — fail-soft: never raise into the caller
            log.warning(
                "indexer.ownership.lookup_failed",
                db_path=str(self._db_path),
                kind=kind,
                tvdb_id=media_ref.tvdb_id,
                tmdb_id=media_ref.tmdb_id,
                imdb_id=media_ref.imdb_id,
                error=str(exc),
            )
            if self._strict:
                raise OwnershipUnknown("unreadable") from exc
            return False

    def owned_pairs(self, media_ref: MediaRef) -> set[tuple[int, int]]:
        """Return every owned ``(season, episode)`` pair for one show — fail-soft.

        Bulk counterpart of :meth:`owns` for the §5 truth-table status: one
        round-trip per provider id instead of one per aired episode. Any
        error (missing/locked ``library.db``) returns the empty set — the
        caller then degrades to the legacy counter-based status rather than
        mis-reporting.

        Args:
            media_ref: Provider IDs (tvdb primary, tmdb fallback, imdb last).

        Returns:
            The owned ``(season_number, episode_number)`` set (may be empty; lenient mode
            also answers empty on an error).

        Raises:
            OwnershipUnknown: In strict mode, when the index is missing, cannot be opened or read, or holds
                no completed full scan.
        """
        try:
            conn = self._ensure_open()
            if self._strict:
                self._require_known(conn)
            return owned_episode_pairs(
                conn,
                tvdb_id=media_ref.tvdb_id,
                tmdb_id=media_ref.tmdb_id,
                imdb_id=media_ref.imdb_id,
            )
        except OwnershipUnknown:
            raise
        except Exception as exc:  # noqa: BLE001 — fail-soft: never raise into the caller
            log.warning(
                "indexer.ownership.owned_pairs_failed",
                db_path=str(self._db_path),
                error=str(exc),
            )
            if self._strict:
                raise OwnershipUnknown("unreadable") from exc
            return set()

    def holds_show(self, media_ref: MediaRef) -> bool:
        """Whether the library holds a show, by any of its ids: its folder is enough — fail-soft.

        For what a person is told. :meth:`owned_pairs` says which episodes are held, and is empty for a show whose
        videos bear no episode number, or are empty: the add screen offered such a show as not held.

        Args:
            media_ref: Its provider ids.

        Returns:
            Whether it does; lenient mode also answers ``False`` on an error.

        Raises:
            OwnershipUnknown: In strict mode, when the index is missing, cannot be opened or read, or holds
                no completed full scan.
        """
        known = {"tvdb": media_ref.tvdb_id, "tmdb": media_ref.tmdb_id, "imdb": media_ref.imdb_id}
        asked = {name: one for name, one in known.items() if one is not None}
        if not asked:
            return False
        ids = " OR ".join(_PROVIDER_CLAUSES[name] for name in asked)
        try:
            conn = self._ensure_open()
            if self._strict:
                self._require_known(conn)
            sql = f"SELECT 1 FROM media_item mi WHERE ({ids}) AND {_SHOW_WITH_FOLDER_SQL} LIMIT 1"  # noqa: S608
            return (
                conn.execute(sql, [one for value in asked.values() for one in bound_id(value)]).fetchone() is not None
            )
        except OwnershipUnknown:
            raise
        except Exception as exc:  # noqa: BLE001 — fail-soft: never raise into the caller
            log.warning("indexer.ownership.holds_show_failed", db_path=str(self._db_path), error=str(exc))
            if self._strict:
                raise OwnershipUnknown("unreadable") from exc
            return False

    def live_titles(self) -> LiveTitles:
        """Read every title held at once, and whether the library could be read whole.

        For a reader of many titles, which one lookup each would hold up. Whatever the checker's mode, an index
        that is missing, unreadable or never scanned whole is SAID in the answer: what it does name is held, and
        nothing tells of the rest. A show is held by its folder, as :meth:`holds_show` says.

        Returns:
            The titles; never raises.
        """
        ids: set[tuple[str, str, str]] = set()
        try:
            if not self._db_path.exists():
                return LiveTitles(unknown="index_missing")  # never let sqlite create an empty index
            conn = self._ensure_open()
            for kind, *known in conn.execute(_LIVE_TITLES_SQL):
                ids.update(
                    (kind, name, str(one)) for name, one in zip(("tvdb", "tmdb", "imdb"), known, strict=True) if one
                )
            self._require_known(conn)
        except OwnershipUnknown as exc:
            return LiveTitles(frozenset(ids), unknown=exc.reason)
        except Exception as exc:  # noqa: BLE001 — said in the answer, never raised into the caller
            log.warning("indexer.ownership.live_titles_failed", db_path=str(self._db_path), error=str(exc))
            return LiveTitles(frozenset(ids), unknown="unreadable")
        return LiveTitles(frozenset(ids))

    def why_unknown(self) -> str | None:
        """Say why the index cannot answer now, whatever the checker's mode: a screen reads « not owned » then.

        Returns:
            One of :class:`OwnershipUnknown`'s reasons; ``None`` when it can.
        """
        try:
            if not self._db_path.exists():
                return "index_missing"  # never let sqlite create an empty index
            self._require_known(self._ensure_open())
        except Exception as exc:  # noqa: BLE001 — said in the answer, never raised into the caller
            return reason_of(exc)
        return None

    def shows_of(self, year: int) -> list[HeldShow]:
        """Read the shows held that began in one year — fail-soft.

        For a show its provider id does not tell: more than half are known by their TVDB id alone, and one that
        TMDB alone answered was said not owned.

        Args:
            year: The first-air year.

        Returns:
            The shows; empty on any error (logged), nothing being then certain.
        """
        try:
            rows = self._ensure_open().execute(_SHOWS_OF_YEAR_SQL, (year,)).fetchall()
        except Exception as exc:  # noqa: BLE001 — fail-soft: never raise into the caller
            log.warning("indexer.ownership.shows_of_failed", db_path=str(self._db_path), error=str(exc))
            return []
        return [
            HeldShow(
                names=tuple(name for name in (title, original) if name),
                providers=frozenset(name for name, one in zip(("tvdb", "tmdb", "imdb"), ids, strict=True) if one),
            )
            for title, original, *ids in rows
        ]

    def close(self) -> None:
        """Close the connection if one was opened (fail-soft, idempotent).

        Never raises (honours ``AcquireContext.close()``'s no-suppress
        contract): a connection-close error is swallowed and logged. Double-
        close is a no-op, and close-without-open (``owns`` never called) is a
        pure no-op — there is no lifetime lock to release.
        """
        if self._closed:
            return
        self._closed = True
        if self._conn is None:
            return
        try:
            self._conn.close()
        except Exception as exc:  # noqa: BLE001 — fail-soft close contract
            log.warning("indexer.ownership.close_conn_failed", error=str(exc))
        log.info("indexer.ownership.closed", db_path=str(self._db_path))


__all__ = [
    "VIDEO_WITH_CONTENT_SQL",
    "HeldShow",
    "IndexerOwnershipChecker",
    "bound_id",
    "is_owned",
    "owned_episode_pairs",
]
