"""``suggestion`` sub-store (K3 P11c, migration 028; each source's last outcome, 044; ``details_at``, 045).

The deck of titles worth following that ``acquisition-suggestions-refresh`` builds from the
providers' recommendations. A refresh replaces the whole deck in one transaction; a read pages
it by the row's own rising key.

``seed_key`` holds every title that recommends the card, the one it is shown under first, separated by a space
(no provider's id holds one).

Lives in its own module to keep ``store.py`` from growing — same pattern as
``_candidate_store.py``. Reads are lock-free (WAL); writes use ``BEGIN IMMEDIATE`` via the
shared ``_write_tx`` context manager.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Collection, Mapping, Sequence
from contextlib import AbstractContextManager
from typing import cast

from personalscraper.acquire.domain import FollowKind, SourceOutcome, SourceOutcomeRow, SuggestionReason, SuggestionRow

_COLUMNS = (
    "id, provider, provider_id, kind, title, year, rating, poster, reason, seed_key, refreshed_at, external_ids,"
    " details_at"
)


def undetailed_rows(conn: sqlite3.Connection) -> list[SuggestionRow]:
    """Return the deck's rows whose title and poster TMDB has not answered for yet (migration 045).

    Args:
        conn: A connection to ``acquire.db``, read-only or not.

    Returns:
        The rows with no ``details_at``, in deck order (``id`` populated).
    """
    rows = conn.execute(
        f"SELECT {_COLUMNS} FROM suggestion WHERE details_at IS NULL ORDER BY id"  # noqa: S608 — constant columns
    ).fetchall()
    return [_to_row(r) for r in rows]


class _SuggestionSubStore:
    """Writer + reader for the ``suggestion`` table."""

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

    def replace_deck(self, rows: Sequence[SuggestionRow], *, asked_seeds: Mapping[str, int] | None = None) -> None:
        """Replace the whole deck with ``rows`` and note the seeds asked, in one transaction.

        The rows take rising keys in the order given, all later than any key a previous deck
        held (the key is never reused), so a cursor of an older deck lands before every row of
        this one.

        Args:
            rows: The new deck, in the order it is shown; each ``(provider, provider_id, kind)``
                unique within it. An empty sequence clears the deck.
            asked_seeds: The seeds this refresh asked, ``seed_key`` → unix time, written over what
                the table held for them; the seeds not named keep their time. ``None`` or empty
                writes none.

        Raises:
            sqlite3.IntegrityError: On a duplicate title or a value the table refuses, after the
                rollback: the previous deck stands.
        """
        with self._write_tx(self._conn):
            self._conn.execute("DELETE FROM suggestion")
            self._insert(rows)
            if asked_seeds:
                self._conn.executemany(
                    "INSERT OR REPLACE INTO suggestion_seed (seed_key, asked_at) VALUES (?, ?)",
                    list(asked_seeds.items()),
                )

    def append(self, rows: Sequence[SuggestionRow]) -> None:
        """Add cards after those the deck holds, in one transaction.

        Args:
            rows: The cards, none of them in the deck.

        Raises:
            sqlite3.IntegrityError: On a title already held, after the rollback.
        """
        if not rows:
            return
        with self._write_tx(self._conn):
            self._insert(rows)

    def _insert(self, rows: Sequence[SuggestionRow]) -> None:
        """Write cards, inside the caller's transaction.

        Args:
            rows: The cards, in the order they take their keys.
        """
        self._conn.executemany(
            """
            INSERT INTO suggestion
              (provider, provider_id, kind, title, year, rating, poster, reason, seed_key, refreshed_at,
               external_ids, details_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    r.provider,
                    r.provider_id,
                    r.kind,
                    r.title,
                    r.year,
                    r.rating,
                    r.poster,
                    r.reason,
                    _seeds_told(r),
                    r.refreshed_at,
                    json.dumps(r.external_ids, sort_keys=True),
                    r.details_at,
                )
                for r in rows
            ],
        )

    def seen(self, account_id: str) -> dict[tuple[str, str, str], int]:
        """Return what an account has been shown, and in which round.

        Args:
            account_id: The account.

        Returns:
            The round of each title marked, by ``(provider, provider_id, kind)``.
        """
        rows = self._conn.execute(
            "SELECT provider, provider_id, kind, round FROM suggestion_seen WHERE account_id = ?", (account_id,)
        ).fetchall()
        return {(row[0], row[1], row[2]): row[3] for row in rows}

    def mark_seen(self, account_id: str, keys: Sequence[tuple[str, str, str]]) -> None:
        """Mark titles as shown to an account, in a round after every earlier one, in one transaction.

        Args:
            account_id: The account.
            keys: The titles, ``(provider, provider_id, kind)``.
        """
        with self._write_tx(self._conn):
            (latest,) = self._conn.execute(
                "SELECT COALESCE(MAX(round), 0) FROM suggestion_seen WHERE account_id = ?", (account_id,)
            ).fetchone()
            self._conn.executemany(
                "INSERT INTO suggestion_seen (account_id, provider, provider_id, kind, round) VALUES (?, ?, ?, ?, ?)"
                " ON CONFLICT (account_id, provider, provider_id, kind) DO UPDATE SET round = excluded.round",
                [(account_id, *key, latest + 1) for key in keys],
            )

    def forget_seen(self, account_id: str, keys: Sequence[tuple[str, str, str]]) -> None:
        """Forget that titles were shown to an account, in one transaction.

        Args:
            account_id: The account.
            keys: The titles.
        """
        with self._write_tx(self._conn):
            self._conn.executemany(
                "DELETE FROM suggestion_seen WHERE account_id = ? AND provider = ? AND provider_id = ? AND kind = ?",
                [(account_id, *key) for key in keys],
            )

    def remember_seeds(self, asked_seeds: Mapping[str, int]) -> None:
        """Record when seeds were answered for, the deck left as it is (row 924).

        A refresh whose sources answered with nothing the deck can show keeps the previous deck, yet the seeds it
        asked go to the back of the line: the next run asks the others instead of the same head again.

        Args:
            asked_seeds: ``seed_key`` → the unix time a source answered for it.
        """
        if not asked_seeds:
            return
        with self._write_tx(self._conn):
            self._conn.executemany(
                "INSERT OR REPLACE INTO suggestion_seed (seed_key, asked_at) VALUES (?, ?)",
                list(asked_seeds.items()),
            )

    def withdraw(self, seeds: Collection[str], gone: Collection[int], moved: Sequence[SuggestionRow]) -> None:
        """Forget seeds nothing holds nor follows any more, with what they alone brought, in one transaction.

        Args:
            seeds: The ``seed_key`` of each.
            gone: The keys of the cards no other title recommends: they leave the deck.
            moved: The cards another title still recommends (``id`` set), under their new seeds and reason; their
                place in the deck is kept.
        """
        with self._write_tx(self._conn):
            self._conn.executemany("DELETE FROM suggestion_seed WHERE seed_key = ?", [(seed,) for seed in seeds])
            self._conn.executemany("DELETE FROM suggestion WHERE id = ?", [(row_id,) for row_id in gone])
            self._conn.executemany(
                "UPDATE suggestion SET seed_key = ?, reason = ? WHERE id = ?",
                [(_seeds_told(row), row.reason, row.id) for row in moved],
            )

    def seeds_asked_at(self) -> dict[str, int]:
        """Return when each seed was last asked.

        Returns:
            ``seed_key`` → the unix time of the last refresh in which a provider answered for the
            seed; a seed never asked is absent.
        """
        rows = self._conn.execute("SELECT seed_key, asked_at FROM suggestion_seed").fetchall()
        return {str(key): int(asked_at) for key, asked_at in rows}

    def after(self, cursor: int | None, limit: int) -> list[SuggestionRow]:
        """Return the deck's rows past a key, in the order they are shown.

        Args:
            cursor: The key of the last row already read, ``None`` to start at the head.
            limit: The most rows to return.

        Returns:
            At most ``limit`` rows with a key above ``cursor`` (``id`` populated), oldest key
            first; empty at the end of the deck, or when no refresh ever ran.
        """
        rows = self._conn.execute(
            f"SELECT {_COLUMNS} FROM suggestion WHERE id > ? ORDER BY id LIMIT ?",  # noqa: S608 — a constant column list
            (-1 if cursor is None else cursor, limit),
        ).fetchall()
        return [_to_row(r) for r in rows]

    def card(self, provider: str, provider_id: str, kind: str) -> SuggestionRow | None:
        """Read the deck's row of a title.

        Args:
            provider: The provider that recommended it.
            provider_id: Its id at that provider.
            kind: ``"movie"`` or ``"show"``.

        Returns:
            The row bearing the three, ``None`` when the deck has none.
        """
        row = self._conn.execute(
            f"SELECT {_COLUMNS} FROM suggestion WHERE provider = ? AND provider_id = ? AND kind = ?",  # noqa: S608 — idem
            (provider, provider_id, kind),
        ).fetchone()
        return None if row is None else _to_row(tuple(row))

    def undetailed(self) -> list[SuggestionRow]:
        """Return the deck's rows whose title and poster TMDB has not answered for yet (migration 045).

        Returns:
            The rows with no ``details_at``, in deck order (``id`` populated).
        """
        return undetailed_rows(self._conn)

    def set_details(
        self, row_id: int, *, title: str, poster: str | None, external_ids: Mapping[str, str], details_at: int
    ) -> None:
        """Write what TMDB answered for one card: its title, poster and ids, and when (migration 045).

        Args:
            row_id: The card's key.
            title: The title to show (TMDB's, or the provider's when TMDB knows the id not).
            poster: The poster's address, ``None`` when none is known.
            external_ids: The card's ids beside ``provider_id``.
            details_at: The unix time TMDB answered.
        """
        with self._write_tx(self._conn):
            self._conn.execute(
                "UPDATE suggestion SET title = ?, poster = ?, external_ids = ?, details_at = ? WHERE id = ?",
                (title, poster, json.dumps(dict(external_ids), sort_keys=True), details_at, row_id),
            )

    def source(self) -> str | None:
        """Return the source that fed the deck: the provider of its first row.

        A refresh fills the deck from one source alone (the first that answers), so every row bears the same.

        Returns:
            The provider's name; ``None`` when the deck is empty.
        """
        row = self._conn.execute("SELECT provider FROM suggestion ORDER BY id LIMIT 1").fetchone()
        return None if row is None else str(row[0])

    def record_outcomes(self, rows: Sequence[SourceOutcomeRow]) -> None:
        """Write how the refresh's ask of each source ended, over what the table held for them (migration 044).

        Args:
            rows: One row per source the refresh asked; a source not named keeps its row.
        """
        with self._write_tx(self._conn):
            self._conn.executemany(
                "INSERT OR REPLACE INTO suggestion_source (provider, outcome, http_status, asked_at)"
                " VALUES (?, ?, ?, ?)",
                [(r.provider, r.outcome, r.http_status, r.asked_at) for r in rows],
            )

    def outcomes(self) -> dict[str, SourceOutcomeRow]:
        """Return how the last refresh that asked each source ended.

        Returns:
            ``provider`` → its row; a source no refresh asked is absent.
        """
        rows = self._conn.execute("SELECT provider, outcome, http_status, asked_at FROM suggestion_source").fetchall()
        return {
            str(provider): SourceOutcomeRow(
                provider=str(provider),
                outcome=cast(SourceOutcome, outcome),
                http_status=cast("int | None", http_status),
                asked_at=int(asked_at),
            )
            for provider, outcome, http_status, asked_at in rows
        }

    def refreshed_at(self) -> int | None:
        """Return when the deck was last refreshed.

        Returns:
            The unix time of the refresh that wrote the deck; ``None`` when the deck is empty
            (never refreshed, or a refresh that found nothing).
        """
        value = self._conn.execute("SELECT MAX(refreshed_at) FROM suggestion").fetchone()[0]
        return None if value is None else int(value)


