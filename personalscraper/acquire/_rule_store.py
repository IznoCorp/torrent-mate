"""``follow_rule`` sub-store (migration 057): the rules, their matches and what they asked for.

Lives in its own module to keep ``store.py`` from growing — same pattern as ``_suggestion_store.py``. Reads are
lock-free (WAL); writes use ``BEGIN IMMEDIATE`` via the shared ``_write_tx`` context manager. A rule deleted keeps its
row, ``deleted_at`` set, for the requests that name it: every read of the rules leaves it out.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from contextlib import AbstractContextManager

from personalscraper.acquire.domain import FollowKind
from personalscraper.acquire.follow_rules import AskFailure, FollowRule, RuleFailure, RuleKinds, RuleMatch, RuleRequest

_RULE = (
    "account_id, criterion, value, label, kinds, created_at, since_year, paused, auto_per_week, auto_since,"
    " tried_at, matched_at, failure, movie_total, movie_read, show_total, show_read, show_unread,"
    " deleted_at, id"
)
_MATCH = (
    "kind, tmdb_id, title, release_date, poster, tvdb_id, imdb_id, episodes, popularity, held_at, original_title,"
    " seasons, failed_at, auto_failure"
)
_REQUEST = "rule_id, kind, tmdb_id, automatic, requested_at, places"

#: How far ahead of now a rule's last try may be read as another run's; further, the clock was set back since.
_CLOCK_SLACK_S = 3600

#: The week's places taken: what each title took when it was asked for, and one for each season of a show that started
#: since then. A season starts the day its first episode airs, a date no search resets: the queue's own is set back to
#: now by a copy rejected or a search taken up again. It counts once something of it is asked for.
_USED_SQL = """
SELECT COALESCE(SUM(CASE q.kind
    WHEN 'movie' THEN q.requested_at > :since
    ELSE q.places * (q.requested_at > :since) + (
        SELECT COUNT(*) FROM (
            SELECT CAST(strftime('%s', MIN(e.air_date), 'utc') AS INTEGER) AS started
            FROM followed_series f JOIN catalogue_episode e
              ON e.provider = CASE WHEN json_extract(f.media_ref_json, '$.tvdb_id') IS NOT NULL
                                   THEN 'tvdb' ELSE 'tmdb' END
             AND e.provider_id = CAST(COALESCE(json_extract(f.media_ref_json, '$.tvdb_id'),
                                               json_extract(f.media_ref_json, '$.tmdb_id')) AS TEXT)
            WHERE f.id = q.followed_id AND e.season >= 1 AND EXISTS (
                SELECT 1 FROM wanted w WHERE w.followed_id = f.id AND w.season = e.season)
            GROUP BY e.season
        ) WHERE started > :since AND started > q.requested_at AND started <= :now)
    END), 0)
