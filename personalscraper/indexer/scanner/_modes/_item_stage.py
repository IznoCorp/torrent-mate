"""Unified item/season/episode/issue upsert stage for ScanMode.full.

Self-contained port of the ``media_item`` write path from the former library
scanner module (functions ``_upsert_media_item``,
``_upsert_seasons_and_episodes``, ``_detect_issues``, ``_ensure_disk_row``,
``scan_movie_dir``, ``scan_tvshow_dir``). During the lib-fold Phase 2
parallel-path window this module duplicated that logic on purpose: both the
legacy ``library-scan`` path and the new ``library-index --mode full`` path had
to produce byte-identical ``media_item`` rows (the golden test asserts the
equality), before Phase 3 deleted the legacy scanner module.

Exports
-------
build_item_row          Build a ``media_item`` column dict from parsed NFO inputs.
upsert_item_with_attrs  Write media_item (item_repo.upsert) + item_attribute + item_issue.
scan_and_stage_dir      High-level: parse the NFO in a media dir, detect issues, upsert.
_ensure_disk_row        DEV #50: guarantee a disk row exists before FK writes.
"""

from __future__ import annotations

import json
import re
import sqlite3
import time
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any
from xml.etree import ElementTree as ET

from personalscraper._fs_utils import is_apple_double, name_key
from personalscraper.conf.ids import AUDIOBOOKS, NON_VIDEO_CATEGORY_IDS, TV_CATEGORY_IDS
from personalscraper.core.dir_entries import is_dir_entry, is_file_entry
from personalscraper.core.dispatch_marks import is_dispatch_mark
from personalscraper.core.media_types import VIDEO_EXTENSIONS as _VIDEO_EXTENSIONS
from personalscraper.core.sqlite._fs_probe import is_mounted
from personalscraper.indexer.own_folder import (
    forget_gone_second_folders,
    own_folder_elsewhere,
    own_folder_keys,
    same_medium,
)
from personalscraper.indexer.release_linker import parse_episode_span
from personalscraper.indexer.repos import disk_repo, item_repo, tv_repo, unidentified_repo
from personalscraper.indexer.scanner._modes._canonical import derive_canonical_provider
from personalscraper.indexer.scanner._modes._item_stage_types import (
    ISSUE_ACTORS_DIR,
    ISSUE_BAD_DIR_NAME,
    ISSUE_EMPTY_SUBDIR,
    ISSUE_JUNK_FILES,
    ISSUE_NTFS_UNSAFE,
    ISSUE_RELEASE_ARTIFACT,
)
from personalscraper.indexer.scanner._walker import _list_dir_entries
from personalscraper.indexer.schema import (
    ArtworkInventory,
    DiskRow,
    ItemAttributeRow,
    MediaItemKind,
    MediaItemRow,
    NfoStatus,
    SeasonRow,
)
from personalscraper.logger import get_logger
from personalscraper.naming_patterns import SEASON_DIR_RE, season_number_from_dir
from personalscraper.nfo_utils import (
    extract_legacy_movie_ids,
    extract_nfo_metadata,
    is_nfo_complete,
    parse_title_year,
    read_episode_nfo_roots,
    read_nfo_root,
    sheets_read_once,
)
from personalscraper.text_utils import JUNK_FILE_NAMES as _JUNK_FILES
from personalscraper.text_utils import names_one_title

if TYPE_CHECKING:
    from personalscraper.conf.models.config import Config
    from personalscraper.conf.models.disks import DiskConfig

log = get_logger("indexer.scanner.item_stage")

# NTFS-illegal characters — mirrors library.scanner._NTFS_ILLEGAL.
_NTFS_ILLEGAL = re.compile(r'[<>:"/\\|?*]')

# Issue types raised by the no-NFO folder-name fallback (scan_and_stage_dir).
# Free-form ``item_issue.type`` strings (the column carries no CHECK), distinct
# from the directory-hygiene constants imported from ``_item_stage_types``.
ISSUE_NFO_MISSING = "nfo_missing"
ISSUE_NFO_INCOMPLETE = "nfo_incomplete"

# Reason a folder is skipped when its old-style NFO names two different ids of one provider:
# no id is guessed (a log reason and a scan count, never an ``item_issue``: no item exists).
REASON_NFO_LEGACY_IDS_CONFLICT = "nfo_legacy_ids_conflict"
REASON_NFO_UNREADABLE = "nfo_unreadable"


# ---------------------------------------------------------------------------
# media_item row construction + write path
# ---------------------------------------------------------------------------


def build_item_row(
    *,
    title: str,
    kind: MediaItemKind,
    year: int | None,
    category_id: str,
    tvdb_id: str | None,
    tmdb_id: str | None,
    imdb_id: str | None = None,
    nfo_default: str | None = None,
    nfo_status: NfoStatus | None,
    artwork_json: str = "{}",
    ratings: list[dict[str, Any]] | None = None,
    scan_epoch: int | None = None,
    overview: str | None = None,
    poster_url: str | None = None,
    date_provider_read: float | None = None,
) -> dict[str, Any]:
    """Build a ``media_item`` column dict from parsed NFO inputs.

    Constructs ``external_ids_json`` from the provider IDs (mirroring
    ``library.scanner._upsert_media_item`` lines 645-652: only numeric
    ``tvdb`` / ``tmdb`` ids are persisted, ``imdb`` is stored verbatim,
    ``"{}"`` when no id is present) and resolves ``canonical_provider`` via
    the kind-deterministic SSOT :func:`derive_canonical_provider`.

    ``date_metadata_refreshed`` is populated with *scan_epoch* only when
    *nfo_status* is ``"valid"`` (the item carries scraped metadata). Items
    with a missing or invalid NFO keep ``None`` so they remain candidates for
    the rescrape predicate (``date_metadata_refreshed IS NULL``).

    Args:
        title: Display title (folder-name title for the no-NFO fallback).
        kind: ``"movie"`` or ``"show"``.
        year: Release year, or ``None`` when unknown.
        category_id: Logical category ID from config.
        tvdb_id: TVDB series id surfaced from the NFO, or ``None``.
        tmdb_id: TMDB id surfaced from the NFO, or ``None``.
        imdb_id: IMDB id surfaced from the NFO, or ``None``.
        nfo_default: The ``<uniqueid default="true">`` family from the NFO,
            forwarded to :func:`derive_canonical_provider` for the WARN trail.
        nfo_status: ``"missing"``, ``"invalid"``, or ``"valid"``; ``None`` when the
            directory could not be read (the stored value is kept).
        artwork_json: Pre-serialised :class:`ArtworkInventory` JSON; defaults
            to the empty inventory ``"{}"``.
        ratings: Optional list of ``{source, score, votes}`` rating dicts;
            ``None`` or empty leaves ``ratings_json`` NULL.
        scan_epoch: Unix epoch seconds of the scanner run, threaded in from
            :func:`scan_and_stage_dir`. When *nfo_status* is ``"valid"``, this
            value is written to ``date_metadata_refreshed``; otherwise ``None``
            is written. Defaults to ``None`` (leaves the column ``NULL``).
        overview: The NFO's ``<plot>``, or ``None``.
        poster_url: The NFO's first poster thumb URL, or ``None``.
        date_provider_read: The NFO file's mtime (epoch seconds), or ``None``
            when no NFO was read.

    Returns:
        A dict keyed by the real post-migration-005 ``media_item`` columns,
        suitable for ``MediaItemRow(**row)``.
    """
    # Migration 005 (provider-ids feature) consolidated the flat
    # ``tmdb_id`` / ``imdb_id`` / ``tvdb_id`` columns into a single
    # ``external_ids_json`` column. Build the JSON from whatever the NFO
    # surfaced (parity with scanner.py:645-652).
    eids: dict[str, dict[str, str | None]] = {}
    if tvdb_id and tvdb_id.isdigit():
        eids["tvdb"] = {"series_id": tvdb_id, "episode_id": None}
    if tmdb_id and tmdb_id.isdigit():
        eids["tmdb"] = {"series_id": tmdb_id, "episode_id": None}
    if imdb_id:
        eids["imdb"] = {"series_id": imdb_id, "episode_id": None}
    external_ids_json = json.dumps(eids) if eids else "{}"

    # Ratings — populated from the NFO parse so post-scrape state lives in the
    # indexer DB instead of being write-only on the scraper side.
    ratings_json: str | None
    if ratings:
        ratings_json = json.dumps({"entries": ratings})
    else:
        ratings_json = None

    # Phase 14.1 (reopen 12.1) parity — block the canonical_provider regression
    # at the insertion source. Recompute deterministically from kind + IDs;
    # the NFO-declared default is honoured only for the disagreement WARN.
    canonical_provider = derive_canonical_provider(kind, tvdb_id, tmdb_id, nfo_default)

    return {
        "id": 0,
        "kind": kind,
        "title": title,
        "title_sort": title,  # stripped sort key handled by scraper (7.2+)
        "original_title": None,
        "year": year,
        "category_id": category_id,
        "external_ids_json": external_ids_json,
        "ratings_json": ratings_json,
        "canonical_provider": canonical_provider,
        "nfo_status": nfo_status,
        "artwork_json": artwork_json,
        "date_created": 0,
        "date_modified": 0,
        # Populate only when the NFO is valid: a valid NFO means the item
        # carries scraped metadata, so we record the epoch and remove it from
        # the rescrape predicate's IS NULL arm.  Missing/invalid NFOs keep NULL
        # so they remain rescrape candidates.
        "date_metadata_refreshed": scan_epoch if nfo_status == "valid" else None,
        "is_locked": 0,
        "preferred_lang": "fr",
        "overview": overview,
        "poster_url": poster_url,
        "date_provider_read": date_provider_read,
    }


