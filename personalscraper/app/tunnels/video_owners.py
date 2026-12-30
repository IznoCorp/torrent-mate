"""Which journey brought each video of a staged folder: the one reading the audio check and the filing share.

Several releases of one medium may stand in its staged folder. The number of an episode does not say whose file it is:
a release chosen later covers the same number while its own file still lies unplaced beside it. THE PROOF IS THE FILE:
its identity on the disk (inode, size, date) is kept on the journey as it is sorted, and every rename inside the staging
keeps it. A journey sorted before that was kept, or whose video came out of an archive, is told by its release's name,
then by the episodes it covers, a copy of its own still unplaced ruling it out. Several journeys left: nobody can say.
"""

from __future__ import annotations

import stat
from collections.abc import Sequence
from pathlib import Path

from personalscraper.app.tunnels.model import Tunnel
from personalscraper.app.tunnels.staged_contents import episodes_covered, left_by_filing
from personalscraper.core.media_types import VIDEO_EXTENSIONS, is_archive_filename, is_sample_path
from personalscraper.logger import get_logger
from personalscraper.naming_patterns import release_key

__all__ = ["bringers", "placed_by", "surely_brought", "videos_brought"]

log = get_logger("app.tunnels.video_owners")


def _identity(file: Path) -> str | None:
    """What the disk knows a file by, whatever its name.

    Args:
        file: The file; no link is followed.

    Returns:
        Its inode, its size and its date in one word; ``None`` for anything but a file that can be read.
    """
    try:
        found = file.lstat()
    except OSError:
        return None
    return f"{found.st_ino}:{found.st_size}:{found.st_mtime_ns}" if stat.S_ISREG(found.st_mode) else None


def videos_brought(medium: Path) -> tuple[str, ...]:
    """Read the identities of a medium's videos before its sort moves them.

    Args:
        medium: The medium: a release's folder, or a lone file.

    Returns:
        Them, sorted, no sample among them; none for a medium that holds an archive, whose videos are not all there yet,
        or that cannot be read.
    """
    try:
        files = [medium] if medium.is_file() else [file for file in medium.rglob("*") if file.is_file()]
    except OSError as exc:
        log.warning("tunnel.videos_unidentified", medium=str(medium), error=str(exc))
        return ()
    if any(is_archive_filename(file.name) for file in files):
        return ()
    videos = [
        _identity(file)
        for file in files
        if file.suffix.lstrip(".").lower() in VIDEO_EXTENSIONS and not is_sample_path(medium, file)
    ]
    return tuple(sorted(one for one in videos if one is not None))


def bringers(folder: Path, journeys: Sequence[Tunnel]) -> dict[Path, tuple[Tunnel, ...]]:
    """Name the journeys that may have brought each video of a staged folder.

    Args:
        folder: The medium's folder.
        journeys: Those whose files are in it.

    Returns:
        By video, its path below the folder: the one that brought it; several when nothing tells them apart; none when
        it is no journey's.

    Raises:
        OSError: The folder cannot be listed whole.
    """
    from personalscraper.verify.unplaced import episode_videos, placed_videos  # noqa: PLC0415 — loads lazily

    videos = episode_videos(folder)
    placed = set(placed_videos(folder))
    unplaced = [video for video in videos if video not in placed]
    # A journey whose files are known brought no other: only those of which nothing is kept may have.
    unknown = [one for one in journeys if not one.brought_files] or list(journeys)
    found: dict[Path, tuple[Tunnel, ...]] = {}
    for video in videos:
        identity = _identity(folder / video)
        proven = tuple(one for one in journeys if identity is not None and identity in one.brought_files)
        found[video] = proven or _by_name(folder, video, unknown, journeys, unplaced if video in placed else [])
    return found


