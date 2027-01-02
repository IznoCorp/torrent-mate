"""An episode file and its companions renamed together, on one disk or onto another: whole, or put back.

:func:`carry_out` is the only code of a correction that touches the disk. What it can never do:

* overwrite: each destination is looked for in its directory, under every spelling a case-insensitive disk holds for
  the same (:func:`taken`), right before its rename. The caller holds the folders' locks, so nothing else of the
  application writes there meanwhile;
* delete: a rename moves a file and keeps it. Only a directory it made and leaves empty, or the season it emptied, is
  removed (``rmdir``, which refuses a directory that holds anything);
* lose or double a file that goes to another disk: it is copied there under a name of the act's own, read back and
  compared byte for byte, given its name, and only then removed from where it was. A cut in between leaves two copies
  of the same bytes, which the undo tells and brings back to one;
* leave half of it: a rename, the NFO, the index or the seeding records that fail put every file back.

Each rename is journaled, an intent row before the first; a journal that does not take it stops the act.
"""

from __future__ import annotations

import copy
import ctypes
import errno
import hashlib
import os
import re
import shutil
import sqlite3
import stat
import unicodedata
import xml.etree.ElementTree as ET
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from contextlib import AbstractContextManager, ExitStack, nullcontext
from dataclasses import dataclass, field
from pathlib import Path, PurePath, PurePosixPath
from typing import Final, Protocol, cast

from personalscraper.app.library.listing import on_a_mounted_volume
from personalscraper.core import disk_space
from personalscraper.core.filing_port import FiledRecords
from personalscraper.core.media_types import SIDE_FILE_EXTENSIONS, SUBTITLE_EXTENSIONS, VIDEO_EXTENSIONS
from personalscraper.core.path_forms import after_prefix, fold_text
from personalscraper.episode_names import episode_span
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
from personalscraper.scraper.episode_manager import may_hold_episodes, title_after_episode
from personalscraper.scraper.nfo_generator import NFOGenerator, render_nfo

__all__ = [
    "DiskReading",
    "HalfMoved",
    "MoveJournal",
    "NameTaken",
    "Rename",
    "carry_out",
    "companions_of",
    "drop_twin",
    "is_twin",
    "part_of",
    "rename_on_disk",
    "is_video",
    "bearer_of",
    "may_be_video",
    "nfo_for",
    "nfo_mark",
    "nfo_of",
    "same_disk",
    "same_name",
    "strays_of",
]

log = get_logger("app.library.episode_moves")

#: What a companion's name says after the video's own: an extension, a language, « -thumb ».
_AFTER_STEM: Final = (".", "-")


#: The kinds of file that go with a video: its subtitles, its NFO, its images. Nothing else is ever renamed with it.
_COMPANIONS: Final = SUBTITLE_EXTENSIONS | {"nfo", "jpg", "jpeg", "png", "webp", "gif", "bmp", "tbn"}

#: What sits beside a video and is none, besides what the library knows as such.
_NO_VIDEO: Final = SIDE_FILE_EXTENSIONS | {"edl", "nzb", "torrent"}

#: What a file under way is called on top of its name.
_UNFINISHED: Final = frozenset({"part", "partial", "tmp", "crdownload", "!qb"})

#: What a companion under a name of its own says after the title: « -thumb », its languages and flags, its extension.
_OWN_TAIL: Final = re.compile(
    r"(?:-thumb|(?:\.(?:[a-z]{2,3}(?:-[a-z]{2,4})?|forced|default|sdh|full))*)\.[a-z0-9]{2,4}$", re.IGNORECASE
)

#: What a file being copied to another disk is called, around its name: hidden, so that no listing takes it.
_PART: Final = (".", ".tm-moving")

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