def upsert_item_with_attrs(
    conn: sqlite3.Connection,
    row: dict[str, Any],
    attrs: dict[str, str | None],
    issues: list[dict[str, Any]] | None = None,
    *,
    now_s: int | None = None,
    disks: Sequence[DiskConfig] | None = None,
) -> int:
    """Write a media_item row plus its flex attributes and issue set.

    Idempotent on ``(kind, title, year)`` via :func:`item_repo.upsert` (the
    repo strips a trailing `` (YYYY)`` from the title and disambiguates
    same-title remakes by year) — unless an item already carries the
    ``dispatch_path`` in *attrs*: that item owns the folder and is updated
    when it is the same work (same kind, year-compatible). The
    ``date_created`` / ``date_modified`` placeholders carried in *row* are
    stamped with *now_s* just before the write. Each ``attrs`` pair is
    upserted via :func:`item_repo.upsert_attr` (``ON CONFLICT(item_id, key)``),
    then the whole issue set is **replaced**: ``DELETE FROM item_issue WHERE
    item_id=?`` followed by ``INSERT OR IGNORE`` of each issue (parity with
    ``library.scanner._upsert_media_item`` lines 716-721).

    A folder naming the id of a medium whose own folder is another one, still there, writes nothing of the medium:
    it is recorded as its second folder (:mod:`~personalscraper.indexer.own_folder`). One that names no id in common
    with the row its title found is not that medium: it takes a row of its own, or none when it names no id at all.

    Args:
        conn: Open SQLite connection.
        row: Column dict produced by :func:`build_item_row`.
        attrs: ``key -> value`` flex attributes (e.g. the three
            ``item_repo._ATTR_DISPATCH_*`` keys).
        issues: Optional list of ``{"type": str, "detail": str | None}`` dicts
            to write into ``item_issue``. ``None`` replaces with the empty set.
        now_s: Unix epoch seconds stamped on the row + issue rows; defaults to
            ``int(time.time())``.
        disks: The configured disks, for :func:`~personalscraper.indexer.own_folder.own_folder_elsewhere`.

    Returns:
        PK of the inserted-or-updated ``media_item`` row, or of the medium the folder is a second folder of.

    Raises:
        MissingProviderIdError: When the folder names no id and has no row to update.
    """
    stamp = int(time.time()) if now_s is None else now_s

    # Stamp the timestamp placeholders carried by build_item_row.
    write_row = dict(row)
    write_row["date_created"] = stamp
    write_row["date_modified"] = stamp

    # The item already carrying this folder's dispatch_path owns it, whatever
    # its stored title, once no provider id has matched: matching on the title
    # alone split a folder in two.
    dispatch_path = attrs.get(item_repo._ATTR_DISPATCH_PATH)
    owner_id = item_repo.find_id_by_dispatch_path(conn, dispatch_path) if dispatch_path else None
    incoming = MediaItemRow(**write_row)
    match = item_repo.match_existing(conn, incoming, existing_id=owner_id, dispatch_path=dispatch_path)
    if match.row is not None and dispatch_path and own_folder_elsewhere(conn, match.row.id, Path(dispatch_path), disks):
        if same_medium(match.row, incoming):
            item_repo.record_second_folder(conn, match.row.id, dispatch_path)
            item_repo.withdraw_folder(conn, dispatch_path, match.row.id, incoming.external_ids_json)
            log.info("indexer.item.second_folder", item_id=match.row.id, folder=dispatch_path)
            return match.row.id
        match = item_repo.ItemMatch(None, "none")
    item_id = item_repo.upsert(conn, incoming, existing_id=owner_id, dispatch_path=dispatch_path, match=match)

    # Persist flex attributes (dispatch path/disk/normalized-title, ...) so
    # consumers that INNER JOIN on them (trailers cross-disk index, dispatch
    # media-index, release_linker) can locate the on-disk media directory.
    for key, value in attrs.items():
        item_repo.upsert_attr(conn, ItemAttributeRow(item_id=item_id, key=key, value=value))
    if dispatch_path:
        item_repo.withdraw_folder(conn, dispatch_path, item_id, incoming.external_ids_json)

    # Replace the row's whole issue set on every scan: a previously-flagged
    # issue that has since been cleaned up (e.g. .actors/ removed) must drop
    # off the report on the next scan.
    conn.execute("DELETE FROM item_issue WHERE item_id = ?", (item_id,))
    if issues:
        conn.executemany(
            "INSERT OR IGNORE INTO item_issue (item_id, type, detail, detected_at) VALUES (?, ?, ?, ?)",
            [(item_id, issue["type"], issue.get("detail"), stamp) for issue in issues],
        )

    return item_id


