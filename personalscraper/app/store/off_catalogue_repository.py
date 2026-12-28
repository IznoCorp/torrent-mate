"""What people answered of the episodes the catalogue does not know, in ``app.db`` (migration 035).

``off_catalogue_accepted`` holds what is right as it is; ``episode_correction`` holds each file renamed to another
episode, with what an undo puts back.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from personalscraper.core.sqlite import serialised
from personalscraper.indexer.episode_files import FileMove

__all__ = ["AcceptedEpisode", "Correction", "OffCatalogueRepository"]


@dataclass(frozen=True, slots=True, order=True)
class AcceptedEpisode:
    """An episode off the catalogue, named as nothing renumbers it.

    Attributes:
        provider: ``"tvdb"`` or ``"tmdb"``.
        provider_id: The show's id there.
        season: Its season.
        first: Its first number.
        last: Its last one.
    """

    provider: str
    provider_id: str
    season: int
    first: int
    last: int


@dataclass(frozen=True, slots=True)
class Correction:
    """A file renamed to another episode.

    Attributes:
        id: What names it.
        by: The account that asked it.
        title: The show it was filed under.
        new_title: The show it is filed under now.
        disk_id: The index's disk.
        root: The disk's root the moves are relative to.
        moves: Every file renamed, the video first.
        size_bytes: The video's size.
        mtime_ns: The video's modification time.
        nfo_before: What its NFO said, ``None`` when it had none.
        begun_at: When it began, epoch seconds.
        done_at: When it was whole; ``None`` when it never was.
        undo_begun_at: When its undo began; ``None`` when none did, or when the last one put everything back.
        undone_at: When it was undone.
    """

    id: int
    by: str
    title: str
    new_title: str
    disk_id: int
    root: Path
    moves: tuple[FileMove, ...]
    size_bytes: int
    mtime_ns: int
    nfo_before: str | None
    begun_at: float
    done_at: float | None = None
    undo_begun_at: float | None = None
    undone_at: float | None = None

    @property
    def whole(self) -> bool:
        """Whether every file is where the correction put it.

        Returns:
            ``False`` when the correction, or its undo, was stopped in the middle.
        """
        return self.done_at is not None and self.undo_begun_at is None


_COLUMNS = (
    "id, corrected_by, title, new_title, disk_id, root, moves, size_bytes, mtime_ns, nfo_before,"
    " begun_at, done_at, undo_begun_at, undone_at"
)


def _moves(moves: tuple[FileMove, ...]) -> str:
    """Write renames as the table holds them.

    Args:
        moves: The renames, the video first.

    Returns:
        Their JSON.
    """
    return json.dumps([[str(move.old), str(move.new)] for move in moves], ensure_ascii=False)


def _correction(row: tuple[object, ...]) -> Correction:
    """Build a correction from its row, in :data:`_COLUMNS` order.

    Args:
        row: The row.

    Returns:
        The correction.
    """
    values = list(row)
    values[5] = Path(str(row[5]))
    values[6] = tuple(FileMove(PurePosixPath(old), PurePosixPath(new)) for old, new in json.loads(str(row[6])))
    return Correction(*values)  # type: ignore[arg-type]


class OffCatalogueRepository:
    """The two tables over one ``app.db`` connection it is GIVEN; it opens nothing."""

    def __init__(self, conn: sqlite3.Connection, *, lock: threading.RLock | None = None) -> None:
        """Wrap an open, migrated ``app.db`` connection.

        Args:
            conn: The connection, in autocommit mode.
            lock: The lock every user of ``conn`` holds around it (the store's); a lock of its own when
                ``conn`` is this repository's alone.
        """
        self._conn = conn
        self._lock = lock if lock is not None else threading.RLock()

    @serialised
    def accepted(self) -> set[AcceptedEpisode]:
        """Read what is right as it is.

        Returns:
            The episodes.
        """
        return {
            AcceptedEpisode(*row)
            for row in self._conn.execute(
                "SELECT provider, provider_id, season, episode, last_episode FROM off_catalogue_accepted"
            )
        }

    @serialised
    def accept(self, episodes: Collection[AcceptedEpisode], *, by: str, now: float) -> None:
        """Say episodes are right as they are, for good; one said already keeps who said it first.

        Args:
            episodes: The episodes.
            by: The account.
            now: Epoch seconds.
        """
        self._conn.executemany(
            "INSERT OR IGNORE INTO off_catalogue_accepted VALUES (?, ?, ?, ?, ?, ?, ?)",
            [(one.provider, one.provider_id, one.season, one.first, one.last, now, by) for one in episodes],
        )

    @serialised
    def withdraw(self, episodes: Collection[AcceptedEpisode]) -> None:
        """Take back that episodes are right: the queue asks again.

        Args:
            episodes: The episodes.
        """
        self._conn.executemany(
            "DELETE FROM off_catalogue_accepted WHERE provider = ? AND provider_id = ? AND season = ?"
            " AND episode = ? AND last_episode = ?",
            [(one.provider, one.provider_id, one.season, one.first, one.last) for one in episodes],
        )

    @serialised
    def begin(self, correction: Correction) -> int:
        """Keep a correction before its first rename.

        Args:
            correction: The correction; its id is not read.

        Returns:
            Its id.
        """
        cursor = self._conn.execute(
            "INSERT INTO episode_correction (corrected_by, title, new_title, disk_id, root, moves, size_bytes,"
            " mtime_ns, nfo_before, begun_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                correction.by,
                correction.title,
                correction.new_title,
                correction.disk_id,
                str(correction.root),
                _moves(correction.moves),
                correction.size_bytes,
                correction.mtime_ns,
                correction.nfo_before,
                correction.begun_at,
            ),
        )
        assert cursor.lastrowid is not None
        return cursor.lastrowid

    @serialised
    def done(self, correction_id: int, now: float) -> None:
        """Say a correction is whole.

        Args:
            correction_id: The correction.
            now: Epoch seconds.
        """
        self._conn.execute("UPDATE episode_correction SET done_at = ? WHERE id = ?", (now, correction_id))

    @serialised
    def undoing(self, correction_id: int, now: float, moves: tuple[FileMove, ...]) -> None:
        """Say an undo begins, before its first rename, and of which files.

        Args:
            correction_id: The correction.
            now: Epoch seconds.
            moves: Every file it puts back, those that came since the correction included.
        """
        self._conn.execute(
            "UPDATE episode_correction SET undo_begun_at = ?, moves = ? WHERE id = ?",
            (now, _moves(moves), correction_id),
        )

    @serialised
    def not_undone(self, correction_id: int) -> None:
        """Say an undo put everything back where the correction had it: the correction is whole again.

        Args:
            correction_id: The correction.
        """
        self._conn.execute("UPDATE episode_correction SET undo_begun_at = NULL WHERE id = ?", (correction_id,))

    @serialised
    def undone(self, correction_id: int, now: float) -> None:
        """Say a correction was undone.

        Args:
            correction_id: The correction.
            now: Epoch seconds.
        """
        self._conn.execute("UPDATE episode_correction SET undone_at = ? WHERE id = ?", (now, correction_id))

    @serialised
    def forget(self, correction_id: int) -> None:
        """Drop a correction whose files were all put back: nothing was renamed.

        Args:
            correction_id: The correction.
        """
        self._conn.execute("DELETE FROM episode_correction WHERE id = ?", (correction_id,))

    @serialised
    def correction(self, correction_id: int) -> Correction | None:
        """Read one correction.

        Args:
            correction_id: The correction.

        Returns:
            It, ``None`` when there is none.
        """
        row = self._conn.execute(
            f"SELECT {_COLUMNS} FROM episode_correction WHERE id = ?",  # noqa: S608 — fixed names
            (correction_id,),
        ).fetchone()
        return None if row is None else _correction(tuple(row))

    @serialised
    def corrections(self, *, since: float, limit: int) -> tuple[Correction, ...]:
        """Read the latest corrections that stand, whole or stopped on the way.

        Args:
            since: The oldest whole one read, epoch seconds; one stopped in the middle is read whatever its age.
            limit: How many at most.

        Returns:
            Those stopped in the middle, then the others, the latest first; one undone is not among them.
        """
        rows = self._conn.execute(
            f"SELECT {_COLUMNS} FROM episode_correction WHERE undone_at IS NULL"  # noqa: S608 — idem
            " AND (done_at IS NULL OR undo_begun_at IS NOT NULL OR begun_at >= ?)"
            " ORDER BY (done_at IS NULL OR undo_begun_at IS NOT NULL) DESC, id DESC LIMIT ?",
            (since, limit),
        ).fetchall()
        return tuple(_correction(tuple(row)) for row in rows)