def _by_name(
    folder: Path, video: Path, asked: Sequence[Tunnel], journeys: Sequence[Tunnel], unplaced: Sequence[Path]
) -> tuple[Tunnel, ...]:
    """Name the journeys that may have brought a video no identity tells of.

    Args:
        folder: The medium's folder.
        video: The video, by path below it.
        asked: The journeys it may be of.
        journeys: Every journey of the folder.
        unplaced: Where the video is placed, those that are not.

    Returns:
        Those whose release's name it lies under; else those that cover its episode, none of which holds a copy of its
        own still unplaced; else those of which nothing says the episodes.
    """
    from personalscraper.verify.unplaced import episodes_at  # noqa: PLC0415 — idem

    names = {release_key(part) for part in video.parts}
    named = tuple(one for one in asked if release_key(one.release_name or "") in names)
    if named or any(release_key(one.release_name or "") in names for one in journeys):
        return named
    episodes = episodes_at(video)

    def left(one: Tunnel) -> bool:
        """Whether a journey's own copy of the video's episode is still unplaced beside it.

        Args:
            one: The journey.

        Returns:
            Whether it is.
        """
        own = release_key(one.release_name or "")
        return any(
            own in {release_key(part) for part in other.parts} and episodes & episodes_at(other) for other in unplaced
        ) or (bool(unplaced) and left_by_filing(one, folder, journeys))

    covering = tuple(one for one in asked if episodes & episodes_covered(one) and not left(one))
    return covering or tuple(one for one in asked if not episodes_covered(one) and not left(one))


def surely_brought(folder: Path, journeys: Sequence[Tunnel]) -> dict[Path, Tunnel | None]:
    """Name who surely brought each video of a staged folder: what may go when that journey's files are removed.

    STRICTER THAN :func:`bringers`, which also gives a journey what no other can have brought: that is enough to read a
    track, never to delete a file. Here the disk's identity says it, or the release's own folder, or, for a journey of
    which no identity is kept, an episode that it alone covers.

    Args:
        folder: The medium's folder.
        journeys: Those whose files may be in it.

    Returns:
        By video, its path below the folder: the journey, or ``None`` where there is any doubt.

    Raises:
        OSError: The folder cannot be listed whole.
    """
    from personalscraper.verify.unplaced import episodes_at  # noqa: PLC0415 — idem

    covered = {one.id: episodes_covered(one) for one in journeys}

    def surely(video: Path, maybe: tuple[Tunnel, ...]) -> bool:
        """Whether the one journey that may have brought a video did.

        Args:
            video: The video, by path below the folder.
            maybe: Those that may have.

        Returns:
            Whether it did.
        """
        if len(maybe) != 1:
            return False
        [mine] = maybe
        if (_identity(folder / video) or "") in mine.brought_files:
            return True
        if release_key(mine.release_name or "") in {release_key(part) for part in video.parent.parts}:
            return True
        episodes = episodes_at(video)
        others = [covered[one.id] for one in journeys if one.id != mine.id]
        return (
            not mine.brought_files
            and bool(episodes)
            and episodes <= covered[mine.id]
            and all(theirs and not episodes & theirs for theirs in others)
        )

    return {video: maybe[0] if surely(video, maybe) else None for video, maybe in bringers(folder, journeys).items()}


def placed_by(folder: Path, journeys: Sequence[Tunnel]) -> dict[tuple[int, int], Tunnel]:
    """Name who brought each placed episode of a staged show, where the file itself proves it.

    Args:
        folder: The show's staged folder.
        journeys: Those whose files may be in it.

    Returns:
        By ``(season, episode)``, the journey; an episode nothing proves is left out.

    Raises:
        OSError: The folder cannot be listed whole.
    """
    from personalscraper.verify.unplaced import episodes_at, placed_videos  # noqa: PLC0415 — idem

    kept = {identity: one for one in journeys for identity in one.brought_files}
    found: dict[tuple[int, int], Tunnel] = {}
    for video in placed_videos(folder) if kept else ():
        owner = kept.get(_identity(folder / video) or "")
        if owner is not None:
            found.update(dict.fromkeys(episodes_at(video), owner))
    return found
