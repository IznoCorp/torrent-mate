"""Append-only journal of filesystem operations on the library (§7 / Star City).

The journal lives in ``destructive_op`` of the environment's ``app.db`` (k9 P17a, DESIGN § 2.6), beside
the run history it correlates with, not in the index it traces: every function takes the path of
``app.db`` (``Config.app_db_path``). The engine writes it through :class:`AppDestructionJournal`, the
concrete :class:`~personalscraper.core.destruction_port.DestructionPort`.

Every time the app destroys library content — a REPLACE that supersedes a
previous folder, a disk-clean deletion — it records a ``destructive_op`` row
(who / what / when / where / why). This is the durable audit trail whose
absence turned the Star City incident into a from-scratch reconstruction: with
it, the pipeline can be innocented or accused from the record.

Not every row is a destruction. :data:`OP_METADATA_REFRESH` traces the benign
case — regenerated ``tvshow.nfo`` / artwork sidecars written over their previous
copies — so the trail stays complete WITHOUT diluting the destructive kinds it
exists to surface. Keeping the two apart is what makes an ``overwrite`` row
worth reading: a journal that cried "overwritten" on every weekly episode merge was
100 % noise (16 rows / 16 false positives, 2026-07-24 → 2026-08-05).

:data:`OP_MOVE` traces a rename or a move: the content stays, under another name.

Fail-soft by contract: a journal-write failure must NEVER break the operation
it records (the destruction has value; the log entry is best-effort). All
errors are logged and swallowed. Reads are provided for the forensic surface.
"""

from __future__ import annotations

import re
import sqlite3
import time
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from pathlib import Path, PurePath
from typing import Final, Literal

from personalscraper.core.app_store import connect_for_write, write_refused
from personalscraper.core.carried import CarriedAnswer
from personalscraper.core.dispatch_marks import KEPT_DIR
from personalscraper.core.media_types import SUBTITLE_EXTENSIONS, VIDEO_EXTENSIONS
from personalscraper.core.sqlite import connect_read_only, is_busy
from personalscraper.core.sqlite._pragmas import apply_pragmas
from personalscraper.logger import get_logger

log = get_logger(__name__)

#: Recognised destructive operation kinds — these DESTROY library content.
OP_OVERWRITE = "overwrite"
OP_DELETE = "delete"

#: Non-destructive kind: metadata/artwork sidecars regenerated over their
#: previous copies (``tvshow.nfo``, posters, per-episode ``.nfo`` / thumbs). No
#: media content is lost, so this must never be recorded as an
#: :data:`OP_OVERWRITE`.
OP_METADATA_REFRESH = "metadata-refresh"

#: A file or folder renamed or moved. ``path`` is where it was, ``detail`` ends ``old -> new``.
OP_MOVE = "move"

#: A correction of an episode file closed by a person: no file was touched, its undo is given up. ``path`` is the
#: video's place once corrected.
OP_CLOSED = "correction-closed"

#: Detail prefix of the row written BEFORE a destructive call: what is about to be done. A later row on
#: the same op, path and actor closes it: the act's own row once done, else a :data:`FAILED_PREFIX`, a
#: :data:`PARTIAL_PREFIX`, a :data:`NOTHING_DESTROYED_PREFIX` or an :data:`UNKNOWN_PREFIX` row.
#: An intent no row closes is an act the process stopped in the middle of.
INTENT_PREFIX = "intent: "
#: Detail prefix of the row that closes an intent whose act failed: nothing was destroyed.
FAILED_PREFIX = "failed: "
#: Detail prefix of the row that closes an intent whose act raised after the call was made: what it destroyed
#: is not known (the client may have acted before it answered). Never read as « nothing was destroyed ».
UNKNOWN_PREFIX = "unknown: "
#: Detail prefix of the row that closes an intent whose act failed part-way: some of the content was destroyed,
#: and the row names what was left.
PARTIAL_PREFIX = "partial: "
#: Detail prefix of the row that closes an intent whose act succeeded without destroying anything (a
#: merge that, once done, overwrote no episode).
NOTHING_DESTROYED_PREFIX = "nothing destroyed: "

#: What a :data:`OP_METADATA_REFRESH` wrote over its previous copy.
RewrittenKind = Literal["nfo", "artwork", "trailer", "subtitles", "other"]

#: The kinds in the order a sentence lists them.
_REWRITTEN_KINDS: Final[tuple[RewrittenKind, ...]] = ("nfo", "artwork", "trailer", "subtitles", "other")

#: What opens, at the end of a refresh's detail, the kinds it rewrote: the row of a whole folder says them
#: itself, its path cannot.
_REWROTE: Final = " [rewrote: "

_ARTWORK_EXTENSIONS: Final = frozenset({"jpg", "jpeg", "png", "gif", "webp", "bmp", "tbn", "tif", "tiff", "svg"})


