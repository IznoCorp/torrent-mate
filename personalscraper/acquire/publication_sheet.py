"""The sheet of a publication: everything it would send except the ``.torrent`` itself.

:func:`build_sheet` builds it from what the machine knows: the release's name and files, the medium
the library names, the file's headers and the tracker's own rules. It calls no tracker and no
torrent client itself; the publisher's ``check`` may read the tracker's rules, for a sheet nothing
else stops. What TorrentMate refuses to send is said as issues, a closed list: a doubtful field is an
issue, never a default. The sheet's digest says whether what is sent is what was read.

Nothing here imports ``app/`` or the indexer: the medium and the file's streams come through ports.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, replace
from importlib import resources
from pathlib import Path, PurePosixPath
from string import Template
from typing import TYPE_CHECKING, Final, Protocol, cast, get_args

from guessit import guessit

from personalscraper.acquire.domain import CrossSeedUploadIssue
from personalscraper.api.tracker._language import parse_language
from personalscraper.api.tracker._publish import AudioTrack, Publication, ReleaseNamer
from personalscraper.api.tracker._quality import after_title, parse_title_quality
from personalscraper.conf import ids
from personalscraper.core.languages import language_code
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.api.torrent._base import TorrentItem
    from personalscraper.api.tracker._publish import TorrentPublisher
    from personalscraper.core.identity import MediaRef

__all__ = [
    "IDENTITY_ISSUES",
    "UPLOAD_ISSUES",
    "FileStreams",
    "PublicationSheet",
    "SheetMedium",
    "SheetMediumReader",
    "StreamTrack",
    "as_draft",
    "build_sheet",
    "draft_issues",
    "release_layout",
]

log = get_logger("acquire.publication_sheet")

#: Every issue code, in the order a sheet lists them: why TorrentMate sends nothing. ``sheet_changed``,
#: ``already_there``, ``conditions_changed``, ``interrupted``, ``drafts_full`` and ``draft_there`` are
#: said by the publication, not by the sheet.
UPLOAD_ISSUES: Final[tuple[CrossSeedUploadIssue, ...]] = get_args(CrossSeedUploadIssue)

_VIDEO_EXTENSIONS: Final = frozenset(
    {".mkv", ".mp4", ".m4v", ".avi", ".ts", ".m2ts", ".iso", ".vob", ".mov", ".wmv", ".mpg", ".mpeg"}
)
#: What a draft may lack: it is what one fills in on the site (O-4). The name's missing audio codec is
#: one: the title is edited there, and the draft keeps the source and resolution the sheet read.
_FILLED_ON_THE_SITE: Final[frozenset[CrossSeedUploadIssue]] = frozenset(
    {"category_unknown", "language_unknown", "quality_unknown", "audio_codec_unknown"}
)
#: What no person can settle on the sheet they read: the medium itself is in doubt.
IDENTITY_ISSUES: Final[frozenset[CrossSeedUploadIssue]] = frozenset({"correction_unfinished", "other_medium_named"})
#: An episode's number, which no film's release bears.
_EPISODE: Final = re.compile(r"(?<![0-9A-Za-z])S\d{1,2}E\d{1,3}(?!\d)", re.IGNORECASE)
_SUBTITLE_EXTENSIONS: Final = frozenset({".srt", ".ass", ".ssa", ".sub", ".vtt"})
_ARCHIVE: Final = re.compile(r"\.(?:rar|r\d{2,3}|zip|z\d{2}|7z|tar|tgz|gz|bz2|xz)$|\.(?:7z|zip)\.\d{3}$", re.IGNORECASE)
#: Name tokens of a camera, telesync, telecine or screener copy.
_FORBIDDEN_SOURCES: Final = frozenset(
    ("CAM", "CAMRIP", "HDCAM", "TS", "HDTS", "TSRIP", "TELESYNC", "TC", "HDTC", "TELECINE")
    + ("SCR", "SCREENER", "DVDSCR", "BDSCR", "WEBSCR", "DVDSCREENER", "WORKPRINT")
)
#: Name tags that promise French audio.
_FRENCH_AUDIO_TAGS: Final = frozenset({"VFF", "VFQ", "VFI", "VOF", "TRUEFRENCH", "FRENCH"})
#: Name tags that promise French subtitles over another audio.
_FRENCH_SUBTITLE_TAGS: Final = frozenset({"VOSTFR", "SUBFRENCH"})
#: Tokens of a subtitle file's name that say it is French.
_FRENCH_FILE_TOKENS: Final = frozenset({"fr", "fre", "fra", "french", "vostfr", "vff", "vfq"})
#: Tokens of a subtitle file's name that say it holds the forced lines only.
_FORCED_TOKENS: Final = frozenset({"forced", "forces", "forc\u00e9", "forc\u00e9s"})  # french-ok: names of files
#: The codec each codec tag of a name promises.
_NAMED_CODECS: Final = {
    "x264": "avc",
    "h264": "avc",
    "avc": "avc",
    "x265": "hevc",
    "h265": "hevc",
    "hevc": "hevc",
    "av1": "av1",
    "xvid": "mpeg4",
    "divx": "mpeg4",
}
#: What MediaInfo calls each of those codecs, by container: Matroska's, MP4's, AVI's codes and the
#: transport stream's numbers.
_TRACK_CODECS: Final = {
    "avc": re.compile(r"avc|h264|^27$"),
    "hevc": re.compile(r"hevc|^(?:hev|hvc|dvh)|^36$"),
    "av1": re.compile(r"av1|av01"),
    "mpeg4": re.compile(r"xvid|divx|dx50|div[34]|mp4v|iso/asp|mpeg-4 visual"),
}
#: The widths and heights of a video each resolution tag names. An encode crops the bars away: a
#: wide picture keeps the width, a narrow one (4:3, 1.66) the height.
_UHD: Final = (range(3600, 4097), range(2080, 2177))
_SIZES: Final = {
    "2160p": _UHD,
    "4k": _UHD,
    "uhd": _UHD,
    "1080p": (range(1800, 2049), range(1040, 1089)),
    "720p": (range(1200, 1367), range(696, 737)),
    "480p": (range(600, 961), range(460, 489)),
}
#: A resolution said by its line count, which wins over ``4K`` and ``UHD``.
_LINE_COUNT: Final = re.compile(r"\b(2160p|1080p|720p|480p)\b", re.IGNORECASE)
#: MediaInfo's line holding the full path of the file.
_COMPLETE_NAME: Final = re.compile(r"^(Complete name\s*:\s*).*$", re.MULTILINE)
#: Most bytes read of a release's NFO: far above any tracker's limit.
_NFO_READ_BOUND: Final = 16 * 1024 * 1024
_DEFAULT_DESCRIPTION_LANGUAGE: Final = "fr"
_UNSAID: Final = "—"
#: A TMDB poster link: TMDB is among the image hosts C411's guide allows. The NFO also names TVDB artwork and, for a
#: fallback, two links glued together; neither is taken.
_TMDB_POSTER: Final = re.compile(
    r"https://image\.tmdb\.org/t/p/(?P<size>original|w\d+)/(?P<file>[\w-]+\.(?:jpg|jpeg|png|webp))"
)
#: The size a presentation shows the poster at: TMDB's ``original`` is several MB, C411's cover limit is 5 MB.
_POSTER_SIZE: Final = "w500"


class StreamTrack(Protocol):
    """One stream of a media file, as the indexer's ``MediaStreamRow`` holds it."""

    @property
    def kind(self) -> str:
        """``"video"``, ``"audio"`` or ``"subtitle"``."""
        ...

    @property
    def lang(self) -> str | None:
        """The container's language tag."""
        ...

    @property
    def codec(self) -> str | None:
        """The codec."""
        ...

    @property
    def channels(self) -> int | None:
        """The audio channels."""
        ...

    @property
    def width(self) -> int | None:
        """The video width."""
        ...

    @property
    def height(self) -> int | None:
        """The video height."""
        ...

    @property
    def forced(self) -> bool | None:
        """Whether a subtitle track is a forced one."""
        ...

    @property
    def title(self) -> str | None:
        """The track's title, as its container names it."""
        ...


