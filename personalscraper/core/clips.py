"""Which videos of a medium's folder are its clips (trailer, sample, extra), and which may be the medium itself.

THE QUESTION IS ASKED OF THE FOLDER, never of a name alone: a film may be titled « The Long-trailer », an episode « The
Sample ». A video named as a clip is one only beside its film; when it is the only video, it may be the film. Every act
that deletes a video on its name, or moves one away, asks :func:`judge_videos` or :func:`read_videos`, and takes only
what is :attr:`Kind.CLIP`.
"""

from __future__ import annotations

import os
import re
import stat
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass
from enum import Enum, auto
from pathlib import Path, PurePath
from typing import Final

from personalscraper.core.media_types import (
    AUDIO_EXTENSIONS,
    EBOOK_EXTENSIONS,
    SAMPLE_DIR_NAMES,
    SAMPLE_MAX_BYTES,
    SIDE_FILE_EXTENSIONS,
    TV_TRAILER_SUBFOLDER,
    VIDEO_EXTENSIONS,
    is_archive_filename,
    is_sample_path,
    is_trailer_filename,
)
from personalscraper.core.path_forms import fold_text
from personalscraper.naming_patterns import MAX_BARE_SPAN

__all__ = [
    "FolderVideos",
    "Kind",
    "TRAILER_MAX_BYTES",
    "films_among",
    "judge_videos",
    "named_as_clip",
    "read_videos",
]

#: The heaviest trailer the application downloads (``trailers.filters.max_filesize_mb``'s default): up to it, a video
#: named « …-trailer » beside its film is a trailer whatever the rest of its name.
TRAILER_MAX_BYTES: Final = 500 * 1024 * 1024

#: What ends the name of a clip, taken off to read whose clip it is.
_MARKERS: Final = frozenset({"trailer", "sample", "teaser", "extra"})
#: What the version before this one wrote: « {folder} - trailer #1 -trailer ».
_NUMBERED: Final = re.compile(r"(.+) - trailer #\d+ -trailer")
#: The episodes a name gives: « S01E02 », « S01E02E03 », « S01E02-E04 », « S01E02-04 », « 1x02 » (a frame size is
#: none, nor is the « -1080p » after an episode).
_EPISODES: Final = re.compile(
    r"(?<![a-z0-9])s(\d{1,4})[ ._]?e(\d{1,4})((?:-?e\d{1,4})*)(?:[-–](\d{1,4})(?![\dpi]))?", re.IGNORECASE
)
_CROSSED: Final = re.compile(r"(?<!\d)(\d{1,2})x(\d{1,3})(?!\d)")


class Kind(Enum):
    """What a video of a medium's folder is."""

    MEDIUM = auto()
    #: Named as a clip, and nothing says it is one: it may be the film.
    DOUBTFUL = auto()
    CLIP = auto()


@dataclass(frozen=True)
class FolderVideos:
    """The videos of a medium's folder, each path under that folder.

    Attributes:
        medium: Its films or episodes.
        doubtful: Those named as a clip that may be the film.
        clips: Its trailers, samples and extras.
        film_beside: Whether something else may hold the film: an archive, a disc image, a linked folder.
    """

    medium: frozenset[Path]
    doubtful: frozenset[Path]
    clips: frozenset[Path]
    film_beside: bool


def _words(text: str) -> tuple[str, ...]:
    """A name's words, folded: « L'Âge de glace 4  La dérive » and « L'âge de glace 4 - la dérive » are one title."""
    return tuple(re.findall(r"\w+", fold_text(text)))


def _names_of(folder: str) -> set[tuple[str, ...]]:
    """The words a medium's files start from: its folder's name, with its year and without."""
    return {_words(folder), _words(re.sub(r" \(\d{4}\)$", "", folder))}


def _episodes(name: str) -> frozenset[tuple[int, int]]:
    """The episodes a name gives, none for a name that gives none."""
    found = _EPISODES.search(name)
    if found is None:
        crossed = _CROSSED.search(name)
        return frozenset() if crossed is None else frozenset({(int(crossed[1]), int(crossed[2]))})
    season, numbers = int(found[1]), [int(found[2]), *map(int, re.findall(r"\d+", found[3]))]
    if "-" in found[3]:
        numbers = list(range(min(numbers), max(numbers) + 1))
    if found[4] and 0 < int(found[4]) - max(numbers) <= MAX_BARE_SPAN:
        numbers += range(max(numbers) + 1, int(found[4]) + 1)
    return frozenset((season, number) for number in numbers)