def rewritten_kind(path: PurePath) -> RewrittenKind:
    """Say what a file beside a medium's videos is, by its name.

    Args:
        path: The file.

    Returns:
        Its kind; a video beside the videos is a trailer.
    """
    extension = path.suffix.lstrip(".").lower()
    if extension == "nfo":
        return "nfo"
    if extension in _ARTWORK_EXTENSIONS:
        return "artwork"
    if extension in SUBTITLE_EXTENSIONS:
        return "subtitles"
    return "trailer" if extension in VIDEO_EXTENSIONS else "other"


def with_rewritten(detail: str, kinds: Iterable[RewrittenKind]) -> str:
    """Add to the detail of a folder's refresh what it wrote over.

    Args:
        detail: The stored sentence.
        kinds: What was written over its previous copy.

    Returns:
        The detail to record, unchanged when nothing is named.
    """
    named = set(kinds)
    said = ",".join(kind for kind in _REWRITTEN_KINDS if kind in named)
    return f"{detail}{_REWROTE}{said}]" if said else detail


def rewritten_of(op: str, path: str, detail: str | None) -> tuple[RewrittenKind, ...] | None:
    """Read what a refresh wrote over its previous copy, from its row.

    Args:
        op: The row's operation.
        path: What it was done to.
        detail: Its stored sentence.

    Returns:
        The kinds, in order; ``None`` for another operation, and for a folder whose row, older than the
        record, names none: not known, never « everything ».
    """
    if op != OP_METADATA_REFRESH:
        return None
    _sentence, opened, said = (detail or "").rpartition(_REWROTE)
    if opened:
        named = said.removesuffix("]").split(",")
        return tuple(kind for kind in _REWRITTEN_KINDS if kind in named) or None
    # ONLY A FILE'S OWN ROW IS READ FROM ITS PATH: a folder's name may hold a dot.
    return ("nfo",) if path.lower().endswith(".nfo") else None


def renamed_to(op: str, path: str, detail: str | None) -> str | None:
    """Read the name a move gave, from its row, whose detail ends ``old -> new``.

    Args:
        op: The row's operation.
        path: What was moved.
        detail: Its stored sentence.

    Returns:
        The new name; ``None`` for another operation, a row that does not say it, a move that kept the name, and one
        that stopped with the file back under its old name, or whose end is not known.
    """
    said = detail or ""
    if op != OP_MOVE or said.startswith((INTENT_PREFIX, UNKNOWN_PREFIX, FAILED_PREFIX)):
        return None
    name = PurePath(path).name
    before, found, after = said.partition(f"{name} -> ")
    place = after.partition(" [wrote ")[0]
    new = PurePath(place).name
    # An act that stopped names first what it left under its new name: « partial: <each one> left; old -> new ».
    if said.startswith(PARTIAL_PREFIX):
        left = before.removeprefix(PARTIAL_PREFIX).rpartition(" left; ")[0]
        if f", {place}, " not in f", {left}, ":
            return None
    return new if found and new and new != name else None


#: What a correction's line did to a file of the folder corrected: kept apart as the folder became another medium's,
#: put back as the correction did not end, given back by a person, exchanged for one given back, or deleted for good.
#: « vertical-trailer » is ``trailers remove-vertical``'s: a vertical trailer kept apart, no folder corrected.
KeptAct = Literal["kept-apart", "vertical-trailer", "put-back", "given-back", "exchanged", "discarded"]

#: What opens the detail of each of those moves, before where the file went.
KEPT_DETAIL: Final = "kept apart, the folder being corrected into another medium -> "
VERTICAL_DETAIL: Final = "kept apart, a vertical trailer -> "
PUT_BACK_DETAIL: Final = "put back -> "
GIVEN_BACK_DETAIL: Final = "given back to its folder -> "
EXCHANGED_DETAIL: Final = "kept apart, a file given back took its place -> "
#: What opens the detail of the application's own file deleted in that exchange, before the name of its folder.
EXCHANGED_DELETED_DETAIL: Final = "written for the folder's medium, a file given back took its place in "

_KEPT_ACTS: Final[tuple[tuple[str, KeptAct], ...]] = (
    (KEPT_DETAIL, "kept-apart"),
    (VERTICAL_DETAIL, "vertical-trailer"),
    (PUT_BACK_DETAIL, "put-back"),
    (GIVEN_BACK_DETAIL, "given-back"),
    (EXCHANGED_DETAIL, "exchanged"),
)

#: What a kept place's name begins with, before the medium's: its order's key.
_KEPT_KEY: Final = re.compile(r"^[0-9a-f]{12}-")