class FileStreams(Protocol):
    """Port: read a file's headers. The indexer's ``MediaInfoWrapper(min_size_mb=0)`` is one."""

    def extract_streams(self, path: Path) -> Sequence[StreamTrack]:
        """Return the file's streams."""
        ...

    def text_report(self, path: Path) -> str:
        """Return MediaInfo's text report of the file, which holds its full path."""
        ...


@dataclass(frozen=True)
class SheetMedium:
    """The medium a torrent holds, as the application knows it.

    Attributes:
        media_ref: Its provider ids.
        title: Its title.
        category: The library's category id of the medium, ``None`` when the library has none.
        year: Its year.
        synopsis: Its synopsis.
        poster_url: The poster URL the library's NFO names, whatever its host.
        film: Whether it is a film.
        other_titles: Its other known titles, which a release may be named by.
        former_titles: Those its folder had before it was corrected; empty when it never was.
        correcting: Its folder is being corrected, so which medium it holds is not settled.
        other_taken: The release taken names another film than the one it was asked for.
    """

    media_ref: MediaRef
    title: str
    category: str | None
    year: int | None = None
    synopsis: str | None = None
    poster_url: str | None = None
    film: bool = False
    other_titles: tuple[str | None, ...] = ()
    former_titles: tuple[str, ...] = ()
    correcting: bool = False
    other_taken: bool = False


