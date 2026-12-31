"""What the received files really hold, compared with what their request accepts and what their release announces.

A release is chosen on its name alone: one named « FRENCH » without a French track was filed as a success. Here the
tracks of each video are read before the filing, and judged against the audio the request accepts:

- present: nothing to say;
- certainly absent: every audio track says its language, none is French, and French audio alone is accepted. The
  journey stops with a question a person answers: keep the file, or set it aside and look for another release;
- unknown: a track that names no language, a file nothing reads, a subtitled version whose subtitles may be burned in.
  UNKNOWN IS NEVER WRONG: it is said, and holds nothing back.

A video that is empty, unreadable, cut short or a few seconds long asks the same choice, first and whoever added it: it
is no film to keep under its title (:func:`~personalscraper.core.video_length.damage_of_arrival`). Nothing could tell:
it goes on.

A film the scrape finds far too short for its title (``step.scrape.piece_held``) has one answer, « look for another »:
kept, it would be refused again. Its reason names the ``release`` only where that answer can be done, and that name is
what offers it (:func:`awaits_audio`): in any doubt the stop is what it was.

The answer is kept in the block it lifts, as a typed year is (:mod:`~personalscraper.app.tunnels.typed_year`).
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterable, Sequence
from contextlib import suppress
from dataclasses import dataclass, replace
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Final, Protocol

from personalscraper.app.library.copies import frame_size_name
from personalscraper.app.tunnels.blocks import step_reason_kept
from personalscraper.app.tunnels.model import AudioVerdict, BlockDetails, LiftedBlock, TracksRead, Tunnel, TunnelState
from personalscraper.app.tunnels.staged_contents import journeys_on, units_of
from personalscraper.app.tunnels.video_owners import bringers, surely_brought
from personalscraper.core.languages import language_code
from personalscraper.core.media_types import VIDEO_EXTENSIONS
from personalscraper.core.video_length import NO_WORK_SECONDS, Damage, damage_of_arrival, video_minutes
from personalscraper.logger import get_logger
from personalscraper.naming_patterns import release_key
from personalscraper.reports.reasons import ReasonParam, StepReason, StepReasonCode

if TYPE_CHECKING:
    from personalscraper.indexer.schema import MediaStreamRow

__all__ = [
    "QUESTIONS",
    "AudioAnswer",
    "NoOther",
    "SearchAsked",
    "StreamReader",
    "VideoRead",
    "answer_details",
    "answer_given",
    "awaits_audio",
    "drop_emptied",
    "may_keep",
    "may_leave",
    "may_look_again",
    "is_show",
    "keep_search",
    "OwnFiles",
    "other_offered",
    "own_files",
    "own_videos",
    "question_asked",
    "place_back",
    "read_streams",
    "release_home",
    "read_videos",
    "search_asked",
    "search_owed",
    "tracks_said",
    "unplace",
    "was_asked",
    "with_companions",
]

log = get_logger("app.tunnels.real_audio")


class AudioAnswer(StrEnum):
    """What a person answers of a file without the audio asked, or of one that is broken.

    ``LEAVE``: the broken episodes of a pack are set aside and its others filed, no other release being looked for.
    """

    KEEP = "keep"
    REPLACE = "replace"
    LEAVE = "leave"


class NoOther(StrEnum):
    """Why no other release can be looked for in place of the one a journey stops on.

    ``SHARED``: several releases may have brought the file, and nothing says which. ``GIVEN_UP``: an episode of the
    season nobody waits for any more. ``UNNUMBERED``: a video of the season whose episode nothing says.
    """

    CLOSED = "closed"
    SHARED = "shared"
    GIVEN_UP = "given_up"
    UNNUMBERED = "unnumbered"


class StreamReader(Protocol):
    """What reads a file's tracks."""

    def __call__(self, path: Path) -> Sequence[MediaStreamRow]:
        """Read a file's tracks.

        Args:
            path: The file.

        Returns:
            Them; none for a file that could not be read.
        """
        ...


#: What a journey asks a person about its own files, in the order it asks: each has its own answer.
QUESTIONS: Final = (StepReasonCode.VERIFY_VIDEO_BROKEN, StepReasonCode.VERIFY_AUDIO_MISSING)

#: Every reason an answer may lift: those questions, and the film the scrape found too short.
_ANSWERED: Final = (*QUESTIONS, StepReasonCode.SCRAPE_PIECE_HELD)

