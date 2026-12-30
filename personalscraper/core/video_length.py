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
from enum import StrEnum
from pathlib import Path
from typing import BinaryIO, Final

from personalscraper.logger import get_logger

__all__ = [
    "ARRIVAL_BLOCKS",
    "LIBRARY_BLOCKS",
    "Damage",
    "damage_of",
    "each_length_read_once",
    "empty_part",
    "played_minutes",
    "video_minutes",
]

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
#: What :func:`empty_part` reads: one small block every megabyte, so that no missing piece of a torrent lies between
#: two of them, up to so many. An arrival lies on the staging's fast disk; a library disk is read more lightly.
_STEP_BYTES: Final = 1024 * 1024
_BLOCK_BYTES: Final = 4096
ARRIVAL_BLOCKS: Final = 8192
LIBRARY_BLOCKS: Final = 200
#: A run of zeros this long is a part that never came, as is this share of the blocks being zeros.
_HOLE_BYTES: Final = 512 * 1024
_ZERO_SHARE: Final = 0.01

#: By how much the last subtitle may outlast the pictures of a whole file, both at once: 85 seconds and 0.945 of the
#: length, 2 seconds and 0.942, on the two whole files met. Beyond it, a file is cut: a doubt only asks a person.
_OUTLASTED_SECONDS: Final = 90
_OUTLASTED_SHARE: Final = 0.94

#: How long a Matroska may take to be gone through from end to end, and what its reader says where the file is damaged.
_THROUGH_SECONDS: Final = 900
_DAMAGE_WORDS: Final = (
    "File ended prematurely",
    "invalid as first byte of an EBML number",
    "exceeds containing master element",
    "indicated by an EBML number's first byte",
)

#: What was answered of each file, as it was then, while one filing runs; ``None`` outside of one.
_ANSWERS: ContextVar[dict[tuple[object, ...], str | None] | None] = ContextVar("video_length_answers", default=None)


class Damage(StrEnum):
    """What is wrong with a video, or that nothing could tell."""

    NO_VIDEO = "no_video"
    EMPTY_PART = "empty_part"
    CUT = "cut"
    BROKEN = "broken"
    UNREAD = "unread"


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


def empty_part(video: Path, *, blocks: int = ARRIVAL_BLOCKS) -> bool | None:
    """Whether a part of a video is nothing but zeros: a download copied before all of it had come.

    Args:
        video: The file.
        blocks: How many blocks are read at most: :data:`LIBRARY_BLOCKS` for a file on a library disk.

    Returns:
        Whether one is; ``None`` when the file could not be read, which is never taken for a fact about it.
    """
    answers = _ANSWERS.get()
    try:
        now = video.stat()
        key = (video, now.st_size, now.st_mtime_ns, "empty part", blocks)
        if answers is not None and key in answers:
            return answers[key] == "yes"
        with video.open("rb", buffering=0) as read:
            empty = _holds_zeros(read, now.st_size, blocks)
    except OSError as exc:
        log.warning("video_parts_unread", path=str(video), error=str(exc))
        return None
    if empty:
        log.warning("video_part_empty", path=str(video))
    if answers is not None:
        answers[key] = "yes" if empty else "no"
    return empty


