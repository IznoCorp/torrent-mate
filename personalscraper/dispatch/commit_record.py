"""What a filing is about to put in the library, written down before the first rename: what a cut left is told by it.

Every filing copies into a hidden stage at the root of its disk, then commits it: the library's former files go to
their backup and the staged ones take their final names, renames alone. A video never bears its final name before it
is whole. The renames last an instant, but a power cut may fall between two of them, or between the last one and the
moment the journey that files knows it. The *record* of the commit (``<data_dir>/filings/<digest>.json``) then says:

- what the stage held, whole and measured, and which library files gave their place;
- from which staged files it was copied (size, modification time, inode): the only ones that may be removed;
- which journey files it, where, and what its dispatch had still to tell.

The next dispatch, whatever its medium, or the crash-recovery sweep, reads the records whose worker is dead
(:func:`settle_cut_filings`): the file is locked by the worker as long as it lives. A commit that had begun goes on to
its end, one that had not is forgotten, and the medium is filed again from its stage. The journey's own dispatch is
handed its record (:meth:`Filing.taken_up`), which is all it needs to say the medium filed, once.

What tells of a filing (the person's notice, Plex's refresh) ends after its journey knew it: the record stays until
then (:func:`keeping_until_told`), and the next worker says again the filing of one that died in between
(:func:`tell_untold_filings`).

A disk that is not mounted keeps its records waiting. Nothing is deleted on a doubt: a backup that holds a file the
record does not name stays, and so does one whose new video is not found.
"""

from __future__ import annotations

import errno
import fcntl
import hashlib
import json
import os
import stat
import time
import unicodedata
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Literal

from personalscraper.core.media_types import VIDEO_EXTENSIONS, in_trailers_folder
from personalscraper.core.sqlite import SqliteLockError, is_mounted
from personalscraper.episode_names import covered_episodes
from personalscraper.io_utils import sync_folder
from personalscraper.lock import library_folder_lock
from personalscraper.logger import get_logger
from personalscraper.verify.unplaced import is_unplaced

if TYPE_CHECKING:
    from personalscraper.core.event_bus import EventBus
    from personalscraper.dispatch._types import FilingPrecedencePort

log = get_logger("dispatcher.commit")

__all__ = [
    "NOT_MERGED_MARK",
    "Commit",
    "CutFilingWaits",
    "DiskAway",
    "Filing",
    "NotBegun",
    "NotProven",
    "current_filing",
    "cut_filing_of",
    "facts_of",
    "filing_for_journey",
    "journey_filed_for",
    "held_by_commits",
    "following_commit",
    "is_video",
    "is_filed",
    "is_to_take_up",
    "keeping_until_told",
    "remove_origin",
    "same_name",
    "settle_cut_filings",
    "size_of",
    "spelled",
    "files_below",
    "sync_files",
    "tell_untold_filings",
]

_SUBDIR: Final = "filings"

#: The line that ends the record of a commit whose library side is over: what is left is its journey's to say.
_SETTLED: Final = b'"settled"\n'

#: The line that ends the record of a dispatch about to have its journey save the filed folder: all else is done.
_ENDED: Final = b'"ended"\n'
#: The state of a commit saved and told whose former files could not be tidied away, its disk being gone.
_TOLD: Final = b'"told"\n'

#: How long a settled record of the batch waits for its staged folder to come back, in seconds.
_KEPT_S: Final = 30 * 86400.0

#: What an aside folder of a show carries until the show is filed (:mod:`~personalscraper.dispatch._item`).
NOT_MERGED_MARK: Final = ".not-merged"

#: What macOS leaves beside any file: no part of a medium, never copied.
_JUNK_PREFIX: Final = "._"
_JUNK_NAME: Final = ".DS_Store"


class NotBegun(Exception):
    """No rename of the commit was made: the medium is still in the staging, and its stage is resumed."""


class NotProven(Exception):
    """A video the commit placed is not found where it was put: nothing is removed."""


class CutFilingWaits(Exception):
    """A cut filing is not at its end yet: another worker has it, or its disk answers errors. To be tried again."""

    def __init__(self, folder: Path, why: str = "a cut filing is not at its end yet") -> None:
        """Name the folder.

        Args:
            folder: The library folder filed into.
            why: What it waits for.
        """
        super().__init__(f"{why}: {folder}")
        self.folder = folder