#: The fact that names the release a question is about.
PARAM_RELEASE: Final = "release"

#: The detail an answer is kept under, in the block it lifts.
DETAIL_ANSWER: Final = "audio_answer"

#: The account that gave it: the search its « look for another » asks is asked in its name.
DETAIL_ANSWERED_BY: Final = "audio_answered_by"

#: What that search was answered: the run's uid, or the code it was refused with. One of them, once it was asked.
DETAIL_SEARCH_RUN: Final = "audio_search_run"
DETAIL_SEARCH_REFUSED: Final = "audio_search_refused"

#: The fact of the reason that says why no other release can be looked for (:class:`NoOther`); absent when one can.
PARAM_REQUEST: Final = "request"

#: Why a video is broken, where the question has words of its own for it.
_CAUSES: Final = {Damage.EMPTY_PART: "empty_part", Damage.OUTLASTED: "outlasted"}
#: It reads well, and lasts a few seconds: what is left of an episode, or a file that is none.
_CAUSE_SECONDS: Final = "seconds"

#: How many whole episodes of a pack an answer files without its broken ones; absent when none does.
PARAM_OTHERS: Final = "others"

#: Whether the library holds the work a broken video would take the place of, which it never does: absent when not.
PARAM_HELD: Final = "held"
HELD_IN_LIBRARY: Final = "library"

#: The audio tier that names a French track: a request that accepts another one too is never certainly refused.
_FRENCH_AUDIO: Final = "VF"
_ORIGINAL_AUDIO: Final = "VO"
_FRENCH: Final = "fr"

#: What a track's title says when it is French, whatever its tag.
_FRENCH_TITLE: Final = re.compile(
    r"\b(?:vf[fqi2]?|vof|true ?french|french|fran[cç]ais)\b",  # french-ok: what a track's title says in its file
    re.IGNORECASE,
)
#: What a French subtitle file beside a video bears before its extension.
_FRENCH_SUBTITLE_FILE: Final = re.compile(
    r"\.(?:fr|fre|fra|french|vff|vfq)\b[^/]*\.(?:srt|ass|ssa|sub|vtt)$", re.IGNORECASE
)

#: The containers whose reader takes an absent language for English (Matroska's default): only the tag written counts.
_DEFAULTED_CONTAINERS: Final = frozenset({".mkv", ".webm"})

#: The frame a release announces, by its number of lines, with the width that goes with it.
_FRAMES: Final = {2160: 3840, 1080: 1920, 720: 1280}
#: Below this part of the announced frame, in both directions, the frame is a smaller one: a crop takes one direction.
_CROPPED: Final = 0.85


@dataclass(frozen=True, slots=True)
class VideoRead:
    """One video as its own file says it.

    Attributes:
        below: Its path below the medium's folder.
        verdict: Whether it holds the audio asked.
        languages: The languages its audio tracks name, in their order.
        width: Its frame's width; ``None`` when not read.
        height: Its frame's height; ``None`` when not read.
        broken: It is empty, no readable video, stops before its end, has a part that never came, or lasts a few
            seconds; ``False`` when nothing could tell.
        cause: Which of those, where the question has words of its own for it; ``None`` else.
    """

    below: Path
    verdict: AudioVerdict
    languages: tuple[str, ...]
    width: int | None
    height: int | None
    broken: bool = False
    cause: str | None = None

    def asked_by(self, question: StepReasonCode) -> bool:
        """Whether the video is one a question is about.

        Args:
            question: One of :data:`QUESTIONS`.

        Returns:
            Whether it is broken, or certainly without the audio asked.
        """
        if question is StepReasonCode.VERIFY_VIDEO_BROKEN:
            return self.broken
        return self.verdict is AudioVerdict.ABSENT


