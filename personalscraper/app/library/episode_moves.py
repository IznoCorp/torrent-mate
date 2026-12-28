"""An episode file and its companions renamed together on one disk: whole, or put back.

:func:`carry_out` is the only code of a correction that touches the disk. What it can never do:

* overwrite: each destination is looked for in its directory, under every spelling a case-insensitive disk holds for
  the same (:func:`taken`), right before its rename. The caller holds the folders' locks, so nothing else of the
  application writes there meanwhile;
* delete: a rename moves a file and keeps it. Only a directory it made and leaves empty, or the season it emptied, is
  removed (``rmdir``, which refuses a directory that holds anything);
* copy: a move across two volumes is refused by the caller, and ``os.rename`` itself fails there;
* leave half of it: a rename, the NFO, the index or the seeding records that fail put every file back.

Each rename is journaled, an intent row before the first; a journal that does not take it stops the act.
"""

from __future__ import annotations

import copy
import ctypes
import errno
import os
import re
import sqlite3
import stat
import unicodedata
import xml.etree.ElementTree as ET
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from contextlib import ExitStack
from dataclasses import dataclass, field
from pathlib import Path, PurePath, PurePosixPath
from typing import Final, Protocol, cast

from personalscraper.core.filing_port import FiledRecords
from personalscraper.core.media_types import VIDEO_EXTENSIONS
from personalscraper.core.path_forms import fold_text
from personalscraper.indexer.destructive_journal import (
    FAILED_PREFIX,
    INTENT_PREFIX,
    OP_METADATA_REFRESH,
    OP_MOVE,
    PARTIAL_PREFIX,
)
from personalscraper.indexer.episode_files import FileMove, RowTaken
from personalscraper.io_utils import atomic_write_text
from personalscraper.logger import get_logger
from personalscraper.nfo_utils import read_nfo_roots
from personalscraper.scraper.episode_manager import episode_name_span
from personalscraper.scraper.nfo_generator import NFOGenerator, render_nfo

__all__ = [
    "HalfMoved",
    "MoveJournal",
    "NameTaken",
    "Rename",
    "carry_out",
    "companions_of",
    "is_video",
    "nfo_for",
    "nfo_of",
    "same_name",
    "strays_of",
    "taken",
]

log = get_logger("app.library.episode_moves")

#: What a companion's name says after the video's own: an extension, a language, « -thumb ».
_AFTER_STEM: Final = (".", "-")


#: What a companion under a name of its own says after the title: « -thumb », its languages and flags, its extension.
_OWN_TAIL: Final = re.compile(
    r"(?:-thumb|(?:\.(?:[a-z]{2,3}(?:-[a-z]{2,4})?|forced|default|sdh|full))*)\.[a-z0-9]{2,4}$", re.IGNORECASE
)

#: ``RENAME_EXCL`` of ``<sys/stdio.h>``: the disk itself refuses a name somebody bears.
_RENAME_EXCL: Final = 4


def _exclusive_rename() -> Callable[[bytes, bytes, int], int] | None:
    """Find the system's rename that refuses a name somebody bears.

    Returns:
        macOS's ``renamex_np``; ``None`` on a system without it.
    """
    try:
        found = ctypes.CDLL(None, use_errno=True).renamex_np
    except (AttributeError, OSError):
        return None
    found.argtypes, found.restype = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint], ctypes.c_int
    return cast("Callable[[bytes, bytes, int], int]", found)


_renamex = _exclusive_rename()


class NameTaken(Exception):
    """A file already bears a name one is to take: nothing was renamed, or everything was put back."""


class HalfMoved(Exception):
    """A rename failed and what was renamed before could not all be put back."""


class MoveJournal(Protocol):
    """Where a correction is traced: :class:`~personalscraper.indexer.destructive_journal.AppDestructionJournal`."""

    def record(
        self, *, op: str, path: Path | str, actor: str, detail: str | None = None, run_uid: str | None = None
    ) -> None:
        """Append one row, best-effort."""
        ...

    def record_strict(
        self, *, op: str, path: Path | str, actor: str, detail: str | None = None, run_uid: str | None = None
    ) -> None:
        """Append one row, and raise when it was not."""
        ...