class DiskReading:
    """What a disk lists under its root, read once: where a file is comes from here, and from nowhere else.

    A name is absent only when its directory was listed without it. Whatever else cannot be read raises: a disk that is
    not there, a directory that refuses, a name listed that no longer answers.
    """

    def __init__(self, root: Path) -> None:
        """Read nothing yet.

        Args:
            root: The disk's root.
        """
        self._root = root
        self._listed: dict[Path, list[str]] = {}

    @property
    def reachable(self) -> bool:
        """Whether the disk is there.

        Returns:
            Whether its root is a directory of a mounted volume.
        """
        return self._root.is_dir() and on_a_mounted_volume(self._root.resolve())

    def find(self, place: PurePosixPath) -> Path | None:
        """Find a file, in whatever spelling the disk holds its name.

        Args:
            place: The file, below the root.

        Returns:
            Its path as the disk spells it; ``None`` when a listing says it is not there.

        Raises:
            OSError: Whether it is there cannot be read.
        """
        if not self.reachable:
            raise OSError(errno.ENODEV, "the disk is not there", str(self._root))
        here = self._root
        for part in place.parts:
            names = self._listed.get(here)
            if names is None:
                names = self._listed[here] = os.listdir(here)
            wanted = fold_text(part)
            name = part if part in names else next((one for one in names if fold_text(one) == wanted), None)
            if name is None:
                return None
            here = here / name
        os.lstat(here)
        return here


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

    def says(self, *, op: str, under: Path, said: str) -> bool:
        """Whether a row says something, of a file below a folder; ``False`` when that cannot be read."""
        ...


@dataclass(frozen=True, slots=True)
class Rename:
    """What is to be renamed, on one disk.

    Attributes:
        root: The root of the disk the files are on.
        video: The video's own move, whether it is still to be renamed or not.
        moves: Every file to rename; old places are relative to *root*, new ones to :attr:`dest_root`.
        nfo: What the video's NFO says once renamed; ``None`` leaves it as it is, or absent.
        nfo_before: What it says before, put back when the act fails; ``None`` with an *nfo* when there is no NFO
            any more, and the act writes one.
        already: The files an act cut in the middle renamed: what names them follows with the others.
        stale: The NFO an earlier correction wrote under the name this one's takes, and what it says: it gives way.
        to_root: The root of the disk the files go to; ``None`` when they stay on theirs.
    """

    root: Path
    video: FileMove
    moves: tuple[FileMove, ...]
    nfo: str | None
    nfo_before: str | None
    already: tuple[FileMove, ...] = ()
    stale: tuple[PurePosixPath, str] | None = None
    to_root: Path | None = None

    @property
    def dest_root(self) -> Path:
        """The root the new places are below.

        Returns:
            It.
        """
        return self.root if self.to_root is None else self.to_root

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
        return None if own is None else self.dest_root / own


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


def _extension(name: str) -> str:
    """A name's extension.

    Args:
        name: The name.

    Returns:
        It, in small letters and without its dot.
    """
    return PurePosixPath(name).suffix.lstrip(".").lower()


def _finished(name: str) -> str:
    """A file's name without what says it is still being written.

    Args:
        name: The name.

    Returns:
        « a.mkv » of « a.mkv.part ».
    """
    return PurePosixPath(name).stem if _extension(name) in _UNFINISHED else name


def may_be_video(name: str) -> bool:
    """Whether a file may be a video, under an extension the pipeline handles or not (« .iso », « .mkv.part »).

    What is known to be no video is left out, never the reverse: a list of video extensions misses some, and the file
    would be taken for a companion. A hidden file (macOS's « ._ » attributes, a copy under way) is none.

    Args:
        name: The name.

    Returns:
        Whether it may be.
    """
    return not name.startswith(".") and _extension(_finished(name)) not in _NO_VIDEO


def _is_companion(name: str) -> bool:
    """Whether a file is of a kind that goes with a video.

    Args:
        name: The name.

    Returns:
        Whether it is.
    """
    return not name.startswith(".") and _extension(name) in _COMPANIONS


def _continues(name: str, stem: str) -> bool:
    """Whether a name is a video's, then an extension, a language or a suffix.

    Args:
        name: The name.
        stem: The video's, without its extension, folded.

    Returns:
        Whether it is.
    """
    folded = fold_text(name)
    return folded.startswith(stem) and folded[len(stem) : len(stem) + 1] in _AFTER_STEM


def _files_in(directory: Path) -> list[str]:
    """The files of a directory that are not hidden.

    Args:
        directory: The directory.

    Returns:
        Their names, in order.

    Raises:
        OSError: It cannot be read.
    """
    with os.scandir(directory) as entries:
        return sorted(
            one.name for one in entries if not one.name.startswith(".") and one.is_file(follow_symlinks=False)
        )


