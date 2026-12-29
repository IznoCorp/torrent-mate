"""Decision writer for the ``scrape_decision`` table (scrape-arbiter feature).

Provides a durable, fail-soft writer for the interactive scraping decision
queue.  Each method opens a short-lived ``sqlite3`` connection, applies WAL
pragmas, performs its operation, commits, and closes — matching the indexer's
connection conventions.

Fail-soft vs fail-loud (coherence study F05/F29):

* The **pipeline-path** methods :meth:`DecisionWriter.upsert`,
  :meth:`DecisionWriter.mark_superseded_orphans`,
  :meth:`DecisionWriter.record_engine_match` and :meth:`DecisionWriter.follow`
  are **fail-soft** — a DB failure is logged and never raises, so a
  decision-write error can never abort the pipeline. The three
  that write one medium's row try again first, and ``upsert`` answers ``None``:
  the caller then stops the medium with its cause, since the question it waits
  for does not exist.
* The **operator-verdict** methods :meth:`DecisionWriter.resolve`,
  :meth:`DecisionWriter.dismiss`, :meth:`DecisionWriter.unresolve` and
  :meth:`DecisionWriter.reopen` are **fail-loud**: they enforce their
  state-machine transition (returning ``False`` when no row in the state it
  leaves matched) and raise :class:`DecisionWriteError` on a DB error, so a
  silent "resolved OK" that never actually wrote the status is impossible.

Usage inside ``scraper/run.py``::

    from personalscraper.scraper.decision_writer import DecisionWriter

    writer = DecisionWriter(db_path)
    writer.upsert(staging_path, "movie", "Inception", 2010, "mid_band",
                  candidates_json, run_uid)
    writer.mark_superseded_orphans()

See docs/features/scrape-arbiter/DESIGN.md §4 for the writer contract and
§3 for the table schema.
"""

from __future__ import annotations

import json
import sqlite3
import time
import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from personalscraper.core.app_store import AppStoreUnavailable, connect_for_write
from personalscraper.core.decision_port import ReleasedFolder
from personalscraper.core.sqlite import is_mounted
from personalscraper.indexer.destructive_journal import (
    FAILED_PREFIX,
    INTENT_PREFIX,
    NOTHING_DESTROYED_PREFIX,
    OP_DELETE,
    PARTIAL_PREFIX,
    UNKNOWN_PREFIX,
)
from personalscraper.logger import get_logger

log = get_logger("decision_writer")

#: How long the pipeline's writes wait between two tries, beyond the store's own ``busy_timeout``.
WRITE_RETRY_WAITS_S: Final = (1.0, 3.0)

#: The ``trigger`` of a row the engine settled alone: no review was triggered, the match was clean.
_ENGINE_TRIGGER = "clean_match"

#: How the journal's row of a deletion that did not end begins.
_NOT_COMPLETED = (INTENT_PREFIX, FAILED_PREFIX, PARTIAL_PREFIX, NOTHING_DESTROYED_PREFIX, UNKNOWN_PREFIX)

#: Who removes a library folder to put its medium back: the filing, and what mends one cut short.
_FILING_ACTORS = ("dispatch", "crash-recovery")

#: The trigger of a decision a person filed by hand: only a person answers it.
MANUAL_TRIGGER = "manual"

#: The ``resolution_json.via`` of the engine's own identification, beside ``pick`` / ``search_override``.
_ENGINE_VIA = "auto_match"


class DecisionWriteError(Exception):
    """Raised by the operator-verdict writer methods on an unrecoverable DB error.

    Only :meth:`DecisionWriter.resolve` and :meth:`DecisionWriter.dismiss` raise
    this — the pipeline-path methods stay fail-soft.  Callers (the scrape-resolve
    CLI, the dismiss route) map it to a non-zero exit / 5xx instead of silently
    reporting success (coherence study F05/F29).
    """


class DecisionFolderTaken(DecisionWriteError):
    """A re-open would move a decision onto a folder another decision already holds (``UNIQUE(staging_path)``).

    Raised by :meth:`DecisionWriter.reopen`; nothing was written.
    """


def _volume_mounted(path: Path) -> bool:
    """Say whether the volume a path lives on is mounted, so that its absence from it means « gone ».

    Args:
        path: An absolute path.

    Returns:
        ``False`` for a path under a ``/Volumes/<name>`` that is not mounted; ``True`` otherwise (the
        system disk is always there).
    """
    parts = path.parts
    if len(parts) >= 3 and parts[:2] == ("/", "Volumes"):
        return is_mounted(Path(*parts[:3]))
    return True