def _seeds_told(row: SuggestionRow) -> str:
    """Write the titles that recommend a card, as ``seed_key`` stores them.

    Args:
        row: The card.

    Returns:
        Their keys, the card's own first.
    """
    return " ".join((row.seed_key, *row.also_seeds))


def _to_row(row: tuple[object, ...]) -> SuggestionRow:
    """Map a ``suggestion`` row, columns in :data:`_COLUMNS` order, to a :class:`SuggestionRow`.

    Args:
        row: The selected columns.

    Returns:
        The frozen row, its ``id`` set.
    """
    (
        row_id,
        provider,
        provider_id,
        kind,
        title,
        year,
        rating,
        poster,
        reason,
        seed_key,
        refreshed_at,
        external_ids,
        details_at,
    ) = row
    own, *others = cast(str, seed_key).split(" ")
    return SuggestionRow(
        id=cast(int, row_id),
        provider=cast(str, provider),
        provider_id=cast(str, provider_id),
        kind=cast(FollowKind, kind),
        title=cast(str, title),
        year=cast("int | None", year),
        rating=cast("float | None", rating),
        poster=cast("str | None", poster),
        reason=cast(SuggestionReason, reason),
        seed_key=own,
        also_seeds=tuple(others),
        refreshed_at=cast(int, refreshed_at),
        external_ids=cast("dict[str, str]", json.loads(cast(str, external_ids))),
        details_at=cast("int | None", details_at),
    )