def kept_of(op: str, path: str, detail: str | None) -> tuple[KeptAct, str | None] | None:
    """Read what a correction did to a file of the folder it corrected, from its row.

    Args:
        op: The row's operation.
        path: What it was done to.
        detail: Its stored sentence.

    Returns:
        The act and the medium the file is of, as its folder was named, ``None`` where no place names it; ``None``
        for a row that is none of them.
    """
    said = (detail or "").removeprefix(INTENT_PREFIX).removeprefix(UNKNOWN_PREFIX)
    if op == OP_MOVE:
        for opening, act in _KEPT_ACTS:
            if said.startswith(opening):
                kept_at = said.removeprefix(opening)
                # THE FILE EXCHANGED IS OF WHAT THE FOLDER IS NOW, the kept place of what it was.
                if act == "exchanged":
                    return act, _folder_of(path, kept_at) or _kept_medium(kept_at)
                return act, _kept_medium(path) or _kept_medium(kept_at)
        return None
    medium = _kept_medium(path) if op == OP_DELETE else None
    if medium is None:
        return None
    # THE PLACE ITSELF GONE is what was kept deleted; a file inside it, one a file given back took the place of.
    if PurePath(path).parent.name == KEPT_DIR:
        return "discarded", medium
    return "exchanged", said.partition(EXCHANGED_DELETED_DETAIL)[2] or medium


def kept_act_key(op: str, path: str, detail: str | None) -> str | None:
    """The key the lines of one correction, or of one return of its files, share.

    Args:
        op: The row's operation.
        path: What it was done to.
        detail: Its stored sentence.

    Returns:
        What was done and the kept place it reached; ``None`` for a row of neither, and for a place deleted whole,
        which is one line.
    """
    said = kept_of(op, path, detail)
    if said is None or said[0] == "discarded":
        return None
    parts = PurePath(path).parts
    if KEPT_DIR not in parts:
        parts = PurePath((detail or "").rpartition(" -> ")[2]).parts
    at = parts.index(KEPT_DIR) + 1 if KEPT_DIR in parts else len(parts)
    # A FILE GIVEN BACK AND THE ONE IT TOOK THE PLACE OF are one return.
    act = "given-back" if said[0] == "exchanged" else said[0]
    return f"{act}:{parts[at]}" if at < len(parts) else None


def _folder_of(path: str, kept_at: str) -> str | None:
    """Name the media folder a file was taken from, a season's folder below it left out.

    Args:
        path: The file, in the folder.
        kept_at: Where it went in the kept place, as deep there as it was in the folder.

    Returns:
        The folder's name; ``None`` when the row does not say it.
    """
    there = PurePath(kept_at).parts
    below = len(there) - there.index(KEPT_DIR) - 2 if KEPT_DIR in there else 0
    parts = PurePath(path).parts
    return parts[-below - 1] if 0 < below < len(parts) else None


def _kept_medium(path: str) -> str | None:
    """Name the medium a kept place is of.

    Args:
        path: A path in the place, or its own.

    Returns:
        The name its folder had; ``None`` for a path in no kept place.
    """
    parts = PurePath(path).parts
    at = parts.index(KEPT_DIR) + 1 if KEPT_DIR in parts else len(parts)
    return _KEPT_KEY.sub("", parts[at]) if at < len(parts) else None


#: What a deletion's line removed, when the row says it by itself: a download with its torrent, the index's record
#: of a medium or its second record, a file whose name does not say it is one, what an interrupted act left, or a
#: staged folder put in the quarantine, where it still is. What
#: else it removed is told by where its path lies, which the reader knows.
RemovedKind = Literal["download", "index", "index-duplicate", "file", "work", "quarantined"]

#: What opens the path of a line about the index's record of a medium.
INDEX_PATH_PREFIX: Final = "index:"

#: The detail of the line of an index record removed alone, its folder already gone.
INDEX_ONLY_DETAIL: Final = "index record removed, no folder deleted"

#: What opens the detail of a download the torrent client removed with its torrent.
DOWNLOAD_DETAIL: Final = "Removed from the download client with its files: "

#: What opens the detail of a staged folder moved into the quarantine.
DISCARD_DETAIL: Final = "Discard staged medium: "

#: The actors that delete nothing but downloads.
_DOWNLOAD_ACTORS: Final = frozenset({"preprod-purge", "reswitch"})

#: The actor whose index lines are all a medium's second record, the medium's folder and its other record kept.
_DUPLICATE_RECORDS_ACTOR: Final = "maintenance"

#: The actor that deletes nothing but what an interrupted act left: a stage, an emptied backup.
_LEFTOVERS_ACTOR: Final = "crash-recovery"

#: The actor of the disk cleaning, and what ends the detail of a junk file it removed: the rest it removes is folders.
_DISK_CLEAN_ACTOR: Final = "disk-clean"
JUNK_FILE_LABEL: Final = "junk file"