@dataclass(frozen=True, slots=True)
class Rename:
    """What is to be renamed, on one disk.

    Attributes:
        root: The disk's root.
        video: The video's own move, whether it is still to be renamed or not.
        moves: Every file to rename; places are relative to *root*.
        nfo: What the video's NFO says once renamed; ``None`` leaves it as it is, or absent.
        nfo_before: What it says before, put back when the act fails; ``None`` with an *nfo* when there is no NFO
            any more, and the act writes one.
        already: The files an act cut in the middle renamed: what names them follows with the others.
    """

    root: Path
    video: FileMove
    moves: tuple[FileMove, ...]
    nfo: str | None
    nfo_before: str | None
    already: tuple[FileMove, ...] = ()

    @property
    def followed(self) -> tuple[FileMove, ...]:
        """What the index and the seeding records follow.

        Returns:
            Every file of the act, renamed by it or before it.
        """
        return (*self.moves, *self.already)

    @property
    def nfo_place(self) -> Path | None:
        """Where the video's NFO is once renamed.

        A correction gives it the video's name, whatever it was called before (``S01E12.nfo``): it is the one that
        bears the video's name on the corrected side, which is the new one, or the old one of an undo.

        Returns:
            Its path; ``None`` when the video has none.
        """
        own = nfo_of(self.video.new, [one.new for one in self.followed])
        if own is None:
            corrected = nfo_of(self.video.old, [one.old for one in self.followed])
            own = next((one.new for one in self.followed if one.old == corrected), None)
        return None if own is None else self.root / own


def nfo_of(video: PurePosixPath, places: Iterable[PurePosixPath]) -> PurePosixPath | None:
    """The NFO of a video among some files.

    Args:
        video: The video.
        places: The files.

    Returns:
        The one of its very name, its extension in any letter case; ``None`` when there is none.
    """
    return next(
        (
            one
            for one in places
            if same_name(one.with_suffix(""), video.with_suffix("")) and one.suffix.lower() == ".nfo"
        ),
        None,
    )


def same_name(one: PurePath | str, other: PurePath | str) -> bool:
    """Whether two names are one file's, whatever Unicode form each is in: HFS+ lists every name decomposed.

    Letter case tells two names apart here: this says that a file IS another, never that a name is free.

    Args:
        one: A name or a path.
        other: Another.

    Returns:
        Whether they are.
    """
    return unicodedata.normalize("NFC", str(one)) == unicodedata.normalize("NFC", str(other))


def is_video(name: str) -> bool:
    """Whether a file name is a video's.

    Args:
        name: The name.

    Returns:
        Whether its extension is one.
    """
    return PurePosixPath(name).suffix.lstrip(".").lower() in VIDEO_EXTENSIONS


def companions_of(video: Path) -> list[str] | None:
    """The files beside a video that are its own: its NFO, its subtitles, its thumbnail.

    A file is its own when its name continues the video's by an extension, a language or a suffix, and no other
    video's name says more of it (``S01E01.srt`` beside ``S01E01.mkv`` and ``S01E01-E02.mkv``).

    Args:
        video: The video.

    Returns:
        Their names, in order; ``None`` when another video bears the same name under another extension: whose they
        are cannot be told.

    Raises:
        OSError: The directory cannot be read.
    """
    stem = fold_text(video.stem)
    names = [one.name for one in os.scandir(video.parent) if one.is_file(follow_symlinks=False)]
    others = [
        fold_text(PurePosixPath(name).stem) for name in names if is_video(name) and not same_name(name, video.name)
    ]
    if stem in others:
        return None
    longer = [other for other in others if other.startswith(stem)]
    found = []
    for name in names:
        folded = fold_text(name)
        if is_video(name) or not folded.startswith(stem) or folded[len(stem) : len(stem) + 1] not in _AFTER_STEM:
            continue
        if any(folded.startswith(other) and folded[len(other) : len(other) + 1] in _AFTER_STEM for other in longer):
            continue
        found.append(name)
    return sorted(found)


def strays_of(video: Path, companions: Collection[str]) -> tuple[dict[str, str], list[str]]:
    """The files of a video's episode that do not bear its name: ``S01E12.srt`` beside ``S01E12 - Title.mkv``.

    Args:
        video: The video.
        companions: Its companions of its own name.

    Returns:
        The tail of each that is its own for sure; then those whose video cannot be told (another video holds one of
        the episodes, or the file names only some of them), which stay where they are and are said.

    Raises:
        OSError: The directory cannot be read.
    """
    span = episode_name_span(video.name)
    if span is None:
        return {}, []
    known = {fold_text(name) for name in (video.name, *companions)}
    own: dict[str, str] = {}
    left: list[str] = []
    rivals: list[str] = []
    named: list[tuple[str, tuple[int, int, int]]] = []
    for name in sorted(one.name for one in os.scandir(video.parent) if one.is_file(follow_symlinks=False)):
        other = episode_name_span(name) if fold_text(name) not in known else None
        if other is None or other[0] != span[0] or other[2] < span[1] or other[1] > span[2]:
            continue
        if is_video(name):
            rivals.append(fold_text(PurePosixPath(name).stem))
        else:
            named.append((name, other))
    for name, other in named:
        folded = fold_text(name)
        if any(folded.startswith(rival) and folded[len(rival) : len(rival) + 1] in _AFTER_STEM for rival in rivals):
            continue
        tail = _OWN_TAIL.search(name)
        if rivals or other != span or tail is None:
            left.append(name)
        else:
            own[name] = tail.group()
    return own, left


