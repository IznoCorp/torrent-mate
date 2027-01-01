"""The files a corrected folder holds of the medium it was first taken for, which nothing proves the application wrote.

A folder corrected into another medium must lose the former one's sheet, images and trailer: they would name it, and
the provider's own would not take their place. What the application wrote is recorded, and removed
(:mod:`personalscraper.written_files`). Every other one, a person's or an earlier version's, bears the same names and
cannot be told apart: it is neither removed nor left. It is MOVED OUT of the folder, to a place of the same disk where
it is kept until a person gives it back or deletes it.

* :func:`unproven_files` lists them, for the screen that shows them before a choice is made: only names the
  application itself gives, or that Plex reads as the medium's own (its other images, its theme tune), and every
  trailer whatever its name; never the film, an episode, a subtitle or another file.
* :class:`FormerAside` carries them out, during the scrape that writes the new medium: a rename each, journaled, never
  a copy. A failure puts them back; a process killed on the way leaves a record its next pass goes on from.
* :class:`KeptAside` reads one kept place, and gives its files back.

THE PLACE IS ON THE LIBRARY'S OWN DISK, not in the staging's quarantine: that one is on another disk, where a file
would only be reached by a copy followed by a deletion.

ONE ACT AT A TIME ON A PLACE, AND ONE ORDER OF LOCKS. Four acts reach it: a correction, the pass that goes on from one
cut short, the return of its files, and their deletion. Each holds :func:`place_held` from before it reads the place
until it has done with it, taken last, after those of the media folder when the act touches that too:
``tunnel lock of the folder > library folder lock of the folder > lock of the place``. What was read of the folder or
of the place before its lock is read again under it.

* The correction and its next pass: all three (:mod:`personalscraper.app.tunnels.kernels`), until the scrape ends.
  Giving a folder its former name back, once the correction broke off or at its next pass: the first two, the
  library's by both the names it may have. It reaches no place.
* The return: all three (:meth:`~personalscraper.app.tunnels.quarantine.Quarantine.give_back`).
* The deletion: the item lock of the place, then the place's own; it touches no media folder. An exchange a return left
  half made is ended first, under the return's locks.
"""

from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import time
import uuid
from collections.abc import Callable, Collection, Iterable, Iterator, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from enum import StrEnum
from functools import partial
from itertools import count
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Final

from personalscraper.core.artwork_naming import BACKGROUND_KINDS, SEASON_ARTWORK_RE, own_artwork_kind, season_of_poster
from personalscraper.core.clips import read_videos
from personalscraper.core.dispatch_marks import KEPT_DIR
from personalscraper.core.image_file import ImageState, image_state
from personalscraper.core.media_types import (
    TV_TRAILER_SUBFOLDER,
    VIDEO_EXTENSIONS,
    film_trailers,
    is_trailer_filename,
    trailers_in_folder,
)
from personalscraper.core.path_forms import fold_text
from personalscraper.episode_names import covered_episodes
from personalscraper.indexer.destructive_journal import (
    EXCHANGED_DELETED_DETAIL,
    EXCHANGED_DETAIL,
    GIVEN_BACK_DETAIL,
    KEPT_DETAIL,
    OP_DELETE,
    OP_MOVE,
    PUT_BACK_DETAIL,
    VERTICAL_DETAIL,
)
from personalscraper.io_utils import atomic_write_text
from personalscraper.lock import library_folder_lock
from personalscraper.logger import get_logger
from personalscraper.naming_patterns import PATTERNS, SEASON_DIR_RE, NamingPatterns
from personalscraper.nfo_utils import glob_nfo_candidates, is_own_sheet, parse_title_year
from personalscraper.text_utils import sanitize_filename
from personalscraper.written_files import THEME, WrittenFiles, is_sheet_aside, may_be_ours, media_named_by

if TYPE_CHECKING:
    from personalscraper.core.destruction_port import DestructionPort

__all__ = [
    "KEPT_DIR",
    "RECORD",
    "FormerAside",
    "FormerFile",
    "FormerListing",
    "FormerOrder",
    "FormerPart",
    "GivenBack",
    "KeptAside",
    "LeftKept",
    "clear_place",
    "is_record",
    "kept_places",
    "lock_of",
    "may_be_kept",
    "place_held",
    "read_former",
    "unproven_files",
]

log = get_logger("former_files")

#: What a kept place says of itself: the folder it is of, and what that folder was.
RECORD: Final = ".kept.json"
#: Where the file a returned one takes the place of waits, for the time of the exchange.
_REPLACED: Final = ".replaced"
#: The episode a file's name begins with.
_EPISODE: Final = re.compile(r"^(S\d{2,}E\d{2,}(?:-?E\d{2,})*)(?!\d)", re.IGNORECASE)
_PLEX_HINT: Final = ".plexmatch"
#: What a kept place's name begins with: its order's key.
_KEPT_NAME: Final = re.compile(r"^[0-9a-f]{12}-")
#: What the record of a place says once every file is in it: the next pass moves no more of what was confirmed.
_DONE: Final = "done"
#: What the record of a place says when ``trailers remove-vertical`` made it, under ``why``: no correction did.
_WHY_VERTICAL: Final = "vertical_trailer"
#: The longest name a kept place takes of its folder: a disk refuses a name of more than 255 bytes.
_NAMED_BYTES: Final = 120


class FormerPart(StrEnum):
    """What one of these files is, for the words the interface says it in."""

    SHEET = "sheet"
    POSTER = "poster"
    LANDSCAPE = "landscape"
    SEASON_POSTER = "season_poster"
    EPISODE_SHEET = "episode_sheet"
    EPISODE_IMAGE = "episode_image"
    TRAILER = "trailer"
    PLEX_HINT = "plex_hint"
    THEME = "theme"
    OTHER_IMAGE = "other_image"


#: The parts that say which medium, or which episode, a folder holds.
_NAMING: Final = frozenset({FormerPart.SHEET, FormerPart.EPISODE_SHEET, FormerPart.PLEX_HINT})


