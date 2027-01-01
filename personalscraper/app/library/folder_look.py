"""``FolderLook``: what a medium's folder lacks, read without a sheet waiting for it.

Judging the images of a show opens each of them, one an episode, and a disk takes some seventy milliseconds to give one:
« Les Simpson » kept its sheet waiting forty-four seconds, and again at each opening, as no sheet remembered what it had
judged (the pass does, :class:`~personalscraper.app.owed.image_marks.ImageMarks`, and on its first day it has none). The
folder is read on a thread of its own: a sheet waits :data:`LOOK_WAIT_S` for it, then opens without and says so. What
was judged is remembered, so an image is opened once.

A SHEET IS TOLD ONLY WHAT A READING BEGUN AFTER ITS OWN REQUEST FOUND. Whatever was written before the request is then
on the disk before the reading looks, whoever wrote it and wherever: no date of a folder, nor any notice of a write, is
relied on. The long first reading so answers nobody who came after it began. It leaves its judgements, each checked
against its file's size and date, and the reading after it only lists the folder: that one, a sheet asked again waits
for.
"""

from __future__ import annotations

import threading
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable, Sequence
from contextvars import copy_context
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final, Literal, Protocol

from personalscraper.app.library.lacks import folder_lacks
from personalscraper.app.library.listing import resolve_media_folder
from personalscraper.core.completeness import MediaType, media_completeness
from personalscraper.core.image_file import ImageState
from personalscraper.logger import get_logger
from personalscraper.nfo_utils import read_nfo_root
from personalscraper.reports.reasons import StepReason

__all__ = ["LOOK_WAIT_S", "FolderLook", "ImageJudge"]

log = get_logger("app.library.folder_look")

#: How long a sheet waits for its folder, seconds; past it the sheet opens and what the folder lacks follows.
LOOK_WAIT_S: Final[float] = 0.5
#: How long a sheet waits once the images were judged, seconds: what is left is to list the folder. Its page is drawn.
_AGAIN_WAIT_S: Final[float] = 10.0
#: How long a reading may judge no image before its folder is said unread, seconds.
_STUCK_AFTER_S: Final[float] = 120.0
#: How many threads a disk may hold for one folder, given up, before no other is begun.
_STUCK_MAX: Final = 3
#: How many readings may end too late for every sheet before the folder is said unread.
_IN_VAIN_MAX: Final = 3
#: How long a folder's judge is kept once no sheet asks, seconds.
_KEPT_S: Final[float] = 60.0

_Key = tuple[tuple[tuple[str, str], ...], Literal["movie", "show"]]


@dataclass(frozen=True, slots=True)
class Looked:
    """What the reading of a medium's folder found.

    Attributes:
        lacks: What it lacks; ``None`` when no folder could be read.
        trailer: Whether it holds a trailer file.
        trailer_url: The address that file came from, as the medium's NFO records it, or ``None``.
    """

    lacks: tuple[StepReason, ...] | None
    trailer: bool
    trailer_url: str | None = None


_UNREAD: Final = Looked(None, False)


def folder_trailer(mounted: Sequence[tuple[str, str]], kind: Literal["movie", "show"]) -> bool:
    """Whether one of a medium's media folders holds a trailer file, by the placement rule.

    The folder is resolved inside its disk (:func:`resolve_media_folder`); the trailer is
    the one :func:`media_completeness` reads, the sole owner of the on-disk trailer rule.

    Args:
        mounted: The medium's media folders, ``(mount path, folder)``, on mounted disks.
        kind: ``"movie"`` or ``"show"``.

    Returns:
        True when a folder holds one; False when none does or none can be read.
    """
    media_type: MediaType = "tvshow" if kind == "show" else "movie"
    for mount_path, folder in mounted:
        resolved = resolve_media_folder(mount_path, folder)
        if resolved is None:
            continue
        try:
            if media_completeness(resolved[1], media_type).has_trailer:
                return True
        except (OSError, RuntimeError):
            # A disk gone between the index and the read says nothing: the next folder may.
            continue
    return False


