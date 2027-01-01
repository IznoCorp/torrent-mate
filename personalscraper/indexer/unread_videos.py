"""The videos in place whose tracks nobody could read: which ones, how many tries, and when a pass takes them again.

A video with no ``media_stream`` row has no quality, no language and no duration on any screen. The enrich pass takes
it again by itself, whatever ``enriched_at`` says, until :data:`MAX_TRIES` passes failed on the same content.

It takes too the Matroska files read before the titles of their tracks were kept, when one of those names no language.
"""

from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass
from typing import Final

from personalscraper.core.media_types import VIDEO_EXTENSIONS
from personalscraper.indexer._container_fastpath import WRAPPED_VIDEO_CODEC

#: How many passes may fail on one content before it is left alone, until it changes.
MAX_TRIES: Final[int] = 5

_IS_VIDEO_SQL: Final[str] = " OR ".join(f"mf.filename LIKE '%.{one}'" for one in sorted(VIDEO_EXTENSIONS))

#: Whether the ``media_file`` row ``mf`` is a video with content and no track known.
NO_TRACK_SQL: Final[str] = (
    f"(mf.size_bytes > 0 AND ({_IS_VIDEO_SQL}) AND NOT EXISTS (SELECT 1 FROM media_stream ms WHERE ms.file_id = mf.id))"
)

# Whether the video of ``mf`` is known by the name of its wrapper alone, and not by its codec.
_CODEC_UNKNOWN_SQL: Final[str] = (
    "EXISTS (SELECT 1 FROM media_stream ms WHERE ms.file_id = mf.id AND ms.kind = 'video'"
    f" AND rtrim(ms.codec, char(0)) = '{WRAPPED_VIDEO_CODEC}')"
)

# Whether a Matroska file of ``mf`` holds a track that names no language and whose title nobody looked for. « en » is
# there what a reader fills in for a language left out (``library_view.audio_language``). An AVI's or an MP4's titles
# name no language (122 of them read on 2026-12-30, none did): those files are not read again for it.
_TITLE_UNREAD_SQL: Final[str] = (
    "((mf.filename LIKE '%.mkv' OR mf.filename LIKE '%.webm') AND EXISTS (SELECT 1 FROM media_stream ms"
    " WHERE ms.file_id = mf.id AND ms.kind IN ('audio', 'subtitle') AND ms.title IS NULL"
    " AND (COALESCE(ms.lang, '') IN ('', 'en', 'und', 'unk', 'mis', 'mul', 'zxx') OR ms.lang GLOB 'q[a-t][a-z]')))"
)

#: Whether a pass already tried the content ``mf`` holds, and read less than it should.
TRIED_SQL: Final[str] = (
    "EXISTS (SELECT 1 FROM unread_video uv WHERE uv.file_id = mf.id AND uv.size_bytes = mf.size_bytes"
    " AND uv.mtime_ns = mf.mtime_ns)"
)

#: Whether every try allowed on the content ``mf`` holds has failed.
GIVEN_UP_SQL: Final[str] = (
    "EXISTS (SELECT 1 FROM unread_video uv WHERE uv.file_id = mf.id AND uv.size_bytes = mf.size_bytes"
    f" AND uv.mtime_ns = mf.mtime_ns AND uv.tries >= {MAX_TRIES})"
)

# Whether the video of ``mf`` changed after it was read, by its change time: a rename moves that time alone, and the
# duplicates (:mod:`~personalscraper.indexer.duplicates`) then hold the file's tracks as out of date. A replacing file
# can carry an older modification time over, never an older change time.
_RENAMED_SINCE_SQL: Final[str] = f"(({_IS_VIDEO_SQL}) AND mf.enriched_at < (mf.ctime_ns / 1000000000))"

#: Whether an enrich pass takes the ``media_file`` row ``mf``: never read, changed since, a video whose change time is
#: after its reading, or a video with no track or whose codec is not known, or with an unnamed track whose title was
#: never looked for.
ENRICH_DUE_SQL: Final[str] = (
    f"((mf.enriched_at IS NULL OR mf.enriched_at < (mf.mtime_ns / 1000000000) OR {_RENAMED_SINCE_SQL} OR {NO_TRACK_SQL}"
    f" OR {_CODEC_UNKNOWN_SQL} OR {_TITLE_UNREAD_SQL})"
    f" AND NOT {GIVEN_UP_SQL})"
)


@dataclass(frozen=True)
class UnreadVideos:
    """The live videos with no track known.

    Attributes:
        total: How many.
        given_up: Those among them no pass tries again until they change.
    """

    total: int
    given_up: int


def count_unread(conn: sqlite3.Connection) -> UnreadVideos:
    """Count the live videos with no track known.

    Args:
        conn: A connection to ``library.db``; one of an older schema knows no given-up video.

    Returns:
        The counts.

    Raises:
        sqlite3.Error: The index cannot be read.
    """
    known = conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'unread_video'").fetchone()
    row = conn.execute(
        f"SELECT COUNT(*), COALESCE(SUM({GIVEN_UP_SQL if known else '0'}), 0) FROM media_file mf"  # noqa: S608
        f" WHERE mf.deleted_at IS NULL AND {NO_TRACK_SQL}"
    ).fetchone()
    return UnreadVideos(int(row[0]), int(row[1]))


def causes_of(conn: sqlite3.Connection, limit: int) -> list[str]:
    """Name some of the videos with no track known, each with why the last try failed.

    Args:
        conn: A connection to ``library.db``.
        limit: How many at most.

    Returns:
        ``"<file name> (<cause>)"``, the file name alone for one no pass tried yet.
    """
    rows = conn.execute(
        "SELECT mf.filename, uv.cause FROM media_file mf LEFT JOIN unread_video uv ON uv.file_id = mf.id"  # noqa: S608
        f" WHERE mf.deleted_at IS NULL AND {NO_TRACK_SQL} ORDER BY uv.tries DESC, mf.id LIMIT ?",
        (limit,),
    ).fetchall()
    return [str(name) if cause is None else f"{name} ({cause})" for name, cause in rows]


def record_unread(conn: sqlite3.Connection, file_id: int, cause: str) -> int:
    """Count one more pass that read no track of a video.

    Args:
        conn: Open SQLite connection; the caller commits.
        file_id: The ``media_file`` row.
        cause: Why.

    Returns:
        How many passes failed on this content, this one included.
    """
    row = conn.execute(
        """
        INSERT INTO unread_video (file_id, size_bytes, mtime_ns, tries, tried_at, cause)
        SELECT id, size_bytes, mtime_ns, 1, ?, ? FROM media_file WHERE id = ?
        ON CONFLICT(file_id) DO UPDATE SET
            tries = CASE WHEN size_bytes = excluded.size_bytes AND mtime_ns = excluded.mtime_ns
                         THEN tries + 1 ELSE 1 END,
            size_bytes = excluded.size_bytes,
            mtime_ns = excluded.mtime_ns,
            tried_at = excluded.tried_at,
            cause = excluded.cause
        RETURNING tries
        """,
        (int(time.time()), cause, file_id),
    ).fetchone()
    return int(row[0]) if row is not None else 0


def forget_unread(conn: sqlite3.Connection, file_id: int) -> None:
    """Drop what was recorded of a video whose tracks were just read.

    Args:
        conn: Open SQLite connection; the caller commits.
        file_id: The ``media_file`` row.
    """
    conn.execute("DELETE FROM unread_video WHERE file_id = ?", (file_id,))