class DiskAway(CutFilingWaits):
    """The disk a cut filing was committed on is not mounted: what became of the medium cannot be read."""

    def __init__(self, folder: Path) -> None:
        """Name the folder.

        Args:
            folder: The library folder filed into.
        """
        super().__init__(folder, "the disk of a cut filing is not mounted")


@dataclass
class Commit:
    """One commit: from which files, through which stage, over which files.

    Attributes:
        kind: ``new``, ``replace`` or ``merge``.
        source: The staged medium.
        dest: Its library folder.
        stage: The copy, whole, at the disk's root.
        parked: Where the library's former files go: a film's folder, a show's ``.merge_backup``; ``None`` for a new
            medium.
        files: What the stage held: the size of each file, by path.
        olds: The library files that give their place, the same way.
        origin: What each staged file was when its copy began (size, modification time, inode).
        leave: What the filing leaves in the staging, by path.
        brought: The digests of the images it brings.
        facts: What the dispatch has still to tell once the medium is filed.
        journey: The journey that files; ``None`` for the batch.
        correlation_id: The run's, so that what is told twice is known to be one.
        at: When it was written (epoch seconds).
        settled: Whether its library side is over.
        ended: Whether nothing was left of it but its journey's save, and what tells of it.
        told: Whether that is over too, the library alone being left to tidy: no journey waits for it.
    """

    kind: str
    source: Path
    dest: Path
    stage: Path
    parked: Path | None
    files: dict[str, int]
    olds: dict[str, int] = field(default_factory=dict)
    origin: dict[str, list[int]] = field(default_factory=dict)
    leave: frozenset[Path] = frozenset()
    brought: frozenset[bytes] = frozenset()
    facts: dict[str, Any] = field(default_factory=dict)
    journey: str | None = None
    correlation_id: str | None = None
    at: float = 0.0
    settled: bool = False
    ended: bool = False
    told: bool = False

    @property
    def media_type(self) -> str:
        """The medium's type, as the dispatch names it."""
        return "tvshow" if self.facts.get("is_show") else "movie"

    def as_line(self) -> bytes:
        """Spell it as the record's first line.

        Returns:
            The JSON text, ended.
        """
        said = asdict(self)
        del said["settled"], said["ended"], said["told"]
        said["leave"] = sorted(map(str, self.leave))
        said["brought"] = sorted(digest.hex() for digest in self.brought)
        return json.dumps(said, default=str).encode() + b"\n"

    @classmethod
    def read(cls, text: bytes) -> Commit | None:
        """Read a record back.

        Args:
            text: The file's content.

        Returns:
            It; ``None`` for one cut while it was written: no rename follows an unwritten record.
        """
        line, ended, rest = text.partition(b"\n")
        try:
            said = json.loads(line)
            for name in ("source", "dest", "stage"):
                said[name] = Path(said[name])
            said["parked"] = None if said["parked"] is None else Path(said["parked"])
            said["leave"] = frozenset(map(Path, said["leave"]))
            said["brought"] = frozenset(map(bytes.fromhex, said["brought"]))
            over = rest.endswith(_ENDED)
            told = rest.endswith(_TOLD)
            return cls(**said, settled=over or rest == _SETTLED, ended=over, told=told) if ended else None
        except (ValueError, TypeError, KeyError):
            return None


def spelled(rel: str) -> str:
    """One spelling for a name's accents: a disk may give back another than it was given.

    Args:
        rel: A relative path.

    Returns:
        It, composed.
    """
    return unicodedata.normalize("NFC", rel)


def same_name(rel: str) -> str:
    """What two names have in common when a disk may take them for one: their accents composed, their case left out.

    Args:
        rel: A relative path.

    Returns:
        It.
    """
    return spelled(rel).casefold()


def _is_junk(name: str) -> bool:
    """Whether a file is one macOS leaves beside the others.

    Args:
        name: Its name.

    Returns:
        Whether it is.
    """
    return name == _JUNK_NAME or name.startswith(_JUNK_PREFIX)


def is_video(rel: str) -> bool:
    """Whether a path is a medium's video, a trailer left out: what is never lost on a doubt.

    Args:
        rel: The path, below the medium's folder.

    Returns:
        Whether it is.
    """
    path = Path(rel)
    return path.suffix.lstrip(".").lower() in VIDEO_EXTENSIONS and not in_trailers_folder(Path(), path)


