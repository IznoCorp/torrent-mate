"""What the application wrote into a media folder, and for which medium: the proof a removal asks before it acts.

A folder corrected into another medium still holds the sheet and the images of the one it was first taken for. They
must go, and a file a person put there must not: a name proves nothing, since a person's image bears the name the
application would give its own. So each file written is remembered by its content with the medium its folder's sheet
named then (``app.db``, ``written_file``), wherever it is moved or renamed after. A file whose content is not there,
one a person edited included, is not the application's and is never removed.
"""

from __future__ import annotations

import hashlib
import os
import sqlite3
import time
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Final

from personalscraper.core.app_store import connect_for_write
from personalscraper.core.media_types import TV_TRAILER_SUBFOLDER, is_trailer_filename
from personalscraper.indexer.destructive_journal import OP_DELETE
from personalscraper.logger import get_logger
from personalscraper.naming_patterns import SEASON_DIR_RE, is_merge_landing
from personalscraper.nfo_utils import extract_nfo_metadata, glob_nfo_candidates, is_own_sheet

if TYPE_CHECKING:
    from personalscraper.core.destruction_port import DestructionPort

__all__ = [
    "WrittenFiles",
    "is_sheet_aside",
    "may_be_ours",
    "media_named_by",
    "set_sheet_aside",
    "sheet_held",
    "sheets_aside",
]

log = get_logger("written_files")

#: What the destructive journal says of a former medium's file removed.
_REMOVAL_DETAIL: Final = "written for {}, the folder is now {}"
_SIDECARS: Final = frozenset({".nfo", ".jpg", ".jpeg", ".png"})
_PLEX_HINT: Final = ".plexmatch"
#: The tune Plex plays on a show's page, which an older tool put there.
THEME: Final = "theme.mp3"
#: The name a sheet keeps its content under while its medium is searched again: no reader takes it for a sheet.
_ASIDE: Final = "tvshow.nfo.former"
_HASHED_AT_ONCE: Final = 1 << 20


def media_named_by(folder: Path) -> frozenset[str]:
    """The medium a folder's own sheet names, one key per provider.

    Args:
        folder: The media folder.

    Returns:
        ``"<movie|tvshow>:<provider>:<id>"`` for each id; empty without a sheet that names one.
    """
    show = folder / "tvshow.nfo"
    kind, sheets = ("tvshow", [show]) if show.is_file() else ("movie", glob_nfo_candidates(folder))
    if not sheets or (kind == "movie" and not is_own_sheet(folder, sheets[0].name)):
        return frozenset()
    read = extract_nfo_metadata(sheets[0])
    return frozenset(f"{kind}:{one}:{read[f'{one}_id']}" for one in ("tvdb", "tmdb", "imdb") if read[f"{one}_id"])


def is_trailers_folder(folder: Path) -> bool:
    """Whether a folder is a medium's trailers folder, and not the medium « Trailers », whose sheet it holds.

    Args:
        folder: The folder.

    Returns:
        Whether it is.
    """
    return folder.name.casefold() == TV_TRAILER_SUBFOLDER.casefold() and next(folder.glob("*.nfo"), None) is None


def _medium_folder(path: Path) -> Path:
    """The media folder a file written belongs to: the season and trailer folders are its own.

    Args:
        path: The file.

    Returns:
        The folder.
    """
    folder = path.parent
    if is_trailers_folder(folder):
        folder = folder.parent
    return folder.parent if SEASON_DIR_RE.match(folder.name) else folder


def _sha256(path: Path) -> str:
    """Hash a file's content.

    Args:
        path: The file.

    Returns:
        Its SHA-256.

    Raises:
        OSError: It cannot be read.
    """
    digest = hashlib.sha256()
    with path.open("rb") as file:
        while block := file.read(_HASHED_AT_ONCE):
            digest.update(block)
    return digest.hexdigest()


def may_be_ours(path: Path) -> bool:
    """Whether a file is of a sort the application writes: a sheet, an image, Plex's hint, a trailer, or a theme tune.

    Args:
        path: The file.

    Returns:
        ``False`` for a video, a subtitle, a link, or the landing of an interrupted merge, whatever its content.
    """
    if path.is_symlink() or not path.is_file() or is_merge_landing(path):
        return False
    if path.name == _PLEX_HINT or path.name.startswith(_ASIDE) or path.suffix.lower() in _SIDECARS:
        return True
    if path.name.casefold() == THEME:
        return True
    return is_trailer_filename(path.name) or is_trailers_folder(path.parent)


def is_sheet_aside(name: str) -> bool:
    """Whether a name is one :func:`set_sheet_aside` keeps a show's sheet under.

    Args:
        name: The file's name.

    Returns:
        Whether it is.
    """
    return name.startswith(_ASIDE)


