"""How long a video is, read from its own file.

A HEADER IS A PROMISE. A Matroska or MP4 file cut at a tenth still announces its whole length, so a file about to take
another's place is also read near the end it announces (:func:`played_minutes`): its last picture must lie there. Read
on some 1,100 whole files of the library, the last picture lies at 0.975 of the announced length or later, in 0.1 to
0.7 second each; the same files cut at 10, 50, 80 % end at the cut, or show nothing there. The other containers need
no second read: the length ffprobe gives of an AVI, an MPEG or a TS is already that of what the file holds.

THE LENGTH ANNOUNCED IS THAT OF THE LONGEST TRACK, and a dubbed sound may carry credits of its own past the last
picture. Of a file whose pictures stop before that end, two things are asked: whether bytes are missing, and what the
file says of its pictures alone (:func:`_ends_early`).
"""

from __future__ import annotations

import json
import re
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from enum import StrEnum
from pathlib import Path
from typing import Any, BinaryIO, Final

from personalscraper.logger import get_logger

__all__ = [
    "ARRIVAL_BLOCKS",
    "LIBRARY_BLOCKS",
    "NO_WORK_SECONDS",
    "Damage",
    "damage_of",
    "damage_of_arrival",
    "each_length_read_once",
    "empty_part",
    "end_is_read",
    "outlasted",
    "outlasted_short_of",
    "pictures_minutes",
    "played_minutes",
    "shows_less",
    "video_minutes",
]

log = get_logger("video_length")

#: A header read, on a disk that may have to spin up.
_TIMEOUT_SECONDS: Final = 30
#: What ffprobe says of a file that is no readable video. Any other failure is the tool's or the disk's.
_BROKEN_WORDS: Final = ("Invalid data found", "moov atom not found", "End of file", "EBML header parsing failed")
#: The containers whose header announces a length whatever the file still holds.
_MATROSKA: Final = frozenset({".mkv", ".webm"})
_PROMISING: Final = _MATROSKA | {".mp4", ".m4v", ".mov"}
#: How long before its announced end a file is read, and the share of its length its last picture must reach.
_TAIL_SECONDS: Final = 30
_WHOLE_SHARE: Final = 0.95
#: What :func:`empty_part` reads: one small block every megabyte, so that no missing piece of a torrent lies between
#: two of them, up to so many. An arrival lies on the staging's fast disk; a library disk is read more lightly.
_STEP_BYTES: Final = 1024 * 1024
_BLOCK_BYTES: Final = 4096
ARRIVAL_BLOCKS: Final = 8192
LIBRARY_BLOCKS: Final = 200
#: A run of zeros this long is a part that never came, as is this share of the blocks in shorter ones, each some whole
#: blocks of a torrent, a few zeros of the video beside: an MPEG-2 of constant rate is padded with runs of any length.
_HOLE_BYTES: Final = 512 * 1024
_TORRENT_BLOCK: Final = 16 * 1024
_BESIDE_BYTES: Final = 64
_ZERO_SHARE: Final = 0.01

#: Under this many seconds a file is no episode and no film. Of 20,900 videos of the library read whole, 29 were: what
#: is left of an episode, 0.2 to 9.8 seconds. The shortest sketch lasts 23. A special may be a jingle: not judged by it.
NO_WORK_SECONDS: Final = 20

#: By how much another track may outlast the pictures of a whole file, in seconds and in share of the length, both at
#: once. Read on the whole files of the library so made: 112 seconds and 0.949 at most where every sound does; 136
#: seconds and 0.900 where one sound of several ends with the pictures; 85 seconds and 0.942 where only words do.
_OUTLASTED: Final = (120, 0.94)
_OUTLASTED_BY_ONE: Final = (300, 0.89)
_OUTLASTED_BY_WORDS: Final = (90, 0.94)
#: Pictures that stop within this many seconds of another copy's stop where it does.
_PICTURES_SECONDS: Final = 10
#: Two tracks that end within this many seconds end together.
_TOGETHER_SECONDS: Final = 5
#: What a Matroska says of one of its tracks (« 00:22:52.038000000 »), written by its muxer.
_CLOCK_RE: Final = re.compile(r"^(\d+):(\d\d):(\d\d(?:\.\d+)?)$")
#: The identifiers that open a Matroska and its only segment.
_EBML_ID: Final = 0x1A45DFA3
_SEGMENT_ID: Final = 0x18538067

#: How long a Matroska may take to be gone through from end to end, and what its reader says where the file is damaged.
_THROUGH_SECONDS: Final = 900
#: What was found of the files gone through, by what the disk says of each: its rename in the staging asks no more.
_GONE_THROUGH: Final[dict[tuple[int, int, int, int], bool]] = {}
_GONE_THROUGH_KEPT: Final = 1000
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
    #: No byte is missing and its pictures go to their own end, but a sound or a subtitle goes on long after: a person
    #: looks whether the end of the pictures was ever there.
    OUTLASTED = "outlasted"
    BROKEN = "broken"
    UNREAD = "unread"