FROM follow_rule_request q JOIN follow_rule r ON r.id = q.rule_id
WHERE r.account_id = :account AND q.automatic = 1
"""


def _to_rule(row: Sequence[object]) -> FollowRule:
    """Map a row onto its rule.

    Args:
        row: The columns of :data:`_RULE`, in order.

    Returns:
        The rule.
    """
    values = list(row)
    values[7] = bool(values[7])
    return FollowRule(*values)  # type: ignore[arg-type]  # the columns' CHECKs are the types' own values


def _to_request(row: Sequence[object]) -> RuleRequest:
    """Map a row onto its request.

    Args:
        row: The columns of :data:`_REQUEST`, in order.

    Returns:
        The request.
    """
    values = list(row)
    values[3] = bool(values[3])
    return RuleRequest(*values)  # type: ignore[arg-type]  # the columns' CHECKs are the types' own values


class _RuleSubStore:
    """Writer + reader for the follow rules' three tables."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        write_tx: Callable[[sqlite3.Connection], AbstractContextManager[None]],
    ) -> None:
        """Initialise with the shared connection and write-tx context manager.

        Args:
            conn: Shared :class:`sqlite3.Connection` to ``acquire.db``.
            write_tx: The ``_write_tx`` context manager of :mod:`personalscraper.acquire.store`, passed as a
                callable to avoid a circular import.
        """
        self._conn = conn
        self._write_tx = write_tx

    def add(self, rule: FollowRule) -> int:
        """Store a new rule.

        Args:
            rule: The rule, with no id.

        Returns:
            Its rowid.

        Raises:
            sqlite3.IntegrityError: The account already has a standing rule on this criterion and value.
        """
        with self._write_tx(self._conn):
            cursor = self._conn.execute(
                "INSERT INTO follow_rule (account_id, criterion, value, label, kinds, created_at, since_year, paused,"
                " auto_per_week, auto_since) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    rule.account_id,
                    rule.criterion,
                    rule.value,
                    rule.label,
                    rule.kinds,
                    rule.created_at,
                    rule.since_year,
                    int(rule.paused),
                    rule.auto_per_week,
                    rule.auto_since,
                ),
            )
        assert cursor.lastrowid is not None
        return cursor.lastrowid

    def get(self, rule_id: int) -> FollowRule | None:
        """Read one standing rule.

        Args:
            rule_id: Its rowid.

        Returns:
            The rule; ``None`` when there is none, or when it was deleted.
        """
        row = self._conn.execute(
            f"SELECT {_RULE} FROM follow_rule WHERE id = ? AND deleted_at IS NULL",  # noqa: S608 — constant columns
            (rule_id,),
        ).fetchone()
        return None if row is None else _to_rule(tuple(row))

    def list_for(self, account_id: str) -> list[FollowRule]:
        """Read an account's standing rules, the newest first.

        Args:
            account_id: The account.

        Returns:
            Its rules.
        """
        rows = self._conn.execute(
            f"SELECT {_RULE} FROM follow_rule WHERE account_id = ? AND deleted_at IS NULL"  # noqa: S608 — idem
            " ORDER BY created_at DESC, id DESC",
            (account_id,),
        ).fetchall()
        return [_to_rule(tuple(row)) for row in rows]

    def due(self, tried_before: int, limit: int = -1, *, now: int) -> list[FollowRule]:
        """Read the rules to match again: standing, not paused, not tried lately, the longest untried first.

        A rule last tried well ahead of ``now`` was tried under a clock set back since: it is due.

        Args:
            tried_before: Only rules last tried before this unix time, or never.
            limit: The most rules returned; all by default.
            now: Epoch seconds.

        Returns:
            The rules.
        """
        rows = self._conn.execute(
            f"SELECT {_RULE} FROM follow_rule WHERE deleted_at IS NULL AND paused = 0"  # noqa: S608 — idem
            " AND (tried_at IS NULL OR tried_at < ? OR tried_at > ?) ORDER BY COALESCE(tried_at, 0), id LIMIT ?",
            (tried_before, now + _CLOCK_SLACK_S, limit),
        ).fetchall()
        return [_to_rule(tuple(row)) for row in rows]

    def any_due(self, tried_before: int, *, now: int) -> bool:
        """Whether a rule waits to be matched again.

        Args:
            tried_before: As :meth:`due`'s.
            now: As :meth:`due`'s.

        Returns:
            ``True`` when :meth:`due` would name one.
        """
        return bool(self.due(tried_before, 1, now=now))

    def claim(self, rule_id: int, tried_before: int, *, at: int) -> bool:
        """Take a rule for one run, so that another run at the same time leaves it.

        Args:
            rule_id: The rule.
            tried_before: As :meth:`due`'s.
            at: The run's unix time.

        Returns:
            Whether it was still due.
        """
        with self._write_tx(self._conn):
            cursor = self._conn.execute(
                "UPDATE follow_rule SET tried_at = ? WHERE id = ? AND deleted_at IS NULL AND paused = 0"
                " AND (tried_at IS NULL OR tried_at < ? OR tried_at > ?)",
                (at, rule_id, tried_before, at + _CLOCK_SLACK_S),
            )
        return cursor.rowcount > 0

    def bring_back(self, now: int) -> None:
        """Date to now what is dated ahead of it: the clock was set forward, then back.

        Left as they are, those dates would hold the week, or a title's turn, until the calendar reaches them.

        Args:
            now: Epoch seconds.
        """
        with self._write_tx(self._conn):
            for table, column in (
                ("follow_rule_request", "requested_at"),
                ("follow_rule_match", "failed_at"),
                ("follow_rule", "auto_since"),
                ("follow_rule", "matched_at"),
            ):
                self._conn.execute(
                    f"UPDATE {table} SET {column} = ? WHERE {column} > ?",  # noqa: S608 — the names above
                    (now, now),
                )

    def update(
        self,
        rule_id: int,
        *,
        kinds: RuleKinds,
        since_year: int | None,
        paused: bool,
        auto_per_week: int | None,
        auto_since: int | None,
    ) -> bool:
        """Write what a person may change of a standing rule.

        Args:
            rule_id: The rule.
            kinds: Films, shows or both.
            since_year: The first year it covers, or ``None``.
            paused: Whether it is paused.
            auto_per_week: The most it asks for by itself in a week, or ``None``.
            auto_since: When it was allowed to, or ``None``.

        Returns:
            Whether the rule stands and was written.
        """
        with self._write_tx(self._conn):
            cursor = self._conn.execute(
                "UPDATE follow_rule SET kinds = ?, since_year = ?, paused = ?, auto_per_week = ?, auto_since = ?"
                " WHERE id = ? AND deleted_at IS NULL",
                (kinds, since_year, int(paused), auto_per_week, auto_since, rule_id),
            )
        return cursor.rowcount > 0

    def delete(self, rule_id: int, at: int) -> bool:
        """Delete a rule and its matches; what it asked for stays, and still names it.

        Args:
            rule_id: The rule.
            at: The deletion's unix time.

        Returns:
            Whether it stood.
        """
        with self._write_tx(self._conn):
            cursor = self._conn.execute(
                "UPDATE follow_rule SET deleted_at = ? WHERE id = ? AND deleted_at IS NULL", (at, rule_id)
            )
            self._conn.execute("DELETE FROM follow_rule_match WHERE rule_id = ?", (rule_id,))
        return cursor.rowcount > 0

    def record_matches(
        self,
        rule_id: int,
        matches: Iterable[RuleMatch],
        *,
        at: int,
        counts: Mapping[FollowKind, tuple[int, int]],
        whole: bool,
        unread: int | None = None,
        restart: bool = False,
        covering: tuple[RuleKinds, int | None] | None = None,
    ) -> None:
        """Add what the provider gave to a rule's matches, one already there taking the newer facts.

        A title the provider no longer lists keeps its row: what was proposed does not vanish from under a reader.

        Args:
            rule_id: The rule.
            matches: What was found.
            at: When, unix time.
            counts: How many titles of a kind the provider counts, and how many were read; a kind left out keeps
                the numbers stored.
            whole: The answer was read whole: the next ask reads only what is recent or ahead.
            unread: How many shows were left out, their record not read; ``None`` when no show was read, and the
                number stored stays.
            restart: The next ask reads the whole catalogue again, whatever was read before.
            covering: The kinds and the first year the rule covered when it was read. One that covers something else
                by now was not read whole; ``None`` when it cannot have changed.
        """
        kinds, since_year = covering or (None, None)
        with self._write_tx(self._conn):
            self._conn.executemany(
                "INSERT INTO follow_rule_match (rule_id, kind, tmdb_id, title, release_date, poster, tvdb_id, imdb_id,"
                " episodes, popularity, original_title, found_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT (rule_id, kind, tmdb_id) DO UPDATE SET title = excluded.title,"
                " original_title = excluded.original_title,"
                " release_date = excluded.release_date, poster = COALESCE(excluded.poster, poster),"
                " tvdb_id = COALESCE(excluded.tvdb_id, tvdb_id), imdb_id = COALESCE(excluded.imdb_id, imdb_id),"
                " episodes = COALESCE(excluded.episodes, episodes), popularity = excluded.popularity",
                [
                    (
                        rule_id,
                        one.kind,
                        one.tmdb_id,
                        one.title,
                        one.release_date,
                        one.poster,
                        one.tvdb_id,
                        one.imdb_id,
                        one.episodes,
                        one.popularity,
                        one.original_title,
                        at,
                    )
                    for one in matches
                ],
            )
            self._conn.execute(
                "UPDATE follow_rule SET tried_at = ?, failure = NULL,"
                " movie_total = COALESCE(?, movie_total), movie_read = COALESCE(?, movie_read),"
                " show_total = COALESCE(?, show_total), show_read = COALESCE(?, show_read),"
                " show_unread = COALESCE(?, show_unread),"
                " matched_at = CASE WHEN ? THEN NULL"
                " WHEN ? AND (? IS NULL OR (kinds = ? AND since_year IS ?)) THEN ? ELSE matched_at END WHERE id = ?",
                (
                    at,
                    *counts.get("movie", (None, None)),
                    *counts.get("show", (None, None)),
                    unread,
                    int(restart),
                    int(whole),
                    kinds,
                    kinds,
                    since_year,
                    at,
                    rule_id,
                ),
            )

    def record_failure(self, rule_id: int, failure: RuleFailure, *, at: int) -> None:
        """Keep why a rule's ask of the provider gave nothing.

        Args:
            rule_id: The rule.
            failure: Why.
            at: When, unix time.
        """
        with self._write_tx(self._conn):
            self._conn.execute("UPDATE follow_rule SET tried_at = ?, failure = ? WHERE id = ?", (at, failure, rule_id))

    def matches(self, rule_id: int) -> list[RuleMatch]:
        """Read a rule's matches, the most popular first.

        Args:
            rule_id: The rule.

        Returns:
            The matches.
        """
        rows = self._conn.execute(
            f"SELECT {_MATCH} FROM follow_rule_match WHERE rule_id = ?"  # noqa: S608 — constant columns
            " ORDER BY popularity DESC, tmdb_id",
            (rule_id,),
        ).fetchall()
        return [RuleMatch(*tuple(row)) for row in rows]

    def matches_of(self, account_id: str) -> dict[int, list[RuleMatch]]:
        """Read every match of an account's standing rules at once, the most popular first.

        Args:
            account_id: The account.

        Returns:
            The matches by rule; a rule with none is absent.
        """
        rows = self._conn.execute(
            f"SELECT m.rule_id, {_MATCH} FROM follow_rule_match m JOIN follow_rule r ON r.id = m.rule_id"  # noqa: S608 — idem
            " WHERE r.account_id = ? AND r.deleted_at IS NULL ORDER BY popularity DESC, tmdb_id",
            (account_id,),
        ).fetchall()
        found: dict[int, list[RuleMatch]] = {}
        for row in rows:
            found.setdefault(int(row[0]), []).append(RuleMatch(*tuple(row)[1:]))
        return found

    def set_facts(self, rule_id: int, match: RuleMatch) -> None:
        """Keep the ids, the date and the numbers of episodes and seasons read of a match since it was found.

        Args:
            rule_id: The rule.
            match: The match, with what is known now.
        """
        with self._write_tx(self._conn):
            self._conn.execute(
                "UPDATE follow_rule_match SET tvdb_id = ?, imdb_id = ?, release_date = ?, episodes = ?, seasons = ?"
                " WHERE rule_id = ? AND kind = ? AND tmdb_id = ?",
                (
                    match.tvdb_id,
                    match.imdb_id,
                    match.release_date,
                    match.episodes,
                    match.seasons,
                    rule_id,
                    *match.key,
                ),
            )

    def mark_failed(self, rule_id: int, key: tuple[FollowKind, int], failure: AskFailure, *, at: int) -> None:
        """Keep that a rule failed to ask for a title by itself, and why: the titles not tried since come before it.

        Args:
            rule_id: The rule.
            key: The match, by kind and TMDB id.
            failure: Why.
            at: When, unix time.
        """
        with self._write_tx(self._conn):
            self._conn.execute(
                "UPDATE follow_rule_match SET failed_at = ?, auto_failure = ?"
                " WHERE rule_id = ? AND kind = ? AND tmdb_id = ?",
                (at, failure, rule_id, *key),
            )

    def clear_failure(self, rule_id: int, key: tuple[FollowKind, int]) -> None:
        """Forget why a rule had failed to ask for a title: what failed was read since, and the title has its turn.

        Args:
            rule_id: The rule.
            key: The match, by kind and TMDB id.
        """
        with self._write_tx(self._conn):
            self._conn.execute(
                "UPDATE follow_rule_match SET failed_at = NULL, auto_failure = NULL"
                " WHERE rule_id = ? AND kind = ? AND tmdb_id = ?",
                (rule_id, *key),
            )

    def mark_held(self, rule_id: int, keys: Collection[tuple[FollowKind, int]], *, at: int) -> None:
        """Remember that the library holds some of a rule's matches: they are never proposed again.

        Args:
            rule_id: The rule.
            keys: The matches, by kind and TMDB id.
            at: When it was seen, unix time; a date already kept stays.
        """
        if not keys:
            return
        with self._write_tx(self._conn):
            self._conn.executemany(
                "UPDATE follow_rule_match SET held_at = ? WHERE rule_id = ? AND kind = ? AND tmdb_id = ?"
                " AND held_at IS NULL",
                [(at, rule_id, kind, tmdb_id) for kind, tmdb_id in keys],
            )

    def record_request(self, request: RuleRequest, followed_id: int) -> None:
        """Keep that a rule asked for a title; one already kept stays as it was.

        Args:
            request: What was asked.
            followed_id: The follow made.
        """
        with self._write_tx(self._conn):
            self._conn.execute(
                "INSERT INTO follow_rule_request (rule_id, kind, tmdb_id, followed_id, automatic, requested_at,"
                " places) VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (rule_id, kind, tmdb_id) DO NOTHING",
                (
                    request.rule_id,
                    request.kind,
                    request.tmdb_id,
                    followed_id,
                    int(request.automatic),
                    request.requested_at,
                    request.places,
                ),
            )

    def requests_of(self, account_id: str) -> list[RuleRequest]:
        """Read all an account's rules ever asked for, its deleted rules' included.

        Args:
            account_id: The account.

        Returns:
            The requests, the oldest first.
        """
        rows = self._conn.execute(
            "SELECT q.rule_id, q.kind, q.tmdb_id, q.automatic, q.requested_at, q.places FROM follow_rule_request q"
            " JOIN follow_rule r ON r.id = q.rule_id WHERE r.account_id = ? ORDER BY q.requested_at, q.tmdb_id",
            (account_id,),
        ).fetchall()
        return [_to_request(tuple(row)) for row in rows]

    def used_since(self, account_id: str, since: int, *, now: int) -> int:
        """Count what an account's rules asked for by themselves since a time, its deleted rules' included.

        A film counts one. A show counts one for each season that started: those out when it was asked for, then every
        later one, which its follow takes as it comes.

        Args:
            account_id: The account.
            since: Epoch seconds.
            now: Epoch seconds.

        Returns:
            The count.
        """
        row = self._conn.execute(_USED_SQL, {"account": account_id, "since": since, "now": now}).fetchone()
        return int(row[0])

    def asker_of(self, followed_id: int) -> tuple[FollowRule, RuleRequest] | None:
        """Read which rule last asked for a follow, a deleted rule included.

        Args:
            followed_id: The follow's rowid.

        Returns:
            The rule and its request; ``None`` when no rule asked for it.
        """
        row = self._conn.execute(
            f"SELECT {_REQUEST} FROM follow_rule_request WHERE followed_id = ?"  # noqa: S608 — constant columns
            " ORDER BY requested_at DESC, rule_id DESC LIMIT 1",
            (followed_id,),
        ).fetchone()
        if row is None:
            return None
        rule = self._conn.execute(
            f"SELECT {_RULE} FROM follow_rule WHERE id = ?",  # noqa: S608 — constant columns
            (row[0],),
        ).fetchone()
        if rule is None:
            return None
        return _to_rule(tuple(rule)), _to_request(tuple(row))
