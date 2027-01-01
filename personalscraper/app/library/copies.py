"""The copies of one medium: their facts as release tokens, their scores, and which one stays.

The index holds stream facts (container codec ids, pixels, language codes); the acquisition
ranking scores release-name tokens. This module translates the one into the other and nothing
more: :func:`~personalscraper.api.tracker.rank` over the configured criteria is the
only judge. Where a fact has several release spellings (``HEVC`` / ``x265``) or a file several
audio tracks, each is offered to ``rank()`` and its best answer is the file's score. A fact the
translation cannot read, an unknown codec included, is missing: it is never scored 0.

Nothing here deletes: :meth:`LibraryDeletion.delete_lesser_copies
<personalscraper.app.library.deleting.LibraryDeletion.delete_lesser_copies>` does.
"""

from __future__ import annotations

import os
import re
import unicodedata
from collections.abc import Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from enum import StrEnum
from itertools import product
from pathlib import Path, PurePath, PurePosixPath
from typing import Final

from personalscraper.api.tracker import RankingConfig, TrackerResult, rank
from personalscraper.app.library.deletion import PlexOutcome
from personalscraper.core.clips import Kind, judge_videos
from personalscraper.core.languages import language_code
from personalscraper.core.media_types import (
    SUBTITLE_EXTENSIONS,
    VIDEO_EXTENSIONS,
    is_sample_path,
    is_trailer_path,
)
from personalscraper.core.path_forms import after_prefix
from personalscraper.core.sidecar_subtitles import SUBTITLE_FOLDERS, subtitles_of, unplaced
from personalscraper.core.sidecar_subtitles import Subtitle as _Subtitle
from personalscraper.core.sidecar_subtitles import owner_of as _owner
from personalscraper.core.sidecar_subtitles import read_name as _sidecar
from personalscraper.core.track_titles import SaidLanguage
from personalscraper.core.units import ByteSize
from personalscraper.core.video_codecs import written_codec
from personalscraper.core.video_length import end_is_read
from personalscraper.i18n import t_code
from personalscraper.indexer.duplicates import IndexCopy, IndexFile, IndexStream
from personalscraper.indexer.library_view import audio_language, shown_language
from personalscraper.indexer.release_linker import parse_episode_span
from personalscraper.scraper.episode_manager import is_untitled_special, may_be_another_special

__all__ = [
    "CopyReport",
    "CopyVerdict",
    "FactWord",
    "FileFacts",
    "AudioTrack",
    "FolderContent",
    "GroupReport",
    "KeptWhole",
    "SubtitleTrack",
    "companions",
    "french_subtitle_among",
    "VideoTracks",
    "indexed_videos",
    "is_video",
    "read_folder",
    "settle",
    "tracks_of",
    "translate",
]


class KeptWhole(StrEnum):
    """Why a group is kept whole: no copy of it is deleted."""

    AMBIGUOUS = "ambiguous"
    """Another index row holds the id."""
    DISK_UNMOUNTED = "disk_unmounted"
    """A copy is on a disk the index says is not mounted."""
    FOLDER_UNRESOLVED = "folder_unresolved"
    """A folder is not a plain directory of a mounted volume, or two copies are one directory."""
    ANOTHER_MEDIUM = "another_medium"
    """The NFO in one of the folders names another medium: the library must be indexed first."""
    FOLDER_SHARED = "folder_shared"
    """Another index row holds files in one of the folders."""
    FILES_DIFFER = "files_differ"
    """The videos on disk are not those the index holds (or one is reached through a symlink)."""
    OTHER_FILES = "other_files"
    """A lesser copy holds a file that is neither its video nor disposable beside it."""
    EPISODES_DIFFER = "episodes_differ"
    """A show's copies hold different episodes."""
    DURATIONS_DIFFER = "durations_differ"
    """Two copies of one video differ in duration by more than 5 %, or the one to keep, whose end cannot be read on the
    disk, runs more than 30 s shorter: one may be truncated."""
    SEVERAL_VIDEOS = "several_videos"
    """A copy holds more than one video of the film, or of one episode."""
    FACTS_MISSING = "facts_missing"
    """A fact the ranking is fed with is absent or unreadable."""
    TIE = "tie"
    """The best copies score the same."""
    MIXED = "mixed"
    """The copy with the best total scores lower than another on one episode."""
    AUDIO_LANGUAGE_LOST = "audio_language_lost"
    """A lesser copy holds an audio language the best one lacks."""
    FRENCH_SUBTITLE_LOST = "french_subtitle_lost"
    """A lesser copy may hold a French subtitle the best one, without French audio, lacks."""
    LESSER_HEAVIER = "lesser_heavier"
    """A lesser copy's film, or one of its episodes, weighs more than the best one's: that a lighter download is
    preferred deletes nothing."""
    SEED_OWED = "seed_owed"
    """A lesser copy still owes seeding to a tracker."""
    # The next ones keep files of one episode inside one folder (``episode_copies.py``).
    RANGES_DIFFER = "ranges_differ"
    """One covers several episodes and another does not cover the same ones."""
    NAME_UNSURE = "name_unsure"
    """A name does not say for certain which episodes it holds."""
    PARTS = "parts"
    """A name says a part of a work, and another does not say the same one."""
    TITLES_DIFFER = "titles_differ"
    """Different content under different titles: they may be two episodes."""
    TITLE_UNKNOWN = "title_unknown"
    """The same content under two titles, and nothing says which one the show gives."""
    DAMAGED = "damaged"
    """The file that would stay is damaged or cut."""
    UNREAD = "unread"
    """The file that would stay cannot be read."""


class CopyVerdict(StrEnum):
    """What happens, or happened, to one copy."""

    KEEP = "keep"
    DELETE = "delete"
    DELETED = "deleted"
    FAILED = "failed"
    DIFFERS = "differs"
    """It was to go as another file's content, and comparing them byte for byte says otherwise: kept."""
    KEPT = "kept"
    """Its group is kept whole."""