# ---------------------------------------------------------------------------
# Directory-hygiene issue detection (port of scanner.py:_detect_issues)
# ---------------------------------------------------------------------------


def _detect_issues(
    media_dir: Path,
    title: str,
    year: int | None,
    is_tvshow: bool,
    category_id: str = "",
) -> tuple[list[str], bool]:
    """Detect common directory-hygiene issues in a media directory.

    Verbatim port of ``library.scanner._detect_issues`` (lines 342-446).

    Args:
        media_dir: Path to the media directory.
        title: Parsed title (unused beyond signature parity with the source).
        year: Parsed year (``None`` if missing).
        is_tvshow: Whether this is a TV show directory.
        category_id: Category ID (used to skip the year check for audiobooks).

    Returns:
        Tuple of (deduplicated issue list, actors_dir_present bool).
    """
    issues: list[str] = []
    actors_dir = False

    # Entries, not paths: the listing says what each name is, and a path would ask the disk again.
    for item in _list_dir_entries(str(media_dir)):
        name = item.name

        # .actors directory
        if name == ".actors" and is_dir_entry(item):
            actors_dir = True
            issues.append(ISSUE_ACTORS_DIR)
            continue

        # Junk files (including macOS resource forks "._*")
        if name in _JUNK_FILES or is_apple_double(name):
            issues.append(ISSUE_JUNK_FILES)
            continue

        # Empty subdirectories
        if is_dir_entry(item) and not _list_dir_entries(item.path):
            if is_tvshow and not SEASON_DIR_RE.match(name):
                # Non-season empty dir in a tvshow (likely release artifact)
                issues.append(ISSUE_RELEASE_ARTIFACT)
            else:
                # Empty dir in a movie, or empty season dir in a tvshow
                issues.append(ISSUE_EMPTY_SUBDIR)

        # NTFS-unsafe names
        if _NTFS_ILLEGAL.search(name):
            issues.append(ISSUE_NTFS_UNSAFE)

    # Bad directory naming (no year) — skip for audiobooks (author naming is normal)
    if year is None and category_id != AUDIOBOOKS:
        issues.append(ISSUE_BAD_DIR_NAME)

    # Deduplicate (e.g. multiple junk files -> one issue)
    return list(dict.fromkeys(issues)), actors_dir


# ---------------------------------------------------------------------------
# Artwork inventory (port of scanner.py:_check_artwork_* + _artwork_inventory)
# ---------------------------------------------------------------------------


from personalscraper.core.artwork_naming import artwork_inventory as _artwork_inventory  # noqa: E402
from personalscraper.core.artwork_naming import season_of_poster as _season_of_poster  # noqa: E402


def _artwork_inventory_movie(movie_dir: Path, title: str) -> ArtworkInventory:
    """Build the artwork inventory for a movie directory.

    Detection is delegated to the canonical owner
    (:func:`personalscraper.core.artwork_naming.artwork_inventory`) and converted
    via :meth:`ArtworkInventory.from_presence`, so this full/item-stage scan mode
    and the enrich scan mode write an identical ``artwork_json`` (INDEXER-03). The
    full 8-kind inventory is built (previously ``characterart`` was omitted for
    movies — an artefact of the old split; §9/INDEXER-03 makes both modes write
    the same 8 kinds).

    Args:
        movie_dir: Path to the movie directory.
        title: Movie title (kept for call-site compatibility — detection is
            filename-convention-based, never exact-name).

    Returns:
        Populated :class:`ArtworkInventory` for the movie.
    """
    return ArtworkInventory.from_presence(_artwork_inventory(movie_dir))


def _artwork_inventory_tvshow(show_dir: Path) -> ArtworkInventory:
    """Build the artwork inventory for a TV show directory.

    Delegates to the canonical owner and converts via
    :meth:`ArtworkInventory.from_presence` — the same path as
    :func:`_artwork_inventory_movie`, so both media types and both scan modes
    write an identical ``artwork_json`` (INDEXER-03; previously ``discart`` was
    omitted for shows — an artefact of the old split now removed).

    Args:
        show_dir: Path to the TV show directory.

    Returns:
        Populated :class:`ArtworkInventory` for the show.
    """
    return ArtworkInventory.from_presence(_artwork_inventory(show_dir))


# ---------------------------------------------------------------------------
# Season / episode walk (port of scanner.py:_scan_seasons /
# _upsert_seasons_and_episodes / _read_episode_titles)
# ---------------------------------------------------------------------------


def _scan_seasons(show_dir: Path) -> list[tuple[Path, SeasonRow]]:
    """Scan a TV show's season directories into ``(dir, SeasonRow)`` pairs.

    Ports ``library.scanner._scan_seasons`` (lines 399-444), but emits the
    actual on-disk season directory alongside each :class:`SeasonRow`
    (``item_id=0`` placeholder, filled at upsert). The number is resolved via
    the SSOT :func:`~personalscraper.naming_patterns.season_number_from_dir`
    (FR ``Saison NN`` / EN ``Season NN`` → int, ``Specials`` / ``Special`` → 0),
    so a ``Specials/`` dir is no longer silently dropped by an ``int()`` parse
    of a non-numeric token. The real directory is carried out (rather than
    reconstructed from the number by :func:`_upsert_seasons_and_episodes`)
    because a ``Specials/`` dir is *not* ``Saison 00`` — its episode NFOs live
    in the directory the scan actually matched.

    Args:
        show_dir: Path to the TV show directory.

    Returns:
        List of ``(season_dir, SeasonRow)`` tuples, sorted by directory name.
    """
    seasons: list[tuple[Path, SeasonRow]] = []
    # A season's poster lives beside the show's, and not in the season's folder.
    entries = sorted(_list_dir_entries(str(show_dir)), key=lambda one: one.name)
    posters = {_season_of_poster(one.name) for one in entries}
    for subdir in entries:
        if not is_dir_entry(subdir) or not SEASON_DIR_RE.match(subdir.name):
            continue
        # SSOT: numbered seasons → their int, Specials/Special → 0. None means
        # the regex matched but the name is not a known season form (defensive
        # — SEASON_DIR_RE and season_number_from_dir share the same pattern).
        season_num = season_number_from_dir(subdir.name)
        if season_num is None:
            continue

        nfo_count = sum(
            1 for f in _list_dir_entries(subdir.path) if Path(f.name).suffix.lower() == ".nfo" and is_file_entry(f)
        )

        seasons.append(
            (
                Path(subdir.path),
                SeasonRow(
                    id=0,
                    item_id=0,
                    number=season_num,
                    episode_count=0,  # the index's triggers count the rows
                    has_poster=int(season_num in posters),
                    episodes_with_nfo=nfo_count,
                ),
            )
        )

    return seasons


