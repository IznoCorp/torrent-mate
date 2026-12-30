"""AcquireContext — frozen injection handle for the acquisition lobe (RP5c).

Mirrors the ``AppContext`` pattern: a frozen dataclass constructed once at
the composition root and carrying the owned/borrowed service handles needed
by the acquisition lobe.

Import direction: this module imports only from ``personalscraper.api`` and
``personalscraper.acquire`` — never from triage packages.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

from personalscraper.core.ownership import NullOwnershipChecker

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.arriving import ReadsArriving
    from personalscraper.acquire.cross_seed import CrossSeedService
    from personalscraper.acquire.delete_authority import DeleteAuthority
    from personalscraper.acquire.service import GrabCore
    from personalscraper.acquire.show_length import SeasonLength
    from personalscraper.api.torrent.qbittorrent import QBitClient
    from personalscraper.api.torrent.transmission import TransmissionClient
    from personalscraper.api.tracker._registry import TrackerRegistry
    from personalscraper.core.identity import MediaRef
    from personalscraper.core.ownership import OwnershipChecker


@dataclass(frozen=True)
class AcquireContext:
    """Frozen injection handle for the acquisition lobe.

    Constructed once per process at the composition root (inside
    ``build_app_context``) and stored as ``AppContext.acquire``.

    Ownership semantics:
    - ``tracker_registry``: OWNED — RP5a port, migrated from ``AppContext``.
      ``close()`` will call ``tracker_registry.close()``.
    - ``store``: OWNED (when present) — filled by RP3; ``close()`` propagates.
    - ``delete_authority``: BORROWED (stateless) — built at the same boundary
      as ``store``; borrows the store handle (no lifecycle of its own).
      ``close()`` does NOT touch ``delete_authority`` — it has no ``close()``
      method and owns no resources.
    - ``torrent_client``: BORROWED — shared with ``ingest``; its lifecycle is
      managed by the ``ingest`` boundary, NOT here. ``close()`` must NOT call
      ``torrent_client.close()``.
    - ``cross_seed``: BORROWED — the :class:`CrossSeedService` holds no
      closeable resources of its own (its torrent client, store, and registry
      are all borrowed from this context and closed above). ``close()`` does
      NOT touch ``cross_seed``.

    Attributes:
        tracker_registry: Configured ``TrackerRegistry`` (always present at
            boot; may be empty when all trackers are disabled).
        store: ``AcquireStore`` implementation or ``None``.  Slot filled by
            RP3 when the acquisition DB is wired.
        delete_authority: ``DeleteAuthority`` or ``None``.  Stateless resolver
            that borrows the store — fail-open when store is ``None``.
        torrent_client: Active torrent client or ``None``.  Borrowed from
            the shared port — ``close()`` does not own its lifecycle.
        grab: ``GrabCore`` sub-handle (orchestrator + acquisition service) or
            ``None``.  Built by ``_factory.build_acquire_context`` only when a
            ``torrent_client`` is present (``None`` for read-only / dry-run
            commands).  Owns no closeable resource of its own — the bus is
            borrowed and the store / registry lifecycles are owned here —
            so ``close()`` does NOT touch it.
        cross_seed: ``CrossSeedService`` or ``None``.  Built by
            ``_factory.build_acquire_context`` only when the ``torrent_client``
            satisfies all four required capabilities (:class:`TorrentLister`,
            :class:`TorrentInjector`, :class:`TorrentController`,
            :class:`TorrentTagger`).  Transmission clients lack
            ``TorrentInjector`` and leave this ``None``.  Holds no closeable
            resources of its own — ``close()`` does NOT touch it.
        ownership: ``OwnershipChecker`` port implementation (RP6). Typed on the
            CORE port (``core.ownership.OwnershipChecker``), never the indexer
            impl — ``acquire/`` stays free of any ``indexer/`` import. Defaults
            to ``NullOwnershipChecker`` (always ``False``); the composition root
            injects an ``IndexerOwnershipChecker`` when ``library.db`` is
            configured and present. The injected impl holds a **lazy, read-only,
            lock-free** connection (opened on first ``owns()``), so the single
            handle takes no lifetime lock at the composition root. OWNED:
            ``close()`` closes it when it exposes a ``close()`` method (the
            indexer impl does; ``NullOwnershipChecker`` does not).
        film_year: Reads a followed film's year from the metadata provider
            (:func:`~personalscraper.acquire.film_year.tmdb_film_year`), or
            ``None``. BORROWED: it reads through the process's provider
            registry, which this context does not close. The search pass's
            resolvers take it from here, the grab's took it at build (row 851).
        other_series: Tells whether a release's title is another series' own than a
            followed show's (:class:`~personalscraper.acquire.other_series.ProviderOtherSeries`),
            or ``None``. BORROWED like ``film_year``, and handed on the same way (row 798).
        other_film: Tells whether another film bears a followed film's title
            (:class:`~personalscraper.acquire.other_film.ProviderOtherFilm`), or ``None``.
            BORROWED like ``film_year``, and handed on the same way.
        other_film_named: Tells whether a release's title is another film's own than a followed film's
            (:meth:`~personalscraper.acquire.other_film.ProviderOtherFilm.names_another`), or ``None``.
            BORROWED like ``film_year``, and handed on the same way.
        known_titles: Reads the other titles a provider knows a followed medium by
            (:class:`~personalscraper.acquire.known_titles.ProviderKnownTitles`), or ``None``.
            BORROWED like ``film_year``, and handed on the same way.
        namesake_shows: Names the other shows of a followed show's title that hold a season
            (:meth:`~personalscraper.acquire.other_series.ProviderOtherSeries.namesakes`), or ``None``.
            BORROWED like ``film_year``, and handed on the same way.
        film_length: Reads a followed film's minutes (:class:`~personalscraper.acquire.film_length.ProviderFilmLength`),
            or ``None``. BORROWED like ``film_year``, and handed on the same way.
        show_length: Reads how long the episodes of a followed show's season last
            (:class:`~personalscraper.acquire.show_length.ProviderShowLength`), or ``None``. BORROWED like
            ``film_year``, and handed on the same way.
        on_its_way: Reads what comes to the library already, a torrent added by hand included
            (``app/tunnels/on_its_way.py``), for the detection, the search and the grab; ``None`` where no journey
            is known.
    """

    tracker_registry: TrackerRegistry
    store: AcquireStore | None = None
    delete_authority: DeleteAuthority | None = None
    torrent_client: QBitClient | TransmissionClient | None = None
    grab: GrabCore | None = None
    cross_seed: CrossSeedService | None = None
    ownership: OwnershipChecker = field(default_factory=NullOwnershipChecker)
    film_year: Callable[[MediaRef], int | None] | None = None
    other_series: Callable[[MediaRef, str], bool | None] | None = None
    other_film: Callable[[MediaRef, Sequence[str | None], int | None], bool | None] | None = None
    other_film_named: Callable[[MediaRef, str], bool | None] | None = None
    known_titles: Callable[[MediaRef, Literal["movie", "show"], str], tuple[str, ...]] | None = None
    film_length: Callable[[MediaRef], int | None] | None = None
    show_length: Callable[[MediaRef, int], SeasonLength | None] | None = None
    namesake_shows: Callable[[MediaRef, Sequence[str | None], int], tuple[int | None, ...] | None] | None = None
    on_its_way: ReadsArriving | None = None

    def close(self) -> None:
        """Close OWNED resources: tracker_registry, store, and ownership.

        Does NOT close ``torrent_client`` — that handle is shared with the
        ``ingest`` boundary which owns its lifecycle.
        Does NOT close ``delete_authority`` — it is stateless, borrows the
        store handle, and has no ``close()`` method.
        Does NOT close ``grab`` — the ``GrabCore`` holds no closeable resource
        (its bus is borrowed; its store / registry are closed above).
        Does NOT close ``cross_seed`` — the ``CrossSeedService`` holds no
        closeable resources of its own (its torrent client is borrowed, its
        store / registry are owned by this context and closed above).
        Closes ``ownership`` ONLY when it exposes a ``close()`` method: the
        injected ``IndexerOwnershipChecker`` owns a lazy read connection it must
        release (idempotent, fail-soft); ``NullOwnershipChecker`` has no
        ``close()`` and is left untouched.

        Raises:
            Exception: If ``store.close()`` raises (after RP3 wires it).
            ``close()`` does not suppress exceptions itself — fail-safety is
            delegated to the resources.  ``TrackerRegistry.close()`` is
            independently fail-soft, the RP3 store ``close()`` and the RP6
            ``IndexerOwnershipChecker.close()`` both honour the same fail-soft
            contract, so neither propagates.
        """
        self.tracker_registry.close()
        if self.store is not None:
            self.store.close()
        ownership_close = getattr(self.ownership, "close", None)
        if callable(ownership_close):
            ownership_close()


__all__ = ["AcquireContext"]
