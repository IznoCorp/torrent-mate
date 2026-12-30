"""Shared media-type constants and filename predicates.

Promotes the canonical file-extension sets and ``FileType`` enum out of
``sorter/`` into the lowest-layer ``core/`` package so any subpackage
can import them without taking a dependency on the sorter pipeline step
(arch-cleanup-2 Phase 3).

The detection *functions* (``detect_file_type``, ``detect_dir_type``) remain
in ``sorter/file_type.py`` because they contain sorter-specific pipeline
heuristics. This module holds the shared *constants*, the ``FileType`` enum
(the sorter filesystem category — distinct from
``core._contracts.MediaType``, the API/metadata kind), and the cross-package
filename predicate ``is_trailer_filename``.
"""

from __future__ import annotations

import re
from enum import Enum
from pathlib import Path, PurePath
from typing import Final

from personalscraper.core.path_forms import fold_text

# ---------------------------------------------------------------------------
# Extension sets
# ---------------------------------------------------------------------------

# Video extensions handled by the pipeline (matches CLAUDE.md list + extras from FileMate)
VIDEO_EXTENSIONS: frozenset[str] = frozenset(
    {
        "avi",
        "mkv",
        "mp4",
        "mpg",
        "mpeg",
        "mov",
        "wmv",
        "flv",
        "webm",
        "m4v",
        "ts",
        "m2ts",
        "mts",
        "3gp",
        "vob",
        "ogv",
        "rmvb",
    }
)

#: Plex's subfolder for TV-show trailer extras (``{show}/Trailers/…`` and
#: ``{show}/Saison NN/Trailers/…``). A video living under it is a re-downloadable
#: auxiliary asset, NOT the collected media — callers that must tell library
#: content from derived assets key off this name.
TV_TRAILER_SUBFOLDER: str = "Trailers"

AUDIO_EXTENSIONS: frozenset[str] = frozenset(
    {
        "mp3",
        "wav",
        "flac",
        "ogg",
        "m4a",
        "wma",
        "aac",
        "ac3",
        "dts",
        "mka",
        "opus",
        "m4b",
        "m4r",
    }
)

EBOOK_EXTENSIONS: frozenset[str] = frozenset(
    {
        "pdf",
        "epub",
        "mobi",
        "azw",
        "azw3",
        "djvu",
        "cbz",
        "cbr",
        "fb2",
        "lit",
    }
)

#: Subtitle files that may sit beside a video.
SUBTITLE_EXTENSIONS: frozenset[str] = frozenset({"srt", "sub", "idx", "ass", "ssa", "vtt", "sup", "smi"})

#: What sits beside a medium's video and is never the video: subtitles, metadata and what tools leave
#: (« .bak », « Thumbs.db », a shortcut), artwork, and audio (a show's « theme.mp3 », an external track).
#: A reader that must not take a side file for a held copy excludes these; it does not list the video
#: extensions, which would leave out a real video kept under one the pipeline does not handle
#: (« .iso », « .divx », « .ogm »).
SIDE_FILE_EXTENSIONS: frozenset[str] = (
    SUBTITLE_EXTENSIONS
    | AUDIO_EXTENSIONS
    | frozenset({"nfo", "txt", "xml", "json", "url", "lnk", "db", "ini", "log", "bak", "sfv", "md5"})
    | frozenset({"jpg", "jpeg", "png", "gif", "webp", "bmp", "tbn", "tif", "tiff", "ico", "svg"})
)


# ---------------------------------------------------------------------------
# FileType enum
# ---------------------------------------------------------------------------


class FileType(Enum):
    """Media type categories matching staging subdirectories.

    Distinct from :class:`personalscraper.core._contracts.MediaType`:
    ``MediaType`` is the API/metadata kind (2 values — ``tv`` / ``movie``);
    ``FileType`` is the sorter filesystem category (6 values below).

    Attributes:
        MOVIE: Films — sorted to the movies staging dir.
        TVSHOW: TV series — sorted to the tvshows staging dir.
        EBOOK: Ebooks — sorted to the ebooks staging dir.
        AUDIO: Audiobooks/music — sorted to the audio staging dir.
        APP: Applications — sorted to the apps staging dir.
        OTHER: Unrecognized type.
    """

    MOVIE = "movie"
    TVSHOW = "tvshow"
    EBOOK = "ebook"
    AUDIO = "audio"
    APP = "app"
    OTHER = "other"


