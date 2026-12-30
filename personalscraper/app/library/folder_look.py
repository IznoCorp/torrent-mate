"""``FolderLook``: what a medium's folder lacks, read without a sheet waiting for it.

Judging the images of a show opens each of them, one an episode: from a disk that has not read them lately, « Les
Simpson » kept its sheet waiting forty-four seconds. The hourly pass remembers its judgements
(:class:`~personalscraper.app.owed.image_marks.ImageMarks`), and on its first day it has none. The folder is read on a
thread of its own: a sheet waits :data:`LOOK_WAIT_S` for it, then opens without and says so, and the next read finds the
answer. What was judged is remembered, so a folder is read whole once.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Sequence
from concurrent.futures import Future
from contextvars import copy_context
from pathlib import Path
from typing import Final, Literal, Protocol

from personalscraper.app.library.lacks import folder_lacks
from personalscraper.core.image_file import ImageState
from personalscraper.reports.reasons import StepReason

__all__ = ["LOOK_WAIT_S", "FolderLook", "ImageJudge"]

#: How long a sheet waits for its folder, seconds; past it the sheet opens and what the folder lacks follows.
LOOK_WAIT_S: Final[float] = 1.0
#: How long an answer nobody waited for is kept, seconds: the sheet asks again within a few.
_KEPT_S: Final[float] = 60.0

#: What a folder lacks; ``None`` when no folder could be read.
_Lacks = tuple[StepReason, ...] | None
_Folder = tuple[tuple[tuple[str, str], ...], Literal["movie", "show"]]


class ImageJudge(Protocol):
    """What judges the images of one reading, and remembers them."""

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


class FolderLook:
    """The folders being read, one reading a folder whoever asks."""

    def __init__(self, judging: Callable[[], ImageJudge | None], *, wait_s: float = LOOK_WAIT_S) -> None:
        """Hold the judge; nothing is read yet.

        Args:
            judging: Gives, a reading at a time, what judges its images; ``None`` reads each whole.
            wait_s: How long an answer is waited for, seconds.
        """
        self._judging = judging
        self._wait_s = wait_s
        self._lock = threading.Lock()
        self._looks: dict[_Folder, tuple[Future[_Lacks], list[float]]] = {}

    def lacks(self, mounted: Sequence[tuple[str, str]], kind: Literal["movie", "show"]) -> tuple[bool, _Lacks]:
        """Say what a medium's folder lacks, when it is known in time.

        Args:
            mounted: The medium's media folders, ``(mount path, folder)``, on mounted disks.
            kind: What it is.

        Returns:
            Whether the folder was read, and what it lacks (``None`` when it could not be); ``(False, None)`` while it
            is still being read.

        Raises:
            Exception: What the reading raised.
        """
        key: _Folder = (tuple(mounted), kind)
        with self._lock:
            now = time.monotonic()
            for old in [one for one, (_, ended) in self._looks.items() if ended and now - ended[0] > _KEPT_S]:
                del self._looks[old]
            look = self._looks.get(key)
            if look is None:
                look = self._looks[key] = (Future(), [])
                threading.Thread(
                    target=copy_context().run, args=(self._read, key, *look), name="folder-look", daemon=True
                ).start()
        try:
            found = look[0].result(timeout=self._wait_s)
        except TimeoutError:
            if not look[0].done():
                return False, None
            self._forget(key, look)
            raise
        except Exception:
            self._forget(key, look)
            raise
        # Told: the next sheet reads the folder as it is then.
        self._forget(key, look)
        return True, found

    def _forget(self, key: _Folder, look: tuple[Future[_Lacks], list[float]]) -> None:
        """Let go of a reading that was told.

        Args:
            key: The folder.
            look: The reading, which a newer one may have followed.
        """
        with self._lock:
            if self._looks.get(key) is look:
                del self._looks[key]

    def _read(self, key: _Folder, answer: Future[_Lacks], ended: list[float]) -> None:
        """Read a folder, remember what was judged and hand the answer over.

        Args:
            key: The folder.
            answer: What the sheets wait on.
            ended: Receives when it ended, on the monotonic clock.
        """
        mounted, kind = key
        try:
            judge = self._judging()
            found = folder_lacks(mounted, kind, judge.state if judge is not None else None)
            if judge is not None:
                judge.keep()
        except Exception as exc:  # noqa: BLE001 — raised to the sheet that asked, which would wait for ever
            ended.append(time.monotonic())
            answer.set_exception(exc)
            return
        ended.append(time.monotonic())
        answer.set_result(found)