def _video_stem(name: str) -> str:
    """The name a video's companions continue.

    Args:
        name: The video's name.

    Returns:
        It, without its extension, folded.
    """
    return fold_text(PurePosixPath(_finished(name)).stem)


def companions_of(video: Path) -> list[str] | None:
    """The files beside a video that are its own: its NFO, its subtitles, its thumbnail.

    A file is its own when it is of a known kind (:data:`_COMPANIONS`), its name continues the video's by an
    extension, a language or a suffix, and no other video's name says more of it (``S01E01.srt`` beside
    ``S01E01.mkv`` and ``S01E01-E02.mkv``).

    Args:
        video: The video.

    Returns:
        Their names, in order; ``None`` when another video bears the same name under another extension: whose they
        are cannot be told.

    Raises:
        OSError: The directory cannot be read.
    """
    stem = fold_text(video.stem)
    names = _files_in(video.parent)
    others = [_video_stem(name) for name in names if may_be_video(name) and not same_name(name, video.name)]
    if stem in others:
        return None
    longer = [other for other in others if other.startswith(stem)]
    return [
        name
        for name in names
        if _is_companion(name) and _continues(name, stem) and not any(_continues(name, other) for other in longer)
    ]


def strays_of(video: Path, companions: Collection[str]) -> tuple[dict[str, str], list[str]]:
    """The files of a video's episode that do not bear its name: ``S01E12.srt`` beside ``S01E12 - Title.mkv``.

    Args:
        video: The video.
        companions: Its companions of its own name.

    Returns:
        The tail of each that is its own for sure: of a known kind, naming the very episodes and no other title. Then
        those that stay where they are and are said: whose video cannot be told (another video holds one of the
        episodes, or may; the file names only some of them, or another title), and what is of no known kind.

    Raises:
        OSError: The directory cannot be read.
    """
    span = episode_span(video.name)
    stem = fold_text(video.stem)
    known = {fold_text(name) for name in (video.name, *companions)}
    files = [name for name in _files_in(video.parent) if fold_text(name) not in known]

    def claims(name: str) -> bool:
        """Whether a file bears the video's name, or may be of one of its episodes."""
        return _continues(name, stem) or (
            span is not None and may_hold_episodes(name, span[0], range(span[1], span[2] + 1))
        )

    claiming = [name for name in files if claims(name)]
    rivals = [name for name in claiming if may_be_video(name)]
    # A video under an extension the pipeline does not handle is seen nowhere else: it is said to stay.
    left = [name for name in rivals if not is_video(name)]
    own: dict[str, str] = {}
    for name in claiming:
        if name in rivals or any(_continues(name, _video_stem(rival)) for rival in rivals):
            continue
        tail = _OWN_TAIL.search(name)
        if (
            rivals
            or tail is None
            or not _is_companion(name)
            or episode_span(name) != span
            or not _same_title(name[: tail.start()], video.stem)
        ):
            left.append(name)
        else:
            own[name] = tail.group()
    return own, sorted(left)


def _same_title(name: str, video: str) -> bool:
    """Whether a companion's name says no other title than its video's after the number.

    Args:
        name: The companion's name, without its tail.
        video: The video's, without its extension.

    Returns:
        Whether it says none, or the same.
    """
    said, own = (re.findall(r"\w+", fold_text(title_after_episode(one) or "")) for one in (name, video))
    return not said or said == own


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
    rest = after_prefix(name, stem, any_case=True)
    if not rest or rest[0] not in _AFTER_STEM:
        raise ValueError(name)
    return rest


def bearer_of(place: Path, *, but: Path | None = None) -> str | None:
    """The file that bears a name already, in any spelling the disk would hold for the same.

    Args:
        place: The name.
        but: The file that is about to take it, which may bear another spelling of it already.

    Returns:
        Its name as the disk lists it; ``None`` when the name is free.

    Raises:
        OSError: The directory cannot be read: whether the name is free is not known.
    """
    try:
        names = os.listdir(place.parent)
    except FileNotFoundError:
        return None
    wanted = fold_text(place.name)
    return next(
        (
            name
            for name in names
            if fold_text(name) == wanted and (but is None or not same_name(place.parent / name, but))
        ),
        None,
    )


