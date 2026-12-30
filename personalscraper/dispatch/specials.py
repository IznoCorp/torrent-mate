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
from collections.abc import Collection, Iterable, Iterator
from itertools import count
from pathlib import Path

from personalscraper.core.media_types import VIDEO_EXTENSIONS, is_trailer_filename
from personalscraper.core.path_forms import fold_text
from personalscraper.dispatch._item import _covered_episodes
from personalscraper.logger import get_logger
from personalscraper.naming_patterns import NamingPatterns
from personalscraper.scraper.episode_manager import (
    SheetUnread,
    episode_file_stem,
    episode_name_span,
    is_one_release,
    is_untitled_special,
    may_be_another_special,
    released_as,
    special_is_proved,
    title_after_episode,
    words_of_release,
)
from personalscraper.scraper.held_images import season_folders
from personalscraper.verify.unplaced import is_unplaced

__all__ = [
    "SpecialNotRenamed",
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


class SpecialNotRenamed(Exception):
    """A staged special could not take a name of its own; each file is under its former one, or logged."""

    def __init__(self, file: str, cause: OSError) -> None:
        """Keep what the filing says of it.

        Args:
            file: The special.
            cause: What the disk answered.
        """
        super().__init__(f"{file}: {cause}")
        self.file = file
        self.cause = cause


def _is_copy(one: str, other: str) -> bool:
    """Whether either of two specials would give way to the other at the merge.

    Args:
        one: A video's name.
        other: Another's.

    Returns:
        Whether it would.
    """
    return replaced_by(one, [other]) or replaced_by(other, [one])


def _is_known_same(name: str, released: str | None, filed: Path) -> bool:
    """Whether something says that a staged special and one in place are the same.

    Args:
        name: The name the staged one bears, or would.
        released: The name it was released under; ``None`` when its sheet cannot be read.
        filed: The one in place.

    Returns:
        Whether the two releases say so, or, for one in place whose sheet does not keep its release, whether the
        staged one's says the title both bear. A sheet that cannot be read says nothing: a doubt.
    """
    if released is None:
        return False
    try:
        theirs = released_as(filed)
    except SheetUnread as exc:
        log.warning("special_release_unread", filename=filed.name, error=str(exc))
        return False
    return special_is_proved(name, released) if theirs is None else is_one_release(released, theirs)


def part_doubtful_specials(source: Path, dest: Path, leave: frozenset[Path], patterns: NamingPatterns) -> None:
    """Give each staged special that may not be the one it is named after a name of its own, before it is filed.

    It keeps its name, and replaces the one in place, only when both are known to be the same (:func:`_is_known_same`).
    Otherwise it takes the name of the one in place it is known to be, else the words its release gave it, else its
    title with the next free number: the special it was named after is then another one for every step that follows,
    and stays. One with no sheet is left as it is: the scrape writes none for a special kept under words of its own.
    A sheet that does not say what it was released as was written before that name was kept: a doubt like the others.

    Args:
        source: The staged show.
        dest: Its library folder.
        leave: What stays in the staging, by path below *source*.
        patterns: The naming patterns.

    Raises:
        OSError: A folder could not be listed.
        SpecialNotRenamed: One could not be renamed.
    """
    if not dest.is_dir():
        return
    filed = [place / one for place in season_folders(dest, 0) for one in videos_of(place.iterdir())]
    if not filed:
        return
    for place in season_folders(source, 0):
        for name in videos_of(sorted(place.iterdir())):
            video = place / name
            copies = [one for one in filed if _is_copy(name, one.name)]
            span = episode_name_span(name)
            if not copies or span is None or is_unplaced(video.relative_to(source), leave):
                continue
            released: str | None = None
            try:
                released = released_as(video)
            except SheetUnread as exc:
                log.warning("special_release_unread", filename=name, error=str(exc))
            else:
                # A name with no title is its release's: the merge judges it. One that says a title is judged below.
                untitled = released == name and is_untitled_special(name)
                if untitled or (released is None and not video.with_suffix(".nfo").is_file()):
                    continue
            if all(_is_known_same(name, released, one) for one in copies):
                continue
            moves = _own_name(video, span, released, filed, patterns)
            named = next(new.name for one, new in moves if one == video)
            log.warning("special_not_known_to_be_the_one_in_place", special=name, released=released, named=named)
            _rename_together(video, moves)


def _own_name(
    video: Path, span: tuple[int, int, int], released: str | None, filed: list[Path], patterns: NamingPatterns
) -> list[tuple[Path, Path]]:
    """The first name free for a special beside the one it is not known to be.

    Args:
        video: The special.
        span: Its season, its first and its last number.
        released: The name it was released under; ``None`` when unknown.
        filed: The specials in place.
        patterns: The naming patterns.

    Returns:
        Its files and the name each takes: none is taken in the staging, nor by a special in place it may not be.

    Raises:
        OSError: Its folder could not be listed.
    """
    _, first, last = span
    title = (title_after_episode(video.stem) or "").strip(" -")
    words = None if released is None else words_of_release(released)

    def names() -> Iterator[str]:
        """The names to try, the best first.

        Yields:
            Them, without end.
        """
        for one in filed:
            if episode_name_span(one.name) == span and _is_known_same(one.name, released, one):
                yield one.stem
        if words:
            yield episode_file_stem(patterns, 0, first, words, last)
        for number in count(2):
            yield episode_file_stem(patterns, 0, first, f"{title} ({number})", last)

    listed = [one for one in video.parent.iterdir() if one.is_file()]
    videos = videos_of(listed)
    former = len(unicodedata.normalize("NFC", video.stem))
    # « The Bride (2).fr.srt » continues « The Bride » and is another one's: its own go on with « . » or « - ».
    own = [
        one
        for one in listed
        if goes_with(one.name, videos) == video.name
        and unicodedata.normalize("NFC", one.name)[former:].startswith((".", "-"))
    ]
    for stem in names():
        name = f"{stem}{video.suffix}"
        moves = [(one, one.with_name(stem + unicodedata.normalize("NFC", one.name)[former:])) for one in own]
        if not any(new.exists() for _, new in moves) and all(
            _is_known_same(name, released, one) for one in filed if _is_copy(name, one.name)
        ):
            return moves
    raise AssertionError("the numbers have no end")


def _rename_together(video: Path, moves: list[tuple[Path, Path]]) -> None:
    """Rename a staged special with its sheet, its image and its subtitles: all of them, or none.

    Args:
        video: The special.
        moves: Its files, and the name each takes.

    Raises:
        SpecialNotRenamed: One could not be: the others are put back under their former name, each on its own.
    """
    done: list[tuple[Path, Path]] = []
    try:
        for one, new in moves:
            one.rename(new)
            done.append((one, new))
    except OSError as exc:
        for one, new in done:
            try:
                new.rename(one)
            except OSError as again:
                log.error("special_not_put_back", file=new.name, former=one.name, error=str(again))
        raise SpecialNotRenamed(video.name, exc) from exc
