"""What a staged folder holds, and which of it is one journey's own.

The episodes of one show share its staged folder: every journey sorted there names the same folder. An act that takes
the folder takes all of them, so what is shown, confirmed and compared is read here, in one place: every video of the
folder, and the videos that are one journey's alone. What cannot be told to be one journey's own is no journey's: it
goes with the whole folder or not at all.
"""

from __future__ import annotations

import os
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path, PurePosixPath
from typing import Final, Protocol

from personalscraper.app.library.copies import read_folder
from personalscraper.app.tunnels.model import Tunnel, TunnelId
from personalscraper.core import ApiError
from personalscraper.ingest.tracker import IngestTracker

__all__ = [
    "Confirmed",
    "Copies",
    "StagedVideo",
    "TorrentHolder",
    "copies_of",
    "files_with",
    "label_of",
    "own_videos",
    "unclaimed",
    "units_of",
    "videos_in",
]

#: The tracker's ``action`` for a torrent's files ingest copied, and for those it moved.
_COPIED: Final = "copied"
_MOVED: Final = "moved"


@dataclass(frozen=True, slots=True)
class StagedVideo:
    """One video of a staged folder.

    Attributes:
        name: Its path below the folder (NFC).
        size_bytes: Its size.
    """

    name: str
    size_bytes: int


@dataclass(frozen=True, slots=True)
class Confirmed:
    """What a removal was confirmed on: exactly what may go.

    Attributes:
        videos: Every video shown as going; ``None`` when the folder was shown as one that cannot be read.
        journey_id: The journey whose own videos go, the others staying; ``None`` for the whole folder.
        renamed: Its folder may have been renamed since, and its videos with it: their sizes alone are compared.
    """

    videos: tuple[StagedVideo, ...] | None
    journey_id: TunnelId | None = None
    renamed: bool = False


class Copies(StrEnum):
    """Whether the staging holds the only copy of a medium's files (``readStagedMediaCopies``)."""

    KEEPS_FILES = "keeps_files"
    ONLY_COPY = "only_copy"
    UNKNOWN = "unknown"


class TorrentHolder(Protocol):
    """The slice of the download client ``copies`` reads: the torrents it holds, by hash."""

    def get_by_hashes(self, hashes: set[str]) -> Sequence[object]:
        """Answer the torrents among *hashes* the client holds.

        Args:
            hashes: The hashes asked.

        Returns:
            One torrent per hash held.

        Raises:
            ApiError: The client does not answer (``TorrentClientError``).
        """
        ...


def copies_of(tunnel: Tunnel, tracker_path: Path, client: TorrentHolder | None) -> Copies:
    """Say whether the staging holds the only copy of one journey's files.

    Args:
        tunnel: The journey.
        tracker_path: Where the ingest records how it took each torrent.
        client: The torrent client; ``None`` when none is configured.

    Returns:
        The case.
    """
    if tunnel.info_hash is None:
        return Copies.ONLY_COPY if tunnel.wanted_id is None else Copies.UNKNOWN
    entry = IngestTracker(tracker_path).get_entry(tunnel.info_hash)
    action = None if entry is None else entry.get("action")
    if action == _MOVED:
        return Copies.ONLY_COPY
    if client is None:
        return Copies.UNKNOWN
    try:
        held = bool(client.get_by_hashes({tunnel.info_hash}))
    except ApiError:
        return Copies.UNKNOWN
    if not held:
        return Copies.ONLY_COPY
    return Copies.KEEPS_FILES if action == _COPIED else Copies.UNKNOWN


def videos_in(folder: Path) -> tuple[StagedVideo, ...] | None:
    """Read the videos of a staged folder.

    A folder that is a link is not read: what it holds is outside the staging.

    Args:
        folder: The folder.

    Returns:
        Them, by name; ``None`` when the folder cannot be read whole.
    """
    content = None if folder.is_symlink() else read_folder(folder)
    return None if content is None else tuple(StagedVideo(name, size) for name, size in sorted(content.videos.items()))


def _episodes(name: str) -> frozenset[tuple[int, int]]:
    """The episodes a file's or a folder's own name marks.

    Args:
        name: A path; its last part is read.

    Returns:
        The ``(season, episode)`` pairs.
    """
    from personalscraper.dispatch import covered_episodes  # noqa: PLC0415 — the engine is reached lazily

    return frozenset(covered_episodes(PurePosixPath(name).name, marked_only=True))


def _covered(tunnel: Tunnel) -> frozenset[tuple[int, int]]:
    """The episodes a journey's release covers, as the filing reads them (``EngineKernels._owners_in_folder``).

    Args:
        tunnel: The journey.

    Returns:
        The ``(season, episode)`` pairs; none when neither its name nor its sort says them.
    """
    from personalscraper.dispatch import covered_episodes  # noqa: PLC0415 — idem

    return frozenset(covered_episodes(tunnel.release_name or "") or tunnel.carried)


def own_videos(tunnel: Tunnel, on_folder: Sequence[Tunnel], names: Iterable[str]) -> tuple[str, ...]:
    """The videos of a shared folder that are one journey's alone.

    A video of several episodes is its own only when it covers them all, and an episode another journey of the folder
    covers too is neither's: the file there may be the other's. Beside a journey whose episodes are not known, which
    may have brought any of them, nothing is anyone's own.

    Args:
        tunnel: The journey.
        on_folder: Every journey of the folder.
        names: The folder's videos.

    Returns:
        Its own, in the order given.
    """
    others = [_covered(one) for one in on_folder if one.id != tunnel.id]
    if not all(others):
        return ()
    alone = _covered(tunnel).difference(*others)
    return tuple(name for name in names if (episodes := _episodes(name)) and episodes <= alone)


