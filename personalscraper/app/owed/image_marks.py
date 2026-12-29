"""What each image of the library is, remembered by its size and its date: the daily look opens none that did not move.

An image never seen is judged by both its ends, which show one cut short; it is read whole only when they do not settle
it, or when a file already judged changed.
"""

from __future__ import annotations

import os
import sqlite3
import stat
from contextlib import closing
from pathlib import Path
from typing import Final

from personalscraper.core.app_store import connect_for_write
from personalscraper.core.image_file import ImageState, image_state, state_of_start
from personalscraper.logger import get_logger

__all__ = ["ImageMarks"]

log = get_logger("app.owed.image_marks")

#: How much of each end is read.
_END_BYTES: Final = 64

_JPEG: Final = (b"\xff\xd8\xff", b"\xff\xd9")
_PNG: Final = (b"\x89PNG\r\n\x1a\n", b"IEND\xaeB`\x82")


def _whole_by_its_ends(start: bytes, end: bytes) -> bool:
    """Whether both ends of a file are those of a whole JPEG or PNG.

    Args:
        start: Its first bytes.
        end: Its last ones.

    Returns:
        ``False`` when they do not say so, which does not say that it is broken.
    """
    return any(start.startswith(first) and end.endswith(last) for first, last in (_JPEG, _PNG))


class ImageMarks:
    """The judgements kept in ``app.db``, read once."""

    def __init__(self, app_db: Path) -> None:
        """Hold the store; nothing is read yet.

        Args:
            app_db: ``app.db``; where it is not there, every image is judged anew.
        """
        self._app_db = app_db
        self._marks: dict[str, tuple[int, int, str]] | None = None
        self._judged: list[tuple[str, int, int, str]] = []

    def state(self, path: Path) -> ImageState:
        """Judge what is at an image's place.

        Args:
            path: The place.

        Returns:
            Its state; ``UNREAD`` when the disk did not give it, which is not kept.
        """
        if path.is_symlink():
            # Its target may be away, or moved: it is judged by the one rule each time, and nothing of it is kept.
            return image_state(path)
        try:
            found = path.stat()
        except (FileNotFoundError, NotADirectoryError):
            return ImageState.ABSENT
        except OSError:
            return ImageState.UNREAD
        if not stat.S_ISREG(found.st_mode):
            return ImageState.UNREAD
        mark = self._read().get(str(path))
        if mark is not None and mark[:2] == (found.st_size, found.st_mtime_ns):
            return ImageState(mark[2])
        state = self._by_its_ends(path, found.st_size) if mark is None else None
        if state is None:
            state = image_state(path)
        if state in (ImageState.REAL, ImageState.STAND_IN, ImageState.BROKEN):
            self._read()[str(path)] = (found.st_size, found.st_mtime_ns, state.value)
            self._judged.append((str(path), found.st_size, found.st_mtime_ns, state.value))
        return state

    @staticmethod
    def _by_its_ends(path: Path, size: int) -> ImageState | None:
        """Judge an image without reading it whole.

        Args:
            path: The file.
            size: Its size.

        Returns:
            Its state; ``None`` when only its whole content tells.
        """
        try:
            # Unbuffered: a buffer would read a whole block of the disk for each end.
            with path.open("rb", buffering=0) as file:
                start = file.read(_END_BYTES)
                file.seek(max(0, size - _END_BYTES), os.SEEK_SET)
                end = file.read(_END_BYTES)
        except OSError:
            return ImageState.UNREAD
        return state_of_start(start) if _whole_by_its_ends(start, end) else None

    def _read(self) -> dict[str, tuple[int, int, str]]:
        """Every mark kept.

        Returns:
            Them, by path; none when the store cannot be read.
        """
        if self._marks is None:
            self._marks = {}
            if self._app_db.exists():
                try:
                    with closing(connect_for_write(self._app_db)) as conn:
                        rows = conn.execute("SELECT path, size, mtime_ns, state FROM image_mark").fetchall()
                    self._marks = {path: (size, mtime, state) for path, size, mtime, state in rows}
                except sqlite3.Error as exc:
                    log.warning("owed.image_marks_unread", error=str(exc))
        return self._marks

    def keep(self) -> None:
        """Remember what was judged since the last call; what cannot be kept is judged anew the next day."""
        judged, self._judged = self._judged, []
        if not judged or not self._app_db.exists():
            return
        try:
            with closing(connect_for_write(self._app_db)) as conn:
                conn.execute("BEGIN")
                conn.executemany(
                    "INSERT OR REPLACE INTO image_mark (path, size, mtime_ns, state) VALUES (?, ?, ?, ?)", judged
                )
                conn.execute("COMMIT")
        except sqlite3.Error as exc:
            log.warning("owed.image_marks_not_kept", error=str(exc))