class SheetMediumReader(Protocol):
    """Port: name the medium of a torrent."""

    def medium_of(self, info_hash: str) -> SheetMedium | None:
        """Return the medium of the torrent *info_hash*, ``None`` when nothing identifies it."""
        ...


@dataclass(frozen=True)
class PublicationSheet:
    """What a publication would send, and why it may not be sent.

    Attributes:
        publication: Everything sent but the ``.torrent``, which is built later.
        media_ref: The medium's ids, ``None`` when it is unidentified.
        issues: What TorrentMate refuses to send, in :data:`UPLOAD_ISSUES`'s order; empty when it
            may be sent.
    """

    publication: Publication
    media_ref: MediaRef | None
    issues: tuple[CrossSeedUploadIssue, ...]

    @property
    def total_size(self) -> int:
        """Return the size of every file together, in bytes."""
        return sum(size for _name, size in self.publication.files)

    @property
    def digest(self) -> str:
        """Return the hex SHA-256 of everything the sheet says would be sent."""
        sent = self.publication
        ref = self.media_ref
        content = {
            "title": sent.title,
            "category": sent.category,
            "language": sent.language,
            "source": sent.source,
            "resolution": sent.resolution,
            "nfo": hashlib.sha256(sent.nfo).hexdigest(),
            "description": sent.description,
            "files": sent.files,
            "season": sent.season,
            "episode": sent.episode,
            "audio": [[track.lang, track.title, track.codec, track.channels] for track in sent.audio],
            "mediainfo": hashlib.sha256(sent.mediainfo.encode("utf-8", "surrogatepass")).hexdigest(),
            "poster_url": sent.poster_url,
            "tmdb_id": sent.tmdb_id,
            "imdb_id": sent.imdb_id,
            "media": None if ref is None else [ref.tvdb_id, ref.tmdb_id, ref.imdb_id],
        }
        encoded = json.dumps(content, sort_keys=True, ensure_ascii=False).encode("utf-8", "surrogatepass")
        return hashlib.sha256(encoded).hexdigest()


def release_layout(files: Sequence[tuple[str, int]]) -> tuple[str, tuple[tuple[str, int], ...]]:
    """Name the release and list its files relative to it.

    The client's list holds the torrent's root folder on every entry of a multi-file torrent, and
    the file's own name for a single file. Several files with no common folder carry no name.

    Args:
        files: The client's ``(path, size)`` list.

    Returns:
        The release's original name (a single video loses its extension; ``""`` when the list
        holds none) and the files without the root folder.
    """
    parts = [name.split("/", 1) for name, _size in files]
    if parts and all(len(split) == 2 for split in parts) and len({split[0] for split in parts}) == 1:
        return parts[0][0], tuple((split[1], size) for split, (_name, size) in zip(parts, files, strict=True))
    if len(files) == 1:
        name = PurePosixPath(files[0][0])
        title = name.stem if name.suffix.lower() in _VIDEO_EXTENSIONS else name.name
        return title, tuple(files)
    return "", tuple(files)