def recorded_trailer(mounted: Sequence[tuple[str, str]], kind: Literal["movie", "show"]) -> str | None:
    """The address of the trailer filed with a medium, which the trailers step writes into its NFO.

    Args:
        mounted: The medium's media folders, ``(mount path, folder)``, on mounted disks.
        kind: ``"movie"`` or ``"show"``.

    Returns:
        The address, or ``None`` when no NFO names one or none can be read.
    """
    for mount_path, folder in mounted:
        resolved = resolve_media_folder(mount_path, folder)
        if resolved is None:
            continue
        try:
            sheets = [resolved[1] / "tvshow.nfo"] if kind == "show" else sorted(resolved[1].glob("[!.]*.nfo"))
        except OSError:
            continue
        for sheet in sheets:
            try:
                address = (read_nfo_root(sheet).findtext("trailer") or "").strip()
            except (ET.ParseError, OSError):
                continue
            if address:
                return address
    return None


class ImageJudge(Protocol):
    """What judges a folder's images, one reading after the other, and remembers them.

    A judgement is given again only for a file whose size and date did not move.
    """

    def state(self, path: Path) -> ImageState:
        """Judge what is at an image's place.

        Args:
            path: The place.

        Returns:
            Its state.
        """
        ...

    def keep(self) -> None:
        """Remember what was judged."""
        ...


@dataclass(slots=True, eq=False)
class _Reading:
    """One reading of a folder, on its own thread.

    Attributes:
        number: Its place among the folder's readings.
        moved_at: When it began, or last had an image judged, on the monotonic clock.
        thread: What runs it.
        found: What it found, once ended.
        error: What it raised, once ended.
        ended: Whether it has.
    """

    number: int
    moved_at: float
    thread: threading.Thread | None = None
    found: Looked = _UNREAD
    error: Exception | None = None
    ended: bool = False


@dataclass(slots=True, eq=False)
class _Folder:
    """What is known of a folder some sheet asks for.

    Attributes:
        begun: How many readings were begun.
        running: The one under way; never two at once.
        last: The last one ended.
        in_vain: How many ended since a sheet was last answered.
        judge: What judged its images, kept from one reading to the next.
        stuck: The threads given up, which a disk may still hold.
        asking: How many sheets wait on it.
        left_at: When it was last asked for, on the monotonic clock.
    """

    begun: int = 0
    running: _Reading | None = None
    last: _Reading | None = None
    in_vain: int = 0
    judge: ImageJudge | None = None
    stuck: list[threading.Thread] = field(default_factory=list)
    asking: int = 0
    left_at: float = 0.0