def tail_of(name: str, stem: str) -> str:
    """What a companion's name says after its video's, whatever spelling (NFC or NFD, any case) each is in.

    Args:
        name: The companion's name, or the video's own.
        stem: The video's name without its extension.

    Returns:
        The rest: ``.fr.srt``, ``-thumb.jpg``, ``.mkv``.

    Raises:
        ValueError: The name does not continue the stem.
    """
    wanted = fold_text(stem)
    for at in range(len(name)):
        if name[at] in _AFTER_STEM and fold_text(name[:at]) == wanted:
            return name[at:]
    raise ValueError(name)


def taken(place: Path, *, but: Path | None = None) -> bool:
    """Whether a name is borne already, in any spelling the disk would hold for the same.

    Args:
        place: The name.
        but: The file that is about to take it, which may bear another spelling of it already.

    Returns:
        Whether another file bears it.

    Raises:
        OSError: The directory cannot be read: whether the name is free is not known.
    """
    try:
        names = os.listdir(place.parent)
    except FileNotFoundError:
        return False
    wanted = fold_text(place.name)
    return any(fold_text(name) == wanted and (but is None or not same_name(place.parent / name, but)) for name in names)


def nfo_for(before: Path, facts: Sequence[Mapping[str, str | int]]) -> str:
    """The NFO of a file that is another episode than its NFO says.

    Built by the scrape's own generator, one root per episode the file holds. Of the NFO before, only what describes
    the FILE is kept (its streams); its plot, its ids and its date are the other episode's. The next rescrape or id
    pass completes it.

    Args:
        before: The NFO it replaces.
        facts: What the generator is given for each episode: the title, the show's, the numbers, the date.

    Returns:
        The NFO.

    Raises:
        OSError: The NFO before cannot be read.
    """
    generator = NFOGenerator()
    roots = [ET.fromstring(generator.generate_episode_nfo(dict(one))) for one in facts]
    try:
        streams = next((found for root in read_nfo_roots(before) if (found := root.find("fileinfo")) is not None), None)
    except ET.ParseError:
        streams = None
    if streams is not None:
        for root in roots:
            for one in root.findall("fileinfo"):
                root.remove(one)
            root.append(copy.deepcopy(streams))
    return render_nfo(roots[0], *roots[1:])


@dataclass(slots=True)
class _Done:
    """How far an act went.

    Attributes:
        made: Whether it makes the directory the files enter.
        moved: What was renamed.
        nfo_written: Whether the NFO was, or began to be, rewritten.
        followed: Whether the index followed.
    """

    made: bool
    moved: list[FileMove] = field(default_factory=list)
    nfo_written: bool = False
    followed: bool = False


def _rename(source: Path, dest: Path) -> None:
    """Rename a file to a name nobody bears.

    The disk refuses a taken name in the very act where it knows how; elsewhere (NTFS, exFAT) the name is looked for
    right before.

    Args:
        source: The file.
        dest: Its new name.

    Raises:
        NameTaken: Somebody bears the name; the file is where it was.
        OSError: The disk refused.
    """
    if taken(dest, but=source):
        raise NameTaken(str(dest))
    if _renamex is not None:
        if _renamex(os.fsencode(source), os.fsencode(dest), _RENAME_EXCL) == 0:
            return
        code = ctypes.get_errno()
        if code == errno.EEXIST:
            raise NameTaken(str(dest))
        if code not in (errno.ENOTSUP, errno.EOPNOTSUPP, errno.EINVAL, errno.ENOSYS):
            raise OSError(code, os.strerror(code), str(source))
    os.rename(source, dest)


def _write_nfo(place: Path, text: str) -> None:
    """Write an NFO, and see it on the disk.

    Args:
        place: Its place.
        text: What it says.

    Raises:
        OSError: It could not be written, or does not read back as it was written.
    """
    atomic_write_text(place, text)
    if place.read_bytes().decode("utf-8", errors="replace") != text:
        raise OSError(errno.EIO, "the NFO does not read back as written", str(place))