def size_of(path: Path) -> int | None:
    """The size of an entry, a link's own.

    Args:
        path: It.

    Returns:
        Its size; ``None`` when there is none.

    Raises:
        OSError: The disk cannot say.
    """
    try:
        return path.lstat().st_size
    except (FileNotFoundError, NotADirectoryError):
        return None


def files_below(folder: Path) -> dict[str, Path]:
    """List what a folder holds, its subfolders read, what macOS leaves beside files left out.

    Args:
        folder: The folder.

    Returns:
        Each file and link by its composed path; empty when the folder is not there.

    Raises:
        OSError: A folder cannot be listed.
    """
    found: dict[str, Path] = {}
    if not os.path.lexists(folder):
        return found

    def refuse(error: OSError) -> None:
        """Raise what could not be listed."""
        raise error

    for base, dirs, names in os.walk(folder, onerror=refuse):
        for name in (*names, *(one for one in dirs if (Path(base) / one).is_symlink())):
            if not _is_junk(name):
                path = Path(base) / name
                found[spelled(str(path.relative_to(folder)))] = path
    return found


def facts_of(source: Path) -> dict[str, list[int]]:
    """What each file of a staged medium is: its size, its modification time and its inode.

    Args:
        source: The staged folder.

    Returns:
        The three by composed path; an entry that cannot be read, or a link, is left out.
    """
    files: dict[str, list[int]] = {}
    for base, _dirs, names in os.walk(source):
        for name in names:
            path = Path(base) / name
            with suppress(OSError):
                found = path.lstat()
                if stat.S_ISREG(found.st_mode):
                    rel = spelled(str(path.relative_to(source)))
                    files[rel] = [found.st_size, found.st_mtime_ns, found.st_ino]
    return files


def sync_files(files: Iterable[Path]) -> None:
    """Have the disk hold a copy's bytes before any name says it is whole.

    Without it a power cut shortly after the rename leaves a file of the right name and size, its end never written.

    Args:
        files: The files copied.

    Raises:
        OSError: The disk refused.
    """
    last: int | None = None
    try:
        for file in files:
            if file.is_symlink():
                continue
            if last is not None:
                os.close(last)
            last = os.open(file, os.O_RDONLY | os.O_CLOEXEC)
            os.fsync(last)
        if last is not None and hasattr(fcntl, "F_FULLFSYNC"):
            with suppress(OSError):  # the drive's own cache, where the disk knows the order
                fcntl.fcntl(last, fcntl.F_FULLFSYNC)
    finally:
        if last is not None:
            os.close(last)