# ---------------------------------------------------------------------------
# Shared filename predicate
# ---------------------------------------------------------------------------


def is_trailer_filename(name: str) -> bool:
    """Check if a filename is a flat Plex movie trailer (filename-only check).

    Movies place their trailer FLAT at the movie root following the Plex Local
    Media Assets convention: ``{media_name}-trailer.{ext}``. This predicate
    lets dedup logic exempt that trailer from duplicate-video detection so a
    movie with its trailer is not wrongly flagged as holding two feature videos.

    The match is purely on the filename stem: it is ``True`` only when the stem
    ends with the ``-trailer`` suffix (case-insensitive). A movie literally
    named "The Trailer" has stem "The Trailer" (no hyphen) and is NOT matched.

    Args:
        name: Filename (basename only; any directory part is ignored).

    Returns:
        ``True`` if the filename stem ends with ``-trailer`` (case-insensitive).
    """
    return Path(name).stem.casefold().endswith("-trailer")


# ---------------------------------------------------------------------------
# Scene-release sample + archive artifacts
# ---------------------------------------------------------------------------

# Subdirectory names that scene releases use for preview clips. A release dir
# named one of these (case-insensitive) holds a short ``*-sample.*`` clip that
# must never be mistaken for the real episode/feature video.
SAMPLE_DIR_NAMES: frozenset[str] = frozenset({"sample", "samples", "proof"})

# Archive container extensions. Scene releases ship the real video inside a
# multi-part RAR set; these are the *primary* archive extensions. Old-style RAR
# volumes (``.r00``..``.r99``) and new-style (``.partNN.rar``) are matched by
# ``is_archive_filename`` via regex in addition to this set.
ARCHIVE_EXTENSIONS: frozenset[str] = frozenset({"rar", "zip", "7z", "tar", "gz", "bz2", "cab"})

# Old-style RAR volume suffix: ``.r00``, ``.r01`` … ``.r99`` (the continuation
# volumes that follow the entry ``.rar``).
_RAR_VOLUME_RE = re.compile(r"\.r\d{2}$", re.IGNORECASE)


def is_sample_filename(name: str) -> bool:
    """Check whether a filename is a scene-release sample clip (name-only check).

    Scene releases name their preview clip ``{release}-sample.{ext}`` or
    ``{release}.sample.{ext}``, or simply ``sample.{ext}``. The match is strict
    on the stem suffix so a legitimate title that merely *contains* the word
    "sample" (e.g. ``Free.Sample.2012.1080p.x264.mkv``) is NOT matched — only a
    delimited ``-sample`` / ``.sample`` suffix (or the bare stem ``sample``).

    Args:
        name: Filename (basename only; any directory part is ignored).

    Returns:
        ``True`` if the filename stem marks it as a sample clip.
    """
    stem = Path(name).stem.casefold()
    return stem == "sample" or stem.endswith("-sample") or stem.endswith(".sample")


#: A video named like a sample, a trailer or an extra is one only below this size: scene preview clips
#: weigh 30-50 MB, and verify reads a video under 100 MB as a possible sample
#: (``verify/checks/structure.py``). A full-size video whose title ends in « Sample »
#: (``Show.S02E03.The.Sample.mkv``) is an episode (N-7); every destroying reader of such a name asks
#: the size too, and keeps a file whose size it cannot read.
SAMPLE_MAX_BYTES = 100 * 1024 * 1024


#: A disk holds ``<category folder>/<media folder>[/<sub folder>]``: a medium's folder is the first two segments.
MEDIA_FOLDER_DEPTH: Final[int] = 2


def media_folder_of(place: Path) -> Path:
    """The medium's folder a place of a disk is in.

    Args:
        place: A folder, or a file, by its path below the disk's root (the index's ``rel_path``).

    Returns:
        Its first two segments; fewer when the place has fewer.
    """
    return Path(*place.parts[:MEDIA_FOLDER_DEPTH])