def seen_gone(path: Path) -> bool:
    """Whether a folder is seen not to be there; one the disk refuses to say anything of is not.

    Args:
        path: The folder.

    Returns:
        Whether it is.
    """
    try:
        return not path.exists()
    except OSError as exc:
        log.warning("decision_writer.folder_unread", folder=str(path), error=str(exc))
        return False


@dataclass(frozen=True, slots=True)
class SettledRow:
    """A settled decision's columns that :meth:`DecisionWriter.reopen` changes, as they stood before it.

    Attributes:
        status: ``resolved`` or ``dismissed``.
        staging_path: The folder it settled.
        candidates_json: The candidates it offered.
        created_at: When it was filed.
        resolved_at: When it was resolved, if it was.
        settled_by: Who settled it, if recorded.
        resolution_json: Its choice, when the re-open cleared it; ``None`` keeps the row's.
        trigger: Why it was filed, when the re-open changed it; ``None`` keeps the row's.
    """

    status: str
    staging_path: str
    candidates_json: str
    created_at: float
    resolved_at: float | None
    settled_by: str | None
    resolution_json: str | None = None
    trigger: str | None = None


class DecisionWriter:
    """Durable decision writer for the ``scrape_decision`` table.

    Opens a short-lived ``sqlite3`` connection for each method call so that
    a DB failure never affects the pipeline's main loop.  All methods are
    fail-soft — they catch and log exceptions without re-raising.

    Args:
        db_path: Path to the ``app`` store (``app.db``, ``Config.app_db_path``), which holds ``scrape_decision``.
    """

    def __init__(self, db_path: Path) -> None:
        """Store the DB path.

        Args:
            db_path: Path to the ``app`` store (``Config.app_db_path``).
        """
        self._db_path = db_path

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def upsert(
        self,
        staging_path: Path | str,
        media_kind: str,
        extracted_title: str,
        extracted_year: int | None,
        trigger: str,
        candidates_json: str,
        run_uid: str | None,
        reopen: bool = False,
    ) -> int | None:
        """Insert a new pending row or refresh an existing pending row.

        Normalizes *staging_path* to NFC before the upsert.  Uses
        ``INSERT ... ON CONFLICT(staging_path) DO UPDATE ... WHERE
        scrape_decision.status IN ('pending', 'superseded')``:

        * a **pending** row is refreshed (candidates/trigger/run_uid);
        * a **superseded** row is **revived** to ``pending`` (F07 recycle):
          the enqueue only runs for items that were just scanned (their path
          exists), so a folder re-created at a path a previous run superseded
          re-enters the queue instead of being blacklisted forever.  Its
          stale ``resolution_json`` / ``resolved_at`` are cleared and
          ``created_at`` is reset;
        * a **resolved** row the engine settled alone (``settled_by =
          'engine'``, the tunnel path's clean match) is **re-queued** to
          ``pending``: the engine doubting its own match is no operator
          verdict. Its choice stays in ``resolution_json``, read as the kept
          choice the re-opened decision marks among its candidates;
        * a **resolved** or **dismissed** row the operator settled is
          **never** touched — the ``WHERE`` clause ignores the conflict.

        A row back to ``pending`` is settled by no one: ``settled_by`` is
        cleared, on the automatic path as on the operator's re-open.

        Args:
            staging_path: Absolute path to the staging item
                (NFC-normalized internally).
            media_kind: ``'movie'`` or ``'tvshow'``.
            extracted_title: Title guessed from the folder name.
            extracted_year: Year guessed, or ``None`` when unknown.
            trigger: Decision trigger (``'below_threshold'``,
                ``'mid_band'``, or ``'ambiguous'``).
            candidates_json: JSON array of scored
                :class:`DecisionCandidate` objects.
            run_uid: Run identifier that enqueued the row, or ``None``.
            reopen: When ``True`` (the operator's explicit manual enqueue), re-open an
                existing decision of ANY status — including a prior ``'resolved'`` /
                ``'dismissed'`` verdict — to ``'pending'`` with the fresh candidates,
                clearing the stale verdict and resetting ``created_at``. When ``False``
                (default, the pipeline's automatic path), a resolved/dismissed operator
                verdict is never touched (F07); an engine-settled row is re-queued. Lets the
                operator re-resolve a legacy item that was resolved once but is still
                non-identified (no NFO).

        Returns:
            The ``scrape_decision.id`` of the affected row (looked up by
            ``staging_path``), or ``None`` if the write failed. Callers that
            do not need the id may ignore it (existing pipeline behaviour).
        """
        now = time.time()
        normalized = unicodedata.normalize("NFC", str(staging_path))

        def write(conn: sqlite3.Connection) -> int | None:
            settles = _has_settled_by(conn)
            # Common SET list for the ON CONFLICT UPDATE: refresh the candidates /
            # trigger / run_uid, bump updated_at, and re-open to 'pending', settled by no one.
            base_update = (
                "candidates_json = excluded.candidates_json, "
                '"trigger" = excluded."trigger", '
                "run_uid = excluded.run_uid, "
                "updated_at = excluded.updated_at, "
                "status = 'pending', " + ("settled_by = NULL, " if settles else "")
            )
            if reopen:
                # Operator's explicit manual re-resolve: re-open ANY existing decision —
                # including a prior 'resolved'/'dismissed' verdict — with the fresh
                # candidates, clearing the stale verdict and resetting created_at. No
                # WHERE guard: this only ever runs from the manual enqueue path, so an
                # operator verdict is re-opened solely at the operator's request.
                conflict_clause = (
                    "ON CONFLICT(staging_path) DO UPDATE SET " + base_update + "created_at = excluded.created_at, "
                    "resolution_json = NULL, "
                    "resolved_at = NULL"
                )
            else:
                # Automatic (pipeline) path: revive a superseded row (F07) — reset
                # created_at + clear the stale resolution fields — and re-queue a row the
                # engine settled alone, its choice kept in resolution_json; but NEVER touch
                # a resolved/dismissed operator verdict (the WHERE clause ignores it); a
                # pending row keeps its own values.
                conflict_clause = (
                    "ON CONFLICT(staging_path) DO UPDATE SET "
                    + base_update
                    + "created_at = CASE WHEN scrape_decision.status = 'pending' "
                    "THEN scrape_decision.created_at ELSE excluded.created_at END, "
                    "resolution_json = CASE WHEN scrape_decision.status = 'superseded' "
                    "THEN NULL ELSE scrape_decision.resolution_json END, "
                    "resolved_at = CASE WHEN scrape_decision.status = 'pending' "
                    "THEN scrape_decision.resolved_at ELSE NULL END "
                    "WHERE scrape_decision.status IN ('pending', 'superseded') "
                    + (
                        "OR (scrape_decision.status = 'resolved' AND scrape_decision.settled_by = 'engine')"
                        if settles
                        else ""
                    )
                )
            conn.execute(
                "INSERT INTO scrape_decision "
                "(staging_path, media_kind, extracted_title, extracted_year, "
                '"trigger", candidates_json, status, run_uid, created_at, updated_at) '
                "VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?) " + conflict_clause,
                (
                    normalized,
                    media_kind,
                    extracted_title,
                    extracted_year,
                    trigger,
                    candidates_json,
                    run_uid,
                    now,
                    now,
                ),
            )
            conn.commit()
            # Look the row back up by its unique staging_path so the id is
            # returned whether the statement inserted, revived or refreshed it.
            row = conn.execute(
                "SELECT id FROM scrape_decision WHERE staging_path = ?",
                (normalized,),
            ).fetchone()
            return int(row[0]) if row is not None else None

        return self._persistently("upsert", write, staging_path=normalized, trigger=trigger, run_uid=run_uid)

    def mark_superseded_orphans(self) -> None:
        """Mark pending rows whose staging path no longer exists on disk.

        Sets ``status = 'superseded'`` and ``updated_at = now`` for every
        row where ``status = 'pending'`` and the ``staging_path`` does not
        resolve to an existing filesystem entry.

        Run at enqueue time, and every cycle of the supervisor's lift watch, to
        garbage-collect rows for staging items that have been deleted or dispatched
        since the row was created. A folder on a volume that is not mounted is out
        of sight, not gone: its row stays pending.
        """
        try:
            conn = connect_for_write(self._db_path)
            rows = conn.execute("SELECT id, staging_path FROM scrape_decision WHERE status = 'pending'").fetchall()
            now = time.time()
            superseded_ids: list[int] = []
            for row_id, path_str in rows:
                path = Path(path_str)
                if seen_gone(path) and _volume_mounted(path):
                    superseded_ids.append(row_id)
            if superseded_ids:
                placeholders = ",".join("?" for _ in superseded_ids)
                conn.execute(
                    f"UPDATE scrape_decision SET status = 'superseded', updated_at = ? WHERE id IN ({placeholders})",
                    [now, *superseded_ids],
                )
            conn.commit()
        except Exception:
            log.warning(
                "decision_writer.mark_superseded_orphans_failed",
                exc_info=True,
            )
        finally:
            try:
                conn.close()
            except Exception:
                pass

    def release_deleted_folders(self) -> list[int]:
        """Take the library folders of deleted media off the decisions that settled them.

        A medium corrected, then deleted, left its decision on its folder: filed there again, it could be corrected
        no more, every choice refused because « another decision » held the folder. The row stays, with its choice and
        where its folder was (:class:`~personalscraper.core.decision_port.ReleasedFolder`).

        THE JOURNAL IS THE PROOF, never a folder that is not seen: a completed deletion of that very folder, later
        than the decision's last move. A disk away or unreadable proves nothing, and neither does a removal that
        stopped part-way. A superseded decision's folder was already seen gone from a mounted volume. The filing and
        its recovery take a folder away to put the medium back: theirs are not deletions of the medium.

        Returns:
            The decisions whose folder was released; none when the store cannot be read (logged).
        """
        released: list[int] = []
        conn: sqlite3.Connection | None = None
        try:
            conn = connect_for_write(self._db_path)
            conn.execute("BEGIN IMMEDIATE")
            library = {
                unicodedata.normalize("NFC", path)
                for (path,) in conn.execute("SELECT DISTINCT filed_path FROM tunnel WHERE filed_path IS NOT NULL")
            }
            held = [
                (int(decision_id), str(folder), str(status), float(updated_at))
                for decision_id, folder, status, updated_at in conn.execute(
                    "SELECT id, staging_path, status, updated_at FROM scrape_decision WHERE status != 'pending'"
                )
                if folder in library
            ]
            for decision_id, folder, status, updated_at in held:
                if status != "superseded" and not self._deleted_since(conn, folder, updated_at):
                    continue
                conn.execute(
                    "UPDATE scrape_decision SET staging_path = ? WHERE id = ?",
                    (str(ReleasedFolder(decision_id, updated_at, folder)), decision_id),
                )
                released.append(decision_id)
            conn.commit()
        except Exception:
            log.warning("decision_writer.release_deleted_folders_failed", exc_info=True)
            return []
        finally:
            if conn is not None:
                conn.close()
        for decision_id in released:
            log.info("decision_writer.folder_released", decision_id=decision_id)
        return released

    @staticmethod
    def _deleted_since(conn: sqlite3.Connection, folder: str, since: float) -> bool:
        """Say whether the journal holds a completed deletion of a folder since a moment.

        Args:
            conn: The store.
            folder: The folder (NFC).
            since: The moment, epoch seconds.

        Returns:
            Whether it does.
        """
        rows = conn.execute(
            "SELECT detail FROM destructive_op WHERE op = ? AND path IN (?, ?) AND ts >= ? AND actor NOT IN (?, ?)",
            (OP_DELETE, folder, unicodedata.normalize("NFD", folder), since, *_FILING_ACTORS),
        )
        return any(not str(detail or "").startswith(_NOT_COMPLETED) for (detail,) in rows)

    def resolve(
        self,
        decision_id: int,
        provider: str,
        provider_id: int,
        via: str = "pick",
        title: str | None = None,
        former: Mapping[str, object] | None = None,
    ) -> bool:
        """Mark a *pending* decision as resolved with the chosen provider identity.

        Sets ``status = 'resolved'``, stores the resolution details in
        ``resolution_json``, records the resolution timestamp and ``settled_by =
        'operator'`` (K4b, DESIGN § 2.10) — **only when
        the row is still ``pending``** (``WHERE id = ? AND status = 'pending'``),
        so a completed resolve cannot silently overwrite a concurrent dismiss and
        a terminal row is never mutated (F28/F33/F34).

        Args:
            decision_id: Primary key of the ``scrape_decision`` row.
            provider: Metadata provider name (``'tmdb'`` or ``'tvdb'``).
            provider_id: Numeric identifier assigned by the provider.
            via: Resolution method (``'pick'`` for a candidate selection,
                ``'search_override'`` for a manual search override).
            title: The chosen medium's title, kept with the choice when known.
            former: What the person confirmed is moved out of a filed medium's folder
                (``former_files.FormerOrder.told``), kept with the choice until its scrape has done it.

        Returns:
            ``True`` when exactly one pending row was updated; ``False`` when the
            row was not pending (already resolved / dismissed / superseded /
            absent) — the caller decides how to surface a no-op.

        Raises:
            DecisionWriteError: On any DB error — this is fail-loud (F05/F29): a
                resolve that never wrote must not report success.
        """
        now = time.time()
        choice: dict[str, object] = {"provider": provider, "provider_id": provider_id, "via": via}
        choice |= ({} if title is None else {"title": title}) | ({} if former is None else {"former": dict(former)})
        resolution = json.dumps(choice)
        conn: sqlite3.Connection | None = None
        try:
            conn = connect_for_write(self._db_path)
            cur = conn.execute(
                "UPDATE scrape_decision "
                "SET status = 'resolved', resolution_json = ?, resolved_at = ?, updated_at = ?, "
                "settled_by = 'operator' "
                "WHERE id = ? AND status = 'pending'",
                (resolution, now, now, decision_id),
            )
            conn.commit()
            return cur.rowcount == 1
        except Exception as exc:
            log.error(
                "decision_writer.resolve_failed",
                decision_id=decision_id,
                provider=provider,
                provider_id=provider_id,
                via=via,
                exc_info=True,
            )
            raise DecisionWriteError(f"resolve({decision_id}) failed: {exc}") from exc
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass

    def record_engine_match(
        self,
        staging_path: Path | str,
        media_kind: str,
        extracted_title: str,
        extracted_year: int | None,
        candidates_json: str,
        provider: str,
        provider_id: int,
        run_uid: str | None,
    ) -> int | None:
        """Record an identification the engine made alone: a ``resolved`` row settled by ``engine``.

        The tunnel path's clean auto-match (K4b, DESIGN § 2.10, ruling O-3 A) keeps its
        candidates and the identity it chose, so the decisions read says who settled it. The
        batch path never calls it. A pending (but for one a person sent back by hand,
        :data:`MANUAL_TRIGGER`: it waits for their answer) or superseded row of the same folder is settled by
        it, and a row it settled before is settled again (the engine matched the folder anew); a
        row the operator resolved or dismissed is **never** touched (the ``WHERE`` clause ignores
        the conflict). Fail-soft, as the other pipeline-path methods: a DB failure logs a warning
        and returns ``None``.

        Args:
            staging_path: Absolute path to the staging item (NFC-normalized internally).
            media_kind: ``'movie'`` or ``'tvshow'``.
            extracted_title: Title guessed from the folder name.
            extracted_year: Year guessed, or ``None`` when unknown.
            candidates_json: JSON array of scored :class:`DecisionCandidate` objects.
            provider: Metadata provider of the match (``'tmdb'`` or ``'tvdb'``).
            provider_id: Numeric identifier the provider assigned.
            run_uid: Run identifier that matched, or ``None``.

        Returns:
            The ``scrape_decision.id`` of the row the engine settled; ``None`` if the write failed,
            or when an operator's verdict holds the folder (nothing was written: its id would name
            a row the engine did not settle).
        """
        now = time.time()
        normalized = unicodedata.normalize("NFC", str(staging_path))
        resolution = json.dumps({"provider": provider, "provider_id": provider_id, "via": _ENGINE_VIA})

        def write(conn: sqlite3.Connection) -> int | None:
            conn.execute(
                "INSERT INTO scrape_decision "
                "(staging_path, media_kind, extracted_title, extracted_year, "
                '"trigger", candidates_json, status, resolution_json, run_uid, '
                "created_at, updated_at, resolved_at, settled_by) "
                "VALUES (?, ?, ?, ?, ?, ?, 'resolved', ?, ?, ?, ?, ?, 'engine') "
                "ON CONFLICT(staging_path) DO UPDATE SET "
                "candidates_json = excluded.candidates_json, "
                '"trigger" = excluded."trigger", '
                "status = 'resolved', "
                "resolution_json = excluded.resolution_json, "
                "run_uid = excluded.run_uid, "
                "updated_at = excluded.updated_at, "
                "resolved_at = excluded.resolved_at, "
                "settled_by = 'engine' "
                "WHERE scrape_decision.status = 'superseded' "
                "OR (scrape_decision.status = 'pending' AND scrape_decision.\"trigger\" != ?) "
                "OR (scrape_decision.status = 'resolved' AND scrape_decision.settled_by = 'engine')",
                (
                    normalized,
                    media_kind,
                    extracted_title,
                    extracted_year,
                    _ENGINE_TRIGGER,
                    candidates_json,
                    resolution,
                    run_uid,
                    now,
                    now,
                    now,
                    MANUAL_TRIGGER,
                ),
            )
            written = conn.execute("SELECT changes()").fetchone()[0] == 1
            conn.commit()
            if not written:
                log.info("decision_writer.engine_match_kept_operator_verdict", staging_path=normalized)
                return None
            row = conn.execute("SELECT id FROM scrape_decision WHERE staging_path = ?", (normalized,)).fetchone()
            return int(row[0]) if row is not None else None

        return self._persistently(
            "record_engine_match",
            write,
            staging_path=normalized,
            provider=provider,
            provider_id=provider_id,
            run_uid=run_uid,
        )

    def dismiss(self, decision_id: int) -> bool:
        """Mark a *pending* decision as dismissed (manual or MediaElch path).

        Sets ``status = 'dismissed'``, ``updated_at = now`` and ``settled_by =
        'operator'`` (leaving a folder as it is is the operator's verdict, K4b
        DESIGN § 2.10) **only when the row is still ``pending``** — a resolved row keeps its resolution record,
        and a dismiss racing an in-flight resolve cannot silently erase the
        operator's verdict (F28/F33).

        Args:
            decision_id: Primary key of the ``scrape_decision`` row.

        Returns:
            ``True`` when exactly one pending row was updated; ``False`` when the
            row was not pending.

        Raises:
            DecisionWriteError: On any DB error (fail-loud, F29).
        """
        now = time.time()
        conn: sqlite3.Connection | None = None
        try:
            conn = connect_for_write(self._db_path)
            settled_by = ", settled_by = 'operator' " if _has_settled_by(conn) else " "
            cur = conn.execute(
                "UPDATE scrape_decision SET status = 'dismissed', updated_at = ?"
                + settled_by
                + "WHERE id = ? AND status = 'pending'",
                (now, decision_id),
            )
            conn.commit()
            return cur.rowcount == 1
        except Exception as exc:
            log.error(
                "decision_writer.dismiss_failed",
                decision_id=decision_id,
                exc_info=True,
            )
            raise DecisionWriteError(f"dismiss({decision_id}) failed: {exc}") from exc
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass

    def former_done(self, decision_id: int) -> bool:
        """Forget what a choice had moved out of its folder: its scrape has done it, and no later one does it again.

        Args:
            decision_id: Primary key of the ``scrape_decision`` row.

        Returns:
            Whether a row was updated.

        Raises:
            DecisionWriteError: On any DB error.
        """
        return self._verdict(
            "former_done",
            decision_id,
            "UPDATE scrape_decision SET resolution_json = json_remove(resolution_json, '$.former') "
            "WHERE id = ? AND json_extract(resolution_json, '$.former') IS NOT NULL",
            (decision_id,),
        )

    def reopen(self, decision_id: int, candidates_json: str, staging_path: Path | str | None = None) -> bool:
        """Re-open a *settled* decision for arbitration: « Corriger » (K4b DESIGN § 2.10, ruling O-11 A).

        A ``resolved`` or ``dismissed`` row goes back to ``pending`` with the fresh candidates, its
        ``created_at`` reset, ``resolved_at`` and ``settled_by`` cleared. Its ``resolution_json`` is
        KEPT: on a pending row it is the choice the decision kept, which its candidates mark
        (``PendingDecision.kept``) — what :meth:`upsert` ``reopen=True`` clears. A medium already
        filed is corrected on its library folder: *staging_path* moves the row there, so the tunnel
        opened on that folder finds it.

        Args:
            decision_id: Primary key of the ``scrape_decision`` row.
            candidates_json: The fresh candidates, a JSON array of :class:`DecisionCandidate`.
            staging_path: The folder the row is moved to (NFC-normalized); ``None`` keeps its own.

        Returns:
            ``True`` when the settled row was re-opened; ``False`` when it was not settled (pending,
            superseded or absent).

        Raises:
            DecisionFolderTaken: Another row holds *staging_path*; nothing was written.
            DecisionWriteError: On any other DB error — this is an operator's act, fail-loud (F05/F29).
        """
        now = time.time()
        folder = None if staging_path is None else unicodedata.normalize("NFC", str(staging_path))
        return self._verdict(
            "reopen",
            decision_id,
            "UPDATE scrape_decision SET status = 'pending', candidates_json = ?, "
            "staging_path = COALESCE(?, staging_path), created_at = ?, updated_at = ?, "
            "resolved_at = NULL, settled_by = NULL "
            "WHERE id = ? AND status IN ('resolved', 'dismissed')",
            (candidates_json, folder, now, now, decision_id),
        )

    def undo_reopen(self, decision_id: int, settled: SettledRow) -> bool:
        """Put a re-opened decision back as it stood before :meth:`reopen`: the correction did not happen.

        « Corriger » writes the decision first, then moves the tunnels; a tunnel move refused after the
        write (the tunnel began to run meanwhile) gives the row back its settled state, its folder and
        its candidates, so nothing is left re-opened that no tunnel will settle.

        Args:
            decision_id: Primary key of the ``scrape_decision`` row.
            settled: The row's columns before the re-open.

        Returns:
            ``True`` when the row was put back; ``False`` when it is no longer pending (an act came
            between).

        Raises:
            DecisionWriteError: On any DB error (fail-loud, F29).
        """
        return self._verdict(
            "undo_reopen",
            decision_id,
            "UPDATE scrape_decision SET status = ?, candidates_json = ?, staging_path = ?, created_at = ?, "
            "updated_at = ?, resolved_at = ?, settled_by = ?, resolution_json = COALESCE(?, resolution_json), "
            '"trigger" = COALESCE(?, "trigger") WHERE id = ? AND status = \'pending\'',
            (
                settled.status,
                settled.candidates_json,
                unicodedata.normalize("NFC", settled.staging_path),
                settled.created_at,
                time.time(),
                settled.resolved_at,
                settled.settled_by,
                settled.resolution_json,
                settled.trigger,
                decision_id,
            ),
        )

    def take_back(self, decision_id: int) -> bool:
        """Give a re-opened decision the choice it kept again: nothing was corrected.

        A filed medium's « Corriger » once re-opened its decision before any choice was made. Left so, or
        dismissed so, the medium stays filed under the identity the row still holds.

        Args:
            decision_id: Primary key of the ``scrape_decision`` row.

        Returns:
            ``True`` when the row is resolved again; ``False`` when it is neither pending nor dismissed, or
            kept no choice.

        Raises:
            DecisionWriteError: On any DB error (fail-loud, F29).
        """
        now = time.time()
        return self._verdict(
            "take_back",
            decision_id,
            "UPDATE scrape_decision SET status = 'resolved', resolved_at = ?, updated_at = ?, "
            "settled_by = CASE json_extract(resolution_json, '$.via') WHEN 'auto_match' THEN 'engine' "
            "ELSE 'operator' END "
            "WHERE id = ? AND status IN ('pending', 'dismissed') AND resolution_json IS NOT NULL",
            (now, now, decision_id),
        )

    def unresolve(self, decision_id: int) -> bool:
        """Undo an operator's resolve: the decision waits again with the candidates it offered (O-14 A).

        « Remettre en attente »: a row the OPERATOR resolved goes back to ``pending``, its resolution,
        ``resolved_at`` and ``settled_by`` cleared — nothing of the undone choice is kept. A row the
        engine settled was resolved by no one's hand, and is refused like any row not resolved.

        Args:
            decision_id: Primary key of the ``scrape_decision`` row.

        Returns:
            ``True`` when the operator's resolve was undone; ``False`` when the row is not one an
            operator resolved.

        Raises:
            DecisionWriteError: On any DB error (fail-loud, F29).
        """
        now = time.time()
        return self._verdict(
            "unresolve",
            decision_id,
            "UPDATE scrape_decision SET status = 'pending', resolution_json = NULL, resolved_at = NULL, "
            "settled_by = NULL, updated_at = ? "
            "WHERE id = ? AND status = 'resolved' AND (settled_by = 'operator' OR settled_by IS NULL)",
            (now, decision_id),
        )

    def follow(self, old_path: Path | str, new_path: Path | str) -> None:
        """Move a folder's decision with the folder, which its scrape renamed (the tunnel path only).

        The tunnel's scrape renames the folder it settles (« Title (Year) »), and the tunnel then
        carries the new path: moved there, its decision is found again by the folder the tunnel holds
        (a « Corriger » of the filed medium finds the folder it was filed into). A settled row already
        at the new path named a medium that left it (a later release renamed to the same folder): the
        moving decision replaces it. A pending row there awaits that folder's own medium: it keeps its
        place, the moving decision stays where it was, and the skip is logged. Fail-soft, as the
        pipeline-path methods: a failure logs a warning.

        Args:
            old_path: The folder before the scrape (NFC-normalized internally).
            new_path: The folder after it.
        """
        old = unicodedata.normalize("NFC", str(old_path))
        new = unicodedata.normalize("NFC", str(new_path))
        if old == new:
            return

        def write(conn: sqlite3.Connection) -> None:
            conn.execute("BEGIN IMMEDIATE")
            moving = conn.execute("SELECT id FROM scrape_decision WHERE staging_path = ?", (old,)).fetchone()
            held = conn.execute("SELECT id, status FROM scrape_decision WHERE staging_path = ?", (new,)).fetchone()
            if moving is not None and held is not None and held[1] == "pending":
                # The new folder awaits its own decision: it is the one its tunnel's scrape reads.
                log.warning(
                    "decision_writer.follow_skipped", old_path=old, new_path=new, kept=moving[0], holder=held[0]
                )
            elif moving is not None:
                if held is not None:
                    # A settled decision of a medium that left this folder: the one moving there replaces it.
                    conn.execute("DELETE FROM scrape_decision WHERE id = ?", (held[0],))
                    log.info("decision_writer.follow_replaced", new_path=new, replaced=held[0], by=moving[0])
                conn.execute(
                    "UPDATE scrape_decision SET staging_path = ?, updated_at = ? WHERE id = ?",
                    (new, time.time(), moving[0]),
                )
            conn.commit()

        self._persistently("follow", write, old_path=old, new_path=new)

    def _persistently[T](self, act: str, write: Callable[[sqlite3.Connection], T], **said: object) -> T | None:
        """Run one write of the pipeline's path, tried again while the store refuses it.

        A store busy beyond its own wait is free a moment later: without another try, a medium waited for a
        question nobody was asked. What still fails is an error line, which the health check pushes, and the
        caller is told by ``None``.

        Args:
            act: The act's name, for the log.
            write: The write, on an open connection of its own; run whole again at each try.
            **said: What the error line names.

        Returns:
            What it answered, or ``None`` when no try could write it.
        """
        for wait in (*WRITE_RETRY_WAITS_S, None):
            conn: sqlite3.Connection | None = None
            try:
                conn = connect_for_write(self._db_path)
                return write(conn)
            except Exception as exc:  # noqa: BLE001 — fail-soft: said below, once the tries are spent
                if wait is None or not isinstance(exc, (sqlite3.OperationalError, AppStoreUnavailable)):
                    log.error(f"decision_writer.{act}_failed", exc_info=True, **said)
                    return None
                log.info("decision_writer.tried_again", act=act, error=str(exc))
            finally:
                if conn is not None:
                    conn.close()
            time.sleep(wait)
        return None  # pragma: no cover - the last try returned above

    def _verdict(self, act: str, decision_id: int, sql: str, params: tuple[object, ...]) -> bool:
        """Run one operator's state transition on one row, fail-loud.

        Args:
            act: The act's name, for the log and the error.
            decision_id: The row.
            sql: The guarded ``UPDATE``.
            params: Its parameters.

        Returns:
            ``True`` when exactly one row was updated.

        Raises:
            DecisionWriteError: On any DB error.
        """
        conn: sqlite3.Connection | None = None
        try:
            conn = connect_for_write(self._db_path)
            cur = conn.execute(sql, params)
            conn.commit()
            return cur.rowcount == 1
        except sqlite3.IntegrityError as exc:
            log.warning(f"decision_writer.{act}_folder_taken", decision_id=decision_id)
            raise DecisionFolderTaken(f"{act}({decision_id}): its folder is another decision's") from exc
        except Exception as exc:
            log.error(f"decision_writer.{act}_failed", decision_id=decision_id, exc_info=True)
            raise DecisionWriteError(f"{act}({decision_id}) failed: {exc}") from exc
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass


def _has_settled_by(conn: sqlite3.Connection) -> bool:
    """Whether the store has ``scrape_decision.settled_by`` (migration 018).

    v0's paths (the batch upsert, the dismiss) also run on a store built before 018, as v0's own
    suites build it: there they write what they wrote before 018 and leave ``settled_by`` alone.

    Args:
        conn: An open connection to the store.

    Returns:
        Whether the column exists.
    """
    return any(row[1] == "settled_by" for row in conn.execute("PRAGMA table_info(scrape_decision)"))