def _videos(files: Sequence[tuple[str, int]]) -> list[tuple[str, int]]:
    """Return the release's videos, its samples left out when there is anything else."""
    videos = [(entry, size) for entry, size in files if PurePosixPath(entry).suffix.lower() in _VIDEO_EXTENSIONS]
    kept = [(entry, size) for entry, size in videos if "sample" not in _tokens(entry.lower())]
    return kept or videos


def _local_file(origin: TorrentItem, entry: str) -> Path | None:
    """Return the file of an entry, only when it is a regular file under the origin's save path."""
    if not origin.save_path:
        return None
    save = Path(origin.save_path)
    path = save / entry
    if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(save.resolve()):
        return None
    return path


def _as_list(value: object) -> list[object]:
    """Read a guessit property, which is a value, a list of them or absent."""
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _numbers(value: object) -> list[int]:
    """Read a guessit number property."""
    return [int(str(item)) for item in _as_list(value)]


def _season_and_episode(
    title: str, videos: Sequence[str]
) -> tuple[int | None, int | None, CrossSeedUploadIssue | None]:
    """Say which season and episode a series release is.

    Args:
        title: The release's name.
        videos: The video entries.

    Returns:
        ``(season, episode, issue)``: ``episode`` is ``None`` for a whole season; the issue is set
        when the release is several seasons, or when what it holds cannot be said.
    """
    named = guessit(title)
    seasons = set(_numbers(named.get("season")))
    for entry in videos:
        seasons.update(_numbers(guessit(PurePosixPath(entry).name).get("season")))
    episodes = _numbers(named.get("episode"))
    whole_series = not seasons and "Complete" in _as_list(named.get("other"))
    if len(seasons) > 1 or whole_series:
        return None, None, "several_seasons"
    if not seasons or len(episodes) > 1:
        return None, None, "kind_unsupported"
    return seasons.pop(), episodes[0] if episodes else None, None


def _tokens(text: str) -> set[str]:
    """Split a name on everything that is not a letter or a digit."""
    return {token for token in re.split(r"[\W_]+", text) if token}


def _markers(title: str) -> set[str]:
    """Return the upper-case tokens after the medium's title, so that a title word is not a tag."""
    return {token.upper() for token in _tokens(after_title(title))}


def _language_tag(title: str) -> str | None:
    """Read the name's language tag, a title word (``The French Dispatch``) left out.

    Args:
        title: The release's name.

    Returns:
        The tag, ``None`` when the name has none.
    """
    # The one language parser reads the marks after the title itself (row 857), the run of
    # marks standing just before a resolution included.
    return parse_language(title)


def _languages(tracks: Sequence[StreamTrack], kind: str) -> list[str | None]:
    """Return the language of every track of a kind, ``None`` for a track that names none."""
    return [language_code(track.lang) for track in tracks if track.kind == kind]


def _starts_with(name: str, stem: str) -> bool:
    """Tell whether *name* is *stem*, or goes on after it past a separator."""
    return bool(stem) and name.startswith(stem) and not name[len(stem) : len(stem) + 1].isalnum()