def _folders_below(folder: PurePath, path: PurePath) -> frozenset[str]:
    """The folders on the way from a medium's folder to one of its files, folded, the medium's own left out.

    ONLY WHAT LIES BELOW THE MEDIUM'S FOLDER SAYS WHAT A FILE IS: the show « Extras », the film « Proof », a disk or a
    staging named with such a word hold media.

    Args:
        folder: The medium's folder.
        path: The file, under that folder.

    Returns:
        Their names.

    Raises:
        ValueError: The file is not under that folder: a caller gave a path of another root.
    """
    return frozenset(part.casefold().strip() for part in path.relative_to(folder).parts[:-1])


def in_trailers_folder(folder: PurePath, path: PurePath) -> bool:
    """Whether a medium's file lies under one of its ``Trailers/`` folders, whatever the case.

    Args:
        folder: The medium's folder.
        path: The file, under that folder.

    Returns:
        Whether it does.

    Raises:
        ValueError: The file is not under that folder.
    """
    return TV_TRAILER_SUBFOLDER.casefold() in _folders_below(folder, path)


def in_clips_folder(folder: PurePath, path: PurePath) -> bool:
    """Whether a medium's file lies in one of its ``Trailers/``, ``Sample/`` or ``Proof/`` folders.

    Args:
        folder: The medium's folder.
        path: The file, under that folder.

    Returns:
        Whether it does.

    Raises:
        ValueError: The file is not under that folder.
    """
    return not (SAMPLE_DIR_NAMES | {TV_TRAILER_SUBFOLDER.casefold()}).isdisjoint(_folders_below(folder, path))


def is_trailer_path(folder: PurePath, path: PurePath) -> bool:
    """Whether a medium's file is placed or named as a trailer: in a ``Trailers/`` folder of it, or ``…-trailer``.

    What a name says, no proof: what the folder's other videos say of it is ``core.clips``'s to tell.

    Args:
        folder: The medium's folder.
        path: The file, under that folder.

    Returns:
        Whether it is.

    Raises:
        ValueError: The file is not under that folder.
    """
    return in_trailers_folder(folder, path) or is_trailer_filename(path.name)


def is_sample_path(folder: PurePath, path: PurePath) -> bool:
    """Whether a medium's file is placed or named as a sample: in a ``Sample/`` or ``Proof/`` folder of it, or named so.

    The single predicate every video discovery keeps sample clips out with. It takes the medium's folder, so that no
    caller judges a file by the medium's own title nor by where the disk is mounted. What a name says, no proof: whether
    the film itself is so named is ``core.clips``'s to tell.

    Args:
        folder: The medium's folder.
        path: The file, under that folder.

    Returns:
        Whether it is.

    Raises:
        ValueError: The file is not under that folder.
    """
    return not SAMPLE_DIR_NAMES.isdisjoint(_folders_below(folder, path)) or is_sample_filename(path.name)


# Lowercased names of subdirectory types that contain bonus/extra content
# and must NEVER be used for title recovery, even as a fallback.
# Note: bare "specials" is intentionally absent — it is a legitimate Plex
# season-0 directory and should not be excluded.
EXTRAS_DIR_NAMES: frozenset[str] = frozenset(
    {
        "extras",
        "featurettes",
        "featurette",
        "bonus",
        "bonuses",
        "behind the scenes",
        "deleted scenes",
        "deleted",
        "interviews",
        "making of",
        "trailers",
        "supplements",
    }
)


def is_extras_path(folder: PurePath, path: PurePath) -> bool:
    """Whether a medium's file lies under one of its bonus folders.

    Args:
        folder: The medium's folder.
        path: The file, under that folder.

    Returns:
        ``True`` when a folder on its way is one of :data:`EXTRAS_DIR_NAMES`.

    Raises:
        ValueError: The file is not under that folder.
    """
    return not EXTRAS_DIR_NAMES.isdisjoint(_folders_below(folder, path))