def _lies_in(below: PurePath, folders: frozenset[str]) -> bool:
    """Whether a path below the medium's folder goes through a folder of one of those names."""
    return any(part.casefold() in folders for part in below.parts[:-1])


_TRAILERS_FOLDER: Final = frozenset({TV_TRAILER_SUBFOLDER.casefold()})


def named_as_clip(below: PurePath) -> bool:
    """Whether a video is named as a trailer or a sample, or lies in a folder of them: what a name says, no proof.

    Args:
        below: Its path below the medium's folder.

    Returns:
        Whether it is.
    """
    return _lies_in(below, _TRAILERS_FOLDER) or is_trailer_filename(below.name) or is_sample_path(PurePath(), below)


def _by_itself(one: PurePath, size: int | None, own: Collection[tuple[str, ...]]) -> Kind | None:
    """What a video named as a clip is, when nothing beside it is needed to say it.

    Args:
        one: Its path below the medium's folder.
        size: Its size, ``None`` when it cannot be read.
        own: The names the medium is known by, in words.

    Returns:
        It, ``None`` when the folder's other videos say it.
    """
    if _lies_in(one, _TRAILERS_FOLDER):
        return Kind.CLIP
    if size is None:
        return Kind.DOUBTFUL
    if size >= SAMPLE_MAX_BYTES and not is_trailer_filename(one.name):
        return Kind.MEDIUM
    if _lies_in(one, SAMPLE_DIR_NAMES) and size < SAMPLE_MAX_BYTES:
        return Kind.CLIP
    words = _words(one.stem)
    if words not in own:
        return None
    if is_trailer_filename(one.name):
        return Kind.MEDIUM
    # Under a sample's size: « sample.mkv » in « Sample (2019) » is any release's sample, and the folder's other videos
    # say it; « Free-sample.mkv » in « Free-sample (2012) » may be the film whatever stands beside it.
    return None if len(words) == 1 else Kind.DOUBTFUL


def _is_clip(
    one: PurePath,
    size: int,
    own: Collection[tuple[str, ...]],
    films: Collection[tuple[str, ...]],
    *,
    film_beside: bool,
) -> bool:
    """Whether a video named as a clip is one, its folder's films known.

    Args:
        one: Its path below the medium's folder.
        size: Its size.
        own: The names the medium is known by, in words.
        films: The names of its folder's films or episodes, in words.
        film_beside: Whether something other than a video may hold the film.

    Returns:
        Whether it is.
    """
    numbered = _NUMBERED.fullmatch(fold_text(one.stem))
    if numbered and _words(numbered[1]) in own:
        return True
    words = _words(one.stem)
    base = words[:-1] if words and words[-1] in _MARKERS else words
    if films and is_trailer_filename(one.name):
        return base in own or base in films or size <= TRAILER_MAX_BYTES
    return size < SAMPLE_MAX_BYTES and (bool(films) or film_beside or base in own)


def judge_videos(
    folder: str,
    videos: Mapping[PurePath, int | None],
    *,
    film_beside: bool = False,
    named: Callable[[PurePath], bool] = named_as_clip,
    names: Iterable[str] = (),
) -> dict[PurePath, Kind]:
    """Say what each video of a medium's folder is.

    A clip is, under a clip's name:

    * a file of a ``Trailers/`` folder; a file of a ``Sample/`` one under :data:`SAMPLE_MAX_BYTES`;
    * a trailer beside its film: named after it or after the folder, at any size; any other, up to
      :data:`TRAILER_MAX_BYTES`;
    * a sample or an extra beside its film, under :data:`SAMPLE_MAX_BYTES`: from there up none is one;
    * with no film left, only what is named after the folder and under :data:`SAMPLE_MAX_BYTES`
      (« Heat-trailer » in « Heat (1995) »), and « {folder} - trailer #1 -trailer » at any size.

    An episode number makes an episode, unless another video holds that episode. A video that bears the folder's own
    name is the medium, a sample's name asking a film's size too. An unread size proves nothing.

    Args:
        folder: The medium's folder name.
        videos: Its videos, all of them, by their path below it, with their size; ``None`` for one that cannot be read.
        film_beside: Whether something other than a video may hold the film (an archive).
        named: What a name must say for a video to be judged at all.
        names: Other names the medium is known by (its sheet's).

    Returns:
        What each is.
    """
    own = {one for one in (*_names_of(folder), *map(_words, names)) if one}
    kinds = {one: _by_itself(one, size, own) if named(one) else Kind.MEDIUM for one, size in videos.items()}
    media = [one for one, kind in kinds.items() if kind is Kind.MEDIUM]
    held = frozenset(episode for one in media for episode in _episodes(one.name))
    films = {_words(one.stem) for one in media}
    judged: dict[PurePath, Kind] = {}
    for one, kind in kinds.items():
        if kind is not None:
            judged[one] = kind
        elif (episodes := _episodes(one.name)) and not film_beside and held.isdisjoint(episodes):
            judged[one] = Kind.MEDIUM
        else:
            clip = _is_clip(one, videos[one] or 0, own, films, film_beside=film_beside)
            judged[one] = Kind.CLIP if clip else Kind.DOUBTFUL
    return judged