def _read_episode_titles(season_dir: Path) -> dict[int, str | None]:
    r"""Read ``<title>`` from each episode .nfo in a season directory.

    Pairs episode video files with their sibling NFO by stem and parses the
    ``<title>`` tag; files without a sibling NFO, an unparseable NFO, or an
    empty title map to ``None``. A multi-episode span file (« S09E23-24 »)
    contributes every covered number — the title attaches to the FIRST, the
    tail numbers map to ``None`` unless the NFO is a multi-episode file with
    several ``<episodedetails>`` roots, whose Nth root titles the Nth number.

    The mapping contains ONLY episode numbers actually evidenced by files on
    disk. The old ``range(1, episode_count+1)`` backfill fabricated phantom
    ``episode`` rows for numbers no file ever covered (episode_count used to
    be the raw video-file count, inflated by duplicates), silently corrupting
    ``season.episode_count`` via ``fix-season-counts``.

    Args:
        season_dir: Path to the actual season directory (e.g. ``Saison NN/`` or
            ``Specials/``) as matched on disk by :func:`_scan_seasons`.

    Returns:
        Mapping ``episode_number → title | None`` for evidenced numbers only.
    """
    out: dict[int, str | None] = {}
    try:
        files = _list_dir_entries(str(season_dir))
    except OSError:
        return out
    nfo_by_stem = {Path(f.name).stem: season_dir / f.name for f in files if Path(f.name).suffix.lower() == ".nfo"}
    for entry in files:
        video = season_dir / entry.name
        if video.suffix.lstrip(".").lower() not in _VIDEO_EXTENSIONS or not is_file_entry(entry):
            continue
        span = parse_episode_span(video.name)
        if span is None:
            continue
        ep_num, ep_end = span
        # Span tail: covered numbers exist as rows, without a title of their own.
        for tail in range(ep_num + 1, ep_end + 1):
            out.setdefault(tail, None)
        nfo = nfo_by_stem.get(video.stem)
        if nfo is None:
            out.setdefault(ep_num, None)
            continue
        try:
            roots = read_episode_nfo_roots(nfo)
        except (ET.ParseError, OSError) as exc:
            log.debug("indexer_item_stage_episode_nfo_parse_error", nfo=str(nfo), exc_info=True, error=str(exc))
            out.setdefault(ep_num, None)
            continue
        # A multi-episode NFO holds one root per covered episode, in order.
        out.setdefault(ep_num, None)
        for offset, root in enumerate(roots[: ep_end - ep_num + 1]):
            out[ep_num + offset] = (root.findtext("title") or "").strip() or None
    return out


def _upsert_seasons_and_episodes(
    conn: sqlite3.Connection,
    item_id: int,
    seasons: list[tuple[Path, SeasonRow]],
) -> None:
    """Insert/refresh ``season`` and ``episode`` rows for a TV show.

    Ports ``library.scanner._upsert_seasons_and_episodes`` (lines 726-771):
    :func:`tv_repo.upsert_season` refreshes the denormalized counts on every
    scan, and episode stubs get their ``<title>`` from the sibling NFO via
    :func:`_read_episode_titles`. Episodes are read from the *actual* season
    directory carried by :func:`_scan_seasons` — never reconstructed as
    ``show_dir / f"Saison {n:02d}"`` — so a ``Specials/`` dir (number 0) reads
    its episodes from ``Specials/`` rather than a non-existent ``Saison 00/``.

    Args:
        conn: Open SQLite connection.
        item_id: PK of the owning ``media_item`` (kind must be ``"show"``).
        seasons: ``(season_dir, SeasonRow)`` pairs from :func:`_scan_seasons`
            (``item_id`` placeholder is overridden here).
    """
    for season_dir, season in seasons:
        season_row = SeasonRow(
            id=0,
            item_id=item_id,
            number=season.number,
            episode_count=season.episode_count,
            has_poster=season.has_poster,
            episodes_with_nfo=season.episodes_with_nfo,
        )
        season_id = tv_repo.upsert_season(conn, season_row)

        episode_titles = _read_episode_titles(season_dir)
        if episode_titles:
            conn.executemany(
                """
                INSERT INTO episode (season_id, number, title) VALUES (?, ?, ?)
                ON CONFLICT(season_id, number) DO UPDATE SET title = excluded.title
                """,
                [(season_id, ep_num, title) for ep_num, title in sorted(episode_titles.items())],
            )
        # Self-heal: purge phantom episode rows — numbers no on-disk file
        # evidences AND no release covers (the middle of a span included). Legacy
        # scans inserted range(1, file_count+1) rows, so duplicate-inflated
        # seasons accumulated dozens of fabricated numbers (7435 rows library-
        # wide on 2026-07-15); the upsert alone never removes them.
        seen_numbers = sorted(episode_titles)
        placeholders = ",".join("?" for _ in seen_numbers)
        not_in_clause = f" AND number NOT IN ({placeholders})" if seen_numbers else ""
        purged = conn.execute(
            f"""
            DELETE FROM episode
            WHERE season_id = ?{not_in_clause}
              AND NOT EXISTS (
                  SELECT 1 FROM media_release mr
                  JOIN episode first ON first.id = mr.episode_id
                  LEFT JOIN episode last ON last.id = mr.episode_end_id
                  WHERE first.season_id = episode.season_id
                    AND episode.number BETWEEN first.number AND COALESCE(last.number, first.number)
              )
            """,  # noqa: S608 — placeholders only, values bound below
            (season_id, *seen_numbers),
        ).rowcount
        if purged > 0:
            log.info(
                "indexer_item_stage_phantom_episodes_purged",
                season_id=season_id,
                season_number=season.number,
                purged=purged,
            )

    # Self-heal: purge STALE season rows — numbers with no on-disk directory
    # in this walk AND no release evidence anywhere in the season (« New
    # Girl » kept DB seasons 1-3/5-6 full of phantoms although only Saison 04
    # exists on disk). Release-backed seasons always survive: a multi-disk
    # show walked from disk A must not lose seasons whose files live on
    # disk B — the release link is the evidence. Episodes cascade via FK.
    walked_numbers = sorted({season.number for _, season in seasons})
    placeholders = ",".join("?" for _ in walked_numbers)
    not_in_clause = f" AND number NOT IN ({placeholders})" if walked_numbers else ""
    stale = conn.execute(
        f"""
        DELETE FROM season
        WHERE item_id = ?{not_in_clause}
          AND NOT EXISTS (
              SELECT 1 FROM episode e
              JOIN media_release mr ON mr.episode_id = e.id OR mr.episode_end_id = e.id
              WHERE e.season_id = season.id
          )
        """,  # noqa: S608 — placeholders only, values bound below
        (item_id, *walked_numbers),
    ).rowcount
    if stale > 0:
        log.info(
            "indexer_item_stage_stale_seasons_purged",
            item_id=item_id,
            purged=stale,
            walked=walked_numbers,
        )


def _complete_seasons(conn: sqlite3.Connection, item_id: int, seasons: list[tuple[Path, SeasonRow]]) -> None:
    """Add what a second folder of a show holds beyond the show's own folder: its seasons, episodes and titles.

    Nothing is removed and nothing already said is replaced: the show's own folder speaks first.

    Args:
        conn: Open SQLite connection.
        item_id: PK of the show.
        seasons: ``(season_dir, SeasonRow)`` pairs of the second folder.
    """
    for season_dir, season in seasons:
        known = conn.execute(
            "SELECT id FROM season WHERE item_id = ? AND number = ?", (item_id, season.number)
        ).fetchone()
        season_id = (
            int(known[0])
            if known is not None
            else tv_repo.upsert_season(
                conn,
                SeasonRow(
                    id=0,
                    item_id=item_id,
                    number=season.number,
                    episode_count=season.episode_count,
                    has_poster=season.has_poster,
                    episodes_with_nfo=season.episodes_with_nfo,
                ),
            )
        )
        conn.executemany(
            "INSERT INTO episode (season_id, number, title) VALUES (?, ?, ?)"
            " ON CONFLICT(season_id, number) DO UPDATE SET title = COALESCE(episode.title, excluded.title)",
            [(season_id, number, title) for number, title in sorted(_read_episode_titles(season_dir).items())],
        )


