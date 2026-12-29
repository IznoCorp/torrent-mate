"""What a release brought beside its video: the proof asked before a file is left out of a medium.

What is filed is a list of what is KEPT: videos, subtitles, audio, archives, a disc's structure, a sheet that identifies
the medium, and what the application writes. Anything else a release carries (its text files and links, its cover, its
screenshots) is left out. A name does not tell a release's cover from a poster a person put there, so each such file is
remembered by its content when the ingest copies it (``app.db``, ``brought_file``), before a person can reach the staged
folder. A file whose content is not there is a person's, or unknown: it is never removed.
"""

from __future__ import annotations

import hashlib
import sqlite3
import time
from contextlib import closing
from pathlib import Path, PurePath
from typing import Final

from personalscraper.core.app_store import connect_for_write
from personalscraper.core.media_types import (
    AUDIO_EXTENSIONS,
    SUBTITLE_EXTENSIONS,
    VIDEO_EXTENSIONS,
    is_archive_filename,
)
from personalscraper.logger import get_logger
from personalscraper.naming_patterns import is_merge_landing, walk_entries
from personalscraper.nfo_utils import is_nfo_complete

__all__ = ["NOTABLE_BYTES", "BroughtFiles", "beside_the_medium", "is_kept_kind"]

log = get_logger("brought_files")

#: From this size on, a file of an unknown kind is never left out, whoever brought it: a screenshot of a 4K film stays
#: under it, and a video in a container the application does not know (``.iso``, ``.divx``) is far above.
NOTABLE_BYTES: Final = 32 * 1024 * 1024

_KEPT_EXTENSIONS: Final = VIDEO_EXTENSIONS | SUBTITLE_EXTENSIONS | AUDIO_EXTENSIONS
#: The folders of a disc: each of their files, menus and indexes included, is part of the video.
_DISC_FOLDERS: Final = frozenset({"bdmv", "certificate", "video_ts", "audio_ts", "hvdvd_ts"})
#: The hidden folder an extraction works in (``process/extract.py``): its files are still in their archive.
_EXTRACTION_PREFIX: Final = ".extracting-"


def is_kept_kind(below: PurePath) -> bool:
    """Whether a file is of a kind that is always filed with its medium.

    Args:
        below: The file's path below the folder looked at.

    Returns:
        ``True`` for a video, a subtitle, an audio track, an archive (the verification blocks on it) or a disc's file.
    """
    if any(part.casefold() in _DISC_FOLDERS for part in below.parts[:-1]):
        return True
    return below.suffix.lstrip(".").lower() in _KEPT_EXTENSIONS or is_archive_filename(below.name)


def beside_the_medium(folder: Path) -> list[Path]:
    """List the files of a folder that are of no kept kind.

    Args:
        folder: A medium's folder, or a download's folder or file.

    Returns:
        Them, sorted; never a link, nor a file an interrupted merge or extraction left half-way.

    Raises:
        OSError: A folder in it could not be listed: what it holds is unknown.
    """
    if folder.is_file():
        entries: list[Path] | None = [folder]
    else:
        entries = walk_entries(folder)
    if entries is None:
        raise OSError(f"a folder could not be listed under {folder}")
    found = []
    for path in sorted(entries):
        below = path.relative_to(folder.parent if path == folder else folder)
        if path.is_symlink() or not path.is_file() or is_kept_kind(below) or is_merge_landing(below):
            continue
        if any(part.startswith(_EXTRACTION_PREFIX) for part in below.parts[:-1]):
            continue
        found.append(path)
    return found


def _holds_a_medium(content: Path) -> bool:
    """Whether a download holds a video, or an archive that may hold one.

    Args:
        content: The download's folder or file.

    Returns:
        ``False`` for a book, music or an application: nothing of it is ever left out, and it may hold many files.

    Raises:
        OSError: A folder in it could not be listed.
    """
    entries = [content] if content.is_file() else walk_entries(content)
    if entries is None:
        raise OSError(f"a folder could not be listed under {content}")
    videos = VIDEO_EXTENSIONS | {"iso"}
    return any(path.suffix.lstrip(".").lower() in videos or is_archive_filename(path.name) for path in entries)


def _sha256(path: Path) -> str:
    """Hash a file's content.

    Args:
        path: The file.

    Returns:
        Its SHA-256.

    Raises:
        OSError: It cannot be read.
    """
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


class BroughtFiles:
    """The record of what releases brought beside their videos, kept in ``app.db``."""

    def __init__(self, app_db: Path | None) -> None:
        """Bind the record to the store; nothing is opened yet.

        Args:
            app_db: ``app.db``; ``None``, or a file not there, records nothing and proves nothing.
        """
        self._app_db = app_db

    def note(self, content: Path) -> None:
        """Remember what a release's content holds beside its video.

        It never fails the act it follows: a file not recorded is never removed, and the clean says it was kept.

        Args:
            content: The release's folder or file, as it was just copied, moved or extracted.
        """
        if self._app_db is None or not self._app_db.exists():
            return
        try:
            if not _holds_a_medium(content):
                return
            digests = [_sha256(path) for path in beside_the_medium(content) if path.stat().st_size < NOTABLE_BYTES]
            if not digests:
                return
            now = time.time()
            with closing(connect_for_write(self._app_db)) as conn:
                conn.executemany(
                    "INSERT INTO brought_file (sha256, brought_at) VALUES (?, ?) "
                    "ON CONFLICT (sha256) DO UPDATE SET brought_at = excluded.brought_at",
                    [(digest, now) for digest in digests],
                )
        except (OSError, sqlite3.Error) as exc:
            log.warning("brought_files.not_recorded", path=str(content), error=str(exc))

    def left_out(self, path: Path) -> bool:
        """Whether a file is a release's and no part of its medium.

        Args:
            path: A file :func:`beside_the_medium` listed.

        Returns:
            ``False`` for a file no release is known to have brought, one of notable size, or a sheet that names its
            medium at a provider: an identification is never destroyed.

        Raises:
            OSError: The file or the record cannot be read: nothing is proven, and the file is not to be removed.
        """
        if self._app_db is None or not self._app_db.exists() or path.stat().st_size >= NOTABLE_BYTES:
            return False
        digest = _sha256(path)
        try:
            with closing(connect_for_write(self._app_db)) as conn:
                row = conn.execute("SELECT 1 FROM brought_file WHERE sha256 = ?", (digest,)).fetchone()
        except sqlite3.Error as exc:
            raise OSError(f"the record of the files brought cannot be read: {exc}") from exc
        return row is not None and not is_identifying_sheet(path)


def is_identifying_sheet(path: Path) -> bool:
    """Whether a file is a sheet that names its medium at a provider.

    Args:
        path: The file.

    Returns:
        ``True`` for an NFO holding a provider's id, whoever wrote it.
    """
    return path.suffix.lower() == ".nfo" and is_nfo_complete(path)