def removed_of(op: str, path: str, actor: str, detail: str | None) -> RemovedKind | None:
    """Read what a deletion's line removed, from its row.

    Args:
        op: The row's operation.
        path: What it was done to.
        actor: What did it, as stored.
        detail: Its stored sentence.

    Returns:
        The kind; ``None`` for another operation, and for a row only its path can tell.
    """
    if op != OP_DELETE:
        return None
    if path.startswith(INDEX_PATH_PREFIX):
        return "index-duplicate" if actor == _DUPLICATE_RECORDS_ACTOR else "index"
    if actor == _LEFTOVERS_ACTOR:
        return "work"
    if actor == _DISK_CLEAN_ACTOR and (detail or "").endswith(JUNK_FILE_LABEL):
        return "file"
    said = (detail or "").removeprefix(INTENT_PREFIX).removeprefix(UNKNOWN_PREFIX).removeprefix(PARTIAL_PREFIX)
    if said.startswith(DISCARD_DETAIL):
        return "quarantined"
    return "download" if actor in _DOWNLOAD_ACTORS or said.startswith(DOWNLOAD_DETAIL) else None


def record_destruction_strict(
    db_path: Path,
    *,
    op: str,
    path: Path | str,
    actor: str,
    detail: str | None = None,
    run_uid: str | None = None,
) -> None:
    """Append one destructive-operation row, and RAISE when it could not be written.

    For the caller that must not act untraced: its intent row is written through this, and an act whose
    intent failed is not done. :func:`record_destruction` is the best-effort twin.

    Args:
        db_path: Absolute path to ``app.db`` (``Config.app_db_path``).
        op: The operation kind (:data:`OP_OVERWRITE` / :data:`OP_DELETE`, or the
            non-destructive :data:`OP_METADATA_REFRESH` / :data:`OP_MOVE`).
        path: The absolute filesystem path that was acted on; for a move, the one before it.
        actor: What performed it (``"dispatch"``, ``"disk-clean"``, …).
        detail: Optional context.
        run_uid: Optional correlating ``pipeline_run`` uid.

    Raises:
        AppStoreUnavailable: The store is refused or could not be ensured.
        sqlite3.Error: The row could not be written.
    """
    conn = connect_for_write(db_path)
    try:
        conn.execute(
            "INSERT INTO destructive_op (ts, op, path, actor, detail, run_uid) VALUES (?, ?, ?, ?, ?, ?)",
            (time.time(), op, str(path), actor, detail, run_uid),
        )
    finally:
        conn.close()


def record_destruction(
    db_path: Path,
    *,
    op: str,
    path: Path | str,
    actor: str,
    detail: str | None = None,
    run_uid: str | None = None,
) -> None:
    """Append one destructive-operation row (best-effort, never raises).

    Args:
        db_path: Absolute path to ``app.db`` (``Config.app_db_path``).
        op: The operation kind (:data:`OP_OVERWRITE` / :data:`OP_DELETE`, or the
            non-destructive :data:`OP_METADATA_REFRESH` / :data:`OP_MOVE`).
        path: The absolute filesystem path that was acted on; for a move, the one before it.
        actor: What performed it (``"dispatch"``, ``"disk-clean"``, …).
        detail: Optional French context / decision string.
        run_uid: Optional correlating ``pipeline_run`` uid.
    """
    try:
        record_destruction_strict(db_path, op=op, path=path, actor=actor, detail=detail, run_uid=run_uid)
    except Exception:
        # A journal failure must never break the destruction it records.
        log.warning("destructive_journal.record_failed", op=op, path=str(path), actor=actor, exc_info=True)


def carry_destruction_row(
    db_path: Path,
    *,
    ts: float,
    op: str,
    path: str,
    actor: str,
    detail: str | None,
    run_uid: str | None,
) -> CarriedAnswer:
    """Append a line that happened at *ts*, once (a carried write).

    The date, the operation and the path are the line's key. Unlike :func:`record_destruction` this
    is NOT best-effort: the reprise must know what it wrote, so every error is raised, a store
    that cannot be brought to the current schema included, and a missing store: the reprise writes
    into the application's own ``app.db``, which exists, and creates none.

    Args:
        db_path: Absolute path to ``app.db`` (``Config.app_db_path``).
        ts: When it happened, epoch seconds.
        op: The operation kind.
        path: What it was done to.
        actor: What did it.
        detail: The stored sentence, when there is one.
        run_uid: The run it belongs to, when known.

    Returns:
        ``carried``; ``already there`` when the same line is held; ``differs`` when another one is
        held under the key, which is left.

    Raises:
        sqlite3.Error: The journal cannot be read or written.
    """
    if not db_path.exists():
        raise sqlite3.OperationalError(f"unable to open database file: {db_path}")
    conn = connect_for_write(db_path)
    try:
        # The writer lock first, so no other writer appends the line between the look and the insert.
        conn.execute("BEGIN IMMEDIATE")
        held = conn.execute(
            "SELECT actor, detail, run_uid FROM destructive_op WHERE ts = ? AND op = ? AND path = ?",
            (ts, op, path),
        ).fetchall()
        if held:
            conn.execute("ROLLBACK")
            return CarriedAnswer.ALREADY_THERE if (actor, detail, run_uid) in held else CarriedAnswer.DIFFERS
        conn.execute(
            "INSERT INTO destructive_op (ts, op, path, actor, detail, run_uid) VALUES (?, ?, ?, ?, ?, ?)",
            (ts, op, path, actor, detail, run_uid),
        )
        conn.execute("COMMIT")
    finally:
        conn.close()
    return CarriedAnswer.CARRIED


