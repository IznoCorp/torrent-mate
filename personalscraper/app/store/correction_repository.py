"""The episode files renamed as the episode they are, in ``app.db`` (migrations 037, 038): what an undo puts back."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from personalscraper.core.sqlite import serialised
from personalscraper.indexer.episode_files import FileMove

__all__ = ["Correction", "CorrectionRepository"]


@dataclass(frozen=True, slots=True)
class Correction:
    """A file renamed to another episode.

    Attributes:
        id: What names it.
        by: The account that asked it.
        title: Its show.
        disk_id: The index's disk.
        root: The disk's root the moves are relative to.
        moves: Every file renamed, the video first.
        size_bytes: The video's size, read on the disk right before its rename.
        mtime_ns: Its modification time then.
        nfo_before: What its NFO said, ``None`` when it had none.
        begun_at: When it began, epoch seconds.
        done_at: When it was whole; ``None`` when it never was.
        undo_begun_at: When its undo began; ``None`` when none did, or when the last one put everything back.
        twins: The other files that bore the video's former number when it was corrected, or that an undo put back
            since, each by its place and its size: an undo puts it back beside them.
        to_disk_id: The disk the files went to; ``None`` when they stayed on theirs.
        to_root: Its root, which the new places are relative to; ``None`` likewise.
        made: What it put in the folder it made for a show the library did not hold, each file by its place below that
            folder and its digest; ``None`` when it made none.
    """

    id: int
    by: str
    title: str
    disk_id: int
    root: Path
    moves: tuple[FileMove, ...]
    size_bytes: int
    mtime_ns: int
    nfo_before: str | None
    begun_at: float
    done_at: float | None = None
    undo_begun_at: float | None = None
    twins: frozenset[tuple[str, int]] = frozenset()
    to_disk_id: int | None = None
    to_root: Path | None = None
    made: Mapping[str, str] | None = None

    @property
    def dest_root(self) -> Path:
        """The root the new places are below.

        Returns:
            It.
        """
        return self.root if self.to_root is None else self.to_root

    @property
    def dest_disk_id(self) -> int:
        """The disk the new places are on.

        Returns:
            It.
        """
        return self.disk_id if self.to_disk_id is None else self.to_disk_id

    @property
    def whole(self) -> bool:
        """Whether the act ended: the correction did, and no undo of it is under way.

        Returns:
            ``False`` when one of them was stopped in the middle.
        """
        return self.done_at is not None and self.undo_begun_at is None

    @property
    def seen(self) -> str:
        """Which act this is, for a page that asks to undo or to close it: its number alone does not say of what file.

        Returns:
            A digest of the act and its video, the same from its first rename to its last.
        """
        video = self.moves[0]
        facts = [self.id, self.begun_at, str(self.root), str(video.old), str(video.new), self.size_bytes, self.mtime_ns]
        return hashlib.sha256(json.dumps(facts, ensure_ascii=True).encode()).hexdigest()[:32]


_COLUMNS = (
    "id, corrected_by, title, disk_id, root, moves, size_bytes, mtime_ns, nfo_before, begun_at, done_at, undo_begun_at,"
    " twins, to_disk_id, to_root, made"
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
    values[4] = Path(str(row[4]))
    values[5] = tuple(FileMove(PurePosixPath(old), PurePosixPath(new)) for old, new in json.loads(str(row[5])))
    values[12] = frozenset((str(place), int(size)) for place, size in json.loads(str(row[12])))
    values[14] = None if row[14] is None else Path(str(row[14]))
    values[15] = None if row[15] is None else dict(json.loads(str(row[15])))
    return Correction(*values)  # type: ignore[arg-type]


class CorrectionRepository:
    """The table over one ``app.db`` connection it is GIVEN; it opens nothing."""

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
    def begin(self, correction: Correction) -> int:
        """Keep a correction before its first rename.

        Args:
            correction: The correction; its id is not read.

        Returns:
            Its id.
        """
        cursor = self._conn.execute(
            "INSERT INTO episode_correction (corrected_by, title, disk_id, root, moves, size_bytes,"
            " mtime_ns, nfo_before, begun_at, twins, to_disk_id, to_root) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                correction.by,
                correction.title,
                correction.disk_id,
                str(correction.root),
                _moves(correction.moves),
                correction.size_bytes,
                correction.mtime_ns,
                correction.nfo_before,
                correction.begun_at,
                json.dumps(sorted(correction.twins), ensure_ascii=False),
                correction.to_disk_id,
                None if correction.to_root is None else str(correction.to_root),
            ),
        )
        assert cursor.lastrowid is not None
        return cursor.lastrowid

    @serialised
    def made(self, correction_id: int, holds: Mapping[str, str]) -> None:
        """Keep what a correction puts in the folder it makes, before the folder is there.

        Args:
            correction_id: The correction.
            holds: Each file and its digest.
        """
        self._conn.execute(
            "UPDATE episode_correction SET made = ? WHERE id = ?",
            (json.dumps(dict(holds), ensure_ascii=False), correction_id),
        )

    @serialised
    def done(self, correction_id: int, now: float) -> None:
        """Say a correction is whole.

        Args:
            correction_id: The correction.
            now: Epoch seconds.
        """
        self._conn.execute("UPDATE episode_correction SET done_at = ? WHERE id = ?", (now, correction_id))

    @serialised
    def undoing(self, correction_id: int, now: float, moves: tuple[FileMove, ...], *, back: tuple[str, int]) -> None:
        """Say an undo begins, before its first rename, and of which files.

        The video it puts back is known to the other corrections from here on: it bore its number before them, and
        whichever way this act ends, it did not come since.

        Args:
            correction_id: The correction.
            now: Epoch seconds.
            moves: Every file it puts back, those that came since the correction included.
            back: The video, by its former place and its size, as ``twins`` holds them.
        """
        others = self._conn.execute(
            "SELECT id, twins FROM episode_correction WHERE id != ?", (correction_id,)
        ).fetchall()
        for other, twins in others:
            if list(back) not in (held := json.loads(twins)):
                self._conn.execute(
                    "UPDATE episode_correction SET twins = ? WHERE id = ?",
                    (json.dumps([*held, back], ensure_ascii=False), other),
                )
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
    def forget(self, correction_id: int) -> None:
        """Drop a correction: its files are back, or it was closed. The former NFO's text goes with it.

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
    def corrections(self, *, since: float) -> tuple[Correction, ...]:
        """Read the latest corrections that stand, whole or stopped on the way.

        Args:
            since: The oldest whole one read, epoch seconds; one stopped in the middle is read whatever its age.

        Returns:
            Those stopped in the middle, then the others, the latest first.
        """
        rows = self._conn.execute(
            f"SELECT {_COLUMNS} FROM episode_correction WHERE "  # noqa: S608 — idem
            "(done_at IS NULL OR undo_begun_at IS NOT NULL OR begun_at >= ?)"
            " ORDER BY (done_at IS NULL OR undo_begun_at IS NOT NULL) DESC, id DESC",
            (since,),
        ).fetchall()
        return tuple(_correction(tuple(row)) for row in rows)

    @serialised
    def expire(self, *, before: float) -> None:
        """Drop the whole corrections too old to be undone, with the former NFO they kept.

        Args:
            before: Epoch seconds; one stopped in the middle is kept whatever its age.
        """
        self._conn.execute(
            "DELETE FROM episode_correction WHERE done_at IS NOT NULL AND undo_begun_at IS NULL AND begun_at < ?",
            (before,),
        )