class LeftKept(StrEnum):
    """Why a kept file is not given back."""

    #: It names a medium the folder is not, or none: back in the folder, it would undo the correction.
    NAMES_ANOTHER = "names_another"
    #: It is an episode's, and the folder holds no video of that episode any more: beside none, nothing would read it.
    EPISODE_GONE = "episode_gone"
    #: It is an episode's of which the folder holds several videos, or a special whose words are not its own: nothing
    #: says which one it goes beside, and the wrong one's own file would give way to it.
    EPISODE_UNSURE = "episode_unsure"
    #: The disk refused its move, or the journal its line: it is where it was.
    NOT_MOVED = "not_moved"


@dataclass(frozen=True, slots=True)
class FormerFile:
    """One file.

    Attributes:
        path: Where it is in the media folder, ``/`` between its parts, as the disk spells it.
        part: What it is.
    """

    path: str
    part: FormerPart


@dataclass(frozen=True, slots=True)
class FormerListing:
    """What a folder holds that a correction would move out.

    Attributes:
        files: The files.
        named: The medium the folder's sheet names (:func:`~personalscraper.written_files.media_named_by`).
        state: What a choice is judged against: the files, their sizes and their dates.
    """

    files: tuple[FormerFile, ...]
    named: frozenset[str]
    state: str


@dataclass(frozen=True, slots=True)
class FormerOrder:
    """What a person confirmed is moved out of a folder, kept with the choice that corrects it.

    Attributes:
        key: Names the kept place: the pass that follows one cut short finds what it moved.
        files: The files, as :attr:`FormerFile.path` names them.
        named: The medium the folder was.
    """

    key: str
    files: tuple[str, ...]
    named: frozenset[str]

    @classmethod
    def of(cls, listing: FormerListing) -> FormerOrder:
        """Order what a listing shows.

        Args:
            listing: The listing confirmed.

        Returns:
            The order, under a key of its own.
        """
        return cls(uuid.uuid4().hex[:12], tuple(one.path for one in listing.files), listing.named)

    @classmethod
    def unasked(cls, decision: int, named: frozenset[str]) -> FormerOrder:
        """Order nothing, for a choice made on a folder that held no such file: only a sheet put since is kept apart.

        Args:
            decision: The decision that holds the choice, which names the kept place.
            named: The medium the folder is now.

        Returns:
            The order; the same key at every pass.
        """
        key = hashlib.sha256(f"decision:{decision}".encode()).hexdigest()[:12]
        return cls(key, (), named)

    def told(self) -> dict[str, object]:
        """Say it in JSON.

        Returns:
            What :meth:`read` reads.
        """
        return {"key": self.key, "files": list(self.files), "named": sorted(self.named)}

    @classmethod
    def read(cls, told: object) -> FormerOrder | None:
        """Read an order kept.

        Args:
            told: What :meth:`told` said.

        Returns:
            It; ``None`` when there is none, or when it names a place outside its folder.
        """
        if not isinstance(told, dict):
            return None
        key, files, named = told.get("key"), told.get("files"), told.get("named")
        if not isinstance(key, str) or not key.isalnum() or not isinstance(files, list) or not isinstance(named, list):
            return None
        if any(not isinstance(one, str) or not _inside(one) for one in files):
            log.error("former_files.order_refused", key=key)
            return None
        return cls(key, tuple(files), frozenset(str(one) for one in named))


def _inside(path: str) -> bool:
    """Whether a path names a file below its folder.

    Args:
        path: The path.

    Returns:
        ``False`` for an absolute one, an empty one, or one that climbs.
    """
    parts = PurePosixPath(path).parts
    return bool(parts) and not PurePosixPath(path).is_absolute() and ".." not in parts


def _film_part(name: str, stems: frozenset[str], patterns: NamingPatterns) -> FormerPart | None:
    """What a file at a film folder's root is, its trailers left out.

    Args:
        name: Its name.
        stems: The names the film's files may begin with, folded.
        patterns: The naming patterns.

    Returns:
        Its part; ``None`` for a name the application does not give.
    """
    if name == _PLEX_HINT:
        return FormerPart.PLEX_HINT
    folded = fold_text(name)
    if folded == fold_text(patterns.accented_movie_poster):
        # Whatever the title is now: it may have had an accent when the poster was written, and Plex reads that name.
        return FormerPart.POSTER
    for pattern, part in (
        (patterns.movie_nfo, FormerPart.SHEET),
        (patterns.movie_poster, FormerPart.POSTER),
        (patterns.movie_landscape, FormerPart.LANDSCAPE),
    ):
        ending = fold_text(pattern.removeprefix("{Title}"))
        if folded.endswith(ending) and folded[: -len(ending)] in stems:
            return part
    return _read_by_plex(name, stems)


def _read_by_plex(name: str, stems: frozenset[str]) -> FormerPart | None:
    """What a file at a medium's root is, under a name an older tool gave and Plex reads as the medium's own.

    Args:
        name: Its name.
        stems: The names the medium's files may begin with, folded.

    Returns:
        Its part, or ``None``.
    """
    if name.casefold() == THEME:
        return FormerPart.THEME
    kind = own_artwork_kind(name, stems)
    if kind is None:
        return None
    if kind in BACKGROUND_KINDS:
        return FormerPart.LANDSCAPE
    return FormerPart.POSTER if kind == "poster" else FormerPart.OTHER_IMAGE


def _show_part(name: str, stems: frozenset[str], patterns: NamingPatterns) -> FormerPart | None:
    """What a file at a show folder's root is.

    Args:
        name: Its name.
        stems: The names the show's files may begin with, folded.
        patterns: The naming patterns.

    Returns:
        Its part; ``None`` for a name the application does not give.
    """
    folded = fold_text(name)
    if name == _PLEX_HINT:
        return FormerPart.PLEX_HINT
    if folded == fold_text(patterns.tvshow_nfo) or is_sheet_aside(name):
        return FormerPart.SHEET
    if folded == fold_text(patterns.tvshow_poster):
        return FormerPart.POSTER
    if folded == fold_text(patterns.tvshow_landscape):
        return FormerPart.LANDSCAPE
    if season_of_poster(name) is not None:
        return FormerPart.SEASON_POSTER
    return FormerPart.OTHER_IMAGE if SEASON_ARTWORK_RE.match(name) else _read_by_plex(name, stems)


