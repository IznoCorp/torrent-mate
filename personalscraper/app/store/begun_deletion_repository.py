"""The deletions of the library begun and not ended, in ``app.db`` (migration 051)."""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from personalscraper.core.sqlite import serialised

__all__ = ["BegunDeletion", "BegunDeletionRepository", "BegunFolder"]


@dataclass(frozen=True)
class BegunFolder:
    """One media folder a deletion set out to remove.

    Attributes:
        root: Its disk's root.
        folder: It, resolved inside its disk.
        videos: The medium's own videos in it, by path below it (NFC).
        others: Every other file of it but its metadata, artwork, subtitles, trailers and samples.
    """

    root: Path
    folder: Path
    videos: frozenset[str]
    others: frozenset[str] = frozenset()


@dataclass(frozen=True)
class BegunDeletion:
    """One medium's deletion, as it began.

    Attributes:
        id: Its row; ``None`` before it is written.
        begun_at: When it began, epoch seconds: a file written later came after it.
        provider: The provider the medium was named at.
        provider_id: Its id there.
        item_id: Its index row.
        kind: ``"movie"`` or ``"show"``.
        ids: Every provider id its index row held.
        title: Its title.
        account_id: Who asked.
        actor: Who the journal names.
        folders: The folders that were to go.
        spelled: Those folders as the index spells them, which a dispatch locks them by.
        act_uid: The request of the act it ran under, whose end it is; ``None`` for one answered at once.
        run_uid: The run its journal lines are tied to, if any.
        kept: For the deletion of a medium's other folders, the disk's label and the folder of the one kept: its
            index row stays.
    """

    id: int | None
    begun_at: float
    provider: str
    provider_id: str
    item_id: int
    kind: str
    ids: Mapping[str, int | str]
    title: str
    account_id: str
    actor: str
    folders: tuple[BegunFolder, ...]
    spelled: tuple[str, ...] = ()
    act_uid: str | None = None
    run_uid: str | None = None
    kept: tuple[str, str] | None = None


class BegunDeletionRepository:
    """The table over one ``app.db`` connection it is GIVEN; it opens nothing."""

    def __init__(self, conn: sqlite3.Connection, *, lock: threading.RLock | None = None) -> None:
        """Wrap an open, migrated ``app.db`` connection.

        Args:
            conn: The connection, in autocommit mode.
            lock: The lock every user of ``conn`` holds around it; a lock of its own when ``conn`` is this
                repository's alone.
        """
        self._conn = conn
        self._lock = lock if lock is not None else threading.RLock()

    @serialised
    def rows(self) -> list[BegunDeletion]:
        """Read the deletions begun and not ended.

        Returns:
            Them, the oldest first.
        """
        return [
            _read(row_id, begun_at, json.loads(said))
            for row_id, begun_at, said in self._conn.execute(
                "SELECT id, begun_at, said FROM begun_deletion ORDER BY id"
            ).fetchall()
        ]

    @serialised
    def insert(self, begun: BegunDeletion) -> int:
        """Write one down, before its first file goes.

        Args:
            begun: It.

        Returns:
            Its row.
        """
        said = asdict(begun)
        del said["id"], said["begun_at"]
        said["ids"] = dict(begun.ids)
        said["folders"] = [
            {
                "root": str(one.root),
                "folder": str(one.folder),
                "videos": sorted(one.videos),
                "others": sorted(one.others),
            }
            for one in begun.folders
        ]
        cursor = self._conn.execute(
            "INSERT INTO begun_deletion (begun_at, said) VALUES (?, ?)", (begun.begun_at, json.dumps(said))
        )
        assert cursor.lastrowid is not None  # an INSERT always gives one
        return cursor.lastrowid

    @serialised
    def forget(self, row_id: int) -> None:
        """Drop one: it ended, or was settled.

        Args:
            row_id: Its row.
        """
        self._conn.execute("DELETE FROM begun_deletion WHERE id = ?", (row_id,))


def _read(row_id: int, begun_at: float, said: dict[str, Any]) -> BegunDeletion:
    """Build a deletion back from its row.

    Args:
        row_id: The row.
        begun_at: When it began.
        said: Its JSON.

    Returns:
        It.
    """
    folders = tuple(
        BegunFolder(Path(one["root"]), Path(one["folder"]), frozenset(one["videos"]), frozenset(one["others"]))
        for one in said.pop("folders")
    )
    kept = said.pop("kept")
    return BegunDeletion(
        id=row_id,
        begun_at=begun_at,
        folders=folders,
        spelled=tuple(said.pop("spelled")),
        kept=None if kept is None else (kept[0], kept[1]),
        **said,
    )