# ---------------------------------------------------------------------------
# Disk-row guarantee (port of scanner.py:_build_disk_row / _ensure_disk_row)
# ---------------------------------------------------------------------------


def _build_disk_row(disk_cfg: DiskConfig, now_s: int) -> DiskRow:
    """Build a :class:`DiskRow` from a :class:`DiskConfig`.

    Verbatim port of ``library.scanner._build_disk_row`` (line 826). Uses
    ``DiskConfig.id`` as both the uuid and label fallback.

    Args:
        disk_cfg: Config entry for a storage disk.
        now_s: Unix epoch seconds stamped on ``last_seen_at``.

    Returns:
        :class:`DiskRow` with ``id=0`` (assigned by the DB on insert).
    """
    return DiskRow(
        id=0,
        uuid=disk_cfg.id,
        label=disk_cfg.id,
        mount_path=str(disk_cfg.path),
        last_seen_at=now_s,
        merkle_root=None,
        is_mounted=1,
        unreachable_strikes=0,
    )


def _ensure_disk_row(conn: sqlite3.Connection, disk_cfg: DiskConfig, now_s: int) -> DiskRow:
    """Ensure a ``disk`` row exists for the config entry and return it.

    Verbatim port of ``library.scanner._ensure_disk_row`` (line 851, DEV #50):
    SELECT-by-label (config-stable key set by both insertion paths) then INSERT
    if absent, so the bootstrap row (real VolumeUUID) is not duplicated.

    Args:
        conn: Open SQLite connection.
        disk_cfg: Config entry for a storage disk.
        now_s: Unix epoch seconds passed to :func:`_build_disk_row`.

    Returns:
        :class:`DiskRow` with the PK assigned by the DB.
    """
    existing = disk_repo.get_by_label(conn, disk_cfg.id)
    if existing is not None:
        return existing

    row = _build_disk_row(disk_cfg, now_s)
    disk_id = disk_repo.insert(conn, row)
    return DiskRow(
        id=disk_id,
        uuid=row.uuid,
        label=row.label,
        mount_path=row.mount_path,
        last_seen_at=row.last_seen_at,
        merkle_root=row.merkle_root,
        is_mounted=row.is_mounted,
        unreachable_strikes=row.unreachable_strikes,
    )


# ---------------------------------------------------------------------------
# High-level directory scan + stage
# ---------------------------------------------------------------------------


def _nfo_facts(nfo_path: Path) -> dict[str, Any]:
    """Read the overview, the poster URL and the provider-read date of an NFO.

    ``overview`` is the root ``<plot>`` (``None`` when absent or blank);
    ``poster_url`` is the first root ``<thumb aspect="poster">`` that names no
    season (a show NFO may list season posters among its own); and
    ``date_provider_read`` is the file's mtime — the scraper writes the NFO
    when it reads the providers, so its mtime says when that data was read,
    unlike the scan clock.

    Args:
        nfo_path: Path to an NFO already checked complete.

    Returns:
        Dict with keys ``overview``, ``poster_url`` and ``date_provider_read``;
        each ``None`` when unreadable.
    """
    facts: dict[str, Any] = {"overview": None, "poster_url": None, "date_provider_read": None}
    try:
        root = read_nfo_root(nfo_path)  # trusted NFO we wrote
        # Read after the parse: an unreadable NFO carries no provider-read date.
        mtime = nfo_path.stat().st_mtime
    except (ET.ParseError, OSError) as exc:
        log.debug("indexer.item_stage.nfo_facts_unreadable", nfo=str(nfo_path), error=str(exc))
        return facts
    facts["date_provider_read"] = mtime
    facts["overview"] = (root.findtext("plot") or "").strip() or None
    for thumb in root.findall("thumb"):
        url = (thumb.text or "").strip()
        if thumb.get("aspect") == "poster" and thumb.get("season") is None and url:
            facts["poster_url"] = url
            break
    return facts


def _movie_nfo_candidates(media_dir: Path, title: str) -> list[Path]:
    """List the NFO names a movie folder's identity is read from, in order.

    ``<parsed title>.nfo`` (what the scraper writes) then ``<folder name>.nfo`` (the same
    file when the folder name does not parse as « Title (YYYY) »; otherwise the name an
    old-style tool gave it). No other name: an NFO under another name gives no identity, as
    a stray copy of another film's NFO would aim the dispatch at that film's folder.

    Args:
        media_dir: The movie folder.
        title: The folder-name title (:func:`~personalscraper.nfo_utils.parse_title_year`).

    Returns:
        One or two paths, without duplicate.
    """
    names = [f"{title}.nfo", f"{media_dir.name}.nfo"]
    return [media_dir / name for name in dict.fromkeys(names)]


#: How far the year of a medium's NFO may lie from its folder's: a provider counts a festival, or a first broadcast.
_YEARS_APART = 1


def _nfo_identity(
    media_dir: Path, is_tvshow: bool, folder_title: str, folder_year: int | None
) -> dict[str, str | None]:
    """Read what the NFO adds to the title and the year a media folder bears.

    THE FOLDER SAYS THE TITLE: it was named after the one the person chose, or has always known. Its NFO may say
    another one with the right ids: a translation (« The Wire » for « Sur écoute »), or the title of another show.
    What a folder cannot do is spell it whole: the filesystem refuses a colon, so the folder of
    « The Rookie : Le Flic de Los Angeles » is « The Rookie Le Flic de Los Angeles ». The NFO's spelling is said
    (:data:`item_repo._ATTR_DISPLAY_TITLE`) when both are one title, and its year when the folder names none. The
    row's ``title`` stays the folder's (the dispatch and the scan find the folder by it).

    The other titles the NFO names find the medium in a search, unless its year is another medium's.

    Args:
        media_dir: The media folder.
        is_tvshow: Whether it is a TV show (``tvshow.nfo``), else a movie (the first of
            :func:`_movie_nfo_candidates` that is complete).
        folder_title: The folder-name title (names the movie NFO).
        folder_year: The folder-name year, if any.

    Returns:
        The attributes read by the screens and the search, by key, each ``None`` when the NFO adds nothing.
    """
    added: dict[str, str | None] = dict.fromkeys(
        (item_repo._ATTR_DISPLAY_TITLE, item_repo._ATTR_DISPLAY_YEAR, item_repo._ATTR_OTHER_TITLES)
    )
    if is_tvshow:
        nfo_path = media_dir / "tvshow.nfo"
    else:
        candidates = _movie_nfo_candidates(media_dir, folder_title)
        nfo_path = next((path for path in candidates if is_nfo_complete(path)), candidates[0])
    try:
        root = read_nfo_root(nfo_path)  # trusted NFO we wrote
    except (ET.ParseError, OSError) as exc:
        log.debug("indexer.item_stage.nfo_title_unreadable", nfo=str(nfo_path), error=str(exc))
        return added
    title = (root.findtext("title") or "").strip()
    year = (root.findtext("year") or "").strip()
    dated = int(year) if re.fullmatch(r"[0-9]{4}", year) else None
    held = item_repo._canonical_title(folder_title)  # « Doctor Who (2005) (2005) »: the row says no year in its title
    if title and names_one_title(held, title):
        added[item_repo._ATTR_DISPLAY_TITLE] = title
        added[item_repo._ATTR_DISPLAY_YEAR] = year if folder_year is None and dated is not None else None
    if folder_year is None or dated is None or abs(dated - folder_year) <= _YEARS_APART:
        others = (title, (root.findtext("originaltitle") or "").strip())
        kept = dict.fromkeys(" ".join(one.split()) for one in others if one and not names_one_title(held, one))
        added[item_repo._ATTR_OTHER_TITLES] = "\n".join(kept) or None
    return added