def is_archive_filename(name: str) -> bool:
    """Check whether a filename is an archive container or RAR volume part.

    Matches primary archive extensions (:data:`ARCHIVE_EXTENSIONS`, e.g.
    ``.rar``/``.zip``/``.7z``) and old-style multi-volume RAR continuation
    parts (``.r00``..``.r99``). Used to (a) preserve a release directory from
    deletion when extraction failed (no silent data loss) and (b) block
    dispatch of an item that still holds un-extracted archives.

    Args:
        name: Filename (basename only).

    Returns:
        ``True`` if the filename is an archive container or RAR volume part.
    """
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in ARCHIVE_EXTENSIONS:
        return True
    return bool(_RAR_VOLUME_RE.search(name))


def archives_in(folder: Path) -> list[Path]:
    """The archives a folder still holds, at any depth: they keep its medium from being filed.

    Args:
        folder: The medium's folder.

    Returns:
        Them, sorted.
    """
    return sorted(one for one in folder.rglob("*") if one.is_file() and is_archive_filename(one.name))


# ---------------------------------------------------------------------------
# Trailer presence — THE shared rule
# ---------------------------------------------------------------------------


#: Extensions yt-dlp may produce for a trailer, in Plex-preference order.
TRAILER_EXTENSIONS: tuple[str, ...] = ("mp4", "mkv", "webm")

#: A yt-dlp per-format fragment left behind by an interrupted download —
#: ``{stem}.f137.mp4``, a video-only stream that was never merged. ``.part`` is
#: swept by the downloader's own cleanup; this residue is not, and a reboot or
#: a SIGKILL mid-download leaves it beside the trailer folder's real contents.
_FORMAT_FRAGMENT = re.compile(r"\.f\d+$")

#: Longest run of alphanumerics still readable as a file extension. ``suffix``
#: returns everything after the LAST dot in the name, so a dotted title with no
#: extension ("Mr. Robot - Saison 1 - trailer") yields a whole phrase; judging
#: that as an unknown extension would hide the file.
_LONGEST_EXTENSION = 5


def canonical_spelling_first(folder: Path) -> tuple[bool, str]:
    """Sort key putting the exact canonical trailer folder ahead of any variant.

    A plain ``sorted()`` would not do: it orders by codepoint, so ``TRAILERS``
    sorts BEFORE ``Trailers`` and the canonical spelling loses. Keying on exact
    equality states the intent instead of relying on where a spelling happens to
    fall in the alphabet, and it keeps the answer stable from run to run
    whatever variants a directory holds.

    Args:
        folder: A trailer-extras directory.

    Returns:
        A key ordering the exact canonical name first, then the rest by name.
    """
    return (folder.name != TV_TRAILER_SUBFOLDER, folder.name)


def trailer_folders_in(media_dir: Path) -> list[Path]:
    """Return every trailer-extras folder directly under *media_dir*.

    Matched case-insensitively against :data:`TV_TRAILER_SUBFOLDER`, because the
    storage mounts are case-sensitive and an earlier release wrote the folder in
    lowercase — so a show can carry two, which are two real directories. The
    canonical spelling sorts first when both are present.

    Args:
        media_dir: The media directory to look inside.

    Returns:
        Matching directories, canonical spelling first; empty when *media_dir*
        cannot be read.
    """
    wanted = TV_TRAILER_SUBFOLDER.casefold()
    try:
        folders = [entry for entry in media_dir.iterdir() if entry.is_dir() and entry.name.casefold() == wanted]
    except OSError:
        return []
    return sorted(folders, key=canonical_spelling_first)