def _episode_part(name: str, stems: frozenset[str]) -> FormerPart | None:
    """What a file of a season folder is.

    Args:
        name: Its name.
        stems: The names of the folder's videos, without their extension, folded.

    Returns:
        Its part; ``None`` for a name the application does not give an episode's sheet or thumbnail.
    """
    folded = fold_text(name)
    for ending, part in ((".nfo", FormerPart.EPISODE_SHEET), ("-thumb.jpg", FormerPart.EPISODE_IMAGE)):
        stem = folded.removesuffix(ending)
        if stem != folded and (stem in stems or _EPISODE.match(stem) is not None):
            return part
    return None if season_of_poster(name) is None else FormerPart.SEASON_POSTER


def _stems_of(folder: Path) -> frozenset[str]:
    """The names of a folder's videos, trailers left out, without their extension.

    Args:
        folder: The folder.

    Returns:
        Them, folded.
    """
    return frozenset(
        fold_text(one.stem)
        for one in folder.iterdir()
        if one.suffix.lstrip(".").lower() in VIDEO_EXTENSIONS and not is_trailer_filename(one.name)
    )


def _is_trailers(name: str) -> bool:
    """Whether a folder is the one a show's trailers are in.

    Args:
        name: Its name.

    Returns:
        Whether it is.
    """
    return name.casefold() == TV_TRAILER_SUBFOLDER.casefold()


def _trailers_of(folder: Path) -> list[Path]:
    """Every trailer of a show's or a season's trailer folder, whatever its name.

    One left behind would be read as the new medium's (:func:`~personalscraper.core.media_types.find_trailer`).

    Args:
        folder: The show's folder, or a season's.

    Returns:
        Them.
    """
    return [
        one
        for trailers in sorted(folder.iterdir())
        if _is_trailers(trailers.name) and trailers.is_dir() and not trailers.is_symlink()
        for one in trailers_in_folder(trailers)
    ]


def _named_by_the_application(folder: Path, kind: str, patterns: NamingPatterns) -> list[tuple[Path, FormerPart]]:
    """Every file of a media folder under a name the application gives a sheet or an image, and every trailer.

    A TRAILER GOES WHATEVER ITS NAME: an earlier version wrote several to a film, under names of its own, and one
    left behind would be taken for the new medium's, whose own would then never come.

    Args:
        folder: The media folder.
        kind: ``movie`` or ``tvshow``.
        patterns: The naming patterns.

    Returns:
        Them, with what each is.

    Raises:
        OSError: The folder cannot be read whole.
    """
    found: list[tuple[Path, FormerPart]] = []
    root = sorted(folder.iterdir())
    if kind == "movie":
        titles = {parse_title_year(folder.name)[0], folder.name}
        own = {one.stem for one in glob_nfo_candidates(folder) if is_own_sheet(folder, one.name)}
        stems = _stems_of(folder) | {
            fold_text(one) for title in titles | own for one in (title, sanitize_filename(title))
        }
        # A video named « …-trailer » may be the film itself, which never moves: its folder says it.
        clips = read_videos(folder, names=stems).clips
        trailers = [one for one in film_trailers(folder) if one in clips]
        return [(one, FormerPart.TRAILER) for one in trailers] + [
            (one, part) for one in root if (part := _film_part(one.name, stems, patterns)) is not None
        ]
    named = frozenset(fold_text(one) for one in (folder.name, parse_title_year(folder.name)[0]))
    found += [(one, part) for one in root if (part := _show_part(one.name, named, patterns)) is not None]
    found += [(one, FormerPart.TRAILER) for one in _trailers_of(folder)]
    for season in root:
        if SEASON_DIR_RE.match(season.name) and season.is_dir() and not season.is_symlink():
            stems = _stems_of(season)
            found += [
                (one, part) for one in sorted(season.iterdir()) if (part := _episode_part(one.name, stems)) is not None
            ]
            found += [(one, FormerPart.TRAILER) for one in _trailers_of(season)]
    return found


def unproven_files(
    folder: Path, kind: str, written: WrittenFiles, patterns: NamingPatterns = PATTERNS
) -> tuple[FormerFile, ...]:
    """The files of a folder that a correction would move out: named by the application, not proven its own.

    One proven its own is not among them: the correction removes it, or rewrites it.

    Args:
        folder: The media folder.
        kind: ``movie`` or ``tvshow``.
        written: The record of what the application wrote.
        patterns: The naming patterns.

    Returns:
        Them, by path.

    Raises:
        OSError: The folder, a file or the record cannot be read: what would move is not known.
    """
    return tuple(
        sorted(
            (
                FormerFile(path.relative_to(folder).as_posix(), part)
                for path, part in _named_by_the_application(folder, kind, patterns)
                if may_be_ours(path) and not written.wrote(path)
            ),
            key=lambda one: one.path,
        )
    )


def read_former(folder: Path, kind: str, written: WrittenFiles) -> FormerListing:
    """Read what a folder holds that a correction would move out, for the screen that shows it.

    Args:
        folder: The media folder.
        kind: ``movie`` or ``tvshow``.
        written: The record of what the application wrote.

    Returns:
        The listing.

    Raises:
        OSError: It cannot be read whole.
    """
    files = unproven_files(folder, kind, written)
    state = hashlib.sha256()
    for one in files:
        facts = (folder / one.path).lstat()
        state.update(f"{one.path}\0{facts.st_size}\0{facts.st_mtime_ns}\n".encode("utf-8", "surrogateescape"))
    return FormerListing(files, media_named_by(folder), state.hexdigest()[:32])


def _short(name: str) -> str:
    """Cut a folder's name to what a kept place's own may hold of it.

    Args:
        name: The folder's name.

    Returns:
        Its beginning.
    """
    return name.encode()[:_NAMED_BYTES].decode(errors="ignore").rstrip(" .")


def _remove_empty(folder: Path, top: Path) -> None:
    """Remove a folder left empty, and those above it, *top* included.

    ``rmdir`` alone: a folder that holds anything stays.

    Args:
        folder: The deepest one.
        top: The last one that may go.
    """
    while folder == top or folder.is_relative_to(top):
        try:
            folder.rmdir()
        except OSError:
            return
        folder = folder.parent