def valid_nfo_identity(media_dir: Path, is_tvshow: bool) -> dict[str, str | None]:
    """Read what a media folder's NFO adds to its title and its year, when that NFO speaks for the medium.

    Args:
        media_dir: The media folder.
        is_tvshow: Whether it is a TV show.

    Returns:
        The attributes to write, a ``None`` clearing what an earlier NFO added (:func:`_nfo_identity`); empty when
        the folder has no valid NFO.
    """
    title, year = parse_title_year(media_dir.name)
    _meta, status = _nfo_metadata_for_dir(media_dir, title, is_tvshow)
    return _nfo_identity(media_dir, is_tvshow, title, year) if status == "valid" else {}


def idless_reason(nfo_status: NfoStatus | None, legacy_ids_conflict: bool = False, nfo_unreadable: bool = False) -> str:
    """Name why a media directory gives no provider id.

    Args:
        nfo_status: The status :func:`_nfo_metadata_for_dir` returned for it.
        legacy_ids_conflict: The ``legacy_ids_conflict`` fact :func:`_nfo_metadata_for_dir` returned
            for it: its old-style NFO names two different ids of one provider.
        nfo_unreadable: The ``nfo_unreadable`` fact :func:`_nfo_metadata_for_dir` returned for it: one
            of its candidate NFOs is there but cannot be read or parsed, so its identity is unknown.

    Returns:
        ``"nfo_missing"``, ``"nfo_incomplete"`` (unreadable, or no usable
        ``<uniqueid>``), ``"nfo_legacy_ids_conflict"``, ``"nfo_unreadable"`` (see above) or
        ``"no_provider_id"`` (its ids name no TVDB, TMDB or IMDB id).
    """
    if nfo_unreadable:
        return REASON_NFO_UNREADABLE
    if legacy_ids_conflict:
        return REASON_NFO_LEGACY_IDS_CONFLICT
    if nfo_status == "missing":
        return ISSUE_NFO_MISSING
    if nfo_status == "invalid":
        return ISSUE_NFO_INCOMPLETE
    return "no_provider_id"


def nfo_metadata_for_dir(media_dir: Path, title: str, is_tvshow: bool) -> tuple[dict[str, Any], NfoStatus | None]:
    """Resolve the NFO of a media dir by the scanner's own rule, for a caller outside the scanner (row 949).

    The public name of :func:`_nfo_metadata_for_dir`: the dispatch asks which provider ids the scanner reads from
    a folder in place, and must read the scanner's rule, never a copy of it.

    Args:
        media_dir: Path to the media directory.
        title: Folder-name title (used to resolve the movie NFO filename).
        is_tvshow: Whether the directory is a TV show.

    Returns:
        ``(metadata, nfo_status)``, as :func:`_nfo_metadata_for_dir`.
    """
    return _nfo_metadata_for_dir(media_dir, title, is_tvshow)


def _nfo_metadata_for_dir(media_dir: Path, title: str, is_tvshow: bool) -> tuple[dict[str, Any], NfoStatus | None]:
    """Resolve the NFO for a media dir and return its metadata + DB status.

    ``nfo_status`` is the one rule the enrich pass writes too
    (:func:`~personalscraper.indexer.scanner._modes.enrich._check_nfo_status`): any real
    ``*.nfo`` of the directory counts, content-valid or not, and a directory that
    cannot be listed gives ``None`` so the stored value is kept. Pass 1 used to read one
    name (``tvshow.nfo`` / ``<title>.nfo``) through ``exists()``: a movie whose NFO is not
    named after its folder flipped missing/valid with the scan mode, and an error read
    as « missing » (IX-9).

    The metadata (the identity the dispatch matches a staging folder on) come only from
    the canonical NFO when it is complete: ``tvshow.nfo``, or for a movie the first complete
    one of :func:`_movie_nfo_candidates` (``<title>.nfo``, ``<folder name>.nfo``). An NFO
    under another name, even complete, gives no identity, as a stray copy of another film's
    NFO would aim the dispatch at that film's folder.

    A movie with no complete standard NFO under those names but an old-style one (root-level
    ``<id>tt…</id>`` / ``<imdbid>`` / ``<tmdbid>``, no ``<uniqueid>``) takes its provider ids
    from those tags (:func:`~personalscraper.nfo_utils.extract_legacy_movie_ids`). The standard
    NFO always wins; two tags (or two such NFOs) naming different ids of one provider give no id,
    and ``legacy_ids_conflict`` says so. The legacy ids are taken only when every candidate that
    exists was read whole: one that cannot be read or parsed gives no id, and ``nfo_unreadable``
    says so (it may name another medium; the other file's ids would be a guess). ``nfo_status``
    stays what the NFO is (« invalid »: no ``<uniqueid>``), so the folder is still flagged
    ``nfo_incomplete`` for the scraper to rewrite.

    Args:
        media_dir: Path to the media directory.
        title: Folder-name title (used to resolve the movie NFO filename).
        is_tvshow: Whether the directory is a TV show.

    A valid NFO also yields the three facts the index keeps (:func:`_nfo_facts`):
    ``overview``, ``poster_url`` and ``date_provider_read``; they are ``None``
    when the NFO is missing or invalid (an old-style NFO included: its mtime is no provider read).

    Returns:
        Tuple of (NFO metadata dict from :func:`extract_nfo_metadata` plus the
        three fact keys, ``legacy_ids_conflict`` and ``nfo_unreadable``, ``media_item.nfo_status`` value or
        ``None`` when the directory could not be read).
    """
    from personalscraper.indexer.scanner._modes.enrich import _check_nfo_status  # noqa: PLC0415

    blank: dict[str, Any] = {
        "tmdb_id": None,
        "imdb_id": None,
        "tvdb_id": None,
        "canonical_provider": None,
        "ratings": [],
        "overview": None,
        "poster_url": None,
        "date_provider_read": None,
        "legacy_ids_conflict": False,
        "nfo_unreadable": False,
    }
    status = _check_nfo_status(str(media_dir))
    candidates = [media_dir / "tvshow.nfo"] if is_tvshow else _movie_nfo_candidates(media_dir, title)
    for nfo_path in candidates:
        if is_nfo_complete(nfo_path):
            return {**blank, **extract_nfo_metadata(nfo_path), **_nfo_facts(nfo_path)}, status
    if is_tvshow:
        return blank, status
    return {**blank, **_legacy_movie_meta(candidates)}, status