def _french_subtitled(title: str, videos: Sequence[str], files: Sequence[tuple[str, int]]) -> set[str]:
    """Return the videos a full French subtitle file of the torrent belongs to.

    A file belongs to the video with the longest name it starts with, else to the only video. Its
    language is read in what its name adds to the longer of that video's and the release's: their
    own tags and title words say nothing of it. A forced file subtitles no dialogue, and a sample's
    file subtitles the sample.

    Args:
        title: The release's name.
        videos: The video entries.
        files: The torrent's files.

    Returns:
        The video entries.
    """
    stems = {entry: unicodedata.normalize("NFC", PurePosixPath(entry).stem.lower()) for entry in videos}
    subtitled: set[str] = set()
    for name, _size in files:
        path = PurePosixPath(name)
        if path.suffix.lower() not in _SUBTITLE_EXTENSIONS:
            continue
        if "sample" in _tokens(name.lower()) - _tokens(title.lower()):
            continue
        # A name from this machine's disks may spell an accent apart from its letter.
        stem = unicodedata.normalize("NFC", path.stem.lower())
        started = [entry for entry, video in stems.items() if _starts_with(stem, video)]
        owner = max(started, key=lambda entry: len(stems[entry]), default=videos[0] if len(videos) == 1 else None)
        if owner is None:
            continue
        known = (stems[owner], unicodedata.normalize("NFC", title.lower()))
        prefix = max((before for before in known if _starts_with(stem, before)), key=len, default=None)
        added = _tokens(stem[len(prefix) :]) if prefix else _tokens(stem) - _tokens(" ".join(known))
        if not added & _FORCED_TOKENS and added & _FRENCH_FILE_TOKENS:
            subtitled.add(owner)
    return subtitled


def _language_holds(
    tag: str,
    videos: Sequence[str],
    readings: Sequence[Sequence[StreamTrack] | None],
    subtitled: set[str],
) -> bool:
    """Check the name's language tag against every video's tracks.

    Args:
        tag: The name's tag.
        videos: The video entries.
        readings: Each video's tracks, in the same order, ``None`` for one that could not be read.
        subtitled: The videos with a French subtitle file beside them.

    Returns:
        ``True`` only when every video bears the tag out.
    """
    for video, tracks in zip(videos, readings, strict=True):
        if tracks is None:
            return False
        audio = _languages(tracks, "audio")
        if tag == "MULTI":
            if "fr" not in audio or not set(audio) - {"fr", None}:
                return False
        elif tag in _FRENCH_AUDIO_TAGS:
            if "fr" not in audio:
                return False
        # Another language than French is claimed: a track that names none may be French.
        elif not audio or None in audio or "fr" in audio:
            return False
        full = [track for track in tracks if not track.forced]
        if tag in _FRENCH_SUBTITLE_TAGS and "fr" not in _languages(full, "subtitle") and video not in subtitled:
            return False
    return bool(readings)


def _resolution_holds(resolution: str, readings: Sequence[Sequence[StreamTrack] | None]) -> bool:
    """Check the name's resolution tag against every video's size.

    Args:
        resolution: The name's tag.
        readings: Each video's tracks, ``None`` for one that could not be read.

    Returns:
        ``True`` only when every video has a video track of the tag's width, or of its height and no
        wider.
    """
    widths, heights = _SIZES[resolution.lower()]
    return all(
        tracks is not None
        and any(
            track.kind == "video"
            and track.width is not None
            and (track.width in widths or (track.height in heights and track.width < widths.stop))
            for track in tracks
        )
        for tracks in readings
    )


def _codec_holds(codec: str, readings: Sequence[Sequence[StreamTrack] | None]) -> bool:
    """Check the name's codec tag against every video's codec.

    Args:
        codec: The name's tag.
        readings: Each video's tracks, ``None`` for one that could not be read.

    Returns:
        ``True`` only when no video bears another codec; a track that names none contradicts nothing.
    """
    promised = _NAMED_CODECS[re.sub(r"[-. ]", "", codec.lower())]
    for tracks in readings:
        if tracks is None:
            return False
        borne = [track.codec.lower() for track in tracks if track.kind == "video" and track.codec]
        if borne and not any(_TRACK_CODECS[promised].search(name) for name in borne):
            return False
    return True


def _without_folders(content: bytes, folders: Sequence[Path]) -> bytes:
    """Reduce every path under the machine's folders to what follows them.

    Args:
        content: An NFO.
        folders: The folders of the origin's files.

    Returns:
        The content, without the folders.
    """
    spellings = {str(spelling) for folder in folders for spelling in (folder, folder.resolve())}
    # A folder of one component (``/``) would eat every separator.
    for folder in sorted((s for s in spellings if len(Path(s).parts) > 2), key=len, reverse=True):
        encoded = folder.encode("utf-8", "surrogateescape")
        content = content.replace(encoded + b"/", b"").replace(encoded, b"")
    return content