def set_sheet_aside(sheet: Path) -> Path:
    """Keep a show's sheet under a name nothing reads, its medium having to be searched again.

    A show whose search fails, or waits for a decision, is then held back by the verification, which finds no sheet,
    instead of being filed under the identity in doubt; and the sheet, a person's maybe, is not lost.

    Args:
        sheet: The ``tvshow.nfo``.

    Returns:
        Where it is now; a sheet kept earlier is never written over.

    Raises:
        OSError: It could not be renamed.
    """
    aside, count = sheet.with_name(_ASIDE), 1
    while os.path.lexists(aside):
        aside, count = sheet.with_name(f"{_ASIDE}-{count}"), count + 1
    sheet.rename(aside)
    return aside


def sheets_aside(show_dir: Path) -> list[Path]:
    """The sheets of a show :func:`set_sheet_aside` kept.

    Args:
        show_dir: The show's folder.

    Returns:
        Them, by name.
    """
    return sorted(show_dir.glob(f"{_ASIDE}*"))


def sheet_held(sheet: Path) -> Path:
    """Where the sheet a show had when it was last searched is read.

    Args:
        sheet: The ``tvshow.nfo``.

    Returns:
        It, or the last one :func:`set_sheet_aside` kept when it is gone.
    """
    if sheet.exists():
        return sheet
    # Renamed last, not named last: a number freed is given again.
    return max(sheets_aside(sheet.parent), key=lambda one: one.lstat().st_ctime_ns, default=sheet)