def detail_says(db_path: Path, *, op: str, under: Path, said: str) -> bool:
    """Whether a row of the journal says something, of a file below a folder.

    Args:
        db_path: Absolute path to ``app.db`` (``Config.app_db_path``).
        op: The rows' operation.
        under: The folder their path is below.
        said: What the detail holds, letter for letter.

    Returns:
        Whether one does; ``False`` too when the journal cannot be read: nothing is proved then.
    """
    below = f"{under}/"
    try:
        conn = connect_read_only(db_path, isolation_level=None)
        try:
            found = conn.execute(
                "SELECT 1 FROM destructive_op WHERE op = ? AND substr(path, 1, ?) = ? AND instr(detail, ?) > 0 LIMIT 1",
                (op, len(below), below, said),
            ).fetchone()
        finally:
            conn.close()
    except Exception:
        log.warning("destructive_journal.unread", exc_info=True)
        return False
    return found is not None


def list_recent(db_path: Path, *, limit: int = 100) -> list[dict[str, object]]:
    """Return the most recent destructive-op rows, newest first (fail-soft).

    Args:
        db_path: Absolute path to ``app.db`` (``Config.app_db_path``).
        limit: Maximum rows to return.

    Returns:
        A list of dicts (``ts``, ``op``, ``path``, ``actor``, ``detail``,
        ``run_uid``), newest first. Empty on any error or missing table.
    """
    try:
        if not db_path.exists():
            return []  # no store holds no line; a read never creates the file
        conn = connect_read_only(db_path, isolation_level=None)
        try:
            apply_pragmas(conn)
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT ts, op, path, actor, detail, run_uid FROM destructive_op ORDER BY ts DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()
    except Exception:
        log.warning("destructive_journal.list_failed", exc_info=True)
        return []


def lines_beginning(db_path: Path, *, op: str, actor: str, prefix: str) -> list[tuple[float, str, str]]:
    """Read the lines of one act, told by how their sentence begins, the oldest first (fail-soft).

    Args:
        db_path: Absolute path to ``app.db`` (``Config.app_db_path``).
        op: The operation kind.
        actor: What did it.
        prefix: How the stored sentence begins.

    Returns:
        ``(ts, path, detail)`` rows; empty on any error or missing store.
    """
    try:
        if not db_path.exists():
            return []  # no store holds no line; a read never creates the file
        conn = connect_read_only(db_path, isolation_level=None)
        try:
            rows = conn.execute(
                "SELECT ts, path, detail FROM destructive_op WHERE op = ? AND actor = ? AND substr(detail, 1, ?) = ?"
                " ORDER BY ts, id",
                (op, actor, len(prefix), prefix),
            ).fetchall()
        finally:
            conn.close()
    except sqlite3.Error:
        log.warning("destructive_journal.lines_failed", exc_info=True)
        return []
    return [(float(ts), str(path), str(detail)) for ts, path, detail in rows]


def filings_and_moves(db_path: Path) -> list[tuple[float, str, str, str | None]]:
    """Read the lines a dispatch left on the folders it completed or replaced, and every move, oldest first.

    Args:
        db_path: Path to ``app.db``.

    Returns:
        ``(ts, op, path, detail)`` for each; a filing announced or stopped is among them, its detail says so.

    Raises:
        sqlite3.Error: The journal could not be read.
    """
    conn = connect_read_only(db_path, isolation_level=None)
    try:
        return [
            (float(ts), str(op), str(path), detail)
            for ts, op, path, detail in conn.execute(
                "SELECT ts, op, path, detail FROM destructive_op"
                " WHERE op = ? OR (actor = 'dispatch' AND op IN (?, ?)) ORDER BY ts, id",
                (OP_MOVE, OP_OVERWRITE, OP_METADATA_REFRESH),
            )
        ]
    finally:
        conn.close()