def read_streams(path: Path) -> Sequence[MediaStreamRow]:
    """Read a file's tracks, a language its container does not write left unsaid.

    Matroska's absent language means English, and most files without one are no such thing: the parser that fills it in
    is asked only where the one that reads the tag as written cannot open the file, and its English is then dropped.

    Args:
        path: The file.

    Returns:
        The tracks; none for a file nothing reads.
    """
    from personalscraper.indexer.mediainfo import (  # noqa: PLC0415 — loads the parsers
        MediaInfoWrapper,
        extract_via_enzyme,
    )

    try:
        written = extract_via_enzyme(path)
        if written:
            return written
        rows = MediaInfoWrapper(min_size_mb=0).extract_streams(path)
    except Exception as exc:  # noqa: BLE001 — whatever a parser raises on a file: it is not read, never a reason to refuse it
        log.warning("tunnel.tracks_unread", path=str(path), error=str(exc) or type(exc).__name__)
        return []
    if path.suffix.lower() not in _DEFAULTED_CONTAINERS:
        return rows
    return [replace(row, lang=None) if language_code(row.lang) == "en" else row for row in rows]


def _judged(rows: Sequence[MediaStreamRow], accepted: frozenset[str], subtitled: bool) -> AudioVerdict:
    """Judge one video's tracks against the audio its request accepts.

    Args:
        rows: Its tracks.
        accepted: The tiers accepted (``VF``, ``VOSTFR``, ``VO``).
        subtitled: A French subtitle file lies beside it.

    Returns:
        The verdict.
    """
    audio = [row for row in rows if row.kind == "audio"]
    if not audio:
        return AudioVerdict.UNKNOWN
    languages = [language_code(row.lang) for row in audio]
    titled = [bool(row.title and _FRENCH_TITLE.search(row.title)) for row in audio]
    if _ORIGINAL_AUDIO in accepted or _FRENCH in languages:
        return AudioVerdict.PRESENT
    if any(french and language is None for language, french in zip(languages, titled, strict=True)):
        return AudioVerdict.PRESENT
    if None in languages or any(titled):
        return AudioVerdict.UNKNOWN
    if accepted == {_FRENCH_AUDIO}:
        return AudioVerdict.ABSENT
    french_text = any(row.kind == "subtitle" and language_code(row.lang) == _FRENCH for row in rows)
    # Subtitles burned in the image are in no track: their absence is never sure.
    return AudioVerdict.PRESENT if subtitled or french_text else AudioVerdict.UNKNOWN


def read_videos(
    folder: Path, videos: Iterable[Path], accepted: frozenset[str], reader: StreamReader = read_streams
) -> tuple[VideoRead, ...]:
    """Read and judge videos of a staged medium.

    Args:
        folder: The medium's folder.
        videos: Their paths below it.
        accepted: The audio tiers their request accepts.
        reader: What reads a file's tracks.

    Returns:
        One reading per video, in their order.
    """
    read: list[VideoRead] = []
    for below in videos:
        rows = reader(folder / below)
        picture = next((row for row in rows if row.kind == "video"), None)
        languages = [language_code(row.lang) for row in rows if row.kind == "audio"]
        broken, cause = _broken(folder / below)
        read.append(
            VideoRead(
                below=below,
                verdict=_judged(rows, accepted, _subtitled_beside(folder / below)),
                languages=tuple(dict.fromkeys(one for one in languages if one is not None)),
                width=None if picture is None else picture.width,
                height=None if picture is None else picture.height,
                broken=broken,
                cause=cause,
            )
        )
    return tuple(read)


def _broken(video: Path) -> tuple[bool, str | None]:
    """Whether a video is no whole one, and why.

    Args:
        video: The file.

    Returns:
        Whether it is broken, ``False`` when nothing could tell, and its cause where the question has words for it.
    """
    from personalscraper.scraper.episode_manager import episode_name_span  # noqa: PLC0415 — the engine, lazily

    damage = damage_of_arrival(video, through=True)
    if damage is Damage.UNREAD:
        return False, None
    if damage is not None:
        return True, _CAUSES.get(damage)
    span = episode_name_span(video.name)
    special = span is not None and span[0] == 0  # one may be a jingle
    if not special and (video_minutes(video) or NO_WORK_SECONDS) * 60 < NO_WORK_SECONDS:
        return True, _CAUSE_SECONDS
    return False, None


def _subtitled_beside(video: Path) -> bool:
    """Whether a French subtitle file bears a video's name.

    Args:
        video: The video.

    Returns:
        Whether one does; ``False`` when its folder cannot be listed.
    """
    try:
        names = os.listdir(video.parent)
    except OSError:
        return False
    return any(
        name.startswith(video.stem) and _FRENCH_SUBTITLE_FILE.search(name[len(video.stem) :]) is not None
        for name in names
    )