class FolderLook:
    """The folders being read, one reading at a time for each whoever asks."""

    def __init__(
        self,
        judging: Callable[[], ImageJudge | None],
        *,
        wait_s: float = LOOK_WAIT_S,
        again_wait_s: float = _AGAIN_WAIT_S,
        stuck_after_s: float = _STUCK_AFTER_S,
    ) -> None:
        """Hold the judge; nothing is read yet.

        Args:
            judging: Gives what judges a folder's images; ``None`` reads each whole.
            wait_s: How long a sheet waits, seconds.
            again_wait_s: How long it waits once a reading has ended that answered nobody.
            stuck_after_s: How long a reading may stand still before it is given up.
        """
        self._judging = judging
        self._wait_s = wait_s
        self._again_wait_s = again_wait_s
        self._stuck_after_s = stuck_after_s
        self._changed = threading.Condition()
        self._folders: dict[_Key, _Folder] = {}

    def look(self, mounted: Sequence[tuple[str, str]], kind: Literal["movie", "show"]) -> Looked | None:
        """Say what a medium's folder holds and lacks, when it is known in time.

        Args:
            mounted: The medium's media folders, ``(mount path, folder)``, on mounted disks.
            kind: What it is.

        Returns:
            What a reading begun since this call found, nothing read when the disk does not answer; ``None`` while the
            folder is still being read.

        Raises:
            Exception: What the reading raised.
        """
        key: _Key = (tuple(mounted), kind)
        with self._changed:
            self._forget_the_left()
            folder = self._folders.setdefault(key, _Folder())
            folder.asking += 1
            try:
                return self._answer(key, folder)
            finally:
                folder.asking -= 1
                folder.left_at = time.monotonic()

    def _answer(self, key: _Key, folder: _Folder) -> Looked | None:
        """Wait for a reading begun since now, beginning it once none is under way. Called under the lock.

        Args:
            key: The folder.
            folder: What is known of it.

        Returns:
            What :meth:`look` answers.
        """
        before = folder.begun
        until = time.monotonic() + (self._again_wait_s if folder.in_vain else self._wait_s)
        while True:
            if folder.last is not None and folder.last.number > before:
                folder.in_vain = 0
                if folder.last.error is not None:
                    raise folder.last.error
                return folder.last.found
            now = time.monotonic()
            running = folder.running
            if running is not None and now - running.moved_at > self._stuck_after_s:
                log.warning("library.folder_reading_stuck", folder=key[0][0][1] if key[0] else None)
                if running.thread is not None:
                    folder.stuck.append(running.thread)
                # Its judge is left to it: it may still be at work.
                folder.running, folder.judge, folder.in_vain = None, None, 0
                self._changed.notify_all()
                return _UNREAD
            if running is None:
                if folder.in_vain >= _IN_VAIN_MAX:
                    folder.in_vain = 0
                    return _UNREAD
                if not self._begin(key, folder, now):
                    return _UNREAD
                continue
            if now >= until:
                return None
            self._changed.wait(until - now)

    def _begin(self, key: _Key, folder: _Folder, now: float) -> bool:
        """Begin a reading. Called under the lock, none being under way.

        Args:
            key: The folder.
            folder: What is known of it.
            now: The monotonic clock.

        Returns:
            Whether it began: not when too many are stuck on this folder, nor when no thread starts.
        """
        folder.stuck = [one for one in folder.stuck if one.is_alive()]
        if len(folder.stuck) >= _STUCK_MAX:
            return False
        reading = _Reading(folder.begun + 1, now)
        reading.thread = threading.Thread(
            target=copy_context().run, args=(self._read, key, folder, reading), name="folder-look", daemon=True
        )
        try:
            reading.thread.start()
        except RuntimeError as exc:
            log.warning("library.folder_reading_not_started", error=str(exc))
            return False
        folder.begun, folder.running = reading.number, reading
        return True

    def _read(self, key: _Key, folder: _Folder, reading: _Reading) -> None:
        """Read a folder, remember what was judged and tell the sheets that wait.

        Args:
            key: The folder.
            folder: What is known of it.
            reading: This reading.
        """
        mounted, kind = key
        judge = folder.judge
        try:
            if judge is None:
                judge = self._judging()
            lacks = folder_lacks(mounted, kind, _moving(judge, reading) if judge is not None else None)
            trailer = folder_trailer(mounted, kind)
            reading.found = Looked(lacks, trailer, recorded_trailer(mounted, kind) if trailer else None)
            if judge is not None:
                judge.keep()
        except Exception as exc:  # noqa: BLE001 — raised to the sheet that asked, which would wait for ever
            reading.error = exc
        with self._changed:
            reading.ended = True
            if folder.running is reading:
                folder.running, folder.last, folder.judge = None, reading, judge
                folder.in_vain += 1
            self._changed.notify_all()

    def _forget_the_left(self) -> None:
        """Let go of the folders no sheet asked for lately. Called under the lock."""
        now = time.monotonic()
        for key, folder in list(self._folders.items()):
            held = folder.asking or folder.running is not None or any(one.is_alive() for one in folder.stuck)
            if not held and now - folder.left_at > _KEPT_S:
                del self._folders[key]


def _moving(judge: ImageJudge, reading: _Reading) -> Callable[[Path], ImageState]:
    """Judge the images of a reading, each one judged showing that the disk answers.

    Args:
        judge: The judge.
        reading: The reading.

    Returns:
        The judge's rule.
    """

    def state(path: Path) -> ImageState:
        """Judge an image.

        Args:
            path: Its place.

        Returns:
            Its state.
        """
        found = judge.state(path)
        reading.moved_at = time.monotonic()
        return found

    return state
