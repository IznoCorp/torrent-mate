"""The queue of asked runs in ``app.db`` — rows ↔ :class:`~personalscraper.app.supervisor.model.RunRequest`.

Nothing more: no rule lives here (what joins what, which move is legal — those are the model's,
asked by the services). The base keeps its own constraints (the kind, the state and the settlement are
closed sets) and lets them surface as ``sqlite3.IntegrityError``.

The connection is in autocommit mode (``isolation_level=None``): a single statement commits on its
own, and a service that needs several calls to be one act wraps them in
:meth:`~personalscraper.app.store.store.AppStore.immediate`.

The connection is shared by the web's threads: every public method holds the store's lock.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from typing import Any, Final

from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.supervisor.ids import RunUid
from personalscraper.app.supervisor.model import (
    Lane,
    RequestState,
    RunKind,
    RunRequest,
    RunTrigger,
    Settlement,
    WaitReason,
)
from personalscraper.core.identity import ItemId
from personalscraper.core.sqlite import serialised

_COLUMNS: Final = (
    "uid, kind, trigger, options_json, asked_by, asked_at, state, admitted_at, worker_pid,"
    " heartbeat_at, settled_at, settlement, wait_reason, child_pid, outcome_json"
)

#: The columns :meth:`QueueRepository.save` writes: every one but the child's pid and the outcome, which only
#: :meth:`QueueRepository.record_child` and :meth:`QueueRepository.record_outcome` write, so a copy read before
#: the worker wrote them never erases them.
_SAVED: Final = _COLUMNS.rsplit(",", 2)[0]

#: Oldest ask first; the row id breaks a tie in insertion order.
_FIFO: Final = "ORDER BY asked_at, rowid"


def _request(row: tuple[Any, ...]) -> RunRequest:
    """Build a request from a ``run_request`` row selected with ``_COLUMNS``.

    Args:
        row: The row.

    Returns:
        The request.
    """
    (uid, kind, trigger, options_json, asked_by, asked_at, state, admitted_at, worker_pid, heartbeat_at) = row[:10]
    settled_at, settlement, wait_reason, child_pid, outcome_json = row[10:]
    return RunRequest(
        uid=RunUid(str(uid)),
        kind=RunKind(kind),
        trigger=RunTrigger(trigger),
        options_json=str(options_json),
        asked_by=AccountId(str(asked_by)),
        asked_at=float(asked_at),
        state=RequestState(state),
        admitted_at=None if admitted_at is None else float(admitted_at),
        worker_pid=None if worker_pid is None else int(worker_pid),
        heartbeat_at=None if heartbeat_at is None else float(heartbeat_at),
        settled_at=None if settled_at is None else float(settled_at),
        settlement=None if settlement is None else Settlement(settlement),
        wait_reason=None if wait_reason is None else WaitReason(wait_reason),
        child_pid=None if child_pid is None else int(child_pid),
        outcome_json=None if outcome_json is None else str(outcome_json),
    )


def _values(request: RunRequest) -> tuple[object, ...]:
    """The columns of a request, in ``_COLUMNS`` order.

    Args:
        request: The request.

    Returns:
        Its column values.
    """
    return (
        request.uid,
        request.kind.value,
        request.trigger.value,
        request.options_json,
        request.asked_by,
        request.asked_at,
        request.state.value,
        request.admitted_at,
        request.worker_pid,
        request.heartbeat_at,
        request.settled_at,
        None if request.settlement is None else request.settlement.value,
        None if request.wait_reason is None else request.wait_reason.value,
        request.child_pid,
        request.outcome_json,
    )


def _lane_clause(lane: Lane | None) -> tuple[str, tuple[str, ...]]:
    """The ``AND kind IN (…)`` clause that narrows a read to one lane's kinds.

    Args:
        lane: The lane, or ``None`` for every kind.

    Returns:
        The clause (empty for every kind, else leading with ``AND``) and its parameters.
    """
    if lane is None:
        return "", ()
    kinds = tuple(kind.value for kind in lane.kinds)
    return f" AND kind IN ({', '.join('?' * len(kinds))})", kinds


class QueueRepository:
    """The ``run_request`` rows over one ``app.db`` connection it is GIVEN; it opens nothing."""

    def __init__(self, conn: sqlite3.Connection, *, lock: threading.RLock | None = None) -> None:
        """Wrap an open, migrated ``app.db`` connection.

        Args:
            conn: The connection, in autocommit mode.
            lock: The lock every user of ``conn`` holds around it (the store's); a lock of
                its own when ``conn`` is this repository's alone.
        """
        self._conn = conn
        self._lock = lock if lock is not None else threading.RLock()

    @serialised
    def insert(self, request: RunRequest) -> None:
        """Store a new request.

        Args:
            request: The request, as :meth:`RunRequest.ask` made it; it is then read in its stored state.

        Raises:
            sqlite3.IntegrityError: If its uid is already taken.
        """
        self._conn.execute(
            f"INSERT INTO run_request ({_COLUMNS}) VALUES ({', '.join('?' * 15)})",  # noqa: S608 — fixed columns
            _values(request),
        )
        request.read_state = request.state

    @serialised
    def get(self, uid: RunUid) -> RunRequest | None:
        """One request by uid.

        Args:
            uid: Its key.

        Returns:
            The request, or ``None``.
        """
        row = self._conn.execute(
            f"SELECT {_COLUMNS} FROM run_request WHERE uid = ?",  # noqa: S608 — fixed columns
            (uid,),
        ).fetchone()
        return None if row is None else _request(row)

    @serialised
    def add_joiner(self, uid: RunUid, account_id: AccountId) -> None:
        """Keep that an account asked a request somebody else had asked first.

        Args:
            uid: The request.
            account_id: The account that joined it.
        """
        self._conn.execute("INSERT OR IGNORE INTO run_joiner (uid, account_id) VALUES (?, ?)", (uid, account_id))

    @serialised
    def joined(self, uid: RunUid, account_id: AccountId) -> bool:
        """Whether an account joined a request.

        Args:
            uid: The request.
            account_id: The account.

        Returns:
            ``True`` when it did.
        """
        row = self._conn.execute(
            "SELECT 1 FROM run_joiner WHERE uid = ? AND account_id = ?", (uid, account_id)
        ).fetchone()
        return row is not None

    @serialised
    def first_queued(self, lane: Lane | None = None) -> RunRequest | None:
        """The head of the queue: the oldest request still queued.

        Passes held to rows are the exception: when one is the oldest, the latest asked of them is taken.

        Args:
            lane: Read only this lane's requests; every kind when ``None``.

        Returns:
            The request, or ``None`` when nothing waits.
        """
        clause, kinds = _lane_clause(lane)
        row = self._conn.execute(
            f"SELECT {_COLUMNS} FROM run_request WHERE state = ?{clause} {_FIFO} LIMIT 1",  # noqa: S608 — fixed clauses
            (RequestState.QUEUED.value, *kinds),
        ).fetchone()
        head = None if row is None else _request(row)
        if head is None or not head.holds_rows:
            return head
        # WHAT A PERSON TAPPED LAST GOES FIRST: among the passes held to rows, the latest asked, the last written
        # of two at one instant.
        return max((one for one in reversed(self.queued(lane)) if one.holds_rows), key=lambda one: one.asked_at)

    @serialised
    def queued(self, lane: Lane | None = None) -> tuple[RunRequest, ...]:
        """Every request still queued, in FIFO order (oldest ask first, insertion order on a tie).

        Args:
            lane: Read only this lane's requests; every kind when ``None``.

        Returns:
            The queued requests; empty when nothing waits.
        """
        clause, kinds = _lane_clause(lane)
        rows = self._conn.execute(
            f"SELECT {_COLUMNS} FROM run_request WHERE state = ?{clause} {_FIFO}",  # noqa: S608 — fixed clauses
            (RequestState.QUEUED.value, *kinds),
        ).fetchall()
        return tuple(_request(row) for row in rows)

    @serialised
    def running(self, lane: Lane | None = None) -> list[RunRequest]:
        """Every request being run, oldest ask first.

        Args:
            lane: Read only this lane's requests; every kind when ``None``.

        Returns:
            The running requests.
        """
        clause, kinds = _lane_clause(lane)
        rows = self._conn.execute(
            f"SELECT {_COLUMNS} FROM run_request WHERE state = ?{clause} {_FIFO}",  # noqa: S608 — fixed clauses
            (RequestState.RUNNING.value, *kinds),
        ).fetchall()
        return [_request(row) for row in rows]

    @serialised
    def queued_like(self, kind: RunKind, options_json: str, item_id: ItemId | None) -> RunRequest | None:
        """The oldest queued request an ask of this kind and options could join.

        A rescrape is matched on its item; a cross-seed on its act, hash and tracker; every other kind on its
        canonical options. The model's :meth:`RunRequest.joins` stays the rule: this only narrows the rows it is
        asked about.

        Args:
            kind: The kind of the ask.
            options_json: Its canonical options.
            item_id: Its item, for a rescrape; ``None`` for any other kind.

        Returns:
            The request, or ``None`` (always, for a rescrape with no item: it joins nothing).
        """
        if kind is RunKind.RESCRAPE and item_id is None:
            return None
        params: tuple[str | int | None, ...]
        if kind is RunKind.CROSS_SEED:
            asked = json.loads(options_json)
            # ``IS``: an ask for every tracker has a null one, which ``=`` matches to nothing.
            # A row stored before the act existed has none: it is a search.
            clause = (
                "json_extract(options_json, '$.info_hash') = ? AND json_extract(options_json, '$.tracker') IS ?"
                " AND coalesce(json_extract(options_json, '$.act'), 'search') = ?"
            )
            params = (asked["info_hash"], asked["tracker"], asked["act"])
        elif item_id is None:
            clause, params = "options_json = ?", (options_json,)
        else:
            clause, params = "json_extract(options_json, '$.item_id') = ?", (item_id,)
        row = self._conn.execute(
            f"SELECT {_COLUMNS} FROM run_request WHERE state = ? AND kind = ? AND {clause} {_FIFO} LIMIT 1",  # noqa: S608 — interpolates fixed columns and one of the three clause literals chosen above
            (RequestState.QUEUED.value, kind.value, *params),
        ).fetchone()
        return None if row is None else _request(row)

    @serialised
    def open_like(self, kind: RunKind, options_json: str) -> RunRequest | None:
        """The oldest request of this kind and these options still queued or running.

        Args:
            kind: The kind.
            options_json: The canonical options.

        Returns:
            The request, or ``None``.
        """
        row = self._conn.execute(
            f"SELECT {_COLUMNS} FROM run_request WHERE kind = ? AND options_json = ? AND state IN (?, ?)"  # noqa: S608 — fixed columns
            f" {_FIFO} LIMIT 1",
            (kind.value, options_json, RequestState.QUEUED.value, RequestState.RUNNING.value),
        ).fetchone()
        return None if row is None else _request(row)

    @serialised
    def open_picks(self, wanted_id: int) -> tuple[RunRequest, ...]:
        """The requests by which a person picked a release for a wanted row, still queued or running.

        Args:
            wanted_id: The row of ``acquire.db``.

        Returns:
            Them, oldest ask first.
        """
        rows = self._conn.execute(
            f"SELECT {_COLUMNS} FROM run_request WHERE kind = ? AND state IN (?, ?)"  # noqa: S608 — fixed columns
            f" AND json_extract(options_json, '$.wanted_id') = ? {_FIFO}",
            (RunKind.ACQUISITION.value, RequestState.QUEUED.value, RequestState.RUNNING.value, wanted_id),
        ).fetchall()
        return tuple(_request(row) for row in rows)

    @serialised
    def picker_of(self, wanted_id: int) -> str | None:
        """The account that last picked a release for a wanted row by hand.

        Args:
            wanted_id: The row of ``acquire.db``.

        Returns:
            The account; ``None`` when no request kept names one.
        """
        row = self._conn.execute(
            "SELECT asked_by FROM run_request WHERE kind = ? AND json_extract(options_json, '$.wanted_id') = ?"
            " ORDER BY asked_at DESC, rowid DESC LIMIT 1",
            (RunKind.ACQUISITION.value, wanted_id),
        ).fetchone()
        return None if row is None or row[0] is None else str(row[0])

    @serialised
    def open_for_tunnel(self, tunnel_id: str) -> tuple[RunRequest, ...]:
        """Every request of a tunnel still queued or running, oldest ask first: the ones an ask for it may join.

        :meth:`RunRequest.joins` stays the rule: this only narrows the rows it is asked about. A tunnel
        has two at most: the one running, and a rescrape, or the relaunch of its block, queued behind it.

        Args:
            tunnel_id: The tunnel.

        Returns:
            The requests; empty when nothing of that tunnel is queued or running.
        """
        rows = self._conn.execute(
            f"SELECT {_COLUMNS} FROM run_request WHERE kind = ? AND state IN (?, ?)"  # noqa: S608 — fixed columns
            f" AND json_extract(options_json, '$.tunnel_id') = ? {_FIFO}",
            (RunKind.TUNNEL.value, RequestState.QUEUED.value, RequestState.RUNNING.value, tunnel_id),
        ).fetchall()
        return tuple(_request(row) for row in rows)

    @serialised
    def touch_heartbeat(self, uid: RunUid, now: float) -> bool:
        """Record a sign of life of a running request's worker; a request that is not running is left alone.

        Args:
            uid: The request's key.
            now: The epoch of the heartbeat.

        Returns:
            ``True`` when a running request's heartbeat was written; ``False`` when nothing matched
            (unknown, queued or settled).
        """
        cursor = self._conn.execute(
            "UPDATE run_request SET heartbeat_at = ? WHERE uid = ? AND state = ?",
            (now, uid, RequestState.RUNNING.value),
        )
        return cursor.rowcount == 1

    @serialised
    def record_child(self, uid: RunUid, pid: int) -> bool:
        """Record the process a running request's worker spawned to run its command.

        A targeted write, never :meth:`save`: the worker and the supervisor both write the row, and
        neither may carry the other's field over a stale copy.

        Args:
            uid: The request's key.
            pid: The child's process id.

        Returns:
            ``True`` when a running request's child was recorded; ``False`` when nothing matched
            (unknown, queued or settled).
        """
        cursor = self._conn.execute(
            "UPDATE run_request SET child_pid = ? WHERE uid = ? AND state = ?",
            (pid, uid, RequestState.RUNNING.value),
        )
        return cursor.rowcount == 1

    @serialised
    def record_outcome(self, uid: RunUid, outcome_json: str | None) -> bool:
        """Record what became of a running act: a targeted write, as :meth:`record_child`.

        Args:
            uid: The request's key.
            outcome_json: What its worker says of it; ``None`` when it found it could not begin after all.

        Returns:
            ``True`` when a running request's outcome was recorded.
        """
        cursor = self._conn.execute(
            "UPDATE run_request SET outcome_json = ? WHERE uid = ? AND state = ?",
            (outcome_json, uid, RequestState.RUNNING.value),
        )
        return cursor.rowcount == 1

    @serialised
    def say_end_again(self, uid: RunUid, outcome_json: str, settlement: Settlement, now: float) -> None:
        """Put right the end of an act already settled: its worker died, and what became of it was found since.

        Args:
            uid: The request's key.
            outcome_json: What became of it.
            settlement: How it settles.
            now: The epoch it was found, from which its end is listed.
        """
        self._conn.execute(
            "UPDATE run_request SET outcome_json = ?, settlement = ?, settled_at = ? WHERE uid = ? AND state = ?",
            (outcome_json, settlement.value, now, uid, RequestState.SETTLED.value),
        )

    @serialised
    def open_act(self, asked_by: str, verb: str, target: str) -> RunRequest | None:
        """The act of this account, verb and target still queued or running, the oldest first.

        Args:
            asked_by: The account.
            verb: The act.
            target: What it acts on.

        Returns:
            The request, or ``None``.
        """
        row = self._conn.execute(
            f"SELECT {_COLUMNS} FROM run_request WHERE kind = ? AND state IN (?, ?) AND asked_by = ?"  # noqa: S608 — fixed columns
            f" AND json_extract(options_json, '$.verb') = ? AND json_extract(options_json, '$.target') = ?"
            f" {_FIFO} LIMIT 1",
            (RunKind.ACT.value, RequestState.QUEUED.value, RequestState.RUNNING.value, asked_by, verb, target),
        ).fetchone()
        return None if row is None else _request(row)

    @serialised
    def open_acts_on(self, tunnel_id: str) -> tuple[RunRequest, ...]:
        """The acts still queued or running on what a tunnel carries, whoever asked them, the oldest first.

        Args:
            tunnel_id: The tunnel.

        Returns:
            The requests.
        """
        rows = self._conn.execute(
            f"SELECT {_COLUMNS} FROM run_request WHERE kind = ? AND state IN (?, ?)"  # noqa: S608 — fixed columns
            f" AND json_extract(options_json, '$.tunnel_id') = ? {_FIFO}",
            (RunKind.ACT.value, RequestState.QUEUED.value, RequestState.RUNNING.value, tunnel_id),
        ).fetchall()
        return tuple(_request(row) for row in rows)

    @serialised
    def acts(self, settled_since: float) -> tuple[RunRequest, ...]:
        """The acts asked by hand: every open one, and those settled since a moment, oldest ask first.

        Args:
            settled_since: The epoch a settled act is listed from.

        Returns:
            The requests.
        """
        rows = self._conn.execute(
            f"SELECT {_COLUMNS} FROM run_request WHERE kind = ? AND (state != ? OR settled_at >= ?) {_FIFO}",  # noqa: S608 — fixed columns
            (RunKind.ACT.value, RequestState.SETTLED.value, settled_since),
        ).fetchall()
        return tuple(_request(row) for row in rows)

    @serialised
    def save(self, request: RunRequest) -> bool:
        """Write a request's every field back, if its row is still in the state it was read in.

        A compare-and-set on :attr:`RunRequest.read_state`: a copy read before another writer moved
        the request (a worker settled it, the supervisor killed it) writes nothing, so it cannot
        resurrect it.

        Args:
            request: A request that was inserted.

        Returns:
            ``True`` when it was written (it is then read in its new state); ``False`` when the
            row's state moved meanwhile and nothing was written.

        Raises:
            LookupError: If no row has its uid.
        """
        assignments = ", ".join(f"{column.strip()} = ?" for column in _SAVED.split(",")[1:])
        # A request queued again has no child nor outcome: its last worker's are not its next worker's.
        forget = ", child_pid = NULL, outcome_json = NULL" if request.state is RequestState.QUEUED else ""
        cursor = self._conn.execute(
            f"UPDATE run_request SET {assignments}{forget} WHERE uid = ? AND state = ?",  # noqa: S608 — fixed columns
            (*_values(request)[1:-2], request.uid, request.read_state.value),
        )
        if cursor.rowcount == 1:
            request.read_state = request.state
            return True
        if self._conn.execute("SELECT 1 FROM run_request WHERE uid = ?", (request.uid,)).fetchone() is None:
            raise LookupError(f"no run request {request.uid}")
        return False