def films_among(folder: Path, videos: Iterable[Path], *, film_beside: bool = False) -> list[Path]:
    """The videos of a medium's folder that are its film or its episodes, for a reader that names or shows one.

    A video no clip's name marks comes first: one that a name marks is the film only when it is alone, of a film's size,
    and nothing else may hold the film. « sample.mkv » beside the film of « Sample (2019) » is never that film.

    Args:
        folder: The medium's folder.
        videos: The videos looked at, under that folder.
        film_beside: Whether something other than a video may hold the film (an archive).

    Returns:
        Them, in their order; none when nothing proves one.
    """

    def size_of(video: Path) -> int | None:
        """Its size, ``None`` when it cannot be read."""
        try:
            return video.stat().st_size
        except OSError:
            return None

    looked = list(videos)
    plain = [one for one in looked if not named_as_clip(one.relative_to(folder))]
    if plain or film_beside:
        return plain
    kinds = judge_videos(folder.name, {one.relative_to(folder): size_of(one) for one in looked})
    return [one for one in looked if kinds[one.relative_to(folder)] is Kind.MEDIUM]


def read_videos(
    media_dir: Path,
    *,
    film_beside: bool = False,
    named: Callable[[PurePath], bool] = named_as_clip,
    names: Iterable[str] = (),
) -> FolderVideos:
    """Read a medium's folder, at any depth, and say what each of its videos is.

    Args:
        media_dir: The medium's folder.
        film_beside: See :func:`judge_videos`; what the folder shows of it is added.
        named: See :func:`judge_videos`.
        names: See :func:`judge_videos`.

    Returns:
        Its videos; macOS's « ._ » files are none.

    Raises:
        OSError: A folder of it cannot be listed: what it holds is unknown, never « gone ».
    """

    def refuse(error: OSError) -> None:
        """Stop at a folder that cannot be listed."""
        raise error

    videos: dict[PurePath, int | None] = {}
    for at, folders, files in os.walk(media_dir, onerror=refuse):
        film_beside = film_beside or any((Path(at) / one).is_symlink() for one in folders)
        for name in files:
            path = Path(at) / name
            below = path.relative_to(media_dir)
            extension = path.suffix.lstrip(".").lower()
            if name.startswith("._") or extension in SIDE_FILE_EXTENSIONS:
                continue
            try:
                found = path.lstat()
                size = found.st_size if stat.S_ISREG(found.st_mode) or stat.S_ISLNK(found.st_mode) else None
            except OSError:
                size = None
            if extension in VIDEO_EXTENSIONS:
                videos[below] = size
            elif not _lies_in(below, SAMPLE_DIR_NAMES | _TRAILERS_FOLDER):
                heavy = size is None or size >= SAMPLE_MAX_BYTES
                unknown = extension not in AUDIO_EXTENSIONS | EBOOK_EXTENSIONS
                film_beside = film_beside or is_archive_filename(name) or (heavy and unknown)
    kinds = judge_videos(media_dir.name, videos, film_beside=film_beside, named=named, names=names)

    def of(kind: Kind) -> frozenset[Path]:
        """The videos of one kind."""
        return frozenset(media_dir / below for below, one in kinds.items() if one is kind)

    return FolderVideos(of(Kind.MEDIUM), of(Kind.DOUBTFUL), of(Kind.CLIP), film_beside)
