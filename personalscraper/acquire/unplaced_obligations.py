"""Which library folder may hold the files of a torrent whose filing is not known.

A seeding obligation is found by the folder it names, or by the filing its torrent's provenance records. One whose
torrent left the staging with neither (a rename no record followed, a write that failed) names no folder at all: the
deletion permit would find nothing owed under the folder that holds its files, and let it go. What is still known of
the torrent — its medium's provider ids, its release's name, the names its staged folder bore — tells which folder it
may concern, and the permit refuses that one alone.

A torrent known to be elsewhere concerns no library folder: one never ingested, one whose staged folder is still on
the disk, or one whose staged folder a person removed. One nothing identifies (no provenance, no acquisition) cannot
be tied to a medium: it holds the folders filed since with no torrent known (``loose_filing``), and no other.

An unreadable sheet is no sheet without ids: what its folder is cannot be told, and it may be the torrent's.
"""

from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path, PurePath
from typing import Any, Final

from personalscraper.core.identity import MediaRef
from personalscraper.core.letters import without_accents
from personalscraper.core.media_types import VIDEO_EXTENSIONS
from personalscraper.core.path_forms import exists_in_any_form
from personalscraper.naming_patterns import release_key
from personalscraper.nfo_utils import (
    glob_nfo_candidates,
    nfo_metadata_from_root,
    parse_title_year,
    read_nfo_roots,
    sheets_read_once,
)

__all__ = ["FolderReadings", "TorrentTraces", "may_be_filed_in"]

#: The provenance's status of a torrent no step of the staging has touched yet.
_GRABBED: Final = "grabbed"

#: What follows the title in a release's name: nothing before it is part of the title.
_AFTER_TITLE = re.compile(
    r"(19|20)\d{2}|s\d{1,4}(e\d+)*|saison|season|integrale|complete|\d{3,4}[pi]|4k|uhd|multi|french|truefrench"
    r"|vostfr|vff|vfq|vfi|vof|vf2|vo|web|webrip|bluray|bdrip|hdtv|dvdrip|repack|proper"
)

#: How far above a file or a season its medium's folder is.
_LEVELS: Final = 3


@dataclass(frozen=True)
class TorrentTraces:
    """What is recorded of a torrent that no library folder is known to hold.

    Attributes:
        info_hash: The torrent.
        refs: Its medium's provider ids: what it was grabbed for, and what a person said its folder holds. Its files
            may lie under either; none when nothing says them.
        kind: What it was grabbed as, ``movie``, ``season`` or ``episode``; ``None`` when unknown.
        corrected: Whether a person said what its folder holds: the kind it was grabbed as proves nothing then.
        names: The names its release, its follow and its staged folder bore.
        status: Its provenance's status; ``None`` without a provenance.
        recorded: Whether it has a provenance.
        staged_at: Where the provenance last knew its files in the staging, if anywhere.
    """

    info_hash: str
    refs: tuple[MediaRef, ...]
    kind: str | None
    names: tuple[str, ...]
    status: str | None
    recorded: bool
    staged_at: str | None
    corrected: bool = False

    @property
    def elsewhere(self) -> bool:
        """Whether its files are known not to be in the library.

        Returns:
            Whether it was never ingested, still stands in the staging, or was removed from it by hand.
        """
        if not self.recorded:
            return False
        if self.staged_at is not None:
            return exists_in_any_form(self.staged_at)
        return self.status != "dispatched"

    @property
    def identified(self) -> bool:
        """Whether anything ties it to a medium.

        Returns:
            Whether its ids or a name are known.
        """
        return bool(self.refs) or bool(self.names)


class FolderReadings:
    """What library folders say of themselves, read from the disks once each.

    One pass that asks many torrents about every folder keeps one of these: each would otherwise cost a reading of
    the whole library. A pass and no longer: the disks change.
    """

    def __init__(self) -> None:
        """Start with nothing read."""
        self._identities: dict[Path, tuple[str | None, dict[str, str] | None]] = {}
        self._names: dict[Path, tuple[str, ...]] = {}

    def identity(self, path: Path) -> tuple[str | None, dict[str, str] | None]:
        """Say what the sheet at or above a path says it is.

        Args:
            path: A medium's folder, or a season or a file below it.

        Returns:
            As :func:`_identity`.
        """
        if path not in self._identities:
            with sheets_read_once():  # its kind, then its ids: one sheet
                self._identities[path] = _identity((path, *path.parents)[:_LEVELS])
        return self._identities[path]

    def names(self, path: Path) -> tuple[str, ...]:
        """Name the videos at or under a path, and the folders that hold them.

        Args:
            path: The path.

        Returns:
            Their names.

        Raises:
            OSError: A folder cannot be listed; nothing is then kept of it.
        """
        if path not in self._names:
            self._names[path] = tuple(_names_below(path))
        return self._names[path]


