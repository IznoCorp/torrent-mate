"""Which files of a staged show the scrape has placed, and which it has not: a filing takes the first only.

The episodes of one show share its staged folder, whatever releases brought them. The scrape puts each episode it
knows into its season folder, under its own name; one the catalogue does not know stays where the sort put it, in
its release's folder or at the show's root. The checks of a show pass as soon as one episode is placed, so a filing
that took the folder whole took the others too, unnamed and attached to no episode. This is the one reading that
tells them apart, for the verification, the filing and the journeys.

A release the scrape did not place keeps its own name in the staging, its folder's or its lone file's: that name, never
the number of its episode, says whose files stayed. :func:`releases_left` is the one answer to « did this release's
files leave the staging? »; the provenance, the seeding obligation and the journey all read it.
"""

from __future__ import annotations

import os
from collections.abc import Iterable, Mapping
from pathlib import Path

from personalscraper.core.media_types import VIDEO_EXTENSIONS, is_extras_path, is_sample_path, is_trailer_filename
from personalscraper.naming_patterns import SEASON_DIR_RE, release_key
from personalscraper.verify.episode_names import is_episode_file_name

__all__ = [
    "Episodes",
    "episode_videos",
    "episodes_at",
    "is_unplaced",
    "placed_videos",
    "releases_left",
    "staged_releases",
    "unplaced_entries",
    "unplaced_videos",
]

#: The ``(season, episode)`` pairs a release or a file covers.
Episodes = frozenset[tuple[int, int]]


def episode_videos(show: Path) -> list[Path]:
    """The episode videos a show folder holds, at any depth: no trailer, no sample, nothing under an extras folder.

    Args:
        show: The show's folder.

    Returns:
        Their paths below it, sorted.

    Raises:
        OSError: A folder of the show cannot be listed: what it holds is unknown, never « nothing ».
    """

    def refuse(error: OSError) -> None:
        """Let an unreadable folder be said.

        Args:
            error: What the listing raised.

        Raises:
            OSError: It.
        """
        raise error

    found: list[Path] = []
    for base, _dirs, names in os.walk(show, onerror=refuse):
        for name in names:
            file = Path(base) / name
            below = file.relative_to(show)
            if (
                file.suffix.lstrip(".").lower() in VIDEO_EXTENSIONS
                and not is_trailer_filename(name)
                and not is_sample_path(below)
                and not is_extras_path(below)
            ):
                found.append(below)
    return sorted(found)


def _in_season(below: Path) -> bool:
    """Whether a file lies directly in a season folder.

    Args:
        below: Its path below the show's folder.

    Returns:
        Whether it does.
    """
    return len(below.parts) == 2 and SEASON_DIR_RE.match(below.parts[0]) is not None


def placed_videos(show: Path) -> tuple[Path, ...]:
    """The episodes a show's scrape placed: in their season folder, under an episode's name.

    Args:
        show: The show's folder.

    Returns:
        Their paths below it, sorted.

    Raises:
        OSError: A folder of the show cannot be listed.
    """
    return tuple(below for below in episode_videos(show) if _in_season(below) and is_episode_file_name(below.name))


def unplaced_videos(show: Path) -> tuple[Path, ...]:
    """The episode videos a show's scrape left where they were, beside at least one it placed.

    A video lying in a season folder under another name is none of them: ``episode_renamed`` refuses the show for it.

    Args:
        show: The show's folder.

    Returns:
        Their paths below it, sorted; none when nothing is placed, the folder then being filed or refused whole.

    Raises:
        OSError: A folder of the show cannot be listed.
    """
    if not placed_videos(show):
        return ()
    return tuple(below for below in episode_videos(show) if not _in_season(below))


