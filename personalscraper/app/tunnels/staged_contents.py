"""What a staged folder holds: its videos, their names for a person, and whether another copy of them exists.

The episodes of one show share its staged folder, and an act on it takes them all: what is shown, confirmed and
compared is read here, in one place.
"""

from __future__ import annotations

import itertools
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Final, Protocol

from personalscraper.app.library.copies import read_folder
from personalscraper.app.tunnels.model import ClosureReason, Resumes, Tunnel, TunnelState
from personalscraper.core import ApiError
from personalscraper.ingest.tracker import IngestTracker
from personalscraper.naming_patterns import release_key

if TYPE_CHECKING:
    from personalscraper.verify.unplaced import Episodes

__all__ = [
    "brought_to",
    "Confirmed",
    "Copies",
    "StagedVideo",
    "TorrentHolder",
    "copies_of",
    "episodes_covered",
    "journeys_on",
    "label_of",
    "left_by_filing",
    "left_superseded",
    "on_its_folder",
    "same_stop",
    "still_holds",
    "surely_filed",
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
    """What a removal of a staged folder was confirmed on: exactly what may go.

    Attributes:
        videos: Every video shown as going; ``None`` when the folder was shown as one that cannot be read.
        renamed: Its folder may have been renamed since, and its videos with it: their sizes alone are compared.
        journeys: Every journey of the folder, by id, when all of them were confirmed to end with it whole; ``None``
            for a removal asked from one card.
    """

    videos: tuple[StagedVideo, ...] | None
    renamed: bool = False
    journeys: tuple[str, ...] | None = None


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


def on_its_folder(tunnel: Tunnel) -> bool:
    """Whether the folder a tunnel names is its own now: on its way with it, or left on it by a person.

    Args:
        tunnel: The tunnel.

    Returns:
        Whether it is.
    """
    return tunnel.carries_staged_folder or tunnel.holds_set_aside


def left_superseded(tunnel: Tunnel) -> bool:
    """Whether a journey stopped before its filing (``superseded``) left its files in the folder it names.

    Args:
        tunnel: The tunnel.

    Returns:
        Whether it did, the folder neither seen gone nor moved away since.
    """
    return (
        tunnel.closure_reason is ClosureReason.SUPERSEDED
        and tunnel.folder_left_at is None
        and tunnel.folder_taken_by is None
    )


def same_stop(tunnel: Tunnel, other: Tunnel) -> bool:
    """Whether two journeys stopped alike on one staged folder: one card says both, and one answer is theirs both.

    Args:
        tunnel: A journey.
        other: Another.

    Returns:
        Whether both are blocked on the same folder, at the same step, for the same reason a person lifts.
    """
    return (
        tunnel.staging_path is not None
        and tunnel.staging_path == other.staging_path
        and all(
            one.state is TunnelState.BLOCKED and one.resumes is Resumes.HAND and one.carries_staged_folder
            for one in (tunnel, other)
        )
        and (tunnel.rung, tunnel.block_reason, tunnel.block_details)
        == (other.rung, other.block_reason, other.block_details)
    )


def journeys_on(on_path: Sequence[Tunnel]) -> list[Tunnel]:
    """The journeys whose files are in a staged folder, among those that name it.

    Args:
        on_path: Every tunnel that names the folder, newest first.

    Returns:
        Those on their way with it and those a person left on it, then those stopped before their filing: not one
        older than a journey that filed the folder, which took their files along.
    """
    found = [one for one in on_path if on_its_folder(one)]
    since = itertools.takewhile(lambda one: not one.filed, on_path)
    return [*found, *(one for one in since if left_superseded(one))]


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


def episodes_covered(tunnel: Tunnel) -> frozenset[tuple[int, int]]:
    """The episodes a journey's release covers, as the filing reads them (``EngineKernels._owners_in_folder``).

    Args:
        tunnel: The journey.

    Returns:
        The ``(season, episode)`` pairs; none when neither its name nor its sort says them.
    """
    from personalscraper.dispatch import covered_episodes  # noqa: PLC0415 — idem

    return frozenset(covered_episodes(tunnel.release_name or "") or tunnel.carried)


def unclaimed(on_folder: Sequence[Tunnel], names: Sequence[str]) -> bool:
    """Say whether a folder may hold a video that none of its journeys brought: nobody can tell its other copies.

    Args:
        on_folder: Every journey of the folder.
        names: The folder's videos.

    Returns:
        Whether it may; never for a lone video, nor for a film's, whose files mark no episode.
    """
    if len(names) < 2:
        return False
    claimed = frozenset[tuple[int, int]]().union(*(episodes_covered(one) for one in on_folder))
    return any(not episodes <= claimed or bool(claimed and not episodes) for episodes in map(_episodes, names))


def _own_releases(tunnel: Tunnel, staged: Mapping[str, Episodes], on_folder: Sequence[Tunnel]) -> frozenset[str]:
    """The releases still unplaced in a staged show that are a journey's own.

    Args:
        tunnel: The journey.
        staged: What the show holds unplaced (:func:`~personalscraper.verify.unplaced.staged_releases`).
        on_folder: Every journey that names the folder.

    Returns:
        Their keys: the one that bears its release's name; without one, among those that bear no other journey's name,
        those that cover an episode of its own, or, when nothing says its episodes, an episode no other journey's.
    """
    own = release_key(tunnel.release_name or "")
    if own in staged:
        return frozenset({own})
    others = [one for one in on_folder if one.id != tunnel.id]
    named = {release_key(one.release_name or "") for one in others}
    unnamed = {key: there for key, there in staged.items() if key not in named}
    if episodes := episodes_covered(tunnel):
        return frozenset(key for key, there in unnamed.items() if episodes & there)
    covered = frozenset[tuple[int, int]]().union(*map(episodes_covered, others))
    return frozenset(key for key, there in unnamed.items() if not there or not there <= covered)


def brought_to(folder: Path, on_folder: Sequence[Tunnel]) -> dict[str, Episodes]:
    """What the unplaced releases of a staged show brought, as their journeys know it.

    Args:
        folder: The show's staged folder.
        on_folder: Every journey that names it, newest first.

    Returns:
        By release key, the episodes its files covered when it was sorted, else those its name covers.

    Raises:
        OSError: The folder cannot be listed whole.
    """
    from personalscraper.verify.unplaced import staged_releases  # noqa: PLC0415 — idem

    staged = staged_releases(folder)
    return {
        key: frozenset(one.carried) or episodes_covered(one)
        for one in reversed(on_folder)
        # Its own name too: its files may lie under it, deeper than the show's entries.
        for key in _own_releases(one, staged, on_folder) | {release_key(one.release_name or "")}
        if staged
    }


def _placed_of_its_own(tunnel: Tunnel, folder: Path, on_folder: Sequence[Tunnel]) -> bool:
    """Whether the scrape placed an episode only this journey can have brought, when nothing says which it brought.

    A folder dropped whole in the show's place names no episode: what nobody else can have brought there is its own.
    In doubt it is not: a journey taken as filed ends, and its torrent's records would name the library's folder.

    Args:
        tunnel: The journey.
        folder: The show's staged folder.
        on_folder: Every journey that names the folder, newest first.

    Returns:
        Whether it did; never for a torrent's journey, for one whose episodes are known, nor beside another whose
        episodes are not.

    Raises:
        OSError: The folder cannot be listed whole.
    """
    from personalscraper.verify.unplaced import episodes_at, placed_videos  # noqa: PLC0415 — idem

    if tunnel.info_hash is not None or episodes_covered(tunnel):
        return False
    # A journey that filed the folder before took its files along: one of the same number there now is not its own.
    others = [episodes_covered(one) for one in journeys_on(on_folder) if one.id != tunnel.id]
    if not all(others):
        return False
    claimed = frozenset[tuple[int, int]]().union(*others)
    return any(not episodes_at(video) <= claimed for video in placed_videos(folder))


def left_by_filing(tunnel: Tunnel, folder: Path, on_folder: Sequence[Tunnel]) -> bool:
    """Whether a filing of a staged show would leave this journey's own files in the staging.

    The show's checks pass with any episode the scrape placed, whoever brought it: the journey of an episode that
    stayed unnamed beside it has not passed its own, and must neither file the others nor end with them. One that
    brought a placed episode too files it as a pack partly placed does: what stays is a staged folder of its own.

    Args:
        tunnel: The journey.
        folder: The show's staged folder.
        on_folder: Every journey that names the folder.

    Returns:
        Whether it would (:func:`~personalscraper.verify.unplaced.releases_left`, the answer the provenance and the
        seeding obligation read too).

    Raises:
        OSError: The folder cannot be listed whole.
    """
    from personalscraper.verify.unplaced import releases_left, staged_releases  # noqa: PLC0415 — idem

    journeys = [tunnel, *(one for one in on_folder if one.id != tunnel.id)]
    own = _own_releases(tunnel, staged_releases(folder), journeys)
    # Several journeys may share an entry that bears none of their names: each is answered by its own episodes.
    brought = {
        **brought_to(folder, journeys),
        **dict.fromkeys(own, frozenset(tunnel.carried) or episodes_covered(tunnel)),
    }
    if not own & releases_left(folder, brought):
        return False
    return not _placed_of_its_own(tunnel, folder, on_folder)


def surely_filed(tunnel: Tunnel, folder: Path, on_folder: Sequence[Tunnel]) -> bool:
    """Whether a filing of a staged show is known to take files of this journey, whatever its folders are named.

    An unplaced video under no journey's release name may be anyone's: a folder the sort named by its title and that
    joined the show, a file renamed. The journey's episodes tell then, and in doubt nothing is said filed.

    Args:
        tunnel: The journey.
        folder: The show's staged folder.
        on_folder: Every journey that names the folder.

    Returns:
        Whether it is.

    Raises:
        OSError: The folder cannot be listed whole.
    """
    from personalscraper.verify.unplaced import episodes_at, placed_videos, unplaced_videos  # noqa: PLC0415 — idem

    if left_by_filing(tunnel, folder, on_folder):
        return False
    others = [one for one in on_folder if one.id != tunnel.id]
    named = {release_key(one.release_name) for one in others if one.release_name}
    own = release_key(tunnel.release_name or "")
    strays = [
        video
        for video in unplaced_videos(folder)
        if release_key(video.parts[0]) != own and not named & {release_key(part) for part in video.parts}
    ]
    if not strays:
        return True
    there = [episodes_at(video) for video in strays]
    placed = frozenset[tuple[int, int]]().union(*map(episodes_at, placed_videos(folder)))
    taken = ((episodes_covered(tunnel) | frozenset(tunnel.carried)) & placed).difference(*there)
    if all(there):
        return bool(taken)
    # A video whose episode nothing says may be this journey's copy of one that another journey brought too.
    return bool(taken.difference(*map(episodes_covered, others)))


def still_holds(tunnel: Tunnel, folder: Path, on_folder: Sequence[Tunnel]) -> bool:
    """Whether a staged folder still holds a video of a journey's own release, once another journey filed the show.

    Args:
        tunnel: The journey.
        folder: The folder; one that is gone holds none.
        on_folder: Every journey that names the folder.

    Returns:
        Whether it does; ``True`` too when it is there and cannot be read.
    """
    from personalscraper.verify.unplaced import episodes_at, placed_videos, staged_releases  # noqa: PLC0415 — idem

    if not folder.exists():
        return False
    own = episodes_covered(tunnel)
    try:
        return bool(_own_releases(tunnel, staged_releases(folder), on_folder)) or any(
            own & episodes_at(video) for video in placed_videos(folder)
        )
    except OSError:
        return True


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