class Filing:
    """One dispatch, from its start to the moment its journey knows the medium filed; it owns the commit's record."""

    def __init__(self, data_dir: Path | None, journey: str | None) -> None:
        """Bind nothing yet.

        Args:
            data_dir: The environment's data directory; ``None`` keeps no record.
            journey: The journey that files.
        """
        self._data_dir = data_dir
        self._journey = journey
        self._facts: dict[str, Any] = {}
        self._held: tuple[int, Path] | None = None

    def say(self, **facts: Any) -> None:
        """Add to what the record will tell of the filing.

        Args:
            facts: JSON values.
        """
        self._facts.update(facts)

    def write(self, commit: Commit) -> None:
        """Write the commit down, on the disk before its first rename.

        Args:
            commit: The commit.

        Raises:
            OSError: The record cannot be written: the caller renames nothing.
        """
        from personalscraper.core.event_bus import current_correlation_id  # noqa: PLC0415 — keeps the module light

        if self._data_dir is None:
            return
        commit.facts, commit.journey = dict(self._facts), self._journey
        commit.correlation_id, commit.at = current_correlation_id.get(), time.time()
        folder = self._data_dir / _SUBDIR
        folder.mkdir(parents=True, exist_ok=True)
        named = hashlib.sha256("\n".join((str(commit.source), str(commit.dest), self._journey or "")).encode())
        record = folder / f"{named.hexdigest()[:32]}.json"
        fd = _take(record, create=True)
        if fd is None:
            raise OSError(f"another process holds the record of this filing: {record}")
        self._held = (fd, record)
        os.ftruncate(fd, 0)
        os.pwrite(fd, commit.as_line(), 0)
        os.fsync(fd)
        with suppress(OSError):
            if hasattr(fcntl, "F_FULLFSYNC"):
                fcntl.fcntl(fd, fcntl.F_FULLFSYNC)
        sync_folder(folder)

    def ending(self) -> None:
        """Write that the journey is about to save its filed folder, everything else of the dispatch being done."""
        if self._held is not None:
            fd, record = self._held
            try:
                os.pwrite(fd, _ENDED, os.fstat(fd).st_size)
                os.fsync(fd)
            except OSError:  # the medium is filed: a cut from here to the save would be told by the first line
                log.warning("filing_record_left", record=str(record), exc_info=True)

    def known(self) -> None:
        """Let go of the record, the journey knowing its medium filed: at once, or once what tells of it is over."""
        kept = _KEPT.get()
        if self._held is None:
            return
        held, self._held = self._held, None
        if kept is None:
            _end(*held)
        else:
            kept.append(held)

    def forget(self) -> None:
        """Remove the record: nothing was renamed, or nothing is left to tell."""
        if self._held is not None:
            fd, record = self._held
            self._held = None
            _drop(fd, record)

    @property
    def waits(self) -> bool:
        """Whether its commit is written down and not over: its files may be placed in part."""
        return self._held is not None

    @property
    def journey(self) -> str | None:
        """The journey that files; ``None`` for the batch."""
        return self._journey

    def taken_up(self, source: Path, precedence: FilingPrecedencePort | None) -> Commit | None:
        """Settle every cut filing, then take up the one of this very medium by this very journey.

        Args:
            source: The staged medium about to be dispatched.
            precedence: The last chosen wins, bound to its release; ``None`` for the batch.

        Returns:
            Its commit when the medium is in the library already; ``None`` when it is still to file.

        Raises:
            CutFilingWaits: Its record is there, and cannot be brought to its end yet.
        """
        if self._data_dir is None:
            return None
        found = _own_filing(self._data_dir, source, self._journey, lambda _media_type: precedence)
        if found is None:
            return None
        fd, record, commit = found
        self._held = (fd, record)
        return commit

    def close(self) -> None:
        """Let go of a record that was not forgotten: whoever comes next settles it."""
        if self._held is not None:
            fd, _record = self._held
            self._held = None
            os.close(fd)


_FILING: ContextVar[Filing | None] = ContextVar("commit_filing", default=None)
_JOURNEY: ContextVar[str | None] = ContextVar("commit_journey", default=None)
#: The records of the filings known to their journeys, while what tells of them runs.
_KEPT: ContextVar[list[tuple[int, Path]] | None] = ContextVar("commit_kept", default=None)


@contextmanager
def keeping_until_told(filed_in: Callable[[str], str | None] | None = None) -> Iterator[list[BaseException]]:
    """Keep the record of each filing of the block until its end, which comes once the notices are sent.

    A record goes when both are true: its journey saved its folder, and the block ended by itself or on what its body
    raised, the notices being sent on the way out. Any other end, a stop in the middle of the sending among them,
    leaves the record: the next worker takes the filing up, or says it again.

    Args:
        filed_in: The library folder a journey saved, by its id; ``None`` when nothing tells.

    Yields:
        Where the block writes what its body raised, before the notices are sent.
    """
    kept: list[tuple[int, Path]] = []
    of_the_body: list[BaseException] = []
    ended_on: BaseException | None = None
    token = _KEPT.set(kept)
    try:
        yield of_the_body
    except BaseException as exc:
        ended_on = exc
        raise
    finally:
        _KEPT.reset(token)
        told = ended_on is None or any(ended_on is one for one in of_the_body)
        for fd, record in kept:
            if told and _is_saved(fd, filed_in):
                _end(fd, record)
            else:
                log.warning("filing_record_kept", record=str(record))
                os.close(fd)


def _is_saved(fd: int, filed_in: Callable[[str], str | None] | None) -> bool:
    """Whether the journey of a record saved the folder it was filed into.

    Args:
        fd: The record's descriptor.
        filed_in: The library folder a journey saved, by its id; ``None`` when nothing tells: taken as saved.

    Returns:
        Whether it did; ``False`` when that cannot be read.
    """
    if filed_in is None:
        return True
    try:
        commit = Commit.read(os.pread(fd, os.fstat(fd).st_size, 0))
        return commit is None or commit.journey is None or filed_in(commit.journey) == str(commit.dest)
    except Exception:  # the journeys' database is held: the next worker reads it
        log.warning("filing_record_save_unread", exc_info=True)
        return False