@dataclass(frozen=True)
class FileFacts:
    """One video file of a copy, translated for the ranking.

    Attributes:
        name: Its path below the media folder.
        episode: ``(season, first, last)`` for an episode's file, else ``None``.
        resolution: ``"2160p"``, ``"1080p"``, ``"720p"``, ``"480p"``, or ``None``.
        codec: The video codec's release token, or ``None``.
        audio: Each audio track's codec token.
        language: ``"MULTI"``, ``"FRENCH"``, ``"VOSTFR"``, ``"VO"``, or ``None``.
        format: The file's extension.
        size_bytes: Its size.
        duration_ms: Its duration, or ``None``; compared between copies, never scored.
        audio_languages: The languages its audio tracks name.
        audio_unnamed: Whether one of its audio tracks names no language.
        subtitle_languages: Its subtitles' languages, embedded and beside it (``"?"`` when unnamed).
        may_hold_french_subtitle: A subtitle of it is French, or names no language.
        holds_french_subtitle: A subtitle of it is known French and not forced.
        missing: What could not be read, or ``None``.
        score: The ranking's score, ``None`` while something is missing.
    """

    name: str
    episode: tuple[int, int, int] | None
    resolution: str | None
    codec: str | None
    audio: tuple[str, ...]
    language: str | None
    format: str
    size_bytes: int
    duration_ms: int | None
    audio_languages: frozenset[str]
    audio_unnamed: bool
    subtitle_languages: frozenset[str]
    may_hold_french_subtitle: bool
    holds_french_subtitle: bool
    missing: str | None
    score: int | None


@dataclass(frozen=True)
class CopyReport:
    """One copy of a group.

    Attributes:
        folder: ``"<disk label>:<category>/<media folder>"``.
        verdict: What happens, or happened, to it.
        files: Its video files, translated.
    """

    folder: str
    verdict: CopyVerdict
    files: tuple[FileFacts, ...]

    @property
    def score(self) -> int | None:
        """The sum of its files' scores, ``None`` when one has none or it holds no video."""
        scores = [one.score for one in self.files]
        known = [score for score in scores if score is not None]
        return sum(known) if scores and len(known) == len(scores) else None


@dataclass(frozen=True)
class GroupReport:
    """One medium held in several folders by one index row.

    Attributes:
        provider: ``"tvdb"`` or ``"tmdb"``.
        provider_id: The id at that provider.
        item_id: Its index row.
        title: The row's title.
        reason: Why it is kept whole, ``None`` when a copy is chosen.
        detail: What the reason is about (a file, a folder, a language), or ``None``.
        copies: Its copies.
        plex: How Plex was told, ``None`` when nothing was deleted.
    """

    provider: str
    provider_id: str
    item_id: int
    title: str
    reason: KeptWhole | None
    detail: str | None
    copies: tuple[CopyReport, ...]
    plex: PlexOutcome | None = None


@dataclass(frozen=True)
class FolderContent:
    """What a media folder holds on disk that a deletion must account for.

    Attributes:
        videos: Each video's path below the folder (NFC) and its size.
        subtitles: Each subtitle file's path below the folder (NFC).
        modified: Each video's modification time on disk, in whole seconds.
        others: Every other file a deletion would lose (NFC), sorted.
        files: Every file of the folder but macOS's own (NFC): its size, and its modification time in whole seconds.
        hints: Those of *others* that only tell Plex who their folder is: nothing is lost with the folder.
        changed: Each video's change time on disk, in whole seconds.
    """

    videos: Mapping[str, int]
    subtitles: tuple[str, ...]
    modified: Mapping[str, int]
    others: tuple[str, ...]
    files: Mapping[str, tuple[int, int]] = field(default_factory=dict)
    hints: frozenset[str] = frozenset()
    changed: Mapping[str, int] = field(default_factory=dict)


def changed_since_read(changed_s: int, file: IndexFile) -> bool:
    """Whether a video changed on the disk after its streams were read.

    A copy carries its source's modification time over; the change time is the disk's own, and moves.

    Args:
        changed_s: Its change time on the disk now, in whole seconds.
        file: Its index row.

    Returns:
        Whether it did; ``False`` for a row that says no reading time, which is ``stale`` on its own.
    """
    return file.read_at is not None and changed_s > file.read_at


#: The file the application writes in each folder it scrapes, and the lines of it that only say who the folder is. A
#: line of another kind (an episode placed by hand) is work a deletion would lose.
_PLEX_HINT: Final[str] = ".plexmatch"
_PLEX_IDENTITY: Final[frozenset[str]] = frozenset({"title", "show", "year", "tvdbid", "tmdbid", "imdbid", "guid"})

#: How far apart, in percent of the shorter, two copies of one video may run and still be compared.
_DURATION_TOLERANCE_PERCENT: Final[int] = 5
#: How much shorter than a copy that would go a kept video may run when its end is not read on the disk.
_UNREAD_END_MS: Final[int] = 30_000

#: What is missing of a file one of whose audio tracks names no language.
_UNNAMED_AUDIO: Final[str] = "audio language not named"
_STALE: Final[str] = "streams read since the file changed"


class FactWord(StrEnum):
    """The words a person reads of a fact a file lacks (``cli_library.keep_best_copy.fact``)."""

    VIDEO = "video"
    VIDEO_CODEC = "video_codec"
    AUDIO = "audio"
    AUDIO_CODEC = "audio_codec"
    AUDIO_LANGUAGE = "audio_language"
    DURATION = "duration"
    EPISODE = "episode"
    OUTDATED = "outdated"