def end_is_read(name: str) -> bool:
    """Whether the end of such a file is read on the disk: its container announces a length whatever it still holds.

    Any other announces what it holds: a file of it cut short is only said shorter.

    Args:
        name: The file's name or path.

    Returns:
        Whether it is.
    """
    return Path(name).suffix.lower() in _PROMISING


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
        question: What is asked, in lines unless it says another form (« -of json »).

    Returns:
        Its answer, empty for a file that is no readable video; ``None`` when nothing could tell: no ffprobe, too
        slow, a disk that does not answer.
    """
    try:
        done = subprocess.run(
            ["ffprobe", "-v", "error", "-of", "csv=p=0", *question, str(video)],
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
        Whether one of them lies in a long run of zeros, or many in shorter ones; a file under one step holds none.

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
        start = max(0, at - _HOLE_BYTES)
        read.seek(start)
        before, after = read.read(at - start), read.read(_HOLE_BYTES)
        run = len(before) - len(before.rstrip(b"\0")) + len(after) - len(after.lstrip(b"\0"))
        if run >= _HOLE_BYTES:
            return True
        zeros += run >= _TORRENT_BLOCK and run % _TORRENT_BLOCK <= _BESIDE_BYTES
    return zeros >= max(2, _ZERO_SHARE * count)


def played_minutes(video: Path) -> float | None:
    """Read the length of a video about to take another's place, and that it goes to the end it announces.

    Args:
        video: The file.

    Returns:
        As :func:`video_minutes`; 0 too when it stops before its end, or a part of it is empty.
    """
    damage = damage_of_arrival(video)
    if damage is not None and damage is not Damage.UNREAD:
        return 0.0
    return None if damage is Damage.UNREAD else video_minutes(video)


def damage_of_arrival(video: Path, *, through: bool = False) -> Damage | None:
    """Say what is wrong with a video that arrives, read as closely as its own disk allows.

    Args:
        video: The file.
        through: Go through a Matroska from end to end too, four seconds for 10 GB on the staging's disk.

    Returns:
        It; ``None`` when nothing is. What nothing could tell, its length apart, is not held against it.
    """
    minutes = video_minutes(video)
    if not minutes:
        return Damage.UNREAD if minutes is None else Damage.NO_VIDEO
    damage = Damage.EMPTY_PART if empty_part(video) else _ends_early(video, minutes)
    if damage is None and through and video.suffix.lower() in _MATROSKA and _breaks_on_its_way(video):
        return Damage.BROKEN
    return damage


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
    damage = _ends_early(video, minutes) if minutes else Damage.UNREAD
    if damage is not None or empty is None:
        return damage or Damage.UNREAD
    broken = thorough and video.suffix.lower() in _MATROSKA and _breaks_on_its_way(video)
    return Damage.UNREAD if broken is None else Damage.BROKEN if broken else None


def _breaks_on_its_way(video: Path) -> bool | None:
    """Go through a Matroska from end to end, once while it is not written again, and tell whether its reader got lost.

    Args:
        video: The file.

    Returns:
        Whether it did; ``None`` when nothing could tell.
    """
    try:
        now = video.stat()
    except OSError:
        return None
    key = (now.st_dev, now.st_ino, now.st_size, now.st_mtime_ns)
    if key in _GONE_THROUGH:
        return _GONE_THROUGH[key]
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
    broken = any(words in done.stderr for words in _DAMAGE_WORDS)
    if not broken and done.returncode != 0:
        return None
    if len(_GONE_THROUGH) >= _GONE_THROUGH_KEPT:
        _GONE_THROUGH.clear()
    _GONE_THROUGH[key] = broken
    return broken


def _ends_early(video: Path, minutes: float) -> Damage | None:
    """Tell what a video lacks when its last picture does not lie at the end it announces.

    THE LONGEST TRACK MAKES THAT LENGTH, so a picture that stops before it proves nothing alone. The file is cut when
    bytes are missing, when it holds nothing at its end, or when its pictures stop before the end it gives THEM. Else
    another track outlasts them: by little it is whole (:func:`_outlasted_as_whole`), by more a person looks.

    Args:
        video: The file.
        minutes: The length it announces.

    Returns:
        The damage; ``None`` when it goes to its end, always for a container that announces what it holds.
    """
    if not end_is_read(video.name):
        return None
    seconds = minutes * 60
    tail = ("-read_intervals", f"{max(0.0, seconds - _TAIL_SECONDS):.0f}%")
    pictures = _last_pictures(video, minutes)
    if pictures is None:
        return Damage.UNREAD
    last = max(_numbers(pictures), default=0.0)
    if last >= _WHOLE_SHARE * seconds:
        return None
    tracks, asked = _track_ends(video), "packet=codec_type,pts_time,duration_time"
    anything = _answer(video, *tail, "-show_entries", asked)
    if tracks is None or anything is None:
        return Damage.UNREAD
    there: dict[str, list[float]] = {}
    for line in anything.splitlines():
        kind, _, times = line.partition(",")
        there.setdefault(kind, []).append(sum(_numbers(times)))  # a subtitle is shown on for its duration
    pictured, lacks = max(tracks.get("video", ()), default=0.0), _lacks_bytes(video)
    damage: Damage | None = Damage.OUTLASTED
    if (
        lacks
        or last < _WHOLE_SHARE * pictured
        or max((end for ends in there.values() for end in ends), default=0.0) < _WHOLE_SHARE * seconds
    ):
        damage = Damage.CUT
    elif pictured and lacks is False:
        damage = None if _outlasted_as_whole(last, seconds, tracks) else Damage.OUTLASTED
    # A file that does not say its size, or where its tracks end, is judged by what lies at its end: a subtitle, the
    # sound stopping with the pictures.
    elif (
        max(there.get("subtitle", ()), default=0.0) >= _WHOLE_SHARE * seconds
        and max(there.get("audio", ()), default=0.0) <= last + (1 - _WHOLE_SHARE) * seconds
        and _within(_OUTLASTED_BY_WORDS, last, seconds)
    ):
        damage = None
    if damage is not None:
        log.warning(
            "video_cut_off",
            path=str(video),
            minutes=round(minutes, 1),
            ends_at=round(last / 60, 1),
            damage=damage.value,
        )
    return damage


def _outlasted_as_whole(last: float, seconds: float, tracks: dict[str, list[float]]) -> bool:
    """Whether the pictures of a file no byte of which is missing are outlasted as those of a whole one are.

    The credits of a dubbing last a minute or four, on one sound, the other ending with the pictures. SUBTITLES THAT GO
    ON widen nothing: a film cut, given all its subtitles again, has them too.

    Args:
        last: Where the pictures stop.
        seconds: The length announced.
        tracks: Where each track ends.

    Returns:
        Whether they are.
    """
    sounds = tracks.get("audio", [])
    if all(one <= last + _TOGETHER_SECONDS for one in sounds):
        bounds = _OUTLASTED_BY_WORDS
    elif any(abs(one - last) <= _TOGETHER_SECONDS for one in sounds):
        bounds = _OUTLASTED_BY_ONE
    else:
        bounds = _OUTLASTED
    return _within(bounds, last, seconds)


def _within(bounds: tuple[float, float], last: float, seconds: float) -> bool:
    """Whether pictures stop near enough the end announced.

    Args:
        bounds: By how many seconds at most, and at what share of the length at least.
        last: Where they stop.
        seconds: The length announced.

    Returns:
        Whether both hold.
    """
    return seconds - last <= bounds[0] and last >= bounds[1] * seconds


def pictures_minutes(video: Path) -> float | None:
    """Read where the pictures of a video stop, whatever its other tracks do.

    Args:
        video: The file.

    Returns:
        It, in minutes; the length of a container that announces what it holds; 0 and ``None`` as
        :func:`video_minutes`.
    """
    minutes = video_minutes(video)
    if not minutes or not end_is_read(video.name):
        return minutes
    pictures = _last_pictures(video, minutes)
    return None if pictures is None else max(_numbers(pictures), default=0.0) / 60


def outlasted(video: Path) -> bool:
    """Whether another track of a video goes on after its pictures.

    Args:
        video: The file.

    Returns:
        Whether one does; ``False`` when nothing could tell.
    """
    stops = pictures_minutes(video)
    return stops is not None and ((video_minutes(video) or 0) - stops) * 60 > _PICTURES_SECONDS


def shows_less(stops: float | None, held: float | None) -> bool:
    """Whether pictures stop before those of a copy held.

    Args:
        stops: Where they stop, in minutes; ``None`` when nothing could tell.
        held: Where the copy's do, idem.

    Returns:
        Whether they do; ``True`` when nothing could tell.
    """
    return stops is None or held is None or (held - stops) * 60 > _PICTURES_SECONDS


def outlasted_short_of(new: Path, held: Path, share: float = 1) -> bool:
    """Whether a video whose pictures are outlasted shows less than the copy it would replace.

    ITS TRACKS SAY NOTHING FOR CERTAIN of the pictures it may lack; a copy whose own go further does.

    Args:
        new: The arriving file.
        held: The copy.
        share: Its share of what the copy holds.

    Returns:
        Whether it does. Always ``False`` for a video whose pictures go to its end: an edition may be shorter.
    """
    if not outlasted(new):
        return False
    its = pictures_minutes(held)
    return shows_less(pictures_minutes(new), None if its is None else its * share)


def _last_pictures(video: Path, minutes: float) -> str | None:
    """Ask for the pictures that lie near the end a video announces.

    Args:
        video: The file.
        minutes: Its length.

    Returns:
        As :func:`_answer`.
    """
    tail = ("-read_intervals", f"{max(0.0, minutes * 60 - _TAIL_SECONDS):.0f}%")
    return _answer(video, "-select_streams", "v:0", *tail, "-show_entries", "packet=pts_time,dts_time")


def _track_ends(video: Path) -> dict[str, list[float]] | None:
    """Read where a file says each of its tracks ends.

    Args:
        video: The file.

    Returns:
        The seconds, by kind of track, one that is not said left out; ``None`` when nothing could tell.
    """
    asked = "stream=codec_type,duration:stream_tags:stream_disposition=attached_pic"
    answer = _answer(video, "-of", "json", "-show_entries", asked)
    if answer is None:
        return None
    ends: dict[str, list[float]] = {}
    streams: list[dict[str, Any]] = json.loads(answer or "{}").get("streams", [])
    for one in streams:
        if one.get("disposition", {}).get("attached_pic"):
            continue
        # The muxer's own count first: a Matroska's « duration » may be the whole file's.
        tags = [value for name, value in one.get("tags", {}).items() if name.upper().split("-")[0] == "DURATION"]
        clocks = [found for value in tags if (found := _CLOCK_RE.match(value))]
        said = [
            int(hours) * 3600 + int(minutes) * 60 + float(rest) for hours, minutes, rest in map(re.Match.groups, clocks)
        ]
        if end := max(said or _numbers(str(one.get("duration", ""))), default=0.0):
            ends.setdefault(str(one.get("codec_type")), []).append(end)
    return ends


def _lacks_bytes(video: Path) -> bool | None:
    """Whether a file is shorter than what its container says it holds: a copy or a download that stopped.

    Args:
        video: The file, a Matroska or an MP4.

    Returns:
        Whether it is; ``None`` when nothing could tell, a container that does not say its size included.
    """
    try:
        size = video.stat().st_size
        with video.open("rb") as read:
            end = _segment_end(read) if video.suffix.lower() in _MATROSKA else _boxes_end(read, size)
    except (OSError, ValueError) as exc:
        log.warning("video_size_unread", path=str(video), error=str(exc))
        return None
    return None if end is None else end > size


def _segment_end(read: BinaryIO) -> int | None:
    """Read where the segment of a Matroska ends.

    Args:
        read: The file, open.

    Returns:
        The place; ``None`` when it does not say it.

    Raises:
        OSError: It could not be read.
        ValueError: It is no Matroska.
    """
    if _ebml_number(read, marked=True) != _EBML_ID:
        raise ValueError("no EBML header")
    header = _ebml_number(read)
    if header is None:
        raise ValueError("no size of the EBML header")
    read.seek(header, 1)
    if _ebml_number(read, marked=True) != _SEGMENT_ID:
        raise ValueError("no segment after the EBML header")
    length = _ebml_number(read)
    return None if length is None else read.tell() + length


def _ebml_number(read: BinaryIO, *, marked: bool = False) -> int | None:
    """Read one number of variable length.

    Args:
        read: The file, at its first byte.
        marked: Keep the bits that say its length: it is an identifier.

    Returns:
        It; ``None`` for the one that means « not known ».

    Raises:
        OSError: It could not be read.
        ValueError: There is none.
    """
    first = read.read(1)
    if not first or not first[0]:
        raise ValueError("no EBML number")
    length = 9 - first[0].bit_length()
    whole = first + read.read(length - 1)
    if len(whole) < length:
        raise ValueError("half an EBML number")
    number = int.from_bytes(whole, "big")
    if marked:
        return number
    most = (1 << (7 * length)) - 1
    return None if number & most == most else number & most


def _boxes_end(read: BinaryIO, size: int) -> int:
    """Read where the last box of an MP4 ends.

    Args:
        read: The file, open.
        size: Its size.

    Returns:
        The place: past the size when a box is not there whole.

    Raises:
        OSError: It could not be read.
        ValueError: It is no MP4.
    """
    at = 0
    while at < size:
        read.seek(at)
        head = read.read(16)
        length = int.from_bytes(head[:4], "big")
        if length == 0:  # it goes to the end of the file, whatever that is
            return size
        if length == 1:
            length = int.from_bytes(head[8:16], "big")
        if length < 8:
            raise ValueError("no box")
        at += length
    return at
