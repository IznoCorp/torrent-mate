"""``cross_seed_publication`` sub-store (migration 033).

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

from personalscraper.acquire.domain import CrossSeedPublication, CrossSeedPublicationState

_COLUMNS = (
    "source_hash, tracker, state, info_hash, site_hash, site_id, title, sheet_digest, asked_by, "
    "prepared_at, sent_at, answered_at, followed_at"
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

    def waiting(self, followed_before: float) -> list[CrossSeedPublication]:
        """Return the publications the tracker has yet to list, due for a question.

        Args:
            followed_before: A publication asked about at or after this instant is left out.

        Returns:
            Those ``sent`` or ``unanswered``, never asked about or last asked before *followed_before*.
        """
        return self._select(
            "WHERE state IN ('sent', 'unanswered') AND (followed_at IS NULL OR followed_at < ?)",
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

        Returns:
            ``False``, writing nothing, when the earlier one is ``sending``, ``unanswered``, ``sent`` or
            ``listed``: it may be online.
        """
        with self._write_tx(self._conn):
            cursor = self._conn.execute(
                """
                INSERT INTO cross_seed_publication
                    (source_hash, tracker, state, title, sheet_digest, asked_by, prepared_at)
                VALUES (?, ?, 'prepared', ?, ?, ?, ?)
                ON CONFLICT(source_hash, tracker) DO UPDATE SET
                    state = 'prepared', info_hash = NULL, site_hash = NULL, site_id = NULL,
                    title = excluded.title, sheet_digest = excluded.sheet_digest, asked_by = excluded.asked_by,
                    prepared_at = excluded.prepared_at, sent_at = NULL, answered_at = NULL, followed_at = NULL
                WHERE state IN ('prepared', 'refused')
                """,
                (source_hash.lower(), tracker, title, sheet_digest, asked_by, at),
            )
        return cursor.rowcount == 1

    def built(self, source_hash: str, tracker: str, info_hash: str) -> bool:
        """Record the hash of the torrent built for a prepared publication.

        Args:
            source_hash: The origin's info-hash.
            tracker: The tracker.
            info_hash: The built torrent's info-hash.

        Returns:
            ``True`` when the publication was ``prepared``.
        """
        return self._move(source_hash, tracker, ("prepared",), "info_hash = ?", (info_hash.lower(),))

    def claim_sending(self, source_hash: str, tracker: str, at: float) -> bool:
        """Take the right to send a prepared publication, committed before the request leaves.

        Args:
            source_hash: The origin's info-hash.
            tracker: The tracker.
            at: When it is sent.

        Returns:
            ``True`` for the one caller that moved it from ``prepared`` to ``sending``. Inside a
            :meth:`~personalscraper.acquire.store.ConcreteAcquireStore.transaction` block nothing is
            committed yet, so a caller must not claim there.
        """
        return self._move(source_hash, tracker, ("prepared",), "state = 'sending', sent_at = ?", (at,))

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

        Args:
            source_hash: The origin's info-hash.
            tracker: The tracker.
            at: When that was known.
            site_id: The tracker's identifier of the torrent.
            site_hash: The tracker's own info-hash, when it differs from the one built.

        Returns:
            ``True`` when the publication was ``sending`` or ``unanswered``.
        """
        theirs = site_hash.lower() if site_hash is not None else None
        return self._move(
            source_hash,
            tracker,
            ("sending", "unanswered"),
            "state = 'sent', answered_at = ?, site_id = ?, site_hash = ?",
            (at, site_id, theirs),
        )

    def answered_refused(self, source_hash: str, tracker: str, at: float) -> bool:
        """Record that the publication is known not to be online.

        The tracker refused it, or it stopped before the sending.

        Args:
            source_hash: The origin's info-hash.
            tracker: The tracker.
            at: When that was known.

        Returns:
            ``True`` when the publication was ``prepared``, ``sending`` or ``unanswered``.
        """
        return self._move(
            source_hash,
            tracker,
            ("prepared", "sending", "unanswered"),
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

    def listed(self, source_hash: str, tracker: str) -> bool:
        """Record that the tracker lists the publication.

        Args:
            source_hash: The origin's info-hash.
            tracker: The tracker.

        Returns:
            ``True`` when the publication was ``sent`` or ``unanswered``.
        """
        return self._move(source_hash, tracker, ("sent", "unanswered"), "state = 'listed'", ())

    def followed(self, source_hash: str, tracker: str, at: float) -> bool:
        """Date the last question asked about a publication the tracker has yet to list.

        Args:
            source_hash: The origin's info-hash.
            tracker: The tracker.
            at: When it was asked.

        Returns:
            ``True`` when the publication was ``sent`` or ``unanswered``.
        """
        return self._move(source_hash, tracker, ("sent", "unanswered"), "followed_at = ?", (at,))