def may_be_filed_in(path: Path, traces: TorrentTraces, readings: FolderReadings | None = None) -> bool:
    """Say whether a library path may hold a torrent's files, from what is known of both.

    The provider ids rule when both sides name one of the same provider: a folder that is none of the media the torrent
    is known by does not hold it. Else the title of the folder must open one of
    the torrent's names, or a file under the path must still bear its release's name.

    Args:
        path: A medium's folder, or a season or a file below it.
        traces: The torrent.
        readings: What the pass has read of the folders already; ``None`` reads them now.

    Returns:
        Whether it may.
    """
    above = (path, *path.parents)[:_LEVELS]
    readings = readings or FolderReadings()
    folder_kind, ids = readings.identity(path)
    kind = None if traces.corrected else traces.kind
    if folder_kind is not None and kind is not None and (kind == "movie") != (folder_kind == "movie"):
        return False
    if ids is None:
        return True  # what the folder is cannot be read: unknown is never free
    same = [_same_ids(ids, ref) for ref in traces.refs]
    if True in same:
        return True
    if same and None not in same:
        return False
    if any(_names_title(name, one.name, film=traces.kind == "movie") for one in above for name in traces.names):
        return True
    releases = {release_key(name) for name in traces.names}
    return any(release_key(name) in releases for name in readings.names(path))


def _identity(above: tuple[Path, ...]) -> tuple[str | None, dict[str, str] | None]:
    """Read what a library folder's own sheet says it is.

    Args:
        above: The path, and the folders above it, the nearest first.

    Returns:
        ``movie`` or ``show`` with its provider ids; no kind and no id without a sheet. The ids are ``None`` when
        a sheet is there and cannot be read: they are not known, which is not having none.
    """
    show = next((sheet for folder in above if (sheet := folder / "tvshow.nfo").is_file()), None)
    if show is not None:
        return "show", _ids_of(show)
    unread = False
    for folder in above[:2]:  # the folder itself, or the one a file is in: further up is the category
        for sheet in glob_nfo_candidates(folder):
            roots = _roots(sheet)
            if any(root.tag == "movie" for root in roots):
                return "movie", _ids_of(sheet)
            unread = unread or not roots
    return None, None if unread else {}


def _roots(sheet: Path) -> list[ET.Element]:
    """Read a sheet.

    Args:
        sheet: The ``.nfo``.

    Returns:
        Its elements; none when it cannot be read.
    """
    try:
        return read_nfo_roots(sheet)
    except (ET.ParseError, OSError):
        return []


def _ids_of(sheet: Path) -> dict[str, str] | None:
    """Read the provider ids of a sheet.

    Args:
        sheet: The ``.nfo``.

    Returns:
        Its ids, by provider; ``None`` when it cannot be read.
    """
    roots = _roots(sheet)
    if not roots:
        return None
    read: dict[str, Any] = nfo_metadata_from_root(roots[0])
    return {key: str(read[f"{key}_id"]) for key in ("tvdb", "tmdb", "imdb") if read[f"{key}_id"]}


def _same_ids(ids: dict[str, str], ref: MediaRef) -> bool | None:
    """Compare a folder's provider ids with a torrent's.

    Args:
        ids: The folder's, by provider.
        ref: The torrent's.

    Returns:
        Whether one they share is equal; ``None`` when no provider names both.
    """
    known = {"tvdb": ref.tvdb_id, "tmdb": ref.tmdb_id, "imdb": ref.imdb_id}
    shared = [ids[key] == str(value) for key, value in known.items() if value is not None and key in ids]
    return any(shared) if shared else None


def _words(name: str) -> list[str]:
    """Split a name into its words, without accents nor case.

    Args:
        name: The name.

    Returns:
        Its letters and digits, word by word; an apostrophe separates, as a release's dots do.
    """
    return re.findall(r"[^\W_]+", without_accents(name).casefold())


def _names_title(name: str, folder: str, *, film: bool) -> bool:
    """Say whether a torrent's name opens with the title a folder is named by.

    Args:
        name: The torrent's name, a release's or a folder's.
        folder: The folder's name, « Title (Year) ».
        film: Whether the torrent is a film's: another year is then another film.

    Returns:
        Whether it does, nothing of a longer title following.
    """
    title, year = parse_title_year(folder)
    wanted, words = _words(title), _words(name)
    if not wanted or words[: len(wanted)] != wanted:
        return False
    after = words[len(wanted) :]
    if after and _AFTER_TITLE.fullmatch(after[0]) is None:
        return False
    dated = int(after[0]) if after and re.fullmatch(r"(19|20)\d{2}", after[0]) else None
    return not (film and year is not None and dated is not None and dated != year)


def _names_below(path: Path) -> Iterator[str]:
    """Name the videos at or under a path, and the folders that hold them.

    Args:
        path: The path.

    Yields:
        Their names.

    Raises:
        OSError: A folder cannot be listed: what it holds is unknown.
    """
    if not path.is_dir():
        yield path.name
        return

    def unread(error: OSError) -> None:
        """Refuse a folder that cannot be listed.

        Args:
            error: Why.

        Raises:
            OSError: Always.
        """
        raise error

    for folder, _below, files in os.walk(path, onerror=unread):
        for name in files:
            if PurePath(name).suffix.lstrip(".").lower() in VIDEO_EXTENSIONS:
                yield name
                yield PurePath(folder).name
