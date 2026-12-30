"""What a release brought beside its video, and what of it may be left out of the medium.

WHAT MAY BE LEFT OUT IS A SHORT CLOSED LIST (:data:`LEFT_OUT_EXTENSIONS`): a release's texts, links, images and fonts, and its
NFO when it names no provider. Every other kind is kept, one nobody thought of first of all: listed the other way round,
the kinds to keep left out a DVD's menus and an archive's last volumes. Of the list itself, a file stays when it is in a
disc's structure, empty, big, or named by a file that stays.

A file of the list goes only on the proof that it is the release's own. The ingest records each as it lands (``app.db``,
``brought_file``): its release, its place in it, its content and its identity on the disk. A person's file has none, a
copy of the release's cover included.
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
import time
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass, field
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
from personalscraper.nfo_utils import may_name_a_provider

__all__ = ["LEFT_OUT_EXTENSIONS", "NOTABLE_BYTES", "BroughtFiles", "Sorted", "is_known_kind", "sort_out"]

log = get_logger("brought_files")

_IMAGES: Final = frozenset({"jpg", "jpeg", "png", "gif", "bmp", "webp"})
_TEXTS: Final = frozenset({"txt", "url", "website", "html", "htm", "lnk", "desktop", "md5", "sfv", "diz"})
#: The fonts a release gives with its subtitles, for a computer to install: no player of the library reads them there.
_FONTS: Final = frozenset({"ttf", "otf", "ttc", "woff", "woff2"})
#: The only kinds of file ever left out. A kind is added here when it is seen in a release, never by exclusion.
LEFT_OUT_EXTENSIONS: Final = _IMAGES | _TEXTS | _FONTS | {"nfo"}

#: From this size on, a file is kept whatever its kind: a screenshot of a 4K film stays under it.
NOTABLE_BYTES: Final = 32 * 1024 * 1024

#: The folders of a disc, and the files that make any other folder one (a DVD laid flat).
_DISC_FOLDERS: Final = frozenset({"bdmv", "certificate", "video_ts", "audio_ts", "hvdvd_ts", "jacket_p"})
_DISC_EXTENSIONS: Final = frozenset({"ifo", "bup", "vob", "m2ts", "mpls"})
#: The media no other list names: nothing to say of them when they stay.
_OTHER_MEDIA: Final = frozenset({"mks", "mk3d", "eac3", "thd", "truehd", "dtshd", "iso", "img", "clpi", "bdmv"})
_MEDIA: Final = VIDEO_EXTENSIONS | AUDIO_EXTENSIONS | _OTHER_MEDIA
#: The hidden folder an extraction works in (``process/extract.py``): its files are still in their archive.
_EXTRACTION_PREFIX: Final = ".extracting-"

#: A line of a subtitle kept as text: MicroDVD, MPL2, or a time first.
_TIMED_LINE: Final = re.compile(rb"^\s*(?:\{\d+\}\{\d*\}|\[\d+\]\[\d*\]|\[?\d{1,2}:\d{2}:\d{2})", re.MULTILINE)


@dataclass
class Sorted:
    """What a folder's files are, once each was judged.

    Attributes:
        left_out: The release's files that are no part of the medium.
        kept: Those that stay, though of no kind a medium is made of.
        failed: Those of them that could not be judged, and why.
    """

    left_out: list[Path] = field(default_factory=list)
    kept: list[Path] = field(default_factory=list)
    failed: dict[Path, Exception] = field(default_factory=dict)


def _extension(path: PurePath) -> str:
    """A file's extension.

    Args:
        path: The file.

    Returns:
        It, without its dot, in lower case.
    """
    return path.suffix.lstrip(".").lower()


def is_known_kind(below: PurePath) -> bool:
    """Whether a file is of a kind a medium is made of: nothing to say when it stays.

    Args:
        below: The file's path below the folder looked at.

    Returns:
        ``True`` for a video, a subtitle, an audio track, an archive or a disc's file.
    """
    if any(part.casefold() in _DISC_FOLDERS for part in below.parts[:-1]):
        return True
    return _extension(below) in _MEDIA | SUBTITLE_EXTENSIONS | _DISC_EXTENSIONS or is_archive_filename(below.name)


def _files(folder: Path) -> list[Path]:
    """List a folder's files.

    Args:
        folder: The folder.

    Returns:
        Them, sorted; never a link, nor what an interrupted merge or extraction left half-way.

    Raises:
        OSError: A folder in it could not be listed: what it holds is unknown.
    """
    entries = walk_entries(folder)
    if entries is None:
        raise OSError(f"a folder could not be listed under {folder}")
    found = []
    for path in sorted(entries):
        below = path.relative_to(folder)
        if path.is_symlink() or not path.is_file() or is_merge_landing(below):
            continue
        if not any(part.startswith(_EXTRACTION_PREFIX) for part in below.parts[:-1]):
            found.append(path)
    return found


def _disc_folders(files: list[Path]) -> frozenset[Path]:
    """The folders that hold a disc's files, by name or by what lies in them.

    Args:
        files: The files of the medium's folder.

    Returns:
        Them.
    """
    named = {parent for path in files for parent in path.parents if parent.name.casefold() in _DISC_FOLDERS}
    return frozenset(named | {path.parent for path in files if _extension(path) in _DISC_EXTENSIONS})


def _may_be_left_out(path: Path, discs: frozenset[Path]) -> bool:
    """Whether a file is one a release carries beside its medium, whoever brought it.

    Args:
        path: The file.
        discs: The folders that hold a disc.

    Returns:
        ``False`` for a kind that is not on the list, and for one that may matter to the medium.

    Raises:
        OSError: It could not be read.
    """
    kind = _extension(path)
    if kind not in LEFT_OUT_EXTENSIONS or not discs.isdisjoint(path.parents):
        return False
    if not 0 < path.stat().st_size < NOTABLE_BYTES:
        return False
    if kind == "nfo":
        return not may_name_a_provider(path)
    return kind != "txt" or len(_TIMED_LINE.findall(path.read_bytes())) < 2


def _names(content: bytes, name: str) -> bool:
    """Whether a file's content names another file.

    Args:
        content: The content, its ASCII letters in lower case.
        name: The other file's name.

    Returns:
        Whether it holds it, in one of the encodings such files are written in.
    """
    spelled = {name.encode(encoding, "ignore").lower() for encoding in ("utf-8", "latin-1", "utf-16-le")}
    return any(one and one in content for one in spelled)


def sort_out(folder: Path, brought: Callable[[Path], bool]) -> Sorted:
    """Tell a release's files that are no part of its medium from those that stay.

    A file that cannot be judged stays, whatever went wrong, and the others are judged all the same.

    Args:
        folder: The medium's folder, or the download's.
        brought: Whether a file is proved to be the release's own.

    Returns:
        What each file is, a file of a kind media are made of left aside.

    Raises:
        OSError: A folder in it could not be listed: what it holds is unknown.
    """
    files = _files(folder)
    discs = _disc_folders(files)
    result = Sorted()
    for path in files:
        try:
            out = _may_be_left_out(path, discs) and brought(path)
        except Exception as exc:  # noqa: BLE001 — whatever a file holds, it stays and the others go on
            result.failed[path] = exc
            out = False
        if out:
            result.left_out.append(path)
        elif not is_known_kind(path.relative_to(folder)):
            result.kept.append(path)
    _keep_what_is_named(files, result)
    return result


def _keep_what_is_named(files: list[Path], result: Sorted) -> None:
    """Keep each file that a file which stays names: a subtitle's images, a sheet's.

    Args:
        files: Every file of the folder.
        result: What each is, updated in place.
    """
    leaving = set(result.left_out)
    readers = [path for path in files if path not in leaving and _extension(path) not in _MEDIA | _IMAGES]
    while readers and result.left_out:
        reader = readers.pop()
        if is_archive_filename(reader.name):
            continue
        try:
            if reader.stat().st_size >= NOTABLE_BYTES:
                continue
            content = reader.read_bytes().lower()
            named = [path for path in result.left_out if _names(content, path.name)]
        except Exception as exc:  # noqa: BLE001 — it may name any of them
            result.failed[reader] = exc
            named = list(result.left_out)
        result.left_out = [path for path in result.left_out if path not in named]
        result.kept += named
        readers += [path for path in named if _extension(path) not in _IMAGES]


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


def _mark(path: Path) -> str:
    """Read a file's identity on the disk, which a rename keeps and a copy never has.

    Args:
        path: The file.

    Returns:
        Its inode, size and date in one word.

    Raises:
        OSError: It cannot be read.
    """
    found = path.lstat()
    return f"{found.st_ino}:{found.st_size}:{found.st_mtime_ns}"


class BroughtFiles:
    """The record of what releases brought beside their videos, kept in ``app.db``."""

    def __init__(self, app_db: Path | None) -> None:
        """Bind the record to the store; nothing is opened yet.

        Args:
            app_db: ``app.db``; ``None``, or a file not there, records nothing and proves nothing.
        """
        self._app_db = app_db

    def note(self, content: Path, release: str | None = None) -> None:
        """Remember what a release's folder holds beside its video, where it has just landed in the staging.

        It never fails the act it follows, whatever goes wrong: a file not recorded stays, and the clean says it.

        Args:
            content: The folder, as it was just copied, moved or extracted; a single file has nothing beside it.
            release: The release's folder name, when *content* is not named after it.
        """
        try:
            if self._app_db is None or not self._app_db.exists() or not content.is_dir():
                return
            files = _files(content)
            if not any(_extension(path) in _MEDIA or is_archive_filename(path.name) for path in files):
                return  # a book or an application: nothing of it is ever left out
            now = time.time()
            rows = [
                (release or content.name, path.relative_to(content).as_posix(), _sha256(path), _mark(path), now)
                for path in files
                if _extension(path) in LEFT_OUT_EXTENSIONS and 0 < path.stat().st_size < NOTABLE_BYTES
            ]
            if not rows:
                return
            with closing(connect_for_write(self._app_db)) as conn:
                conn.executemany(
                    "INSERT OR REPLACE INTO brought_file (release, relative, sha256, mark, brought_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    rows,
                )
        except Exception as exc:  # noqa: BLE001 — the transfer is done: nothing here may undo what follows it
            log.warning("brought_files.not_recorded", path=str(content), error=str(exc))

    def landed(self, folder: Path) -> Callable[[Path], bool]:
        """Bind the proof a staged file asks: it is the very file a release brought, at the place it had in it.

        Args:
            folder: The staged medium's folder. The sort may have put the release's folder inside it.

        Returns:
            Whether a file of it is; it raises ``OSError`` when the file or the record cannot be read.
        """

        def proven(path: Path) -> bool:
            """Whether the file is the release's own.

            Args:
                path: The file.

            Returns:
                ``False`` for a copy of one, or one given another name or place.
            """
            below = path.relative_to(folder).parts
            rows = self._read("SELECT relative, sha256 FROM brought_file WHERE mark = ?", (_mark(path),))
            places = [sha256 for relative, sha256 in rows if below[-len(parts := PurePath(relative).parts) :] == parts]
            return bool(places) and _sha256(path) in places

        return proven

    def held_by(self, source: Path) -> Callable[[Path], bool]:
        """Bind the proof a download's own file asks: its release was ingested with this content at this place.

        Args:
            source: The download's folder.

        Returns:
            Whether a file of it was; it raises ``OSError`` when the file or the record cannot be read.
        """

        def proven(path: Path) -> bool:
            """Whether the file is one the ingest took from this download.

            Args:
                path: The file.

            Returns:
                Whether it is recorded.
            """
            rows = self._read(
                "SELECT sha256 FROM brought_file WHERE release = ? AND relative = ?",
                (source.name, path.relative_to(source).as_posix()),
            )
            return bool(rows) and _sha256(path) in {row[0] for row in rows}

        return proven

    def _read(self, query: str, params: tuple[str, ...]) -> list[tuple[str, ...]]:
        """Read the record.

        Args:
            query: The query.
            params: Its parameters.

        Returns:
            The rows; none without a store.

        Raises:
            OSError: The record cannot be read: nothing is proven.
        """
        if self._app_db is None or not self._app_db.exists():
            return []
        try:
            with closing(connect_for_write(self._app_db)) as conn:
                return conn.execute(query, params).fetchall()
        except sqlite3.Error as exc:
            raise OSError(f"the record of the files brought cannot be read: {exc}") from exc
