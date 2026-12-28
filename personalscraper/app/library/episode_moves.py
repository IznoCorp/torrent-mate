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
import os
import sqlite3
import stat
import xml.etree.ElementTree as ET
from collections.abc import Callable, Mapping, Sequence
from contextlib import ExitStack
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Final, Protocol

from personalscraper._fs_utils import is_apple_double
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
    "taken",
]

log = get_logger("app.library.episode_moves")

#: What a companion's name says after the video's own: an extension, a language, « -thumb ».
_AFTER_STEM: Final = (".", "-")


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
        moves: Every file, the video first; places are relative to *root*.
        nfo: What the video's NFO says once renamed; ``None`` leaves it as it is, or absent.
        nfo_before: What it says before, put back when the act fails.
    """

    root: Path
    moves: tuple[FileMove, ...]
    nfo: str | None
    nfo_before: str | None

    @property
    def nfo_place(self) -> Path | None:
        """Where the video's NFO is once renamed.

        Returns:
            Its path; ``None`` when the video has none.
        """
        wanted = self.moves[0].new.with_suffix(".nfo")
        return next((self.root / one.new for one in self.moves if one.new == wanted), None)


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
    names = [name for name in names if not is_apple_double(name)]
    others = [fold_text(PurePosixPath(name).stem) for name in names if is_video(name) and name != video.name]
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
    return any(fold_text(name) == wanted and place.parent / name != but for name in names)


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
        for move in rename.moves:
            following.enter_context(records.moving_filed(rename.root / move.old, rename.root / move.new))
        if done.made:
            (rename.root / rename.moves[0].new.parent).mkdir()
        for move in rename.moves:
            source, dest = rename.root / move.old, rename.root / move.new
            if not stat.S_ISREG(os.lstat(source).st_mode):
                raise OSError(f"{move.old} is no regular file")
            if taken(dest, but=source):
                raise NameTaken(str(move.new))
            os.rename(source, dest)
            done.moved.append(move)
        if rename.nfo is not None and rename.nfo_place is not None:
            done.nfo_written = True
            atomic_write_text(rename.nfo_place, rename.nfo)
        follow(rename.moves)
        done.followed = True


def _put_back(rename: Rename, done: _Done, follow: Callable[[Sequence[FileMove]], object]) -> list[FileMove]:
    """Put back what was renamed, the last first, and the index with it.

    Args:
        rename: The act.
        done: How far it went.
        follow: Makes the index follow.

    Returns:
        The files that could not be.
    """
    left: list[FileMove] = []
    if done.nfo_written and rename.nfo_place is not None and rename.nfo_before is not None:
        try:
            atomic_write_text(rename.nfo_place, rename.nfo_before)
        except OSError:
            log.error("app.library.correction_nfo_not_restored", nfo=str(rename.nfo_place), exc_info=True)
    for move in reversed(done.moved):
        try:
            if taken(rename.root / move.old, but=rename.root / move.new):
                raise FileExistsError(str(move.old))
            os.rename(rename.root / move.new, rename.root / move.old)
        except OSError:
            log.error("app.library.correction_not_put_back", file=str(move.new), exc_info=True)
            left.append(move)
    if done.followed:
        try:
            follow([move.reversed() for move in rename.moves if move not in left])
        except (RowTaken, sqlite3.Error):  # the next scan finds the files where they are
            log.error("app.library.correction_index_not_restored", exc_info=True)
    return left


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
    video = rename.moves[0]
    label = f"{video.old} -> {video.new}"
    journal.record_strict(op=OP_MOVE, path=rename.root / video.old, actor=actor, detail=f"{INTENT_PREFIX}{label}")
    target = rename.root / video.new.parent
    done = _Done(made=not target.is_dir())
    try:
        _move(rename, done, records, follow)
    except BaseException as exc:
        left = _put_back(rename, done, follow)
        if done.made:
            _drop_if_empty(target)
        prefix = PARTIAL_PREFIX if left else FAILED_PREFIX
        said = f"{', '.join(str(one.new) for one in left)} left; {label}" if left else label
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