def _smaller_frame(release: str | None, read: Sequence[VideoRead]) -> tuple[str | None, str | None]:
    """Compare the resolution a release announces with the smallest its videos really have.

    Args:
        release: The release's name.
        read: Its videos.

    Returns:
        The announced resolution and the real one when the real one is lower; two ``None`` else, a size nothing says
        included.
    """
    from personalscraper.acquire.held_copy import resolution_named  # noqa: PLC0415 — the engine is reached lazily

    said = resolution_named(release or "")
    lines = {"4k": 2160, "uhd": 2160}.get((said or "").lower()) or int(re.sub(r"\D", "", said or "") or 0)
    if lines not in _FRAMES:
        return None, None
    sizes = [(one.width, one.height) for one in read if one.width and one.height]
    small = [
        (width, height)
        for width, height in sizes
        if width < _FRAMES[lines] * _CROPPED and height < lines * _CROPPED  # never said of a cropped film
    ]
    return (f"{lines}p", frame_size_name(*min(small))) if small else (None, None)


def is_show(folder: Path) -> bool:
    """Whether a scraped folder is a show's: a journey says its own kind only once it is filed.

    Args:
        folder: The medium's folder.

    Returns:
        Whether it holds a show's sheet.
    """
    return (folder / "tvshow.nfo").is_file()


def tracks_said(tunnel: Tunnel, folder: Path, read: Sequence[VideoRead], accepted: frozenset[str]) -> TracksRead | None:
    """What a journey keeps of its videos' reading: what its card says.

    Args:
        tunnel: The journey.
        folder: Its medium's folder.
        read: Its videos.
        accepted: The audio tiers its request accepts.

    Returns:
        It; ``None`` for a journey with no video.
    """
    if not read:
        return None
    verdicts = {one.verdict for one in read}
    worst = next(one for one in (AudioVerdict.ABSENT, AudioVerdict.UNKNOWN, AudioVerdict.PRESENT) if one in verdicts)
    concerned = [one for one in read if one.verdict is worst]
    named = is_show(folder) and worst is not AudioVerdict.PRESENT
    announced, real = _smaller_frame(tunnel.release_name, read)
    return TracksRead(
        audio=worst,
        accepted=tuple(sorted(accepted)),
        found=tuple(dict.fromkeys(language for one in concerned for language in one.languages)),
        episodes=units_of([str(one.below) for one in concerned]) if named else (),
        announced_resolution=announced,
        real_resolution=real,
    )


def question_asked(
    question: StepReasonCode,
    tunnel: Tunnel,
    folder: Path,
    wrong: Sequence[VideoRead],
    *,
    no_other: NoOther | None,
    others: int = 0,
    held: bool = False,
) -> StepReason:
    """The question a journey stops on: which files, what is wrong with them, and what was asked of their audio.

    Args:
        question: One of :data:`QUESTIONS`.
        tunnel: The journey, its files read.
        folder: The medium's folder.
        wrong: The videos it is about.
        no_other: Why no other release can be looked for; ``None`` when one can.
        others: How many whole episodes an answer files without those.
        held: The library holds the work of one of those broken.

    Returns:
        The reason.
    """
    facts: dict[str, ReasonParam] = {
        "name": folder.name,
        PARAM_RELEASE: tunnel.release_name or folder.name,
    }
    if question is StepReasonCode.VERIFY_AUDIO_MISSING:
        assert tunnel.tracks_read is not None  # a wrong video was read
        facts |= {"accepted": list(tunnel.tracks_read.accepted), "found": list(tunnel.tracks_read.found)}
    elif len(causes := {one.cause for one in wrong}) == 1 and (cause := causes.pop()) is not None:
        facts["cause"] = cause
    facts["episodes"] = list(units_of([str(one.below) for one in wrong])) if is_show(folder) else []
    if no_other is not None:
        facts[PARAM_REQUEST] = no_other.value
    if others:
        facts[PARAM_OTHERS] = others
    if held:
        facts[PARAM_HELD] = HELD_IN_LIBRARY
    return StepReason(question, facts)


def other_offered(reason: StepReason, tunnel: Tunnel, folder: Path) -> StepReason:
    """The reason of a film too short, once another release can be looked for in its place.

    Args:
        reason: What the scrape said.
        tunnel: The journey.
        folder: The medium's folder.

    Returns:
        It, naming the release: that is what offers the answer.
    """
    return StepReason(reason.code, {**reason.params, PARAM_RELEASE: tunnel.release_name or folder.name})


