"""File type detection for media sorting.

Determines whether a file or directory is a movie, TV show, ebook, audio,
application, or other type. Detection uses file extensions and filename
patterns (season/episode markers). Guessit-enhanced detection is added
by the cleaner in phase 2.

Ported from FileMate's file_type.py and file_type_extensions.py, simplified
to the 6 types relevant to the PersonalScraper staging directories.
"""

import re
from pathlib import Path, PurePath

# Shared constants and the FileType enum are canonical in core.media_types.
# Imported here as a plain (non-re-exported) dependency so the sorter-internal
# detection functions (detect_file_type / detect_dir_type) can use them. The
# transitional re-export for legacy `from personalscraper.sorter.file_type import …`
# call sites was dropped at the end of arch-cleanup-2 Phase 3 — every external
# caller now imports these symbols from core.media_types directly.
from personalscraper.core.clips import Kind, judge_videos, named_as_clip, read_videos
from personalscraper.core.media_types import (
    AUDIO_EXTENSIONS,
    EBOOK_EXTENSIONS,
    VIDEO_EXTENSIONS,
    FileType,
    is_archive_filename,
    is_extras_path,
)

APP_EXTENSIONS: frozenset[str] = frozenset(
    {
        "exe",
        "msi",
        "dmg",
        "pkg",
        "deb",
        "rpm",
        "apk",
    }
)

# Regex for season/episode markers in filenames (case-insensitive)
# Matches: S01E04, s01e04, S03, 1x04, Saison 1, Season 1
# The S and NxNN arms only match at the start of a token: glued inside one, a letter-digit
# pair is part of a word (the release group « 9minus5in », the audio token « DTS5.1 », the
# resolution « 1920x1080 »), and reading it as a marker filed a movie with the shows. What
# follows a marker stays free (``1x04v2``, ``1x04x05``), save another digit.
_TVSHOW_PATTERN: re.Pattern[str] = re.compile(
    r"(?i)"
    r"(?:(?<![a-z0-9])s\d{1,2}e\d{1,2})"  # S01E04
    r"|(?:(?<![a-z0-9])s\d{1,2}(?!\d))"  # S03 (season pack, not followed by digit)
    r"|(?:(?<![a-z0-9])\d{1,2}x\d{2,3}(?!\d))"  # 1x04
    r"|(?:saison[\s.]*\d{1,2})"  # Saison 01, Saison.01
    r"|(?:season[\s.]*\d{1,2})"  # Season 01, Season.01
)

#: An episode numbered without its season, as anime releases are: a number no film bears (« One.Piece.E1071 »), or a
#: run of them (« Les.Entrechats.Ep01-59 »). « Star.Wars.EP05 » is a film, « E1999 » an album's year, « [E1071F2C] » a
#: checksum.
_NUMBERED_EPISODE_PATTERN: re.Pattern[str] = re.compile(
    r"(?<![a-z0-9])ep?(?!(?:19|20)\d\d(?!\d))(?:\d{3,4}|\d{2,4}-(?:ep?)?\d{2,4})(?:v\d)?(?![a-z0-9])", re.IGNORECASE
)

#: « [SubsPlease] Sousou no Frieren - 28 (1080p) »: a team first, then the number between a dash and a bracket or the
#: end. A year there is a film's.
_FANSUB_EPISODE_PATTERN: re.Pattern[str] = re.compile(
    r"^\[[^\]]+\].*\S - (?!(?:19|20)\d\d(?!\d))\d{2,4}(?:v\d)?(?=\s*(?:$|[\[(]|\.[a-z0-9]{2,4}$))", re.IGNORECASE
)

#: What says that a numbered release is a film: the word, or the year films are named with.
_FILM_WORD_PATTERN: re.Pattern[str] = re.compile(r"(?i)(?<![a-z0-9])(?:movie|film)(?![a-z0-9])")
_FILM_YEAR_PATTERN: re.Pattern[str] = re.compile(r"[(\[](?:19|20)\d\d[)\]]")

