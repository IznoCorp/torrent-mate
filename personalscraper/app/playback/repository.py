"""The tables of the playback in ``app.db`` (migration 056): people, devices, viewings and what plays now."""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Collection, Iterable, Mapping
from dataclasses import fields
from typing import Any, Final

from personalscraper.app.playback.model import Circle, DeviceRow, NowRow, PersonRow, ViewingQuery, ViewingRow
from personalscraper.app.store.transaction import atomic
from personalscraper.core.sqlite import serialised
from personalscraper.core.title_search import best_rank

__all__ = ["PlaybackRepository"]

_VIEWING_COLUMNS: Final = tuple(one.name for one in fields(ViewingRow))
#: The columns a viewing is written with or updated by.
_WRITABLE: Final = frozenset(_VIEWING_COLUMNS) - {"id"} | {"saved_at", "history_key"}
_SELECT: Final = "SELECT " + ", ".join(f"viewing.{one}" for one in _VIEWING_COLUMNS) + " FROM viewing"  # noqa: S608 — column names of this module
#: When a viewing happened, as the indexes order it.
_WHEN: Final = "COALESCE(viewing.ended_at, viewing.started_at)"
#: The most ids one statement names.
_CHUNK: Final = 500


def _viewing(row: tuple[Any, ...]) -> ViewingRow:
    """Build a viewing from a row selected in the columns' order.

    Args:
        row: The row.

    Returns:
        It.
    """
    values = dict(zip(_VIEWING_COLUMNS, row, strict=True))
    values["marked"] = bool(values["marked"])
    values["finished"] = bool(values["finished"])
    values["at_home"] = None if values["at_home"] is None else bool(values["at_home"])
    return ViewingRow(**values)


def _marks(count: int) -> str:
    """Write the placeholders of a list.

    Args:
        count: How many.

    Returns:
        ``?, ?, …``.
    """
    return ", ".join("?" * count)


def _of_medium(provider: str, provider_id: str) -> tuple[str, list[str]]:
    """Write the condition « this viewing is of that film or show »: by an id, never by a title.

    The viewing's own id says it, or one its Plex item carries (the show's item for an episode) where the viewing
    names no other id of that same provider. The caller's ``kind`` tells a film from a show.

    Args:
        provider: The provider.
        provider_id: The id there.

    Returns:
        The condition, of fixed words and placeholders alone, and the values.
    """
    return (
        "((viewing.provider = ? AND viewing.provider_id = ?) OR (COALESCE(viewing.provider, '') <> ?"
        " AND (CASE viewing.kind WHEN 'episode' THEN viewing.show_key ELSE viewing.rating_key END)"
        " IN (SELECT item_key FROM plex_item_id WHERE provider = ? AND provider_id = ?)))",
        [provider, provider_id, provider, provider, provider_id],
    )