def awaits_audio(tunnel: Tunnel) -> bool:
    """Say whether a journey waits on an answer about its files: their audio, that they are broken, or too short.

    Args:
        tunnel: The journey.

    Returns:
        Whether it does.
    """
    reason = step_reason_kept(tunnel.block_details) if tunnel.state is TunnelState.BLOCKED else None
    if reason is None:
        return False
    return reason.code in QUESTIONS or (
        reason.code is StepReasonCode.SCRAPE_PIECE_HELD and PARAM_RELEASE in reason.params
    )


def may_look_again(tunnel: Tunnel) -> bool:
    """Whether another release can be looked for in place of the one a journey stops on.

    Args:
        tunnel: The journey, which waits on the answer.

    Returns:
        ``False`` when the question says why none can (:class:`NoOther`).
    """
    reason = step_reason_kept(tunnel.block_details)
    return reason is not None and PARAM_REQUEST not in reason.params


def may_keep(tunnel: Tunnel) -> bool:
    """Whether the files a journey stops on can be filed as they are.

    Args:
        tunnel: The journey, which waits on the answer.

    Returns:
        ``False`` for a broken video whose work the library holds: the filing would refuse it, and what came with it;
        and for a film too short, which the scrape would refuse again.
    """
    reason = step_reason_kept(tunnel.block_details)
    return reason is not None and reason.code in QUESTIONS and PARAM_HELD not in reason.params


def may_leave(tunnel: Tunnel) -> bool:
    """Whether the other episodes of a pack can be filed without the broken ones a journey stops on.

    Args:
        tunnel: The journey, which waits on the answer.

    Returns:
        ``True`` when some are whole and no other release can be looked for: looking for one files them too.
    """
    reason = step_reason_kept(tunnel.block_details)
    return reason is not None and PARAM_OTHERS in reason.params and PARAM_REQUEST in reason.params


def answer_details(answer: AudioAnswer, account_id: str) -> dict[str, str | int | float | None]:
    """What the block an answer lifts keeps of it.

    Args:
        answer: The answer.
        account_id: The account that gives it.

    Returns:
        The details to add to the block's own.
    """
    return {DETAIL_ANSWER: answer.value, DETAIL_ANSWERED_BY: account_id}


def answer_given(tunnel: Tunnel, question: StepReasonCode) -> AudioAnswer | None:
    """The last answer given to one question about a journey's files.

    IT HOLDS FOR THE RELEASE, whatever medium the files are said to be after: the tracks do not change with it.

    Args:
        tunnel: The journey.
        question: One of :data:`QUESTIONS`, or the film too short.

    Returns:
        The answer; ``None`` when none was given.
    """
    block = _answered(tunnel, question)
    return None if block is None else AudioAnswer(str(block.details[DETAIL_ANSWER]))


def _answered(tunnel: Tunnel, question: StepReasonCode) -> LiftedBlock | None:
    """The block the last answer to one question about a journey's files lifted.

    Args:
        tunnel: The journey.
        question: The question answered.

    Returns:
        It; ``None`` when no answer was given.
    """
    answers = set(AudioAnswer)
    given = (block for block in reversed(tunnel.blocks) if block.details.get(DETAIL_ANSWER) in answers)
    return next((block for block in given if _asked_in(block) is question), None)


def was_asked(tunnel: Tunnel) -> bool:
    """Whether a question about a journey's files was asked and lifted since, answered or relaunched.

    Args:
        tunnel: The journey.

    Returns:
        Whether one was: episodes of it may lie apart in their show (:func:`unplace`).
    """
    return any(_asked_in(block) in QUESTIONS for block in tunnel.blocks)


def _asked_in(block: LiftedBlock) -> StepReasonCode | None:
    """The question a lifted block asked.

    Args:
        block: The block.

    Returns:
        Its code; ``None`` when it kept none.
    """
    reason = step_reason_kept(block.details)
    return None if reason is None else reason.code


@dataclass(frozen=True, slots=True)
class SearchAsked:
    """What the search of « look for another » was answered: its run, or the refusal that kept it from starting.

    Attributes:
        run_uid: The search's run; ``None`` when it was refused.
        refused: The refusal's code; ``None`` when it was asked.
    """

    run_uid: str | None
    refused: str | None