def find_trailer_in_media_dir(media_dir: Path, minimum_size_bytes: int = 0) -> Path | None:
    """Return a show-level trailer already on disk, whatever layout wrote it.

    THE single rule for "does this show already have a trailer". It exists
    because the question was answered independently in four places — the
    download decision, the derived ``trailer_found`` index, the audit command
    and the orphan classifier — each naming one exact path,
    ``{show}/Trailers/{show}.{ext}``. A show whose trailer was placed by an
    earlier release keeps it in a lowercase ``trailers/`` under a different file
    name, so every one of them read it as absent. Four answers that must agree
    and do not is how a show gets a second trailer downloaded beside the one it
    owns, and how the shows that stop being downloaded for stay in the
    "missing" query forever.

    A file answers when it is not a sidecar and not an interrupted download.
    A name carrying no extension is NOT a sidecar: 128 of this library's 670
    trailer files have none (measured 2026-09-05), and the size floor is what
    keeps junk out.

    Args:
        media_dir: The show directory on disk.
        minimum_size_bytes: Smallest size counting as a trailer. ``0`` (the
            default) asks only whether a file is there, which is what a
            read-model wants; the downloader passes its configured floor.

    Returns:
        The trailer found, or ``None`` — including when *media_dir* is
        unreadable.
    """
    for folder in trailer_folders_in(media_dir):
        try:
            candidates = trailers_in_folder(folder)
        except OSError:
            continue
        for candidate in candidates:
            try:
                if candidate.stat().st_size >= minimum_size_bytes:
                    return candidate
            except OSError:
                continue
    return None


def trailers_in_folder(folder: Path) -> list[Path]:
    """Return the trailers of one of a show's trailer folders, whatever their names.

    Args:
        folder: The trailer folder.

    Returns:
        Its files that are neither a sidecar, an interrupted download nor a hidden file (macOS's own), by path.

    Raises:
        OSError: The folder cannot be read.
    """
    return [
        one
        for one in sorted(folder.iterdir())
        if not one.name.startswith(".") and not _is_not_a_trailer(one.name) and one.is_file()
    ]


def film_trailers(media_dir: Path, minimum_size_bytes: int = 0, *, film: str | None = None) -> list[Path]:
    """Return every trailer of a film: the videos at its folder's root named ``…-trailer``.

    THE single rule for a film, as :func:`find_trailer_in_media_dir` is for a show. What stands before the
    suffix says nothing: the version before this one wrote ``{title}-trailer`` and
    ``{folder} - trailer #1 -trailer``, several to a folder, this one writes ``{folder}-trailer``, and Plex
    takes them all. A reader that names one spelling reads the others as absent, and a second trailer is
    downloaded beside the first.

    The film's own video is never its trailer, even when the film's title itself ends with « -trailer ».

    Args:
        media_dir: The film's folder.
        minimum_size_bytes: Smallest size counting as a trailer.
        film: The film's folder name, when the folder bears another for the moment (parked by a replacement).

    Returns:
        Them, by path.

    Raises:
        OSError: The folder cannot be read.
    """
    folder = fold_text(media_dir.name if film is None else film)
    own = {folder, folder.rpartition(" (")[0]}
    return sorted(
        entry
        for entry in media_dir.iterdir()
        if is_trailer_filename(entry.name)
        and entry.suffix.lstrip(".").lower() in VIDEO_EXTENSIONS
        and not entry.name.startswith(".")
        and fold_text(entry.stem) not in own
        and entry.is_file()
        and entry.stat().st_size >= minimum_size_bytes
    )


def find_trailer(media_dir: Path, *, is_show: bool, minimum_size_bytes: int = 0) -> Path | None:
    """Return a trailer a medium already holds, whoever wrote it and under whatever name.

    Args:
        media_dir: The film's folder, or the show's.
        is_show: Whether it is a show.
        minimum_size_bytes: Smallest size counting as a trailer.

    Returns:
        One, or ``None`` — including when *media_dir* is unreadable.
    """
    if is_show:
        return find_trailer_in_media_dir(media_dir, minimum_size_bytes)
    try:
        return next(iter(film_trailers(media_dir, minimum_size_bytes)), None)
    except OSError:
        return None


def _is_not_a_trailer(name: str) -> bool:
    """Return True for a sidecar or an interrupted download, never for a video.

    Args:
        name: Bare filename inside a trailer folder.

    Returns:
        True when the file must not answer for the show's trailer.
    """
    if _FORMAT_FRAGMENT.search(Path(name).stem):
        return True  # {stem}.f137.mp4 — a stream that was never merged
    suffix = Path(name).suffix.lstrip(".").casefold()
    if not suffix or not suffix.isalnum() or len(suffix) > _LONGEST_EXTENSION:
        return False  # no extension to judge by — the size floor decides
    return suffix not in TRAILER_EXTENSIONS
