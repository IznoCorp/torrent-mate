"""The tunnel rows of ``app.db`` (K4b, DESIGN § 2.2; migrations 014 to 052).

Rows ↔ :class:`~personalscraper.app.tunnels.model.Tunnel`,
:class:`~personalscraper.app.tunnels.model.FiledRelease`,
:class:`~personalscraper.app.tunnels.model.ReplacedRelease` and
:class:`~personalscraper.app.tunnels.model.Reclassification`. A tunnel is saved whole — its row, its
rungs and its lifted blocks — in one ``BEGIN IMMEDIATE`` transaction, or joins the caller's
(``AppStore.immediate``). Nothing outside ``app/tunnels/`` reads these tables.

The connection is shared by the web's threads: every public method holds the store's lock.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Final

from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.tunnels.model import (
    AudioVerdict,
    BlockReason,
    ClosureReason,
    FiledRelease,
    FilingUnit,
    LibraryCorrection,
    LiftedBlock,
    Reclassification,
    ReplacedRelease,
    Resumes,
    Rung,
    RungEntry,
    RungState,
    TracksRead,
    Tunnel,
    TunnelId,
    TunnelKind,
    TunnelState,
)
from personalscraper.core.sqlite import connect_read_only, safe_rollback, serialised
from personalscraper.reports.reasons import StepReason, StepReasonCode

__all__ = ["ClosureSight", "QueueWalk", "TunnelRepository", "media_filed_at"]


@dataclass(frozen=True, slots=True)
class QueueWalk:
    """What one reading of the queue needs of the tunnels: what is live, built; the history, as ids and hashes.

    Attributes:
        tunnels: Every tunnel not at its end nor behind a closure somebody saw, and every one, in any state, opened
            on a folder the reading asked for; the oldest opened first, as :meth:`TunnelRepository.listed` orders them.
        seen: The closed tunnels whose closure somebody saw.
        past: The same, the latest closed first.
        hashes: The torrent of every tunnel, lowercase.
    """

    tunnels: list[Tunnel]
    seen: frozenset[TunnelId]
    past: tuple[TunnelId, ...]
    hashes: frozenset[str]


@dataclass(frozen=True, slots=True)
class ClosureSight:
    """Who marked a closure seen, for everybody.

    Attributes:
        account_id: The account.
        at: When.
    """

    account_id: AccountId
    at: int


_COLUMNS = (
    "id, info_hash, wanted_id, followed_id, media_key, kind, season, episode, release_name, chosen_at,"
    " staging_path, rung, state, block_reason, resumes, blocked_since, block_details_json, failed_step,"
    " closure_reason, closed_at, closure_winner, folder_left_at, folder_taken_by, created_at, updated_at, filed_path,"
    " carried_json, folder_mark, tracks_read_json, brought_files_json, lacks_json,"
    " plex_first_match"
)
_SELECT = f"SELECT {_COLUMNS} FROM tunnel"  # noqa: S608 — fixed names


def _optional[E: (Rung, TunnelKind, BlockReason, Resumes, ClosureReason)](kind: type[E], value: str | None) -> E | None:
    """Read an optional closed-set column.

    Args:
        kind: The enum the column holds.
        value: The stored value.

    Returns:
        The member, or ``None`` for a NULL.
    """
    return None if value is None else kind(value)


def _values(tunnel: Tunnel) -> tuple[object, ...]:
    """The ``tunnel`` row of a tunnel, in :data:`_COLUMNS` order.

    Args:
        tunnel: The tunnel.

    Returns:
        The column values.
    """
    return (
        tunnel.id,
        tunnel.info_hash,
        tunnel.wanted_id,
        tunnel.followed_id,
        tunnel.media_key,
        tunnel.kind,
        tunnel.season,
        tunnel.episode,
        tunnel.release_name,
        tunnel.chosen_at,
        tunnel.staging_path,
        tunnel.rung,
        tunnel.state,
        tunnel.block_reason,
        tunnel.resumes,
        tunnel.blocked_since,
        json.dumps(tunnel.block_details) if tunnel.block_details else None,
        tunnel.failed_step,
        tunnel.closure_reason,
        tunnel.closed_at,
        tunnel.closure_winner,
        tunnel.folder_left_at,
        tunnel.folder_taken_by,
        tunnel.created_at,
        tunnel.updated_at,
        tunnel.filed_path,
        json.dumps(tunnel.carried) if tunnel.carried else None,
        tunnel.folder_mark,
        None if tunnel.tracks_read is None else json.dumps(asdict(tunnel.tracks_read)),
        json.dumps(tunnel.brought_files) if tunnel.brought_files else None,
        json.dumps([{"code": one.code, "params": one.params} for one in tunnel.lacks]) if tunnel.lacks else None,
        tunnel.plex_first_match,
    )


def _tracks_read(raw: str | None) -> TracksRead | None:
    """Read what a tunnel's files were found to hold.

    Args:
        raw: The column's JSON.

    Returns:
        It; ``None`` when nothing was read yet.
    """
    if raw is None:
        return None
    kept = json.loads(raw)
    return TracksRead(
        audio=AudioVerdict(kept["audio"]),
        accepted=tuple(kept["accepted"]),
        found=tuple(kept["found"]),
        episodes=tuple(kept["episodes"]),
        announced_resolution=kept["announced_resolution"],
        real_resolution=kept["real_resolution"],
    )


#: The codes this version knows, read once: a journey list reads them for each of its journeys.
_KNOWN_REASONS: Final = frozenset(code.value for code in StepReasonCode)


def _lacks(kept: str | None) -> tuple[StepReason, ...]:
    """Read what a journey lacks.

    Args:
        kept: The stored reasons, or ``None``.

    Returns:
        Them; a code this version does not know (another version wrote it) is left out, never a journey unread.
    """
    return tuple(
        StepReason(StepReasonCode(one["code"]), one["params"])
        for one in json.loads(kept or "[]")
        if one["code"] in _KNOWN_REASONS
    )


def media_filed_at(app_db: Path) -> dict[tuple[str, str], float]:
    """Read when a journey last filed something of each medium.

    Args:
        app_db: Path of ``app.db``, opened read-only for this read.

    Returns:
        The instant by kind and ``<provider>:<id>``: one number names a film and a show.

    Raises:
        sqlite3.Error: The store could not be read.
    """
    conn = connect_read_only(app_db)
    try:
        return {
            (str(kind), str(key)): float(at)
            for kind, key, at in conn.execute(
                "SELECT CASE WHEN season IS NULL THEN 'movie' ELSE 'show' END AS kind, media_key, MAX(filed_at)"
                " FROM filed_release GROUP BY kind, media_key"
            )
        }
    finally:
        conn.close()


def _filed(row: tuple[Any, ...]) -> FiledRelease:
    """Build a filed record from its ``filed_release`` row.

    Args:
        row: ``media_key, season, episode, tunnel_id, info_hash, release_name, chosen_at, filed_at``.

    Returns:
        The record.
    """
    media_key, season, episode, tunnel_id, info_hash, release_name, chosen_at, filed_at = row
    return FiledRelease(
        unit=FilingUnit(media_key, season, episode),
        tunnel_id=TunnelId(tunnel_id),
        info_hash=info_hash,
        release_name=release_name,
        chosen_at=chosen_at,
        filed_at=filed_at,
    )


class TunnelRepository:
    """The tunnel tables over one ``app.db`` connection it is GIVEN; it opens nothing."""

    def __init__(self, conn: sqlite3.Connection, *, lock: threading.RLock | None = None) -> None:
        """Wrap an open, migrated ``app.db`` connection.

        Args:
            conn: The connection, in autocommit mode.
            lock: The lock every user of ``conn`` holds around it (the store's); a lock of
                its own when ``conn`` is this repository's alone.
        """
        self._conn = conn
        self._lock = lock if lock is not None else threading.RLock()

    @contextmanager
    def _writer(self) -> Iterator[None]:
        """Run the statements inside as one ``BEGIN IMMEDIATE`` transaction.

        Joins the caller's transaction when there is one (``AppStore.immediate``); opens and ends
        its own otherwise.

        Yields:
            Nothing.

        Raises:
            BaseException: Whatever the block raised, after the rollback.
        """
        if self._conn.in_transaction:
            yield
            return
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            safe_rollback(self._conn)
            raise
        try:
            self._conn.execute("COMMIT")
        except BaseException:
            safe_rollback(self._conn)
            raise

    def _tunnel(self, row: tuple[Any, ...] | None) -> Tunnel | None:
        """Build a tunnel from its row, with its rungs and lifted blocks.

        Args:
            row: The ``tunnel`` row in :data:`_COLUMNS` order, or ``None``.

        Returns:
            The tunnel, or ``None`` when there is no row.
        """
        return None if row is None else self._built([row])[0]

    def _built(self, rows: Sequence[tuple[Any, ...]]) -> list[Tunnel]:
        """Build tunnels from their rows, their rungs and lifted blocks read in two queries for all of them.

        Args:
            rows: ``tunnel`` rows in :data:`_COLUMNS` order.

        Returns:
            The tunnels, as the rows are ordered.
        """
        if not rows:
            return []
        ids = json.dumps([row[0] for row in rows])
        rungs: dict[str, list[RungEntry]] = {}
        for tunnel_id, rung_name, rung_state, entered_at, left_at in self._conn.execute(
            "SELECT tunnel_id, rung, state, entered_at, left_at FROM tunnel_rung"
            " WHERE tunnel_id IN (SELECT value FROM json_each(?)) ORDER BY entered_at, rowid",
            (ids,),
        ):
            rungs.setdefault(tunnel_id, []).append(
                RungEntry(Rung(rung_name), RungState(rung_state), entered_at, left_at)
            )
        blocks: dict[str, list[LiftedBlock]] = {}
        for tunnel_id, block_rung, reason, details_json, blocked_at, resumed_at in self._conn.execute(
            "SELECT tunnel_id, rung, reason, details_json, blocked_at, resumed_at FROM tunnel_block"
            " WHERE tunnel_id IN (SELECT value FROM json_each(?)) ORDER BY blocked_at, rowid",
            (ids,),
        ):
            blocks.setdefault(tunnel_id, []).append(
                LiftedBlock(Rung(block_rung), BlockReason(reason), json.loads(details_json), blocked_at, resumed_at)
            )
        return [self._from_row(row, rungs, blocks) for row in rows]

    @staticmethod
    def _from_row(
        row: tuple[Any, ...], rungs: dict[str, list[RungEntry]], blocks: dict[str, list[LiftedBlock]]
    ) -> Tunnel:
        """Build one tunnel from its row and what was read of all the rows' rungs and blocks.

        Args:
            row: The ``tunnel`` row in :data:`_COLUMNS` order.
            rungs: By tunnel id, its rungs.
            blocks: By tunnel id, its lifted blocks.

        Returns:
            The tunnel.
        """
        (
            tunnel_id,
            info_hash,
            wanted_id,
            followed_id,
            media_key,
            kind,
            season,
            episode,
            release_name,
            chosen_at,
            staging_path,
            rung,
            state,
            block_reason,
            resumes,
            blocked_since,
            block_details_json,
            failed_step,
            closure_reason,
            closed_at,
            closure_winner,
            folder_left_at,
            folder_taken_by,
            created_at,
            updated_at,
            filed_path,
            carried_json,
            folder_mark,
            tracks_read_json,
            brought_files_json,
            lacks_json,
            plex_first_match,
        ) = row
        return Tunnel(
            id=TunnelId(tunnel_id),
            created_at=created_at,
            updated_at=updated_at,
            info_hash=info_hash,
            wanted_id=wanted_id,
            followed_id=followed_id,
            media_key=media_key,
            kind=_optional(TunnelKind, kind),
            season=season,
            episode=episode,
            carried=tuple((season_no, episode_no) for season_no, episode_no in json.loads(carried_json or "[]")),
            release_name=release_name,
            chosen_at=chosen_at,
            staging_path=staging_path,
            filed_path=filed_path,
            rung=_optional(Rung, rung),
            state=TunnelState(state),
            block_reason=_optional(BlockReason, block_reason),
            resumes=_optional(Resumes, resumes),
            blocked_since=blocked_since,
            block_details=json.loads(block_details_json) if block_details_json else {},
            failed_step=_optional(Rung, failed_step),
            closure_reason=_optional(ClosureReason, closure_reason),
            closed_at=closed_at,
            closure_winner=closure_winner,
            folder_left_at=folder_left_at,
            folder_taken_by=folder_taken_by,
            folder_mark=folder_mark,
            tracks_read=_tracks_read(tracks_read_json),
            brought_files=tuple(json.loads(brought_files_json or "[]")),
            lacks=_lacks(lacks_json),
            plex_first_match=plex_first_match,
            rungs=rungs.get(tunnel_id, []),
            blocks=blocks.get(tunnel_id, []),
        )

    @serialised
    def get(self, tunnel_id: TunnelId) -> Tunnel | None:
        """Read a tunnel by its id.

        Args:
            tunnel_id: The tunnel's id.

        Returns:
            The tunnel, or ``None`` when there is none.
        """
        return self._tunnel(self._conn.execute(f"{_SELECT} WHERE id = ?", (tunnel_id,)).fetchone())

    @serialised
    def by_hash(self, info_hash: str) -> Tunnel | None:
        """Read a torrent's tunnel: the one not closed, else the latest closed (a release back later opens another).

        Args:
            info_hash: The torrent's hash.

        Returns:
            The tunnel, or ``None`` when the torrent has none.
        """
        row = self._conn.execute(
            f"{_SELECT} WHERE info_hash = ? ORDER BY state = 'closed', created_at DESC, rowid DESC LIMIT 1",
            (info_hash,),
        ).fetchone()
        return self._tunnel(row)

    @serialised
    def by_hashes(self, hashes: Iterable[str]) -> dict[str, Tunnel]:
        """Read the tunnel of each torrent of a list, in as many statements as one alone takes.

        Args:
            hashes: The torrents' hashes.

        Returns:
            Hash → the tunnel :meth:`by_hash` answers; a torrent with none is absent.
        """
        latest: dict[str, tuple[Any, ...]] = {}
        for info_hash, *row in self._conn.execute(
            f"SELECT info_hash, {_COLUMNS} FROM tunnel WHERE info_hash IN (SELECT value FROM json_each(?))"  # noqa: S608 — fixed names
            " ORDER BY state = 'closed', created_at DESC, rowid DESC",
            (json.dumps(sorted(set(hashes))),),
        ):
            latest.setdefault(info_hash, tuple(row))
        return dict(zip(latest, self._built(list(latest.values())), strict=True))

    @serialised
    def by_staging_path(self, staging_path: str) -> Tunnel | None:
        """Read the latest tunnel opened on a staging folder (a medium back later opens another).

        Args:
            staging_path: The folder in the staging.

        Returns:
            The latest tunnel opened on it, or ``None``.
        """
        row = self._conn.execute(
            f"{_SELECT} WHERE staging_path = ? ORDER BY created_at DESC, rowid DESC LIMIT 1", (staging_path,)
        ).fetchone()
        return self._tunnel(row)

    @serialised
    def on_staging_path(self, staging_path: str) -> list[Tunnel]:
        """Read every tunnel opened on a folder, newest first: the episodes of one show share its folder.

        Args:
            staging_path: The folder.

        Returns:
            The tunnels, newest first.
        """
        rows = self._conn.execute(
            f"{_SELECT} WHERE staging_path = ? ORDER BY created_at DESC, rowid DESC", (staging_path,)
        ).fetchall()
        return [tunnel for tunnel in map(self._tunnel, rows) if tunnel is not None]

    @serialised
    def filed_into(self, filed_path: str) -> list[Tunnel]:
        """Read every tunnel that filed its medium into a library folder, newest first.

        Args:
            filed_path: The library folder.

        Returns:
            The tunnels, newest first.
        """
        rows = self._conn.execute(
            f"{_SELECT} WHERE filed_path = ? ORDER BY created_at DESC, rowid DESC", (filed_path,)
        ).fetchall()
        return [tunnel for tunnel in map(self._tunnel, rows) if tunnel is not None]

    @serialised
    def blocked_on_their_own(self) -> list[Tunnel]:
        """Read the tunnels blocked on an external cause, which lift on their own: the lift watch's walk.

        Returns:
            The tunnels blocked with ``resumes`` auto, the longest blocked first.
        """
        rows = self._conn.execute(
            f"{_SELECT} WHERE state = ? AND resumes = ? ORDER BY blocked_since, rowid",
            (TunnelState.BLOCKED, Resumes.AUTO),
        ).fetchall()
        return [tunnel for tunnel in (self._tunnel(row) for row in rows) if tunnel is not None]

    @serialised
    def library_corrections(self) -> list[LibraryCorrection]:
        """Read the tunnels that corrected a library folder in place (``Tunnel.corrected_in_place``), in one query.

        Returns:
            Them, the oldest opened first; one closed at its scrape is left out, its folder having left.
        """
        rows = self._conn.execute(
            "SELECT filed_path, media_key, rung = ?, created_at, release_name, chosen_at FROM tunnel"
            " WHERE filed_path = staging_path AND NOT (state = ? AND rung = ?) ORDER BY created_at, rowid",
            (Rung.SCRAPE, TunnelState.CLOSED, Rung.SCRAPE),
        ).fetchall()
        return [LibraryCorrection(folder, key, bool(unfinished), *rest) for folder, key, unfinished, *rest in rows]

    @serialised
    def stranded_corrections(self) -> list[Tunnel]:
        """Read the corrections closed over a library folder they had renamed (``Tunnel.stranded``).

        Returns:
            Them, newest first.
        """
        rows = self._conn.execute(
            f"{_SELECT} WHERE state = ? AND closure_reason = ? AND rung = ? AND filed_path IS NOT NULL"
            " AND filed_path IS NOT staging_path ORDER BY created_at DESC, rowid DESC",
            (TunnelState.CLOSED, ClosureReason.FILES_ABSENT, Rung.SCRAPE),
        ).fetchall()
        return [tunnel for tunnel in map(self._tunnel, rows) if tunnel is not None]

    @serialised
    def ended_without_trailer(self) -> list[Tunnel]:
        """Read the ended tunnels that filed their medium without its trailer.

        Returns:
            Them, the oldest first (:attr:`Tunnel.without_trailer`).
        """
        rows = self._conn.execute(
            f"{_SELECT} WHERE state IN (?, ?) AND filed_path IS NOT NULL AND EXISTS (SELECT 1 FROM tunnel_rung"  # noqa: S608 — fixed names
            " WHERE tunnel_rung.tunnel_id = tunnel.id AND tunnel_rung.rung = ? AND tunnel_rung.state = ?"
            " AND left_at IS NOT NULL) ORDER BY created_at, rowid",
            (TunnelState.DONE, TunnelState.CLOSED, Rung.TRAILERS, RungState.RUNNING),
        ).fetchall()
        tunnels = [tunnel for tunnel in map(self._tunnel, rows) if tunnel is not None]
        return [tunnel for tunnel in tunnels if tunnel.without_trailer]

    @serialised
    def trailer_came(self, tunnel_id: TunnelId) -> None:
        """Record that an ended tunnel's medium holds its trailer now: its last stay on that rung is done.

        That stay alone is written, and only while the tunnel is ended: one a person opened again keeps its own.

        Args:
            tunnel_id: The tunnel.
        """
        with self._writer():
            self._conn.execute(
                "UPDATE tunnel_rung SET state = ? WHERE tunnel_id = ? AND rung = ? AND state = ?"
                " AND left_at IS NOT NULL"
                " AND entered_at = (SELECT max(entered_at) FROM tunnel_rung WHERE tunnel_id = ? AND rung = ?)"
                " AND EXISTS (SELECT 1 FROM tunnel WHERE id = ? AND state IN (?, ?))",
                (
                    RungState.DONE,
                    tunnel_id,
                    Rung.TRAILERS,
                    RungState.RUNNING,
                    tunnel_id,
                    Rung.TRAILERS,
                    tunnel_id,
                    TunnelState.DONE,
                    TunnelState.CLOSED,
                ),
            )

    @serialised
    def blocked_by_hand(self) -> list[Tunnel]:
        """Read the tunnels blocked on a judgement, which a person resumes: the lift watch's walk of the vanished.

        Returns:
            The tunnels blocked with ``resumes`` hand, the longest blocked first.
        """
        rows = self._conn.execute(
            f"{_SELECT} WHERE state = ? AND resumes = ? ORDER BY blocked_since, rowid",
            (TunnelState.BLOCKED, Resumes.HAND),
        ).fetchall()
        return [tunnel for tunnel in (self._tunnel(row) for row in rows) if tunnel is not None]

    @serialised
    def waiting_on_plex(self) -> list[Tunnel]:
        """Read the tunnels waiting inside their Plex check: queued, their stay on it still open.

        Returns:
            Them, the longest waiting first.
        """
        return self._waiting_inside(Rung.PLEX)

    @serialised
    def waiting_on_sheet(self) -> list[Tunnel]:
        """Read the tunnels waiting inside their scrape for the sheet of the staged folder they join.

        Returns:
            Them, the longest waiting first.
        """
        return self._waiting_inside(Rung.SCRAPE)

    def _waiting_inside(self, rung: Rung) -> list[Tunnel]:
        """Read the tunnels waiting inside a rung: queued, their stay on it still open.

        Args:
            rung: The rung.

        Returns:
            Them, the longest waiting first.
        """
        rows = self._conn.execute(
            f"{_SELECT} WHERE state = ? AND rung = ? AND EXISTS (SELECT 1 FROM tunnel_rung"  # noqa: S608 — fixed names
            " WHERE tunnel_rung.tunnel_id = tunnel.id AND tunnel_rung.rung = tunnel.rung AND left_at IS NULL)"
            " ORDER BY updated_at, rowid",
            (TunnelState.QUEUED, rung),
        ).fetchall()
        return [tunnel for tunnel in (self._tunnel(row) for row in rows) if tunnel is not None]

    @serialised
    def left_unasked(self) -> list[Tunnel]:
        """Read the tunnels on their way that no request of the queue, waiting or running, will ever run.

        Every ask is saved with its tunnel, in one transaction: one with none was left by a worker that ended before
        its work, its request settled over it.

        Returns:
            Them, the longest left first.
        """
        rows = self._conn.execute(
            f"{_SELECT} WHERE state IN (?, ?) AND NOT EXISTS (SELECT 1 FROM run_request"  # noqa: S608 — fixed names
            " WHERE run_request.kind = 'tunnel' AND run_request.state IN ('queued', 'running')"
            " AND json_extract(run_request.options_json, '$.tunnel_id') = tunnel.id) ORDER BY updated_at, rowid",
            (TunnelState.QUEUED, TunnelState.RUNNING),
        ).fetchall()
        return [tunnel for tunnel in map(self._tunnel, rows) if tunnel is not None]

    @serialised
    def listed(self) -> list[Tunnel]:
        """Read every tunnel, whatever its state: the card reads' one walk (DESIGN § 2.9).

        Returns:
            The tunnels, the oldest opened first.
        """
        return self._built(self._conn.execute(f"{_SELECT} ORDER BY created_at, rowid").fetchall())

    @serialised
    def several(self, tunnel_ids: Sequence[TunnelId]) -> list[Tunnel]:
        """Read several tunnels at once.

        Args:
            tunnel_ids: Their ids.

        Returns:
            Those there are, in the order asked.
        """
        found = {
            tunnel.id: tunnel
            for tunnel in self._built(
                self._conn.execute(
                    f"{_SELECT} WHERE id IN (SELECT value FROM json_each(?))",  # noqa: S608 — fixed names
                    (json.dumps(list(tunnel_ids)),),
                ).fetchall()
            )
        }
        return [found[tunnel_id] for tunnel_id in tunnel_ids if tunnel_id in found]

    @serialised
    def on_wanted(self, wanted_id: int) -> list[Tunnel]:
        """Read the tunnels that carried a wanted row.

        Args:
            wanted_id: The wanted row.

        Returns:
            Them, the oldest opened first.
        """
        rows = self._conn.execute(
            f"{_SELECT} WHERE wanted_id = ? ORDER BY created_at, rowid",
            (wanted_id,),
        ).fetchall()
        return self._built(rows)

    @serialised
    def queue_walk(self, on_folder: Callable[[str], bool]) -> QueueWalk:
        """Read what one reading of the queue needs, as of one instant, building only what is live.

        Args:
            on_folder: Whether a tunnel opened on this staging path is needed whatever its state (the folder is
                in the staging now).

        Returns:
            The walk.
        """
        with self._reader():
            index = self._conn.execute(
                "SELECT id, state, info_hash, staging_path, closed_at,"
                " state = ? AND closure_seen_at >= closed_at FROM tunnel ORDER BY created_at, rowid",
                (TunnelState.CLOSED,),
            ).fetchall()
            wanted = [
                tunnel_id
                for tunnel_id, state, _, staging_path, _, seen in index
                if (state != TunnelState.DONE and not seen) or (staging_path is not None and on_folder(staging_path))
            ]
            tunnels = self._built(
                self._conn.execute(
                    f"{_SELECT} WHERE id IN (SELECT value FROM json_each(?)) ORDER BY created_at, rowid",  # noqa: S608
                    (json.dumps(wanted),),
                ).fetchall()
            )
        past = sorted((row for row in index if row[5]), key=lambda row: row[4] or 0, reverse=True)
        return QueueWalk(
            tunnels=tunnels,
            seen=frozenset(TunnelId(row[0]) for row in past),
            past=tuple(TunnelId(row[0]) for row in past),
            hashes=frozenset(row[2].lower() for row in index if row[2] is not None),
        )

    @contextmanager
    def _reader(self) -> Iterator[None]:
        """Run the reads inside as of one instant, in the caller's transaction when there is one.

        Yields:
            Nothing; nothing is written.
        """
        if self._conn.in_transaction:
            yield
            return
        self._conn.execute("BEGIN")
        try:
            yield
        finally:
            safe_rollback(self._conn)

    @serialised
    def save(self, tunnel: Tunnel) -> None:
        """Write a tunnel as it now is: its row, its rungs and its lifted blocks, in one transaction.

        Args:
            tunnel: The tunnel.

        Raises:
            sqlite3.IntegrityError: Another tunnel not closed holds its hash, or a value is outside its set.
        """
        with self._writer():
            placeholders = ", ".join("?" * len(_COLUMNS.split(", ")))
            updates = ", ".join(f"{column} = excluded.{column}" for column in _COLUMNS.split(", ")[1:])
            self._conn.execute(
                f"INSERT INTO tunnel ({_COLUMNS}) VALUES ({placeholders})"  # noqa: S608 — fixed names
                f" ON CONFLICT (id) DO UPDATE SET {updates}",
                _values(tunnel),
            )
            self._conn.execute("DELETE FROM tunnel_rung WHERE tunnel_id = ?", (tunnel.id,))
            self._conn.executemany(
                "INSERT INTO tunnel_rung (tunnel_id, rung, state, entered_at, left_at) VALUES (?, ?, ?, ?, ?)",
                [(tunnel.id, entry.rung, entry.state, entry.entered_at, entry.left_at) for entry in tunnel.rungs],
            )
            self._conn.execute("DELETE FROM tunnel_block WHERE tunnel_id = ?", (tunnel.id,))
            self._conn.executemany(
                "INSERT INTO tunnel_block (tunnel_id, rung, reason, details_json, blocked_at, resumed_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                [
                    (tunnel.id, block.rung, block.reason, json.dumps(block.details), block.blocked_at, block.resumed_at)
                    for block in tunnel.blocks
                ],
            )

    @serialised
    def mark_seen(self, tunnel_id: TunnelId, account_id: str, *, now: int) -> bool:
        """Record who saw a tunnel's closure, for everybody; the sight of this closure already recorded is kept.

        Args:
            tunnel_id: The closed tunnel.
            account_id: The account.
            now: When it saw it.

        Returns:
            Whether this one recorded it; ``False`` for a closure already seen, or a tunnel not closed.
        """
        done = self._conn.execute(
            "UPDATE tunnel SET closure_seen_at = ?, closure_seen_by = ? WHERE id = ? AND closed_at IS NOT NULL"
            " AND (closure_seen_at IS NULL OR closure_seen_at < closed_at)",
            (now, account_id, tunnel_id),
        )
        return done.rowcount > 0

    @serialised
    def closure_seen(self, tunnel_id: TunnelId) -> ClosureSight | None:
        """Read who saw one tunnel's closure; a sight from before it closed again says nothing of this one.

        Args:
            tunnel_id: The tunnel.

        Returns:
            Who and when; ``None`` for a closure still to read, or a tunnel not closed.
        """
        row = self._conn.execute(
            "SELECT closure_seen_by, closure_seen_at FROM tunnel"
            " WHERE id = ? AND state = ? AND closure_seen_at >= closed_at",
            (tunnel_id, TunnelState.CLOSED),
        ).fetchone()
        return None if row is None else ClosureSight(AccountId(row[0]), row[1])

    @serialised
    def closures_seen(self) -> frozenset[TunnelId]:
        """Read the tunnels whose closure somebody saw (:meth:`closure_seen`).

        Returns:
            Them.
        """
        rows = self._conn.execute(
            "SELECT id FROM tunnel WHERE state = ? AND closure_seen_at >= closed_at",
            (TunnelState.CLOSED,),
        ).fetchall()
        return frozenset(TunnelId(tunnel_id) for (tunnel_id,) in rows)

    @serialised
    def filed(self, unit: FilingUnit) -> FiledRelease | None:
        """Read the release in place for a unit.

        Args:
            unit: The film or episode.

        Returns:
            Its record, or ``None`` when no tunnel filed it (« older than anything »).
        """
        row = self._conn.execute(
            "SELECT media_key, season, episode, tunnel_id, info_hash, release_name, chosen_at, filed_at"
            " FROM filed_release WHERE media_key = ? AND season IS ? AND episode IS ?",
            (unit.media_key, unit.season, unit.episode),
        ).fetchone()
        return None if row is None else _filed(row)

    @serialised
    def filed_of(self, media_key: str) -> list[FiledRelease]:
        """Read the release in place for every filed unit of one medium.

        Args:
            media_key: The medium's ``AcquisitionKey`` wire form.

        Returns:
            Its records, by season then episode; empty when no tunnel filed any of it.
        """
        rows = self._conn.execute(
            "SELECT media_key, season, episode, tunnel_id, info_hash, release_name, chosen_at, filed_at"
            " FROM filed_release WHERE media_key = ? ORDER BY season, episode",
            (media_key,),
        ).fetchall()
        return [_filed(row) for row in rows]

    @serialised
    def filed_by(self, tunnel_id: TunnelId) -> list[FiledRelease]:
        """Read the records in place that carry a tunnel: what its release filed, whoever's dispatch placed it.

        Args:
            tunnel_id: The tunnel.

        Returns:
            Its records, by media then season then episode; empty when nothing of its release is in place.
        """
        rows = self._conn.execute(
            "SELECT media_key, season, episode, tunnel_id, info_hash, release_name, chosen_at, filed_at"
            " FROM filed_release WHERE tunnel_id = ? ORDER BY media_key, season, episode",
            (tunnel_id,),
        ).fetchall()
        return [_filed(row) for row in rows]

    @serialised
    def replaced_by(self, tunnel_id: TunnelId) -> list[FiledRelease]:
        """Read the records a later filing replaced that carried a tunnel: what its release filed, since overwritten.

        Args:
            tunnel_id: The tunnel.

        Returns:
            Its replaced records, by media then season then episode; empty when no unit of its
            release was filed again by another tunnel.
        """
        rows = self._conn.execute(
            "SELECT media_key, season, episode, tunnel_id, info_hash, release_name, chosen_at, filed_at"
            " FROM filed_release_history WHERE tunnel_id = ? ORDER BY media_key, season, episode, rowid",
            (tunnel_id,),
        ).fetchall()
        return [_filed(row) for row in rows]

    @serialised
    def replaced_of(self, media_key: str) -> list[ReplacedRelease]:
        """Read every record a later filing replaced, for one medium.

        Args:
            media_key: The medium's ``AcquisitionKey`` wire form.

        Returns:
            Its replaced records, by season, episode then replacement date; empty when no unit of
            it was filed twice.
        """
        rows = self._conn.execute(
            "SELECT media_key, season, episode, tunnel_id, info_hash, release_name, chosen_at, filed_at,"
            " replaced_at FROM filed_release_history WHERE media_key = ?"
            " ORDER BY season, episode, replaced_at, rowid",
            (media_key,),
        ).fetchall()
        return [ReplacedRelease(_filed(row[:-1]), row[-1]) for row in rows]

    @serialised
    def record_filed(self, release: FiledRelease) -> None:
        """Record the release a tunnel filed for a unit, in place of the one recorded before.

        The record replaced moves to ``filed_release_history``, dated by this filing, so the read of
        what was in place at a past instant survives later filings (P12's ``keptNewer``).

        Args:
            release: The record.

        Raises:
            sqlite3.IntegrityError: Its tunnel does not exist.
        """
        unit = release.unit
        with self._writer():
            self._conn.execute(
                "INSERT INTO filed_release_history"
                " (media_key, season, episode, tunnel_id, info_hash, release_name, chosen_at, filed_at, replaced_at)"
                " SELECT media_key, season, episode, tunnel_id, info_hash, release_name, chosen_at, filed_at, ?"
                " FROM filed_release WHERE media_key = ? AND season IS ? AND episode IS ?",
                (release.filed_at, unit.media_key, unit.season, unit.episode),
            )
            self._conn.execute(
                "DELETE FROM filed_release WHERE media_key = ? AND season IS ? AND episode IS ?",
                (unit.media_key, unit.season, unit.episode),
            )
            self._conn.execute(
                "INSERT INTO filed_release"
                " (media_key, season, episode, tunnel_id, info_hash, release_name, chosen_at, filed_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    unit.media_key,
                    unit.season,
                    unit.episode,
                    release.tunnel_id,
                    release.info_hash,
                    release.release_name,
                    release.chosen_at,
                    release.filed_at,
                ),
            )

    @serialised
    def record_reclassification(self, reclassification: Reclassification) -> None:
        """Record one move of a medium, beside every move already recorded.

        Args:
            reclassification: The move.
        """
        with self._writer():
            self._conn.execute(
                "INSERT INTO reclassification (medium, media_id, from_path, to_path, at, before_json)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (
                    reclassification.medium,
                    reclassification.media_id,
                    reclassification.from_path,
                    reclassification.to_path,
                    reclassification.at,
                    reclassification.before_json,
                ),
            )

    @serialised
    def reclassifications(self) -> list[Reclassification]:
        """Read every standing reclassification, in the order the moves were recorded.

        Returns:
            Them, the oldest first.
        """
        rows = self._conn.execute(
            "SELECT medium, media_id, from_path, to_path, at, before_json FROM reclassification ORDER BY id"
        ).fetchall()
        return [Reclassification(*row) for row in rows]

    @serialised
    def reclassification_to(self, to_path: str) -> Reclassification | None:
        """Read the last move of the medium the records put in a folder.

        A medium is where its latest move left it: a folder it only passed through has none of its
        moves to answer for whatever is staged there now.

        Args:
            to_path: The folder.

        Returns:
            That move, the latest one when the records put two media there; ``None`` when they put
            none there.
        """
        row = self._conn.execute(
            "SELECT medium, media_id, from_path, to_path, at, before_json FROM reclassification AS move"
            " WHERE to_path = ? AND id = (SELECT MAX(id) FROM reclassification WHERE medium = move.medium)"
            " ORDER BY id DESC LIMIT 1",
            (to_path,),
        ).fetchone()
        if row is None:
            return None
        return Reclassification(*row)

    @serialised
    def undo_reclassification(self, medium: str) -> None:
        """Forget a medium's latest move, undone: the medium was put back, or never left.

        Args:
            medium: The medium.
        """
        with self._writer():
            self._conn.execute(
                "DELETE FROM reclassification WHERE id = (SELECT MAX(id) FROM reclassification WHERE medium = ?)",
                (medium,),
            )

    @serialised
    def forget_reclassifications(self, medium: str) -> None:
        """Forget every move of a medium, gone for good from where they put it: none can be undone.

        Args:
            medium: The medium.
        """
        with self._writer():
            self._conn.execute("DELETE FROM reclassification WHERE medium = ?", (medium,))