def folders_deleted_since(db_path: Path, since: float) -> dict[Path, float]:
    """The folders and files a person's or a command's deletion took since a moment, each with the last time it did.

    Args:
        db_path: Path of ``app.db``.
        since: The moment, epoch seconds.

    Returns:
        ``{path: when}``; an index row's own removal is no path. Empty without a store.

    Raises:
        OSError: The store could not be reached.
        sqlite3.Error: The journal could not be read: nothing says what was deleted.
    """
    if not db_path.exists():
        return {}  # no store holds no line; a read never creates the file
    conn = connect_read_only(db_path, isolation_level=None)
    try:
        return {
            Path(path): float(ts)
            for path, ts in conn.execute(
                "SELECT path, MAX(ts) FROM destructive_op WHERE op = 'delete' AND substr(path, 1, 1) = '/'"
                " AND ts >= ? GROUP BY path",
                (since,),
            )
        }
    finally:
        conn.close()


def intent_is_open(db_path: Path, *, op: str, path: Path, actor: str) -> bool:
    """Whether the last line of an act on a path is its intent: nothing said how it ended.

    Args:
        db_path: Path of ``app.db``.
        op: The operation.
        path: What it acts on.
        actor: Who does it.

    Returns:
        Whether it is.

    Raises:
        sqlite3.Error: The journal could not be read.
    """
    conn = connect_read_only(db_path, isolation_level=None)
    try:
        row = conn.execute(
            "SELECT detail FROM destructive_op WHERE op = ? AND path = ? AND actor = ? ORDER BY id DESC LIMIT 1",
            (op, str(path), actor),
        ).fetchone()
    finally:
        conn.close()
    return row is not None and str(row[0] or "").startswith(INTENT_PREFIX)


def last_deletion_since(db_path: Path, *, path: Path, actor: str, since: float) -> str | None:
    """What the journal's last line says of a path's deletion by somebody since a moment.

    Args:
        db_path: Path of ``app.db``.
        path: What was deleted.
        actor: Who did it.
        since: The moment, epoch seconds.

    Returns:
        The line's detail; ``None`` without one.

    Raises:
        sqlite3.Error: The journal could not be read.
    """
    conn = connect_read_only(db_path, isolation_level=None)
    try:
        row = conn.execute(
            "SELECT detail FROM destructive_op WHERE op = ? AND path = ? AND actor = ? AND ts >= ?"
            " ORDER BY id DESC LIMIT 1",
            (OP_DELETE, str(path), actor, since),
        ).fetchone()
    finally:
        conn.close()
    return None if row is None else str(row[0] or "")


#: How the detail of a medium's deletion names it (``app/library/deleting``).
_MEDIUM_NAMED: Final = re.compile(r"\bmedia (tvdb|tmdb|imdb)/(\w+)")


def media_deleted_at(db_path: Path, paths: Collection[Path]) -> dict[Path, tuple[str, str]]:
    """The medium each folder held when it was last deleted, by the id its deletion was asked under (fail-soft).

    Args:
        db_path: Path of ``app.db``.
        paths: The folders.

    Returns:
        ``{path: (provider, id)}``; one whose deletion names no medium is left out. Empty on any error or missing store.
    """
    try:
        if not paths or not db_path.exists():
            return {}
        conn = connect_read_only(db_path, isolation_level=None)
        try:
            rows = conn.execute(
                "SELECT path, detail FROM destructive_op WHERE op = 'delete' AND detail IS NOT NULL"
                f" AND path IN ({', '.join('?' for _ in paths)}) ORDER BY ts, id",  # noqa: S608 — marks alone
                [str(path) for path in paths],
            ).fetchall()
        finally:
            conn.close()
    except (OSError, sqlite3.Error):
        log.warning("destructive_journal.media_unread", exc_info=True)
        return {}
    named = ((Path(path), _MEDIUM_NAMED.search(detail)) for path, detail in rows)
    return {path: (found[1], found[2]) for path, found in named if found is not None}


@dataclass(frozen=True)
class JournalEntry:
    """One ``destructive_op`` row, without its stored sentence.

    Attributes:
        ts: When, epoch seconds.
        op: The operation kind.
        path: What it was done to.
        actor: What did it, as stored (``web:<account>`` included).
        run_uid: The run it belongs to, when known.
        rewritten: What a refresh wrote over its previous copy (:func:`rewritten_of`).
        removed: What a deletion removed, when its row says it (:func:`removed_of`).
        partial: Whether the act stopped part-way: some of the content went, the rest stayed.
        unconfirmed: Whether how the act ended is not known: it was begun and nothing says it done (it still runs,
            or its process stopped in the middle of it), or its call raised after it was made.
        renamed_to: The name a move gave (:func:`renamed_to`).
        kept: What a correction did to a file of its folder, and the medium it is of (:func:`kept_of`).
        kept_act: What the lines of that correction share (:func:`kept_act_key`).
    """

    ts: float
    op: str
    path: str
    actor: str
    run_uid: str | None
    rewritten: tuple[RewrittenKind, ...] | None = None
    removed: RemovedKind | None = None
    partial: bool = False
    unconfirmed: bool = False
    renamed_to: str | None = None
    kept: tuple[KeptAct, str | None] | None = None
    kept_act: str | None = None