def _report(origin: TorrentItem, main: Path | None, streams: FileStreams) -> str:
    """Return MediaInfo's text report of the main video, as the trackers ask it.

    Args:
        origin: The origin torrent.
        main: The main video, when it can be read.
        streams: The file reader.

    Returns:
        The report, its full path reduced to the file's name and no folder of the machine left in it;
        empty when the video cannot be read.
    """
    if main is None:
        return ""
    try:
        report = streams.text_report(main)
    except Exception as exc:  # noqa: BLE001 — libmediainfo raises broadly
        log.warning("acquire.publication_sheet.report_failed", info_hash=origin.hash, error=type(exc).__name__)
        return ""
    report = _COMPLETE_NAME.sub(lambda line: line.group(1) + main.name, report)
    content = _without_folders(report.encode("utf-8", "replace"), [main.parent, Path(origin.save_path)])
    return content.decode("utf-8", "replace")


def _nfo(origin: TorrentItem, title: str, entries: Sequence[tuple[str, str]], report: str) -> bytes:
    """Return the release's own NFO, else MediaInfo's text of its main video.

    Args:
        origin: The origin torrent.
        title: The release's name.
        entries: ``(client entry, entry under the release)`` of every file.
        report: MediaInfo's report of the main video, from :func:`_report`.

    Returns:
        The NFO, with no folder of the machine; empty when neither exists.
    """
    own = sorted(
        (pair for pair in entries if pair[1].lower().endswith(".nfo")),
        key=lambda pair: (PurePosixPath(pair[1]).stem != title, pair[1].count("/"), pair[1]),
    )
    for entry, _name in own:
        path = _local_file(origin, entry)
        if path is not None:
            with path.open("rb") as handle:
                content = handle.read(_NFO_READ_BOUND)
            return _without_folders(content, [path.parent, Path(origin.save_path)])
    return report.encode("utf-8", "replace")


def _read_tracks(origin: TorrentItem, entry: str, streams: FileStreams) -> Sequence[StreamTrack] | None:
    """Read one video's tracks, ``None`` when it cannot be read."""
    path = _local_file(origin, entry)
    if path is None:
        return None
    try:
        return streams.extract_streams(path)
    except Exception as exc:  # noqa: BLE001 — libmediainfo and enzyme raise broadly
        log.warning("acquire.publication_sheet.streams_failed", info_hash=origin.hash, error=type(exc).__name__)
        return None


def tmdb_poster(url: str | None, *, size: str | None = None) -> str | None:
    """Return a TMDB poster link in the size a presentation shows, ``None`` for any other link.

    Args:
        url: A poster link, whatever its host.
        size: The TMDB size to give it; ``None`` keeps a sized link and reduces ``original`` to a size a page shows.

    Returns:
        The TMDB link, ``None`` for another host or shape.
    """
    found = _TMDB_POSTER.fullmatch(url or "")
    if found is None:
        return None
    chosen = size or (_POSTER_SIZE if found["size"] == "original" else found["size"])
    return f"https://image.tmdb.org/t/p/{chosen}/{found['file']}"


def _poster(medium: SheetMedium | None) -> str | None:
    """Return the link the presentation shows the medium's poster by, ``None`` when no tracker would show it.

    Args:
        medium: The medium, when identified.

    Returns:
        A TMDB poster link; ``None`` for any other host or shape.
    """
    return tmdb_poster(medium.poster_url) if medium is not None else None