#: Each fact a file may lack, and its words. A codec's is followed by its id.
_FACT_WORDS: Final[dict[str, FactWord]] = {
    "video": FactWord.VIDEO,
    "audio": FactWord.AUDIO,
    "duration": FactWord.DURATION,
    "episode": FactWord.EPISODE,
    _UNNAMED_AUDIO: FactWord.AUDIO_LANGUAGE,
    _STALE: FactWord.OUTDATED,
}
_CODEC_FACTS: Final[dict[str, FactWord]] = {"video codec ": FactWord.VIDEO_CODEC, "audio codec ": FactWord.AUDIO_CODEC}

#: What may go with a deleted copy beside its videos: its metadata, artwork and subtitles. An
#: allow-list: an unknown file (external audio, disc image, archive) keeps the group whole.
_DISPOSABLE_EXTENSIONS: Final[frozenset[str]] = SUBTITLE_EXTENSIONS | frozenset(
    {"nfo", "txt", "jpg", "jpeg", "png", "gif", "webp", "bmp", "tbn"}
)

#: From what size a file of an unknown kind may be the medium's video.
_MAY_BE_A_VIDEO_BYTES: Final[int] = 50 * 1024 * 1024

#: A video codec id (casefolded) and the release spellings it answers to, the shown one first.
_HEVC: Final[tuple[str, ...]] = ("HEVC", "x265", "H265", "H.265")
_AVC: Final[tuple[str, ...]] = ("x264", "H264", "H.264")
_MPEG4: Final[tuple[str, ...]] = ("XviD", "DivX")
_DIVX: Final[tuple[str, ...]] = ("DivX", "XviD")
#: What a Matroska file writes ahead of the FourCC it wraps; alone, it names no codec.
_VFW_WRAPPER: Final[str] = "v_ms/vfw/fourcc / "
_VIDEO_CODECS: Final[Mapping[str, tuple[str, ...]]] = {
    **dict.fromkeys(("v_mpegh/iso/hevc", "hevc", "hvc1", "hev1", "dvh1", "dvhe", "36"), _HEVC),
    **dict.fromkeys(("v_mpeg4/iso/avc", "avc", "avc1", "avc3", "h264", "27"), _AVC),
    **dict.fromkeys(("v_av1", "av01", "av1"), ("AV1",)),
    **dict.fromkeys(("v_vp9", "vp09", "vp9"), ("VP9",)),
    **dict.fromkeys(("v_mpeg2", "mpeg-2 video", "2"), ("MPEG2",)),
    **dict.fromkeys(("v_mpeg4/iso/sp", "v_mpeg4/iso/asp", "v_mpeg4/iso/ap", "mp4v-20", "xvid"), _MPEG4),
    **dict.fromkeys(("divx", "dx50"), _DIVX),
    **dict.fromkeys(("wvc1", "vc-1"), ("VC-1",)),
    **dict.fromkeys(("div3", "mp43"), ("DivX",)),
    "mp42": ("MSMPEG4v2",),
    "mpeg video": ("MPEG1",),
    "4": ("VP6",),
    "7": ("x264", "H264", "H.264"),
}

_TRUEHD: Final[tuple[str, ...]] = ("TrueHD",)
_DTS: Final[tuple[str, ...]] = ("DTS",)
_DTS_HD: Final[tuple[str, ...]] = ("DTS-HD", "DTSHD")
_AC3: Final[tuple[str, ...]] = ("AC3", "DD5.1")
_EAC3: Final[tuple[str, ...]] = ("DDP", "DDP5.1", "EAC3")
_AAC: Final[tuple[str, ...]] = ("AAC",)
_MP3: Final[tuple[str, ...]] = ("MP3",)
_PCM: Final[tuple[str, ...]] = ("PCM",)
_AUDIO_CODECS: Final[Mapping[str, tuple[str, ...]]] = {
    **dict.fromkeys(("a_truehd", "a_mlp", "mlpa", "131"), _TRUEHD),
    **dict.fromkeys(("a_dts", "a_dts/express", "dtsc", "dts", "2001", "130"), _DTS),
    **dict.fromkeys(("a_dts/lossless", "dtsh", "dtsl", "134"), _DTS_HD),
    **dict.fromkeys(("a_ac3", "a_ac3/bsid9", "a_ac3/bsid10", "ac-3", "2000", "129"), _AC3),
    **dict.fromkeys(("a_eac3", "a_ac3+", "ec-3", "e-ac-3", "135"), _EAC3),
    **dict.fromkeys(("a_aac", "ff", "15"), _AAC),
    **dict.fromkeys(("a_mpeg/l3", "mp4a-6b", "55", "2"), _MP3),
    **dict.fromkeys(("a_mpeg/l2", "50", "3", "4", "mpeg audio"), ("MP2",)),
    "161": ("WMA",),
    "10-2": _AAC,
    **dict.fromkeys(("a_flac", "flac"), ("FLAC",)),
    **dict.fromkeys(("a_opus", "opus"), ("Opus",)),
    **dict.fromkeys(("a_vorbis", "vorbis"), ("Vorbis",)),
    **dict.fromkeys(("a_pcm/int/lit", "a_pcm/int/big", "a_pcm/float/ieee", "1"), _PCM),
}
#: Codec ids that carry a profile suffix.
_AUDIO_PREFIXES: Final[tuple[tuple[str, tuple[str, ...]], ...]] = (
    ("a_aac/", _AAC),
    ("a_aac-", _AAC),
    ("mp4a-40", _AAC),
)

#: What may follow a video's name in the name of a file of its own: a language, a flag, a picture's word.
_COMPANION_TAIL: Final = re.compile(
    r"(?:[._](?:[a-z]{2,8}(?:-[a-z]{2,4})?|\d))*(?:-(?:thumb|poster|fanart|banner|mediainfo))?", re.IGNORECASE
)


def _is_extra(path: PurePosixPath) -> bool:
    """Whether a path below a media folder is a trailer or a sample."""
    return is_trailer_path(PurePath(), path) or is_sample_path(PurePath(), path)