def _untold_filings(data_dir: Path, filed_in: Callable[[str], str | None]) -> Iterator[Commit]:
    """Take up the filings their journeys know, whose worker died before what tells of them was over.

    Asked within :func:`keeping_until_told`, whose end removes their records.

    Args:
        data_dir: The environment's data directory.
        filed_in: The library folder a journey saved, by its id; ``None`` when it saved none.

    Yields:
        Each commit, its disk mounted.
    """
    kept = _KEPT.get()
    if kept is None:
        return
    for record, commit in _records(data_dir):
        if commit.ended and commit.journey is not None and filed_in(commit.journey) == str(commit.dest):
            fd = _take(record, create=False) if _disk_there(commit) else None
            if fd is None:
                continue
            kept.append((fd, record))
            try:
                there = is_filed(commit, None)
            except OSError:
                there = False
            if there:
                yield commit
            else:  # deleted or replaced since: nothing arrived that the person would find
                log.warning("cut_filing_not_told", folder=str(commit.dest))


def tell_untold_filings(data_dir: Path, event_bus: EventBus, filed_in: Callable[[str], str | None]) -> None:
    """Say again the filings whose worker died between their journey's save and the end of what tells of them.

    The index and the acquisitions are owed by a record of their own; the person's notice and Plex's refresh are not.
    Said under the correlation id of the dispatch that was cut: a notice that was sent is not sent again.

    Args:
        data_dir: The environment's data directory.
        event_bus: The bus the notices and Plex listen to.
        filed_in: The library folder a journey saved, by its id; ``None`` when it saved none.
    """
    from personalscraper.dispatch import media_ref_from_nfo  # noqa: PLC0415 — only a cut one is read again
    from personalscraper.dispatch.events import ItemDispatched  # noqa: PLC0415 — idem

    for commit in _untold_filings(data_dir, filed_in):
        facts = commit.facts
        again: Literal["merged", "replaced"] = "merged" if facts["is_show"] else "replaced"
        log.warning("dispatch.filing_told_again", item=commit.source.name, destination=str(commit.dest))
        assert commit.journey is not None  # a commit of no journey is never told again
        with filing_for_journey(commit.journey):
            event_bus.emit(
                ItemDispatched(
                    source="dispatch.tv" if facts["is_show"] else "dispatch.movie",
                    correlation_id=commit.correlation_id,
                    item=commit.source.name,
                    target_disk=commit.dest.parent.parent,
                    category_id=facts["category"],
                    action="moved" if facts["action"] == "moved" else again,
                    target_path=commit.dest,
                    media_ref=media_ref_from_nfo(commit.media_type, commit.dest),
                    adds_media=facts["adds_media"],
                    episodes=tuple((season, episode) for season, episode in facts["arriving"]),
                )
            )


@contextmanager
def filing_for_journey(journey: str) -> Iterator[None]:
    """Name the journey the filings of the block are for.

    Args:
        journey: Its id.

    Yields:
        Once, the name in place.
    """
    token = _JOURNEY.set(journey)
    try:
        yield
    finally:
        _JOURNEY.reset(token)


def journey_filed_for() -> str | None:
    """Name the journey the filing under way is for.

    Returns:
        Its id; ``None`` outside :func:`filing_for_journey`, as a pass over the whole staging files.
    """
    return _JOURNEY.get()


@contextmanager
def following_commit(data_dir: object) -> Iterator[Filing]:
    """Keep the record of the one filing of the block.

    Args:
        data_dir: The environment's data directory; anything but a path (a preview, a test's stand-in) keeps none.

    Yields:
        The filing. Its record stays, for the next dispatch to settle, unless :meth:`Filing.forget` removed it.
    """
    filing = Filing(data_dir if isinstance(data_dir, Path) else None, _JOURNEY.get())
    token = _FILING.set(filing)
    try:
        yield filing
    finally:
        _FILING.reset(token)
        filing.close()


def current_filing() -> Filing:
    """The filing being dispatched.

    Returns:
        It; one that keeps no record outside :func:`following_commit`.
    """
    return _FILING.get() or Filing(None, None)


def _take(record: Path, *, create: bool) -> int | None:
    """Lock a record, without waiting.

    Args:
        record: Its file.
        create: Whether to create one that does not exist.

    Returns:
        Its descriptor, locked; ``None`` when a living worker holds it, or when it is gone.

    Raises:
        OSError: It cannot be opened.
    """
    while True:
        try:
            fd = os.open(record, os.O_RDWR | os.O_CLOEXEC | (os.O_CREAT if create else 0), 0o644)
        except FileNotFoundError:
            return None
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if os.path.samestat(os.fstat(fd), os.stat(record)):
                return fd
        except BlockingIOError:
            os.close(fd)
            return None
        except FileNotFoundError:
            pass  # removed by its holder between the opening and the lock
        os.close(fd)