def search_asked(details: BlockDetails) -> SearchAsked | None:
    """What a block keeps of the search its answer asked.

    Args:
        details: The block's details.

    Returns:
        It; ``None`` where none was asked yet, or ever.
    """
    run_uid, refused = details.get(DETAIL_SEARCH_RUN), details.get(DETAIL_SEARCH_REFUSED)
    if run_uid is None and refused is None:
        return None
    return SearchAsked(None if run_uid is None else str(run_uid), None if refused is None else str(refused))


def _owing(tunnel: Tunnel) -> list[LiftedBlock]:
    """The blocks a « look for another » lifted, one per reason answered, whose search is not asked yet.

    Args:
        tunnel: The journey.

    Returns:
        Them: one search answers them all.
    """
    given = (_answered(tunnel, question) for question in _ANSWERED)
    return [
        block
        for block in given
        if block is not None
        and block.details[DETAIL_ANSWER] == AudioAnswer.REPLACE
        and search_asked(block.details) is None
    ]


def search_owed(tunnel: Tunnel) -> str | None:
    """The account whose « look for another » has asked no search yet.

    Args:
        tunnel: The journey.

    Returns:
        It; ``None`` when that was not answered, or its search was asked already.
    """
    owing = _owing(tunnel)
    return str(owing[0].details.get(DETAIL_ANSWERED_BY, "")) if owing else None


def keep_search(tunnel: Tunnel, asked: SearchAsked) -> None:
    """Keep what the search was answered in each block whose answer asked it, beside it.

    Args:
        tunnel: The journey, answered « look for another ».
        asked: What the search was answered.
    """
    said = {DETAIL_SEARCH_RUN: asked.run_uid, DETAIL_SEARCH_REFUSED: asked.refused}
    for block in _owing(tunnel):
        kept = {**block.details, **{key: value for key, value in said.items() if value is not None}}
        tunnel.blocks[tunnel.blocks.index(block)] = replace(block, details=kept)


@dataclass(frozen=True, slots=True)
class OwnVideos:
    """The videos of a staged medium that are a journey's own, and those nobody can say.

    Attributes:
        sure: Those its release brought, by path below the folder.
        doubtful: Those it may have brought, another journey too.
        orphans: Those no journey of the folder brought.
    """

    sure: tuple[Path, ...]
    doubtful: tuple[Path, ...]
    orphans: tuple[Path, ...]


def own_videos(tunnel: Tunnel, folder: Path, on_folder: Sequence[Tunnel]) -> OwnVideos:
    """Tell a journey's own videos from the others of its staged medium.

    One folder may hold several releases: each journey answers for its own alone, as
    :func:`~personalscraper.app.tunnels.video_owners.bringers` tells them.

    Args:
        tunnel: The journey.
        folder: The medium's folder.
        on_folder: Every journey that names it.

    Returns:
        Them.

    Raises:
        OSError: The folder cannot be listed whole.
    """
    others = [one for one in journeys_on(on_folder) if one.id != tunnel.id]
    found = bringers(folder, [tunnel, *others])
    if not others and not is_show(folder):
        return OwnVideos(tuple(found), (), ())  # a film's folder with one journey: whatever it holds is its own
    mine = {video: owners for video, owners in found.items() if tunnel.id in {one.id for one in owners}}
    return OwnVideos(
        sure=tuple(video for video, owners in mine.items() if len(owners) == 1),
        doubtful=tuple(video for video, owners in mine.items() if len(owners) > 1),
        orphans=tuple(video for video, owners in found.items() if not owners),
    )


def with_companions(folder: Path, video: Path) -> tuple[Path, ...]:
    """A video with the files that bear its name beside it: its subtitles, its sheet, its image.

    Args:
        folder: The medium's folder.
        video: The video, by path below it.

    Returns:
        Their paths below the folder, the video last: a move cut short leaves it in its place, to be done again.

    Raises:
        OSError: Its folder cannot be listed.
    """
    beside = (folder / video).parent
    # « S01E1.mkv » and « S01E10.srt »: what follows the name says whether the file is the video's.
    found = [
        one.relative_to(folder)
        for one in sorted(beside.iterdir())
        if one.is_file()
        and one.name != video.name
        and one.name.startswith(video.stem)
        and one.name[len(video.stem)] in ".-"
        and one.suffix.lstrip(".").lower() not in VIDEO_EXTENSIONS
    ]
    return (*found, video)