def is_disposable(name: str) -> bool:
    """Whether a file below a media folder, not one of its videos, may go with the copy.

    Args:
        name: The path below the media folder.

    Returns:
        Whether it is metadata, artwork, a subtitle, a trailer, a sample or macOS's own file.
    """
    path = PurePosixPath(name)
    extension = path.suffix.lstrip(".").casefold()
    if path.name == ".DS_Store" or path.name.startswith("._") or extension in _DISPOSABLE_EXTENSIONS:
        return True
    return extension in VIDEO_EXTENSIONS and _is_extra(path)


def holds_video(name: str, size: int) -> bool:
    """Whether a file below a media folder is, or may be, the medium's video: never deleted on a guess.

    Args:
        name: The path below the media folder.
        size: Its size: a large file of an unknown kind (a disc image, an archive) may be the film.

    Returns:
        Whether it may be.
    """
    if is_disposable(name):
        return False
    return PurePosixPath(name).suffix.lstrip(".").casefold() in VIDEO_EXTENSIONS or size >= _MAY_BE_A_VIDEO_BYTES


def is_video(name: str) -> bool:
    """Whether a path below a media folder is the medium's video: no trailer, sample or hidden file.

    Args:
        name: The path below the media folder.

    Returns:
        Whether a copy must account for it.
    """
    path = PurePosixPath(name)
    if any(part.startswith(".") for part in path.parts) or _is_extra(path):
        return False
    return path.suffix.lstrip(".").casefold() in VIDEO_EXTENSIONS


def indexed_videos(copy: IndexCopy) -> dict[str, int]:
    """The videos the index holds for a copy.

    Args:
        copy: The copy.

    Returns:
        Each video's path below the folder and its indexed size.
    """
    return {one.name: one.size_bytes for one in copy.files if is_video(one.name)}


def listed(directory: Path) -> Iterator[tuple[str, Path]]:
    """List every file below a media folder.

    Args:
        directory: The media folder.

    Yields:
        Each file's path below the folder (NFC), and itself.

    Raises:
        OSError: A directory cannot be read, or a sub folder is a symlink.
    """

    def failed(error: OSError) -> None:
        raise error

    for current, folders, names in os.walk(directory, onerror=failed):
        base = Path(current)
        if any((base / folder).is_symlink() for folder in folders):
            raise OSError(f"a symlinked folder below {directory}")
        for name in names:
            yield unicodedata.normalize("NFC", (base / name).relative_to(directory).as_posix()), base / name


def _only_says_who_its_folder_is(path: Path) -> bool:
    """Whether a « .plexmatch » holds nothing but the identity of the folder it is in.

    Args:
        path: The file.

    Returns:
        ``True`` when each of its lines is blank, a comment or an identity; ``False`` when one is not, or it cannot
        be read.
    """
    try:
        if path.is_symlink():
            return False
        lines = [line.strip() for line in path.read_text(encoding="utf-8-sig").splitlines()]
    except (OSError, UnicodeError):
        return False
    return all(
        not line or line.startswith("#") or line.partition(":")[0].strip().casefold() in _PLEX_IDENTITY
        for line in lines
    )