def _drop(fd: int, record: Path) -> None:
    """Remove a record, then let go of it.

    Args:
        fd: Its descriptor, locked.
        record: Its file.
    """
    try:
        record.unlink(missing_ok=True)
    except OSError:
        log.warning("filing_record_left", record=str(record), exc_info=True)
    finally:
        os.close(fd)


def _end(fd: int, record: Path) -> None:
    """Let go of the record of a filing saved and told: removed, or left to whoever comes next when its disk went.

    A disk lost once the renames were done leaves the former files beside the new ones, and the record is what proves
    them replaced: without it the show's next merge is refused.

    Args:
        fd: Its descriptor, locked.
        record: Its file.
    """
    try:
        commit = Commit.read(os.pread(fd, os.fstat(fd).st_size, 0))
        if commit is None or (_disk_there(commit) and not _left_beside(commit)):
            _drop(fd, record)
            return
        os.pwrite(fd, _TOLD, os.fstat(fd).st_size)
        os.fsync(fd)
        log.warning("cut_filing_to_tidy", folder=str(commit.dest))
    except OSError:
        log.warning("filing_record_left", record=str(record), exc_info=True)
    os.close(fd)


def _left_beside(commit: Commit) -> bool:
    """Whether the former files of a commit, or its stage, are still on its disk.

    Args:
        commit: The commit, its disk mounted.

    Returns:
        Whether they are.
    """
    return any(one is not None and one.exists() for one in (commit.parked, commit.stage))


def _records(data_dir: Path) -> list[tuple[Path, Commit]]:
    """Read every record, whoever holds it.

    Args:
        data_dir: The environment's data directory.

    Returns:
        Each file with its commit; one that cannot be read is left out.
    """
    found = []
    for record in sorted((data_dir / _SUBDIR).glob("*.json")):
        with suppress(OSError):
            commit = Commit.read(record.read_bytes())
            if commit is not None:
                found.append((record, commit))
    return found


def _is_of(commit: Commit, source: Path, journey: str | None) -> bool:
    """Whether a commit is of this staged medium, by this journey.

    Args:
        commit: The commit.
        source: The staged medium.
        journey: The journey that files; ``None`` for the batch.

    Returns:
        Whether it is.
    """
    return commit.source == source and commit.journey == journey and not commit.told


def _still_of(commit: Commit) -> bool:
    """Whether the staging holds nothing of the commit's names but the files it was copied from.

    Args:
        commit: The commit.

    Returns:
        ``False`` when a file of the staging took one of their places since. For the batch, which files the whole
        folder, also when it holds another video.
    """
    known = {tuple(facts) for facts in commit.origin.values()}
    for rel, facts in facts_of(commit.source).items():
        if not is_video(rel) or is_unplaced(Path(rel), commit.leave) or tuple(facts) in known:
            continue
        if commit.journey is None or rel in commit.origin:
            return False
    return True


def cut_filing_of(
    data_dir: Path,
    source: Path,
    journey: str,
    precedence_of: Callable[[str], FilingPrecedencePort | None] = lambda _media_type: None,
) -> Commit | None:
    """The commit a cut left of a journey's medium, settled: the medium is in the library.

    Asked before the staged folder is read: the cut may have come while it was being removed.

    Args:
        data_dir: The environment's data directory.
        source: The staged medium.
        journey: The journey.
        precedence_of: Gives the last chosen wins, bound to the journey's release, by media type.

    Returns:
        The commit; ``None`` when the medium is still to file.

    Raises:
        DiskAway: Its disk is not mounted.
        CutFilingWaits: Another worker has it, or its disk answers errors: nothing may be said of the medium.
    """
    found = _own_filing(data_dir, source, journey, precedence_of)
    if found is None:
        return None
    fd, _record, commit = found
    os.close(fd)
    return commit


