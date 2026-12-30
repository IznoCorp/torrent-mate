"""Dispatch event catalog.

Hosts :class:`FilingProgressed`, emitted while an item is being filed, and
:class:`ItemDispatched`, emitted by
:mod:`personalscraper.dispatch._movie` and
:mod:`personalscraper.dispatch._tv` after every successful real transfer
(``moved`` / ``merged`` / ``replaced``). Dry-run dispatches never emit —
the action enum has no ``"skipped"`` value precisely because the event
catalog only records completed real transfers (DESIGN §Event catalog
Notes).

The module is eagerly imported by :mod:`personalscraper.events` so
``Event.__init_subclass__`` registers ``ItemDispatched`` before any
consumer reads it.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from personalscraper.core.event_bus import Event
from personalscraper.core.identity import MediaRef


@dataclass(frozen=True, kw_only=True)
class ItemDispatched(Event):
    """Emitted by the dispatcher after a successful move / merge / replace.

    Attributes:
        item: Source folder basename (e.g. ``"Inception (2010)"``).
        target_disk: Storage disk root for the destination (the disk's
            mount point, NOT the per-category sub-folder).
        category_id: Config category id (``"movies"``, ``"tv_shows"``, …).
        action: ``"moved"`` (new placement), ``"merged"`` (TV merge into
            existing folder), or ``"replaced"`` (movie overwrite of an
            existing folder).
        target_path: The exact destination FOLDER of the transfer (e.g.
            ``/Volumes/Disk2/medias/films/Inception (2010)``), as opposed to
            ``target_disk`` which is only the mount point. Additive with a
            ``None`` default (D1): every existing emitter and consumer keeps
            working, and the dispatcher fills it. A consumer that needs to act
            on the media itself — the Plex refresh trigger, which must scan ONE
            folder rather than a whole section — cannot reconstruct this path
            from disk + category + item name without re-deriving the naming
            rules, so the event carries what the dispatcher already knows.
        media_ref: Provider ids of the dispatched medium, read from its NFO
            (``<title>.nfo`` for a movie, ``tvshow.nfo`` for a show), or ``None``
            when the item has no usable NFO. Additive with a ``None`` default:
            existing emitters and subscribers are unaffected. Lets the library
            services and live updates name WHICH medium a dispatch touched
            without re-reading the folder.
        adds_media: Whether the filing put in the library media it did not hold: a medium
            ``moved`` new, or a show ``merged`` with at least one episode its folder did not
            hold; ``False`` for a film ``replaced`` in place and for a merge that only re-filed
            episodes already there. Additive with a ``True`` default; the dispatcher computes
            it before the transfer. The push relay announces an arrival on it alone (row 820).
        episodes: The episodes the filing put in the library, each ``(season, episode)``, in order: those the folder
            did not hold, never one filed again. Empty for a film, and when the folders could not be read. Read by
            the dispatcher before the transfer, so a notice names what this filing brought and guesses nothing.
    """

    item: str
    target_disk: Path
    category_id: str
    action: Literal["moved", "merged", "replaced"]
    target_path: Path | None = None
    media_ref: MediaRef | None = None
    adds_media: bool = True
    episodes: tuple[tuple[int, int], ...] = ()


@dataclass(frozen=True, kw_only=True)
class FilingProgressed(Event):
    """Emitted while an item is being filed: its destination known, its copy moving, stalled or over.

    Bounded: at most one every ten seconds for a copy that only moves on, plus one per change of state
    (:mod:`personalscraper.dispatch.filing_progress`). Emitted once the report it speaks of is kept, and
    only by a dispatch someone reports (a tunnel's, a pipeline run's).

    Attributes:
        item: Source folder basename.
        disk: The destination disk's id.
        state: ``waiting``, ``resuming``, ``copying``, ``stalled`` or ``finishing``.
        bytes_done: The bytes copied; ``None`` when the copy cannot say it.
        bytes_total: The bytes to copy.
    """

    item: str
    disk: str
    state: str
    bytes_done: int | None = None
    bytes_total: int | None = None


__all__ = ["FilingProgressed", "ItemDispatched"]