@dataclass(frozen=True, slots=True)
class OwnFiles:
    """What a removal of one journey's files takes from a staged medium others use, and what it leaves in doubt.

    Attributes:
        going: Every file that goes, by path below the folder, its videos last.
        videos: The videos among them, a release's sample included; the files themselves where none is a video.
        staying: What stays because nobody can say whose it is.
    """

    going: tuple[Path, ...]
    videos: tuple[Path, ...]
    staying: tuple[Path, ...]


def own_files(folder: Path, mine: Tunnel, journeys: Sequence[Tunnel]) -> OwnFiles:
    """Tell what a removal of one journey's files takes: its videos, what bears their names, and its release's folder.

    IN DOUBT, IT STAYS: a file goes with the video whose name it bears the longest (« S04E01-OTHER.fr.srt » is not
    « S04E01.mkv »'s), and with none where two videos of that name are not both the journey's. A release's folder goes
    whole when it holds no episode of another: its « 2_French.srt » bears no name, and once the raw video beside it is
    gone nothing would keep it from the library.

    Args:
        folder: The medium's folder.
        mine: The journey.
        journeys: Those whose files may be in the folder, it among them.

    Returns:
        Them.

    Raises:
        OSError: The folder cannot be listed whole.
    """
    from personalscraper.verify.unplaced import placed_videos, unplaced_entries  # noqa: PLC0415 — loads lazily

    owners = surely_brought(folder, journeys)
    own = {video for video, owner in owners.items() if owner is not None and owner.id == mine.id}
    placed = set(placed_videos(folder))
    files = _files_below(folder)
    videos = [one for one in files if _is_video(one)]
    going, staying = set(own), {video for video, owner in owners.items() if owner is None}
    for one in files:
        if _is_video(one):
            continue
        # AT THE SHOW'S ROOT TOO, what bears a raw video's name: an earlier pass moved that video alone in its season.
        near = [
            video for video in videos if one.parent == video.parent or (one.parent == Path() and video not in placed)
        ]
        bearing = [video for video in near if one.name.startswith((f"{video.stem}.", f"{video.stem}-"))]
        longest = max((len(video.stem) for video in bearing), default=0)
        bearers = {video for video in bearing if len(video.stem) == longest}
        if bearers & own:
            (going if bearers <= own else staying).add(one)
    for home in _release_folders(folder, mine, journeys):
        episodes = {video for video in owners if home in video.parents}
        if episodes <= own:
            going.update(one for one in files if home in one.parents)
    for entry in unplaced_entries(folder):
        held = {video for video in owners if entry in video.parents}
        if held and held <= own:
            # HELD BACK BY WHAT GOES: the next filing takes it, so it is said.
            staying.update(one for one in files if entry in one.parents)
    seen = tuple(sorted(filter(_is_video, going)))
    ordered = (*sorted(going.difference(seen)), *seen)
    return OwnFiles(ordered, seen or ordered, tuple(sorted(staying - going)))


def _is_video(file: Path) -> bool:
    """Whether a file is a video, by its extension.

    Args:
        file: The file.

    Returns:
        Whether it is.
    """
    return file.suffix.lstrip(".").lower() in VIDEO_EXTENSIONS


def _files_below(folder: Path) -> list[Path]:
    """Every file of a folder.

    Args:
        folder: The folder.

    Returns:
        Their paths below it, sorted.

    Raises:
        OSError: A folder below it cannot be listed.
    """

    def refuse(error: OSError) -> None:
        """Let an unreadable folder be said.

        Args:
            error: What the listing raised.

        Raises:
            OSError: It.
        """
        raise error

    walked = os.walk(folder, onerror=refuse)
    return sorted((Path(base) / name).relative_to(folder) for base, _folders, names in walked for name in names)


def _release_folders(folder: Path, mine: Tunnel, journeys: Sequence[Tunnel]) -> list[Path]:
    """The folders of a staged medium that bear the name of a journey's release, and nothing of another's below them.

    Args:
        folder: The medium's folder.
        mine: The journey.
        journeys: Those whose files may be in the folder.

    Returns:
        Their paths below the folder; none when another journey's release has the same name.
    """
    key = release_key(release_home(mine, folder).name)
    others = {release_key(release_home(one, folder).name) for one in journeys if one.id != mine.id}
    below = [Path(base).relative_to(folder) for base, _folders, _names in os.walk(folder) if Path(base) != folder]
    return [
        home
        for home in below
        if key
        and key not in others
        and release_key(home.name) == key
        and not any(home in one.parents and release_key(one.name) in others for one in below)
    ]


