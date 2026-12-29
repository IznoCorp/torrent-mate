"""BDD-backed NFO/artwork restore subsystem for re-ingested movies.

Extracted verbatim from ``movie_service.py`` (SCRAPER-10: the movie service
embedded a raw-SQL restore subsystem that pushed it toward the module-size
ceiling). The behaviour is unchanged except that the ``library.db`` lookup now
runs through a **lock-free, read-only** connection (``file:...?mode=ro`` URI),
honouring the single-writer ``library.db`` discipline — restore only ever
SELECTs, so it must never take a writer lock nor serialise unrelated commands.

When a movie in staging produces no confident TMDB match but already has a
valid ``media_item`` row (from a previous successful scrape + dispatch), the
subsystem copies the NFO and artwork files back from the original dispatch
location to the staging directory. Every early return produces a typed
:class:`RestoreOutcome` variant instead of mutating a ``ScrapeResult`` — the
caller (:meth:`~personalscraper.scraper.movie_service.MovieServiceMixin.scrape_movie`)
maps the variant onto the result.
"""

from __future__ import annotations

import json
import os
import sqlite3
import xml.etree.ElementTree as ET
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from personalscraper.core.image_file import PlaceKept, place_image
from personalscraper.indexer.repos.item_repo import _PLACEHOLDER_PROVIDER_IDS
from personalscraper.logger import get_logger
from personalscraper.scraper._film_identity import (
    RESTORE_YEAR_TOLERANCE,
    IdentityMismatch,
    identity_mismatch,
    same_under_another_title,
)

if TYPE_CHECKING:
    from personalscraper.conf.models.config import Config

log = get_logger("scraper")

#: Reads every title TMDB knows a film by, from its id.
KnownTitles = Callable[[int], Sequence[str]]

#: Provider families read from a staged NFO and compared with ``media_item.external_ids_json``.
_ID_PROVIDERS = ("tmdb", "imdb", "tvdb")


@dataclass(frozen=True)
class RestoreOutcome:
    """Base for the ``_restore_from_db`` outcome sum type."""

    pass


@dataclass(frozen=True)
class Restored(RestoreOutcome):
    """Restore succeeded — caller sets ``result.action = 'restored_from_db'``."""

    files_copied: int
    nfo_path: Path


@dataclass(frozen=True)
class NoDb(RestoreOutcome):
    """Restoration unavailable — config/db_path missing or non-file."""

    reason: str  # e.g. "config_is_none" | "db_path_is_none" | "db_path_not_path" | "db_file_missing" | "connect_failed"


@dataclass(frozen=True)
class NoMatch(RestoreOutcome):
    """No ``media_item`` row is provably the staged film (provider id, else title AND year)."""

    title: str


@dataclass(frozen=True)
class NoDispatchPath(RestoreOutcome):
    """Matched item has no ``dispatch_path`` attribute or it points to a missing dir."""

    item_id: int


@dataclass(frozen=True)
class NoNfoAtDispatch(RestoreOutcome):
    """Dispatch directory exists but contains no NFO files."""

    item_id: int
    dispatch_path: str


@dataclass(frozen=True)
class AmbiguousNfo(RestoreOutcome):
    """Multiple NFO candidates at dispatch — manual review required."""

    item_id: int
    candidates: tuple[str, ...]


@dataclass(frozen=True)
class AmbiguousRow(RestoreOutcome):
    """More than one filed movie answers the identity: nothing tells which one the staged film is.

    ``basis`` names the identity that matched several rows: ``"title_year"`` (no staged id, two
    films of that title and year), ``"staged_id"`` (the staged NFO's ids are held by two rows) or
    ``"library_nfo_id"`` (the filed NFO about to be copied names ids another row holds too).
    """

    title: str
    basis: str
    item_ids: tuple[int, ...]


@dataclass(frozen=True)
class LibraryNfoUnreadable(RestoreOutcome):
    """The filed NFO cannot be read or does not parse: never taken for « no NFO » nor « no id »."""

    item_id: int
    nfo_path: str
    error: str


@dataclass(frozen=True)
class LibraryNfoNoId(RestoreOutcome):
    """The filed NFO parses but carries no provider id: it proves no identity."""

    item_id: int
    nfo_path: str