#: Tokens that mark a directory NAME as a VIDEO release (resolution / source /
#: video codec). Used ONLY to gate the archive-packed → movie fallback, so a
#: non-media pack (a game/app RePack in a .rar with a filmish name) is not
#: misrouted into 001-MOVIES; without such a token an archive-only dir stays
#: OTHER (→ 098-AUTRES), where it is interactively resolvable if it is media.
_VIDEO_RELEASE_PATTERN: re.Pattern[str] = re.compile(
    r"(?i)(?:"
    r"\b(?:480|540|576|720|1080|1440|2160|4320)p\b"  # resolution
    r"|\b[xh]\.?26[45]\b|\bhevc\b|\bxvid\b|\bdivx\b|\bav1\b"  # video codec
    r"|\bblu-?ray\b|\bbd(?:rip|mux)?\b|\bbrrip\b|\bremux\b"  # disc sources
    r"|\bweb-?dl\b|\bweb-?rip\b|\bwebrip\b|\bhdrip\b|\bdvdrip\b|\bhdtv\b|\bweb\b"  # web/tv sources
    r")"
)


#: A console's serial, as a game's folder bears it: ``[BLUS30537]``, ``(NPEB01234)``, ``CUSA00900``.
_GAME_SERIAL_PATTERN: re.Pattern[str] = re.compile(
    r"(?i)[\[(](?:B[CL]|NP)[A-Z]{2}-?\d{5}[\])]|\b(?:CUSA|PPSA)-?\d{5}\b"
)

#: What only a game's folder holds, directly in it, in lower case.
_GAME_ENTRIES: frozenset[str] = frozenset({"ps3_game", "ps3_disc.sfb", "param.sfo"})

#: The extensions of a console's own images.
_GAME_EXTENSIONS: frozenset[str] = frozenset({"xci", "xcz", "nsp", "nsz", "wbfs", "cia"})


def _is_game(path: Path) -> bool:
    """Whether a directory is a game's: a video in it is its clip, never a film.

    Args:
        path: Path to an existing directory.

    Returns:
        True when its name bears a console's serial, or one of its own entries is a game's.
    """
    return bool(_GAME_SERIAL_PATTERN.search(path.name)) or any(
        child.name.lower() in _GAME_ENTRIES or _extension_of(child) in _GAME_EXTENSIONS for child in path.iterdir()
    )


def _extension_of(path: Path) -> str:
    """Extract lowercase extension without dot from a path.

    Args:
        path: File or directory path.

    Returns:
        Lowercase extension string (e.g. "mkv"), or empty string.
    """
    return path.suffix.lstrip(".").lower()


def _has_tvshow_markers(name: str) -> bool:
    """Check if a filename contains TV show markers (S01E04, Saison, etc.).

    Args:
        name: Filename or directory name to check.

    Returns:
        True if the name contains recognizable TV show patterns.
    """
    return bool(_TVSHOW_PATTERN.search(name))


def _is_numbered_episode(name: str) -> bool:
    """Whether a VIDEO release's name gives an episode's number without its season.

    A book's volume and an album are named so too: only what is known to hold videos is asked.

    Args:
        name: Filename or directory name.

    Returns:
        True when it does, and nothing in it says a film.
    """
    if _FILM_WORD_PATTERN.search(name):
        return False
    if _NUMBERED_EPISODE_PATTERN.search(name):
        return True
    return _FANSUB_EPISODE_PATTERN.search(name) is not None and _FILM_YEAR_PATTERN.search(name) is None


def _looks_like_video_release(name: str) -> bool:
    """Whether *name* carries a video-release signal (resolution / source / codec).

    A scene movie release always carries such a token
    (``Movie.2026.1080p.WEB.h264-GRP``); a non-media RAR pack (game/app RePack)
    does not. Used to gate the archive-packed fallback so the latter stays OTHER
    (→ 098-AUTRES) instead of polluting 001-MOVIES.

    Args:
        name: Directory name to inspect.

    Returns:
        True when a video resolution/source/codec token is present.
    """
    return bool(_VIDEO_RELEASE_PATTERN.search(name))


#: A season folder name: ``Saison 1``, ``Season.02`` or a bare ``S01``. Whole-name match,
#: unlike ``_TVSHOW_PATTERN`` whose bare ``s<digits>`` arm also reads ``DTS5.1`` as a season.
_SEASON_DIR_NAME_PATTERN: re.Pattern[str] = re.compile(r"(?i)^(?:(?:saison|season)[\s._-]*\d{1,2}|s\d{1,2})$")

