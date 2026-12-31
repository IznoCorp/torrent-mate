"""What the trailers lack on this machine, and those that are none, said once when the supervisor starts.

Each medium's trailer runs in a process of its own: said there, the same line came once per medium.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path
from typing import TYPE_CHECKING, Final

from personalscraper.core.media_types import is_trailer_path, media_folder_of
from personalscraper.core.sqlite import connect_read_only
from personalscraper.logger import get_logger
from personalscraper.trailers.discovery.youtube_search import youtube_api_key_from_env
from personalscraper.trailers.discovery.ytdlp_downloader import missing_solver

if TYPE_CHECKING:
    from personalscraper.conf.models.config import Config
    from personalscraper.config import Settings

log = get_logger(__name__)

#: The files one line names; the count says the rest.
_NAMED: Final = 20

_VERTICAL_VIDEOS: Final = """
SELECT DISTINCT disk.mount_path, path.rel_path, media_file.filename
FROM media_stream
JOIN media_file ON media_file.id = media_stream.file_id
JOIN path ON path.id = media_file.path_id
JOIN disk ON disk.id = path.disk_id
WHERE media_stream.kind = 'video' AND media_stream.height > media_stream.width
  AND media_file.deleted_at IS NULL AND disk.mount_path IS NOT NULL
ORDER BY path.rel_path
"""


def vertical_trailers(conn: sqlite3.Connection) -> list[Path]:
    """Return the library's trailers that are taller than wide, by what the index read of them.

    A film's trailer is not: such a file is another video about the film. Nothing here removes it:
    ``trailers remove-vertical`` does.

    Args:
        conn: The library index.

    Returns:
        Their paths.
    """
    return [
        Path(mount) / folder / name
        for mount, folder, name in conn.execute(_VERTICAL_VIDEOS)
        if is_trailer_path(media_folder_of(Path(folder)), Path(folder, name))
    ]


def log_vertical_trailers(library_db: Path | None) -> None:
    """Log, in one line, the trailers of the library that are none.

    Args:
        library_db: The library index, or ``None`` without one; read only, never created.
    """
    if library_db is None:
        return
    try:
        with closing(connect_read_only(library_db)) as conn:
            found = vertical_trailers(conn)
    except sqlite3.Error as exc:
        log.warning("trailers_vertical_unread", error=str(exc))
        return
    if found:
        log.warning(
            "trailers_vertical_in_library",
            count=len(found),
            paths=[str(path) for path in found[:_NAMED]],
            effect="a vertical video is not a film's trailer; trailers remove-vertical moves it out",
            hint="« trailers audit » lists them all",
        )


def log_what_trailers_lack(config: Config, settings: Settings) -> None:
    """Log what is missing for the trailers to come at their best, and what is lost without it.

    Args:
        config: The environment's configuration.
        settings: Its secrets.
    """
    if not config.trailers.enabled:
        return
    if (lacking := missing_solver()) is not None:
        log.warning(
            "trailers_solver_missing",
            missing=lacking,
            effect="YouTube's challenges are not solved: some trailers are refused, others come in a lower quality",
            hint="put deno or node on the PATH; yt-dlp-ejs is installed at the version yt-dlp names",
        )
    if not (settings.youtube_api_key or youtube_api_key_from_env()):
        log.warning(
            "trailers_youtube_api_key_missing",
            effect="the search of a trailer TMDB does not hold goes through yt-dlp: slower, and refused along "
            "with the downloads when YouTube refuses this machine",
            hint="set YOUTUBE_API_KEY (the secrets of the settings)",
        )
