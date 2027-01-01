"""Read again the tracks of files named one by one, for an act about to judge them.

The enrichment (:mod:`~personalscraper.indexer.scanner._modes.enrich`) takes a file again by its own rule, over
whole disks. An act that compares a few videos asks here for those few alone, so that nobody has to run a pass first.
"""

from __future__ import annotations

import sqlite3
import stat
from collections.abc import Sequence
from pathlib import Path

from personalscraper.core.sqlite import refuse_newer_schema
from personalscraper.indexer.db import _apply_pragmas
from personalscraper.indexer.mediainfo import MediaInfoUnavailableError
from personalscraper.indexer.migrations import MIGRATIONS_DIR as LIBRARY_MIGRATIONS_DIR
from personalscraper.indexer.scanner import _modes as modes_api
from personalscraper.indexer.unread_videos import GIVEN_UP_SQL
from personalscraper.logger import get_logger

log = get_logger("indexer.read_headers")


def read_headers(db_path: Path, files: Sequence[tuple[int, Path]]) -> int:
    """Read the headers of *files*, one after the other, and write their tracks in the index.

    A file that is not the one indexed (gone, a link, another size or modification time) is left as it is: the scan
    has to see it first. So is one whose every allowed read failed, and every file when no reader is installed —
    a file is never stamped read without having been read. A failed read is logged and leaves no track known.

    Args:
        db_path: ``library.db``.
        files: ``(media_file.id, its path)``, in the order to read them.

    Returns:
        How many files were read.
    """
    if not files:
        return 0
    try:
        reader = modes_api.MediaInfoWrapper(min_size_mb=0)
    except MediaInfoUnavailableError:
        log.warning("indexer.read_headers.mediainfo_unavailable", files=len(files))
        return 0
    read = 0
    # Each statement commits on its own: no write is held open while the next file is read.
    conn = sqlite3.connect(str(db_path), isolation_level=None)
    try:
        refuse_newer_schema(conn, LIBRARY_MIGRATIONS_DIR)
        _apply_pragmas(conn)
        for file_id, path in files:
            indexed = conn.execute(
                "SELECT mf.size_bytes, mf.mtime_ns FROM media_file mf"  # noqa: S608 — a fixed expression
                f" WHERE mf.id = ? AND mf.deleted_at IS NULL AND NOT {GIVEN_UP_SQL}",
                (file_id,),
            ).fetchone()
            try:
                held = path.lstat()
                found = (held.st_size, held.st_mtime_ns // 1_000_000_000)
                if indexed is None or not stat.S_ISREG(held.st_mode):
                    continue
                if found != (indexed[0], indexed[1] // 1_000_000_000):
                    continue
                modes_api._enrich_one_file(conn, file_id, path, None, reader, path.parent)
            except (OSError, sqlite3.Error) as exc:
                log.warning("indexer.read_headers.file_error", path=str(path), error=str(exc))
                continue
            read += 1
    finally:
        conn.close()
    log.info("indexer.read_headers.done", read=read, asked=len(files))
    return read