#: A real episode marker on a file name (``S01E04``, ``1x04``), bounded so an audio or
#: resolution token (``DTS5.1``, ``1920x1080``) never matches.
_EPISODE_MARKER_PATTERN: re.Pattern[str] = re.compile(
    r"(?i)(?<![a-z0-9])s\d{1,2}e\d{1,3}(?!\d)|(?<![a-z0-9])\d{1,2}x\d{2,3}(?![a-z0-9])"
)


def _has_season_subdir_with_episodes(path: Path) -> bool:
    """Whether *path* has a season-named subfolder that holds episode video files.

    Only one level down, and both signals are real: the subfolder's whole name is a
    season folder name AND a video file in it carries an episode marker. A collection
    with an ``Extras/`` folder, or a movie collection whose release names carry
    ``DTS5.1``, is therefore not mistaken for a show.

    Args:
        path: Path to an existing directory.

    Returns:
        True when a direct subdirectory is season-named and holds an episode video.
    """
    for child in path.iterdir():
        if child.is_dir() and _SEASON_DIR_NAME_PATTERN.match(child.name):
            if any(
                f.is_file() and _extension_of(f) in VIDEO_EXTENSIONS and _EPISODE_MARKER_PATTERN.search(f.name)
                for f in child.iterdir()
            ):
                return True
    return False


def detect_file_type(path: Path) -> FileType:
    """Detect media type from a single file's extension and name patterns.

    Detection order:
    1. Non-video extensions → EBOOK / AUDIO / APP / OTHER
    2. Video extension → check filename for season/episode markers:
       - Markers found → TVSHOW
       - No markers → MOVIE
    3. Unknown extension → OTHER

    Args:
        path: Path to the file (need not exist on disk).

    Returns:
        The detected FileType.
    """
    ext = _extension_of(path)

    if ext in EBOOK_EXTENSIONS:
        return FileType.EBOOK
    if ext in AUDIO_EXTENSIONS:
        return FileType.AUDIO
    if ext in APP_EXTENSIONS:
        return FileType.APP
    if ext in VIDEO_EXTENSIONS:
        return FileType.TVSHOW if _has_tvshow_markers(path.name) or _is_numbered_episode(path.name) else FileType.MOVIE
    return FileType.OTHER


def _named_as_clip(below: PurePath) -> bool:
    """Whether a video of a release is named as a trailer, a sample or an extra."""
    return named_as_clip(below) or is_extras_path(PurePath(), below)


def may_hold_a_film(path: Path) -> bool:
    """Whether a release holds a video that is no clip, at any depth, or could: on a doubt it does.

    Args:
        path: The release, a folder or a file.

    Returns:
        True for such a video, for an archive in a folder named as a video release, and for a folder that cannot be
        read whole.
    """
    if not path.is_dir():
        return _extension_of(path) in VIDEO_EXTENSIONS
    try:
        # The release was read as something else than a film: its clips are beside that, not beside a film.
        videos = read_videos(path, film_beside=True, named=_named_as_clip)
        if videos.medium or videos.doubtful:
            return True
        return _looks_like_video_release(path.name) and any(is_archive_filename(one.name) for one in path.rglob("*"))
    except OSError:
        return True


def _without_clips(release: Path, videos: list[Path]) -> list[Path]:
    """The videos at a release's root that are no clip of what it carries.

    Args:
        release: The release's folder.
        videos: Them.

    Returns:
        Those that are, or may be, its film; one whose size cannot be read is among them.
    """

    def size_of(video: Path) -> int | None:
        """Its size, ``None`` when it cannot be read."""
        try:
            return video.stat().st_size
        except OSError:
            return None

    kinds = judge_videos(
        release.name, {PurePath(one.name): size_of(one) for one in videos}, film_beside=True, named=_named_as_clip
    )
    return [one for one in videos if kinds[PurePath(one.name)] is not Kind.CLIP]


def _outweighs(videos: list[Path], beside: list[Path]) -> bool:
    """Whether a release's main video weighs at least as much as its audio and its books together.

    Args:
        videos: Its videos, clips left out.
        beside: Its audio files and its books.

    Returns:
        False with no video, and when a size cannot be read.
    """
    try:
        return bool(videos) and max(one.stat().st_size for one in videos) >= sum(one.stat().st_size for one in beside)
    except OSError:
        return False