def read_folder(directory: Path) -> FolderContent | None:
    """Read what a media folder holds on disk: its videos, its subtitles and what else would be lost.

    Args:
        directory: The media folder.

    Returns:
        Its content, or ``None`` when it cannot be read whole: an unreadable directory, a
        symlinked sub folder, or a video that is a symlink (its bytes are somewhere else).
    """
    videos: dict[str, int] = {}
    changed: dict[str, int] = {}
    subtitles: list[str] = []
    modified: dict[str, int] = {}
    others: list[str] = []
    hints: set[str] = set()
    files: dict[str, tuple[int, int]] = {}
    try:
        for relative, path in listed(directory):
            if path.name != ".DS_Store" and not path.name.startswith("._"):
                found = path.lstat()
                files[relative] = (found.st_size, found.st_mtime_ns // 1_000_000_000)
            if is_video(relative):
                if path.is_symlink():
                    return None
                videos[relative], modified[relative] = files[relative]
                changed[relative] = int(path.lstat().st_ctime)
            elif not path.name.startswith(".") and path.suffix.lstrip(".").casefold() in SUBTITLE_EXTENSIONS:
                subtitles.append(relative)
            elif not is_disposable(relative):
                others.append(relative)
                if path.name == _PLEX_HINT and _only_says_who_its_folder_is(path):
                    hints.add(relative)
    except OSError:
        return None
    # A video named as a clip that may be the film is no copy's leftover: said, it keeps the copy whole.
    kinds = judge_videos(
        directory.name,
        {
            PurePosixPath(name): size
            for name, (size, _) in files.items()
            if PurePosixPath(name).suffix.lstrip(".").casefold() in VIDEO_EXTENSIONS
        },
        film_beside=bool(others),
    )
    others += [str(one) for one, kind in kinds.items() if kind is not Kind.CLIP and str(one) not in {*videos, *others}]
    return FolderContent(
        videos=videos,
        subtitles=tuple(sorted(subtitles)),
        modified=modified,
        others=tuple(sorted(others)),
        files=files,
        hints=frozenset(hints),
        changed=changed,
    )


def names_on_disk(root: Path, directory: Path) -> frozenset[str] | None:
    """The files still in a media folder, after a deletion that did not remove it.

    Args:
        root: The disk's root.
        directory: The media folder.

    Returns:
        Their paths below the folder (NFC), none of them a listed entry that cannot be
        reached; ``None`` when the disk or the folder cannot be read.
    """

    def failed(error: OSError) -> None:
        raise error

    try:
        if not root.is_dir():
            return None
        if not os.path.lexists(directory):
            return frozenset()
        return frozenset(
            unicodedata.normalize("NFC", (Path(current) / name).relative_to(directory).as_posix())
            for current, _folders, names in os.walk(directory, onerror=failed)
            for name in names
            if os.path.lexists(Path(current) / name)
        )
    except OSError:
        return None


def unaccounted(reports: Sequence[CopyReport], contents: Sequence[FolderContent | None], best: int) -> str | None:
    """The first file a lesser copy holds that its deletion would lose, ``None`` when none does.

    Args:
        reports: The copies.
        contents: Their folders on disk, in the same order.
        best: The index of the copy kept, which may hold anything.

    Returns:
        ``"<folder>/<file>"``, or ``None``.
    """
    return next(
        (
            f"{report.folder}/{name}"
            for index, (report, content) in enumerate(zip(reports, contents, strict=True))
            if index != best and content is not None
            for name in content.others
            if name not in content.hints
        ),
        None,
    )


def frame_size_name(width: int, height: int) -> str:
    """Name a frame size: a cropped film keeps its width, a 4:3 one its height."""
    if width >= 3800 or height >= 2100:
        return "2160p"
    if width >= 1900 or height >= 1060:
        return "1080p"
    return "720p" if width >= 1260 or height >= 700 else "480p"


def _sidecars(content: FolderContent, kind: str) -> dict[str, list[_Subtitle]]:
    """The subtitle files that go with each video of a folder (:func:`~.sidecar_subtitles.subtitles_of`)."""
    return subtitles_of(content.videos, content.subtitles, kind)


def companions(directory: Path, video: str, *, ignoring: Collection[str] = ()) -> list[Path]:
    """The files that go with one video of a folder and with no other: its NFO, subtitles, thumbnail.

    A subtitle in the folder's ``Subs/`` or ``Subtitles/`` folder goes likewise, named as one lying beside the video
    would be (:mod:`~personalscraper.core.sidecar_subtitles`); none of a folder there that holds a video.

    Every other video lying there owns what is named after it, one that goes too included: each takes only its own,
    and only once it is gone or about to. A file is a video's own when it is named exactly after it, followed by
    no more than a language, a flag or a picture's word: « S01E01-E02.nfo » is not « S01E01 »'s.

    Args:
        directory: The folder the video lies in.
        video: The video's filename, there or just removed.
        ignoring: Videos that are no owners.

    Returns:
        Them, sorted; none while another video of the same stem lies there.

    Raises:
        OSError: The folder cannot be listed.
    """
    listing = sorted(directory.iterdir())
    name = unicodedata.normalize("NFC", video)
    own = PurePosixPath(name).stem
    spared = {unicodedata.normalize("NFC", one) for one in (*ignoring, video)}
    owners: dict[str, str] = {}
    files: list[tuple[str, Path]] = []
    for path in listing:
        if path.is_dir() and not path.is_symlink() and path.name.casefold() in SUBTITLE_FOLDERS:
            files += _subtitle_files(path)
        if path.is_dir() or path.name.startswith("."):
            continue
        found = unicodedata.normalize("NFC", path.name)
        # No video ever goes unjudged, a trailer or a sample included.
        video_like = path.suffix.lstrip(".").casefold() in VIDEO_EXTENSIONS
        if video_like or holds_video(found, path.lstat().st_size):
            if found not in spared:
                owners[PurePosixPath(found).stem] = found
        elif is_disposable(found):
            files.append((PurePosixPath(found).stem, path))
    if own in owners:
        return []
    return [
        path
        for stem, path in files
        if _owner(stem, {**owners, own: name}) == own and _COMPANION_TAIL.fullmatch(stem[len(own) :])
    ]


def _subtitle_files(folder: Path) -> list[tuple[str, Path]]:
    """The subtitle files of a subtitles folder with their stems; none when a video lies among them.

    Raises:
        OSError: The folder cannot be listed.
    """
    held = [path for path in sorted(folder.iterdir()) if not path.is_dir() and not path.name.startswith(".")]
    if any(path.suffix.lstrip(".").casefold() in VIDEO_EXTENSIONS for path in held):
        return []
    return [
        (PurePosixPath(unicodedata.normalize("NFC", path.name)).stem, path)
        for path in held
        if path.suffix.lstrip(".").casefold() in SUBTITLE_EXTENSIONS
    ]


def french_subtitle_among(files: Sequence[Path], video: str, kept: Sequence[Path], kept_video: str) -> str | None:
    """A subtitle of *video* that may be French and has no namesake beside the video kept.

    Args:
        files: The companions of the video that goes.
        video: Its filename.
        kept: The companions of the video that stays.
        kept_video: That video's filename.

    Returns:
        The subtitle's filename, or ``None``.
    """

    def suffix(path: Path, of: str) -> str:
        after = after_prefix(path.name, PurePosixPath(of).stem) or ""
        return unicodedata.normalize("NFC", after).casefold()

    there = {suffix(one, kept_video) for one in kept}
    for one in files:
        if one.suffix.lstrip(".").casefold() in SUBTITLE_EXTENSIONS and suffix(one, video) not in there:
            after = str(PurePosixPath(suffix(one, video)).with_suffix(""))
            if _sidecar(after, attached=True)[0] in ("fr", None):
                return one.name
    return None


def _episode(file: IndexFile) -> tuple[int, int, int] | None:
    """``(season, first, last)`` of an episode's file, ``None`` when index and name do not agree.

    The span is read from the name: two copies' files of one episode share one index
    release, so the index cannot tell a double episode from a single one.
    """
    span = parse_episode_span(PurePosixPath(file.name).name)
    if file.season is None or span is None or span[0] != file.episode:
        return None
    return file.season, span[0], span[1]


def _audio_spellings(codec: str | None) -> tuple[str, ...] | None:
    """The release spellings of an audio codec id, ``None`` when it is unknown."""
    raw = (written_codec(codec) or "").casefold()
    return _AUDIO_CODECS.get(raw) or next((found for start, found in _AUDIO_PREFIXES if raw.startswith(start)), None)


def _shown_audio(codec: str | None) -> str | None:
    """Name an audio codec for a person: its release token, read without the id's profile too (``FF-2`` is AAC).

    Args:
        codec: The container's codec id.

    Returns:
        The token; the id itself when it is unknown.
    """
    known = _audio_spellings(codec) or _audio_spellings((codec or "").split("-")[0])
    return known[0] if known else written_codec(codec)


def _video_facts(file: IndexFile) -> tuple[str | None, tuple[str, ...], list[str]]:
    """The file's resolution token, its video codec's spellings and what could not be read."""
    video = next((one for one in file.streams if one.kind == "video"), None)
    if video is None or video.codec is None or not video.width or not video.height:
        return None, (), ["video"]
    spellings = _VIDEO_CODECS.get((written_codec(video.codec) or "").casefold().removeprefix(_VFW_WRAPPER), ())
    missing = [] if spellings else [f"video codec {video.codec}"]
    return frame_size_name(video.width, video.height), spellings, missing


def _audio_facts(file: IndexFile) -> tuple[tuple[str, ...], tuple[str, ...], frozenset[str], list[str]]:
    """The audio tracks' shown tokens, every spelling of them, their languages and what could not be read."""
    tracks = [one for one in file.streams if one.kind == "audio"]
    shown: list[str] = []
    spellings: list[str] = []
    languages: set[str] = set()
    missing = [] if tracks else ["audio"]
    for track in tracks:
        found = _audio_spellings(track.codec)
        if found is None:
            missing.append(f"audio codec {track.codec}")
        else:
            shown.append(found[0])
            spellings.extend((*found, "Atmos") if track.is_atmos else found)
        # An unknown one is missing: never scored, never lost for certain, so no copy goes on it.
        language = audio_language(file.name, track.lang)
        if language is None:
            missing.append(_UNNAMED_AUDIO)
        else:
            languages.add(language)
    return tuple(shown), tuple(spellings), frozenset(languages), missing


def _language_token(audio_languages: frozenset[str], holds_french_subtitle: bool) -> str | None:
    """The release language marker; ``MULTI`` only when French is among several languages."""
    if not audio_languages:
        return None
    if "fr" in audio_languages:
        return "MULTI" if len(audio_languages) > 1 else "FRENCH"
    return "VOSTFR" if holds_french_subtitle else "VO"


def _score(
    ranking: RankingConfig,
    *,
    extension: str,
    resolution: str,
    codecs: Sequence[str],
    audios: Sequence[str],
    language: str,
) -> int:
    """The best score ``rank()`` gives any spelling of one file's facts; its weight says nothing of its quality."""
    resolutions = ("2160p", "4k", "uhd") if resolution == "2160p" else (resolution,)
    languages = ("VOSTFR", "SUBFRENCH") if language == "VOSTFR" else (language,)
    candidates = [
        TrackerResult(
            provider="",
            tracker_id="",
            title="",
            size=ByteSize(0),
            # No swarm to speak of: every copy gets the same, so it never decides.
            seeders=ranking.min_seeders,
            leechers=0,
            resolution=one_resolution,
            codec=one_codec,
            audio=one_audio,
            language=one_language,
            format=extension,
        )
        for one_resolution, one_codec, one_audio, one_language in product(resolutions, codecs, audios, languages)
    ]
    return max(score for _spelled, score in rank(candidates, ranking))


def _translate(file: IndexFile, sidecars: Sequence[_Subtitle], ranking: RankingConfig, kind: str) -> FileFacts:
    """Translate one video's index facts into release tokens and score them.

    Args:
        file: The video.
        sidecars: Its subtitle files.
        ranking: The configured acquisition ranking.
        kind: ``"movie"`` or ``"show"``.

    Returns:
        Its facts; ``missing`` names the first one that cannot be read, and then no score.
    """
    resolution, codecs, missing_video = _video_facts(file)
    shown, audios, audio_languages, missing_audio = _audio_facts(file)
    subtitles = [
        _Subtitle(language_code(one.lang), one.forced, certain=True) for one in file.streams if one.kind == "subtitle"
    ]
    subtitles.extend(sidecars)
    holds_french = any(one.language == "fr" and one.certain and not one.forced for one in subtitles)
    unnamed = _UNNAMED_AUDIO in missing_audio
    # A track that names no language may be the French one: the file is not said to be without it.
    language_token = None if unnamed else _language_token(audio_languages, holds_french)
    episode = _episode(file) if kind == "show" else None
    duration = next((one.duration_ms for one in file.streams if one.kind == "video"), None) or None
    missing = missing_video + missing_audio + ([] if duration else ["duration"])
    missing += ["episode"] if kind == "show" and episode is None else []
    missing += [_STALE] if file.stale else []
    extension = PurePosixPath(file.name).suffix.lstrip(".").casefold()
    score = None
    if not missing and resolution is not None and language_token is not None:
        score = _score(
            ranking,
            extension=extension,
            resolution=resolution,
            codecs=codecs,
            audios=audios,
            language=language_token,
        )
    return FileFacts(
        name=file.name,
        episode=episode,
        resolution=resolution,
        codec=codecs[0] if codecs else None,
        audio=shown,
        language=language_token,
        format=extension,
        size_bytes=file.size_bytes,
        duration_ms=duration,
        audio_languages=audio_languages,
        audio_unnamed=unnamed,
        subtitle_languages=frozenset(one.language or "?" for one in subtitles),
        may_hold_french_subtitle=any(one.language in ("fr", None) for one in subtitles),
        holds_french_subtitle=holds_french,
        missing=missing[0] if missing else None,
        score=score,
    )


def translate(
    copy: IndexCopy, content: FolderContent | None, ranking: RankingConfig, kind: str
) -> tuple[FileFacts, ...]:
    """Translate and score every video the index holds for a copy.

    Args:
        copy: The copy.
        content: Its folder on disk, ``None`` when it was not read (no subtitle file is then seen).
        ranking: The configured acquisition ranking.
        kind: ``"movie"`` or ``"show"``.

    Returns:
        Each video's facts.
    """
    videos = indexed_videos(copy)
    sidecars = _sidecars(content, kind) if content is not None else {}
    modified = content.modified if content is not None else {}
    changed = content.changed if content is not None else {}
    files = (
        # A file whose time on disk is not the indexed one was replaced since the last scan; one changed since its
        # streams were read may have been, its modification time carried over.
        replace(one, stale=True)
        if modified.get(one.name, one.mtime_ns // 1_000_000_000) != one.mtime_ns // 1_000_000_000
        or changed_since_read(changed.get(one.name, 0), one)
        else one
        for one in copy.files
        if one.name in videos
    )
    return tuple(_translate(one, sidecars.get(one.name, []), ranking, kind) for one in files)


@dataclass(frozen=True)
class AudioTrack:
    """One audio track of a video.

    Attributes:
        language: Its language's code, ``None`` when the file names none.
        codec: Its codec's release token, the file's own id when it is unknown, ``None`` when it has none.
        channels: Its channels, or ``None``.
        atmos: Whether it carries Dolby Atmos.
        original: Its file says it is the original version, and nothing says in which language.
    """

    language: str | None
    codec: str | None
    channels: int | None
    atmos: bool
    original: bool = False


@dataclass(frozen=True)
class SubtitleTrack:
    """One subtitle of a video.

    Attributes:
        language: Its language's code, ``None`` when nothing names it.
        forced: Whether it is the forced one.
        external: Whether it is a file beside the video.
        original: Its file says it is in the original language, and nothing says which.
    """

    language: str | None
    forced: bool
    external: bool
    original: bool = False


@dataclass(frozen=True)
class VideoTracks:
    """What a video holds, as the index read it.

    Attributes:
        resolution: ``"2160p"``, ``"1080p"``, ``"720p"``, ``"480p"``, or ``None``.
        codec: Its video codec's release token, the file's own id when it is unknown, or ``None``.
        audio: Its audio tracks, in order.
        subtitles: Its subtitles, those of the file then those beside it.
    """

    resolution: str | None
    codec: str | None
    audio: tuple[AudioTrack, ...]
    subtitles: tuple[SubtitleTrack, ...]


def _shown(name: str, track: IndexStream, original_language: str | None) -> SaidLanguage:
    """The language a person reads of a track, « VO » given the medium's own when it is recorded.

    Args:
        name: The video's name.
        track: The track.
        original_language: The medium's original language, or ``None`` when nothing records it.

    Returns:
        It.
    """
    said = shown_language(name, track.lang, track.lang_ietf, track.title)
    return SaidLanguage(original_language) if said.original and original_language is not None else said


def tracks_of(
    copy: IndexCopy, content: FolderContent, kind: str, original_language: str | None = None
) -> dict[str, VideoTracks]:
    """What each video of a copy holds: what a person reads of its quality.

    Args:
        copy: The copy.
        content: Its folder on disk.
        kind: ``"movie"`` or ``"show"``.
        original_language: The medium's original language, or ``None`` when nothing records it.

    Returns:
        ``{the video's path below the folder: its tracks}``. A video no pass has read, or replaced since, is left out.
    """
    sidecars = _sidecars(content, kind)
    found: dict[str, VideoTracks] = {}
    for file in copy.files:
        changed = content.modified.get(file.name) != file.mtime_ns // 1_000_000_000
        if file.unread or not file.streams or changed or not is_video(file.name):
            continue
        video = next((one for one in file.streams if one.kind == "video"), None)
        resolution, codecs, _missing = _video_facts(file)
        spoken = [(one, _shown(file.name, one, original_language)) for one in file.streams]
        found[file.name] = VideoTracks(
            resolution=resolution,
            codec=codecs[0] if codecs else (written_codec(video.codec) if video is not None else None),
            audio=tuple(
                AudioTrack(
                    language=said.code,
                    codec=_shown_audio(one.codec),
                    channels=one.channels,
                    atmos=one.is_atmos,
                    original=said.original,
                )
                for one, said in spoken
                if one.kind == "audio"
            ),
            subtitles=(
                *(
                    SubtitleTrack(said.code, one.forced, external=False, original=said.original)
                    for one, said in spoken
                    if one.kind == "subtitle"
                ),
                # A stray of a show's folder may be any episode's: :func:`unplaced_subtitles` says it.
                *(SubtitleTrack(one.language, one.forced, external=True) for one in sidecars[file.name] if one.certain),
            ),
        )
    return found


def unplaced_subtitles(content: FolderContent, kind: str) -> tuple[SubtitleTrack, ...]:
    """The subtitle files of a show's folder that no episode is known to go with.

    Args:
        content: The folder on disk.
        kind: ``"movie"`` or ``"show"``.

    Returns:
        Them; none for a film, whose one video they all go with.
    """
    if kind == "movie":
        return ()
    read = unplaced(content.videos, content.subtitles)
    return tuple(SubtitleTrack(language, forced, external=True) for language, forced in read)


def _said(fact: str) -> str:
    """The words a person reads of a fact a file lacks.

    Args:
        fact: The fact, as :attr:`FileFacts.missing` names it.

    Returns:
        Them, in the person's language.
    """
    for start, words in _CODEC_FACTS.items():
        if fact.startswith(start):
            return t_code("cli_library.keep_best_copy.fact", words, codec=fact.removeprefix(start))
    return t_code("cli_library.keep_best_copy.fact", _FACT_WORDS[fact])


def _at(copy: CopyReport, name: str) -> str:
    """Where a file of a copy lies: ``"<folder>/<file>"``, the file once when it is the copy (``--in-folder``)."""
    return name if copy.folder == name else f"{copy.folder}/{name}"


def _unalike_content(copy: CopyReport, kind: str) -> tuple[KeptWhole, str] | None:
    """Why one copy's videos cannot be paired with another's, ``None`` when they can."""
    if not copy.files:
        return KeptWhole.FACTS_MISSING, f"{copy.folder}: {_said('video')}"
    unplaced = [one for one in copy.files if kind == "show" and one.episode is None]
    if unplaced:
        return KeptWhole.FACTS_MISSING, f"{_at(copy, unplaced[0].name)}: {_said('episode')}"
    if len({one.episode for one in copy.files}) != len(copy.files):
        return KeptWhole.SEVERAL_VIDEOS, copy.folder
    return None


def _durations_apart(copies: Sequence[CopyReport]) -> str | None:
    """The shortest file of the first video whose copies run too far apart, ``None`` when none does.

    Args:
        copies: Copies holding the same videos, each file's duration known.

    Returns:
        ``"<folder>/<file>"``, or ``None``.
    """
    runs: dict[tuple[int, int, int] | None, list[tuple[int, str]]] = {}
    for copy in copies:
        for one in copy.files:
            runs.setdefault(one.episode, []).append((one.duration_ms or 0, _at(copy, one.name)))
    for lengths in runs.values():
        (shortest, name), (longest, _) = min(lengths), max(lengths)
        if (longest - shortest) * 100 > shortest * _DURATION_TOLERANCE_PERCENT:
            return name
    return None


def _short_unseen(best: CopyReport, copies: Sequence[CopyReport]) -> str | None:
    """A video to keep that may be cut without it showing: its end is not read, and it runs shorter than one to go.

    Args:
        best: The copy that would stay.
        copies: The group's copies, each file's duration known.

    Returns:
        ``"<folder>/<file>"`` of that video, or ``None``.
    """
    kept = {one.episode: one for one in best.files}
    return next(
        (
            _at(best, stays.name)
            for copy in copies
            for one in copy.files
            if not end_is_read((stays := kept[one.episode]).name)
            and (one.duration_ms or 0) - (stays.duration_ms or 0) > _UNREAD_END_MS
        ),
        None,
    )


def _specials_apart(copies: Sequence[CopyReport]) -> str | None:
    """The first special whose copies are not known to be one: they share a number, not their words.

    Args:
        copies: Copies holding the same episodes.

    Returns:
        ``"<folder>/<file>"``, or ``None``.
    """
    first = {one.episode: one.name for one in copies[0].files}
    return next(
        (
            _at(copy, one.name)
            for copy in copies[1:]
            for one in copy.files
            if one.episode is not None
            and (
                may_be_another_special(PurePosixPath(first[one.episode]).name, PurePosixPath(one.name).name)
                or is_untitled_special(PurePosixPath(one.name).name)
            )
        ),
        None,
    )


def _not_comparable(copies: Sequence[CopyReport], kind: str) -> tuple[KeptWhole, str | None] | None:
    """Why the copies cannot be compared file by file (content, facts, durations), ``None`` when they can."""
    for copy in copies:
        unalike = _unalike_content(copy, kind)
        if unalike is not None:
            return unalike
    held = [{one.episode for one in copy.files} for copy in copies]
    if any(episodes != held[0] for episodes in held):
        return KeptWhole.EPISODES_DIFFER, None
    apart = _specials_apart(copies)
    if apart is not None:
        return KeptWhole.EPISODES_DIFFER, apart
    for copy in copies:
        for one in copy.files:
            if one.missing is not None:
                return KeptWhole.FACTS_MISSING, f"{_at(copy, one.name)}: {_said(one.missing)}"
    apart = _durations_apart(copies)
    return None if apart is None else (KeptWhole.DURATIONS_DIFFER, apart)


def _would_lose(best: CopyReport, other: CopyReport) -> tuple[KeptWhole, str] | None:
    """What deleting *other* would lose that *best* does not hold, ``None`` when nothing."""
    kept_by_episode = {one.episode: one for one in best.files}
    for one in other.files:
        kept = kept_by_episode[one.episode]
        if (one.score or 0) > (kept.score or 0):
            return KeptWhole.MIXED, _at(other, one.name)
        lost = one.audio_languages - kept.audio_languages
        if lost:
            return KeptWhole.AUDIO_LANGUAGE_LOST, f"{other.folder}: {', '.join(sorted(lost))}"
        if "fr" not in kept.audio_languages and one.may_hold_french_subtitle and not kept.holds_french_subtitle:
            return KeptWhole.FRENCH_SUBTITLE_LOST, _at(other, one.name)
    return None


def settle(copies: Sequence[CopyReport], kind: str) -> tuple[int | None, KeptWhole | None, str | None]:
    """Choose the copy that stays, or say why none can be chosen.

    A copy is chosen when its total is the one highest, it scores at least as much as every
    other on each episode, and no other holds an audio language it lacks, nor (when it has no
    French audio) a French subtitle it lacks, nor a heavier film or episode: the ranking says what to
    download, and a heavier video is not deleted on its word alone.

    Args:
        copies: The group's copies, translated.
        kind: ``"movie"`` or ``"show"``.

    Returns:
        ``(index of the copy kept, None, None)``, or ``(None, reason, detail)``.
    """
    unalike = _not_comparable(copies, kind)
    if unalike is not None:
        return None, *unalike
    totals = [copy.score or 0 for copy in copies]
    if totals.count(max(totals)) > 1:
        return None, KeptWhole.TIE, None
    best = totals.index(max(totals))
    cut = _short_unseen(copies[best], copies)
    if cut is not None:
        return None, KeptWhole.DURATIONS_DIFFER, cut
    for index, other in enumerate(copies):
        loss = None if index == best else _would_lose(copies[best], other)
        if loss is not None:
            return None, *loss
    # File by file: the size gave points to the heavier one, so none is deleted that was kept for them.
    weights = {one.episode: one.size_bytes for one in copies[best].files}
    for other in copies:
        for one in other.files:
            if one.size_bytes > weights[one.episode]:
                return None, KeptWhole.LESSER_HEAVIER, _at(other, one.name)
    return best, None, None