class PlaybackRepository:
    """The playback's tables over one ``app.db`` connection it is GIVEN; it opens nothing."""

    def __init__(self, conn: sqlite3.Connection, *, lock: threading.RLock | None = None) -> None:
        """Wrap an open, migrated ``app.db`` connection.

        Args:
            conn: The connection, in autocommit mode.
            lock: The lock every user of ``conn`` holds around it (the store's).
        """
        self._conn = conn
        self._lock = lock if lock is not None else threading.RLock()

    # -- People -------------------------------------------------------------

    @serialised
    def people(self) -> list[PersonRow]:
        """Read who watches.

        Returns:
            Them, by name.
        """
        rows = self._conn.execute(
            "SELECT id, server_account_id, plex_id, name, circle FROM plex_person ORDER BY name COLLATE NOCASE, id"
        )
        return [
            PersonRow(id=row[0], server_account_id=row[1], plex_id=row[2], name=row[3], circle=Circle(row[4]))
            for row in rows
        ]

    @serialised
    def put_person(self, server_account_id: int, *, plex_id: int | None, name: str, circle: Circle, now: float) -> int:
        """Write what the server and plex.tv say of one account.

        Args:
            server_account_id: The server's number.
            plex_id: plex.tv's.
            name: The name.
            circle: Who they are.
            now: Epoch seconds.

        Returns:
            TorrentMate's number of the person.
        """
        self._conn.execute(
            "INSERT INTO plex_person (server_account_id, plex_id, name, circle, read_at) VALUES (?, ?, ?, ?, ?)"
            " ON CONFLICT (server_account_id) DO UPDATE SET plex_id = excluded.plex_id, name = excluded.name,"
            " circle = excluded.circle, read_at = excluded.read_at",
            (server_account_id, plex_id, name, circle.value, now),
        )
        return self._person_id(server_account_id)

    @serialised
    def person_of(self, server_account_id: int, *, name: str, now: float) -> int:
        """Give a person's number, writing one unknown as a friend: the circle that shows the least.

        Args:
            server_account_id: The server's number.
            name: The name, for one unknown.
            now: Epoch seconds.

        Returns:
            TorrentMate's number of the person.
        """
        self._conn.execute(
            "INSERT OR IGNORE INTO plex_person (server_account_id, plex_id, name, circle, read_at)"
            " VALUES (?, NULL, ?, ?, ?)",
            (server_account_id, name, Circle.FRIEND.value, now),
        )
        return self._person_id(server_account_id)

    def _person_id(self, server_account_id: int) -> int:
        """Read the number of a person written.

        Args:
            server_account_id: The server's number.

        Returns:
            TorrentMate's.
        """
        row = self._conn.execute(
            "SELECT id FROM plex_person WHERE server_account_id = ?", (server_account_id,)
        ).fetchone()
        return int(row[0])

    # -- Shared profiles ----------------------------------------------------

    @serialised
    def shared_with(self, account_id: str) -> set[int]:
        """Read the profiles an account was given beside its own.

        Args:
            account_id: The account.

        Returns:
            TorrentMate's numbers of them.
        """
        rows = self._conn.execute("SELECT person_id FROM shared_plex_profile WHERE account_id = ?", (account_id,))
        return {int(row[0]) for row in rows}

    @serialised
    def set_shared(self, account_id: str, person_id: int, *, shared: bool) -> bool:
        """Give an account a shared profile, or take it back.

        Args:
            account_id: The account.
            person_id: TorrentMate's number of the profile.
            shared: Give, or take back.

        Returns:
            Whether anything changed.
        """
        statement = (
            "INSERT OR IGNORE INTO shared_plex_profile (account_id, person_id) VALUES (?, ?)"
            if shared
            else "DELETE FROM shared_plex_profile WHERE account_id = ? AND person_id = ?"
        )
        return self._conn.execute(statement, (account_id, person_id)).rowcount > 0

    # -- Devices ------------------------------------------------------------

    @serialised
    def devices(self) -> list[DeviceRow]:
        """Read the devices.

        Returns:
            Them.
        """
        rows = self._conn.execute(
            "SELECT id, machine_id, name, platform, product, version, capabilities, listed_at, seen_at, last_act,"
            " last_act_by, last_act_at FROM plex_device ORDER BY name COLLATE NOCASE, id"
        )
        return [
            DeviceRow(
                id=row[0],
                machine_id=row[1],
                name=row[2],
                platform=row[3],
                product=row[4],
                version=row[5],
                capabilities=tuple(json.loads(row[6])),
                listed_at=row[7],
                seen_at=row[8],
                last_act=row[9],
                last_act_by=row[10],
                last_act_at=row[11],
            )
            for row in rows
        ]

    @serialised
    def put_device(
        self,
        machine_id: str,
        *,
        seen_at: float,
        name: str = "",
        platform: str = "",
        product: str = "",
        version: str = "",
    ) -> int:
        """Write what is heard of a device; what is not said keeps what was.

        Args:
            machine_id: Plex's identifier.
            seen_at: When it was heard of.
            name: Its name.
            platform: Its system.
            product: Its application.
            version: The application's version.

        Returns:
            TorrentMate's number of the device.
        """
        self._conn.execute(
            "INSERT INTO plex_device (machine_id, name, platform, product, version, seen_at) VALUES (?, ?, ?, ?, ?, ?)"
            " ON CONFLICT (machine_id) DO UPDATE SET"
            " name = CASE WHEN excluded.name = '' THEN name ELSE excluded.name END,"
            " platform = CASE WHEN excluded.platform = '' THEN platform ELSE excluded.platform END,"
            " product = CASE WHEN excluded.product = '' THEN product ELSE excluded.product END,"
            " version = CASE WHEN excluded.version = '' THEN version ELSE excluded.version END,"
            " seen_at = MAX(seen_at, excluded.seen_at)",
            (machine_id, name, platform, product, version, seen_at),
        )
        row = self._conn.execute("SELECT id FROM plex_device WHERE machine_id = ?", (machine_id,)).fetchone()
        return int(row[0])

    @serialised
    def mark_listed(self, device_id: int, capabilities: Collection[str], now: float) -> None:
        """Record that the server lists a device as controllable.

        Args:
            device_id: The device.
            capabilities: What it announces.
            now: Epoch seconds.
        """
        self._conn.execute(
            "UPDATE plex_device SET capabilities = ?, listed_at = ?, seen_at = ? WHERE id = ?",
            (json.dumps(sorted(capabilities)), now, now, device_id),
        )

    @serialised
    def record_act(self, device_id: int, act: str, account_id: str, now: float) -> None:
        """Keep the last command a device took, and who gave it.

        Args:
            device_id: The device.
            act: The command.
            account_id: The account.
            now: Epoch seconds.
        """
        self._conn.execute(
            "UPDATE plex_device SET last_act = ?, last_act_by = ?, last_act_at = ? WHERE id = ?",
            (act, account_id, now, device_id),
        )

    @serialised
    def last_person_on(self, device_id: int) -> int | None:
        """Say who last watched on a device: the profile open on it, as far as is known.

        Args:
            device_id: The device.

        Returns:
            TorrentMate's number of the person; ``None`` when nobody was heard there.
        """
        row = self._conn.execute(
            f"SELECT person_id FROM viewing WHERE device_id = ? ORDER BY {_WHEN} DESC, id DESC LIMIT 1",  # noqa: S608
            (device_id,),
        ).fetchone()
        return None if row is None else int(row[0])

    @serialised
    def last_at_home(self, device_id: int) -> bool | None:
        """Say whether a device was at home the last time it was heard playing.

        Args:
            device_id: The device.

        Returns:
            That; ``None`` when it was never heard playing.
        """
        row = self._conn.execute(
            f"SELECT at_home FROM viewing WHERE device_id = ? AND at_home IS NOT NULL ORDER BY {_WHEN} DESC, id DESC"  # noqa: S608
            " LIMIT 1",
            (device_id,),
        ).fetchone()
        return None if row is None else bool(row[0])

    @serialised
    def held_queue(self, device_id: int) -> str | None:
        """Read what « stop after this one » took out of a device's queue.

        Args:
            device_id: The device.

        Returns:
            It, as written; ``None`` when nothing is held.
        """
        row = self._conn.execute("SELECT held_queue FROM plex_device WHERE id = ?", (device_id,)).fetchone()
        return None if row is None or row[0] is None else str(row[0])

    @serialised
    def hold_queue(self, device_id: int, held: str | None) -> None:
        """Keep, or forget, what was taken out of a device's queue.

        Args:
            device_id: The device.
            held: It; ``None`` to forget.
        """
        self._conn.execute("UPDATE plex_device SET held_queue = ? WHERE id = ?", (held, device_id))

    # -- Viewings -----------------------------------------------------------

    @serialised
    def add_viewing(self, values: Mapping[str, Any]) -> int:
        """Write one viewing.

        Args:
            values: Its columns.

        Returns:
            Its number.
        """
        names = [name for name in values if name in _WRITABLE]
        cursor = self._conn.execute(
            f"INSERT INTO viewing ({', '.join(names)}) VALUES ({_marks(len(names))})",  # noqa: S608 — the module's columns
            [values[name] for name in names],
        )
        return int(cursor.lastrowid or 0)

    @serialised
    def update_viewing(self, viewing_id: int, values: Mapping[str, Any]) -> None:
        """Change columns of one viewing.

        Args:
            viewing_id: It.
            values: The columns.
        """
        names = [name for name in values if name in _WRITABLE]
        self._conn.execute(
            f"UPDATE viewing SET {', '.join(f'{name} = ?' for name in names)} WHERE id = ?",  # noqa: S608 — idem
            [*(values[name] for name in names), viewing_id],
        )

    @serialised
    def viewing(self, viewing_id: int) -> ViewingRow | None:
        """Read one viewing.

        Args:
            viewing_id: It.

        Returns:
            It, or ``None``.
        """
        row = self._conn.execute(f"{_SELECT} WHERE viewing.id = ?", (viewing_id,)).fetchone()
        return None if row is None else _viewing(row)

    @serialised
    def resumable(self, person_id: int, device_id: int | None, rating_key: str, since: float) -> ViewingRow | None:
        """Find the unfinished viewing a new session of the same item carries on.

        Args:
            person_id: Who.
            device_id: On what.
            rating_key: Which item.
            since: Not ended before this.

        Returns:
            It, or ``None``.
        """
        row = self._conn.execute(
            f"{_SELECT} WHERE person_id = ? AND device_id IS ? AND rating_key = ? AND source = 'heard'"
            " AND finished = 0 AND ended_at >= ? ORDER BY ended_at DESC LIMIT 1",
            (person_id, device_id, rating_key, since),
        ).fetchone()
        return None if row is None else _viewing(row)

    @serialised
    def close_left_open(self) -> int:
        """Close, at their last save, the viewings a stopped listener left open, and empty what plays now.

        Returns:
            How many were closed.
        """
        with atomic(self._conn, "playback_restart"):
            closed = self._conn.execute(
                "UPDATE viewing SET ended_at = COALESCE(saved_at, started_at) WHERE ended_at IS NULL"
            ).rowcount
            self._conn.execute("DELETE FROM playback_now")
        return closed

    @serialised
    def has_history_key(self, history_key: str) -> bool:
        """Say whether a row of Plex's history is here already.

        Args:
            history_key: Plex's key of it.

        Returns:
            Whether it is.
        """
        return self._conn.execute("SELECT 1 FROM viewing WHERE history_key = ?", (history_key,)).fetchone() is not None

    @serialised
    def heard_without_key(self, person_id: int, rating_key: str, at: float, slack: float) -> int | None:
        """Find the heard viewing a row of Plex's history is about.

        Args:
            person_id: Who.
            rating_key: Which item.
            at: The row's instant.
            slack: How far from the viewing's span it may fall.

        Returns:
            The viewing, or ``None``.
        """
        row = self._conn.execute(
            "SELECT id FROM viewing WHERE person_id = ? AND rating_key = ? AND source = 'heard'"
            " AND history_key IS NULL AND started_at - ? <= ? AND (ended_at IS NULL OR ended_at + ? >= ?)"
            " ORDER BY started_at DESC LIMIT 1",
            (person_id, rating_key, slack, at, slack, at),
        ).fetchone()
        return None if row is None else int(row[0])

    @serialised
    def absorb_plex_row(self, viewing_id: int, slack: float) -> None:
        """Make one row of a heard viewing and of the row of Plex's history read before it was heard.

        Args:
            viewing_id: The heard viewing, ended.
            slack: How far from its span Plex's row may fall.
        """
        heard = self.viewing(viewing_id)
        if heard is None or heard.started_at is None or heard.rating_key is None:
            return
        with atomic(self._conn, "playback_absorb"):
            row = self._conn.execute(
                "SELECT id, history_key FROM viewing WHERE source = 'plex' AND person_id = ? AND rating_key = ?"
                " AND ended_at BETWEEN ? AND ? AND NOT EXISTS (SELECT 1 FROM viewing AS mine WHERE mine.id = ?"
                " AND mine.history_key IS NOT NULL) ORDER BY ended_at LIMIT 1",
                (
                    heard.person_id,
                    heard.rating_key,
                    heard.started_at - slack,
                    (heard.ended_at or heard.started_at) + slack,
                    viewing_id,
                ),
            ).fetchone()
            if row is None:
                return
            self._conn.execute("DELETE FROM viewing WHERE id = ?", (row[0],))
            self._conn.execute("UPDATE viewing SET history_key = ? WHERE id = ?", (row[1], viewing_id))

    @serialised
    def watched(self, people: Collection[int], *, marked_within: float) -> list[tuple[Any, ...]]:
        """Read what some people's viewings say of each film and episode, for the suggestions.

        The first row of a batch marked by hand is not flagged: a row of Plex's history the same person's marked one
        follows within ``marked_within`` seconds is said marked too.

        Args:
            people: Whose.
            marked_within: How close a marked row follows the one that began its batch.

        Returns:
            ``(kind, provider, provider_id, item_key, season, episode, at, marked, finished, title)`` of each, the
            item being the film's or the show's and the title the film's or the show's.
        """
        if not people:
            return []
        return self._conn.execute(
            "SELECT kind, provider, provider_id, CASE kind WHEN 'episode' THEN show_key ELSE rating_key END,"  # noqa: S608
            f" season, episode, {_WHEN},"
            " marked OR (source = 'plex' AND EXISTS (SELECT 1 FROM viewing AS next"
            " WHERE next.person_id = viewing.person_id AND next.source = 'plex' AND next.marked"
            " AND next.ended_at >= viewing.ended_at AND next.ended_at < viewing.ended_at + ?)),"
            " finished OR history_key IS NOT NULL,"
            " CASE kind WHEN 'episode' THEN show_title ELSE title END"
            f" FROM viewing WHERE person_id IN ({_marks(len(people))})",
            (marked_within, *sorted(people)),
        ).fetchall()

    @serialised
    def every_item_id(self) -> dict[str, dict[str, str]]:
        """Read the ids kept of every Plex item.

        Returns:
            Item → provider → id.
        """
        found: dict[str, dict[str, str]] = {}
        for item, provider, provider_id in self._conn.execute(
            "SELECT item_key, provider, provider_id FROM plex_item_id"
        ):
            found.setdefault(item, {})[provider] = provider_id
        return found

    @serialised
    def last_plex_end(self, person_id: int, before: float) -> float | None:
        """Read when a person's previous row of Plex's history was.

        Args:
            person_id: Who.
            before: Before this instant, included.

        Returns:
            Its instant, or ``None``.
        """
        row = self._conn.execute(
            "SELECT MAX(ended_at) FROM viewing WHERE person_id = ? AND source = 'plex' AND ended_at <= ?",
            (person_id, before),
        ).fetchone()
        return None if row[0] is None else float(row[0])

    @serialised
    def set_identity(self, ids: Collection[int], provider: str, provider_id: str) -> None:
        """Give viewings the medium they are of.

        Args:
            ids: The viewings.
            provider: The provider.
            provider_id: The film's or the show's id there.
        """
        wanted = list(ids)
        for start in range(0, len(wanted), _CHUNK):
            chunk = wanted[start : start + _CHUNK]
            self._conn.execute(
                f"UPDATE viewing SET provider = ?, provider_id = ? WHERE id IN ({_marks(len(chunk))})",  # noqa: S608
                (provider, provider_id, *chunk),
            )

    @serialised
    def unidentified(self) -> dict[tuple[str, str], list[int]]:
        """List the viewings whose film or show no provider names yet, by the Plex item it is.

        Returns:
            ``(kind, item)`` → the viewings; those Plex named no item for are left out.
        """
        rows = self._conn.execute(
            "SELECT id, kind, CASE kind WHEN 'episode' THEN show_key ELSE rating_key END FROM viewing"
            " WHERE provider IS NULL"
        )
        waiting: dict[tuple[str, str], list[int]] = {}
        for viewing, kind, item in rows:
            if item:
                waiting.setdefault((kind, item), []).append(viewing)
        return waiting

    @serialised
    def put_item_ids(self, item_key: str, ids: Iterable[tuple[str, str]]) -> None:
        """Keep the ids a Plex item carries.

        Args:
            item_key: The film's or the show's item.
            ids: ``(provider, id)``, each provider once.
        """
        self._conn.executemany(
            "INSERT OR REPLACE INTO plex_item_id (item_key, provider, provider_id) VALUES (?, ?, ?)",
            [(item_key, provider, provider_id) for provider, provider_id in ids],
        )

    @serialised
    def item_ids(self, item_key: str) -> dict[str, str]:
        """Read the ids kept of a Plex item.

        Args:
            item_key: The item.

        Returns:
            Provider → id; empty when none is kept.
        """
        rows = self._conn.execute("SELECT provider, provider_id FROM plex_item_id WHERE item_key = ?", (item_key,))
        return dict(rows.fetchall())

    @serialised
    def delete_before(self, instant: float) -> int:
        """Forget the viewings ended before an instant.

        Args:
            instant: Epoch seconds.

        Returns:
            How many.
        """
        return self._conn.execute("DELETE FROM viewing WHERE ended_at < ?", (instant,)).rowcount

    @serialised
    def page(self, query: ViewingQuery) -> tuple[int, list[ViewingRow]]:
        """Read a page of the history, newest first.

        Args:
            query: What is asked.

        Returns:
            How many match, and the page's.
        """
        if not query.people:
            return 0, []
        where, values = self._where(query)
        total = self._conn.execute(f"SELECT COUNT(*) FROM viewing WHERE {where}", values).fetchone()[0]  # noqa: S608
        rows = self._conn.execute(
            f"{_SELECT} WHERE {where} ORDER BY {_WHEN} DESC, viewing.id DESC LIMIT ? OFFSET ?",
            (*values, query.limit, query.offset),
        )
        return int(total), [_viewing(row) for row in rows]

    def _where(self, query: ViewingQuery) -> tuple[str, list[Any]]:
        """Write the condition of a question on the history.

        Args:
            query: What is asked.

        Returns:
            The condition, of fixed words and placeholders alone, and the values.
        """
        clauses = [f"viewing.person_id IN ({_marks(len(query.people))})"]
        values: list[Any] = sorted(query.people)
        for clause, value in (
            ("viewing.kind = ?", query.kind),
            ("viewing.device_id = ?", query.device_id),
            (f"{_WHEN} >= ?", query.since),
            (f"{_WHEN} <= ?", query.until),
        ):
            if value is not None:
                clauses.append(clause)
                values.append(value)
        if query.typed:
            typed = query.typed
            # The one rule of a search by title, applied where the rows are.
            self._conn.create_function(
                "tm_title_found",
                2,
                lambda title, show: best_rank((title, show), typed) is not None,
            )
            clauses.append("tm_title_found(viewing.title, viewing.show_title)")
        if query.medium is not None:
            clause, medium = _of_medium(*query.medium)
            clauses.append(clause)
            values.extend(medium)
        return " AND ".join(clauses), values

    @serialised
    def of_medium(self, provider: str, provider_id: str, kind: str, people: Collection[int]) -> list[ViewingRow]:
        """Read the viewings of one film or show.

        Args:
            provider: The provider.
            provider_id: The id there.
            kind: ``movie`` or ``episode``.
            people: Whose.

        Returns:
            Them, newest first.
        """
        if not people:
            return []
        clause, values = _of_medium(provider, provider_id)
        rows = self._conn.execute(
            f"{_SELECT} WHERE {clause} AND kind = ?"
            f" AND person_id IN ({_marks(len(people))}) ORDER BY {_WHEN} DESC, viewing.id DESC",
            (*values, kind, *sorted(people)),
        )
        return [_viewing(row) for row in rows]

    @serialised
    def seen_by(self, people: Collection[int]) -> tuple[set[int], set[int], float | None]:
        """Read what the filters of the history may offer over some people.

        Args:
            people: Whose.

        Returns:
            Who of them has a viewing, on which devices, and since when.
        """
        if not people:
            return set(), set(), None
        where = f"person_id IN ({_marks(len(people))})"
        values = sorted(people)
        found = {row[0] for row in self._conn.execute(f"SELECT DISTINCT person_id FROM viewing WHERE {where}", values)}  # noqa: S608
        devices = {
            row[0]
            for row in self._conn.execute(
                f"SELECT DISTINCT device_id FROM viewing WHERE {where} AND device_id IS NOT NULL",  # noqa: S608
                values,
            )
        }
        since = self._conn.execute(f"SELECT MIN({_WHEN}) FROM viewing WHERE {where}", values).fetchone()[0]  # noqa: S608
        return found, devices, since

    # -- What plays now -----------------------------------------------------

    @serialised
    def put_now(
        self,
        *,
        session_key: str,
        viewing_id: int,
        session_id: str,
        state: str,
        position_ms: int,
        position_at: float,
        kbps: int | None,
        reason: str | None,
        play_id: str,
    ) -> None:
        """Write where one playback is; its ``play_id`` is kept once given.

        Args:
            session_key: The server's number of it.
            viewing_id: Its viewing.
            session_id: What ending it needs.
            state: ``playing``, ``paused`` or ``buffering``.
            position_ms: Where it is.
            position_at: When.
            kbps: The rate sent.
            reason: Why it is converted.
            play_id: What the contract names, for a new one.
        """
        self._conn.execute(
            "INSERT INTO playback_now VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (session_key) DO UPDATE SET"
            " play_id = CASE WHEN viewing_id = excluded.viewing_id THEN play_id ELSE excluded.play_id END,"
            " viewing_id = excluded.viewing_id, session_id = excluded.session_id, state = excluded.state,"
            " position_ms = excluded.position_ms, position_at = excluded.position_at, kbps = excluded.kbps,"
            " reason = excluded.reason",
            (session_key, viewing_id, session_id, state, position_ms, position_at, kbps, reason, play_id),
        )

    @serialised
    def drop_now(self, session_key: str) -> None:
        """Forget one playback.

        Args:
            session_key: The server's number of it.
        """
        self._conn.execute("DELETE FROM playback_now WHERE session_key = ?", (session_key,))

    @serialised
    def now(self) -> list[NowRow]:
        """Read what plays.

        Returns:
            Each playback with its viewing, the latest started first.
        """
        columns = ", ".join(f"viewing.{one}" for one in _VIEWING_COLUMNS)
        rows = self._conn.execute(
            "SELECT play_id, session_key, session_id, state, position_ms, position_at, playback_now.kbps,"  # noqa: S608
            f" reason, {columns} FROM playback_now JOIN viewing ON viewing.id = viewing_id"
            " ORDER BY viewing.started_at DESC, viewing.id DESC"
        )
        return [
            NowRow(
                play_id=row[0],
                session_key=row[1],
                session_id=row[2] or "",
                state=row[3],
                position_ms=row[4],
                position_at=row[5],
                kbps=row[6],
                reason=row[7],
                viewing=_viewing(row[8:]),
            )
            for row in rows
        ]