def _own_filing(
    data_dir: Path,
    source: Path,
    journey: str | None,
    precedence_of: Callable[[str], FilingPrecedencePort | None],
) -> tuple[int, Path, Commit] | None:
    """Settle every cut filing, then hold the record of the one of this very medium by this very journey.

    A record that does not say the medium filed goes: other files stand in the staging under its names (another
    release), or the library holds its videos no more. The staged copy, if there is one, is then filed again.

    Args:
        data_dir: The environment's data directory.
        source: The staged medium.
        journey: The journey that files; ``None`` for the batch.
        precedence_of: Gives the last chosen wins, by media type.

    Returns:
        The record's descriptor, its file and the commit; ``None`` when the medium is still to file.

    Raises:
        DiskAway: Its disk is not mounted.
        CutFilingWaits: It cannot be brought to its end, or read, yet.
    """
    settle_cut_filings(data_dir, waiting_for=(source, journey))
    for record, commit in _records(data_dir):
        if not _is_of(commit, source, journey):
            continue
        if not _disk_there(commit):
            raise DiskAway(commit.dest)
        fd = _take(record, create=False) if commit.settled else None
        if fd is None:
            if not record.exists():
                continue  # brought to its end meanwhile: nothing had begun
            raise CutFilingWaits(commit.dest)
        try:
            filed = _still_of(commit) and is_filed(commit, precedence_of(commit.media_type))
            if not filed and not _disk_there(commit):
                raise DiskAway(commit.dest)
        except OSError as exc:
            os.close(fd)
            raise CutFilingWaits(commit.dest, f"its disk answers errors ({exc})") from exc
        except BaseException:
            os.close(fd)
            raise
        if filed:
            return fd, record, commit
        log.warning("cut_filing_to_file_again", item=source.name, folder=str(commit.dest))
        _drop(fd, record)
    return None


def is_filed(commit: Commit, precedence: FilingPrecedencePort | None) -> bool:
    """Whether the library holds, whole, every video a settled commit put in it.

    One that a release chosen later replaced since is not missing: that release has its place.

    Args:
        commit: The commit, its disk mounted.
        precedence: The last chosen wins, bound to its release; ``None`` when nothing is known of the others.

    Returns:
        Whether it does.

    Raises:
        OSError: The disk cannot say.
    """

    def replaced(rel: str) -> bool:
        """Whether a later choice holds the place of a video, or of every episode of it."""
        if precedence is None:
            return False
        if commit.media_type == "movie":
            return precedence.held_by(None, None) is not None
        episodes = covered_episodes(Path(rel).name)
        return bool(episodes) and all(precedence.held_by(*one) is not None for one in episodes or ())

    return all(
        size_of(commit.dest / rel) == size or replaced(rel) for rel, size in commit.files.items() if is_video(rel)
    )


def is_to_take_up(data_dir: Path, journey: str) -> bool:
    """Whether a journey's own dispatch put its medium in the library, or began to, and was cut before it was saved.

    Args:
        data_dir: The environment's data directory.
        journey: The journey, which did not save its filed folder.

    Returns:
        Whether it is.
    """
    return any(commit.journey == journey and not commit.told for _record, commit in _records(data_dir))


def held_by_commits(data_dir: object) -> frozenset[str]:
    """The folders of the disks that belong to a commit not over: nothing else may move or remove them.

    Args:
        data_dir: The environment's data directory; anything but a path (a test's stand-in) holds none.

    Returns:
        Their library folders, stages and parked films, their accents composed (:func:`spelled`).
    """
    if not isinstance(data_dir, Path):
        return frozenset()
    waiting = [commit for _record, commit in _records(data_dir) if not commit.settled]
    return frozenset(
        spelled(str(path)) for one in waiting for path in (one.dest, one.stage, one.parked) if path is not None
    )


def _disk_there(commit: Commit) -> bool:
    """Whether the disk a commit was made on is mounted.

    Args:
        commit: The commit.

    Returns:
        Whether it is.
    """
    root = commit.dest.parent.parent
    return is_mounted(str(root)) and root.is_dir()