def _legacy_movie_meta(candidates: list[Path]) -> dict[str, Any]:
    """Read the provider ids of a movie's old-style NFOs, when no standard NFO is complete.

    Args:
        candidates: The :func:`_movie_nfo_candidates` that exist or not; the missing ones read as nothing.

    Returns:
        ``tmdb_id`` / ``imdb_id`` keys when the NFOs name ids, ``legacy_ids_conflict`` True when
        they disagree (one NFO naming two ids of a provider, or two NFOs naming two), ``nfo_unreadable``
        True when one that exists cannot be read or parsed: no id is then set.
    """
    ids: dict[str, set[str]] = {}
    for nfo_path in candidates:
        try:
            read, conflict = extract_legacy_movie_ids(nfo_path)
        except (ET.ParseError, OSError) as exc:
            log.warning("indexer.item_stage.legacy_nfo_unreadable", nfo=str(nfo_path), error=str(exc))
            return {"nfo_unreadable": True}
        if conflict:
            return {"legacy_ids_conflict": True}
        for provider, value in read.items():
            ids.setdefault(provider, set()).add(value)
    if any(len(values) > 1 for values in ids.values()):
        return {"legacy_ids_conflict": True}
    return {f"{provider}_id": next(iter(values)) for provider, values in ids.items()}


def note_unidentified(
    conn: sqlite3.Connection, media_dir: Path, disk: str, kind: MediaItemKind, reason: str, now_s: int
) -> None:
    """Keep a library folder the index refused for holding no provider id, for a person to say what it is.

    A folder already listed for that reason is no news: only what is new is a warning.

    Args:
        conn: Open SQLite connection.
        media_dir: The folder.
        disk: The configured id of its disk.
        kind: ``"movie"`` or ``"show"``.
        reason: Why it has none (:func:`idless_reason`).
        now_s: When it was seen (epoch seconds).
    """
    title = parse_title_year(media_dir.name)[0]
    row = unidentified_repo.UnidentifiedFolderRow(str(media_dir), disk, kind, title, reason)
    say = log.warning if unidentified_repo.record(conn, row, now_s) else log.debug
    say("indexer.item.skipped_no_provider_id", media_dir=str(media_dir), reason=reason)


@sheets_read_once()
def scan_and_stage_dir(
    conn: sqlite3.Connection,
    media_dir: Path,
    disk_cfg: DiskConfig,
    category_id: str,
    kind: MediaItemKind,
    now_s: int | None = None,
    skipped: dict[str, int] | None = None,
    disks: Sequence[DiskConfig] | None = None,
) -> int | None:
    """Scan a single media directory and stage its full DB end-state.

    High-level port that folds ``scan_movie_dir`` / ``scan_tvshow_dir`` +
    ``_upsert_media_item`` + ``_upsert_seasons_and_episodes`` into one call:

    1. Parse the directory name (``parse_title_year`` folder-name fallback).
    2. Resolve the NFO, detect directory-hygiene issues (:func:`_detect_issues`).
    3. Build + upsert the ``media_item`` row with the three
       ``_ATTR_DISPATCH_*`` flex attributes (path = abs media dir,
       disk = ``disk_cfg.id``, norm_title = NFC-lower-stripped title — parity
       with scanner.py lines 699-708).
    4. A NFO-less directory that an item already owns (or matches by title and
       year) updates it and is flagged (``nfo_missing`` / ``nfo_incomplete``).
       One that would **create** an item holding no provider id is skipped and
       kept in ``unidentified_folder`` (:func:`note_unidentified`), which it leaves
       once a later pass stages it.
    5. For shows, scan + upsert seasons and episode stubs.

    :func:`_ensure_disk_row` is called first so FK-bearing writes have a disk row.

    Args:
        conn: Open SQLite connection.
        media_dir: Absolute path to the movie / TV show directory.
        disk_cfg: Config entry for the owning storage disk.
        category_id: Logical category ID from config.
        kind: ``"movie"`` or ``"show"``.
        now_s: Unix epoch seconds stamped on the rows; defaults to
            ``int(time.time())``.
        skipped: When given, receives ``+1`` under the reason (:func:`idless_reason`) of a directory
            skipped for holding no provider id: the scan's counts say what it could not identify.
        disks: The configured disks: a medium recorded on none of them follows the folder scanned. ``None`` when
            the caller does not know them.

    Returns:
        PK of the inserted-or-updated ``media_item`` row (of the medium it is a second folder of, when it is
        one), or ``None`` when the directory is skipped for holding no provider id.
    """
    stamp = int(time.time()) if now_s is None else now_s
    is_tvshow = kind == "show"

    # Ensure the disk row exists before any FK-bearing write.
    _ensure_disk_row(conn, disk_cfg, stamp)

    title, year = parse_title_year(media_dir.name)
    meta, nfo_status = _nfo_metadata_for_dir(media_dir, title, is_tvshow)

    if is_tvshow:
        artwork = _artwork_inventory_tvshow(media_dir)
    else:
        artwork = _artwork_inventory_movie(media_dir, title)

    hygiene_issues, _actors_dir = _detect_issues(media_dir, title, year, is_tvshow=is_tvshow, category_id=category_id)

    # Folder-name fallback flag: a NFO-less / incomplete dir is still indexed
    # (never silently dropped) but flagged so the report layer surfaces it.
    issues: list[dict[str, Any]] = [{"type": tag, "detail": None} for tag in hygiene_issues]
    if nfo_status == "missing":
        issues.append({"type": ISSUE_NFO_MISSING, "detail": None})
    elif nfo_status == "invalid":
        issues.append({"type": ISSUE_NFO_INCOMPLETE, "detail": None})

    row = build_item_row(
        title=title,
        kind=kind,
        year=year,
        category_id=category_id,
        tvdb_id=meta["tvdb_id"],
        tmdb_id=meta["tmdb_id"],
        imdb_id=meta["imdb_id"],
        nfo_default=meta["canonical_provider"],
        nfo_status=nfo_status,
        artwork_json=artwork.model_dump_json(),
        ratings=meta["ratings"],
        scan_epoch=stamp,
        overview=meta["overview"],
        poster_url=meta["poster_url"],
        date_provider_read=meta["date_provider_read"],
    )

    # Dispatch flex attributes. Normalization mirrors
    # ``dispatch.media_index._normalize_key``: NFC, U+F025 folded, lowercase, stripped.
    norm_title = name_key(title).lower().strip()
    attrs: dict[str, str | None] = {
        item_repo._ATTR_DISPATCH_PATH: str(media_dir),
        item_repo._ATTR_DISPATCH_DISK: disk_cfg.id,
        item_repo._ATTR_DISPATCH_NORM_TITLE: norm_title,
    }
    # Only a valid NFO speaks for the medium; the rest keep what the index already says (an NFO-less
    # re-scan leaves the title and the year it had: their attributes are not written).
    if nfo_status == "valid":
        attrs.update(_nfo_identity(media_dir, is_tvshow, title, year))

    try:
        item_id = upsert_item_with_attrs(conn, row, attrs, issues=issues, now_s=stamp, disks=disks)
    except item_repo.MissingProviderIdError:
        reason = idless_reason(nfo_status, meta["legacy_ids_conflict"], meta["nfo_unreadable"])
        note_unidentified(conn, media_dir, disk_cfg.id, kind, reason, stamp)
        if skipped is not None:
            skipped[reason] = skipped.get(reason, 0) + 1
        return None
    unidentified_repo.forget(conn, str(media_dir))

    if is_tvshow:
        seasons = _scan_seasons(media_dir)
        if seasons:
            if item_repo.find_id_by_second_folder(conn, str(media_dir)) == item_id:
                _complete_seasons(conn, item_id, seasons)
            else:
                _upsert_seasons_and_episodes(conn, item_id, seasons)

    return item_id


