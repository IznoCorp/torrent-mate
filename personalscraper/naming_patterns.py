"""Naming patterns for MediaElch-compatible file naming.

Defines all file naming conventions used by Kodi/MediaElch for movies,
TV shows, seasons, and episodes. Each pattern uses Python format string
syntax with named placeholders ({Title}, {Year}, {Season:02d}, etc.).

Shared across the scraper (NFO/artwork generation), verifier, and dispatcher modules.
Patterns are MediaElch defaults — no config file needed (YAGNI).
"""

import os
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path, PurePath
from typing import Final

from personalscraper.core.media_types import VIDEO_EXTENSIONS
from personalscraper.core.path_forms import one_spelling
from personalscraper.text_utils import canonical_name, sanitize_filename

#: Widest believable bare span of episodes (``S09E23-24``): a larger one is a parsing artefact (a resolution, a year)
#: and the file covers its marked episodes only. An ``-Ezz`` span is the scraper's own and is believed at any length.
MAX_BARE_SPAN: Final = 60


def release_key(name: str) -> str:
    """What a release is recognised by, however its torrent, its grab or its staged file or folder spells its name.

    Args:
        name: The name, a lone file's extension or not.

    Returns:
        Its letters and digits, in lower case, without the extension of a video.
    """
    path = PurePath(name)
    stem = path.stem if path.suffix.lstrip(".").lower() in VIDEO_EXTENSIONS else path.name
    return "".join(one for one in unicodedata.normalize("NFKC", stem).casefold() if one.isalnum())


