"""Append-only journal of filesystem operations on the library (§7 / Star City).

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

import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

from personalscraper.core.carried import CarriedAnswer
from personalscraper.core.sqlite import connect_read_only, refuse_newer_schema
from personalscraper.core.sqlite._pragmas import apply_pragmas
from personalscraper.indexer.migrations import MIGRATIONS_DIR as LIBRARY_MIGRATIONS_DIR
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
        db_path: Absolute path to ``library.db``.
        op: The operation kind (:data:`OP_OVERWRITE` / :data:`OP_DELETE`, or the
            non-destructive :data:`OP_METADATA_REFRESH` / :data:`OP_MOVE`).
        path: The absolute filesystem path that was acted on; for a move, the one before it.
        actor: What performed it (``"dispatch"``, ``"disk-clean"``, …).
        detail: Optional French context / decision string.
        run_uid: Optional correlating ``pipeline_run`` uid.
    """
    try:
        conn = sqlite3.connect(str(db_path), isolation_level=None)
        refuse_newer_schema(conn, LIBRARY_MIGRATIONS_DIR)
        try:
            apply_pragmas(conn)
            conn.execute(
                "INSERT INTO destructive_op (ts, op, path, actor, detail, run_uid) VALUES (?, ?, ?, ?, ?, ?)",
                (time.time(), op, str(path), actor, detail, run_uid),
            )
        finally:
            conn.close()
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
    is NOT best-effort: the reprise must know what it wrote, so every error is raised, an absent
    index included (``mode=rw`` creates none).

    Args:
        db_path: Absolute path to ``library.db``.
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
    conn = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=rw", uri=True, isolation_level=None)
    try:
        refuse_newer_schema(conn, LIBRARY_MIGRATIONS_DIR)
        apply_pragmas(conn)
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


def list_recent(db_path: Path, *, limit: int = 100) -> list[dict[str, object]]:
    """Return the most recent destructive-op rows, newest first (fail-soft).

    Args:
        db_path: Absolute path to ``library.db``.
        limit: Maximum rows to return.

    Returns:
        A list of dicts (``ts``, ``op``, ``path``, ``actor``, ``detail``,
        ``run_uid``), newest first. Empty on any error or missing table.
    """
    try:
        conn = sqlite3.connect(str(db_path), isolation_level=None)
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


@dataclass(frozen=True)
class JournalEntry:
    """One ``destructive_op`` row, without its stored sentence.

    Attributes:
        ts: When, epoch seconds.
        op: The operation kind.
        path: What it was done to.
        actor: What did it, as stored (``web:<account>`` included).
        run_uid: The run it belongs to, when known.
    """

    ts: float
    op: str
    path: str
    actor: str
    run_uid: str | None


def read_page(db_path: Path, *, limit: int, offset: int) -> tuple[int, tuple[JournalEntry, ...]]:
    """Read one page of the whole journal, newest first, and its total, read-only.

    Not fail-soft: a reader must tell an unreadable journal from an empty one.

    Args:
        db_path: Absolute path to ``library.db``.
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
        total = int(conn.execute("SELECT COUNT(*) FROM destructive_op").fetchone()[0])
        rows = conn.execute(
            "SELECT ts, op, path, actor, run_uid FROM destructive_op ORDER BY ts DESC, id DESC LIMIT ? OFFSET ?",
            (limit, offset),
        ).fetchall()
    finally:
        conn.close()
    return total, tuple(JournalEntry(float(ts), op, path, actor, run_uid) for ts, op, path, actor, run_uid in rows)


def journal_reachable(db_path: Path) -> bool:
    """Say whether the journal answers, read-only: probed before a destruction, which it refuses otherwise.

    Unlike :func:`record_destruction`, a caller asks it BEFORE the irreversible act: a missing
    database, a missing ``destructive_op`` table or an unreadable file is a journal that could not
    trace the act.

    Args:
        db_path: Absolute path to ``library.db``.

    Returns:
        True when ``destructive_op`` answers a read.
    """
    try:
        conn = connect_read_only(db_path)
    except sqlite3.Error:
        return False
    try:
        conn.execute("SELECT 1 FROM destructive_op LIMIT 1")
    except sqlite3.Error:
        return False
    finally:
        conn.close()
    return True


__all__ = [
    "OP_OVERWRITE",
    "OP_DELETE",
    "OP_METADATA_REFRESH",
    "OP_MOVE",
    "JournalEntry",
    "carry_destruction_row",
    "journal_reachable",
    "read_page",
    "record_destruction",
    "list_recent",
]