def release_home(tunnel: Tunnel, folder: Path) -> Path:
    """Where a journey's episodes wait in a staged show another journey may file: a folder of its release's name.

    Args:
        tunnel: The journey.
        folder: The show's staged folder.

    Returns:
        It, there or not.
    """
    name = tunnel.release_name or tunnel.id
    if Path(name).suffix.lstrip(".").lower() in VIDEO_EXTENSIONS:
        name = Path(name).stem
    return folder / name.replace("/", "_")


def _home(folder: Path, apart: Path, video: Path) -> Path:
    """The folder a video has in its show, whether it lies there or apart.

    Args:
        folder: The show's staged folder.
        apart: Where the journey's episodes wait.
        video: The video, by path below the show's folder.

    Returns:
        Its folder.
    """
    lies = folder / video
    return (folder / lies.relative_to(apart) if lies.is_relative_to(apart) else lies).parent


def drop_emptied(folder: Path, home: Path) -> None:
    """Remove a folder of a show that holds nothing any more, and those above it left as empty; never the show's own.

    Args:
        folder: The show's staged folder.
        home: The folder.
    """
    while home != folder and home.is_relative_to(folder):
        try:
            os.rmdir(home)  # refuses a folder that still holds anything
        except FileNotFoundError:
            pass
        except OSError:
            return
        home = home.parent


def unplace(tunnel: Tunnel, folder: Path, videos: Sequence[Path]) -> None:
    """Put a journey's placed episodes apart in its staged show, under its release's name.

    A filing takes the placed episodes alone (:mod:`personalscraper.verify.unplaced`): the others of the show are filed,
    and these wait in the staging with their own journey, until :func:`place_back`.

    Args:
        tunnel: The journey.
        folder: The show's staged folder.
        videos: Its videos, by path below it; one that lies under the release's name already is left there.

    Raises:
        OSError: A file could not be moved: nothing of the show may be filed.
    """
    apart = release_home(tunnel, folder)
    for video in videos:
        if (folder / video).is_relative_to(apart):
            continue
        for one in with_companions(folder, video):
            _move_inside(folder / one, apart / one)
        log.info("tunnel.episode_parted", tunnel_id=tunnel.id, video=str(video), to=str(apart))
    # THE SEASON FOLDER THIS EMPTIED goes too, one an earlier pass cut short left included: the verification refuses a
    # show holding an empty folder, and a sound season was refused for the broken one beside it.
    for home in {_home(folder, apart, video) for video in videos}:
        drop_emptied(folder, home)


def place_back(tunnel: Tunnel, folder: Path) -> None:
    """Put back in their season folders the episodes :func:`unplace` put apart, once a person answered.

    One whose place another release took meanwhile stays apart: the verification says it, and nothing is overwritten.

    Args:
        tunnel: The journey.
        folder: The show's staged folder.

    Raises:
        OSError: A file could not be moved.
    """
    from personalscraper.verify.unplaced import placed_videos  # noqa: PLC0415 — the engine loads lazily

    apart = release_home(tunnel, folder)
    if not apart.is_dir():
        return
    for video in placed_videos(apart):  # those that kept their season folder and their name: no raw file of a release
        group = with_companions(apart, video)
        if any((folder / one).exists() for one in group):
            log.warning("tunnel.episode_place_taken", tunnel_id=tunnel.id, video=str(video))
            continue
        for one in group:
            _move_inside(apart / one, folder / one)
    for base, _folders, _files in os.walk(apart, topdown=False):
        with suppress(OSError):  # it still holds something
            os.rmdir(base)


def _move_inside(source: Path, target: Path) -> None:
    """Move a file inside its show's folder, onto nothing.

    Args:
        source: The file.
        target: Its new place; its folders are made.

    Raises:
        OSError: It could not be moved, or something is there already.
    """
    if target.exists():
        raise FileExistsError(f"{target} is there already")
    target.parent.mkdir(parents=True, exist_ok=True)
    os.rename(source, target)