def detect_dir_type(path: Path) -> FileType:
    """Detect media type of a directory from its contents (majority vote).

    Examines direct children of the directory. If the directory name itself
    contains TV show markers, returns TVSHOW immediately (common case for
    season packs like "Show.S03.MULTi.1080p/").

    For directories with mixed content, uses majority vote on video files.
    Non-video children are ignored for the vote (subtitles, NFOs, images
    travel with their parent).

    A video that weighs at least as much as the audio files and the books beside it together is what the
    release is: counted by files, a film beside its two audio tracks was an album.

    A game is told first, by its console's serial or its own files (:func:`_is_game`): the clips it
    holds, or a « Season 1 » in its title, would file it with the films or the shows.

    Archive-only fallback: a scene release ships the real video packed inside
    a multi-part RAR set (e.g. "Movie.2026.1080p.WEB-GRP/" holding only
    .rar/.r00…/.nfo/.sfv), so extension voting finds no video child. Rather
    than typing it OTHER — which strands the release in 098-AUTRES, out of
    reach of the Phase-3 RAR extraction that only scans the movies/tvshows
    dirs — the type is resolved from the directory NAME via guessit.

    Args:
        path: Path to an existing directory.

    Returns:
        The detected FileType. Returns OTHER for empty directories or
        directories holding only non-media, non-archive files.
    """
    if _is_game(path):
        return FileType.OTHER

    # Directory name itself may contain TV markers (e.g. "Show.S03.1080p/")
    if _has_tvshow_markers(path.name):
        return FileType.TVSHOW

    # Tally types from children; note whether a direct child is an archive part.
    type_counts: dict[FileType, int] = {}
    videos: list[Path] = []
    beside: list[Path] = []
    has_archive_child = False
    for child in path.iterdir():
        if child.is_file():
            if is_archive_filename(child.name):
                has_archive_child = True
            ft = detect_file_type(child)
            # Only count meaningful types for the vote (skip OTHER like .nfo, .jpg)
            if ft in (FileType.MOVIE, FileType.TVSHOW, FileType.EBOOK, FileType.AUDIO, FileType.APP):
                type_counts[ft] = type_counts.get(ft, 0) + 1
            if ft in (FileType.EBOOK, FileType.AUDIO):
                beside.append(child)
            elif ft in (FileType.MOVIE, FileType.TVSHOW):
                videos.append(child)

    if not type_counts:
        # A show folder wrapping only season folders ("Show/Saison 1/Show.S01E01.mkv"):
        # no direct video child and no marker in its own name, yet unmistakably a show.
        if _has_season_subdir_with_episodes(path):
            return FileType.TVSHOW

        # No direct video child. If the release is archive-packed (RAR set) AND its
        # name carries a video-release signal (resolution/source/codec), the video is
        # hidden inside the archive — fall back to name-based typing via guessit (the
        # tie-breaker NameCleaner.get_media_type documents) so the release is sorted
        # into MOVIES/TVSHOWS and later extracted, scraped and dispatched instead of
        # being lost in 098-AUTRES. 'episode' → TVSHOW, otherwise MOVIE.
        #
        # The video-release gate avoids the mirror over-reach: a non-media pack
        # (game/app RePack) in a .rar with a filmish name must NOT be routed into
        # 001-MOVIES. Both directions are now recoverable via interactive resolution
        # (an AUTRES item is resolvable + reclassable), so when the archive pack shows
        # no video signal we favour the SAFE default (AUTRES) over polluting MOVIES.
        if has_archive_child and _looks_like_video_release(path.name):
            # Local import: keeps guessit off the module-load path for the many
            # callers that only type plain files, and sidesteps any import ordering
            # concern between the sorter's cleaner and file_type modules.
            from personalscraper.sorter.cleaner import NameCleaner

            media_type = NameCleaner().get_media_type(path.name)
            episode = media_type == "episode" or _is_numbered_episode(path.name)
            return FileType.TVSHOW if episode else FileType.MOVIE
        return FileType.OTHER

    if _outweighs(_without_clips(path, videos), beside):
        type_counts.pop(FileType.EBOOK, None)
        type_counts.pop(FileType.AUDIO, None)
    most = max(type_counts, key=type_counts.get)  # type: ignore[arg-type]
    return FileType.TVSHOW if most is FileType.MOVIE and _is_numbered_episode(path.name) else most