@dataclass(frozen=True)
class LibraryNfoMismatch(RestoreOutcome):
    """The filed NFO is not its row's film: other ids, no provider in common, another year or title."""

    item_id: int
    nfo_path: str
    reason: str


@dataclass(frozen=True)
class StagedNfoKept(RestoreOutcome):
    """The staged folder already holds an NFO under the name the filed one would take: kept, nothing restored."""

    item_id: int
    nfo_path: str


@dataclass(frozen=True)
class CopyFailed(RestoreOutcome):
    """Filesystem copy failed mid-way; rollback executed."""

    files_rolled_back: int
    error: str


def _open_readonly_conn(db_file: Path) -> sqlite3.Connection:
    """Open a lock-free, read-only connection to ``library.db``.

    Uses the SQLite ``file:...?mode=ro`` URI — mirroring
    :func:`personalscraper.cli_helpers.boundary._open_readonly_indexer_conn`
    (the CLI ``db-read`` boundary) — so the connection is genuinely read-only:
    any write raises :class:`sqlite3.OperationalError`, no write-ahead log or
    migration is ever created, and no writer lock is taken. This honours the
    single-writer ``library.db`` discipline; the restore lookup only SELECTs.

    Args:
        db_file: Absolute path to an existing ``library.db`` file.

    Returns:
        An open read-only :class:`sqlite3.Connection` with the ``sqlite3.Row``
        row factory installed.
    """
    conn = sqlite3.connect(f"file:{db_file}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _staged_provider_ids(movie_dir: Path) -> dict[str, str]:
    """Read the provider ids a staged movie folder already carries in its NFO files.

    A drifted or incomplete NFO may still name the film, so completeness is not required.
    A placeholder id (``0``, ``None``, blank) is dropped: it names no film.

    Args:
        movie_dir: The staging movie folder (may not exist).

    Returns:
        ``{"tmdb": "603", ...}`` for each provider with a non-blank id, empty when the
        folder holds no NFO or none carries an id.
    """
    from personalscraper.nfo_utils import extract_nfo_metadata, glob_nfo_candidates  # noqa: PLC0415

    ids: dict[str, str] = {}
    try:
        nfo_files = glob_nfo_candidates(movie_dir)
    except OSError:
        return ids
    for nfo in nfo_files:
        meta = extract_nfo_metadata(nfo)
        for provider in _ID_PROVIDERS:
            value = str(meta.get(f"{provider}_id") or "").strip()
            # A leaked placeholder ("0", "None") is no identity: it would join every unrelated
            # film holding the same leaked value (the library never looks one up either).
            if value.lower() in _PLACEHOLDER_PROVIDER_IDS:
                continue
            if provider not in ids:
                ids[provider] = value
    return ids


def _find_restore_rows(
    conn: sqlite3.Connection,
    movie_dir: Path,
    title: str,
    year: int | None,
) -> tuple[str, list[sqlite3.Row]]:
    """Find the filed movies a staged one may be: the caller restores only when exactly one answers.

    The staged folder carrying a provider id is matched on that id alone (a different id is
    a different film, whatever the title); with no id it is matched on title AND year; with
    neither an id nor a year nothing is matched. Up to two rows are read, never one: two films
    the index keeps apart (a homonym of the same year, a remake) must surface as an ambiguity,
    not as whichever was modified last. Rows of every ``nfo_status`` are read, as the dispatch's
    id lookup (``item_repo.find_by_external_id``) reads them: a row the dispatch can pick must
    count here. The caller restores only from a ``valid`` one.

    Args:
        conn: Read-only ``library.db`` connection.
        movie_dir: The staging movie folder, whose NFO files may carry provider ids.
        title: Parsed movie title.
        year: Parsed release year, ``None`` when the folder name has none.

    Returns:
        ``(basis, rows)``: the identity used (``"staged_id"`` or ``"title_year"``, ``""`` when
        none could be) and at most two matching ``media_item`` rows (``id``, ``title``, ``media_year``,
        ``nfo_status``, ``external_ids_json``, ``dispatch_path``), newest first.
    """
    select = (
        "SELECT mi.id, mi.title, mi.year AS media_year, mi.nfo_status, mi.external_ids_json, ia.value AS dispatch_path "
        "FROM media_item mi "
        "LEFT JOIN item_attribute ia ON ia.item_id = mi.id AND ia.key = 'dispatch_path' "
        "WHERE mi.kind = 'movie' AND "
    )
    order = " ORDER BY mi.date_modified DESC LIMIT 2"
    staged_ids = _staged_provider_ids(movie_dir)
    if staged_ids:
        # Provider names come from the fixed ``_ID_PROVIDERS`` tuple, never from input.
        clauses = [f"CAST(json_extract(mi.external_ids_json, '$.{p}.series_id') AS TEXT) = ?" for p in staged_ids]
        by_id = conn.execute(select + "(" + " OR ".join(clauses) + ")" + order, tuple(staged_ids.values())).fetchall()
        return "staged_id", list(by_id)
    if year is None:
        return "", []
    by_title_year = conn.execute(select + "mi.title = ? AND mi.year = ?" + order, (title, year)).fetchall()
    return "title_year", list(by_title_year)


def _usable_ids(ids: dict[str, str | None]) -> dict[str, str]:
    """Keep the ids that name a film: blank and leaked placeholder values (``0``, ``None``) dropped.

    Args:
        ids: ``{"tmdb_id": "12345", ...}`` with any value possibly ``None``.

    Returns:
        The same keys, only those holding a real id, values stripped.
    """
    usable: dict[str, str] = {}
    for key, value in ids.items():
        text = str(value or "").strip()
        if text and text.lower() not in _PLACEHOLDER_PROVIDER_IDS:
            usable[key] = text
    return usable


def _row_ids(external_ids_json: str | None) -> dict[str, str]:
    """Read a row's ``external_ids_json`` into the ``{"tmdb_id": ...}`` shape the NFO reader gives.

    Args:
        external_ids_json: The column value (``{"tmdb": {"series_id": "12345"}, ...}``), may be empty.

    Returns:
        The row's usable ids keyed ``tmdb_id`` / ``imdb_id`` / ``tvdb_id``; empty when it names none.
    """
    # The column is JSON-checked by the schema (a malformed value is refused on write).
    raw = json.loads(external_ids_json or "{}")
    if not isinstance(raw, dict):
        return {}
    ids: dict[str, str | None] = {}
    for provider in _ID_PROVIDERS:
        entry = raw.get(provider)
        ids[f"{provider}_id"] = entry.get("series_id") if isinstance(entry, dict) else None
    return _usable_ids(ids)


def _nfo_year(text: str | None) -> int | None:
    """Read an NFO ``<year>`` exactly as production v0 compares it: four digits and nothing else.

    Args:
        text: The ``<year>`` element's text, ``None`` when the NFO has none.

    Returns:
        The year, ``None`` when absent or written any other way (a date, a padded number).
    """
    stripped = (text or "").strip()
    return int(stripped) if len(stripped) == 4 and stripped.isascii() and stripped.isdigit() else None


def _titled_otherwise(
    mismatch: IdentityMismatch, row: sqlite3.Row, tmdb_id: str | None, known_titles: KnownTitles | None
) -> bool:
    """Tell whether the filed sheet names its row's film by another of its titles, both holding the same TMDB id.

    Args:
        mismatch: The refusal of the two titles.
        row: The row (``title``, ``media_year``).
        tmdb_id: The id the sheet and the row share.
        known_titles: Every title TMDB knows a film by, ``None`` when TMDB is not to be asked.

    Returns:
        ``True`` when TMDB knows that film under the row's title. ``False`` when it does not, or did not answer.
    """
    if known_titles is None or not (tmdb_id or "").isdigit():
        return False
    try:
        return same_under_another_title(
            mismatch, row["title"], row["media_year"], lambda: known_titles(int(tmdb_id or 0))
        )
    except Exception as exc:  # noqa: BLE001 — nothing proven: the refusal stands, and the film waits for a person
        log.warning("movie_db_restore_titles_unread", title=row["title"], error_class=type(exc).__name__)
        return False


def _check_library_nfo(
    conn: sqlite3.Connection,
    row: sqlite3.Row,
    nfo_path: Path,
    title: str,
    known_titles: KnownTitles | None = None,
) -> RestoreOutcome | None:
    """Read the filed NFO before it is copied and refuse it unless it is its row's own film.

    The restore hands the staged film whatever ids this NFO holds, and the dispatch then finds
    and REPLACES the folder those ids name. So the NFO must parse and carry an id, agree with its
    row on every provider they share (and share one), and name ids no other movie row holds,
    whatever that row's ``nfo_status`` (the dispatch's id lookup reads every status).

    Args:
        conn: Read-only ``library.db`` connection.
        row: The single matched row (``id``, ``external_ids_json``).
        nfo_path: The single NFO of the row's dispatch folder.
        title: The staged title, for the log.
        known_titles: Every title TMDB knows a film by, asked when the two titles differ.

    Returns:
        ``None`` when the NFO proves its row's identity, else the refusal outcome.
    """
    from personalscraper.dispatch._identity import _first_provider_conflict  # noqa: PLC0415 — the guard's own comparison
    from personalscraper.nfo_utils import nfo_metadata_from_root  # noqa: PLC0415

    item_id = row["id"]
    # Read and parse ONCE: the ids, the title and the year are judged on the same bytes, and an NFO
    # that does not parse is unreadable, not « no id ».
    try:
        root = ET.fromstring(nfo_path.read_bytes())  # noqa: S314 — an NFO the pipeline wrote
    except (OSError, ET.ParseError) as exc:
        log.warning("movie_db_restore_refused_nfo_unreadable", title=title, nfo=str(nfo_path), error=str(exc))
        return LibraryNfoUnreadable(item_id=item_id, nfo_path=str(nfo_path), error=str(exc))
    meta = nfo_metadata_from_root(root)
    nfo_ids = _usable_ids({f"{p}_id": meta.get(f"{p}_id") for p in _ID_PROVIDERS})
    if not nfo_ids:
        log.warning("movie_db_restore_refused_nfo_no_id", title=title, nfo=str(nfo_path))
        return LibraryNfoNoId(item_id=item_id, nfo_path=str(nfo_path))
    row_ids = _row_ids(row["external_ids_json"])
    conflict = _first_provider_conflict(nfo_ids, row_ids)
    if conflict is not None:
        provider, nfo_value, row_value = conflict
        reason = f"{provider} {nfo_value} != row {row_value}"
    elif not set(nfo_ids) & set(row_ids):
        reason = "no provider in common with the row"
    else:
        reason = ""
    if reason:
        log.warning("movie_db_restore_refused_nfo_mismatch", title=title, nfo=str(nfo_path), reason=reason)
        return LibraryNfoMismatch(item_id=item_id, nfo_path=str(nfo_path), reason=reason)
    # Provider keys come from the fixed ``_ID_PROVIDERS`` tuple, never from input.
    held = [(p, nfo_ids[f"{p}_id"]) for p in _ID_PROVIDERS if f"{p}_id" in nfo_ids]
    clauses = [f"CAST(json_extract(external_ids_json, '$.{p}.series_id') AS TEXT) = ?" for p, _ in held]
    others = conn.execute(
        "SELECT id FROM media_item WHERE kind = 'movie' AND id != ? AND (" + " OR ".join(clauses) + ") LIMIT 1",
        (item_id, *(value for _, value in held)),
    ).fetchall()
    if others:
        item_ids = (item_id, *(o["id"] for o in others))
        log.warning("movie_db_restore_refused_ambiguous_row", title=title, basis="library_nfo_id", item_ids=item_ids)
        return AmbiguousRow(title=title, basis="library_nfo_id", item_ids=item_ids)
    # The year and the title are read against the ROW, not the staged folder: a row found by the
    # staged NFO's ids may rightly carry another year or name than the staged folder.
    mismatch = identity_mismatch(
        row["title"],
        row["media_year"],
        [root.findtext("title"), root.findtext("originaltitle")],
        _nfo_year(root.findtext("year")),
        year_tolerance=RESTORE_YEAR_TOLERANCE,
        year_required=True,
    )
    shared_tmdb = nfo_ids.get("tmdb_id") if row_ids.get("tmdb_id") else None
    if mismatch is not None and not _titled_otherwise(mismatch, row, shared_tmdb, known_titles):
        reason = f"nfo_{mismatch.field} {mismatch.found} != row {mismatch.expected}"
        log.warning("movie_db_restore_refused_nfo_mismatch", title=title, nfo=str(nfo_path), reason=reason)
        return LibraryNfoMismatch(item_id=item_id, nfo_path=str(nfo_path), reason=reason)
    return None


def _restore_from_db(
    config: Config | None,
    dry_run: bool,
    movie_dir: Path,
    title: str,
    year: int | None,
    known_titles: KnownTitles | None = None,
) -> RestoreOutcome:
    """Restore NFO and artwork from BDD when a re-ingested movie has a valid DB entry.

    When a movie in staging produces no confident TMDB match but already
    has a valid ``media_item`` row (from a previous successful
    scrape+dispatch), this copies the NFO and artwork files back from
    the original dispatch location to the staging directory.

    Fail-soft — every early return produces a typed ``RestoreOutcome``
    variant instead of mutating a ``ScrapeResult``.

    Args:
        config: Application config (may be None or test stub).
        dry_run: If True, log what would be copied without copying.
        movie_dir: Path to the staging movie directory.
        title: Parsed movie title for the DB lookup.
        year: Release year parsed from the staging folder name; with no provider id in the
            folder's NFO files, the lookup needs it (title AND year).
        known_titles: Every title TMDB knows a film by, asked only when the filed sheet and its row name
            one id under two titles (a translation is the same film); ``None`` refuses them.

    Returns:
        A ``RestoreOutcome`` variant (``Restored`` on success, or a
        skip/failure variant describing why restoration didn't happen).
    """
    # 1. Guard: no config or no db_path
    if config is None:
        return NoDb(reason="config_is_none")
    db_path = config.indexer.db_path
    if db_path is None:
        return NoDb(reason="db_path_is_none")
    if isinstance(db_path, str):
        db_path = Path(db_path)
    if not isinstance(db_path, Path):
        log.info(
            "movie_db_restore_skipped_db_path_not_path",
            reason="config.indexer.db_path is not a string or Path (likely MagicMock test stub)",
            type=type(db_path).__name__,
        )
        return NoDb(reason="db_path_not_path")

    db_file = db_path.expanduser()
    if not db_file.is_absolute():
        db_file = Path.cwd() / db_file
    if not db_file.is_file():
        return NoDb(reason="db_file_missing")

    # 2. Open a lock-free, read-only connection (single-writer discipline).
    try:
        conn = _open_readonly_conn(db_file)
    except Exception:
        log.warning("movie_db_restore_connect_failed", db_path=str(db_file), exc_info=True)
        return NoDb(reason="connect_failed")

    copied_files: list[Path] = []
    try:
        # 3. Look up a valid BDD entry by IDENTITY, never by the title alone: a namesake
        # (another film of the same title) would hand its filed NFO and artwork — and so its
        # provider ids — to this staged film, and the dispatch identity guard, comparing equal
        # ids, would then let it REPLACE the filed film.
        basis, rows = _find_restore_rows(conn, movie_dir, title, year)

        if not rows:
            log.info("movie_db_restore_skipped_no_match", title=title, year=year)
            return NoMatch(title=title)
        if len(rows) > 1:
            item_ids = tuple(r["id"] for r in rows)
            log.warning("movie_db_restore_refused_ambiguous_row", title=title, basis=basis, item_ids=item_ids)
            return AmbiguousRow(title=title, basis=basis, item_ids=item_ids)
        row = rows[0]
        if row["nfo_status"] != "valid":
            # The one row is the film, but its NFO is not one the index trusts: nothing to restore from.
            log.info("movie_db_restore_skipped_no_match", title=title, year=year, nfo_status=row["nfo_status"])
            return NoMatch(title=title)

        item_id = row["id"]
        dispatch_path_str = row["dispatch_path"]

        if dispatch_path_str is None:
            log.info("movie_db_restore_skipped_no_dispatch_path", title=title, item_id=item_id)
            return NoDispatchPath(item_id=item_id)

        dispatch_dir = Path(dispatch_path_str)
        if not dispatch_dir.is_dir():
            log.info(
                "movie_db_restore_skipped_dispatch_path_missing",
                title=title,
                dispatch_path=str(dispatch_dir),
            )
            return NoDispatchPath(item_id=item_id)

        # 4. Locate NFO file at dispatch location
        from personalscraper.nfo_utils import glob_nfo_candidates  # noqa: PLC0415

        nfo_files = glob_nfo_candidates(dispatch_dir)
        if not nfo_files:
            log.info(
                "movie_db_restore_skipped_no_nfo_at_dispatch",
                title=title,
                dispatch_path=str(dispatch_dir),
            )
            return NoNfoAtDispatch(item_id=item_id, dispatch_path=str(dispatch_dir))
        if len(nfo_files) > 1:
            log.info(
                "movie_db_restore_skipped_ambiguous_nfo",
                title=title,
                dispatch_path=str(dispatch_dir),
                candidates=[f.name for f in nfo_files],
            )
            return AmbiguousNfo(
                item_id=item_id,
                candidates=tuple(f.name for f in nfo_files),
            )

        dispatch_nfo = nfo_files[0]
        refused = _check_library_nfo(conn, row, dispatch_nfo, title, known_titles)
        if refused is not None:
            return refused
        dest_nfo = movie_dir / dispatch_nfo.name
        if os.path.lexists(dest_nfo):
            # A restore brings what the staged folder lacks: it never writes over a staged file, and a
            # staged NFO of that name is not the filed one.
            log.info("movie_db_restore_refused_staged_nfo", title=title, nfo=str(dest_nfo))
            return StagedNfoKept(item_id=item_id, nfo_path=str(dest_nfo))

        # 5. Locate artwork files (any image at the dispatch root)
        artwork_files: list[Path] = []
        for ext in (".jpg", ".png", ".jpeg"):
            artwork_files.extend(sorted(dispatch_dir.glob(f"*{ext}")))

        # 6. Copy (or log in dry-run mode)
        if dry_run:
            log.info(
                "movie_db_restore_would_copy",
                title=title,
                item_id=item_id,
                dispatch_path=str(dispatch_dir),
                nfo=dispatch_nfo.name,
                artwork=[f.name for f in artwork_files],
            )
            return Restored(files_copied=0, nfo_path=dest_nfo)

        import shutil

        shutil.copy2(dispatch_nfo, dest_nfo)
        copied_files.append(dest_nfo)
        log.info(
            "movie_db_restore_copied_nfo",
            src=str(dispatch_nfo),
            dst=str(dest_nfo),
        )

        for art_file in artwork_files:
            dest_art = movie_dir / art_file.name
            if os.path.lexists(dest_art):
                # The staged file is kept, and is not this restore's to take back on a failure.
                log.info("movie_db_restore_kept_staged_artwork", dst=str(dest_art))
                continue
            try:
                place_image(dest_art, art_file.read_bytes(), only_free=True)
            except PlaceKept:
                # One came while this one was read: it is the staging's own, and not this restore's to take back.
                log.info("movie_db_restore_kept_staged_artwork", dst=str(dest_art))
                continue
            copied_files.append(dest_art)
            log.info(
                "movie_db_restore_copied_artwork",
                src=str(art_file),
                dst=str(dest_art),
            )

        log.info(
            "movie_db_restore_success",
            title=title,
            item_id=item_id,
            dispatch_path=str(dispatch_dir),
            files_copied=len(copied_files),
        )
        return Restored(files_copied=len(copied_files), nfo_path=dest_nfo)

    except Exception as exc:
        log.warning(
            "movie_db_restore_failed",
            title=title,
            files_to_rollback=len(copied_files),
            exc_info=True,
        )
        for f in copied_files:
            try:
                f.unlink(missing_ok=True)
            except OSError as unlink_exc:
                log.warning(
                    "movie_db_restore_rollback_failed",
                    path=str(f),
                    error=str(unlink_exc),
                )
        return CopyFailed(files_rolled_back=len(copied_files), error=str(exc))
    finally:
        try:
            conn.close()
        except Exception:
            pass