def _move(source: Path, target: Path) -> None:
    """Rename a file on its own disk, over nothing.

    The caller holds the folder's lock: nothing else of the application takes the name meanwhile.

    Args:
        source: The file.
        target: Its new place.

    Raises:
        OSError: The name is taken, or the disk refuses: the file is where it was.
    """
    if os.path.lexists(target):
        raise FileExistsError(errno.EEXIST, "a file bears that name", str(target))
    target.parent.mkdir(parents=True, exist_ok=True)
    os.rename(source, target)


class FormerAside:
    """Moves what a person confirmed out of a folder, for the time of the scrape that corrects it.

    WHAT WAS CONFIRMED MOVES ONCE: a pass that finds the kept place whole moves no more of it, since a file that bears
    such a name by then is the new medium's, or a person's. A SHEET IS THE EXCEPTION: the new one is written under its
    name. One that came since, which nobody was shown, is kept apart too, never written over.
    """

    def __init__(
        self,
        order: FormerOrder,
        *,
        title: str,
        disk: Path,
        kind: str,
        written: WrittenFiles,
        journal: DestructionPort,
        decision: int,
        vertical_trailer: bool = False,
    ) -> None:
        """Bind it to its order and to the disk.

        Args:
            order: What was confirmed.
            title: The folder's name before the correction renames it.
            disk: The library disk's root.
            kind: ``movie`` or ``tvshow``.
            written: The record of what the application wrote.
            journal: The destructive journal.
            decision: The decision that holds the choice, which goes on naming the folder whatever it is called after.
            vertical_trailer: A vertical trailer taken out by hand, no correction: what was ordered moves and nothing
                else, since no new sheet is written, and the journal and the record say so.
        """
        self._vertical = vertical_trailer
        self._order = order
        self._title = title
        self._disk = disk
        self._kind = kind
        self._written = written
        self._journal = journal
        self._decision = decision
        self._moved: list[tuple[Path, Path]] = []
        self._place: Path | None = None
        # What the record says now, when this pass said the place whole: taken back before a file returns.
        self._whole: dict[str, object] | None = None

    @property
    def _actor(self) -> str:
        """Who the journal's lines name: the scrape that corrects, or the command run by hand."""
        return "cli" if self._vertical else "scrape"

    @property
    def place(self) -> Path:
        """The kept place, made or not: what :func:`place_held` holds.

        Returns:
            Its path.
        """
        return self._disk / KEPT_DIR / f"{self._order.key}-{_short(self._title)}"

    def carry_out(self, folder: Path) -> None:
        """Move the files out, all of them or none.

        Args:
            folder: The media folder, under the name it has now, held with the place.

        Raises:
            OSError: One could not move or be read, or the journal does not answer: those that had are back.
        """
        place = self.place_made()
        record = _read_record(place)
        whole = record is not None and bool(record.get(_DONE))
        since = self._sheets_since(folder, () if whole else self._order.files) if not self._vertical else []
        if not since and (whole or not self._order.files):
            log.info("former_files.nothing_to_keep_aside", place=str(place), whole=whole)
            return
        self._place = place
        told: dict[str, object] = record or {
            "folder": str(folder),
            "title": self._title,
            "decision": self._decision,
            "named": sorted(self._order.named),
            "at": time.time(),
            **({"why": _WHY_VERTICAL} if self._vertical else {}),
        }
        try:
            if record is None:
                # THE RECORD FIRST: a process killed between two moves leaves a place that says whose files it holds.
                atomic_write_text(place / RECORD, json.dumps(told, ensure_ascii=False))
            if not whole:
                self._found_moved(folder, place)
            for name in (*(() if whole else self._order.files), *since):
                if may_be_ours(folder / name):  # else moved by an earlier pass, or gone since it was shown
                    self._keep(folder / name, place / name)
            if not whole:
                # Before it is written: a write whose end is not known may have said it.
                self._whole = told
                atomic_write_text(place / RECORD, json.dumps({**told, _DONE: True}, ensure_ascii=False))
        except OSError:
            self.give_back()
            raise
        log.info("former_files.kept_aside", place=str(place), files=len(self._moved))

    def _sheets_since(self, folder: Path, ordered: tuple[str, ...]) -> list[str]:
        """The sheets in the folder that nobody confirmed and the new ones would be written over.

        Args:
            folder: The media folder.
            ordered: What moves already.

        Returns:
            Their paths below the folder.

        Raises:
            OSError: The folder, a file or the record cannot be read.
        """
        moving = {fold_text(one) for one in ordered}
        return [
            one.path
            for one in unproven_files(folder, self._kind, self._written)
            if one.part in _NAMING and fold_text(one.path) not in moving
        ]

    def _found_moved(self, folder: Path, place: Path) -> None:
        """Take over what an earlier pass, cut short, had moved: a failure of this one puts it back too.

        Args:
            folder: The media folder.
            place: The kept place.
        """
        self._moved.extend(
            (folder / name, place / name)
            for name in self._order.files
            if os.path.lexists(place / name) and not os.path.lexists(folder / name)
        )

    def _keep(self, source: Path, wanted: Path) -> None:
        """Move one file into the place, beside one that bears its name there already.

        Args:
            source: The file.
            wanted: Its path in the place.

        Raises:
            OSError: It could not move, or the journal does not answer: it is where it was.
        """
        from personalscraper.process._journal import journaled  # noqa: PLC0415 — process imports the scraper

        target = _free(wanted)
        journaled(
            self._journal,
            op=OP_MOVE,
            path=source,
            actor=self._actor,
            detail=f"{VERTICAL_DETAIL if self._vertical else KEPT_DETAIL}{target}",
            act=partial(_move, source, target),
        )
        self._moved.append((source, target))

    def give_back(self) -> None:
        """Put back what was moved: the new medium's sheet was not written, and the folder is what it was.

        THE PLACE IS FIRST SAID NOT WHOLE. Were it still said so when the return is cut short, the next pass would move
        nothing, and write the new sheets over the files that are back. A record that cannot say it puts nothing back:
        every file stays in the place, and the next pass goes on from there.

        One whose name was taken since stays in the kept place, where it is listed.
        """
        said = _read_record(self._place) if self._place is not None else None
        if self._whole is not None and self._place is not None and (said is None or said.get(_DONE)):
            try:
                atomic_write_text(self._place / RECORD, json.dumps(self._whole, ensure_ascii=False))
            except OSError as exc:
                log.error("former_files.left_aside", place=str(self._place), files=len(self._moved), error=str(exc))
                return
        self._whole = None
        for source, target in reversed(self._moved):
            try:
                _move(target, source)
            except OSError as exc:
                log.error("former_files.not_put_back", path=str(target), error=str(exc))
                continue
            self._journal.record(op=OP_MOVE, path=target, actor=self._actor, detail=f"{PUT_BACK_DETAIL}{source}")
        self._moved.clear()
        if self._place is not None:
            clear_place(self._place)

    def place_made(self) -> Path:
        """The kept place of the order: the one an earlier pass made, whatever the folder was called then.

        Returns:
            Its path, made or not.

        Raises:
            OSError: The disk's kept places are a link, or cannot be listed.
        """
        root = self._disk / KEPT_DIR
        if root.is_symlink():
            raise OSError(errno.ELOOP, "the kept place is a link", str(root))
        with suppress(FileNotFoundError):
            for one in root.iterdir():
                if one.name.startswith(f"{self._order.key}-"):
                    return one
        return self.place


