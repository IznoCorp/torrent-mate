"""The staged medium a decision names: the ``mediaId`` its folder's card serves (row 126).

The contract's ``PendingDecision.mediaId`` and ``SettledDecision.mediaId`` are « the same id its
folder's card serves in ``QueueCard.mediaId``, derived the same way »: « Ce n'est pas un média » and
« Corriger » opened from a decision address that id, never the folder's name, which names nothing
the server knows. So the id is read here from the very rule the staging read cards by
(:func:`~personalscraper.app.tunnels.read_model.staged_card_journeys`), over the same tunnels and the
same staging listing — a decision and its card cannot disagree — and is ``None`` where no card names
the decision's folder: it left the staging, was filed, or was moved aside as no medium.

A decision also names its JOURNEY (row 141): while the staging lists its folder, the journey its
folder's card serves (``None`` for a card no tunnel carries, and where no card names the folder);
once the folder left, the latest tunnel opened on its path — the one that filed the medium — and
``None`` where no tunnel was ever opened there. The journey sheet opened from a
decision, or from a medium no card serves, reads its ladder by it.

The v1 route serving decisions (K4b P19, row 97) reads both through :meth:`DecisionMedia.places`, one
call for the whole list, so the tunnels and the staging are read once per answer.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field, replace
from os import PathLike
from pathlib import Path, PurePosixPath

from personalscraper.app.acquisition.model import AcquisitionKey
from personalscraper.app.errors import AppBadRequest
from personalscraper.app.library.identity import Provider
from personalscraper.app.tunnels.model import BlockReason, Resumes, Rung, RungState, Tunnel, TunnelState
from personalscraper.app.tunnels.read_model import StagedFolderFacts, staged_card_journeys, staging_media_id
from personalscraper.app.tunnels.repository import TunnelRepository
from personalscraper.core.decision_port import ReleasedFolder

__all__ = ["DecisionMedia", "DecisionPlaces", "HeldIdentity"]


@dataclass(frozen=True, slots=True)
class HeldIdentity:
    """A medium by its provider's number.

    Attributes:
        provider: ``tmdb`` or ``tvdb``.
        id: The number there.
        keys: Every key the folder's own sheet names it by, ``"<provider>:<id>"``; empty where none was read.
    """

    provider: str
    id: int
    keys: frozenset[str] = frozenset()

    def is_the(self, provider: str, provider_id: int) -> bool:
        """Say whether the folder's sheet names a medium: the one chosen, though its scrape did not finish.

        Args:
            provider: ``tmdb`` or ``tvdb``.
            provider_id: The number there.

        Returns:
            Whether it does.
        """
        return f"{provider}:{provider_id}" in self.keys


@dataclass(frozen=True, slots=True)
class DecisionPlaces:
    """What each decision's folder is, by folder as given.

    Attributes:
        media_ids: The ``mediaId`` the folder's staging card names, or ``None`` where no card does.
        journey_ids: The latest tunnel opened on the folder's path, or ``None`` where none was.
        held_as: For a library folder whose correction its scrape has not applied, the medium it is still held as
            (``None`` where nothing says which); a folder absent from it is what its decision says.
        applying: Among them, the folders whose correction is still on its way: it waits its turn, runs, or resumes
            by itself. The others were refused or given up.
    """

    media_ids: dict[str, str | None]
    journey_ids: dict[str, str | None]
    held_as: dict[str, HeldIdentity | None] = field(default_factory=dict)
    applying: frozenset[str] = frozenset()


class DecisionMedia:
    """Reads the staged medium each decision's folder is, as the staging read's cards name it."""

    def __init__(
        self,
        tunnels: TunnelRepository,
        folders: StagedFolderFacts,
        *,
        staging_root: str | PathLike[str],
        held_key: Callable[[Path, str | None], str | None] | None = None,
        held_keys: Callable[[Path], frozenset[str]] | None = None,
    ) -> None:
        """Bind the read to the store and the staging the cards are read from.

        Args:
            tunnels: The tunnel rows, and the standing reclassifications.
            folders: The staging's folders.
            staging_root: The staging root a ``mediaId`` is relative to.
            held_key: Reads the key of the medium a library folder's own sheet names now, given the one its
                correction carries; ``None`` when none is wired, and the correction's own is read.
            held_keys: Reads every key that sheet names it by; ``None`` when none is wired.
        """
        self._held_key = held_key
        self._held_keys = held_keys
        self._tunnels = tunnels
        self._folders = folders
        self._staging_root = PurePosixPath(staging_root)

    def media_ids(self, staging_paths: Iterable[str]) -> dict[str, str | None]:
        """Read the staged medium of each decision's folder.

        Args:
            staging_paths: The decisions' folders (``scrape_decision.staging_path``), absolute under
                the staging root or relative to it, NFC or NFD.

        Returns:
            By folder as given, the ``mediaId`` its card names, or ``None`` where no staging card
            names that folder.
        """
        return self.places(staging_paths).media_ids

    def places(self, staging_paths: Iterable[str]) -> DecisionPlaces:
        """Read the staged medium and the journey of each decision's folder, the tunnels read once.

        Args:
            staging_paths: The decisions' folders (``scrape_decision.staging_path``), absolute under
                the staging root or relative to it, NFC or NFD.

        Returns:
            By folder as given, the ``mediaId`` its card names and its journey: the card's while
            the staging lists the folder, else the latest tunnel opened on its path.
        """
        tunnels = self._tunnels.listed()
        staged = {staging_media_id(folder.path, self._staging_root) for folder in self._folders.staged_folders()}
        named = staged_card_journeys(tunnels, staged, self._tunnels.reclassifications(), self._staging_root)
        latest = self._latest_on_path(tunnels)
        held_as: dict[str, HeldIdentity | None] = {}
        applying: set[str] = set()
        media_ids: dict[str, str | None] = {}
        journey_ids: dict[str, str | None] = {}
        for path in staging_paths:
            released = ReleasedFolder.read(path)
            if released is not None:
                # ITS MEDIUM WAS DELETED: another may be in that folder now, whose journey is not this decision's.
                past = self._latest_on_path([one for one in tunnels if one.created_at <= released.at])
                was = past.get(staging_media_id(released.folder, self._staging_root))
                media_ids[path], journey_ids[path] = None, None if was is None else was.id
                if was is not None and _unapplied(was):
                    held_as[path] = _held_identity(was)
                continue
            media_id = staging_media_id(path, self._staging_root)
            media_ids[path] = media_id if media_id in named else None
            # A STAGED FOLDER'S JOURNEY IS ITS CARD'S (review of torrent-mate#997, finding 1): a folder
            # staged again at a filed medium's old name is another medium, and names no filed tunnel.
            if media_id in staged:
                journey_ids[path] = named.get(media_id)
            else:
                last = latest.get(media_id)
                journey_ids[path] = None if last is None else last.id
                if last is not None and _unapplied(last):
                    held_as[path] = self._held_now(last)
                    if _on_its_way(last):
                        applying.add(path)
        return DecisionPlaces(
            media_ids=media_ids, journey_ids=journey_ids, held_as=held_as, applying=frozenset(applying)
        )

    def _latest_on_path(self, tunnels: Sequence[Tunnel]) -> dict[str, Tunnel]:
        """The latest tunnel opened on each path, filed or not: the journey of a decision whose folder left.

        The path is keyed as a ``mediaId`` is, so an absolute or relative, NFC or NFD path names one
        folder. A path a later tunnel was opened on is that tunnel's: an older one's journey is
        another release's.

        Args:
            tunnels: Every tunnel, the oldest opened first.

        Returns:
            By the path's ``mediaId``, the latest tunnel opened on it.
        """
        return {
            staging_media_id(tunnel.staging_path, self._staging_root): tunnel
            for tunnel in tunnels
            if tunnel.staging_path is not None
        }

    def _held_now(self, tunnel: Tunnel) -> HeldIdentity | None:
        """The medium a correction's folder is held as now, by the folder's own sheet where it is read.

        Args:
            tunnel: The correction, its folder still in the library.

        Returns:
            The medium; ``None`` where nothing says which.
        """
        if self._held_key is None or self._held_keys is None or tunnel.filed_path is None:
            return _held_identity(tunnel)
        folder = Path(tunnel.filed_path)
        held = _held_identity(tunnel, self._held_key(folder, tunnel.media_key))
        return None if held is None else replace(held, keys=self._held_keys(folder))


def _unapplied(tunnel: Tunnel) -> bool:
    """Say whether a tunnel corrects a filed medium in place and its scrape never gave the folder the choice.

    Args:
        tunnel: The latest tunnel on the folder.

    Returns:
        Whether it does: refused, given up, or not run yet.
    """
    if not tunnel.corrected_in_place:
        return False
    scrapes = [stay for stay in tunnel.rungs if stay.rung is Rung.SCRAPE]
    return bool(scrapes) and scrapes[-1].state is not RungState.DONE


def _on_its_way(tunnel: Tunnel) -> bool:
    """Say whether a correction not applied yet will go on without a person's hand.

    WAITING FOR AN IDENTITY IS ONE OF THEM: its decision is settled an instant before its journey is sent on.

    Args:
        tunnel: The correction (:func:`_unapplied`).

    Returns:
        Whether it will; ``False`` for one refused, given up or ended.
    """
    if tunnel.state in (TunnelState.QUEUED, TunnelState.RUNNING):
        return True
    reason = tunnel.block_reason if tunnel.state is TunnelState.BLOCKED else None
    return reason is not None and (reason is BlockReason.IDENTITY_PENDING or reason.resumes is Resumes.AUTO)


def _held_identity(tunnel: Tunnel, media_key: str | None = None) -> HeldIdentity | None:
    """The medium a correction's folder is held as: the key of the journey that filed it, which it carries.

    Args:
        tunnel: The correction.
        media_key: What the folder's own sheet names, where it was read.

    Returns:
        The medium; ``None`` where it carries no key, or one that is no TMDB nor TVDB number.
    """
    wire = media_key or tunnel.media_key
    if wire is None:
        return None
    try:
        key = AcquisitionKey.parse(wire)
    except AppBadRequest:
        return None
    return HeldIdentity(key.provider.value, int(key.provider_id)) if key.provider is not Provider.IMDB else None