def unplaced_entries(show: Path) -> frozenset[Path]:
    """What a filing of a show leaves in the staging: each unplaced video with what came along with it.

    A release's folder stays whole (its subtitles, its NFO). A lone video at the show's root stays with the files
    that bear its name.

    Args:
        show: The show's folder.

    Returns:
        The files and the folders, by their path below the show's.

    Raises:
        OSError: A folder of the show cannot be listed.
    """
    kept: set[Path] = set()
    for video in unplaced_videos(show):
        if len(video.parts) == 1:
            kept.update(Path(one.name) for one in show.iterdir() if one.is_file() and one.name.startswith(video.stem))
        elif SEASON_DIR_RE.match(video.parts[0]) is not None:
            kept.add(Path(*video.parts[:2]))
        else:
            kept.add(Path(video.parts[0]))
    return frozenset(kept)


def is_unplaced(below: Path, entries: Iterable[Path]) -> bool:
    """Whether a file is among what a filing leaves.

    Args:
        below: Its path below the show's folder.
        entries: What the filing leaves (:func:`unplaced_entries`).

    Returns:
        Whether it is one of them, or in one.
    """
    return any(below == one or one in below.parents for one in entries)


def _entry_of(below: Path) -> Path:
    """The file or the folder an unplaced video came in, which bears its release's name.

    Args:
        below: The video's path below the show's folder.

    Returns:
        Its path below the show's folder: a release's folder may lie in a season's.
    """
    nested = len(below.parts) > 1 and SEASON_DIR_RE.match(below.parts[0]) is not None
    return Path(*below.parts[: 2 if nested else 1])


def episodes_at(below: Path) -> Episodes:
    """The episodes a staged video covers, by its own name, else by the nearest of its folders that says them.

    Args:
        below: Its path below the show's folder.

    Returns:
        The ``(season, episode)`` pairs; none when no name says them.
    """
    from personalscraper.dispatch import covered_episodes

    for name in reversed(below.parts):
        if SEASON_DIR_RE.match(name) is not None:
            continue
        covered = covered_episodes(name, marked_only=True) or covered_episodes(name)
        if covered:
            return frozenset(covered)
    return frozenset()


def staged_releases(show: Path) -> dict[str, Episodes]:
    """The releases of which a staged show holds a video the scrape did not place.

    Args:
        show: The show's folder.

    Returns:
        By :func:`~personalscraper.naming_patterns.release_key`, the episodes their unplaced videos cover.

    Raises:
        OSError: A folder of the show cannot be listed.
    """
    found: dict[str, Episodes] = {}
    for below in episode_videos(show):
        if not _in_season(below):
            key = release_key(_entry_of(below).name)
            found[key] = found.get(key, frozenset()) | episodes_at(below)
    return found


def releases_left(show: Path, brought: Mapping[str, Episodes]) -> frozenset[str]:
    """The releases of which a filing of a staged show takes no episode: every video they brought stays there.

    A pack of which the scrape placed an episode is none of them: part of it is filed, so its records name the
    library's folder. That is known from the episodes it brought: one that stays no more and is placed was its own.
    A release that brought one episode is left whenever its video is there, whoever placed the same one.

    Args:
        show: The show's folder, before the filing.
        brought: What the releases brought, by release key, as their journeys know it; one it does not name is read
            by its own name, and a pack nothing says the episodes of by the seasons it still holds.

    Returns:
        Their release keys; none when nothing is placed, the folder then being filed or refused whole.

    Raises:
        OSError: A folder of the show cannot be listed.
    """
    in_place = placed_videos(show)
    if not in_place:
        return frozenset()
    placed = Episodes().union(*(episodes_at(below) for below in in_place))
    names = {release_key(_entry_of(below).name): _entry_of(below).name for below in unplaced_videos(show)}
    left: set[str] = set()
    for key, there in staged_releases(show).items():
        own = brought.get(key) or episodes_at(Path(names[key]))
        if own:
            taken = own - there if len(own) > 1 else Episodes()
        else:
            seasons = {season for season, _ in there}
            taken = Episodes(one for one in placed if one[0] in seasons) - there
        if not taken & placed:
            left.add(key)
    return frozenset(left)
