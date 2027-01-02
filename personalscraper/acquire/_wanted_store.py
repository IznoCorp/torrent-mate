"""``wanted`` table sub-store (queue of episodes/movies to acquire).

Lives in its own module (not in ``store.py``) to keep the concrete store under
the 1000-line module-size hard ceiling — same pattern as ``_watch_store.py``.
Reads are lock-free (WAL); writes use ``BEGIN IMMEDIATE`` via the shared
``_write_tx`` context manager injected by :mod:`personalscraper.acquire.store`.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager
from typing import Any

from personalscraper.acquire._set_aside_store import COVERED_BY_A_MARK
from personalscraper.acquire._store_rows import (
    _media_ref_to_json,
    _row_to_wanted,
    decode_tried_entries,
    decode_tried_hashes,
    holds_removed_mark,
    removed_mark,
)
from personalscraper.acquire.cadence import OUTAGE_OUTCOMES
from personalscraper.acquire.desired import HIGHER_AFTER
from personalscraper.acquire.domain import (
    HOLD_REASONS,
    OPEN_WANTED_STATUSES,
    TORRENT_GONE,
    SeasonReason,
    WantedItem,
    WantedKind,
    WantedStatus,
)
from personalscraper.acquire.refusals import SearchRefusals, with_kept_pick
from personalscraper.logger import get_logger

log = get_logger("acquire.wanted_store")

#: The hold reasons as the SQL guards bind them (see ``claim_for_grab``, ``record_grab_failure``).
_HOLD = tuple(sorted(HOLD_REASONS))
#: Their placeholders, one per reason: the only text interpolated into a guard.
_HOLD_MARKS = ", ".join("?" for _ in _HOLD)

#: A row v0 left open that holds a release and moves here is v1's from then on: ``carried`` says that v0 ended it.
_CLOSED_HERE = "carried = CASE WHEN grabbed_hash IS NULL THEN carried ELSE 0 END"

#: What :meth:`_WantedSubStore.requeue_for_reswitch` writes over, which its undo puts back.
_RESWITCHED_COLUMNS = (
    "status",
    "grabbed_hash",
    "tried_hashes_json",
    "enqueued_at",
    "attempts",
    "last_search_at",
    "last_search_outcome",
    "last_search_found",
    "last_search_refusals_json",
    "outage_streak",
    "asked_at",
)

#: An episode absorbed by a season row that is open no more, or gone: the ask it points at has ended.
_ABSORBED_BY_NO_OPEN_SEASON = (
    "wanted.status = 'absorbed' AND NOT EXISTS (SELECT 1 FROM wanted season WHERE season.id = wanted.absorbed_by "
    f"AND season.status IN ({', '.join(repr(status) for status in sorted(OPEN_WANTED_STATUSES))}))"
)


class _WantedSubStore:
    """Writer + reader for the ``wanted`` table."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        write_tx: Callable[[sqlite3.Connection], AbstractContextManager[None]],
    ) -> None:
        """Initialise with the shared connection and write-tx context manager.

        Args:
            conn: Shared :class:`sqlite3.Connection` to ``acquire.db``.
            write_tx: The ``_write_tx`` context manager from
                :mod:`personalscraper.acquire.store` (BEGIN IMMEDIATE
                serialisation), passed as a callable to avoid a circular
                import.
        """
        self._conn = conn
        self._write_tx = write_tx
        # What :meth:`reading_once` holds while one answer is built; ``None`` otherwise, and every call asks the table.
        self._held_rows: dict[tuple[int, str], list[WantedItem]] | None = None
        self._held_ids: dict[tuple[str, ...], frozenset[int]] = {}

    @contextmanager
    def reading_once(self) -> Iterator[None]:
        """Read every follow's rows once, for an answer that asks them follow by follow and writes nothing.

        Inside the block :meth:`list_for_followed` answers from that one read, and :meth:`ids_with_grab_reason` asks
        the table once for each list of reasons. Nothing is kept once the block ends.

        Yields:
            Nothing.
        """
        self._conn.row_factory = sqlite3.Row
        rows = self._conn.execute(
            """
            SELECT id, followed_id, media_ref_json, kind, season, episode,
                   status, criteria_json, enqueued_at, last_search_at, attempts,
                   grabbed_hash, last_search_outcome, last_search_found, last_search_refusals_json,
                   outage_streak, carried,
                   absorbed_by, trigger
            FROM wanted
            WHERE followed_id IS NOT NULL
            ORDER BY id
            """
        ).fetchall()
        held: dict[tuple[int, str], list[WantedItem]] = {}
        for row in rows:
            held.setdefault((int(row["followed_id"]), str(row["kind"])), []).append(_row_to_wanted(row))
        self._held_rows, self._held_ids = held, {}
        try:
            yield
        finally:
            self._held_rows, self._held_ids = None, {}

    def add(self, item: WantedItem) -> int:
        """Insert a :class:`WantedItem` row and return its rowid.

        Args:
            item: The :class:`WantedItem` to persist.

        Returns:
            The rowid of the newly inserted row.
        """
        with self._write_tx(self._conn):
            cur = self._conn.execute(
                """
                INSERT INTO wanted
                  (followed_id, media_ref_json, kind, season, episode,
                   status, criteria_json, enqueued_at, last_search_at, attempts,
                   last_search_outcome, last_search_found, absorbed_by, trigger, outage_streak, carried)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    item.followed_id,
                    _media_ref_to_json(item.media_ref),
                    item.kind,
                    item.season,
                    item.episode,
                    item.status,
                    item.criteria_json,
                    item.enqueued_at,
                    item.last_search_at,
                    item.attempts,
                    item.last_search_outcome,
                    item.last_search_found,
                    item.absorbed_by,
                    item.trigger,
                    item.outage_streak,
                    int(item.carried),
                ),
            )
            row_id = cur.lastrowid
            if item.season_reason is not None:
                # Apart: a store a carry-over left at an earlier schema is written before it takes the column.
                self._conn.execute(
                    "UPDATE wanted SET season_reason_json = ? WHERE id = ?", (item.season_reason.to_json(), row_id)
                )
        assert row_id is not None  # INSERT always sets lastrowid
        return row_id

    def get(self, wanted_id: int) -> WantedItem | None:
        """Return the :class:`WantedItem` for *wanted_id*, or ``None``.

        Args:
            wanted_id: Rowid of the ``wanted`` row.

        Returns:
            The :class:`WantedItem` if present, else ``None``.
        """
        self._conn.row_factory = sqlite3.Row
        row = self._conn.execute(
            """
            SELECT id, followed_id, media_ref_json, kind, season, episode,
                   status, criteria_json, enqueued_at, last_search_at, attempts,
                   grabbed_hash, last_search_outcome, last_search_found, last_search_refusals_json,
                   outage_streak, carried,
                   tried_hashes_json, absorbed_by, trigger, season_reason_json
            FROM wanted WHERE id = ?
            """,
            (wanted_id,),
        ).fetchone()
        return _row_to_wanted(row) if row is not None else None

    def set_status(self, wanted_id: int, status: WantedStatus) -> None:
        """Transition the ``status`` column of a ``wanted`` row.

        Args:
            wanted_id: Rowid of the ``wanted`` row.
            status: Target status (one of the CHECK-constrained enum values).
        """
        with self._write_tx(self._conn):
            self._conn.execute(
                f"UPDATE wanted SET status = ?, {_CLOSED_HERE} WHERE id = ?",  # noqa: S608 — module constant
                (status, wanted_id),
            )

    def set_status_from(self, wanted_id: int, status: WantedStatus, *, expected: WantedStatus) -> bool:
        """Transition a ``wanted`` row's ``status`` only while it still holds *expected*.

        For a writer that claimed the row and wrote nothing for a while (the search pass over its
        tracker I/O): another writer may have closed it meanwhile, and its status stands.

        Args:
            wanted_id: Rowid of the ``wanted`` row.
            status: Target status (one of the CHECK-constrained enum values).
            expected: The status the caller claimed the row in.

        Returns:
            Whether the row was written; ``False`` when it no longer holds *expected* (or is gone).
        """
        with self._write_tx(self._conn):
            cur = self._conn.execute(
                f"UPDATE wanted SET status = ?, {_CLOSED_HERE} WHERE id = ? AND status = ?",  # noqa: S608 — constant
                (status, wanted_id, expected),
            )
            return cur.rowcount == 1

    def _list_wanted_by_status(self, status: str | tuple[str, ...], order_by: str) -> list[WantedItem]:
        """Return ``wanted`` rows with *status*, ordered by *order_by*.

        Args:
            status: ``wanted.status`` to match, or those to match (bound parameters — no injection).
            order_by: Trusted ORDER BY clause (internal literal — never user input).

        Returns:
            A list of :class:`WantedItem`, possibly empty.
        """
        self._conn.row_factory = sqlite3.Row
        held = (status,) if isinstance(status, str) else status
        rows = self._conn.execute(
            "SELECT id, followed_id, media_ref_json, kind, season, episode, "
            "status, criteria_json, enqueued_at, last_search_at, attempts, grabbed_hash, "
            "last_search_outcome, last_search_found, last_search_refusals_json, outage_streak, carried, "
            "tried_hashes_json, absorbed_by, "
            "trigger, season_reason_json "
            # Only placeholders and an internal literal are interpolated.
            f"FROM wanted WHERE status IN ({', '.join('?' * len(held))}) ORDER BY {order_by}",  # noqa: S608
            held,
        ).fetchall()
        return [_row_to_wanted(r) for r in rows]

    def list_at(self, *statuses: WantedStatus) -> list[WantedItem]:
        """Return the ``wanted`` rows holding any of *statuses*, read at one instant.

        ONE STATEMENT: a row that moves from one status to another between two of them is in neither, and a season
        being taken left every screen for the time of an answer (preprod, 2026-12-31).

        Args:
            *statuses: The statuses.

        Returns:
            The rows ordered by id.
        """
        return self._list_wanted_by_status(statuses, "id")

    def list_pending(self) -> list[WantedItem]:
        """Return all ``wanted`` rows with ``status='pending'`` (idx_wanted_pending path)."""
        return self._list_wanted_by_status("pending", "id")

    def list_grabbed(self) -> list[WantedItem]:
        """Return all ``wanted`` rows with ``status='grabbed'`` (downloads read-model, A4)."""
        return self._list_wanted_by_status("grabbed", "last_search_at DESC, id")

    def list_fallback_episodes(self) -> list[WantedItem]:
        """Return all ``wanted`` rows with ``status='fallback_episodes'`` (a season whose pack fell short).

        The row is closed, but the pack it grabbed may still be in the client: the queue lists the
        ones holding a torrent (row 588).

        Returns:
            The rows ordered by id.
        """
        return self._list_wanted_by_status("fallback_episodes", "id")

    def list_higher_after(self) -> list[WantedItem]:
        """Return the closed wants whose film is to be asked again above the copy they filed.

        Returns:
            The ``done`` rows whose criteria carry :data:`~personalscraper.acquire.desired.HIGHER_AFTER`, by id.
        """
        rows = self._conn.execute(
            "SELECT id FROM wanted WHERE status = 'done' AND json_extract(criteria_json, '$.' || ?) = 1 ORDER BY id",
            (HIGHER_AFTER,),
        ).fetchall()
        return [found for row in rows if (found := self.get(int(row[0]))) is not None]

    def list_searching(self) -> list[WantedItem]:
        """Return all ``wanted`` rows with ``status='searching'`` (reconciliation input).

        Unlike :meth:`list_stale_searching` this applies NO age threshold: the
        reconciliation sweep judges a row on library ownership and torrent-client
        truth, not on how long it has been claimed. It exists because a row can
        legitimately sit at 'searching' while holding a ``grabbed_hash`` — the
        §11(d) crash window between ``mark_grabbed`` and the next status write.
        :meth:`reclaim_stale_searching` refuses to revert that row (it would
        re-grab a torrent already added), so reconciliation is the ONLY path that
        can close it and it has to be able to see it.

        Returns:
            The 'searching' rows ordered by id (FIFO, like the other queues).
        """
        return self._list_wanted_by_status("searching", "id")

    def claim_for_search(self, wanted_id: int, now: int) -> bool:
        """Atomically claim a pending item for searching.

        Runs one ``UPDATE … WHERE id=? AND status='pending'`` inside a single
        ``BEGIN IMMEDIATE`` transaction — the SINGLE serialisation point for
        concurrent grabbers (closes the TOCTOU race that ``get``-then-``set``
        left open). Stamps ``attempts + 1`` and ``last_search_at = now``
        atomically. Returns ``True`` iff this call won the claim
        (``cur.rowcount == 1``); a concurrent loser (or an already-claimed /
        non-pending row) gets ``False`` and must skip.

        Args:
            wanted_id: Rowid of the ``wanted`` row.
            now: Unix epoch seconds (stamps ``last_search_at``).

        A row whose episode a person set aside (``episode_set_aside``, migration 052) is never claimed:
        it is not searched again until « Reprendre » lifts the mark.

        Returns:
            ``True`` if this caller won the claim; ``False`` otherwise.
        """
        with self._write_tx(self._conn):
            cur = self._conn.execute(
                f"""
                UPDATE wanted
                SET status = 'searching',
                    attempts = attempts + 1,
                    last_search_at = ?
                WHERE id = ? AND status = 'pending' AND NOT {COVERED_BY_A_MARK}
                """,  # noqa: S608 — a constant predicate, no value interpolated
                (now, wanted_id),
            )
            return cur.rowcount == 1

    def refund_search_attempt(self, wanted_id: int) -> bool:
        """Give back the attempt consumed by a claim whose search never concluded.

        :meth:`claim_for_search` stamps ``attempts + 1`` atomically with the transition
        to 'searching', i.e. BEFORE the verdict is known. A search that ends on a
        tracker outage must not count toward the starvation-escalation threshold, so
        the attempt is refunded explicitly here rather than conditionally skipped at
        claim time (which would reopen the TOCTOU race the atomic claim closed).

        Clamped at zero: a refund never drives ``attempts`` negative, whatever the
        interleaving.

        Args:
            wanted_id: Rowid of the ``wanted`` row.

        Returns:
            ``True`` if the row existed and was updated; ``False`` otherwise.
        """
        with self._write_tx(self._conn):
            cur = self._conn.execute(
                """
                UPDATE wanted
                SET attempts = MAX(attempts - 1, 0)
                WHERE id = ?
                """,
                (wanted_id,),
            )
            return cur.rowcount == 1

    def claim_for_grab(self, wanted_id: int, now: int) -> bool:
        """Atomically claim an AVAILABLE item for grabbing.

        Mirrors :meth:`claim_for_search` exactly, one guard apart: the ``WHERE``
        matches ``status='available'`` instead of ``'pending'``. That is what
        keeps the two passes from stealing each other's rows — the search pass
        only ever claims a queued item, the grab pass only ever claims an item a
        search already concluded takeable. One ``UPDATE`` inside a single
        ``BEGIN IMMEDIATE`` transaction is the SINGLE serialisation point for
        concurrent grabbers; ``last_search_at = now`` is stamped atomically.
        ``attempts`` is NOT touched: it counts the SEARCHES that concluded (the one
        figure the season escalation reads), and a grab claim is no search pass.

        The claim also CLEARS the previous attempt's failure columns: a new
        attempt supersedes the old verdict, and this one will write its own.
        Without it a stale « Récupération en échec » from a past cycle would
        keep describing a row the pass is re-trying right now.

        Args:
            wanted_id: Rowid of the ``wanted`` row.
            now: Unix epoch seconds (stamps ``last_search_at``).

        A row whose episode a person set aside (``episode_set_aside``, migration 052) is never claimed:
        nothing is grabbed for it until « Reprendre » lifts the mark.

        Returns:
            ``True`` if this caller won the claim; ``False`` otherwise (a
            concurrent winner, a row that is no longer 'available', or one a mark covers).
        """
        with self._write_tx(self._conn):
            cur = self._conn.execute(
                f"""
                UPDATE wanted
                SET status = 'searching',
                    last_search_at = ?,
                    last_grab_reason = CASE WHEN last_grab_reason IN ({_HOLD_MARKS}) THEN last_grab_reason END,
                    last_grab_at = CASE WHEN last_grab_reason IN ({_HOLD_MARKS}) THEN last_grab_at END
                WHERE id = ? AND status = 'available' AND NOT {COVERED_BY_A_MARK}
                """,  # noqa: S608 — only placeholders and a constant predicate are interpolated
                (now, *_HOLD, *_HOLD, wanted_id),
            )
            return cur.rowcount == 1

    def reclaim_stale_searching(self, wanted_id: int, older_than: int) -> bool:
        """Atomically recover ONE stale 'searching' row back to 'pending'.

        Mirrors :meth:`claim_for_search`'s shape — a single rowcount-gated
        ``UPDATE`` inside one ``BEGIN IMMEDIATE`` transaction — because the
        recovery has exactly the same TOCTOU exposure the claim had. The
        previous get-then-set form read ``status`` from a row listed at the top
        of the pass and blindly wrote ``'pending'`` seconds later: by then the
        row could already have been grabbed by a concurrent runner, and the
        write silently reverted a COMPLETED grab (dropping its ``grabbed``
        status) or handed the same item to two passes at once.

        The ``grabbed_hash IS NULL`` guard is the second half of that safety:
        a 'searching' row that already carries a hash is the §11(d) crash
        window (``mark_grabbed`` persisted the hash, the process died before the
        next write). Such a row is NEVER reverted — reverting it would re-grab
        an already-added torrent. It belongs to the reconciliation path
        (:meth:`mark_done`), which closes it on the
        dispatch correlation.

        Args:
            wanted_id: Rowid of the ``wanted`` row.
            older_than: Unix epoch seconds threshold (exclusive) — the row only
                recovers when ``last_search_at`` predates it, the SAME staleness
                predicate :meth:`list_stale_searching` applies.

        Returns:
            ``True`` iff this call recovered the row; ``False`` when it is no
            longer a hash-less stale 'searching' row (concurrent winner, a
            completed grab, or a fresher claim).
        """
        with self._write_tx(self._conn):
            cur = self._conn.execute(
                """
                UPDATE wanted
                SET status = 'pending'
                WHERE id = ?
                  AND status = 'searching'
                  AND last_search_at < ?
                  AND grabbed_hash IS NULL
                """,
                (wanted_id, older_than),
            )
            return cur.rowcount == 1

    def release_cut_claims(
        self, claimed_since: int, *, followed_id: int | None, excluded_follows: Collection[int] = ()
    ) -> int:
        """Give back to ``pending`` the rows a pass that died was holding, in one ``UPDATE``.

        A row carrying a hash is never touched: a torrent may have been added for it, which the
        reconciliation settles (:meth:`reclaim_stale_searching` says why). The search date the claim stamped is
        emptied, so the next pass takes the row (a verdict kept from an earlier search still says it was
        searched), and the attempt a search claim counted is given back. A row whose last verdict is
        ``available`` was claimed by a grab, which counts none.

        Args:
            claimed_since: Only the rows claimed at or after this epoch second.
            followed_id: Only this follow's rows; ``None`` for any follow.
            excluded_follows: Follows another live pass searches, whose rows it may hold.

        Returns:
            How many rows were given back.
        """
        where = ["status = 'searching'", "grabbed_hash IS NULL", "last_search_at >= ?"]
        values: list[int] = [claimed_since]
        if followed_id is not None:
            where.append("followed_id = ?")
            values.append(followed_id)
        if excluded_follows:
            where.append(f"followed_id NOT IN ({', '.join('?' * len(excluded_follows))})")
            values.extend(excluded_follows)
        with self._write_tx(self._conn):
            cur = self._conn.execute(
                "UPDATE wanted SET status = 'pending', last_search_at = NULL, "
                "attempts = CASE WHEN last_search_outcome = 'available' THEN attempts ELSE MAX(attempts - 1, 0) END "
                f"WHERE {' AND '.join(where)}",  # noqa: S608 — constant predicates and placeholders
                values,
            )
            return cur.rowcount

    def record_grab_intent(self, wanted_id: int, info_hash: str) -> bool:
        """Reserve the chosen hash on a claimed row BEFORE the torrent is added (D2).

        The first half of the two-phase claim that closes the ``add()`` →
        ``mark_grabbed`` window. The row keeps ``status='searching'``: this is an
        *intention*, not a grab. If the process dies right after the add, the
        hash is already on the row, so the recovery is a REPLAY (confirm the
        torrent the client holds, record its seed obligation) instead of a fresh
        search that could add a second torrent for the same item.

        Guarded exactly like the claims — one rowcount-gated ``UPDATE`` inside a
        single ``BEGIN IMMEDIATE`` transaction:

        * ``status = 'searching'`` — only the runner holding the claim may write
          an intent;
        * ``grabbed_hash IS NULL`` — a row already carrying an intent belongs to
          the add that reserved it; a second writer must not clobber it (that
          would strand the first torrent with no row pointing at it).

        Args:
            wanted_id: Rowid of the ``wanted`` row.
            info_hash: Info-hash of the release the grab is about to add.

        Returns:
            ``True`` iff this call reserved the row.
        """
        with self._write_tx(self._conn):
            cur = self._conn.execute(
                """
                UPDATE wanted
                SET grabbed_hash = ?
                WHERE id = ?
                  AND status = 'searching'
                  AND grabbed_hash IS NULL
                """,
                (info_hash, wanted_id),
            )
            return cur.rowcount == 1

    def confirm_grab_intent(self, wanted_id: int, info_hash: str) -> bool:
        """Confirm an intent row whose torrent the client really holds (D2).

        The recovery counterpart of :meth:`record_grab_intent`: a 'searching' row
        carrying a hash that the torrent client still knows means the ``add()``
        DID land and only the status write was lost. This promotes it to
        'grabbed' — a replay of the decision already taken, never a new one.

        Guarded on ``status='searching'`` AND ``grabbed_hash IS NOT NULL`` so it
        is idempotent (a second sweep returns ``False``) and can never invent a
        grab for a row that holds no intent — that row is the stale sweep's.

        Args:
            wanted_id: Rowid of the ``wanted`` row.
            info_hash: The confirmed info-hash (the client's value wins, so a
                case difference or a client-side normalisation is persisted).

        Returns:
            ``True`` iff this call confirmed the row.
        """
        with self._write_tx(self._conn):
            cur = self._conn.execute(
                """
                UPDATE wanted
                SET status = 'grabbed', grabbed_hash = ?, carried = 0
                WHERE id = ?
                  AND status = 'searching'
                  AND grabbed_hash IS NOT NULL
                """,
                (info_hash, wanted_id),
            )
            return cur.rowcount == 1

    def clear_grab_intent(self, wanted_id: int) -> bool:
        """Release the reserved hash of a grab that never reached the client (D2).

        The counterpart of :meth:`record_grab_intent`, for the ordinary failure
        path rather than the crash path: ``resolve_source`` succeeded, the hash
        was reserved, and then ``add()`` returned a FAILURE. Nothing was handed
        to the torrent client, so the reservation must be given back.

        Left in place, that hash makes the row unreachable to every actor:
        :meth:`reclaim_stale_searching` refuses a hash-carrying row, the grab
        pass's hash guard short-circuits any re-claim, and the search pass only
        walks 'pending'. The pre-claim gate then returns ``"skipped"`` BEFORE it
        ever reaches the cutoff check, so the row is not even aged out — it
        stops moving entirely, and the only actor left able to free it is
        ``reconcile_wanted`` with a REACHABLE torrent client, i.e. exactly what
        is missing when the add failed because the client was down.

        Guarded on ``status = 'searching'`` — the row must still be the claim
        this runner holds. That guard is what makes it impossible to disarm a
        CONFIRMED grab: once :meth:`mark_grabbed` (or
        :meth:`confirm_grab_intent`) promoted the row to 'grabbed', its hash
        points at a live torrent and this call becomes a no-op ``False``.
        Idempotent for the same reason plus ``grabbed_hash IS NOT NULL``.

        Args:
            wanted_id: Rowid of the claimed ``wanted`` row.

        Returns:
            ``True`` iff this call released a reserved hash.
        """
        with self._write_tx(self._conn):
            cur = self._conn.execute(
                """
                UPDATE wanted
                SET grabbed_hash = NULL
                WHERE id = ?
                  AND status = 'searching'
                  AND grabbed_hash IS NOT NULL
                """,
                (wanted_id,),
            )
            return cur.rowcount == 1

    def hashes_in_flight(self) -> set[str]:
        """Return the lowercase hashes of every OPEN row carrying one.

        The probe set the reconciliation asks the torrent client about. It spans
        :data:`~personalscraper.acquire.domain.OPEN_WANTED_STATUSES`, NOT just
        ``'grabbed'``: since D2 a 'searching' row can hold a pre-add intent, and
        probing only the grabbed rows would leave the client unasked about it —
        reconciliation would then read « absent from the client » and requeue a
        row whose torrent is very much alive, i.e. re-grab a duplicate.

        Returns:
            Lowercase info-hashes of the open rows that carry one (possibly empty).
        """
        open_statuses = tuple(sorted(OPEN_WANTED_STATUSES))
        placeholders = ", ".join("?" for _ in open_statuses)
        self._conn.row_factory = sqlite3.Row
        rows = self._conn.execute(
            f"SELECT lower(grabbed_hash) AS h FROM wanted "  # noqa: S608 — internal placeholders
            f"WHERE status IN ({placeholders}) AND grabbed_hash IS NOT NULL AND grabbed_hash != ''",
            open_statuses,
        ).fetchall()
        return {row["h"] for row in rows}

    def list_by_grabbed_hashes(self, hashes: Iterable[str]) -> list[WantedItem]:
        """Return the rows of any status holding one of *hashes*, oldest first.

        A seeding torrent's acquisition is usually closed, so no status is filtered out.

        Args:
            hashes: Info hashes, in any letter case.

        Returns:
            The matching :class:`WantedItem` rows by id; empty for no hash.
        """
        wanted = sorted({info_hash.lower() for info_hash in hashes})
        if not wanted:
            return []
        placeholders = ", ".join("?" for _ in wanted)
        self._conn.row_factory = sqlite3.Row
        rows = self._conn.execute(
            f"""
            SELECT id, followed_id, media_ref_json, kind, season, episode,
                   status, criteria_json, enqueued_at, last_search_at, attempts,
                   grabbed_hash, last_search_outcome, last_search_found, last_search_refusals_json,
                   outage_streak, carried,
                   absorbed_by, trigger
            FROM wanted
            WHERE lower(grabbed_hash) IN ({placeholders})
            ORDER BY id
            """,  # noqa: S608 — only placeholders are interpolated
            wanted,
        ).fetchall()
        return [_row_to_wanted(row) for row in rows]

    def mark_grabbed(self, wanted_id: int, info_hash: str) -> bool:
        """Persist ``status='grabbed'`` AND the ``info_hash`` over the claim the caller holds.

        Since D2 this is the CONFIRMATION half of the two-phase claim: the
        hash was already reserved by :meth:`record_grab_intent` before the add,
        and this write promotes the row to 'grabbed' with the client's
        authoritative hash.

        Persisting the hash means a crash between ``add()`` and this write does
        NOT double-emit ``GrabSucceeded`` on re-run: the re-run sees the
        persisted hash / grabbed status and short-circuits (DESIGN §7).

        Compare-and-set, in the shape of :meth:`set_status_from` (the rowcount is read): only a
        row still LIVE and unconfirmed ('pending', 'searching', 'available') is written. Another
        writer may have moved it during the add (a season want absorbing it, a closure, a
        deletion), and its status stands. The expected set is the live one, not the claim alone,
        because the claim is the production path while a recovered row ('pending') may still be
        confirmed against the torrent the client holds.

        Args:
            wanted_id: Rowid of the ``wanted`` row.
            info_hash: Torrent info-hash returned by ``TorrentAdder.add()``.

        Returns:
            Whether the row was written; ``False`` when another writer moved it off the live statuses (or it is gone).
        """
        with self._write_tx(self._conn):
            cur = self._conn.execute(
                """
                UPDATE wanted
                SET status = 'grabbed', grabbed_hash = ?, carried = 0,
                    last_grab_reason = NULL, last_grab_at = NULL
                WHERE id = ? AND status IN ('pending', 'searching', 'available')
                """,
                (info_hash, wanted_id),
            )
            return cur.rowcount == 1

    def mark_done(self, wanted_id: int) -> bool:
        """Close ONE open row whose work the library owns (reconciliation).

        The ownership half of the B.3 reconciliation: when the library owns the
        episode/movie an open row was tracking, the row closes ``done``
        regardless of the info-hash path (which misses historical dispatches
        and renamed content). Never touches ``abandoned`` or ``done``
        (idempotent).

        « Open » is derived from
        :data:`~personalscraper.acquire.domain.OPEN_WANTED_STATUSES` — the SINGLE
        source — and not from a hand-written tuple. The literal it replaced said
        ``('pending', 'searching', 'grabbed')``: it predated the ``available``
        state and was never updated, so an owned row sitting at ``available``
        silently refused to close. Ownership is the strongest signal there is
        (the file is ON DISK), and it was being ignored for one whole state —
        the row stayed « À récupérer » and the grab pass would happily
        re-download media the library already had.

        Args:
            wanted_id: Rowid of the ``wanted`` row.

        Returns:
            ``True`` iff the row transitioned (was still open).
        """
        open_statuses = tuple(sorted(OPEN_WANTED_STATUSES))
        placeholders = ", ".join("?" for _ in open_statuses)
        with self._write_tx(self._conn):
            cur = self._conn.execute(
                f"UPDATE wanted SET status = 'done', carried = 0 "  # noqa: S608 — placeholders from an internal frozenset
                f"WHERE id = ? AND status IN ({placeholders})",
                (wanted_id, *open_statuses),
            )
            return cur.rowcount == 1

    def requeue_missing(self, wanted_id: int) -> bool:
        """Requeue an OPEN row carrying a hash whose torrent vanished from the client.

        The torrent is gone and the library does not own the work (the caller
        checked both): the grab never really landed, so the row goes back to
        ``pending`` (hash cleared) and the normal cadence/cutoff pacing takes
        over again.

        Guarded on ``grabbed_hash IS NOT NULL`` (there is nothing to requeue
        otherwise, and the guard makes a second call a no-op — idempotent) plus
        the OPEN statuses, derived from
        :data:`~personalscraper.acquire.domain.OPEN_WANTED_STATUSES` rather than
        the ``'grabbed'`` literal it used to carry. A hash-carrying row is not
        always 'grabbed': the §11(d) crash window leaves it at 'searching', and
        rows predating the atomic stale-recovery fix sit at 'pending' with a
        stale hash. Both were unreachable — the vanished torrent could never be
        requeued and the row never progressed again.

        Args:
            wanted_id: Rowid of the ``wanted`` row.

        Returns:
            ``True`` iff the row transitioned.
        """
        open_statuses = tuple(sorted(OPEN_WANTED_STATUSES))
        placeholders = ", ".join("?" for _ in open_statuses)
        with self._write_tx(self._conn):
            cur = self._conn.execute(
                f"UPDATE wanted SET status = 'pending', grabbed_hash = NULL "  # noqa: S608 — internal placeholders
                f"WHERE id = ? AND status IN ({placeholders}) AND grabbed_hash IS NOT NULL",
                (wanted_id, *open_statuses),
            )
            return cur.rowcount == 1

    def list_tried_hashes(self, wanted_id: int) -> tuple[str, ...]:
        """Return the info-hashes already grabbed-and-failed for this item.

        The grab path passes these as the ranking exclusion set so a re-search
        never re-picks a known-dead release (reswitch #342). Read-only; empty
        tuple when the row is gone or nothing has been tried.

        Args:
            wanted_id: Rowid of the ``wanted`` row.

        Returns:
            The tried info-hashes (lowercase), order-stable.
        """
        self._conn.row_factory = sqlite3.Row
        row = self._conn.execute(
            "SELECT tried_hashes_json FROM wanted WHERE id = ?",
            (wanted_id,),
        ).fetchone()
        return decode_tried_hashes(row["tried_hashes_json"]) if row is not None else ()

    def append_tried_hash(self, wanted_id: int, info_hash: str, *, removed: bool = False) -> None:
        """Remember *info_hash* as a release already grabbed-and-failed for this item.

        Idempotent: a hash already recorded is not duplicated. Hashes are stored
        lowercase. A blank hash or a missing row is a no-op.

        Args:
            wanted_id: Rowid of the ``wanted`` row.
            info_hash: The failed release's info-hash.
            removed: Its torrent left the client, or its files the disk, with no act of the engine: the row keeps
                that beside the hash (:meth:`tried_a_removed`).
        """
        normalized = info_hash.strip().lower()
        if not normalized:
            return
        with self._write_tx(self._conn):
            self._conn.row_factory = sqlite3.Row
            row = self._conn.execute(
                "SELECT tried_hashes_json FROM wanted WHERE id = ?",
                (wanted_id,),
            ).fetchone()
            if row is None:
                return
            existing = decode_tried_entries(row["tried_hashes_json"])
            entries = [normalized, removed_mark(normalized)] if removed else [normalized]
            added = [one for one in entries if one not in existing]
            if not added:
                return
            self._conn.execute(
                "UPDATE wanted SET tried_hashes_json = ? WHERE id = ?",
                (json.dumps([*existing, *added]), wanted_id),
            )

    def tried_a_removed(self, wanted_id: int) -> bool:
        """Tell whether a torrent this item took was removed, rather than given up by the engine as failed.

        Args:
            wanted_id: Rowid of the ``wanted`` row.

        Returns:
            ``True`` when one was, by the mark kept beside its hash or, for a row requeued before that mark
            existed, by the reason its last download left.
        """
        row = self._conn.execute(
            "SELECT tried_hashes_json, last_grab_reason FROM wanted WHERE id = ?", (wanted_id,)
        ).fetchone()
        return row is not None and (holds_removed_mark(row[0]) or row[1] == TORRENT_GONE)

    def say_unreadable(self, wanted_id: int, now: int, *, every: int) -> bool:
        """Claim the log line of a row whose criteria cannot be read, so one pass in many says it.

        Args:
            wanted_id: The ``wanted`` row.
            now: Epoch seconds of the pass.
            every: The shortest time between two lines, in seconds.

        Returns:
            True when the line is this pass's to write.
        """
        with self._write_tx(self._conn):
            said = self._conn.execute(
                "UPDATE wanted SET unreadable_said_at = ? WHERE id = ? "
                "AND (unreadable_said_at IS NULL OR unreadable_said_at <= ?)",
                (now, wanted_id, now - every),
            )
        return said.rowcount > 0

    def set_criteria(self, wanted_id: int, criteria_json: str | None) -> None:
        """Write a row's search criteria (``criteria_json``), whole.

        A replacement's ask writes the copy in place there (row 1012), on the want it opens, reopens or
        keeps: the floor the search and the grab read. A missing row is a no-op.

        Args:
            wanted_id: Rowid of the ``wanted`` row.
            criteria_json: The criteria, as :func:`~personalscraper.acquire.desired.source_criteria_to_json`
                encodes them; ``None`` clears them.
        """
        with self._write_tx(self._conn):
            self._conn.execute("UPDATE wanted SET criteria_json = ? WHERE id = ?", (criteria_json, wanted_id))

    def set_carried_grabbed_hash(self, wanted_id: int, info_hash: str) -> None:
        """Write the torrent a carried row already held: :meth:`add` writes none (a carried write).

        For a row just added by a carried write only. A row of this engine takes its hash through
        :meth:`record_grab_intent`, whose claim guards it.

        Args:
            wanted_id: Rowid of the ``wanted`` row.
            info_hash: The hash v0 held for it.
        """
        with self._write_tx(self._conn):
            self._conn.execute("UPDATE wanted SET grabbed_hash = ? WHERE id = ?", (info_hash, wanted_id))

    def requeue_for_reswitch(self, wanted_id: int, failed_hash: str, now: int) -> bool:
        """Atomically remember the failed release AND requeue the row for a re-grab.

        The auto-reswitch (reswitch #342) calls this when a grabbed torrent is
        declared dead: *failed_hash* is appended to ``tried_hashes`` (so the next
        search excludes it) and the row goes back to ``pending`` with its
        ``grabbed_hash`` cleared — all in one transaction so a crash can never
        clear the hash without recording it (which would let the reswitch loop
        back to the same dead release). ``tried_hashes`` is preserved across the
        requeue; only ``grabbed_hash`` is cleared.

        The VERDICT is cleared too (``last_search_outcome`` / ``last_search_found``
        to NULL): it described the release just declared DEAD and excluded, so
        keeping it would let a surface read « À récupérer » — « a takeable candidate
        is known » — about the one candidate that is now on the exclusion list.
        Status and verdict stay in sync, as everywhere else.

        The cadence clock is RESET (``enqueued_at = now``, ``attempts = 0``,
        ``last_search_at = NULL``) — like :meth:`resurrect` — because the original
        clock is no longer fair: without it the cutoff gate would abandon a
        reswitched item whose original enqueue predates the cadence window on the
        very next pass, before it could be re-grabbed (review L1). The
        ``tried_hashes`` exclusion, not the attempt counter, is the loop guard, so
        resetting ``attempts`` cannot cause an infinite reswitch.

        Guarded on ``grabbed_hash IS NOT NULL`` + the OPEN statuses, mirroring
        :meth:`requeue_missing`, so a second call is a no-op (idempotent).

        Args:
            wanted_id: Rowid of the ``wanted`` row.
            failed_hash: The stalled release's info-hash (appended to tried_hashes).
            now: Unix epoch seconds — the reswitched row's fresh ``enqueued_at``.

        Returns:
            ``True`` iff the row transitioned.
        """
        normalized = failed_hash.strip().lower()
        open_statuses = tuple(sorted(OPEN_WANTED_STATUSES))
        placeholders = ", ".join("?" for _ in open_statuses)
        with self._write_tx(self._conn):
            self._conn.row_factory = sqlite3.Row
            row = self._conn.execute(
                "SELECT tried_hashes_json FROM wanted WHERE id = ?",
                (wanted_id,),
            ).fetchone()
            if row is None:
                return False
            existing = decode_tried_entries(row["tried_hashes_json"])
            merged = existing if (not normalized or normalized in existing) else (*existing, normalized)
            cur = self._conn.execute(
                f"UPDATE wanted SET status = 'pending', grabbed_hash = NULL, tried_hashes_json = ?, "  # noqa: S608
                f"asked_at = COALESCE(asked_at, enqueued_at), enqueued_at = ?, attempts = 0, last_search_at = NULL, "
                f"last_search_outcome = NULL, last_search_found = NULL, last_search_refusals_json = NULL, "
                f"outage_streak = 0 "
                f"WHERE id = ? AND status IN ({placeholders}) AND grabbed_hash IS NOT NULL",
                (json.dumps(list(merged)), now, wanted_id, *open_statuses),
            )
            return cur.rowcount == 1

    def asked_at_of(self, wanted_id: int) -> int | None:
        """Say when a row whose cadence clock was restarted had been asked.

        Args:
            wanted_id: Rowid of the ``wanted`` row.

        Returns:
            The instant asked, epoch seconds; ``None`` when ``enqueued_at`` still says it.
        """
        row = self._conn.execute("SELECT asked_at FROM wanted WHERE id = ?", (wanted_id,)).fetchone()
        return None if row is None else row[0]

    def standing(self, wanted_id: int) -> dict[str, Any] | None:
        """Read what :meth:`requeue_for_reswitch` writes over of a row, so :meth:`stand_again` can undo it.

        Args:
            wanted_id: Rowid of the ``wanted`` row.

        Returns:
            Its columns, plain values; ``None`` when the row is absent.
        """
        self._conn.row_factory = sqlite3.Row
        row = self._conn.execute(
            f"SELECT {', '.join(_RESWITCHED_COLUMNS)} FROM wanted WHERE id = ?",  # noqa: S608 — module constant
            (wanted_id,),
        ).fetchone()
        return None if row is None else dict(row)

    def stand_again(self, wanted_id: int, before: Mapping[str, Any], *, ended_too: bool = False) -> bool:
        """Undo a :meth:`requeue_for_reswitch`: the row holds its release again, as it stood.

        A row that took another release meanwhile keeps it, and one closed meanwhile stays closed. A search under
        way loses its claim here: it adds nothing without a row to reserve (:meth:`record_grab_intent`).

        Args:
            wanted_id: Rowid of the ``wanted`` row.
            before: What :meth:`standing` read, right before.
            ended_too: Write over a row closed meanwhile while it still holds that same release: a replacement
                that ended with it.

        Returns:
            Whether the row stands as it did.
        """
        statuses = tuple(sorted(OPEN_WANTED_STATUSES))
        with self._write_tx(self._conn):
            cur = self._conn.execute(
                f"UPDATE wanted SET {', '.join(f'{one} = ?' for one in _RESWITCHED_COLUMNS)} "  # noqa: S608 — constants
                f"WHERE id = ? AND ((grabbed_hash IS NULL AND status IN ({', '.join('?' for _ in statuses)})) "
                "OR (? AND lower(grabbed_hash) = lower(?)))",
                (
                    *(before[one] for one in _RESWITCHED_COLUMNS),
                    wanted_id,
                    *statuses,
                    ended_too,
                    before["grabbed_hash"],
                ),
            )
            return cur.rowcount == 1

    def absorb_episodes(
        self, season_wanted_id: int, episode_ids: tuple[int, ...], *, by_person: bool = False
    ) -> tuple[int, ...]:
        """Transition episode wanteds to ``absorbed``, linking them to the season row.

        Called when a season wanted absorbs its live episode siblings (R5).
        Runs inside a single ``BEGIN IMMEDIATE`` transaction.

        A row already holding a torrent is NOT absorbed (SR2 under Q9): a
        ``grabbed`` row, or a live row whose ``grabbed_hash`` is set (the D2
        crash window — the torrent was added, its status write lost). Its torrent
        runs and the reconciliation closes it as any other, so its status stays
        as it is. It only receives ``absorbed_by``, the pointer its card follows
        to the season.

        A row HELD for a person's own choice (``last_grab_reason`` in
        :data:`~personalscraper.acquire.domain.HOLD_REASONS`) is not absorbed either: the
        engine's season want never stands in for the choice a person has to make again. A
        PERSON asking for the whole season has made the newer choice, so ``by_person=True``
        (the manual ask alone) absorbs a held row as any other. Every engine door that absorbs
        (detect, the R2/D1 conversion, the passes' SR3 door) goes through here without it,
        so the rule lives once.

        The store is the one place that knows which rows it moved, so it answers with their ids:
        a caller never rebuilds that list by its own rule (a held row it counted would be named
        absorbed while it stays live).

        Args:
            season_wanted_id: Rowid of the absorbing season ``wanted`` row.
            episode_ids: Rowids of the episode rows to absorb.
            by_person: ``True`` when a person's own season ask absorbs, so a held row is taken too.

        Returns:
            The rowids actually transitioned to ``absorbed``, ascending (fewer than ``episode_ids``
            when some were already absorbed/closed, hold a torrent, or are held: a pointed row is
            not in it).
        """
        if not episode_ids:
            return ()
        placeholders = ", ".join("?" for _ in episode_ids)
        hold_clause = ""
        hold_params: tuple[str, ...] = ()
        if not by_person:
            hold_marks = ", ".join("?" for _ in _HOLD)
            hold_clause = f" AND (last_grab_reason IS NULL OR last_grab_reason NOT IN ({hold_marks}))"
            hold_params = tuple(_HOLD)
        with self._write_tx(self._conn):
            moved = self._conn.execute(
                f"UPDATE wanted SET status = 'absorbed', absorbed_by = ? "
                f"WHERE id IN ({placeholders}) AND status IN ('pending', 'searching', 'available') "
                f"AND grabbed_hash IS NULL{hold_clause} RETURNING id",
                (season_wanted_id, *episode_ids, *hold_params),
            ).fetchall()
            self._conn.execute(
                f"UPDATE wanted SET absorbed_by = ? WHERE id IN ({placeholders}) "
                f"AND (status = 'grabbed' OR (status IN ('pending', 'searching', 'available') "
                f"AND grabbed_hash IS NOT NULL))",
                (season_wanted_id, *episode_ids),
            )
            return tuple(sorted(row[0] for row in moved))

    def abandon_untaken(self, followed_id: int) -> list[WantedItem]:
        """Close ``abandoned`` every waiting row of a follow that holds no torrent, and return them.

        The removal of a follow: its rows waiting on a search (``pending``) or on a grab (``available``)
        would be skipped by every pass and listed on no screen, asks nothing answers. A row holding a
        torrent (``grabbed_hash`` set, whatever its status) is in flight and is left to the reconciliation;
        so is a ``searching`` row, which a pass holds a claim on: closing it under a grab between its claim
        and its intent would strand the torrent that grab adds.

        An episode ``absorbed`` by a season that is open no more is closed with them: it points at an ask that
        ended, and a follow taken up again opened a second row beside it. It is not returned, its season having
        spoken for it. One absorbed by a season still holding a torrent is left to it.

        The SELECT runs inside the write transaction, before the UPDATE, so the rows returned are exactly
        the rows closed.

        Args:
            followed_id: The follow's rowid.

        Returns:
            The rows closed, as they were before the close, by id.
        """
        self._conn.row_factory = sqlite3.Row
        with self._write_tx(self._conn):
            rows = self._conn.execute(
                """
                SELECT id, followed_id, media_ref_json, kind, season, episode,
                       status, criteria_json, enqueued_at, last_search_at, attempts,
                       grabbed_hash, last_search_outcome, last_search_found, last_search_refusals_json,
                       outage_streak, carried,
                       absorbed_by, trigger
                FROM wanted
                WHERE followed_id = ? AND status IN ('pending', 'available') AND grabbed_hash IS NULL
                ORDER BY id
                """,
                (followed_id,),
            ).fetchall()
            if rows:
                self._conn.execute(
                    "UPDATE wanted SET status = 'abandoned' "
                    "WHERE followed_id = ? AND status IN ('pending', 'available') AND grabbed_hash IS NULL",
                    (followed_id,),
                )
            self._conn.execute(
                "UPDATE wanted SET status = 'abandoned' "  # noqa: S608 — constant fragments only
                f"WHERE followed_id = ? AND {_ABSORBED_BY_NO_OPEN_SEASON}",
                (followed_id,),
            )
        return [_row_to_wanted(r) for r in rows]

    def abandon_untaken_of_removed(self) -> list[WantedItem]:
        """Do :meth:`abandon_untaken` for every removed follow that still holds such a row.

        Returns:
            The rows closed, as they were before the close, by follow then id.
        """
        removed = self._conn.execute(
            "SELECT DISTINCT wanted.followed_id FROM wanted "  # noqa: S608 — constant fragments only
            "JOIN followed_series ON followed_series.id = wanted.followed_id "
            "WHERE followed_series.removed_at IS NOT NULL AND ("
            "(wanted.status IN ('pending', 'available') AND wanted.grabbed_hash IS NULL) "
            f"OR {_ABSORBED_BY_NO_OPEN_SEASON}) ORDER BY wanted.followed_id"
        ).fetchall()
        return [item for row in removed for item in self.abandon_untaken(int(row[0]))]

    def abandon_grabbed(self, followed_id: int, hashes: Collection[str]) -> list[WantedItem]:
        """Close ``abandoned`` the rows of a follow that hold one of *hashes*, and return them.

        The removal of a follow whose download is complete and that the arrival watch will never take (kept
        for seeding only, not this instance's, already taken once, superseded): no tunnel will ever carry it,
        so its request stood open for ever. Only the row is closed: the torrent is left as it is in the
        client. A row still ``grabbed`` (or a season fallen back on its pack) is the only one closed; one a
        pass holds a claim on is left.

        Args:
            followed_id: The follow's rowid.
            hashes: The torrents' hashes, in any letter case.

        Returns:
            The rows closed, as they were before the close, by id.
        """
        wanted = sorted({one.lower() for one in hashes})
        if not wanted:
            return []
        marks = ", ".join("?" for _ in wanted)
        self._conn.row_factory = sqlite3.Row
        with self._write_tx(self._conn):
            rows = self._conn.execute(
                f"""
                SELECT id, followed_id, media_ref_json, kind, season, episode,
                       status, criteria_json, enqueued_at, last_search_at, attempts,
                       grabbed_hash, last_search_outcome, last_search_found, last_search_refusals_json,
                       outage_streak, carried,
                       absorbed_by, trigger
                FROM wanted
                WHERE followed_id = ? AND status IN ('grabbed', 'fallback_episodes')
                  AND lower(grabbed_hash) IN ({marks})
                ORDER BY id
                """,  # noqa: S608 — only placeholders are interpolated
                (followed_id, *wanted),
            ).fetchall()
            if rows:
                ids = [int(row["id"]) for row in rows]
                id_marks = ", ".join("?" for _ in ids)
                self._conn.execute(
                    f"UPDATE wanted SET status = 'abandoned' WHERE id IN ({id_marks})",  # noqa: S608 — idem
                    ids,
                )
        return [_row_to_wanted(r) for r in rows]

    def abandon_set_aside(
        self, followed_id: int, season: int, episode: int | None, hashes: Collection[str]
    ) -> list[WantedItem]:
        """Close ``abandoned`` the rows of an episode (or a season) a person set aside, and return them.

        Closed: its rows waiting on a search or on a grab that hold no torrent, and its rows holding one of
        *hashes* (a complete download the arrival watch will never take). A row whose download is in flight
        is left: its torrent lands and is filed as it would have been. Only rows are closed: nothing is
        asked of the torrent client.

        Args:
            followed_id: The follow's rowid.
            season: The season's number.
            episode: The episode's number; ``None`` closes the season's own row and its episodes' rows.
            hashes: The hashes of the downloads that will never be filed, in any letter case.

        Returns:
            The rows closed, as they were before the close, by id.
        """
        stranded = sorted({one.lower() for one in hashes})
        marks = ", ".join("?" for _ in stranded)
        held = (
            f" OR (status IN ('grabbed', 'fallback_episodes') AND lower(grabbed_hash) IN ({marks}))" if stranded else ""
        )
        scope = "kind IN ('episode', 'season')" if episode is None else "kind = 'episode' AND episode = ?"
        where = (
            f"followed_id = ? AND season = ? AND {scope}"
            f" AND ((status IN ('pending', 'available') AND grabbed_hash IS NULL){held})"
        )
        params: tuple[object, ...] = (followed_id, season, *(() if episode is None else (episode,)), *stranded)
        self._conn.row_factory = sqlite3.Row
        with self._write_tx(self._conn):
            rows = self._conn.execute(
                f"""
                SELECT id, followed_id, media_ref_json, kind, season, episode,
                       status, criteria_json, enqueued_at, last_search_at, attempts,
                       grabbed_hash, last_search_outcome, last_search_found, last_search_refusals_json,
                       outage_streak, carried,
                       absorbed_by, trigger
                FROM wanted WHERE {where} ORDER BY id
                """,  # noqa: S608 — only placeholders and constant fragments are interpolated
                params,
            ).fetchall()
            if rows:
                ids = [int(row["id"]) for row in rows]
                id_marks = ", ".join("?" for _ in ids)
                self._conn.execute(
                    f"UPDATE wanted SET status = 'abandoned' WHERE id IN ({id_marks})",  # noqa: S608 — idem
                    ids,
                )
        return [_row_to_wanted(r) for r in rows]

    def fallback_season(self, season_wanted_id: int) -> bool:
        """Transition a season row to ``fallback_episodes`` — the cutoff path (R6).

        Guarded on ``kind='season'`` and OPEN_WANTED_STATUSES.

        Args:
            season_wanted_id: Rowid of the season ``wanted`` row.

        Returns:
            ``True`` iff the row transitioned.
        """
        open_statuses = tuple(sorted(OPEN_WANTED_STATUSES))
        placeholders = ", ".join("?" for _ in open_statuses)
        with self._write_tx(self._conn):
            cur = self._conn.execute(
                f"UPDATE wanted SET status = 'fallback_episodes' "
                f"WHERE id = ? AND kind = 'season' AND status IN ({placeholders})",
                (season_wanted_id, *open_statuses),
            )
            return cur.rowcount == 1

    def reopen_season(
        self, season_wanted_id: int, tried: Collection[str], now: int, reason: SeasonReason | None = None
    ) -> bool:
        """Re-open a season split into its episodes: a pack it never tried was just found.

        The clock restarts as :meth:`requeue_for_reswitch` restarts it: on the old one the next pass would split
        the season again before it could take the pack. The packs it took are remembered in the same write as
        the one it held is let go, so none of them is taken twice. The last grab's reason goes with them: it
        speaks of a pack left behind, and a hold among them would keep every grab pass off the new one.

        Args:
            season_wanted_id: Rowid of the season ``wanted`` row.
            tried: The info-hashes of every pack the season took, added to the row's own.
            now: Unix epoch seconds, the row's fresh ``enqueued_at``.
            reason: Why it is asked whole again, in place of the one it was first asked for.

        Returns:
            ``True`` iff the row transitioned (was ``fallback_episodes``).
        """
        with self._write_tx(self._conn):
            row = self._conn.execute(
                "SELECT tried_hashes_json, grabbed_hash FROM wanted WHERE id = ?", (season_wanted_id,)
            ).fetchone()
            if row is None:
                return False
            held = [row[1]] if row[1] else []
            known = [*decode_tried_entries(row[0]), *held, *sorted(tried)]
            kept = list(dict.fromkeys(one.strip().lower() for one in known))
            cur = self._conn.execute(
                "UPDATE wanted SET status = 'pending', grabbed_hash = NULL, tried_hashes_json = ?, "
                "enqueued_at = ?, asked_at = NULL, attempts = 0, last_search_at = NULL, last_search_outcome = NULL, "
                "last_search_found = NULL, last_search_refusals_json = NULL, outage_streak = 0, "
                "last_grab_reason = NULL, last_grab_at = NULL, season_reason_json = ? "
                "WHERE id = ? AND kind = 'season' AND status = 'fallback_episodes'",
                (json.dumps(kept), now, None if reason is None else reason.to_json(), season_wanted_id),
            )
            return cur.rowcount == 1

    def ask_by_person(self, wanted_ids: Collection[int]) -> None:
        """Make open requests a person's, whoever opened them: they stand until the person's word is answered.

        The engine's reason for asking a season whole goes with it: it is no longer why it comes.

        Args:
            wanted_ids: Their ``wanted`` rows.
        """
        with self._write_tx(self._conn):
            self._conn.executemany(
                "UPDATE wanted SET trigger = 'manual', season_reason_json = NULL WHERE id = ?",
                [(one,) for one in wanted_ids],
            )

    def resurrect(self, wanted_id: int, now: int) -> bool:
        """Re-open an ``abandoned`` row for a request that is still missing.

        B.4 repair, widened by the operator (2026-12-12): only pausing or
        removing a follow stops a request, so an abandoned row is never a life
        sentence. Detect calls this for the abandoned rows of an active follow
        — an unowned film (or one to replace), an aired unowned episode, an
        unowned season. The clock restarts (``enqueued_at = now``,
        ``attempts = 0``) because the original abandon was wrongful. What a REPLACEMENT that ended
        asked for (the copy it was to replace, the quality above it) goes with it: kept, a film since
        gone from the library was searched in that quality alone, and refused every other.

        Args:
            wanted_id: Rowid of the ``wanted`` row.
            now: Unix epoch seconds (new ``enqueued_at``).

        Returns:
            ``True`` iff the row transitioned (was ``abandoned``).
        """
        with self._write_tx(self._conn):
            cur = self._conn.execute(
                """
                UPDATE wanted
                SET status = 'pending', attempts = 0, enqueued_at = ?, asked_at = NULL,
                    last_search_at = NULL, grabbed_hash = NULL, outage_streak = 0,
                    season_reason_json = NULL,
                    criteria_json = CASE WHEN EXISTS (
                        SELECT 1 FROM followed_series AS f WHERE f.id = wanted.followed_id AND f.replace_owned = 1
                    ) THEN criteria_json END
                WHERE id = ? AND status = 'abandoned'
                """,
                (now, wanted_id),
            )
            return cur.rowcount == 1

    def record_search_outcome(
        self,
        wanted_id: int,
        outcome: str,
        found: int | None,
        best: dict[str, object] | None = None,
        refusals: SearchRefusals | None = None,
    ) -> None:
        """Persist the verdict of the search that just ran for this item.

        Called once per search attempt, at EVERY exit path — including failures
        and outages. A path that forgets to call this leaves the item reading
        « Non vérifié » forever, a lie by omission of exactly the kind this
        feature removes.

        Status transitions are NOT this method's job — the orchestrator owns
        the status column. This method ONLY records what happened.

        The row's ``outage_streak`` is kept with the verdict: one more when a tracker did
        not answer (:data:`~personalscraper.acquire.cadence.OUTAGE_OUTCOMES`), back to zero on
        any other outcome. The cadence reads it to bound the retries an outage earns.

        Args:
            wanted_id: The ``wanted`` row that was searched.
            outcome: The named outcome (``no_candidates``, ``all_filtered``,
                ``trackers_unavailable``, ``available``, …). The full set is
                defined by the orchestrator's exit-path taxonomy (DESIGN §3.3).
            found: Number of TAKEABLE candidates — survivors of the
                exact-episode filter, the hard profile filters and the
                ``min_seeders`` floor. ``None`` when the search did NOT
                conclude (outage, open circuit, dead swarm): zero would
                falsely claim « I looked, there is nothing ».
            best: Summary of the top-ranked candidate (title/resolution/
                source/codec/language/seeders), or ``None``. ALWAYS written:
                a later search that chose nothing clears the column, so it
                describes the LAST pass, never a stale one.
            refusals: What a concluded search found and which profile demand refused it
                (row 857), or ``None``. ALWAYS written, like *best*: a search that did not
                conclude clears it, so a screen never names the cause of an older pass. One cause
                outlives it: the releases kept for a person's pick stay, and so does why
                (:func:`~personalscraper.acquire.refusals.with_kept_pick`).
        """
        best_json = None if best is None else json.dumps(best)
        with self._write_tx(self._conn):
            if found is None:
                held = self._conn.execute(
                    "SELECT last_search_refusals_json FROM wanted WHERE id = ?", (wanted_id,)
                ).fetchone()
                refusals = with_kept_pick(refusals, None if held is None else SearchRefusals.from_json(held[0]))
            refusals_json = None if refusals is None else refusals.to_json()
            self._conn.execute(
                "UPDATE wanted SET last_search_outcome = ?, last_search_found = ?, "
                "last_search_best_json = ?, last_search_refusals_json = ?, "
                "outage_streak = CASE WHEN ? THEN outage_streak + 1 ELSE 0 END WHERE id = ?",
                (outcome, found, best_json, refusals_json, outcome in OUTAGE_OUTCOMES, wanted_id),
            )

    def record_grab_failure(self, wanted_id: int, reason: str, at: int) -> None:
        """Persist the reason the LAST grab attempt for this item failed.

        Written on every non-success grab disposition and cleared by a
        successful :meth:`mark_grabbed` — the operator report behind it
        (Ninja Turtles, 2026-08-08) was a card frozen on « À récupérer »
        through four identical fetch failures with no on-screen trace (§8:
        rien en silence).

        Args:
            wanted_id: The ``wanted`` row whose grab just failed.
            reason: The orchestrator's outcome reason slug
                (``fetch_failed``, ``add_failed``, ``circuit_open``, …).
            at: Unix-epoch seconds of the failure.
        """
        with self._write_tx(self._conn):
            # A hold outlives every later failure that is not itself a hold (DESIGN O-14): only
            # ``mark_grabbed`` of a person's new pick clears it.
            self._conn.execute(
                f"""
                UPDATE wanted
                SET last_grab_reason = CASE WHEN last_grab_reason IN ({_HOLD_MARKS}) AND ? NOT IN ({_HOLD_MARKS})
                                            THEN last_grab_reason ELSE ? END,
                    last_grab_at = CASE WHEN last_grab_reason IN ({_HOLD_MARKS}) AND ? NOT IN ({_HOLD_MARKS})
                                        THEN last_grab_at ELSE ? END
                WHERE id = ?
                """,  # noqa: S608 — only placeholders are interpolated
                (*_HOLD, reason, *_HOLD, reason, *_HOLD, reason, *_HOLD, at, wanted_id),
            )

    def grab_reason(self, wanted_id: int) -> str | None:
        """Return the reason the row's LAST grab attempt left, the hold of a person's pick included.

        Args:
            wanted_id: The ``wanted`` row.

        Returns:
            The reason slug :meth:`record_grab_failure` wrote; ``None`` when the last grab left none, or
            when there is no such row.
        """
        row = self._conn.execute("SELECT last_grab_reason FROM wanted WHERE id = ?", (wanted_id,)).fetchone()
        return None if row is None or row[0] is None else str(row[0])

    def grab_failure(self, wanted_id: int) -> str | None:
        """Return why a waiting row holds no torrent after a grab, while that is still its last news.

        A search made since says its own verdict: the reason is then history.

        Args:
            wanted_id: The ``wanted`` row.

        Returns:
            The reason slug; ``None`` for a row that is not waiting, that holds a torrent, that was searched
            since, or whose last grab left none.
        """
        row = self._conn.execute(
            "SELECT last_grab_reason FROM wanted WHERE id = ? AND status IN ('pending', 'available') "
            "AND grabbed_hash IS NULL AND last_grab_at >= COALESCE(last_search_at, 0)",
            (wanted_id,),
        ).fetchone()
        return None if row is None or row[0] is None else str(row[0])

    def ids_with_grab_reason(self, reasons: Iterable[str]) -> frozenset[int]:
        """Return the ids of the rows whose LAST grab attempt left one of *reasons*.

        Reads the ``last_grab_reason`` column that :meth:`record_grab_failure` writes and
        :meth:`mark_grabbed` clears. The grab pass uses it to hold back the rows whose person-named
        release is gone or failed (:data:`~personalscraper.acquire.domain.HOLD_REASONS`): no
        migration, the column is the hold.

        Args:
            reasons: The reason slugs to look for.

        Returns:
            The matching rows' rowids; empty when none.
        """
        slugs = tuple(sorted(reasons))
        if slugs in self._held_ids:
            return self._held_ids[slugs]
        marks = ", ".join("?" for _ in slugs)
        rows = self._conn.execute(f"SELECT id FROM wanted WHERE last_grab_reason IN ({marks})", slugs).fetchall()  # noqa: S608 — only placeholders are interpolated
        found = frozenset(int(r[0]) for r in rows)
        if self._held_rows is not None:
            self._held_ids[slugs] = found
        return found

    def list_available(self) -> list[WantedItem]:
        """Items a search found takeable but the grab pass has not taken yet.

        This is the ONLY queue the grab pass walks. Bounding grab to this
        subset is what keeps its re-search cheap: it re-queries a handful of
        known-available items, never the whole pending backlog
        (NE-DOIT-PAS-8).

        Returns:
            The available items, ordered by id (same order as
            :meth:`list_pending` — FIFO fairness).
        """
        return self._list_wanted_by_status("available", "id")

    def list_stale_searching(self, older_than: int) -> list[WantedItem]:
        """Return ``wanted`` rows stuck in 'searching' with ``last_search_at < older_than``.

        Feeds back into the run loop alongside :meth:`list_pending` to recover
        items whose process was killed mid-grab before any status write (no
        stuck-'searching' orphan — :meth:`list_pending` only returns 'pending').

        Args:
            older_than: Unix epoch seconds threshold (exclusive).

        Returns:
            A list of :class:`WantedItem` (possibly empty).
        """
        self._conn.row_factory = sqlite3.Row
        rows = self._conn.execute(
            """
            SELECT id, followed_id, media_ref_json, kind, season, episode,
                   status, criteria_json, enqueued_at, last_search_at, attempts,
                   grabbed_hash, last_search_outcome, last_search_found, last_search_refusals_json,
                   outage_streak, carried,
                   absorbed_by, trigger
            FROM wanted
            WHERE status = 'searching' AND last_search_at < ?
            ORDER BY id
            """,
            (older_than,),
        ).fetchall()
        return [_row_to_wanted(r) for r in rows]

    def list_for_followed(self, followed_id: int, *, kind: WantedKind) -> list[WantedItem]:
        """Return EVERY ``wanted`` row of one follow, any status, ordered by id.

        Read-model support: a per-episode reader needs all the rows of a follow
        in ONE query (rather than one lookup per episode) AND it needs the
        closed rows too, because the « which row governs » rule is applied by
        the caller — :func:`~personalscraper.app.acquisition.states.select_wanted_facts`
        — not by a WHERE clause that each caller would have to re-invent.

        Args:
            followed_id: FK to the ``followed_series`` row.
            kind: ``"movie"`` or ``"episode"`` — the row family to return.

        Returns:
            The matching rows ordered by id ascending (oldest first, so the
            governing row is the last one a caller sees).
        """
        if self._held_rows is not None:
            return list(self._held_rows.get((followed_id, kind), ()))
        self._conn.row_factory = sqlite3.Row
        rows = self._conn.execute(
            """
            SELECT id, followed_id, media_ref_json, kind, season, episode,
                   status, criteria_json, enqueued_at, last_search_at, attempts,
                   grabbed_hash, last_search_outcome, last_search_found, last_search_refusals_json,
                   outage_streak, carried,
                   absorbed_by, trigger
            FROM wanted
            WHERE followed_id = ? AND kind = ?
            ORDER BY id
            """,
            (followed_id, kind),
        ).fetchall()
        return [_row_to_wanted(r) for r in rows]

    def list_for_episode(self, followed_id: int, *, season: int, episode: int) -> list[WantedItem]:
        """Return every ``wanted`` row of one episode, any status, ordered by id.

        Args:
            followed_id: FK to the ``followed_series`` row.
            season: Season number.
            episode: Episode number.

        Returns:
            The episode's rows, oldest first.
        """
        self._conn.row_factory = sqlite3.Row
        rows = self._conn.execute(
            """
            SELECT id, followed_id, media_ref_json, kind, season, episode,
                   status, criteria_json, enqueued_at, last_search_at, attempts,
                   grabbed_hash, last_search_outcome, last_search_found, last_search_refusals_json,
                   outage_streak, carried,
                   absorbed_by, trigger
            FROM wanted
            WHERE followed_id = ? AND kind = 'episode' AND season = ? AND episode = ?
            ORDER BY id
            """,
            (followed_id, season, episode),
        ).fetchall()
        return [_row_to_wanted(r) for r in rows]

    def find(
        self,
        *,
        followed_id: int,
        kind: WantedKind,
        season: int | None,
        episode: int | None,
        statuses: tuple[str, ...] | None = None,
    ) -> WantedItem | None:
        """Return the first matching wanted row, or None (soft dedup guard).

        Uses ``IS`` for NULL-safe season/episode comparison to avoid false
        matches between episode rows (season/episode non-NULL) and future movie
        rows (season/episode NULL).

        Without ``statuses`` the lookup is status-agnostic and returns the
        OLDEST matching row — which is what callers deduplicating « does ANY
        row exist » want, but the wrong answer for callers that need the LIVE
        row when an older terminal one (``absorbed`` / ``fallback_episodes``)
        shares the same coordinates.

        Args:
            followed_id: FK to the ``followed_series`` row.
            kind: ``"movie"``, ``"episode"`` or ``"season"``.
            season: Season number, or ``None``.
            episode: Episode number, or ``None``.
            statuses: When given, only rows whose ``status`` is in this tuple
                match — e.g. pass the open statuses to find the LIVE row and
                skip older closed rows with the same coordinates.

        Returns:
            The first matching :class:`WantedItem` if found, else ``None``.
        """
        self._conn.row_factory = sqlite3.Row
        query = """
            SELECT id, followed_id, media_ref_json, kind, season, episode,
                   status, criteria_json, enqueued_at, last_search_at, attempts,
                   grabbed_hash, last_search_outcome, last_search_found, last_search_refusals_json,
                   outage_streak, carried,
                   absorbed_by, trigger
            FROM wanted
            WHERE followed_id = ?
              AND kind = ?
              AND season IS ?
              AND episode IS ?
            """
        params: tuple[object, ...] = (followed_id, kind, season, episode)
        if statuses is not None:
            placeholders = ", ".join("?" for _ in statuses)
            query += f" AND status IN ({placeholders})"
            params += tuple(statuses)
        query += " ORDER BY id LIMIT 1"
        row = self._conn.execute(query, params).fetchone()
        return _row_to_wanted(row) if row is not None else None