def _holds_zeros(read: BinaryIO, size: int, most: int) -> bool:
    """Read small blocks spread over a file, its two ends left out, and tell a part that never came.

    Args:
        read: The file, open.
        size: Its size.
        most: How many blocks at most.

    Returns:
        Whether one of them lies in a long run of zeros, or many are zeros; a file under one step holds none.

    Raises:
        OSError: It could not be read.
    """
    count = min(most, size // _STEP_BYTES)
    zeros = 0
    for number in range(count):
        at = int(size * (number + 0.5) / count)
        read.seek(at)
        if read.read(_BLOCK_BYTES).strip(b"\0"):
            continue
        zeros += 1
        start = max(0, at - _HOLE_BYTES)
        read.seek(start)
        before, after = read.read(at - start), read.read(_HOLE_BYTES)
        if len(before) - len(before.rstrip(b"\0")) + len(after) - len(after.lstrip(b"\0")) >= _HOLE_BYTES:
            return True
    return zeros >= max(2, _ZERO_SHARE * count)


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
    whole = _reaches_its_end(video, minutes) if minutes else True
    return None if whole is None else minutes if whole else 0.0


def damage_of(video: Path, *, thorough: bool = False) -> Damage | None:
    """Say what is wrong with a video of the library, read lightly: its disk may be playing another.

    Args:
        video: The file.
        thorough: Go through a Matroska from end to end too, up to half a minute: something already says it is damaged.

    Returns:
        It; ``None`` when nothing is.
    """
    minutes = video_minutes(video)
    if minutes == 0:
        return Damage.NO_VIDEO
    empty = empty_part(video, blocks=LIBRARY_BLOCKS)
    if empty:  # said first: the end of such a file may take a minute to find
        return Damage.EMPTY_PART
    whole = _reaches_its_end(video, minutes) if minutes else None
    if whole is False:
        return Damage.CUT
    if empty is None or whole is None:
        return Damage.UNREAD
    broken = thorough and video.suffix.lower() in (".mkv", ".webm") and _breaks_on_its_way(video)
    return Damage.UNREAD if broken is None else Damage.BROKEN if broken else None


def _breaks_on_its_way(video: Path) -> bool | None:
    """Go through a Matroska from end to end, and tell whether its reader lost its way in it.

    Args:
        video: The file.

    Returns:
        Whether it did; ``None`` when nothing could tell.
    """
    asked = ("-count_packets", "-select_streams", "v:0", "-show_entries", "stream=nb_read_packets")
    try:
        done = subprocess.run(
            ["ffprobe", "-v", "error", *asked, "-of", "csv=p=0", str(video)],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=_THROUGH_SECONDS,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("video_length_unread", path=str(video), error=str(exc))
        return None
    if any(words in done.stderr for words in _DAMAGE_WORDS):
        return True
    return False if done.returncode == 0 else None


def _reaches_its_end(video: Path, minutes: float) -> bool | None:
    """Tell whether a video's last picture lies at the end it announces.

    Args:
        video: The file.
        minutes: The length it announces.

    Returns:
        Whether it does, always for a container that announces what it holds; ``None`` when nothing could tell.
    """
    if video.suffix.lower() not in _PROMISING:
        return True
    seconds = minutes * 60
    tail = ("-read_intervals", f"{max(0.0, seconds - _TAIL_SECONDS):.0f}%")
    answer = _answer(video, "-select_streams", "v:0", *tail, "-show_entries", "packet=pts_time,dts_time")
    if answer is None:
        return None
    last = max(_numbers(answer), default=0.0)
    if last >= _WHOLE_SHARE * seconds:
        return True
    if last < max(_OUTLASTED_SHARE * seconds, seconds - _OUTLASTED_SECONDS):
        return _said_cut(video, seconds, last)
    # A subtitle shown past the last picture makes the length announced longer than the film. It is still there, at
    # that end, and a cut file holds nothing there; the sound must stop with the pictures.
    others = _answer(video, *tail, "-show_entries", "packet=codec_type,pts_time,duration_time")
    if others is None:
        return None
    ends = {"audio": 0.0, "subtitle": 0.0}
    for line in others.splitlines():
        kind, _, times = line.partition(",")
        if kind in ends:
            ends[kind] = max(ends[kind], sum(_numbers(times)))
    if ends["subtitle"] >= _WHOLE_SHARE * seconds and ends["audio"] <= last + (1 - _WHOLE_SHARE) * seconds:
        return True
    return _said_cut(video, seconds, last)


def _said_cut(video: Path, seconds: float, last: float) -> bool:
    """Log a video that stops before its end.

    Args:
        video: The file.
        seconds: The length it announces.
        last: Where its pictures stop.

    Returns:
        ``False``: it does not reach its end.
    """
    log.warning("video_cut_off", path=str(video), minutes=round(seconds / 60, 1), ends_at=round(last / 60, 1))
    return False