@dataclass(frozen=True)
class NamingPatterns:
    """MediaElch-compatible naming patterns for media files.

    All patterns use Python format string syntax. Available variables:
    - {Title}: Media title (e.g. "The Matrix", "Shrinking")
    - {Year}: Release year (e.g. 2024)
    - {Season:02d}: Zero-padded season number (e.g. 01, 03)
    - {Episode:02d}: Zero-padded episode number (e.g. 01, 12)
    - {EpisodeTitle}: Episode title (e.g. "Pilot")
    - {BaseFileName}: Resolved filename stem (Title for movies,
      S01E01 - EpisodeTitle for episodes)

    Attributes:
        movie_dir: Movie folder pattern.
        movie_video: Movie video file pattern (stem only, no extension).
        movie_nfo: Movie NFO file pattern.
        movie_poster: Movie poster pattern.
        accented_movie_poster: The poster of a film whose title has an accent, which ``movie_poster`` gives for it.
        movie_fanart: Movie fanart/backdrop pattern.
        movie_banner: Movie banner pattern.
        movie_clearlogo: Movie clearlogo pattern.
        movie_clearart: Movie clearart pattern.
        movie_discart: Movie disc art pattern.
        movie_landscape: The frame standing in for a movie's background.
        background: The real background, whatever the medium (fixed name).
        tvshow_nfo: TV show NFO pattern (fixed name).
        tvshow_poster: TV show poster pattern (fixed name).
        tvshow_fanart: TV show fanart pattern (fixed name).
        tvshow_banner: TV show banner pattern (fixed name).
        tvshow_clearlogo: TV show clearlogo pattern (fixed name).
        tvshow_clearart: TV show clearart pattern (fixed name).
        tvshow_characterart: TV show character art pattern (fixed name).
        tvshow_landscape: The frame standing in for a show's background (fixed name).
        season_dir: Season directory pattern (French: "Saison 01").
        season_poster: Season poster pattern.
        specials_poster: The poster of season 0, which ``season_poster`` gives for it.
        season_fanart: Season fanart pattern.
        season_banner: Season banner pattern.
        season_landscape: Season landscape pattern.
        episode_video: Episode video pattern (stem only, no extension).
        episode_nfo: Episode NFO pattern.
        episode_thumb: Episode thumbnail pattern.
    """

    # --- Movie patterns ---
    # Movie files use {Title} as prefix (the base filename)
    movie_dir: str = "{Title} ({Year})"
    movie_video: str = "{Title}"
    movie_nfo: str = "{Title}.nfo"
    movie_poster: str = "{Title}-poster.jpg"
    #: Plex finds « {Title}-poster.jpg » by the bytes of the video's name, which it keeps composed and an HFS+ disk
    #: lists decomposed: with an accent they never match. A bare name is compared with nothing.
    accented_movie_poster: str = "poster.jpg"
    movie_fanart: str = "{Title}-fanart.jpg"
    movie_banner: str = "{Title}-banner.jpg"
    movie_clearlogo: str = "{Title}-clearlogo.png"
    movie_clearart: str = "{Title}-clearart.png"
    movie_discart: str = "{Title}-discart.png"
    #: The name of a frame of the video standing in for the background, which Plex does not read: its own is better.
    #: An earlier version gave it to a real one too.
    movie_landscape: str = "{Title}-landscape.jpg"

    # --- The real background, a film's and a show's ---
    #: Bare: Plex reads it beside every film, one whose title has an accent included (``accented_movie_poster``).
    background: str = "fanart.jpg"

    # --- TV show patterns (show-level, fixed names) ---
    tvshow_nfo: str = "tvshow.nfo"
    tvshow_poster: str = "poster.jpg"
    tvshow_fanart: str = "fanart.jpg"
    tvshow_banner: str = "banner.jpg"
    tvshow_clearlogo: str = "clearlogo.png"
    tvshow_clearart: str = "clearart.png"
    tvshow_characterart: str = "characterart.png"
    #: As ``movie_landscape``.
    tvshow_landscape: str = "landscape.jpg"

    # --- Season patterns ---
    season_dir: str = "Saison {Season:02d}"
    season_poster: str = "season{Season:02d}-poster.jpg"
    #: Season 0's: the one name Plex documents for « Specials ». A « season00 » one is read, never written.
    specials_poster: str = "season-specials-poster.jpg"
    season_fanart: str = "season{Season:02d}-fanart.jpg"
    season_banner: str = "season{Season:02d}-banner.jpg"
    season_landscape: str = "season{Season:02d}-landscape.jpg"

    # --- Episode patterns ---
    # Episode files use S01E01 - Title as the base filename
    episode_video: str = "S{Season:02d}E{Episode:02d} - {EpisodeTitle}"
    episode_nfo: str = "S{Season:02d}E{Episode:02d} - {EpisodeTitle}.nfo"
    episode_thumb: str = "S{Season:02d}E{Episode:02d} - {EpisodeTitle}-thumb.jpg"

    # --- Season-pack / multi-episode patterns (Kodi "S01E01-E02" form) ---
    # Used for a single video file that holds a whole season.
    episode_video_range: str = "S{Season:02d}E{EpisodeStart:02d}-E{EpisodeEnd:02d} - {EpisodeTitle}"
    episode_nfo_range: str = "S{Season:02d}E{EpisodeStart:02d}-E{EpisodeEnd:02d} - {EpisodeTitle}.nfo"
    episode_thumb_range: str = "S{Season:02d}E{EpisodeStart:02d}-E{EpisodeEnd:02d} - {EpisodeTitle}-thumb.jpg"

    def format(self, pattern_name: str, **kwargs: object) -> str:
        """Format a pattern by name with the given variables.

        A title is made a file name before it is put in the pattern: a « ? » that ends it would otherwise leave its
        space before what follows (« Title -poster.jpg » beside « Title.mkv »).

        Args:
            pattern_name: Name of the pattern attribute (e.g. "movie_poster").
            **kwargs: Template variables (Title, Year, Season, Episode, EpisodeTitle).

        Returns:
            The formatted filename string.

        Raises:
            AttributeError: If pattern_name is not a valid pattern.
            KeyError: If a required template variable is missing.
        """
        pattern = self.specials_poster if (pattern_name, kwargs.get("Season")) == ("season_poster", 0) else None
        if pattern_name == "movie_poster" and not one_spelling(str(kwargs.get("Title", ""))):
            pattern = self.accented_movie_poster
        pattern = pattern or getattr(self, pattern_name)
        named = {key: sanitize_filename(value) if isinstance(value, str) else value for key, value in kwargs.items()}
        return canonical_name(pattern.format(**named))


# Singleton — patterns are constants, no need for multiple instances
PATTERNS = NamingPatterns()


#: A ``WxH`` token: its width and its height.
_FRAME_SIZE_RE = re.compile(r"(\d+)x(\d+)")
#: The smallest height a frame size has: three digits (``576``). A ``1x02`` marker has fewer.
_MIN_FRAME_HEIGHT = 100


def is_frame_size(token: str) -> bool:
    """Tell whether an ``NxM`` token is a resolution, not a season-by-episode marker.

    A resolution has a height of three digits or more and a width between 1.2 and 2.5 times it
    (``720x576``, ``1920x1080``, ``3840x1600``); its width then has three digits or more too. A
    season-by-episode marker (``1x02``, ``2024x250``) is none. Every reader of the ``NxM`` form asks it,
    or bounds its numbers so that no resolution fits: a frame size read as an episode files a video
    onto, or merges it over, another episode.

    Args:
        token: The whole token (``1920x1080``, ``1x02``, ``E02``).

    Returns:
        True for a resolution.
    """
    size = _FRAME_SIZE_RE.fullmatch(token)
    if size is None:
        return False
    width, height = int(size.group(1)), int(size.group(2))
    # Integer bounds, 6/5 and 5/2: 1.2 * height <= width <= 2.5 * height.
    return height >= _MIN_FRAME_HEIGHT and 6 * height <= 5 * width and 2 * width <= 5 * height


