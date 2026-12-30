"""How long a video is, read from its own file.

A HEADER IS A PROMISE. A Matroska or MP4 file cut at a tenth still announces its whole length, so a file about to take
another's place is also read near the end it announces (:func:`played_minutes`): its last picture must lie there. Read
on some 1,100 whole files of the library, the last picture lies at 0.975 of the announced length or later, in 0.1 to
0.7 second each; the same files cut at 10, 50, 80 % end at the cut, or show nothing there. The other containers need
no second read: the length ffprobe gives of an AVI, an MPEG or a TS is already that of what the file holds.
"""

from __future__ import annotations

import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Final

from personalscraper.logger import get_logger

__all__ = ["each_length_read_once", "empty_part", "played_minutes", "video_minutes"]

log = get_logger("video_length")

#: A header read, on a disk that may have to spin up.
_TIMEOUT_SECONDS: Final = 30
#: What ffprobe says of a file that is no readable video. Any other failure is the tool's or the disk's.
_BROKEN_WORDS: Final = ("Invalid data found", "moov atom not found", "End of file", "EBML header parsing failed")
#: The containers whose header announces a length whatever the file still holds.
_PROMISING: Final = frozenset({".mkv", ".webm", ".mp4", ".m4v", ".mov"})
#: How long before its announced end a file is read, and the share of its length its last picture must reach.
_TAIL_SECONDS: Final = 30
_WHOLE_SHARE: Final = 0.95
#: The blocks read over a file, and how many of zeros say a part of it never came (:func:`empty_part`).
_BLOCKS: Final = 48
_BLOCK_BYTES: Final = 4096
_ZERO_LEAST: Final = 2
#: Under this size a file is not read by blocks: they would overlap.
_SIZE_LEAST: Final = 1024 * 1024

#: What was answered of each file, as it was then, while one filing runs; ``None`` outside of one.
_ANSWERS: ContextVar[dict[tuple[object, ...], str | None] | None] = ContextVar("video_length_answers", default=None)


@contextmanager
def each_length_read_once() -> Iterator[None]:
    """Give one and the same answer of a file to every step that asks its length inside this context.

    A filing judges what arrives, asks the seeding, writes the journal and removes, each from the lengths. A disk that
    fails one read and answers the next would have a file removed that no step before had judged. A failure is kept too;
    a file written since is read again. Entered again inside itself, the answers are the first one's.

    Yields:
        Nothing.
    """
    if _ANSWERS.get() is not None:
        yield
        return
    token = _ANSWERS.set({})
    try:
        yield
    finally:
        _ANSWERS.reset(token)


def _answer(video: Path, *question: str) -> str | None:
    """Ask ffprobe one thing of a video, once inside :func:`each_length_read_once`.

    Args:
        video: The file.
        question: What is asked.

    Returns:
        As :func:`_ask`.
    """
    answers = _ANSWERS.get()
    if answers is None:
        return _ask(video, *question)
    try:
        now = video.stat()
    except OSError:
        return _ask(video, *question)
    key = (video, now.st_size, now.st_mtime_ns, question)
    if key not in answers:
        answers[key] = _ask(video, *question)
    return answers[key]


def _ask(video: Path, *question: str) -> str | None:
    """Ask ffprobe one thing of a video.

    Args:
        video: The file.
        question: What is asked.

    Returns:
        Its answer, empty for a file that is no readable video; ``None`` when nothing could tell: no ffprobe, too
        slow, a disk that does not answer.
    """
    try:
        done = subprocess.run(
            ["ffprobe", "-v", "error", *question, "-of", "csv=p=0", str(video)],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("video_length_unread", path=str(video), error=str(exc))
        return None
    if done.returncode == 0:
        return done.stdout
    log.warning("video_length_unread", path=str(video), error=done.stderr.strip()[-200:])
    return "" if any(words in done.stderr for words in _BROKEN_WORDS) else None


def _numbers(answer: str) -> list[float]:
    """The numbers of an answer.

    Args:
        answer: It.

    Returns:
        Them, what is no number left out (« N/A »).
    """
    found = []
    for one in answer.replace(",", "\n").split():
        try:
            found.append(float(one))
        except ValueError:
            continue
    return found


def video_minutes(video: Path) -> float | None:
    """Read the length a video announces.

    Args:
        video: The file.

    Returns:
        Its minutes; 0 when the file cannot be read as a video; ``None`` when nothing could tell, which is never taken
        for a fact about the file.
    """
    answer = _answer(video, "-show_entries", "format=duration")
    if not answer:
        return None if answer is None else 0.0
    return max(_numbers(answer), default=0.0) / 60 or None


def empty_part(video: Path) -> bool | None:
    """Whether a part of a video is nothing but zeros: a download copied before all of it had come.

    Args:
        video: The file.

    Returns:
        Whether one is; ``None`` when the file could not be read, which is never taken for a fact about it.
    """
    answers = _ANSWERS.get()
    try:
        now = video.stat()
        key = (video, now.st_size, now.st_mtime_ns, "empty part")
        if answers is not None and key in answers:
            return answers[key] == "yes"
        zeros = _zero_blocks(video, now.st_size)
    except OSError as exc:
        log.warning("video_parts_unread", path=str(video), error=str(exc))
        return None
    if zeros >= _ZERO_LEAST:
        log.warning("video_part_empty", path=str(video), zeros=zeros, read=_BLOCKS)
    if answers is not None:
        answers[key] = "yes" if zeros >= _ZERO_LEAST else "no"
    return zeros >= _ZERO_LEAST


def _zero_blocks(video: Path, size: int) -> int:
    """Read blocks spread over a file, its two ends left out, and count those that hold only zeros.

    Args:
        video: The file.
        size: Its size.

    Returns:
        How many; none for a file too small to be read by blocks.

    Raises:
        OSError: It could not be read.
    """
    if size < _SIZE_LEAST:
        return 0
    zeros = 0
    with video.open("rb", buffering=0) as read:
        for number in range(_BLOCKS):
            read.seek(int(size * (number + 0.5) / _BLOCKS))
            block = read.read(_BLOCK_BYTES)
            zeros += bool(block) and not block.strip(b"\0")
    return zeros


def played_minutes(video: Path) -> float | None:
    """Read the length of a video about to take another's place, and that it goes to the end it announces.

    Args:
        video: The file.

    Returns:
        As :func:`video_minutes`; 0 too when it stops before its end, or a part of it is empty.
    """
    minutes = video_minutes(video)
    if minutes and empty_part(video):
        return 0.0
    if not minutes or video.suffix.lower() not in _PROMISING:
        return minutes
    seconds = minutes * 60
    answer = _answer(
        video,
        *("-select_streams", "v:0", "-read_intervals", f"{max(0.0, seconds - _TAIL_SECONDS):.0f}%"),
        *("-show_entries", "packet=pts_time,dts_time"),
    )
    if answer is None:
        return None
    last = max(_numbers(answer), default=0.0)
    if last >= _WHOLE_SHARE * seconds:
        return minutes
    log.warning("video_cut_off", path=str(video), minutes=round(minutes, 1), ends_at=round(last / 60, 1))
    return 0.0
