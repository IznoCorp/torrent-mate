"""Link freshly-walked ``media_file`` rows to ``media_release`` rows.

Stage A (full scan) inserts ``media_file`` rows with ``release_id IS NULL``
because no release row exists yet (DESIGN §11.3, §6.2). Stage B (enrich)
needs a release on each file before the NFO / artwork inventory steps can
attach to a ``media_item``.

This module performs the linkage by walking the file's directory chain and
matching it against ``item_attribute.dispatch_path``: dispatch indexing
already maps every top-level media folder to a ``media_item`` via that
attribute, so the release linker just needs to follow the chain back up,
detect intermediate ``Saison NN`` segments for TV hierarchy, parse the
episode number from the filename, and create / fetch the appropriate
``season``, ``episode``, and ``media_release`` rows.

Default releases (NULL ``quality`` / ``edition`` / ``primary_lang``) are used
for the V1 implementation; quality-specific releases can be introduced
later by parsing release tags from filenames.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Collection
from pathlib import Path

from personalscraper.indexer.repos.item_repo import (
    _ATTR_DISPATCH_PATH,
    _canonical_title,
    dispatch_path_key,
    find_id_by_dispatch_path,
    find_id_by_second_folder,
    second_folders,
)
from personalscraper.indexer.season_counts import wrong_season_counts
from personalscraper.logger import get_logger

log = get_logger("indexer.release_linker")


from personalscraper.naming_patterns import MAX_BARE_SPAN  # noqa: E402
from personalscraper.naming_patterns import season_number_from_dir as parse_season_dir  # noqa: E402

# Match ``S01E02`` / ``s1e2`` / ``1x02`` style markers anywhere in the filename.
# The SxxEyy form optionally carries a span suffix (``S09E23-24`` / ``S01E01-E22``,
# hyphen or en-dash) that must follow the start number IMMEDIATELY — a spaced
# `` - `` separates the episode marker from the title, never a span
# (``S09E23 - 24 heures chrono`` is episode 23, not 23–24).
# The SxxEyy season is one or two digits, or four for a show numbered by year
# (``Saison 1934/S1934E06``, Looney Tunes); the ``1x02`` form stays at two, and each of
# its numbers is read whole (no digit before, none after): the tail of a resolution
# (``1920x1080`` held a ``20x108``) is no marker, and a whole one never fits.
# Every number is read whole, four digits at most: ``S01E1015`` is no episode 101. A bare end that a ``p`` or an
# ``i`` follows is a resolution. The episodes chained after the first (``S01E01E02``) come before the span.
_EPISODE_RE = re.compile(
    r"[sS](?P<season>\d{1,2}|\d{4})[eE](?P<start>\d{1,4})(?!\d)(?P<chained>(?:[eE]\d{1,4}(?!\d))*)"
    r"(?:[-–](?:[eE](?P<marked>\d{1,4})(?!\d)|(?P<bare>\d{1,4})(?![\dpiPI])))?"
    r"|(?<!\d)(?P<x_season>\d{1,2})x(?P<x_start>\d{1,3})(?!\d)"
)


def parse_episode_span(filename: str) -> tuple[int, int] | None:
    """Extract the full ``(start, end)`` episode coverage from a filename.

    Recognises ``SxxEyy`` (with the episodes chained after it, ``S01E01E02``, and an optional
    ``-zz`` / ``-Ezz`` span suffix) and ``xxXyy`` markers. A single-episode file returns ``(n, n)``.
    A reversed span, or an absurdly long one no ``E`` marks, is title noise: the episodes written before
    it are always real. Chained episodes that do not follow one another (``S01E01E03``) degrade to
    ``(start, start)``: a span would say held an episode the file does not hold.

    Args:
        filename: Bare filename (no directory component).

    Returns:
        ``(start, end)`` episode numbers, or ``None`` when no marker is found.
    """
    match = _EPISODE_RE.search(filename)
    if match is None:
        return None
    start_str = match["start"] or match["x_start"]
    if start_str is None:
        return None
    start = int(start_str)
    numbers = sorted({start, *(int(one) for one in re.findall(r"\d+", match["chained"] or ""))})
    first, last = numbers[0], numbers[-1]
    if last - first != len(numbers) - 1:
        return (start, start)
    end_str = match["marked"] or match["bare"]
    end = last if end_str is None else int(end_str)
    # An ``-Ezz`` end names the last episode of a season held in one file, however long; one of four digits far past
    # its start is a year (``S01E01-E2023``).
    if end <= last or (end - last > MAX_BARE_SPAN and (match["marked"] is None or end > 999)):
        return (first, last)
    return (first, end)


def parse_episode_number(filename: str) -> int | None:
    """Extract the FIRST episode number from a filename.

    Thin wrapper over :func:`parse_episode_span` kept for callers that only
    need the primary number (e.g. NFO title attachment).

    Args:
        filename: Bare filename (no directory component).

    Returns:
        Episode number as int, or ``None`` when no marker is found.
    """
    span = parse_episode_span(filename)
    return span[0] if span is not None else None


_TITLE_YEAR_RE = re.compile(r"^(?P<title>.+?)\s*\((?P<year>\d{4})\)\s*$")


def _parse_title_year(folder_name: str) -> tuple[str, int | None]:
    """Split a ``Title (Year)`` folder name into its components.

    Falls back to ``(folder_name, None)`` when no year suffix is present.

    Args:
        folder_name: Bare directory name (no parent path).

    Returns:
        ``(title, year)`` — year is ``None`` when the folder name does not
        end with a 4-digit year in parentheses.
    """
    match = _TITLE_YEAR_RE.match(folder_name)
    if match is None:
        return folder_name, None
    return match.group("title").strip(), int(match.group("year"))


def find_item_for_path(conn: sqlite3.Connection, abs_dir: str) -> tuple[int, str, int | None] | None:
    """Locate the owning ``media_item`` for a file given its parent directory.

    Walks parents of ``abs_dir`` upward, peeling off any ``Saison NN``
    segment along the way. Three matching strategies are attempted at
    each parent level, in order:

    1. ``item_attribute.dispatch_path`` exact match — fastest and
       primary; works for items registered via dispatch.
    2. ``media_item.title`` exact match against the folder name —
       catches items where dispatch indexed the folder as the title.
       Post-migration 007 the lookup uses ``_canonical_title()`` so
       on-disk ``"Inception (2010)"`` matches stored ``"Inception"``
       (year suffix stripped), unless the row holds another year.
    3. ``media_item.(title, year)`` match after parsing ``Title (Year)``
       from the folder name — catches items registered via the
       library scanner (``parse_title_year`` strips the year suffix).

    A folder recorded as a second folder of an item
    (:func:`~personalscraper.indexer.repos.item_repo.record_second_folder`)
    is that item's as surely as its ``dispatch_path``: it is read right after
    the first strategy, before any title.

    Args:
        conn: Open SQLite connection.
        abs_dir: Absolute path of the directory containing the file.

    Returns:
        ``(item_id, kind, season_num)`` triple — ``season_num`` is the
        season number captured from a ``Saison NN`` parent (``None`` for
        files not inside a season directory). Returns ``None`` when no
        matching item is found within 6 parent levels.
    """
    season_num: int | None = None
    current = Path(abs_dir)
    for _ in range(6):  # safety bound — deeper than any real layout
        season_capture = parse_season_dir(current.name)
        if season_capture is not None and season_num is None:
            season_num = season_capture
            parent = current.parent
            if parent == current:
                break
            current = parent
            continue

        # Strategy 1: dispatch_path exact match (fast, indexed).
        # ``COLLATE NOCASE`` because macFUSE-NTFS may surface a folder
        # with different casing than what was stored at dispatch time
        # (the FS preserves the original case but lookups by SQL `=`
        # are case-sensitive in SQLite by default).
        row = conn.execute(
            "SELECT mi.id, mi.kind FROM media_item mi "
            "JOIN item_attribute ia ON ia.item_id = mi.id "
            "WHERE ia.key = ? AND ia.value = ? COLLATE NOCASE",
            (_ATTR_DISPATCH_PATH, str(current)),
        ).fetchone()
        if row is None and not str(current).isascii():
            # The walk may spell an accented folder otherwise than the row that records it (NFD against NFC).
            owner = find_id_by_dispatch_path(conn, str(current))
            row = conn.execute("SELECT id, kind FROM media_item WHERE id = ?", (owner,)).fetchone()
        if row is not None:
            return int(row[0]), str(row[1]), season_num

        second = find_id_by_second_folder(conn, str(current))
        if second is not None:
            kind_row = conn.execute("SELECT kind FROM media_item WHERE id = ?", (second,)).fetchone()
            return second, str(kind_row[0]), season_num

        # Strategy 2: title equals the folder name (dispatch-style title).
        # Case-insensitive: a re-scrape may have rewritten the canonical
        # title with different casing (``Les Griffes de la Nuit`` vs
        # ``Les Griffes de la nuit``) without us renaming the on-disk
        # folder. Without NOCASE the linker leaves every file orphan.
        #
        # After migration 007 stored titles are canonicalised (no year
        # suffix), so "Inception (2010)" on disk won't match stored
        # "Inception".  Canonicalise before lookup.
        #
        # A folder naming its year never takes a homonym of another year: a
        # folder the index refused (no provider id) has no row of its own, and
        # its files would be given to the other work. A row without a year may
        # still match, after the row of that very year.
        canonical = _canonical_title(current.name)
        parsed_title, parsed_year = _parse_title_year(current.name)
        row = conn.execute(
            "SELECT id, kind FROM media_item WHERE title = ? COLLATE NOCASE "
            "AND (? IS NULL OR year IS NULL OR year = ?) ORDER BY year IS ? DESC, id LIMIT 1",
            (canonical, parsed_year, parsed_year, parsed_year),
        ).fetchone()
        if row is not None:
            return int(row[0]), str(row[1]), season_num

        # Strategy 3: parsed (title, year) match.
        if parsed_year is not None:
            row = conn.execute(
                "SELECT id, kind FROM media_item WHERE title = ? COLLATE NOCASE AND year = ? LIMIT 1",
                (parsed_title, parsed_year),
            ).fetchone()
            if row is not None:
                return int(row[0]), str(row[1]), season_num

        parent = current.parent
        if parent == current:
            break
        current = parent
    return None


def get_or_create_season(conn: sqlite3.Connection, item_id: int, season_num: int) -> int:
    """Find or insert a ``season`` row for ``(item_id, season_num)``.

    Args:
        conn: Open SQLite connection.
        item_id: PK of the owning show ``media_item``.
        season_num: Season number (>= 0).

    Returns:
        PK of the matching or newly inserted ``season`` row.
    """
    row = conn.execute(
        "SELECT id FROM season WHERE item_id = ? AND number = ?",
        (item_id, season_num),
    ).fetchone()
    if row is not None:
        return int(row[0])
    cursor = conn.execute(
        "INSERT INTO season (item_id, number, episode_count, has_poster, episodes_with_nfo) VALUES (?, ?, 0, 0, 0)",
        (item_id, season_num),
    )
    return int(cursor.lastrowid)  # type: ignore[arg-type]


def get_or_create_episode(conn: sqlite3.Connection, season_id: int, episode_num: int) -> int:
    """Find or insert an ``episode`` row for ``(season_id, episode_num)``.

    Args:
        conn: Open SQLite connection.
        season_id: PK of the owning ``season`` row.
        episode_num: Episode number (>= 0).

    Returns:
        PK of the matching or newly inserted ``episode`` row.
    """
    row = conn.execute(
        "SELECT id FROM episode WHERE season_id = ? AND number = ?",
        (season_id, episode_num),
    ).fetchone()
    if row is not None:
        return int(row[0])
    cursor = conn.execute(
        "INSERT INTO episode (season_id, number, title) VALUES (?, ?, NULL)",
        (season_id, episode_num),
    )
    return int(cursor.lastrowid)  # type: ignore[arg-type]


def get_or_create_default_release(
    conn: sqlite3.Connection,
    item_id: int | None = None,
    episode_id: int | None = None,
    episode_end_id: int | None = None,
) -> int:
    """Find or insert the default ``media_release`` for an item or episode.

    The default release uses NULL ``quality`` / ``edition`` / ``primary_lang``
    — matches the partial UNIQUE index on ``media_release`` for that triple.
    Exactly one of ``item_id`` or ``episode_id`` must be set.

    Args:
        conn: Open SQLite connection.
        item_id: PK of the ``media_item`` for movie / show-level releases.
        episode_id: PK of the ``episode`` for episode-level releases (the FIRST
            episode when the file covers a span).
        episode_end_id: PK of the LAST episode covered by a multi-episode file
            (migration 014), or ``None`` for single-episode releases. The span is
            the FILE's: two files that start at one episode and end at different
            ones hold two releases, never one whose end is the last file linked.

    Returns:
        PK of the matching or newly inserted ``media_release`` row.

    Raises:
        ValueError: If both or neither of ``item_id`` / ``episode_id`` is set,
            or if ``episode_end_id`` is given for an item-level release.
    """
    if (item_id is None) == (episode_id is None):
        raise ValueError("exactly one of item_id or episode_id must be set")
    if item_id is not None and episode_end_id is not None:
        raise ValueError("episode_end_id only applies to episode-level releases")

    if item_id is not None:
        row = conn.execute(
            "SELECT id FROM media_release WHERE item_id = ? AND episode_id IS NULL "
            "AND quality IS NULL AND edition IS NULL AND primary_lang IS NULL",
            (item_id,),
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT id FROM media_release WHERE episode_id = ? AND episode_end_id IS ? AND item_id IS NULL "
            "AND quality IS NULL AND edition IS NULL AND primary_lang IS NULL",
            (episode_id, episode_end_id),
        ).fetchone()
    if row is not None:
        return int(row[0])
    cursor = conn.execute(
        "INSERT INTO media_release (item_id, episode_id, episode_end_id, quality, edition, primary_lang) "
        "VALUES (?, ?, ?, NULL, NULL, NULL)",
        (item_id, episode_id, episode_end_id),
    )
    return int(cursor.lastrowid)  # type: ignore[arg-type]


def recompute_season_episode_counts(conn: sqlite3.Connection) -> int:
    """Refresh ``season.episode_count`` to match the actual episode rows.

    The linker creates ``season`` rows with ``episode_count=0`` and inserts
    ``episode`` rows lazily as files are enriched, so the stored counter
    drifts during a pass. Call at the end of an enrich run to bring the
    cached value back in sync.

    Args:
        conn: Open SQLite connection.

    Returns:
        Number of season rows whose ``episode_count`` was updated.
    """
    return len(wrong_season_counts(conn, correct=True))


def link_file_to_release(conn: sqlite3.Connection, file_id: int, abs_path: str) -> int | None:
    """Link a ``media_file`` row to its ``media_release``.

    Resolves the owning item via :func:`find_item_for_path`, creates the
    season + episode chain when the file lives in a ``Saison NN``
    directory, then upserts a default release and updates
    ``media_file.release_id``. Idempotent: re-linking an already-linked
    file is a no-op.

    Args:
        conn: Open SQLite connection.
        file_id: PK of the ``media_file`` row to link.
        abs_path: Absolute path of the file on disk.

    Returns:
        PK of the linked ``media_release`` row, or ``None`` when no
        owning ``media_item`` could be located (file remains unlinked,
        caller can decide to surface this via item_issue / log).
    """
    parent_dir = str(Path(abs_path).parent)
    resolved = find_item_for_path(conn, parent_dir)
    if resolved is None:
        return None

    item_id, kind, season_num = resolved

    # Episode-level release path: TV show file inside Saison NN with parseable number.
    if kind == "show" and season_num is not None:
        span = parse_episode_span(Path(abs_path).name)
        if span is not None:
            start, end = span
            season_id = get_or_create_season(conn, item_id, season_num)
            # Create a row for EVERY episode the file covers so ownership can
            # expand the span (Friends S09E23-24 owns both 23 and 24).
            episode_id = get_or_create_episode(conn, season_id, start)
            episode_end_id: int | None = None
            for num in range(start + 1, end + 1):
                episode_end_id = get_or_create_episode(conn, season_id, num)
            release_id = get_or_create_default_release(conn, episode_id=episode_id, episode_end_id=episode_end_id)
        else:
            # Episode marker missing — fall back to item-level release.
            release_id = get_or_create_default_release(conn, item_id=item_id)
    else:
        # Movie file, or sidecar at the show root (poster.jpg, tvshow.nfo, etc.).
        release_id = get_or_create_default_release(conn, item_id=item_id)

    conn.execute(
        "UPDATE media_file SET release_id = ? WHERE id = ?",
        (release_id, file_id),
    )
    return release_id


# How many files are linked before the write lock is given back.
_LINK_BATCH = 500


def link_recorded_folders(conn: sqlite3.Connection) -> int:
    """Attach the live files of every recorded folder to the medium the folder is recorded for.

    The full scan runs it after its item stage and after its walk. It reads the index alone (no disk is touched, no
    stream is read): the walk stored the files, the item stage recorded whose folder each is. Only a folder an item
    records, as its own or as a second one, is attached here; a title never decides. The enrich pass still reads the
    files' streams afterwards.

    A file another medium holds follows its folder: once a folder's NFO names another id, files left with the first
    medium would let a deletion of that one take the folder of the other.

    Args:
        conn: Open SQLite connection.

    Returns:
        How many files were attached, those taken from another medium or given back their own span included.
    """
    owners: dict[str, set[int]] = {}
    own = conn.execute("SELECT item_id, value FROM item_attribute WHERE key = ?", (_ATTR_DISPATCH_PATH,)).fetchall()
    for item_id, folder in (*own, *second_folders(conn)):
        if folder:
            owners.setdefault(dispatch_path_key(str(folder)), set()).add(int(item_id))
    live = conn.execute(
        "SELECT f.id, f.filename, d.mount_path, p.rel_path, f.release_id, COALESCE(mr.item_id, s.item_id)"
        " FROM media_file f JOIN path p ON p.id = f.path_id JOIN disk d ON d.id = p.disk_id"
        " LEFT JOIN media_release mr ON mr.id = f.release_id"
        " LEFT JOIN episode e ON e.id = mr.episode_id LEFT JOIN season s ON s.id = e.season_id"
        " WHERE f.deleted_at IS NULL AND d.mount_path IS NOT NULL ORDER BY p.id"
    ).fetchall()
    known: dict[Path, set[int]] = {}
    files: list[tuple[int, str, bool]] = []
    for file_id, filename, mount, rel_path, release_id, holder in live:
        directory = Path(mount) / rel_path
        if directory not in known:
            keys = (dispatch_path_key(str(one)) for one in (directory, *directory.parents))
            known[directory] = next((owners[key] for key in keys if key in owners), set())
        if known[directory] and (release_id is None or holder not in known[directory]):
            files.append((int(file_id), str(directory / filename), release_id is not None))
    linked = moved = 0
    for start in range(0, len(files), _LINK_BATCH):
        conn.execute("SAVEPOINT link_recorded_folders")
        for file_id, abs_path, held in files[start : start + _LINK_BATCH]:
            try:
                if held:
                    moved += relink_after_rename(conn, file_id, abs_path)
                else:
                    linked += link_file_to_release(conn, file_id, abs_path) is not None
            except sqlite3.IntegrityError as exc:
                log.warning("indexer.release_linker.link_refused", file_id=file_id, path=abs_path, error=str(exc))
        conn.execute("RELEASE SAVEPOINT link_recorded_folders")
    conn.execute("SAVEPOINT settle_spans")
    settled = settle_spans(conn)
    conn.execute("RELEASE SAVEPOINT settle_spans")
    log.info("indexer.release_linker.recorded_folders_linked", linked=linked, moved=moved, settled=settled)
    return linked + moved + settled


#: An episode numbered past 999, whose first three digits alone were once read as its number.
_PAST_999_RE = re.compile(r"[sS]\d+[eE](\d{3})\d(?!\d)")


def _once_cut(filename: str, first: int) -> bool:
    """Tell whether the index holds a file under the first three digits of its number, as it once read them.

    Args:
        filename: The file's name (``S01E1015 - …``).
        first: The episode the index holds it as (``101``).

    Returns:
        Whether it does.
    """
    match = _PAST_999_RE.search(filename)
    return match is not None and int(match.group(1)) == first


def settle_spans(conn: sqlite3.Connection, releases: Collection[int] | None = None) -> int:
    """Give each episode file the release of its own span, as its name says it.

    Files that start at one episode used to share one release, whose end was the last one linked: « E06-E08 » and
    « E06-E07 » both read « 6 to 7 ». A file whose season or first episode the index holds otherwise is left alone,
    but for an episode past 999 held under its first three digits (« E1015 » as 101): it takes its own number.

    Args:
        conn: Open SQLite connection.
        releases: The releases whose files are looked at; every one when ``None``.

    Returns:
        How many files changed release.
    """
    rows = conn.execute(
        "SELECT f.id, f.filename, f.release_id, d.mount_path, p.rel_path, e.number, COALESCE(ee.number, e.number)"
        " FROM media_file f JOIN media_release mr ON mr.id = f.release_id JOIN episode e ON e.id = mr.episode_id"
        " LEFT JOIN episode ee ON ee.id = mr.episode_end_id"
        " JOIN path p ON p.id = f.path_id JOIN disk d ON d.id = p.disk_id"
        " WHERE f.deleted_at IS NULL AND d.mount_path IS NOT NULL"
    ).fetchall()
    settled = 0
    for file_id, filename, release_id, mount, rel_path, first, last in rows:
        span = parse_episode_span(filename)
        if (releases is not None and release_id not in releases) or span is None or span == (first, last):
            continue
        if span[0] != first and not _once_cut(filename, first):
            continue
        abs_path = str(Path(mount) / rel_path / filename)
        held, own = _release_identity(conn, release_id), _path_identity(conn, abs_path)
        if held is not None and own is not None and held[:2] == own[:2]:
            try:
                settled += relink_after_rename(conn, file_id, abs_path)
            except sqlite3.IntegrityError as exc:
                log.warning("indexer.release_linker.span_refused", file_id=file_id, path=abs_path, error=str(exc))
    if settled:
        log.info("indexer.release_linker.spans_settled", files=settled)
    return settled


_Identity = tuple[int, int | None, int | None, int | None]


def _release_identity(conn: sqlite3.Connection, release_id: int) -> _Identity | None:
    """Return what a release stands for: ``(item_id, season, episode)``.

    Args:
        conn: Open SQLite connection.
        release_id: PK of the ``media_release`` row.

    Returns:
        ``(show_item_id, season_number, first_episode, last_episode)`` for an episode-level
        release (``last_episode`` equals ``first_episode`` for a single-episode file),
        ``(item_id, None, None, None)`` for a movie or show-level release, ``None`` when the
        release row does not exist (or points at nothing).
    """
    row = conn.execute(
        "SELECT mr.item_id, mr.episode_id, s.item_id, s.number, e.number, ee.number "
        "FROM media_release mr "
        "LEFT JOIN episode e ON e.id = mr.episode_id "
        "LEFT JOIN episode ee ON ee.id = mr.episode_end_id "
        "LEFT JOIN season s ON s.id = e.season_id "
        "WHERE mr.id = ?",
        (release_id,),
    ).fetchone()
    if row is None:
        return None
    item_id, episode_id, show_id, season_number, first, last = row
    if episode_id is not None:
        return (show_id, season_number, first, last if last is not None else first) if show_id is not None else None
    return (item_id, None, None, None) if item_id is not None else None


def _path_identity(conn: sqlite3.Connection, abs_path: str) -> _Identity | None:
    """Return what :func:`link_file_to_release` would link a path to, without writing anything.

    Mirrors the decisions of :func:`link_file_to_release`: the owning item, then the
    season directory and the episode marker for a show file.

    Args:
        conn: Open SQLite connection.
        abs_path: Absolute path of the file.

    Returns:
        ``(item_id, season, first_episode, last_episode)`` for a show file inside a
        ``Saison NN`` directory with a parseable marker (the span is part of the identity),
        ``(item_id, None, None, None)`` for any other file of an item, ``None`` when no item
        owns the path.
    """
    path = Path(abs_path)
    resolved = find_item_for_path(conn, str(path.parent))
    if resolved is None:
        return None
    item_id, kind, season_num = resolved
    if kind == "show" and season_num is not None:
        span = parse_episode_span(path.name)
        if span is not None:
            return (item_id, season_num, span[0], span[1])
    return (item_id, None, None, None)


def relink_after_rename(conn: sqlite3.Connection, file_id: int, abs_path: str) -> bool:
    """Re-resolve the release of a file whose path changed (a drift rename matched by content hash).

    A rename that keeps the identity the path names (same item, season, first and last episode)
    changes nothing. When the identity changes — another episode, another season, another
    item — the file is moved to the release the NEW path names through
    :func:`link_file_to_release`, and queued for re-enrichment (``enriched_at`` cleared) so
    its NFO and artwork are read against the new release. When no item owns the new path
    the file is unlinked (``release_id`` NULL): the linker takes it once an item owns the
    path, and it no longer claims the release of the old one.

    The release the file leaves is deleted when no ``media_file`` row at all references it
    any more (``media_file.release_id`` is ``ON DELETE CASCADE``, so a tombstoned row would
    be lost with it). Without that, the old release keeps referencing its episode and the
    item stage's phantom-episode purge spares the episode forever. The episode rows
    themselves are removed by that purge on the next item stage (full scan pass 1), not here.

    A file with no release yet is left to the enrich pass's linker.

    Args:
        conn: Open SQLite connection.
        file_id: PK of the renamed ``media_file`` row (already at its new path).
        abs_path: Absolute NEW path of the file.

    Returns:
        ``True`` when the file's release changed, ``False`` otherwise.

    Raises:
        sqlite3.Error: When a statement fails; the caller decides whether the scan goes on.
    """
    row = conn.execute("SELECT release_id FROM media_file WHERE id = ?", (file_id,)).fetchone()
    if row is None or row[0] is None:
        return False
    old_release_id = int(row[0])

    new_identity = _path_identity(conn, abs_path)
    if new_identity is not None and new_identity == _release_identity(conn, old_release_id):
        return False

    new_release_id: int | None = None
    if new_identity is None:
        conn.execute("UPDATE media_file SET release_id = NULL WHERE id = ?", (file_id,))
    else:
        new_release_id = link_file_to_release(conn, file_id, abs_path)
    if new_release_id == old_release_id:
        return False

    conn.execute("UPDATE media_file SET enriched_at = NULL WHERE id = ?", (file_id,))
    deleted = conn.execute(
        "DELETE FROM media_release WHERE id = ? AND NOT EXISTS (SELECT 1 FROM media_file WHERE release_id = ?)",
        (old_release_id, old_release_id),
    ).rowcount
    log.info(
        "indexer.release_linker.relinked_after_rename",
        file_id=file_id,
        path=abs_path,
        old_release_id=old_release_id,
        new_release_id=new_release_id,
        old_release_deleted=bool(deleted),
    )
    return True