#: The rows :func:`read_page` serves: neither the closing row of an act that destroyed nothing (failed,
#: or found nothing to destroy), nor an intent its own closing row closed. A closing row closes only
#: the intent just before it on the same op, path and actor: an earlier intent, abandoned by a stopped
#: run, stays served (another intent closes none). A detail is matched by its prefix with ``substr``,
#: never ``LIKE``, whose ``_`` and ``%`` would read the prefixes as patterns.
#: Nor the index's line written right after its folder's by one same deletion: until 2026-12-16 a deletion wrote
#: both, and one act read as two. That line has no detail; a record removed alone has one (:data:`INDEX_ONLY_DETAIL`).
_SERVED = (
    "(d.detail IS NULL OR (substr(d.detail, 1, ?) != ? AND substr(d.detail, 1, ?) != ?))"
    " AND NOT (d.detail IS NOT NULL AND substr(d.detail, 1, ?) = ? AND EXISTS ("
    "SELECT 1 FROM destructive_op c WHERE c.op = d.op AND c.path = d.path AND c.actor = d.actor AND c.id > d.id"
    " AND (c.detail IS NULL OR substr(c.detail, 1, ?) != ?)"
    " AND NOT EXISTS (SELECT 1 FROM destructive_op i WHERE i.op = d.op AND i.path = d.path AND i.actor = d.actor"
    " AND i.id > d.id AND i.id < c.id AND i.detail IS NOT NULL AND substr(i.detail, 1, ?) = ?)))"
    " AND NOT (d.op = ? AND d.detail IS NULL AND substr(d.path, 1, ?) = ? AND EXISTS ("
    "SELECT 1 FROM destructive_op f WHERE f.id = d.id - 1 AND f.op = d.op AND f.actor = d.actor"
    " AND substr(f.path, 1, ?) != ? AND d.ts - f.ts < 2))"
)
_SERVED_ARGS = (
    *(len(FAILED_PREFIX), FAILED_PREFIX),
    *(len(NOTHING_DESTROYED_PREFIX), NOTHING_DESTROYED_PREFIX),
    *(len(INTENT_PREFIX), INTENT_PREFIX) * 3,
    OP_DELETE,
    *(len(INDEX_PATH_PREFIX), INDEX_PATH_PREFIX) * 2,
)


def read_page(db_path: Path, *, limit: int, offset: int) -> tuple[int, tuple[JournalEntry, ...]]:
    """Read one page of the whole journal, newest first, and its total, read-only.

    Not fail-soft: a reader must tell an unreadable journal from an empty one. The page shows acts: an
    intent its closing row closed is left out (the closing row is the act), and so is a failed act, its
    intent with it (nothing was destroyed; the failure is in the logs). An intent's closing row is the
    first non-intent row after it on the same op, path and actor with no other intent between them: an
    intent no row closed is served, as the act the process stopped in the middle of, even when a later
    run acted on the same path.

    Args:
        db_path: Absolute path to ``app.db`` (``Config.app_db_path``).
        limit: The most rows.
        offset: How many to skip.

    Returns:
        ``(rows in the journal, the page)``.

    Raises:
        sqlite3.Error: The journal cannot be read.
    """
    conn = connect_read_only(db_path, isolation_level=None)
    try:
        # One read transaction: the total and the page see the same journal.
        conn.execute("BEGIN")
        total = int(conn.execute(f"SELECT COUNT(*) FROM destructive_op d WHERE {_SERVED}", _SERVED_ARGS).fetchone()[0])
        rows = conn.execute(
            f"SELECT ts, op, path, actor, run_uid, detail FROM destructive_op d WHERE {_SERVED}"
            " ORDER BY ts DESC, id DESC LIMIT ? OFFSET ?",
            (*_SERVED_ARGS, limit, offset),
        ).fetchall()
    finally:
        conn.close()
    return total, tuple(
        JournalEntry(
            float(ts),
            op,
            path,
            actor,
            run_uid,
            rewritten_of(op, path, detail),
            removed_of(op, path, actor, detail),
            (detail or "").startswith(PARTIAL_PREFIX),
            (detail or "").startswith((INTENT_PREFIX, UNKNOWN_PREFIX)),
            renamed_to(op, path, detail),
            kept_of(op, path, detail),
            kept_act_key(op, path, detail),
        )
        for ts, op, path, actor, run_uid, detail in rows
    )