def _move(rename: Rename, done: _Done, records: FiledRecords, follow: Callable[[Sequence[FileMove]], object]) -> None:
    """Rename the files, rewrite the NFO, and make what names them follow.

    Args:
        rename: The act.
        done: Told each step as it is done.
        records: The seeding records, committed last.
        follow: Makes the index follow.

    Raises:
        NameTaken: A name was taken meanwhile.
        OSError: A rename or the NFO failed.
    """
    with ExitStack() as following:
        for move in rename.followed:
            following.enter_context(records.moving_filed(rename.root / move.old, rename.root / move.new))
        if done.made:
            (rename.root / rename.video.new.parent).mkdir()
        for move in rename.moves:
            source, dest = rename.root / move.old, rename.root / move.new
            if not stat.S_ISREG(os.lstat(source).st_mode):
                raise OSError(f"{move.old} is no regular file")
            _rename(source, dest)
            done.moved.append(move)
        if rename.nfo is not None and rename.nfo_place is not None:
            done.nfo_written = True
            _write_nfo(rename.nfo_place, rename.nfo)
        follow(rename.followed)
        done.followed = True


def _put_back(rename: Rename, done: _Done, follow: Callable[[Sequence[FileMove]], object]) -> list[str]:
    """Put back what was renamed, the last first, and the index with it.

    Args:
        rename: The act.
        done: How far it went.
        follow: Makes the index follow.

    Returns:
        What could not be: the files still under their new name, and the NFO that does not say again what it said.
    """
    left: list[FileMove] = []
    lost: list[str] = []
    if done.nfo_written and rename.nfo_place is not None:
        try:
            if rename.nfo_before is None:
                # There was none: the one the act wrote goes away with it.
                rename.nfo_place.unlink(missing_ok=True)
            else:
                _write_nfo(rename.nfo_place, rename.nfo_before)
        except OSError:
            lost.append(str(rename.nfo_place.relative_to(rename.root)))
            log.error("app.library.correction_nfo_not_restored", nfo=str(rename.nfo_place), exc_info=True)
    for move in reversed(done.moved):
        try:
            _rename(rename.root / move.new, rename.root / move.old)
        except (NameTaken, OSError):
            log.error("app.library.correction_not_put_back", file=str(move.new), exc_info=True)
            left.append(move)
    if done.followed:
        try:
            follow([move.reversed() for move in rename.moves if move not in left])
        except (RowTaken, sqlite3.Error):  # the next scan finds the files where they are
            log.error("app.library.correction_index_not_restored", exc_info=True)
    return [*(str(one.new) for one in left), *lost]


def _drop_if_empty(directory: Path) -> None:
    """Remove a directory nothing is left in; one that holds anything stays.

    Args:
        directory: The directory.
    """
    try:
        os.rmdir(directory)
    except OSError:  # not empty, gone, or refused: an empty folder harms nothing
        return


def carry_out(
    rename: Rename,
    *,
    journal: MoveJournal,
    records: FiledRecords,
    follow: Callable[[Sequence[FileMove]], object],
    actor: str,
) -> None:
    """Rename the files, rewrite the NFO, and make the index and the seeding records follow; all of it or nothing.

    Args:
        rename: What is to be renamed.
        journal: Where it is traced; its refusal of the intent stops the act before the first rename.
        records: The seeding records naming the files by their path, which follow in the same act.
        follow: Makes the index follow the renames; it is called a second time with them reversed when what comes
            after it fails.
        actor: Who asked, for the journal.

    Raises:
        NameTaken: A name was taken meanwhile; everything is where it was.
        HalfMoved: It failed and not everything could be put back; the journal names what was left.
        OSError: A rename or the NFO failed; everything is where it was.
        sqlite3.Error: The index, the records or the journal refused; everything is where it was.
    """
    video = rename.video
    label = f"{video.old} -> {video.new}"
    journal.record_strict(op=OP_MOVE, path=rename.root / video.old, actor=actor, detail=f"{INTENT_PREFIX}{label}")
    target = rename.root / video.new.parent
    done = _Done(made=bool(rename.moves) and not target.is_dir())
    try:
        _move(rename, done, records, follow)
    except BaseException as exc:
        left = _put_back(rename, done, follow)
        if done.made:
            _drop_if_empty(target)
        prefix = PARTIAL_PREFIX if left else FAILED_PREFIX
        said = f"{', '.join(left)} left; {label}" if left else label
        journal.record(op=OP_MOVE, path=rename.root / video.old, actor=actor, detail=f"{prefix}{said}")
        if left:
            raise HalfMoved(said) from exc
        raise
    for move in rename.moves:
        journal.record(op=OP_MOVE, path=rename.root / move.old, actor=actor, detail=f"{move.old} -> {move.new}")
    if done.nfo_written and rename.nfo_place is not None:
        journal.record(op=OP_METADATA_REFRESH, path=rename.nfo_place, actor=actor, detail=f"{video.old} -> {video.new}")
    if rename.root / video.old.parent != target:
        _drop_if_empty(rename.root / video.old.parent)
