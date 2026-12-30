"""Two specials of one number, met at the filing of a show: which is a copy, and which is another one.

An ordinary episode is its number: the last arrival replaces the one filed. FOR SEASON 0, ONE NUMBER IS NOT ONE EPISODE
(:func:`~personalscraper.scraper.episode_manager.may_be_another_special`): a special is replaced, or left to the one in
place, only by one of the same words. Otherwise both stay, each under its own name, and the filing says it.

THE WORDS MUST BE ITS OWN. A release that names its show first (``Show.S00E03…``) was given the provider's title of that
number, which may be another special's: :func:`part_doubtful_specials` takes that title back from it when the library
holds the special of that title and nothing says the two are one.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Collection, Iterable
from pathlib import Path

from personalscraper.core.media_types import VIDEO_EXTENSIONS, is_trailer_filename
from personalscraper.core.path_forms import fold_text
from personalscraper.dispatch._item import _covered_episodes
from personalscraper.logger import get_logger
from personalscraper.naming_patterns import NamingPatterns
from personalscraper.scraper.episode_manager import (
    episode_file_stem,
    episode_name_span,
    may_be_another_special,
    released_as,
    special_is_proved,
    title_after_episode,
    words_of_release,
)
from personalscraper.scraper.held_images import season_folders
from personalscraper.verify.unplaced import is_unplaced

__all__ = [
    "another_beside",
    "goes_with",
    "holds_copy",
    "part_doubtful_specials",
    "replaced_by",
    "specials_beside",
    "videos_of",
]

log = get_logger("dispatch.specials")


def videos_of(files: Iterable[Path]) -> list[str]:
    """The episode videos among some files.

    Args:
        files: The files.

    Returns:
        Their names, trailers left out.
    """
    return [
        one.name
        for one in files
        if one.suffix.lstrip(".").lower() in VIDEO_EXTENSIONS and not is_trailer_filename(one.name)
    ]


def goes_with(file: str, videos: Collection[str]) -> str | None:
    """The video a season's file goes with: itself, or the one whose name it continues.

    Args:
        file: The file's name.
        videos: The videos of its folder.

    Returns:
        Its video; ``None`` when none is its own.
    """
    own = [one for one in videos if fold_text(file).startswith(fold_text(Path(one).stem))]
    return max(own, key=len, default=None)


def replaced_by(filed: str, staged: Collection[str]) -> bool:
    """Whether a special in place gives way to one of those staged.

    Args:
        filed: The name of the video in place.
        staged: The names of the staged ones.

    Returns:
        ``True`` when one says the same words and covers each of its episodes, or bears its very name: a folder holds
        one file of a name.
    """
    covered = _covered_episodes(filed)
    return bool(covered) and any(
        set(covered or ()) <= set(_covered_episodes(one) or ()) and not may_be_another_special(filed, one)
        for one in staged
    )


def holds_copy(show: Path, special: str) -> bool:
    """Whether a show's library folder holds a copy of a staged special.

    Args:
        show: Its folder.
        special: The staged video's name.

    Returns:
        ``True`` when one of its videos says the same words and covers each of its episodes; ``False`` for a folder
        that is not there.

    Raises:
        OSError: A folder could not be listed.
    """
    return show.is_dir() and any(
        replaced_by(special, [one]) for place in season_folders(show, 0) for one in videos_of(place.iterdir())
    )


def another_beside(special: str, filed: Collection[str]) -> tuple[str, ...]:
    """The videos in place that share a number with a special and are not its copies.

    Args:
        special: Its name.
        filed: The names of the videos in place.

    Returns:
        Them, in order.
    """
    covered = set(_covered_episodes(special) or ())
    return tuple(
        sorted(
            one for one in filed if covered & set(_covered_episodes(one) or ()) and may_be_another_special(special, one)
        )
    )


def specials_beside(
    source: Path, dest: Path, leave: frozenset[Path] = frozenset()
) -> tuple[tuple[str, tuple[str, ...]], ...]:
    """The staged specials that are filed beside others of their number.

    Args:
        source: The staged show.
        dest: Its library folder.
        leave: What stays in the staging, by path below *source*.

    Returns:
        Each with those it is kept beside; none when a folder cannot be read, which is logged: nothing hangs on it.
    """
    try:
        filed = [one for place in season_folders(dest, 0) for one in videos_of(place.iterdir())]
        staged = videos_of(
            one
            for place in season_folders(source, 0)
            for one in place.iterdir()
            if not is_unplaced(one.relative_to(source), leave)
        )
    except OSError as exc:
        log.warning("dispatch.specials_unread", item=source.name, error=str(exc))
        return ()
    found = tuple((one, others) for one in sorted(staged) if (others := another_beside(one, filed)))
    for one, others in found:
        log.warning("special_kept_beside_another", kept=list(others), filed=one)
    return found


def part_doubtful_specials(source: Path, dest: Path, leave: frozenset[Path], patterns: NamingPatterns) -> None:
    """Give each staged special that may not be the one it is named after a name of its own, before it is filed.

    Its title is its own when its release said it, or when the special in place came from the very same release.
    Otherwise it takes the words its release gave it, or the title with a number after it: the one in place is then
    another special for every step that follows, and stays. A special whose sheet does not say what it was released as
    is left as it is.

    Args:
        source: The staged show.
        dest: Its library folder.
        leave: What stays in the staging, by path below *source*.
        patterns: The naming patterns.

    Raises:
        OSError: A folder could not be read, or a file not renamed: the names are as they were.
    """
    if not dest.is_dir():
        return
    filed = [place / one for place in season_folders(dest, 0) for one in videos_of(place.iterdir())]
    if not filed:
        return
    for place in season_folders(source, 0):
        for name in videos_of(sorted(place.iterdir())):
            video = place / name
            copies = [one for one in filed if replaced_by(one.name, [name]) or replaced_by(name, [one.name])]
            span = episode_name_span(name)
            if not copies or span is None or is_unplaced(video.relative_to(source), leave):
                continue
            released = released_as(video)
            if released is None or released == name or special_is_proved(name, released):
                continue
            same = [one for one in filed if fold_text(released_as(one) or "") == fold_text(released)]
            if any(one in same for one in copies):
                continue
            if same:
                stem = same[0].stem
            elif words := words_of_release(released):
                stem = episode_file_stem(patterns, 0, span[1], words, span[2])
            else:
                title = (title_after_episode(video.stem) or "").strip(" -")
                taken = {fold_text(one.stem) for one in (*filed, *place.iterdir())}
                stem = next(
                    one
                    for number in range(2, len(taken) + 3)
                    if fold_text(one := episode_file_stem(patterns, 0, span[1], f"{title} ({number})", span[2]))
                    not in taken
                )
            log.warning("special_not_known_to_be_the_one_in_place", special=name, released=released, named=stem)
            _rename_with_its_files(video, stem)


def _rename_with_its_files(video: Path, stem: str) -> None:
    """Rename a staged special with its sheet, its image and its subtitles: all of them, or none.

    Args:
        video: The special.
        stem: Its new name, without extension.

    Raises:
        OSError: One could not be renamed, or its name is taken: each is back under its former one.
    """
    listed = [one for one in video.parent.iterdir() if one.is_file()]
    videos = videos_of(listed)
    former = unicodedata.normalize("NFC", video.stem)
    moves = [
        (one, one.with_name(stem + unicodedata.normalize("NFC", one.name)[len(former) :]))
        for one in listed
        if goes_with(one.name, videos) == video.name
    ]
    if taken := next((new for _, new in moves if new.exists()), None):
        raise FileExistsError(f"{taken} is taken")
    done: list[tuple[Path, Path]] = []
    try:
        for one, new in moves:
            one.rename(new)
            done.append((one, new))
    except OSError:
        for one, new in done:
            new.rename(one)
        raise