def _description(
    language: str,
    medium: SheetMedium | None,
    poster: str | None,
    publication_title: str,
    quality: dict[str, str | None],
    tracks: Sequence[StreamTrack],
    total_size: int,
) -> str:
    """Fill the language's description template.

    Args:
        language: The template's language.
        medium: The medium, when identified.
        poster: The poster's link, ``None`` for none.
        publication_title: The release's name.
        quality: The name's quality tags.
        tracks: The main video's tracks.
        total_size: Every file's size together.

    Returns:
        The description, in BBCode.
    """
    template = resources.files("personalscraper.acquire") / "templates" / f"description.{language}.bbcode"
    heading = publication_title
    if medium is not None and medium.title:
        heading = medium.title if medium.year is None else f"{medium.title} ({medium.year})"
    video = next((track for track in tracks if track.kind == "video"), None)
    resolution = _UNSAID
    if video is not None and video.width and video.height:
        resolution = f"{video.width}×{video.height}"
    audio = [
        " ".join(filter(None, [(language_code(t.lang) or "?").upper(), f"{t.channels}ch" if t.channels else ""]))
        for t in tracks
        if t.kind == "audio"
    ]
    subtitles = dict.fromkeys((code or "?").upper() for code in _languages(tracks, "subtitle"))
    return Template(template.read_text(encoding="utf-8")).substitute(
        poster="" if poster is None else f"[center][img]{poster}[/img][/center]\n\n",
        heading=heading,
        synopsis=(medium.synopsis if medium is not None else None) or _UNSAID,
        resolution=resolution,
        source=quality["source"] or _UNSAID,
        video=quality["codec"] or (video.codec if video is not None else None) or _UNSAID,
        audio=", ".join(audio) or _UNSAID,
        subtitles=", ".join(subtitles) or _UNSAID,
        size=f"{total_size / 1024**3:.2f}",
    )


def _names_another(release_name: str, medium: SheetMedium) -> bool:
    """Tell whether a release's own name says another medium than the one held (never a mere doubt).

    Args:
        release_name: The release's name, as its files bear it.
        medium: The medium held.

    Returns:
        ``True`` when sending the two together would lie to the tracker.
    """
    from personalscraper.acquire._filters import (  # noqa: PLC0415 — the matcher loads when a sheet is built
        former_title_named,
        other_film_named,
    )

    titles = (medium.title, *medium.other_titles)
    if medium.film and (_EPISODE.search(release_name) or other_film_named(release_name, titles, medium.year)):
        return True
    return medium.other_taken or former_title_named(release_name, medium.former_titles, titles, medium.year)