# ---------------------------------------------------------------------------
# Library-wide pass-1 driver (library-index --mode full)
# ---------------------------------------------------------------------------


def _purge_non_video_items(conn: sqlite3.Connection) -> int:
    """Delete legacy ``media_item`` rows of non-video categories (e.g. audiobooks).

    An older build staged audiobook author folders as ``kind=movie`` rows.  The
    full-scan walk no longer produces them (see the ``NON_VIDEO_CATEGORY_IDS``
    skip in :func:`stage_library_items`), but that walk is upsert-only, so without
    a convergence pass the stale rows would linger in the movie list forever.
    ``ON DELETE CASCADE`` removes their child rows (seasons/releases/files/attrs).
    Mirrors ``enrich._purge_non_video_stream_rows``.

    Args:
        conn: Open SQLite connection.

    Returns:
        Number of ``media_item`` rows removed.
    """
    if not NON_VIDEO_CATEGORY_IDS:
        return 0
    placeholders = ",".join("?" for _ in NON_VIDEO_CATEGORY_IDS)
    cursor = conn.execute(
        f"DELETE FROM media_item WHERE category_id IN ({placeholders})",  # noqa: S608 — fixed-set IN list
        tuple(NON_VIDEO_CATEGORY_IDS),
    )
    return int(cursor.rowcount)


def _category_dirs_on_disk(config: Config, disk_cfg: DiskConfig) -> list[tuple[str, Path]]:
    """List the video category folders present on a disk, whatever its ``categories``.

    A disk's ``categories`` gate where NEW media go (dispatch eligibility), not
    what is indexed: a disk frozen to ``["audiobooks"]`` still holds series whose
    new episodes land there, and walking only its configured categories left
    those items un-refreshed by every full scan. Every known category is
    therefore probed; the disk's own categories come first so that, should two
    categories share one folder name, the disk's declared one wins. Non-video
    categories are skipped (audiobooks are never indexed).

    Args:
        config: Fully-loaded application config.
        disk_cfg: Config entry for the storage disk being walked.

    Returns:
        ``(category_id, category_dir)`` pairs for each video category whose
        folder exists on the disk, each folder listed once.
    """
    others = sorted(config.all_category_ids - set(disk_cfg.categories))
    seen_folders: set[str] = set()
    found: list[tuple[str, Path]] = []
    for category_id in [*disk_cfg.categories, *others]:
        if category_id in NON_VIDEO_CATEGORY_IDS:
            continue  # audiobooks etc. are not movies/shows — never indexed
        folder_name = config.category(category_id).folder_name
        # The storage filesystems are case-insensitive: one folder, one walk.
        if folder_name.lower() in seen_folders:
            continue
        category_dir = disk_cfg.path / folder_name
        if not category_dir.is_dir():
            continue
        seen_folders.add(folder_name.lower())
        found.append((category_id, category_dir))
    return found


def media_dirs_in(category_dir: Path) -> list[Path]:
    """List the media folders of a category folder.

    Args:
        category_dir: The category folder.

    Returns:
        Them, by name: neither a hidden folder nor what the application itself leaves there
        (:func:`~personalscraper.core.dispatch_marks.is_dispatch_mark`), which is no medium.
    """
    return [
        one
        for one in sorted(category_dir.iterdir())
        if one.is_dir() and not one.name.startswith(".") and not is_dispatch_mark(one.name)
    ]


def stage_library_items(
    conn: sqlite3.Connection,
    config: Config,
    now_s: int | None = None,
    skipped: dict[str, int] | None = None,
) -> int:
    """Stage rich ``media_item`` rows for every media directory across all configured disks.

    Pass-1 of ``library-index --mode full``. Walks disks × categories × media
    dirs and delegates each directory to :func:`scan_and_stage_dir`. Every video category folder present on a disk is
    walked, not only the disk's configured ``categories``
    (:func:`_category_dirs_on_disk`). Every mounted disk gets a guaranteed ``disk`` row
    (:func:`_ensure_disk_row`) before its directories are iterated. Hidden folders and the application's own
    are skipped (:func:`media_dirs_in`). A folder kept as unidentified that the walk did not meet leaves the list,
    unless its disk is away.

    Args:
        conn: Open SQLite connection.
        config: Fully-loaded application config. All configured disks are
            iterated (the ``--disk`` filter is not applied to pass-1).
        now_s: Unix epoch seconds stamped on the rows; defaults to
            ``int(time.time())``.
        skipped: When given, receives the count per reason of the directories skipped for holding
            no provider id (see :func:`scan_and_stage_dir`).

    Returns:
        Count of media directories successfully staged.
    """
    now_s = now_s if now_s is not None else int(time.time())
    # Converge legacy data: non-video rows (audiobooks) staged by an older build
    # are no longer produced (skipped below) — purge them so they don't linger.
    purged = _purge_non_video_items(conn)
    if purged:
        log.info("item_stage_non_video_purged", removed=purged)
    forget_gone_second_folders(conn)
    # EVERY MEDIUM'S OWN FOLDER IS READ BEFORE ITS SECOND ONES, whatever their names and disks.
    own = own_folder_keys(conn)
    found: list[tuple[DiskConfig, str, MediaItemKind, Path]] = []
    away: set[str] = set()
    for disk_cfg in config.disks:
        if not is_mounted(disk_cfg.path):
            log.warning("item_stage_disk_not_mounted", disk=disk_cfg.id, path=str(disk_cfg.path))
            away.add(disk_cfg.id)
            continue
        _ensure_disk_row(conn, disk_cfg, now_s)
        for category_id, category_dir in _category_dirs_on_disk(config, disk_cfg):
            kind: MediaItemKind = "show" if category_id in TV_CATEGORY_IDS else "movie"
            found.extend((disk_cfg, category_id, kind, media_dir) for media_dir in media_dirs_in(category_dir))
    unidentified_repo.keep_seen(conn, [str(one[3]) for one in found], away)
    found.sort(key=lambda one: item_repo.dispatch_path_key(str(one[3])) not in own)
    staged = 0
    for disk_cfg, category_id, kind, media_dir in found:
        try:
            item_id = scan_and_stage_dir(conn, media_dir, disk_cfg, category_id, kind, now_s, skipped, config.disks)
            staged += item_id is not None
        except OSError as exc:
            log.warning("item_stage_item_error", media_dir=str(media_dir), error=str(exc), exc_info=True)
    return staged
