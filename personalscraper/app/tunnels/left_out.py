"""What becomes of the episodes a filing left out of the library, a later choice holding their place (DESIGN § 2.8).

One a torrent still seeds may go with the staged folder: the client keeps its files. Any other may be the only copy
there is, a file dropped by hand first of all: it stays in the staging, in a folder of its own that a journey closed
``superseded`` holds and whose card says so. No later sort files into that folder, and no arrival opens it again.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Protocol, runtime_checkable

from personalscraper.app.tunnels.events import TunnelClosed, identity_of
from personalscraper.app.tunnels.folder_parts import Copies
from personalscraper.app.tunnels.model import ClosureReason, EpisodeOwner, Tunnel, TunnelId, TunnelState
from personalscraper.core.event_bus import EventBus
from personalscraper.logger import get_logger
from personalscraper.nfo_utils import parse_title_year

__all__ = ["FolderTunnels", "LeftOut"]

log = get_logger("app.tunnels.left_out")

#: The states a sibling is closed from here: one running is its own worker's to save.
_AT_REST: Final = frozenset({TunnelState.QUEUED, TunnelState.BLOCKED})


@runtime_checkable
class FolderTunnels(Protocol):
    """Where the tunnels that share a staged folder are read and saved (``TunnelRepository``)."""

    def on_staging_path(self, staging_path: str) -> list[Tunnel]:
        """Read every tunnel opened on a staged folder.

        Args:
            staging_path: The folder.

        Returns:
            The tunnels, newest first.
        """
        ...

    def get(self, tunnel_id: TunnelId) -> Tunnel | None:
        """Read a tunnel.

        Args:
            tunnel_id: Its id.

        Returns:
            It, or ``None``.
        """
        ...

    def save(self, tunnel: Tunnel) -> None:
        """Save a tunnel.

        Args:
            tunnel: It.
        """
        ...


@dataclass(frozen=True)
class LeftOut:
    """The episodes one filing leaves out: which must stay, and under whose name.

    Attributes:
        filing: The tunnel that files the folder.
        tunnels: The store.
        copies: Whether the staging holds the only copy of a tunnel's files.
        event_bus: Where a closure is announced.
        claims: Per episode, every tunnel of the folder whose release covers it.
        unnamed: The tunnels that cover none, any of which may have brought any episode.
    """

    filing: Tunnel
    tunnels: FolderTunnels
    copies: Callable[[Tunnel], Copies]
    event_bus: EventBus
    claims: Mapping[tuple[int, int], Sequence[Tunnel]]
    unnamed: Sequence[Tunnel]

    def keep(
        self,
        show: Path,
        left: Mapping[tuple[int, int], tuple[EpisodeOwner, str]],
        filed: Mapping[tuple[int, int], EpisodeOwner],
    ) -> dict[tuple[int, int], Path]:
        """Say where each episode that may be the only copy stays, its journey closed on that folder first.

        Recorded before the files move: a folder no journey held would be opened as a new drop, dated now, and
        would file over the later choice.

        Args:
            show: The staged show's folder, filed.
            left: The episodes left out, each with the owner it was judged with and the release in place.
            filed: The episodes filed, each with its owner.

        Returns:
            By episode, its folder; an episode absent from it is kept by a torrent.
        """
        kept: dict[TunnelId, list[tuple[int, int]]] = {}
        for key in sorted(left):
            # An episode no release covers and no silent tunnel may have brought: the filing one answers for it.
            brought = (*self.claims.get(key, ()), *self.unnamed) or (self.filing,)
            if any(self.copies(one) is not Copies.KEEPS_FILES for one in brought):
                kept.setdefault(left[key][0].tunnel.id, []).append(key)
        places: dict[tuple[int, int], Path] = {}
        for tunnel_id, keys in kept.items():
            owner, winner = left[keys[0]]
            folder = _own_folder(show, keys)
            holder = self._holder(owner, filed, folder, keys)
            if holder.state is not TunnelState.CLOSED:
                holder.close(ClosureReason.SUPERSEDED, winner, int(time.time()))
            holder.staging_path = str(folder)
            self.tunnels.save(holder)
            self.event_bus.emit(TunnelClosed(**identity_of(holder), reason=ClosureReason.SUPERSEDED))
            log.info("tunnel.left_out_kept", tunnel_id=holder.id, owner_id=tunnel_id, folder=str(folder), episodes=keys)
            places.update(dict.fromkeys(keys, folder))
        return places

    def _holder(
        self,
        owner: EpisodeOwner,
        filed: Mapping[tuple[int, int], EpisodeOwner],
        folder: Path,
        keys: Sequence[tuple[int, int]],
    ) -> Tunnel:
        """The journey that holds the kept files: the one that brought them, when nothing else of it was filed.

        The filing tunnel, one part of whose release was filed, and one running now end on their own: a journey is
        opened for what was left.

        Args:
            owner: Whose the files are.
            filed: The episodes filed, each with its owner.
            folder: Where the files stay.
            keys: Their episodes.

        Returns:
            The journey, not saved.
        """
        now = int(time.time())
        own = self.tunnels.get(owner.tunnel.id)
        if own is not None and own.id not in {self.filing.id, *(one.tunnel.id for one in filed.values())}:
            if own.holds_set_aside:
                own.take_up(now)
            if own.state in _AT_REST or own.closure_reason is ClosureReason.SUPERSEDED:
                return own
        return Tunnel(
            id=TunnelId(uuid.uuid4().hex),
            created_at=now,
            updated_at=now,
            media_key=self.filing.media_key,
            kind=self.filing.kind,
            release_name=parse_title_year(folder.name)[0],
            chosen_at=owner.chosen_at,
            carried=tuple(keys),
        )


def _own_folder(show: Path, keys: Sequence[tuple[int, int]]) -> Path:
    """A free folder beside the show's for some of its episodes.

    Args:
        show: The staged show's folder, ``Title (Year)``.
        keys: The episodes.

    Returns:
        ``Title - S01E01 (Year)``, ``Title - S01E01 +2 (Year)`` for three of them; numbered when taken.
    """
    title, year = parse_title_year(show.name)
    season, episode = keys[0]
    more = f" +{len(keys) - 1}" if len(keys) > 1 else ""
    dated = "" if year is None else f" ({year})"
    named = f"{title} - S{season:02d}E{episode:02d}{more}"
    folder, count = show.with_name(f"{named}{dated}"), 1
    while folder.exists():
        count += 1
        folder = show.with_name(f"{named} - {count}{dated}")
    return folder