def build_sheet(
    origin: TorrentItem,
    medium: SheetMediumReader,
    files: Sequence[tuple[str, int]],
    streams: FileStreams,
    publisher: TorrentPublisher | None,
) -> PublicationSheet:
    """Build what a publication of *origin* would send, and what stops it.

    Args:
        origin: The origin torrent; its display name is never read.
        medium: The port naming its medium and the library's category.
        files: The client's ``(path, size)`` list of the torrent.
        streams: The port reading a file's headers.
        publisher: The tracker's publisher, ``None`` when TorrentMate has none for it.

    Returns:
        The sheet. The files are read for their headers only; only the publisher's ``check`` may
        call its tracker, and only when the sheet has no issue of its own. Its title is the name the
        tracker's naming rules ask for when the publisher has such rules (``ReleaseNamer``), else the
        release's own.
    """
    issues: set[CrossSeedUploadIssue] = set()
    title, release_files = release_layout(files)
    entries = [(entry, name) for (entry, _), (name, _) in zip(files, release_files, strict=True)]
    videos = _videos(files)
    found = medium.medium_of(origin.hash)
    category = found.category if found is not None else None

    if found is None:
        issues.add("medium_unidentified")
    elif found.correcting:
        issues.add("correction_unfinished")
    elif _names_another(title, found):
        issues.add("other_medium_named")
    if category is None:
        issues.add("category_unknown")
    archived = any(_ARCHIVE.search(name) for name, _size in files)
    if archived:
        issues.add("archive_files")
    if not title or category in ids.NON_VIDEO_CATEGORY_IDS or (not videos and not archived):
        issues.add("kind_unsupported")

    season = episode = None
    series = category in ids.TV_CATEGORY_IDS or (found is None and guessit(title).get("type") == "episode")
    if series:
        season, episode, issue = _season_and_episode(title, [entry for entry, _size in videos])
        if issue is not None:
            issues.add(issue)

    # A film's main video is its largest; a series', its first episode.
    ordered = [entry for entry, _size in (sorted(videos) if series else sorted(videos, key=lambda video: -video[1]))]
    readings = [_read_tracks(origin, entry, streams) for entry in ordered]
    tracks = (readings[0] if readings else None) or ()
    main = _local_file(origin, ordered[0]) if ordered else None
    # A tracker asks a MediaInfo report beside the NFO, which a release's own one rarely is.
    report = _report(origin, main, streams)

    quality = parse_title_quality(title)
    line_count = _LINE_COUNT.search(title)
    quality["resolution"] = line_count.group(1) if line_count else quality["resolution"]
    markers = _markers(title)
    quality["source"] = quality["source"] or ("WEB" if "WEB" in markers else None)
    if quality["source"] is None:
        issues.add("quality_unknown")
    if markers & _FORBIDDEN_SOURCES:
        issues.add("forbidden_source")
    if videos and quality["resolution"] is not None and not _resolution_holds(quality["resolution"], readings):
        issues.add("quality_unknown")
    if videos and quality["codec"] is not None and not _codec_holds(quality["codec"], readings):
        issues.add("quality_unknown")
    language = _language_tag(title)
    if videos and (
        language is None or not _language_holds(language, ordered, readings, _french_subtitled(title, ordered, files))
    ):
        issues.add("language_unknown")

    rules = publisher.rules if publisher is not None else None
    total_size = sum(size for _name, size in files)
    poster = _poster(found)
    publication = Publication(
        title=title,
        category=category or "",
        language=language or "",
        source=quality["source"] or "",
        resolution=quality["resolution"],
        nfo=_nfo(origin, title, entries, report),
        description=_description(
            rules.description_language if rules is not None else _DEFAULT_DESCRIPTION_LANGUAGE,
            found,
            poster,
            title,
            quality,
            tracks,
            total_size,
        ),
        files=release_files,
        season=season,
        episode=episode,
        audio=tuple(
            AudioTrack(lang=track.lang, title=track.title, codec=track.codec, channels=track.channels)
            for track in tracks
            if track.kind == "audio"
        ),
        mediainfo=report,
        poster_url=poster,
        tmdb_id=found.media_ref.tmdb_id if found is not None else None,
        imdb_id=found.media_ref.imdb_id if found is not None else None,
    )
    # The name the tracker's naming rules ask for; its language tag is read again from it.
    if isinstance(publisher, ReleaseNamer):
        named = publisher.release_name(publication)
        if named != publication.title:
            publication = replace(publication, title=named, language=_language_tag(named) or "")

    if publisher is None:
        issues.add("tracker_unsupported")
    else:
        # The report's limit is the NFO's on C411's upload page (3 MiB each).
        too_large = max(len(publication.nfo), len(publication.mediainfo.encode("utf-8", "replace")))
        if too_large > publisher.rules.max_nfo_bytes:
            issues.add("file_too_large")
        # A sheet already blocked is never sent: its tracker has nothing to be asked.
        added = publisher.check(publication, read_rules=not issues)
        issues.update(cast("tuple[CrossSeedUploadIssue, ...]", added))

    return PublicationSheet(
        publication=publication,
        media_ref=found.media_ref if found is not None else None,
        issues=tuple(sorted(issues, key=UPLOAD_ISSUES.index)),
    )


def draft_issues(issues: Sequence[CrossSeedUploadIssue]) -> tuple[CrossSeedUploadIssue, ...]:
    """Return what stops a draft, among what stops a publication.

    Args:
        issues: The sheet's issues.

    Returns:
        Those no one can fill in on the site, in the same order.
    """
    return tuple(issue for issue in issues if issue not in _FILLED_ON_THE_SITE)


def as_draft(sheet: PublicationSheet) -> Publication:
    """Return what a draft of *sheet* keeps: a field in doubt is left out, never defaulted (T-11).

    Args:
        sheet: A sheet nothing of :func:`draft_issues` stops.

    Returns:
        The publication, with an empty category, language or source, and no resolution, where the
        sheet could not say it.
    """
    publication = sheet.publication
    if "category_unknown" in sheet.issues:
        publication = replace(publication, category="")
    if "language_unknown" in sheet.issues:
        publication = replace(publication, language="")
    if "quality_unknown" in sheet.issues:
        publication = replace(publication, source="", resolution=None)
    return publication
