"""``cross_seed_publication`` sub-store (migrations 033 and 035).

What was asked to be published, per (origin torrent, tracker), and how far it went. This module only
stores: what to write is decided by its callers. The one rule it holds itself is which state each write
may move a row from, so a late or repeated call changes nothing.

Lives in its own module to keep ``store.py`` from growing — same pattern as ``_cross_seed_pair_store.py``.
Reads are lock-free (WAL); writes use ``BEGIN IMMEDIATE`` via the shared ``_write_tx`` context manager.
Every hash is written and looked up in lower case.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import cast

from personalscraper.acquire.domain import (
    CrossSeedPublication,
    CrossSeedPublicationAct,
    CrossSeedPublicationState,
)

_COLUMNS = (
    "source_hash, tracker, state, info_hash, site_hash, site_id, title, sheet_digest, asked_by, "
    "prepared_at, sent_at, answered_at, followed_at, act, draft_id, draft_at"
)


def _row_to_publication(row: sqlite3.Row | tuple[object, ...]) -> CrossSeedPublication:
    """Map a ``cross_seed_publication`` row (selected as :data:`_COLUMNS`) to its value object.

    Args:
        row: The row, columns in the order of :data:`_COLUMNS`.

    Returns:
        The frozen :class:`CrossSeedPublication`.
    """
    return CrossSeedPublication(
        source_hash=cast(str, row[0]),
        tracker=cast(str, row[1]),
        state=cast(CrossSeedPublicationState, row[2]),
        info_hash=cast("str | None", row[3]),
        site_hash=cast("str | None", row[4]),
        site_id=cast("str | None", row[5]),
        title=cast("str | None", row[6]),
        sheet_digest=cast(str, row[7]),
        asked_by=cast(str, row[8]),
        prepared_at=cast(float, row[9]),
        sent_at=cast("float | None", row[10]),
        answered_at=cast("float | None", row[11]),
        followed_at=cast("float | None", row[12]),
        act=cast(CrossSeedPublicationAct, row[13]),
        draft_id=cast("str | None", row[14]),
        draft_at=cast("float | None", row[15]),
    )


class _PublicationSubStore:
    """Writer + reader for the ``cross_seed_publication`` table."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        write_tx: Callable[[sqlite3.Connection], AbstractContextManager[None]],
    ) -> None:
        """Initialise with the shared connection and write-tx context manager.

        Args:
            conn: Shared :class:`sqlite3.Connection` to ``acquire.db``.
            write_tx: The ``_write_tx`` context manager from
                :mod:`personalscraper.acquire.store`, passed as a callable to avoid a circular import.
        """
        self._conn = conn
        self._write_tx = write_tx

    def _select(self, where: str, params: tuple[object, ...]) -> list[CrossSeedPublication]:
        """Return the publications matching *where*, by origin then tracker.

        Args:
            where: A constant SQL clause of this module.
            params: The clause's bound values.

        Returns:
            The matching publications.
        """
        rows = self._conn.execute(
            f"SELECT {_COLUMNS} FROM cross_seed_publication {where} ORDER BY source_hash, tracker",  # noqa: S608
            params,
        ).fetchall()
        return [_row_to_publication(row) for row in rows]

    def _move(
        self,
        source_hash: str,
        tracker: str,
        states: tuple[CrossSeedPublicationState, ...],
        assignments: str,
        values: tuple[object, ...],
    ) -> bool:
        """Write one publication, only while it is in one of *states*.

        Args:
            source_hash: The origin's info-hash.
            tracker: The tracker.
            states: The states the write may move it from.
            assignments: A constant ``SET`` clause of this module.
            values: The clause's bound values.

        Returns:
            ``True`` when this call wrote it.
        """
        marks = ", ".join("?" for _ in states)
        with self._write_tx(self._conn):
            cursor = self._conn.execute(
                f"UPDATE cross_seed_publication SET {assignments} "  # noqa: S608
                f"WHERE source_hash = ? AND tracker = ? AND state IN ({marks})",
                (*values, source_hash.lower(), tracker, *states),
            )
        return cursor.rowcount == 1

    def get(self, source_hash: str, tracker: str) -> CrossSeedPublication | None:
        """Return the publication of one pair.

        Args:
            source_hash: The origin's info-hash.
            tracker: The tracker.

        Returns:
            The publication, ``None`` when this pair was never asked.
        """
        rows = self._select("WHERE source_hash = ? AND tracker = ?", (source_hash.lower(), tracker))
        return rows[0] if rows else None

    def all(self) -> list[CrossSeedPublication]:
        """Return every publication, whatever became of it.

        Returns:
            The publications, by origin then tracker.
        """
        return self._select("", ())

    def by_hash(self, info_hash: str) -> list[CrossSeedPublication]:
        """Return the publications of a torrent, by the hash built here or the tracker's own.

        Several may bear one hash: two origins holding the same files build the same torrent.

        Args:
            info_hash: The torrent's info-hash.

        Returns:
            The publications naming it.
        """
        wanted = info_hash.lower()
        return self._select("WHERE info_hash = ? OR site_hash = ?", (wanted, wanted))

    def open_ones(self) -> list[CrossSeedPublication]:
        """Return the publications that have not ended.

        Returns:
            Those ``prepared``, ``sending`` or ``unanswered``.
        """
        return self._select("WHERE state IN ('prepared', 'sending', 'unanswered')", ())

    def unfinished(self) -> list[CrossSeedPublication]:
        """Return the publications that ended but whose entry in the client is still to be dealt with.

        The pair still claims the publication's own hash: the process died before the pair was written.

        Returns:
            Those ``sent``, ``listed`` or ``refused`` with such a claim.
        """
        return self._select(
            "WHERE state IN ('sent', 'listed', 'refused') AND EXISTS (SELECT 1 FROM cross_seed_pair p "
            "WHERE p.source_hash = cross_seed_publication.source_hash AND p.tracker = cross_seed_publication.tracker "
            "AND p.attempt_hash IN (cross_seed_publication.info_hash, cross_seed_publication.site_hash))",
            (),
        )

    def open_drafts(self, tracker: str | None = None) -> list[CrossSeedPublication]:
        """Return the drafts a tracker keeps, or may still.

        Args:
            tracker: Only this tracker's; ``None`` for every tracker's.

        Returns:
            Those ``draft`` or ``draft_missing``.
        """
        return self._select(
            "WHERE state IN ('draft', 'draft_missing') AND (? IS NULL OR tracker = ?)", (tracker, tracker)
        )

    def keeps_files(self, info_hash: str) -> bool:
        """Say whether a torrent is the origin or the entry of a publication that is out, or may be.

        Those ``prepared``, ``sending``, ``unanswered``, ``draft`` or ``draft_missing``, and those
        ``sent`` or ``listed`` whose pair is neither running nor stopped: in error, or not written yet.

        Args:
            info_hash: The torrent's info-hash.

        Returns:
            ``True`` when its files must be kept.
        """
        wanted = info_hash.lower()
        row = self._conn.execute(
            "SELECT 1 FROM cross_seed_publication p WHERE (p.source_hash = ? OR p.info_hash = ? OR p.site_hash = ?) "
            "AND (p.state IN ('prepared', 'sending', 'unanswered', 'draft', 'draft_missing') "
            "OR (p.state IN ('sent', 'listed') "
            "AND NOT EXISTS (SELECT 1 FROM cross_seed_pair c WHERE c.source_hash = p.source_hash "
            "AND c.tracker = p.tracker AND c.state IN ('active', 'stopped')))) LIMIT 1",
            (wanted, wanted, wanted),
        ).fetchone()
        return row is not None

    def waiting(self, followed_before: float) -> list[CrossSeedPublication]:
        """Return the publications the tracker has yet to list, due for a question.

        Args:
            followed_before: A publication asked about at or after this instant is left out.

        Returns:
            Those ``sent``, ``unanswered`` or ``draft_missing``, never asked about or last asked before
            *followed_before*.
        """
        return self._select(
            "WHERE state IN ('sent', 'unanswered', 'draft_missing') AND (followed_at IS NULL OR followed_at < ?)",
            (followed_before,),
        )

    def prepare(
        self,
        source_hash: str,
        tracker: str,
        *,
        title: str | None,
        sheet_digest: str,
        asked_by: str,
        at: float,
        act: CrossSeedPublicationAct = "publication",
    ) -> bool:
        """Open a publication, before its torrent is built.

        An earlier ``prepared`` or ``refused`` row is replaced whole.

        Args:
            source_hash: The origin's info-hash.
            tracker: The tracker.
            title: The release name to publish, ``None`` when the origin cannot be read any more.
            sheet_digest: The digest of the sheet the person read.
            asked_by: The account that asked.
            at: When it is prepared.
            act: What is asked.

        Returns:
            ``False``, writing nothing, when the earlier one is ``sending``, ``unanswered``, ``sent`` or
            ``listed``, which may be online, or ``draft`` or ``draft_missing``, which the tracker may keep.
        """
        with self._write_tx(self._conn):
            cursor = self._conn.execute(
                """
                INSERT INTO cross_seed_publication
                    (source_hash, tracker, state, title, sheet_digest, asked_by, prepared_at, act)
                VALUES (?, ?, 'prepared', ?, ?, ?, ?, ?)
                ON CONFLICT(source_hash, tracker) DO UPDATE SET
                    state = 'prepared', info_hash = NULL, site_hash = NULL, site_id = NULL,
                    title = excluded.title, sheet_digest = excluded.sheet_digest, asked_by = excluded.asked_by,
                    prepared_at = excluded.prepared_at, sent_at = NULL, answered_at = NULL, followed_at = NULL,
                    act = excluded.act, draft_id = NULL, draft_at = NULL
                WHERE state IN ('prepared', 'refused')
                """,
                (source_hash.lower(), tracker, title, sheet_digest, asked_by, at, act),
            )
        return cursor.rowcount == 1

    def built(self, source_hash: str, tracker: str, info_hash: str, *, title: str | None = None) -> bool:
        """Record the hash of the torrent built for a prepared publication.

        Args:
            source_hash: The origin's info-hash.
            tracker: The tracker.
            info_hash: The built torrent's info-hash.
            title: The name it is sent under, when the tracker's naming rules changed the release's own;
                ``None`` keeps the one recorded at its preparation.

        Returns:
            ``True`` when the publication was ``prepared``.
        """
        if title is None:
            return self._move(source_hash, tracker, ("prepared",), "info_hash = ?", (info_hash.lower(),))
        return self._move(source_hash, tracker, ("prepared",), "info_hash = ?, title = ?", (info_hash.lower(), title))

    def claim_sending(self, source_hash: str, tracker: str, at: float) -> bool:
        """Take the right to send a prepared publication, committed before the request leaves.

        Args:
            source_hash: The origin's info-hash.
            tracker: The tracker.
            at: When it is sent.

        Returns:
            ``True`` for the one caller that moved it from ``prepared`` to ``sending``.

        Raises:
            RuntimeError: Inside a :meth:`~personalscraper.acquire.store.ConcreteAcquireStore.transaction`
                block, where nothing would be committed before the request leaves.
        """
        if self._conn.in_transaction:
            raise RuntimeError("the sending cannot be claimed inside a transaction")
        # ``acquire.db`` is ``synchronous=NORMAL``, where a power cut may lose a commit: the row would
        # then read ``prepared``, « nothing was sent ». This one commit reaches the disk before it returns
        # (``fullfsync``: on macOS ``fsync`` alone leaves it in the drive's cache).
        synchronous = self._conn.execute("PRAGMA synchronous").fetchone()[0]
        fullfsync = self._conn.execute("PRAGMA fullfsync").fetchone()[0]
        self._conn.execute("PRAGMA synchronous = FULL")
        self._conn.execute("PRAGMA fullfsync = ON")
        try:
            return self._move(source_hash, tracker, ("prepared",), "state = 'sending', sent_at = ?", (at,))
        finally:
            self._conn.execute(f"PRAGMA synchronous = {int(synchronous)}")
            self._conn.execute(f"PRAGMA fullfsync = {int(fullfsync)}")

    def answered_sent(
        self,
        source_hash: str,
        tracker: str,
        at: float,
        *,
        site_id: str | None = None,
        site_hash: str | None = None,
    ) -> bool:
        """Record that the tracker took the publication.

        A draft the person published on the site is dated by this call: ``sent_at`` is a publication's.

        Args:
            source_hash: The origin's info-hash.
            tracker: The tracker.
            at: When that was known.
            site_id: The tracker's identifier of the torrent.
            site_hash: The info-hash the tracker's answer gave, when it gave one.

        Returns:
            ``True`` when the publication was ``sending``, ``unanswered``, ``draft`` or ``draft_missing``.
        """
        theirs = site_hash.lower() if site_hash is not None else None
        return self._move(
            source_hash,
            tracker,
            ("sending", "unanswered", "draft", "draft_missing"),
            "state = 'sent', answered_at = ?, site_id = ?, site_hash = ?, "
            "sent_at = CASE WHEN state IN ('draft', 'draft_missing') THEN ? ELSE sent_at END",
            (at, site_id, theirs, at),
        )

    def site_hashed(self, source_hash: str, tracker: str, site_hash: str) -> bool:
        """Record the tracker's own hash, learnt from its torrent when its answer did not give it.

        Args:
            source_hash: The origin's info-hash.
            tracker: The tracker.
            site_hash: The info-hash of the tracker's torrent.

        Returns:
            ``True`` when the publication was ``sent`` or ``listed``.
        """
        return self._move(source_hash, tracker, ("sent", "listed"), "site_hash = ?", (site_hash.lower(),))

    def answered_refused(self, source_hash: str, tracker: str, at: float) -> bool:
        """Record that the publication is known not to be online.

        The tracker refused it, it stopped before the sending, or its draft was deleted: ``draft_at``
        then stays, and says which.

        Args:
            source_hash: The origin's info-hash.
            tracker: The tracker.
            at: When that was known.

        Returns:
            ``True`` when the publication was ``prepared``, ``sending``, ``unanswered``, ``draft`` or
            ``draft_missing``.
        """
        return self._move(
            source_hash,
            tracker,
            ("prepared", "sending", "unanswered", "draft", "draft_missing"),
            "state = 'refused', answered_at = ?",
            (at,),
        )

    def unanswered(self, source_hash: str, tracker: str) -> bool:
        """Record that the sending got no answer: it may or may not be online.

        Args:
            source_hash: The origin's info-hash.
            tracker: The tracker.

        Returns:
            ``True`` when the publication was ``sending``.
        """
        return self._move(source_hash, tracker, ("sending",), "state = 'unanswered'", ())

    def drafted(self, source_hash: str, tracker: str, *, draft_id: str | None) -> bool:
        """Record that the tracker keeps the draft sent to it: the sending's date becomes the draft's.

        Args:
            source_hash: The origin's info-hash.
            tracker: The tracker.
            draft_id: The tracker's identifier of the draft, ``None`` when nothing gave it.

        Returns:
            ``True`` when the publication was ``sending``.
        """
        return self._move(
            source_hash,
            tracker,
            ("sending",),
            "state = 'draft', draft_id = ?, draft_at = sent_at, sent_at = NULL",
            (draft_id,),
        )

    def draft_missing(self, source_hash: str, tracker: str, at: float) -> bool:
        """Record the first look that did not find a draft in its tracker's list, or could not read it.

        Args:
            source_hash: The origin's info-hash.
            tracker: The tracker.
            at: When it was looked for.

        Returns:
            ``True`` when the publication was ``sending`` or ``draft``.
        """
        return self._move(
            source_hash,
            tracker,
            ("sending", "draft"),
            "state = 'draft_missing', draft_at = COALESCE(draft_at, sent_at), sent_at = ?",
            (at,),
        )

    def draft_found(self, source_hash: str, tracker: str, *, draft_id: str | None) -> bool:
        """Record that a draft is in its tracker's list, and its identifier if none was held.

        Args:
            source_hash: The origin's info-hash.
            tracker: The tracker.
            draft_id: The identifier the list gives.

        Returns:
            ``True`` when the publication was ``draft`` or ``draft_missing``.
        """
        return self._move(
            source_hash,
            tracker,
            ("draft", "draft_missing"),
            "state = 'draft', sent_at = NULL, draft_id = COALESCE(draft_id, ?)",
            (draft_id,),
        )

    def listed(self, source_hash: str, tracker: str) -> bool:
        """Record that the tracker lists the publication.

        Args:
            source_hash: The origin's info-hash.
            tracker: The tracker.

        Returns:
            ``True`` when the publication was ``sent``, ``unanswered`` or ``draft_missing``.
        """
        return self._move(source_hash, tracker, ("sent", "unanswered", "draft_missing"), "state = 'listed'", ())

    def followed(self, source_hash: str, tracker: str, at: float) -> bool:
        """Date the last question asked about a publication the tracker has yet to list.

        Args:
            source_hash: The origin's info-hash.
            tracker: The tracker.
            at: When it was asked.

        Returns:
            ``True`` when the publication was ``sent``, ``unanswered`` or ``draft_missing``.
        """
        return self._move(source_hash, tracker, ("sent", "unanswered", "draft_missing"), "followed_at = ?", (at,))
