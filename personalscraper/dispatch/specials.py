"""Two specials of one number, met at the filing of a show: which is a copy, and which is another one.

An ordinary episode is its number: the last arrival replaces the one filed. FOR SEASON 0, ONE NUMBER IS NOT ONE EPISODE
(:func:`~personalscraper.scraper.episode_manager.may_be_another_special`): a special is replaced, or left to the one in
place, only by one of the same words. Otherwise both stay, each under its own name, and the filing says it.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable
from pathlib import Path

from personalscraper.core.media_types import VIDEO_EXTENSIONS, is_trailer_filename
from personalscraper.core.path_forms import fold_text
from personalscraper.dispatch._item import _covered_episodes
from personalscraper.logger import get_logger
from personalscraper.scraper.episode_manager import may_be_another_special
from personalscraper.scraper.held_images import season_folders
from personalscraper.verify.unplaced import is_unplaced

__all__ = ["another_beside", "goes_with", "holds_copy", "replaced_by", "specials_beside", "videos_of"]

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
        set(covered or ()) <= set(_covered_episodes(one) or ())
        and (fold_text(filed) == fold_text(one) or not may_be_another_special(filed, one))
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
            one
            for one in filed
            if covered & set(_covered_episodes(one) or ())
            and fold_text(one) != fold_text(special)
            and may_be_another_special(special, one)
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