def lock_of(place: Path) -> Path:
    """What the lock of a kept place is keyed by: its key alone, so that it is one whatever title it was named with.

    Args:
        place: The place, made or not.

    Returns:
        A path, which nothing bears.
    """
    return place.with_name(place.name[:12]) if may_be_kept(place.name) else place


@contextmanager
def place_held(place: Path, data_dir: Path, *, timeout: float) -> Iterator[None]:
    """Hold a kept place for one act (the order of the locks is the module's).

    Args:
        place: The place, made or not.
        data_dir: The pipeline data directory.
        timeout: Seconds to wait for the act that holds it; ``0`` waits for none.

    Yields:
        Nothing: the place is held.

    Raises:
        SqliteLockError: Another act still holds it.
        OSError: The lock cannot be opened.
    """
    with library_folder_lock(lock_of(place), data_dir, timeout=timeout):
        yield


def is_record(file: Path, place: Path) -> bool:
    """Whether a file is what a kept place says of itself, or one cut short while it was written.

    Args:
        file: The file.
        place: The place.

    Returns:
        Whether it is: at the place's root only, any other is a person's.
    """
    return file.parent == place and file.name.startswith(RECORD)


def _read_record(place: Path) -> dict[str, object] | None:
    """Read what a kept place says of itself.

    Args:
        place: The place.

    Returns:
        Its record; ``None`` when it has none that can be read.
    """
    try:
        told = json.loads((place / RECORD).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return told if isinstance(told, dict) else None


def _files_in(place: Path) -> list[Path]:
    """The files a kept place holds, its record and an exchange under way left out.

    Args:
        place: The place.

    Returns:
        Them, by path.

    Raises:
        OSError: It cannot be read whole.
    """

    def refuse(error: OSError) -> None:
        """Stop at a folder that cannot be listed."""
        raise error

    found = [Path(at) / name for at, _, names in os.walk(place, onerror=refuse) for name in names]
    return sorted(one for one in found if not is_record(one, place) and one.relative_to(place).parts[0] != _REPLACED)


def clear_place(place: Path) -> None:
    """Remove a kept place that holds nothing any more, its record with it.

    Args:
        place: The place.
    """
    try:
        for at, _, _ in os.walk(place, topdown=False):
            if Path(at) != place:
                with suppress(OSError):
                    Path(at).rmdir()
        left = list(place.iterdir())
        if all(is_record(one, place) for one in left):
            for one in left:
                one.unlink()
        _remove_empty(place, place.parent)
    except OSError as exc:
        log.warning("former_files.place_left", place=str(place), error=str(exc))


@dataclass(frozen=True, slots=True)
class GivenBack:
    """What became of the files a person asked back.

    Attributes:
        back: The files in the folder again, by the name they have there.
        kept: Those still kept, by the name they had, and why.
    """

    back: tuple[str, ...]
    kept: tuple[tuple[str, LeftKept], ...]


@dataclass(frozen=True, slots=True)
class KeptAside:
    """One place of a disk where the files moved out of a folder are kept.

    Attributes:
        place: Where it is.
        title: The folder they were in, by the name it had when they were moved.
        folder: Its path then; ``None`` when its record cannot be read: it is listed, and cannot be given back.
        decision: The decision that corrected it.
        named: The medium it was.
        at: When they were moved, epoch seconds.
        vertical_trailer: Whether they are vertical trailers taken out by hand, no identity corrected.
    """

    place: Path
    title: str
    folder: Path | None
    decision: int
    named: frozenset[str]
    at: float
    vertical_trailer: bool = False

    def files(self) -> tuple[str, ...]:
        """What it holds.

        Returns:
            The files, by the path they had in their folder.

        Raises:
            OSError: It cannot be read whole.
        """
        return tuple(one.relative_to(self.place).as_posix() for one in _files_in(self.place))

    def give_back(self, folder: Path, kind: str, written: WrittenFiles, journal: DestructionPort) -> GivenBack:
        """Put its files back in their folder, each under the name its medium bears today.

        TWO THAT WOULD BEAR ONE NAME BOTH RETURN: a poster and its copy under the name Plex finds. One takes it, the
        other the poster's second name, or the one it had (:func:`_places_today`): exchanged for each other, one would
        stay kept at every return.

        A NAME TAKEN IS EXCHANGED: what bears it now is the image the correction fetched, removed when the
        application wrote it, else kept here in its stead. A sheet goes back only to the medium it was of: in a
        folder corrected since, it would name the medium the person said it is not.

        Args:
            folder: The media folder now, whose locks the caller holds.
            kind: ``movie`` or ``tvshow``.
            written: The record of what the application wrote.
            journal: The destructive journal.

        Returns:
            What became of each: one that could not move stays kept, and says so beside those that went back.

        Raises:
            OSError: What is kept cannot be listed: nothing moved.
        """
        from personalscraper.process._journal import journaled  # noqa: PLC0415 — process imports the scraper

        if self.vertical_trailer:
            return self._give_trailers_back(folder, kind, journal)
        names = self.files()
        try:
            self._end_exchanges(folder, written, journal)
            names = self.files()
        except OSError as exc:
            log.error("former_files.exchange_unended", place=str(self.place), error=str(exc))
            return GivenBack((), tuple((name, LeftKept.NOT_MOVED) for name in names))
        same = bool(self.named & media_named_by(folder))
        back: list[str] = []
        try:
            videos = _episode_videos(folder) if kind == "tvshow" else ()
        except OSError as exc:
            log.error("former_files.folder_unread", folder=str(folder), error=str(exc))
            return GivenBack((), tuple((name, LeftKept.NOT_MOVED) for name in names))
        kept = _held_back(names, kind, videos, same=same)
        staying = {name for name, _ in kept}
        going = [name for name in names if name not in staying]
        groups = _places_today(going, kind, folder, videos, self._real_backgrounds(going, kind))
        for group in groups:
            waits = False
            for name, today in group:
                if waits:
                    # The one that takes the name goes last: alone at the next return, the other would take it from it.
                    kept.append((name, LeftKept.NOT_MOVED))
                    continue
                try:
                    journaled(
                        journal,
                        op=OP_MOVE,
                        path=self.place / name,
                        actor="web",
                        detail=f"{GIVEN_BACK_DETAIL}{folder / today}",
                        act=partial(self._exchange, name, folder / today, today),
                    )
                except OSError as exc:
                    log.error("former_files.not_given_back", path=str(self.place / name), error=str(exc))
                    kept.append((name, LeftKept.NOT_MOVED))
                    waits = True
                    continue
                back.append(today)
                try:
                    self._end_exchanges(folder, written, journal)
                except OSError as exc:  # what it replaced waits in the place: the next act on it ends the exchange
                    log.error("former_files.exchange_unended", place=str(self.place), error=str(exc))
        clear_place(self.place)
        log.info("former_files.given_back", place=str(self.place), back=len(back), kept=len(kept))
        return GivenBack(tuple(back), tuple(kept))

    def _give_trailers_back(self, folder: Path, kind: str, journal: DestructionPort) -> GivenBack:
        """Put the vertical trailers back, each under its own name or a free one: nothing in place gives way.

        No correction took them: the trailer that bears a name today is the folder's own, the one that stayed or the
        one asked for since. So none is renamed to the medium's name, removed or exchanged.

        Args:
            folder: The media folder now, whose locks the caller holds.
            kind: ``movie`` or ``tvshow``.
            journal: The destructive journal.

        Returns:
            What became of each.

        Raises:
            OSError: What is kept cannot be listed: nothing moved.
        """
        from personalscraper.process._journal import journaled  # noqa: PLC0415 — process imports the scraper

        back: list[str] = []
        kept: list[tuple[str, LeftKept]] = []
        for name in self.files():
            free = next(one for one in _other_places(name, name, kind, folder) if not os.path.lexists(folder / one))
            try:
                journaled(
                    journal,
                    op=OP_MOVE,
                    path=self.place / name,
                    actor="web",
                    detail=f"{GIVEN_BACK_DETAIL}{folder / free}",
                    act=partial(_move, self.place / name, folder / free),
                )
            except OSError as exc:
                log.error("former_files.not_given_back", path=str(self.place / name), error=str(exc))
                kept.append((name, LeftKept.NOT_MOVED))
                continue
            back.append(free)
        clear_place(self.place)
        log.info("former_files.given_back", place=str(self.place), back=len(back), kept=len(kept))
        return GivenBack(tuple(back), tuple(kept))

    def _real_backgrounds(self, names: Iterable[str], kind: str) -> frozenset[str]:
        """Say which kept files are real backgrounds under a name Plex does not read.

        Args:
            names: The names they had.
            kind: ``movie`` or ``tvshow``.

        Returns:
            Them; neither a frame of the video, which would be shown before Plex's own, nor one nothing can judge.
        """
        return frozenset(
            name
            for name in names
            if _is_former_background(name, kind) and image_state(self.place / name, decode=True) is ImageState.REAL
        )

    def exchanging(self) -> bool:
        """Whether a return cut short left here a file its folder is without.

        Returns:
            Whether one waits.
        """
        return any(names for _, _, names in os.walk(self.place / _REPLACED))

    def end_exchanges(self, folder: Path, written: WrittenFiles, journal: DestructionPort) -> None:
        """End what a return cut short left half made, giving nothing more back.

        Args:
            folder: The media folder now, held with the place.
            written: The record of what the application wrote.
            journal: The destructive journal.

        Raises:
            OSError: One could not move, or cannot be read.
        """
        self._end_exchanges(folder, written, journal)

    def _exchange(self, name: str, target: Path, today: str) -> None:
        """Put a file in its place, what bears its name waiting here meanwhile.

        Args:
            name: The file, in the kept place.
            target: Where it goes.
            today: The same, below the media folder.

        Raises:
            OSError: One of the two renames failed: both files are where they were.
        """
        waiting = self.place / _REPLACED / today
        taken = os.path.lexists(target)
        if taken:
            _move(target, waiting)
        try:
            _move(self.place / name, target)
        except OSError:
            if taken:
                _move(waiting, target)
            raise

    def _end_exchanges(self, folder: Path, written: WrittenFiles, journal: DestructionPort) -> None:
        """End the exchanges made, or left half made by a process killed on the way.

        What waits goes back where its name is free: the file that was to take it never did. Else that file is in
        its place, and what waited is removed when the application wrote it, or kept here under its name.

        Args:
            folder: The media folder.
            written: The record of what the application wrote.
            journal: The destructive journal.

        Raises:
            OSError: One could not move, or cannot be read.
        """
        from personalscraper.process._journal import journaled  # noqa: PLC0415 — idem

        waiting = self.place / _REPLACED
        for at, _, names in list(os.walk(waiting)):
            for one in (Path(at) / name for name in names):
                name = one.relative_to(waiting)
                if not os.path.lexists(folder / name):
                    _move(one, folder / name)
                elif written.wrote(one):
                    detail = f"{EXCHANGED_DELETED_DETAIL}{folder.name}"
                    journaled(journal, op=OP_DELETE, path=one, actor="web", detail=detail, act=one.unlink)
                else:
                    here = _free(self.place / name)
                    detail = f"{EXCHANGED_DETAIL}{here}"
                    journaled(
                        journal,
                        op=OP_MOVE,
                        path=folder / name,
                        actor="web",
                        detail=detail,
                        act=partial(_move, one, here),
                    )
        for at, _, _ in list(os.walk(waiting, topdown=False)):
            with suppress(OSError):
                Path(at).rmdir()


def _free(path: Path) -> Path:
    """A name nothing bears, as near as can be to the one wanted.

    Args:
        path: The name wanted.

    Returns:
        It, or the same with a number.
    """
    found, count = path, 1
    while os.path.lexists(found):
        found, count = path.with_name(f"{path.stem} ({count}){path.suffix}"), count + 1
    return found


def _part_of(name: str, kind: str) -> FormerPart | None:
    """What a kept file is, by the name it had.

    Args:
        name: The name, below its folder.
        kind: ``movie`` or ``tvshow``.

    Returns:
        Its part among those that name a medium; ``None`` for the others.
    """
    path = PurePosixPath(name)
    if path.name == _PLEX_HINT:
        return FormerPart.PLEX_HINT
    if kind == "tvshow" and is_sheet_aside(path.name):
        return FormerPart.SHEET
    if path.suffix.lower() != ".nfo":
        return None
    return FormerPart.SHEET if len(path.parts) == 1 else FormerPart.EPISODE_SHEET


def _held_back(names: Iterable[str], kind: str, videos: Sequence[Path], *, same: bool) -> list[tuple[str, LeftKept]]:
    """The kept files that do not go back, before any is moved.

    Args:
        names: The names they had.
        kind: ``movie`` or ``tvshow``.
        videos: The show's episodes now; none for a film.
        same: Whether the folder is the medium they are of again.

    Returns:
        Each with its reason.
    """
    held: list[tuple[str, LeftKept]] = []
    for name in names:
        if _part_of(name, kind) in _NAMING and not same:
            held.append((name, LeftKept.NAMES_ANOTHER))
        elif kind == "tvshow" and _episode_gone(name, videos):
            log.warning("former_files.episode_gone", file=name)
            held.append((name, LeftKept.EPISODE_GONE))
        elif kind == "tvshow" and _episode_unsure(name, videos):
            log.warning("former_files.episode_unsure", file=name)
            held.append((name, LeftKept.EPISODE_UNSURE))
    return held


def _places_today(
    names: Iterable[str], kind: str, folder: Path, videos: Sequence[Path], real: Collection[str]
) -> list[list[tuple[str, str]]]:
    """Where each kept file goes in its folder today, no two at one place.

    Args:
        names: The names they had.
        kind: ``movie`` or ``tvshow``.
        folder: The media folder now.
        videos: The show's episodes now; none for a film.
        real: Those that are real backgrounds under a name Plex does not read.

    Returns:
        Each with its place, those that would bear one name together, the one that takes it last.
    """
    bare = PATTERNS.accented_movie_poster
    alike: dict[str, list[tuple[str, str]]] = {}
    for name in names:
        today = PATTERNS.background if name in real else _name_today(name, kind, folder, videos)
        alike.setdefault(fold_text(today), []).append((name, today))
    taken = set(alike)
    places: list[list[tuple[str, str]]] = []
    for group in alike.values():
        # The one that had this very name takes it, else the poster Plex found.
        group.sort(key=lambda one: (fold_text(one[0]) == fold_text(one[1]), one[0].lower() == bare))
        placed: list[tuple[str, str]] = []
        for name, today in group[:-1]:
            here = next(
                one
                for one in _other_places(name, today, kind, folder)
                if fold_text(one) not in taken and not os.path.lexists(folder / one)
            )
            taken.add(fold_text(here))
            placed.append((name, here))
        places.append([*placed, group[-1]])
    return places


def _other_places(name: str, today: str, kind: str, folder: Path) -> Iterator[str]:
    """Where a kept file may go when another takes its name of today.

    Args:
        name: The name it had.
        today: The name the other takes.
        kind: ``movie`` or ``tvshow``.
        folder: The media folder now.

    Yields:
        The other name of a film's poster or background, the name the file had, then its name of today with a number.
    """
    if kind == "movie":
        bare, titled = (
            PATTERNS.accented_movie_poster,
            PATTERNS.movie_poster.format(Title=parse_title_year(folder.name)[0]),
        )
        if fold_text(today) in (bare, fold_text(titled)):
            yield titled if fold_text(today) == bare else bare
        if _is_former_background(name, kind):
            yield PATTERNS.format("movie_landscape", Title=parse_title_year(folder.name)[0])
    yield name
    path = PurePosixPath(today)
    # A trailer is known by the end of its name: numbered after it, it would be a second film.
    ending = "-trailer" if is_trailer_filename(path.name) else ""
    for number in count(1):
        yield str(path.with_name(f"{path.stem.removesuffix(ending)} ({number}){ending}{path.suffix}"))


def _is_former_background(name: str, kind: str) -> bool:
    """Whether a kept file is a background, or a frame standing in for one, under the name Plex does not read.

    Args:
        name: The name it had.
        kind: ``movie`` or ``tvshow``.

    Returns:
        It.
    """
    if "/" in name:
        return False
    if kind == "movie":
        return name.lower().endswith(PATTERNS.movie_landscape.removeprefix("{Title}"))
    return name.lower() == PATTERNS.tvshow_landscape


def _name_today(name: str, kind: str, folder: Path, videos: Sequence[Path]) -> str:
    """The name a kept file has in its folder today: its medium's, or its episode's, renamed since.

    Args:
        name: The name it had.
        kind: ``movie`` or ``tvshow``.
        folder: The media folder now.
        videos: The show's episodes now; none for a film.

    Returns:
        The name; the one it had where nothing says another.
    """
    path = PurePosixPath(name)
    if kind == "movie":
        if len(path.parts) > 1 or path.name == _PLEX_HINT:
            return name
        title = parse_title_year(folder.name)[0]
        if is_trailer_filename(path.name):
            return f"{folder.name}-trailer{path.suffix}"
        for pattern in ("movie_nfo", "movie_poster", "movie_landscape"):
            if path.name.lower().endswith(getattr(PATTERNS, pattern).removeprefix("{Title}")):
                return PATTERNS.format(pattern, Title=title)
        if path.name.lower() == PATTERNS.accented_movie_poster:
            return PATTERNS.format("movie_poster", Title=title)
        return name
    if len(path.parts) > 1 and _is_trailers(path.parts[-2]):
        season = "" if len(path.parts) == 2 else f" - {path.parts[0]}"
        return str(path.with_name(f"{folder.name}{season}{path.suffix}"))
    video = _video_today(path, videos) if len(path.parts) == 2 else None
    if video is None:
        return name
    return (video.relative_to(folder).parent / f"{video.stem}{_beside_video(path)[1]}").as_posix()


def _episode_gone(name: str, videos: Sequence[Path]) -> bool:
    """Whether a kept file is an episode's whose video the show's folder does not hold any more.

    Args:
        name: The name it had.
        videos: The show's episodes now.

    Returns:
        True when it is.
    """
    path = PurePosixPath(name)
    if len(path.parts) != 2 or _is_trailers(path.parts[0]) or _video_today(path, videos) is not None:
        return False
    from personalscraper.scraper.episode_manager import may_hold_episodes  # noqa: PLC0415 — the scraper imports this module's peers

    # A name that says no episode for sure proves nothing gone; a video of several holds each of them.
    numbers = _episode_numbers(path.name)
    return bool(numbers) and not any(
        may_hold_episodes(video.name, season, [number]) for video in videos for season, number in numbers or ()
    )


def _episode_unsure(name: str, videos: Sequence[Path]) -> bool:
    """Whether a kept file is an episode's, and nothing says which of the show's videos of that number it goes beside.

    Args:
        name: The name it had.
        videos: The show's episodes now.

    Returns:
        True when it is.
    """
    path = PurePosixPath(name)
    if len(path.parts) != 2 or _is_trailers(path.parts[0]) or _video_today(path, videos) is not None:
        return False
    numbers = _episode_numbers(path.name)
    return numbers is not None and any(_episode_numbers(one.name) == numbers for one in videos)


def _beside_video(path: PurePosixPath) -> tuple[str, str]:
    """Tell the video an episode's file was beside, from its name.

    Args:
        path: The file.

    Returns:
        The video's name without its extension, and what the file's own adds to it.
    """
    ending = "-thumb.jpg" if path.name.lower().endswith("-thumb.jpg") else path.suffix
    return path.name[: len(path.name) - len(ending)], ending


def _episode_numbers(name: str) -> tuple[tuple[int, int], ...] | None:
    """The episodes a file's name says, however they are written: « Show.S01E001.1080p » is « S01E01 ».

    Args:
        name: The name.

    Returns:
        Each, its season first; ``None`` for a name that says none, or none for sure.
    """
    return covered_episodes(name) or None


def _episode_videos(folder: Path) -> tuple[Path, ...]:
    """The episodes a show's folder holds.

    Args:
        folder: The folder.

    Returns:
        The videos of its seasons' folders, trailers left out.

    Raises:
        OSError: The folder cannot be read.
    """
    return tuple(
        one
        for season in sorted(folder.iterdir())
        if season.is_dir() and not _is_trailers(season.name)
        for one in sorted(season.iterdir())
        if one.suffix.lstrip(".").lower() in VIDEO_EXTENSIONS and not is_trailer_filename(one.name)
    )


def _video_today(path: PurePosixPath, videos: Sequence[Path]) -> Path | None:
    """The video an episode's kept file goes beside today.

    Args:
        path: The name the file had, below a season's folder.
        videos: The show's episodes now.

    Returns:
        The one it was beside when it is still there, else the one of its episode; ``None`` when there is none, or
        several. A special's is the one of its words: its number names no one special.
    """
    from personalscraper.scraper.episode_manager import may_be_another_special  # noqa: PLC0415 — idem

    stem, _ending = _beside_video(path)
    numbers = _episode_numbers(path.name)
    same = [one for one in videos if one.parent.name == path.parts[0] and fold_text(one.stem) == fold_text(stem)]
    if same:
        return same[0]
    alike = [
        one
        for one in videos
        if numbers is not None
        and _episode_numbers(one.name) == numbers
        and not may_be_another_special(one.name, f"{stem}{one.suffix}")
    ]
    return alike[0] if len(alike) == 1 else None


def may_be_kept(name: str) -> bool:
    """Whether a name is one this module gives a kept place.

    Args:
        name: The name.

    Returns:
        True when it is.
    """
    return _KEPT_NAME.match(name) is not None


def kept_places(disks: Iterable[Path], *, mounted: Callable[[Path], bool]) -> tuple[list[KeptAside], tuple[Path, ...]]:
    """The places where the library's disks keep what was moved out of their folders.

    Args:
        disks: The disks' roots.
        mounted: Says whether a disk is there.

    Returns:
        Them, and the disks that could not be read: what those keep is not known.
    """
    found: list[KeptAside] = []
    unread: list[Path] = []
    for disk in disks:
        root = disk / KEPT_DIR
        try:
            if not mounted(disk):
                raise OSError(errno.ENODEV, "the disk is not there", str(disk))
            if not os.path.lexists(root):
                continue
            if root.is_symlink():
                raise OSError(errno.ELOOP, "the kept place is a link", str(root))
            places = sorted(root.iterdir())
        except OSError as exc:
            log.warning("former_files.disk_unread", disk=str(disk), error=str(exc))
            unread.append(disk)
            continue
        for place in places:
            found.append(_kept(place))
    return found, tuple(unread)


def _kept(place: Path) -> KeptAside:
    """Read a kept place.

    Args:
        place: The place.

    Returns:
        It; without a folder when its record cannot be read, so that what it holds is still shown.
    """
    record = _read_record(place) or {}
    folder, decision, named, at = (record.get(one) for one in ("folder", "decision", "named", "at"))
    if not isinstance(folder, str) or not isinstance(decision, int):
        log.warning("former_files.place_unread", place=str(place))
        return KeptAside(place, place.name, None, 0, frozenset(), 0.0)
    return KeptAside(
        place=place,
        title=str(record.get("title") or place.name),
        folder=Path(folder),
        decision=decision,
        named=frozenset(str(one) for one in named) if isinstance(named, list) else frozenset(),
        at=float(at) if isinstance(at, int | float) else 0.0,
        vertical_trailer=record.get("why") == _WHY_VERTICAL,
    )
