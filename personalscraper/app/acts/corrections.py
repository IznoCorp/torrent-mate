"""The corrections of filed media on their way, as the acts asked by hand are read: a correction waits as they do.

« Corriger » and « Identifier » are answered at once, and the folder is written in by its journey, which takes its turn
behind a run (DOIT-4). Nothing said so where a person looks for what waits: the medium's page, the library, the system page.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from personalscraper.app.errors import AppUnavailable
from personalscraper.app.library.identity import Provider
from personalscraper.app.library.listing import open_reader
from personalscraper.app.supervisor.model import Lane, RequestState, RunRequest, WaitReason
from personalscraper.app.tunnels.model import Rung, TunnelId
from personalscraper.logger import get_logger
from personalscraper.nfo_utils import parse_title_year

if TYPE_CHECKING:
    from personalscraper.app.store.store import AppStore
    from personalscraper.indexer.library_view import IndexItem, LibraryIndex

log = get_logger("app.acts.corrections")


@dataclass(frozen=True, slots=True)
class CorrectionView:
    """One library folder being given another identity.

    Attributes:
        uid: The request that does it.
        folder: The folder.
        title: The medium the library holds it as, else its name.
        ref: That medium's provider and id; ``None`` for a folder no id names.
        running: Whether it is being written in now.
        asked_at: When it was asked (epoch seconds).
        wait_reason: Why it still waits; ``None`` once started, and until the supervisor said it.
        mine: Whether the reader asked it.
    """

    uid: str
    folder: str
    title: str
    ref: tuple[Provider, str] | None
    running: bool
    asked_at: float
    wait_reason: WaitReason | None
    mine: bool


def _named(index: LibraryIndex, folders: Sequence[str]) -> dict[str, IndexItem]:
    """Name what the library holds each folder as.

    Args:
        index: ``library.db``, read-only.
        folders: The folders.

    Returns:
        The medium of each; a folder the index holds nothing in is absent, and all of them when it cannot be read.
    """
    if not folders:
        return {}
    try:
        with open_reader(index) as reader:
            return reader.items_of_paths(folders)
    except AppUnavailable:
        log.warning("app.acts.corrections_unnamed", folders=len(folders))
        return {}


def _ref_of(item: IndexItem | None) -> tuple[Provider, str] | None:
    """The id a medium's page is opened at.

    Args:
        item: The medium.

    Returns:
        Its provider and id, TVDB first, then TMDB, then IMDb; ``None`` when it has none.
    """
    if item is None:
        return None
    return next(((one, str(item.ids[one.value])) for one in Provider if one.value in item.ids), None)


def corrections_on_their_way(
    store: AppStore, index: LibraryIndex, *, reader: str | None, sees_all: bool, supervised: bool
) -> tuple[CorrectionView, ...]:
    """Read the corrections of library folders that wait for their turn, or are written now.

    Args:
        store: The environment's ``app.db``.
        index: ``library.db``, which names the media.
        reader: The account that reads.
        sees_all: Whether it sees those of the others.
        supervised: Whether a supervisor is there to start them.

    Returns:
        Them, the oldest ask first, one a folder.
    """
    found: dict[str, RunRequest] = {}
    # THE RUNNING ONE FIRST: a second ask that waits behind it is the same folder's.
    for request in (*store.runs.running(Lane.TUNNEL), *store.runs.queued(Lane.TUNNEL)):
        if not sees_all and request.asked_by != reader:
            continue
        tunnel = store.tunnels.get(TunnelId(request.tunnel_job.tunnel_id))
        # IN PLACE: its medium is its filing, and its scrape is not done.
        if tunnel is None or tunnel.filed_path is None or tunnel.staging_path != tunnel.filed_path:
            continue
        if tunnel.rung is Rung.SCRAPE:
            found.setdefault(tunnel.filed_path, request)
    named = _named(index, list(found))
    views = []
    for folder, request in found.items():
        item = named.get(folder)
        waits = request.state is RequestState.QUEUED
        views.append(
            CorrectionView(
                uid=request.uid,
                folder=folder,
                title=parse_title_year(Path(folder).name)[0] if item is None else item.title,
                ref=_ref_of(item),
                running=not waits,
                asked_at=request.asked_at,
                wait_reason=(request.wait_reason if supervised else WaitReason.SUPERVISOR_ABSENT) if waits else None,
                mine=request.asked_by == reader,
            )
        )
    return tuple(sorted(views, key=lambda one: one.asked_at))


__all__ = ["CorrectionView", "corrections_on_their_way"]