def nfo_mark(place: PurePosixPath, text: bytes) -> str:
    """What the journal says of an NFO a correction writes, which proves later that the file is its own.

    Args:
        place: The NFO, below its disk's root.
        text: What it says.

    Returns:
        Its place and the digest of its content.
    """
    return f"[wrote {place} {hashlib.sha256(text).hexdigest()}]"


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
        cleared: Whether the NFO of an earlier correction gave way.
    """

    made: bool
    moved: list[FileMove] = field(default_factory=list)
    nfo_written: bool = False
    followed: bool = False
    cleared: bool = False


def _rename(source: Path, dest: Path) -> None:
    """Move a file to a name nobody bears: a rename on one disk, a verified copy then a removal onto another.

    Args:
        source: The file.
        dest: Its new name.

    Raises:
        NameTaken: Somebody bears the name; the file is where it was.
        OSError: The disk refused; the file is where it was.
    """
    if same_disk(source.parent, dest.parent):
        rename_on_disk(source, dest)
    else:
        _carry_across(source, dest)


def same_disk(one: Path, other: Path) -> bool:
    """Whether two directories are on one disk, so that a rename goes from one to the other.

    Args:
        one: A directory.
        other: Another.

    Returns:
        Whether they are.

    Raises:
        OSError: One cannot be read.
    """
    return os.stat(one).st_dev == os.stat(other).st_dev


def part_of(place: Path) -> Path:
    """The name a file is copied under before it takes *place*.

    Args:
        place: The name it is to take.

    Returns:
        It: beside it, hidden.
    """
    return place.with_name(f"{_PART[0]}{place.name}{_PART[1]}")


def _digest(file: Path) -> bytes:
    """What a file holds, read from its disk.

    Args:
        file: The file.

    Returns:
        Its SHA-256.

    Raises:
        OSError: It cannot be read.
    """
    with file.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").digest()


def is_twin(one: Path, other: Path) -> bool:
    """Whether two places hold what a copy to another disk leaves: the same size and date, to the second.

    A disk keeps a date to its own precision, the second for HFS+: no finer comparison holds across two.

    Args:
        one: A file.
        other: Another.

    Returns:
        Whether they look alike; :func:`drop_twin` reads their bytes before anything goes.

    Raises:
        OSError: One cannot be read.
    """
    first, second = os.lstat(one), os.lstat(other)
    return first.st_size == second.st_size and int(first.st_mtime) == int(second.st_mtime)


def drop_twin(kept: Path, twin: Path) -> None:
    """Remove the second copy of a file a cut left on another disk, once its bytes are read to be the same.

    Args:
        kept: The file that stays.
        twin: The copy that goes.

    Raises:
        NameTaken: They do not hold the same: nothing is removed.
        OSError: One cannot be read, or the removal failed.
    """
    if _digest(kept) != _digest(twin):
        raise NameTaken(str(twin))
    twin.unlink()


def _carry_across(source: Path, dest: Path) -> None:
    """Move a file to another disk: copied under a name of its own, read back, named, then removed where it was.

    Args:
        source: The file.
        dest: Its new place, on another disk.

    Raises:
        NameTaken: Somebody bears the name; the file is where it was.
        OSError: The copy failed or does not read back as the file; the file is where it was.
    """
    if bearer_of(dest) is not None:
        raise NameTaken(str(dest))
    part = part_of(dest)
    part.unlink(missing_ok=True)
    try:
        with disk_space.filing_promise(dest.parent, os.lstat(source).st_size, landing=(part,)):
            shutil.copyfile(source, part)
        was = os.lstat(source)
        os.utime(part, ns=(was.st_atime_ns, was.st_mtime_ns))
        with part.open("rb+") as handle:
            os.fsync(handle.fileno())
        if _digest(part) != _digest(source):
            raise OSError(errno.EIO, "the copy does not read back as the file", str(part))
        rename_on_disk(part, dest)
    finally:
        part.unlink(missing_ok=True)
    try:
        source.unlink()
    except OSError:
        # Verified above and published by this very call: taking it back leaves the file where it was.
        dest.unlink()
        raise


def rename_on_disk(source: Path, dest: Path) -> None:
    """Rename a file to a name nobody bears, on its own disk.

    The disk refuses a taken name in the very act where it knows how; elsewhere (NTFS, exFAT) the name is looked for
    right before.

    Args:
        source: The file.
        dest: Its new name.

    Raises:
        NameTaken: Somebody bears the name; the file is where it was.
        OSError: The disk refused.
    """
    if bearer_of(dest, but=source) is not None:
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


def _move(
    rename: Rename,
    done: _Done,
    records: FiledRecords,
    follow: Callable[[Sequence[FileMove]], object],
    claims: Callable[[], AbstractContextManager[None]],
) -> None:
    """Rename the files, rewrite the NFO, and make what names them follow.

    Args:
        rename: The act.
        done: Told each step as it is done.
        records: The seeding records, committed last.
        follow: Makes the index follow.
        claims: Records what else is owed where the files go, committed last as the records are.

    Raises:
        NameTaken: A name was taken meanwhile.
        OSError: A rename or the NFO failed.
    """
    with ExitStack() as following:
        following.enter_context(claims())
        for move in rename.followed:
            following.enter_context(records.moving_filed(rename.root / move.old, rename.dest_root / move.new))
        if done.made:
            (rename.dest_root / rename.video.new.parent).mkdir()
        if rename.stale is not None:
            done.cleared = True
            (rename.dest_root / rename.stale[0]).unlink()
        for move in rename.moves:
            source, dest = rename.root / move.old, rename.dest_root / move.new
            if not stat.S_ISREG(os.lstat(source).st_mode):
                raise OSError(f"{move.old} is no regular file")
            _rename(source, dest)
            done.moved.append(move)
        if rename.nfo is not None and rename.nfo_place is not None:
            done.nfo_written = True
            _write_nfo(rename.nfo_place, rename.nfo)
        follow(rename.followed)
        done.followed = True


def _put_back(rename: Rename, done: _Done, follow_back: Callable[[Sequence[FileMove]], object]) -> list[str]:
    """Put back what was renamed, the last first, and the index with it.

    Args:
        rename: The act.
        done: How far it went.
        follow_back: Makes the index follow files put back.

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
            lost.append(str(rename.nfo_place.relative_to(rename.dest_root)))
            log.error("app.library.correction_nfo_not_restored", nfo=str(rename.nfo_place), exc_info=True)
    for move in reversed(done.moved):
        try:
            _rename(rename.dest_root / move.new, rename.root / move.old)
        except (NameTaken, OSError):
            log.error("app.library.correction_not_put_back", file=str(move.new), exc_info=True)
            left.append(move)
    if done.cleared and rename.stale is not None and bearer_of(rename.dest_root / rename.stale[0]) is None:
        try:
            _write_nfo(rename.dest_root / rename.stale[0], rename.stale[1])
        except OSError:
            lost.append(str(rename.stale[0]))
            log.error("app.library.correction_nfo_not_restored", nfo=str(rename.stale[0]), exc_info=True)
    if done.followed:
        try:
            follow_back([move.reversed() for move in rename.moves if move not in left])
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
    mark: str = "",
    follow_back: Callable[[Sequence[FileMove]], object] | None = None,
    claims: Callable[[], AbstractContextManager[None]] = nullcontext,
) -> None:
    """Rename the files, rewrite the NFO, and make the index and the seeding records follow; all of it or nothing.

    Args:
        rename: What is to be renamed.
        journal: Where it is traced; its refusal of the intent stops the act before the first rename.
        records: The seeding records naming the files by their path, which follow in the same act.
        follow: Makes the index follow the renames.
        follow_back: Makes it follow them reversed, when what comes after fails; *follow* when the files stay on their
            disk.
        claims: Entered before the first rename and committed with the records: what is owed where the files go.
        actor: Who asked, for the journal.
        mark: What the intent says besides (:func:`nfo_mark`).

    Raises:
        NameTaken: A name was taken meanwhile; everything is where it was.
        HalfMoved: It failed and not everything could be put back; the journal names what was left.
        OSError: A rename or the NFO failed; everything is where it was.
        sqlite3.Error: The index, the records or the journal refused; everything is where it was.
    """
    video = rename.video
    label = f"{video.old} -> {video.new}"
    journal.record_strict(op=OP_MOVE, path=rename.root / video.old, actor=actor, detail=f"{INTENT_PREFIX}{label}{mark}")
    target = rename.dest_root / video.new.parent
    done = _Done(made=bool(rename.moves) and not target.is_dir())
    try:
        _move(rename, done, records, follow, claims)
    except BaseException as exc:
        left = _put_back(rename, done, follow_back or follow)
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