#: The hidden name a merge lands a replacing item under, beside what it replaces, before the final rename
#: (``scraper.rename_service._merge_dirs``). A landing an interrupted merge left may hold the only copy.
MERGE_LANDING_PREFIX = ".merging-"

#: What ends the name a folder has between the two halves of a case-only rename (numbered when it is taken):
#: a case-insensitive disk may not take the change in one.
CASE_RENAME_MARK = ".case-rename-tmp"
_CASE_RENAME_RE = re.compile(rf"^(.+){re.escape(CASE_RENAME_MARK)}(?:-\d+)?$")


#: The season, or the episode, a cleaned series name ends with, after a title.
_TRAILING_SEASON = re.compile(r"(?<=\S)\s+-?\s*S\d{1,4}(?:-?E\d+)*\s*$", re.IGNORECASE)


def series_title(cleaned: str) -> str:
    """Return a series' title out of its cleaned name: « Maid S01E05 » is the series « Maid ».

    Args:
        cleaned: What ``NameCleaner.clean`` returned for a series.

    Returns:
        The name without the season or the episode it ends with; the name itself when nothing else would be left.
    """
    return _TRAILING_SEASON.sub("", cleaned)


def before_case_rename(name: str) -> str | None:
    """Return the name a folder had before a case-only rename left it half-way.

    Args:
        name: A folder's bare name.

    Returns:
        Its former name; ``None`` when the name is no half-way one.
    """
    half_way = _CASE_RENAME_RE.match(name)
    return half_way[1] if half_way is not None else None


def is_merge_landing(path: PurePath) -> bool:
    """Whether a path is a merge landing or lies inside one: every cleanup keeps it and says it (wave 3, W3).

    Args:
        path: The path a cleanup is about to remove.

    Returns:
        True when one of its components carries :data:`MERGE_LANDING_PREFIX`.
    """
    return any(part.startswith(MERGE_LANDING_PREFIX) for part in path.parts)


def walk_entries(directory: Path) -> list[Path] | None:
    """Every folder and file under *directory*, or ``None`` when any folder in it cannot be listed.

    Not ``rglob``: it skips a folder it cannot list in silence, and a listing that failed is never « nothing
    found » (wave 3, correction 2). Symbolic links to folders are listed, never followed.

    Args:
        directory: The folder to walk, itself included in the listing check.

    Returns:
        The entries under *directory* (itself excluded), or ``None`` on any listing error, at the top or below.
    """
    failed: list[OSError] = []
    entries: list[Path] = []
    for root, dirs, files in os.walk(directory, onerror=failed.append):
        entries.extend(Path(root) / name for name in (*dirs, *files))
    return None if failed else entries


def merge_landings_in(directory: Path) -> list[Path] | None:
    """Every merge landing under a folder a replace is about to remove whole.

    Args:
        directory: The folder the replace supersedes.

    Returns:
        The landings found (empty when none), or ``None`` when the folder or any folder in it cannot be listed:
        on a doubt, the caller keeps the folder.
    """
    entries = walk_entries(directory)
    if entries is None:
        return None
    return sorted(p for p in entries if is_merge_landing(p.relative_to(directory)))


# Widened to FR+EN+Specials union — the authoritative SSOT used by all callers.
# Matches: "Saison N", "Season N" (any digit count, case-insensitive keyword),
# "Specials", "Special" (case-insensitive).
SEASON_DIR_RE: re.Pattern[str] = re.compile(
    r"^(?:saison|season)\s*(\d+)$|^specials?$",
    re.IGNORECASE,
)


def season_number_from_dir(name: str) -> int | None:
    """Return the season number from a season directory name.

    Args:
        name: Directory name, e.g. ``"Saison 3"``, ``"Season 12"``,
            ``"Specials"``.

    Returns:
        Season number as int (0 for Specials/Special, positive int for
        numbered seasons), or ``None`` when ``name`` does not match any
        known season-directory form.
    """
    m = SEASON_DIR_RE.match(name)
    if m is None:
        return None
    # Group 1 is present for "Saison N" / "Season N"; absent for "Specials".
    return int(m.group(1)) if m.lastindex and m.group(1) else 0
