"""``library_synopsis`` sub-store (migration 055): the library's synopses in the metadata language.

Written by the daily suggestions refresh (``acquire.library_synopses``). The library's reads take them through
``read_synopses``, on a read-only connection. Same pattern as ``_suggestion_store.py``.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from contextlib import AbstractContextManager

from personalscraper.acquire.domain import FollowKind

#: A medium by one provider id: ``(kind, provider, id as text)``.
type MediumKey = tuple[str, str, str]


def settled_media(conn: sqlite3.Connection, language: str, *, empty_since: int) -> set[MediumKey]:
    """Return the media with nothing to ask: a text is held, or none was found recently.

    Args:
        conn: A connection to ``acquire.db``.
        language: The metadata language.
        empty_since: A provider that held no text before this unix time is asked again.

    Returns:
        The media, by the id they were asked by.
    """
    rows = conn.execute(
        "SELECT kind, provider, provider_id FROM library_synopsis"
        " WHERE language = ? AND (overview IS NOT NULL OR read_at >= ?)",
        (language, empty_since),
    ).fetchall()
    return {(str(kind), str(provider), str(provider_id)) for kind, provider, provider_id in rows}


class _SynopsisSubStore:
    """Writer + reader for the ``library_synopsis`` table."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        write_tx: Callable[[sqlite3.Connection], AbstractContextManager[None]],
    ) -> None:
        """Initialise with the shared connection and write-tx context manager.

        Args:
            conn: Shared :class:`sqlite3.Connection` to ``acquire.db``.
            write_tx: The ``_write_tx`` context manager from :mod:`personalscraper.acquire.store`,
                passed as a callable to avoid a circular import.
        """
        self._conn = conn
        self._write_tx = write_tx

    def settled(self, language: str, *, empty_since: int) -> set[MediumKey]:
        """Return the media with nothing to ask: a text is held, or none was found recently.

        Args:
            language: The metadata language.
            empty_since: A provider that held no text before this unix time is asked again.

        Returns:
            The media, by the id they were asked by.
        """
        return settled_media(self._conn, language, empty_since=empty_since)

    def record(
        self, kind: FollowKind, provider: str, provider_id: str, language: str, overview: str | None, read_at: int
    ) -> None:
        """Write what a provider answered for one medium, over what the table held for it.

        Args:
            kind: ``"movie"`` or ``"show"``.
            provider: The provider the medium is named by.
            provider_id: Its id there.
            language: The metadata language.
            overview: The text, ``None`` when no provider holds one in that language.
            read_at: The unix time of the answer.
        """
        with self._write_tx(self._conn):
            self._conn.execute(
                "INSERT OR REPLACE INTO library_synopsis (kind, provider, provider_id, language, overview, read_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (kind, provider, provider_id, language, overview, read_at),
            )