def unclaimed(on_folder: Sequence[Tunnel], names: Iterable[str]) -> bool:
    """Say whether a folder holds a video that none of its journeys brought, whose other copies nobody can tell.

    Args:
        on_folder: Every journey of the folder.
        names: The folder's videos.

    Returns:
        Whether it does; never beside a journey whose episodes are not known, which answers for any of them.
    """
    covered = [_covered(one) for one in on_folder]
    if not covered or not all(covered):
        return False
    claimed = frozenset[tuple[int, int]]().union(*covered)
    return any(not (episodes := _episodes(name)) or not episodes <= claimed for name in names)


def units_of(names: Sequence[str]) -> tuple[str, ...]:
    """Name what videos are, as a person reads it: their episodes, a run of them as one, else their file names.

    Args:
        names: The videos.

    Returns:
        ``S01E01``, ``S01E03-E05``…, in order, then the names of the files that mark no episode.
    """
    episodes = sorted({pair for name in names for pair in _episodes(name)})
    spans: list[list[tuple[int, int]]] = []
    for season, episode in episodes:
        if spans and spans[-1][-1] == (season, episode - 1):
            spans[-1].append((season, episode))
        else:
            spans.append([(season, episode)])
    said: list[str] = []
    for span in spans:
        season, first = span[0]
        code = f"S{season:02d}E{first:02d}"
        if len(span) == 2:
            said += [code, f"S{season:02d}E{span[1][1]:02d}"]
        else:
            said.append(code if len(span) == 1 else f"{code}-E{span[-1][1]:02d}")
    return (*said, *(PurePosixPath(name).name for name in names if not _episodes(name)))


def label_of(title: str, names: Sequence[str]) -> str:
    """Name a removal by everything it takes.

    Args:
        title: The show or the film.
        names: The videos that go.

    Returns:
        ``Silo · S01E01, S01E02``; the title alone for a lone video that marks no episode, or for none.
    """
    if not names or (len(names) == 1 and not _episodes(names[0])):
        return title
    units = units_of(names)
    # A folder kept for one episode is named after it already.
    return title if len(units) == 1 and title.endswith(units[0]) else f"{title} · {', '.join(units)}"


def files_with(folder: Path, own: Sequence[str], every: Sequence[str]) -> tuple[Path, ...]:
    """The files that go with some videos of a folder: them, and their own companions.

    A companion is named after its video, in the same directory (``<video>.fr.srt``, ``<video>-thumb.jpg``), the
    longest video name winning; or it is in a directory whose name marks episodes of these videos alone, no other
    video being there. Any other file is the folder's, and stays.

    Args:
        folder: The folder.
        own: The videos that go, by their path below it.
        every: Every video of the folder.

    Returns:
        The files, the videos last: what a removal that stops part way leaves is still a video of the journey's.

    Raises:
        OSError: A directory cannot be read, or one of the videos is not there: nothing may go.
    """

    def unread(error: OSError) -> None:
        """Stop at a directory that cannot be read.

        Args:
            error: Why.

        Raises:
            OSError: It.
        """
        raise error

    going, others = set(own), set(every) - set(own)
    episodes = frozenset[tuple[int, int]]().union(*(_episodes(name) for name in own))
    videos: list[Path] = []
    companions: list[Path] = []
    for current, _folders, names in os.walk(folder, onerror=unread):
        for name in names:
            path = Path(current) / name
            relative = unicodedata.normalize("NFC", path.relative_to(folder).as_posix())
            if relative in going:
                videos.append(path)
            elif relative not in others and (
                _named_after(relative, going, others) or _in_own_directory(relative, episodes, others)
            ):
                companions.append(path)
    if len(videos) != len(going):
        raise FileNotFoundError(f"{len(going) - len(videos)} of the videos to remove are not in {folder.name!r}")
    return (*sorted(companions), *sorted(videos))


def _named_after(relative: str, going: set[str], others: set[str]) -> bool:
    """Whether a file is named after a video that goes, and after no other more closely.

    Args:
        relative: The file, by its path below the folder.
        going: The videos that go.
        others: The videos that stay.

    Returns:
        Whether it is.
    """

    def closest(videos: set[str]) -> int:
        """The length of the longest video name this file's begins with; 0 for none."""
        stems = (video.removesuffix(PurePosixPath(video).suffix) for video in videos)
        return max((len(stem) for stem in stems if relative.startswith((f"{stem}.", f"{stem}-"))), default=0)

    return closest(going) > closest(others)


def _in_own_directory(relative: str, episodes: frozenset[tuple[int, int]], others: set[str]) -> bool:
    """Whether a file is in a directory of the videos that go alone.

    Args:
        relative: The file, by its path below the folder.
        episodes: The episodes of the videos that go.
        others: The videos that stay.

    Returns:
        Whether one of its directories marks only those episodes and holds no video that stays.
    """
    return any(
        (marked := _episodes(str(directory)))
        and marked <= episodes
        and not any(other.startswith(f"{directory}/") for other in others)
        for directory in PurePosixPath(relative).parents
        if directory.name
    )