def settle_cut_filings(data_dir: Path, *, waiting_for: tuple[Path, str | None] | None = None) -> None:
    """Bring to their end the commits whose worker died, their library side alone.

    The staged files are left to the journey that brought them: another one may be reading them.

    Args:
        data_dir: The environment's data directory.
        waiting_for: The staged medium and the journey whose commit is waited for when its library folder is held;
            any other is then left to the next pass.
    """
    for record, _said in _records(data_dir):
        try:
            fd = _take(record, create=False)
        except OSError:
            log.warning("filing_record_unread", record=str(record), exc_info=True)
            continue
        if fd is None:
            continue  # its worker lives
        try:
            commit = Commit.read(os.pread(fd, os.fstat(fd).st_size, 0))
            if commit is None:
                # Cut while it was written: nothing was renamed.
                log.info("filing_record_unfinished", record=str(record))
                record.unlink(missing_ok=True)
            elif commit.settled:
                # A journey's stays until it comes, however late. The batch has nobody to tell once its folder is gone.
                if commit.journey is None and commit.at < time.time() - _KEPT_S and not commit.source.exists():
                    log.warning("cut_filing_never_told", item=commit.source.name, folder=str(commit.dest))
                    record.unlink(missing_ok=True)
            elif _disk_there(commit):
                wait = float("inf") if waiting_for is not None and _is_of(commit, *waiting_for) else 0.0
                with library_folder_lock(commit.dest, data_dir, timeout=wait):
                    _settle(commit, fd, record)
        except (OSError, SqliteLockError) as exc:  # its folder is held, or the disk answers errors
            log.warning("cut_filing_waits", folder=str(record), error=str(exc))
        except Exception:  # never the end of the dispatch that came by
            log.error("cut_filing_not_settled", record=str(record), exc_info=True)
        finally:
            os.close(fd)


def _settle(commit: Commit, fd: int, record: Path) -> None:
    """Bring one commit to its end, its folder held.

    Args:
        commit: The commit.
        fd: Its record's descriptor.
        record: Its record's file.

    Raises:
        OSError: The disk refused: the record stays, for the next pass.
    """
    from personalscraper.dispatch import _movie, _tv, dispatcher  # noqa: PLC0415 — they write the records
    from personalscraper.dispatch.copy_hold import forget_copy_into  # noqa: PLC0415 — idem

    finish: dict[str, Callable[[Commit], None]] = {
        "new": dispatcher.finish_new,
        "replace": _movie.finish_replace,
        "merge": _tv.finish_merge,
    }
    said = {"kind": commit.kind, "folder": str(commit.dest)}
    try:
        try:
            finish[commit.kind](commit)
        except (NotBegun, NotProven) as exc:
            if not _disk_there(commit):  # gone meanwhile: what is missing on it proves nothing
                raise OSError(errno.ENXIO, "the disk went", str(commit.dest)) from exc
            raise
    except NotBegun:
        log.info("cut_filing_not_begun", **said)
        record.unlink(missing_ok=True)
        return
    except NotProven as exc:
        # Nothing removed: the library keeps its backup, which the next filing of this medium says.
        log.error("cut_filing_not_proven", missing=str(exc), **said)
        record.unlink(missing_ok=True)
        return
    forget_copy_into(commit.stage)
    aside = commit.facts.get("aside")
    if aside is not None:
        with suppress(OSError):
            # The show is filed without them: the episodes set aside never go back into it.
            (Path(aside) / NOT_MERGED_MARK).unlink()
    log.warning("cut_filing_finished", **said)
    if commit.told:
        record.unlink(missing_ok=True)
        return
    os.pwrite(fd, _SETTLED, os.fstat(fd).st_size)
    os.fsync(fd)


def remove_origin(commit: Commit) -> None:
    """Remove from the staging the files a filed medium was copied from, each proven to be still the same.

    A file that changed since, or that came since, stays with its folders. No error is raised, the medium being filed.

    Args:
        commit: The commit, settled.
    """
    from personalscraper.dispatch._transfer import force_rmtree  # noqa: PLC0415 — it is below this module

    source = commit.source
    there = facts_of(source)
    others = [rel for rel, facts in there.items() if commit.origin.get(rel) != facts and not _is_junk(Path(rel).name)]
    try:
        if not source.is_dir():
            return
        if not others and not commit.leave:
            force_rmtree(source)
            return
    except OSError as exc:
        log.warning("cut_filing_source_left", path=str(source), error=str(exc))
        return
    for rel, facts in there.items():
        path = source / rel
        # The files at the root of a show that stays say whose it is.
        names_it = len(Path(rel).parts) == 1 and not is_video(rel)
        if commit.origin.get(rel) != facts or is_unplaced(Path(rel), commit.leave) or names_it:
            continue
        with suppress(OSError):
            path.unlink()
    for folder, _dirs, _files in os.walk(source, topdown=False):
        if Path(folder) != source and not is_unplaced(Path(folder).relative_to(source), commit.leave):
            with suppress(OSError):  # it still holds something
                os.rmdir(folder)