class WrittenFiles:
    """The record of what the application wrote, kept in ``app.db``.

    A write to it never fails the act it follows: a file not recorded is only never removed.
    """

    def __init__(self, app_db: Path | None) -> None:
        """Bind the record to the store; nothing is opened yet.

        Args:
            app_db: ``app.db``; ``None``, or a file not there, records nothing and proves nothing.
        """
        self._app_db = app_db

    @property
    def app_db(self) -> Path | None:
        """The store the record is in; ``None`` where nothing is recorded."""
        return self._app_db

    def note(self, path: Path, *, category_by_person: bool = False) -> None:
        """Remember a file just written, for the medium its folder's sheet names now.

        Args:
            path: The file.
            category_by_person: It is a sheet whose category a person chose.
        """
        self._record(path, media_named_by(_medium_folder(path)), category_by_person)

    @contextmanager
    def rewriting(self, path: Path) -> Iterator[None]:
        """Keep a file the application's through a rewrite of its own; a person's stays a person's.

        Args:
            path: The file the block rewrites.

        Yields:
            Once, for the rewrite.
        """
        try:
            media, category_by_person = self._recorded(path)
        except OSError as exc:
            log.warning("written_files.unread", path=str(path), error=str(exc))
            media, category_by_person = frozenset(), False
        yield
        if media:
            self._record(path, media, category_by_person)

    def remove_former(self, folder: Path, journal: DestructionPort) -> list[Path]:
        """Remove from a media folder what the application wrote there for another medium than the one it now is.

        Each removal is journaled first. A file whose content was never recorded, or was for this medium too, stays.

        Args:
            folder: The media folder, its new sheet written.
            journal: The destructive journal.

        Returns:
            The files removed.

        Raises:
            OSError: The folder cannot be listed, a file or the record cannot be read, a file cannot be removed, or the
                journal does not answer.
        """
        now = media_named_by(folder)
        if not now or self._app_db is None:
            return []
        from personalscraper.process._journal import journaled  # noqa: PLC0415 — process imports the scraper

        removed: list[Path] = []
        for path in _files_of(folder):
            media = self._written_for(path)
            if not media or media & now:
                continue
            detail = _REMOVAL_DETAIL.format(", ".join(sorted(media)), ", ".join(sorted(now)))
            journaled(journal, op=OP_DELETE, path=path, actor="scrape", detail=detail, act=path.unlink)
            log.info("written_files.former_removed", path=str(path), written_for=sorted(media), now=sorted(now))
            removed.append(path)
        return removed

    def wrote(self, path: Path) -> bool:
        """Whether a file is the application's own: its exact content was recorded when the application wrote it.

        Args:
            path: The file.

        Returns:
            ``False`` for a file a person put there or edited, whatever its name.

        Raises:
            OSError: The file or the record cannot be read: nothing is proven, and the file is not to be removed.
        """
        return may_be_ours(path) and bool(self._written_for(path))

    def found_category(self, sheet: Path) -> bool:
        """Whether a sheet's category is one the application found, which a new scrape may find otherwise.

        Args:
            sheet: The sheet.

        Returns:
            ``False`` for a sheet a person wrote or edited, and for one written since with the category they chose.

        Raises:
            OSError: The sheet or the record cannot be read: nothing is proven.
        """
        media, category_by_person = self._recorded(sheet)
        return bool(media) and not category_by_person

    def chosen_by_person(self, sheet: Path) -> bool:
        """Whether a person chose the category a sheet holds, and it has not been written since.

        Args:
            sheet: The sheet.

        Returns:
            Whether they did.

        Raises:
            OSError: The sheet or the record cannot be read.
        """
        return self._recorded(sheet)[1]

    def remove_own(self, path: Path, journal: DestructionPort, *, actor: str, detail: str) -> bool:
        """Remove a file that no longer serves, only when it is the application's own, journaled first.

        Args:
            path: The file.
            journal: The destructive journal.
            actor: The step removing it, for the journal.
            detail: Why it no longer serves, for the journal.

        Returns:
            Whether it was removed; ``False`` when nothing records it as the application's: it stays.

        Raises:
            OSError: The file or the record cannot be read, the journal does not answer, or the removal failed.
        """
        if not self.wrote(path):
            log.info("written_files.not_ours_kept", path=str(path), reason=detail)
            return False
        from personalscraper.process._journal import journaled  # noqa: PLC0415 — process imports the scraper

        journaled(journal, op=OP_DELETE, path=path, actor=actor, detail=detail, act=path.unlink)
        log.info("written_files.own_removed", path=str(path), reason=detail)
        return True

    def remover(self, journal: DestructionPort, *, actor: str, detail: str) -> Callable[[Path], bool]:
        """Bind :meth:`remove_own` to its journal and its words, for a step that is handed the removal.

        Args:
            journal: The destructive journal.
            actor: The step removing, for the journal.
            detail: Why the files no longer serve, for the journal.

        Returns:
            The removal of one file.
        """
        return lambda path: self.remove_own(path, journal, actor=actor, detail=detail)

    def _written_for(self, path: Path) -> frozenset[str]:
        """The media a file's content was written for.

        Args:
            path: The file.

        Returns:
            Their keys; empty for a content never written.

        Raises:
            OSError: The file is there and cannot be read, or the record cannot.
        """
        return self._recorded(path)[0]

    def _recorded(self, path: Path) -> tuple[frozenset[str], bool]:
        """What the record holds of a file's content.

        Args:
            path: The file.

        Returns:
            The media it was written for, none for a content never written, and whether a person chose its category.

        Raises:
            OSError: The file is there and cannot be read, or the record cannot: that is not « never written ».
        """
        if self._app_db is None or not self._app_db.exists() or not path.is_file():
            return frozenset(), False
        digest = _sha256(path)
        try:
            with closing(connect_for_write(self._app_db)) as conn:
                rows = conn.execute(
                    "SELECT medium, category_by_person FROM written_file WHERE sha256 = ?", (digest,)
                ).fetchall()
        except sqlite3.Error as exc:
            raise OSError(f"the record of the files written cannot be read: {exc}") from exc
        return frozenset(row[0] for row in rows), any(row[1] for row in rows)

    def _record(self, path: Path, media: frozenset[str], category_by_person: bool) -> None:
        """Remember a file's content for some media.

        Args:
            path: The file.
            media: Their keys.
            category_by_person: It is a sheet whose category a person chose.
        """
        if self._app_db is None or not media or not self._app_db.exists() or not path.is_file():
            return
        try:
            digest, now = _sha256(path), time.time()
            with closing(connect_for_write(self._app_db)) as conn:
                conn.executemany(
                    "INSERT INTO written_file (sha256, medium, written_at, category_by_person) VALUES (?, ?, ?, ?) "
                    "ON CONFLICT (sha256, medium) DO UPDATE SET written_at = excluded.written_at, "
                    "category_by_person = excluded.category_by_person",
                    [(digest, medium, now, category_by_person) for medium in sorted(media)],
                )
        except (OSError, sqlite3.Error) as exc:
            log.warning("written_files.not_recorded", path=str(path), error=str(exc))


def _files_of(folder: Path) -> list[Path]:
    """The files of a media folder the application may have written.

    Args:
        folder: The folder.

    Returns:
        Those at its root and in its season and trailer folders; an extras folder a person made is not entered.
    """
    found = []
    for path in sorted(folder.iterdir()):
        own_folder = SEASON_DIR_RE.match(path.name) or path.name.casefold() == TV_TRAILER_SUBFOLDER.casefold()
        if path.is_dir() and not path.is_symlink() and own_folder:
            found += _files_of(path)
        elif may_be_ours(path):
            found.append(path)
    return found