def journal_reachable(db_path: Path) -> bool:
    """Say whether the journal can take a row: probed before a destruction, which it refuses otherwise.

    Unlike :func:`record_destruction`, a caller asks it BEFORE the irreversible act: a missing
    ``destructive_op`` table, an absent file, an unreadable one, or one that refuses a write (read-only,
    a full disk) is a journal that could not trace the act. The probe tries the row a destruction would
    write and takes it back: it leaves no row, and creates no file (its callers are the application's,
    which opens ``app.db`` before it asks).

    Args:
        db_path: Absolute path to ``app.db`` (``Config.app_db_path``).

    Returns:
        True when ``destructive_op`` answers a read and accepts a write.
    """
    if write_refused(db_path):
        # The writer would refuse this store for good (no database, or newer than the code): the act
        # could not be traced, whatever a read says.
        return False
    try:
        conn = connect_read_only(db_path)
    except Exception:
        log.warning("destructive_journal.unreachable", exc_info=True)
        return False
    try:
        conn.execute("SELECT 1 FROM destructive_op LIMIT 1")
    except sqlite3.Error:
        return False
    finally:
        conn.close()
    return _accepts_a_row(db_path)


def _accepts_a_row(db_path: Path) -> bool:
    """Try the write of one journal row, and take it back.

    A journal that answers a read may still refuse every write: the intent row of an act would then
    fail in silence (:func:`record_destruction` is best-effort) and the act go on untraced.

    Args:
        db_path: Absolute path to ``app.db``, which answered a read.

    Returns:
        True when the row was accepted; it is rolled back either way.
    """
    try:
        conn = connect_for_write(db_path)
    except Exception:
        log.warning("destructive_journal.unwritable", exc_info=True)
        return False
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "INSERT INTO destructive_op (ts, op, path, actor, detail, run_uid) VALUES (?, ?, ?, ?, ?, ?)",
            (time.time(), OP_DELETE, "", "probe", None, None),
        )
        conn.execute("ROLLBACK")
    except sqlite3.Error as exc:
        # ANOTHER WRITER HOLDS THE STORE THIS INSTANT (a queue write of this very process, a
        # supervisor's): it takes writes, it is busy. Only a store that refuses the write is unwritable.
        if is_busy(exc):
            return True
        log.warning("destructive_journal.unwritable", exc_info=True)
        return False
    finally:
        conn.close()
    return True


class AppDestructionJournal:
    """The journal of one environment's ``app.db``, as the engine writes it (:class:`DestructionPort`)."""

    def __init__(self, db_path: Path) -> None:
        """Name the store.

        Args:
            db_path: Path of ``app.db`` (``Config.app_db_path``).
        """
        self._db_path = db_path

    def record(
        self,
        *,
        op: str,
        path: Path | str,
        actor: str,
        detail: str | None = None,
        run_uid: str | None = None,
    ) -> None:
        """Append one row, best-effort (:func:`record_destruction`).

        Args:
            op: The operation kind.
            path: The absolute path acted on; for a move, the one before it.
            actor: What performed it.
            detail: Optional context.
            run_uid: Optional correlating ``pipeline_run`` uid.
        """
        record_destruction(self._db_path, op=op, path=path, actor=actor, detail=detail, run_uid=run_uid)

    def record_strict(
        self,
        *,
        op: str,
        path: Path | str,
        actor: str,
        detail: str | None = None,
        run_uid: str | None = None,
    ) -> None:
        """Append one row and raise when it could not be written (:func:`record_destruction_strict`).

        Args:
            op: The operation kind.
            path: The absolute path acted on.
            actor: What performed it.
            detail: Optional context.
            run_uid: Optional correlating ``pipeline_run`` uid.

        Raises:
            AppStoreUnavailable: The store is refused or could not be ensured.
            sqlite3.Error: The row could not be written.
        """
        record_destruction_strict(self._db_path, op=op, path=path, actor=actor, detail=detail, run_uid=run_uid)

    def says(self, *, op: str, under: Path, said: str) -> bool:
        """Whether a row says something, of a file below a folder (:func:`detail_says`).

        Args:
            op: The rows' operation.
            under: The folder.
            said: What the detail holds.

        Returns:
            Whether one does; ``False`` when the journal cannot be read.
        """
        return detail_says(self._db_path, op=op, under=under, said=said)

    def reachable(self) -> bool:
        """Say whether the journal answers (:func:`journal_reachable`).

        Returns:
            True when ``destructive_op`` answers a read and accepts a write.
        """
        return journal_reachable(self._db_path)


__all__ = [
    "AppDestructionJournal",
    "record_destruction_strict",
    "OP_OVERWRITE",
    "OP_DELETE",
    "OP_METADATA_REFRESH",
    "OP_CLOSED",
    "OP_MOVE",
    "FAILED_PREFIX",
    "INTENT_PREFIX",
    "DOWNLOAD_DETAIL",
    "INDEX_ONLY_DETAIL",
    "JUNK_FILE_LABEL",
    "NOTHING_DESTROYED_PREFIX",
    "PARTIAL_PREFIX",
    "UNKNOWN_PREFIX",
    "JournalEntry",
    "carry_destruction_row",
    "filings_and_moves",
    "intent_is_open",
    "journal_reachable",
    "read_page",
    "record_destruction",
    "list_recent",
]
