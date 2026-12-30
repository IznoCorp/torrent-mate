"""Post-dispatch reconciliation subscriber (ACQUIRE-02).

The dispatch step used to reconcile wanted rows *inside* ``DeleteAuthority``
(a delete-permit port): it closed grabbed rows, retired followed films and
emitted ``FilmAcquired``. That accreted three sub-stores + the bus behind a
narrow delete-permit contract. This subscriber lifts that concern back to the
composition layer:

- It subscribes to :class:`~personalscraper.indexer.events.LibraryScanCompleted`
  — the dispatch step's ``_enrich_after_dispatch`` runs an ``enrich`` scan right
  after draining the outbox, so by the time the scan completes the just-landed
  media is already in ``library.db`` and ownership is fresh. That makes the
  canonical ownership-based pass
  (:func:`~personalscraper.acquire.reconcile.reconcile_wanted`) the robust
  closure (the old info-hash correlation missed scraped/renamed media whose
  staging size diverged from the torrent).
- For every movie row the pass transitioned to ``done`` whose film no open
  journey carries to its Plex check (the ruling of 2026-09-15: a film's follow
  ends once Plex shows it, :mod:`personalscraper.app.tunnels.film_ending`), it
  retires the follow and emits ``FilmAcquired`` (the D2-A operator-feed toast), the retirement rule
  written once here instead of inline in the delete-permit.

Wired at the dispatch composition roots only (the standalone
``personalscraper dispatch`` command and the full-run ``DispatchStep``), never
universally — a plain ``library-index`` scan must not gain a reconciliation
side effect. ``DeleteAuthority`` keeps only ``may_delete`` /
``obligation_state`` + the seed-obligation recording.

Import direction: composition layer — imports ``acquire/`` (reconcile + events)
and ``indexer/`` (the scan-completed event), never triage internals.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from typing import TYPE_CHECKING

from personalscraper.acquire.events import FilmAcquired
from personalscraper.acquire.reconcile import reconcile_wanted
from personalscraper.core.event_bus import EventBus, SubscriptionToken
from personalscraper.indexer.events import LibraryScanCompleted
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.context import AcquireContext
    from personalscraper.acquire.domain import FollowedSeries
    from personalscraper.core.ownership import OwnershipChecker

log = get_logger("acquire.post_dispatch_reconcile")


class PostDispatchReconcileSubscriber:
    """Reconcile wanted rows + retire acquired films after a post-dispatch scan.

    Subscribes to :class:`LibraryScanCompleted` and, on each scan completion,
    runs :func:`reconcile_wanted` against the (now fresh) library, then retires
    every followed film whose row this pass closed and emits ``FilmAcquired``.

    The whole handler is fail-soft: the event is emitted from the scanner's
    ``finally`` block, so a reconciliation error must never propagate back into
    the scanner. Each film retirement is independently guarded so one bad follow
    never blocks the rest.

    Attributes:
        name: Subscriber identity tag for logging.
    """

    name = "post_dispatch_reconcile"

    def __init__(
        self,
        bus: EventBus,
        store: AcquireStore,
        ownership: OwnershipChecker,
        *,
        on_their_way: Callable[[FollowedSeries], bool] | None = None,
        carried_torrents: Callable[[], frozenset[str]] | None = None,
    ) -> None:
        """Register the scan-completed handler and store the acquire ports.

        Args:
            bus: The :class:`EventBus` to subscribe to (and to emit
                ``FilmAcquired`` on).
            store: The acquire store (single-writer discipline via its
                sub-stores) — the reconciliation writes go here, not to
                ``library.db``.
            ownership: The library ownership port (RP6) used to decide which
                grabbed/pending rows the library now owns.
            on_their_way: Whether an open journey still carries a film: its follow
                then ends with that journey. ``None`` retires every film closed.
            carried_torrents: The torrents the live journeys carry, whose records are never pruned.
                ``None`` for a caller that knows no journey.
        """
        self._carried_torrents = carried_torrents
        self._on_their_way = on_their_way
        self._bus = bus
        self._store = store
        self._ownership = ownership
        self._tokens: list[SubscriptionToken] = [
            bus.subscribe(LibraryScanCompleted, self._on_scan_completed),
        ]

    def close(self) -> None:
        """Unsubscribe the stored token. Idempotent."""
        for token in self._tokens:
            self._bus.unsubscribe(token)
        self._tokens = []

    def _on_scan_completed(self, event: LibraryScanCompleted) -> None:
        """Reconcile wanted rows + retire acquired films (fail-soft).

        Args:
            event: The emitted :class:`LibraryScanCompleted` (its fields are not
                read — the scan is only the trigger; the reconciliation reads the
                fresh library through the ownership port).
        """
        self._sweep(trigger=f"scan:{event.mode}")

    def settle(self) -> bool:
        """Run the reconciliation ONE more time, after all post-dispatch work is done.

        §14.3 — « la fermeture suit la médiathèque, pas une horloge ». The
        ``LibraryScanCompleted`` sweep fires from inside the scan's own ``finally``, so it
        can land while the library is still being rewritten: a dispatch that MERGES a show
        renames every conflicting episode file, and a season-level ownership answer is
        all-or-nothing. On 2026-08-05 that read « not owned » for two American Dad packs
        that had in fact landed, and — the sweep being the only attempt — the queue kept
        saying « récupéré » for eight hours, until the next grab cron.

        This is the deterministic second pass: the caller invokes it once the whole
        post-dispatch maintenance (every scan, every repair) has returned, so the library
        is settled by construction rather than by luck. Idempotent (reconciliation is
        guarded on the current status in SQL) and fail-soft — a settle error never reaches
        the dispatch.

        Returns:
            ``False`` when the wanted rows could not be reconciled, or the library did not answer for some of them.
        """
        return self._sweep(trigger="settle")

    def _sweep(self, *, trigger: str) -> bool:
        """Run one reconciliation pass + film retirement + provenance prune (fail-soft).

        The single body shared by the scan-completed handler and :meth:`settle`, so the
        two entry points can never drift apart in what they reconcile.

        Args:
            trigger: What asked for this sweep, for the log line only.

        Returns:
            ``False`` when the wanted rows could not be reconciled, or the library did not answer for some of them.
        """
        try:
            summary = reconcile_wanted(self._store, self._ownership, client_items=None, event_bus=self._bus)
        except Exception as exc:  # noqa: BLE001 — fail-soft: never disrupt the scanner
            log.warning("acquire.post_dispatch_reconcile.failed", trigger=trigger, error=str(exc))
            return False
        for followed_id in summary.closed_movie_followed_ids:
            self._retire_acquired_film(followed_id)
        # Provenance (advisory / F0): prune ORPHANED in-flight rows whose staging
        # folder vanished (a failed/abandoned item) — FS = truth, the disk is never
        # mutated to match the DB. Dispatched rows are kept (completed journey).
        # Best-effort: a prune error never disrupts the scanner.
        try:
            # Journeys that cannot be read raise here: nothing is pruned on what is not known.
            carried = self._carried_torrents() if self._carried_torrents is not None else frozenset()
            self._store.provenance.prune_stale(os.path.exists, carried=carried)
        except Exception as exc:  # noqa: BLE001 — advisory: prune never disrupts the scan
            log.warning("acquire.post_dispatch_reconcile.provenance_prune_failed", error=str(exc))
        if summary.blind:
            log.warning("acquire.post_dispatch_reconcile.blind", trigger=trigger, reason=summary.blind_reason)
        return not summary.blind

    def _retire_acquired_film(self, followed_id: int) -> None:
        """Retire a followed film whose media just landed and emit ``FilmAcquired``.

        Mirrors the former ``DeleteAuthority._retire_acquired_film``: deactivate
        the follow and emit the operator-visible ``FilmAcquired`` toast. Fail-soft
        — a follow that cannot be read/deactivated is logged and skipped (the
        wanted row is already closed; the next pass finds it done and does not
        re-emit).

        Args:
            followed_id: The ``followed_series`` rowid to retire.
        """
        try:
            follow = self._store.follow.get(followed_id)
            if follow is not None and self._on_their_way is not None and self._on_their_way(follow):
                log.info("acquire.post_dispatch_reconcile.film_awaits_plex", followed_id=followed_id)
                return
            # REMOVED, not paused — see the twin site in acquire/detect.py.
            # This path runs after the dispatch reconcile, i.e. the file is
            # confirmed at its destination.
            self._store.follow.delete(followed_id)
        except Exception as exc:  # noqa: BLE001 — fail-soft: one bad follow never blocks the rest
            log.warning("acquire.post_dispatch_reconcile.film_unfollow_failed", followed_id=followed_id, error=str(exc))
            return
        log.info("acquire.post_dispatch_reconcile.film_unfollowed", followed_id=followed_id)
        if follow is None:
            return
        self._bus.emit(FilmAcquired(media_ref=follow.media_ref, title=follow.shown_title, followed_id=followed_id))


def build_post_dispatch_reconcile_subscriber(
    event_bus: EventBus,
    acquire: AcquireContext | None,
    *,
    on_their_way: Callable[[FollowedSeries], bool] | None = None,
    carried_torrents: Callable[[], frozenset[str]] | None = None,
) -> PostDispatchReconcileSubscriber | None:
    """Build + wire the post-dispatch reconcile subscriber for a dispatch call.

    Takes the two specific services it consumes — the process bus and the
    acquire lobe handle — never the whole ``AppContext`` (boundary rule: the
    composition roots destructure the bundle; internal builders receive narrow
    services). Returns ``None`` when no acquire store/ownership is configured
    (nothing to reconcile) so the dispatch entry points can wire it
    unconditionally and simply skip when absent.

    Args:
        event_bus: The process :class:`EventBus` (subscribe + FilmAcquired emit).
        acquire: The :class:`AcquireContext` carrying ``store`` + ``ownership``,
            or ``None`` when the caller has no acquire lobe.
        on_their_way: Whether an open journey still carries a film
            (:meth:`~personalscraper.app.tunnels.film_ending.FilmJourneys.on_their_way`);
            ``None`` for a caller that knows no journey.
        carried_torrents: The torrents the live journeys carry
            (:meth:`~personalscraper.app.tunnels.film_ending.FilmJourneys.torrents_on_their_way`); ``None``
            likewise.

    Returns:
        A live (already-subscribed) :class:`PostDispatchReconcileSubscriber`, or
        ``None`` when there is no acquire store.
    """
    # Duck-typed reads like ``resolve_dispatch_authority``: a bare fake acquire
    # handle carrying only ``delete_authority`` yields no store and simply gets
    # no subscriber.
    store = getattr(acquire, "store", None)
    ownership = getattr(acquire, "ownership", None)
    if store is None or ownership is None:
        return None
    return PostDispatchReconcileSubscriber(
        event_bus, store, ownership, on_their_way=on_their_way, carried_torrents=carried_torrents
    )


__all__ = ["PostDispatchReconcileSubscriber", "build_post_dispatch_reconcile_subscriber"]
