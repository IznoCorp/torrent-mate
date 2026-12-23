"""Auto-reswitch of a dead-stalled grab (reswitch #342).

A grabbed torrent that never progresses — the swarm is unreachable, the payload
broke, or it has been stuck past the deadline — leaves the acquisition card
claiming « en cours » while nothing moves (product-intent §2, a silent lie).
This pass reacts to it:

  * classify every ``grabbed`` row against its live torrent-client state
    (:func:`~personalscraper.acquire._stall.classify_stall`) and against the
    first reading that saw it stalled (``stall_watch``, audit A2): a stalled or
    broken reading with no mark, or with progress gained since the mark, writes a
    fresh mark and switches nothing; a reading not stalled deletes the mark;
  * for each ``STALLED_DEAD`` verdict — atomically remember the dead release AND
    requeue the row (:meth:`requeue_for_reswitch`), journal the destruction of its
    files (§ 7, audit A3), remove the dead torrent and its files from the client,
    release its obligations « removedHere » at the gesture, and emit
    :class:`~personalscraper.acquire.events.GrabReswitched`.

A switch therefore needs a stall that LASTED: two readings more than the deadline
apart with no progress between them, or two broken readings, or a dead swarm
(0 confirmed seeds, 0 % progress, older than ``DEAD_SWARM_MIN_AGE_S``), the one
case a single reading switches. The age since the grab is never a stall.

The next SEARCH+GRAB cycle then re-searches, ranks EXCLUDING the remembered hash
(the exclusion is threaded into BOTH passes), and grabs a DIFFERENT release —
the requeued ``pending`` row is promoted by the search pass first, then grabbed.
A row whose torrent has *vanished* is NOT our job — that is the reconciliation's
``requeue_missing`` (absence, not stall) — so we skip any grabbed hash the client
no longer reports.

Ordering is load-bearing: ``requeue_for_reswitch`` (append-hash + requeue, one
transaction) runs BEFORE the delete, so a delete failure can never strand a row
that cleared its hash without recording it — which would let the reswitch loop
straight back onto the same dead release.

Import direction: acquire/ only. The torrent client arrives through a narrow
structural :class:`_StallClient` port so this module stays testable without a
real qBittorrent.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from personalscraper.acquire._stall import DEAD_SWARM_MIN_AGE_S, StallVerdict, classify_stall
from personalscraper.acquire.events import GrabReswitched, SeedObligationReleased
from personalscraper.api.torrent._base import lookup_scoped
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.api.torrent._base import TorrentItem
    from personalscraper.conf.models.api_config import ClientScope
    from personalscraper.core.event_bus import EventBus

log = get_logger("acquire.reswitch")

# Default hard deadline: a torrent seen stalled with no progress for longer than
# this is declared dead even when swarm health is unknown. A dead swarm (0 known seeds, 0 % progress, older
# than ``DEAD_SWARM_MIN_AGE_S``) is switched early regardless — this only bounds
# the "stuck despite a swarm" case so a genuinely slow-but-alive download is
# given real time first.
DEFAULT_DEAD_AFTER_S = 2 * 60 * 60  # 2 hours


class _StallClient(Protocol):
    """The torrent-client surface the reswitch pass needs (structural)."""

    def get_by_hashes(self, hashes: set[str]) -> list[TorrentItem]:
        """Return the client's records for a specific hash set."""
        ...

    def delete(self, hash: str, *, delete_files: bool = False) -> None:  # matches client API
        """Remove a torrent (optionally its files) from the client."""
        ...


@dataclass(frozen=True)
class ReswitchSummary:
    """Counts of one reswitch pass (feeds the run row / CLI output).

    Attributes:
        checked: How many ``grabbed`` rows with a live torrent were classified.
        reswitched: How many were dead-stalled and switched to another release.
    """

    checked: int = 0
    reswitched: int = 0


def _dead_reason(item: TorrentItem) -> str:
    """Name why a torrent was declared dead (machine-stable token for the event)."""
    if item.error_code is not None:
        return "broken"
    if item.progress == 0.0 and item.swarm_seeds == 0:
        return "dead_swarm"
    return "deadline"


def _grabbed_age_s(item: TorrentItem, fallback_ts: int | None, now: float) -> float:
    """Seconds since the torrent was grabbed.

    Prefers the torrent's own ``added_on`` (the authoritative grab time from the
    client); falls back to the wanted row's last claim / enqueue timestamp when
    the client does not report an add time.

    Args:
        item: The torrent as read from the client.
        fallback_ts: The row's ``last_search_at`` or ``enqueued_at`` (Unix epoch).
        now: Current Unix epoch seconds.

    Returns:
        Age in seconds (never negative).
    """
    added = item.added_on.timestamp() if item.added_on is not None else fallback_ts
    if added is None:
        return 0.0
    return max(0.0, now - added)


def _stalled_for_s(store: AcquireStore, item: TorrentItem, now: float) -> float | None:
    """Seconds the torrent has been seen stalled with no progress, or ``None`` if never.

    A mark counts only while it still describes this torrent: progress gained since
    it was written voids it, and so does a mark older than the torrent's add time
    (left by an earlier torrent of the same hash).

    Args:
        store: The acquire store (reads ``stall_watch``).
        item: The torrent as read from the client.
        now: Current Unix epoch seconds.

    Returns:
        The stall's duration, or ``None`` when no live mark exists.
    """
    mark = store.stall_watch.get(item.hash.lower())
    if mark is None or item.progress > mark.progress:
        return None
    if item.added_on is not None and mark.stalled_since < item.added_on.timestamp():
        return None
    return max(0.0, now - mark.stalled_since)


def _release_obligations(store: AcquireStore, info_hash: str, now: float, event_bus: EventBus) -> None:
    """Release the hash's running obligations « removedHere »: the reswitch removed its files.

    Fail-soft: the delete already happened; the sweep releases a row whose torrent
    stays absent.

    Args:
        store: The acquire store.
        info_hash: The deleted torrent's lower-case hash.
        now: Current Unix epoch seconds, stamped as ``released_at``.
        event_bus: The bus ``SeedObligationReleased`` is emitted on.
    """
    try:
        for obligation in store.seed.list_unreleased():
            if obligation.info_hash.lower() != info_hash or obligation.id is None:
                continue
            if store.seed.release(obligation.id, int(now), "removedHere"):
                # After the write: the push says « released » only of an obligation that is.
                event_bus.emit(
                    SeedObligationReleased(
                        info_hash=info_hash, source_tracker=obligation.source_tracker, released_by="removedHere"
                    )
                )
    except Exception as exc:  # noqa: BLE001 — the delete happened; the sweep will release the row
        log.error("acquire.reswitch.release_failed", info_hash=info_hash, error=str(exc))


def _journal(journal: Callable[[Path], None] | None, item: TorrentItem) -> None:
    """Journal the destruction of the torrent's files, before the delete (§ 7, audit A3).

    Args:
        journal: The destruction journal, or ``None`` to journal nothing.
        item: The torrent about to be deleted with its files.
    """
    if journal is None:
        return
    if item.content_path is None:
        # The save path is the shared download root, not what the delete removes: never journaled.
        log.warning("acquire.reswitch.journal_no_path", info_hash=item.hash)
        return
    try:
        journal(item.content_path)
    except Exception as exc:  # noqa: BLE001 — a journal failure never blocks the switch it records
        log.error("acquire.reswitch.journal_failed", info_hash=item.hash, error=str(exc))


def reswitch_stalled(
    store: AcquireStore,
    torrent_client: _StallClient,
    now: float,
    *,
    event_bus: EventBus,
    scope: ClientScope | None,
    dead_after_s: float = DEFAULT_DEAD_AFTER_S,
    dead_swarm_min_age_s: float = DEAD_SWARM_MIN_AGE_S,
    journal: Callable[[Path], None] | None = None,
) -> ReswitchSummary:
    """Switch every dead-stalled grabbed release for a fresh one (reswitch #342).

    Args:
        store: The acquire store (reads ``list_grabbed``; writes via
            ``requeue_for_reswitch``).
        torrent_client: The torrent client (``get_by_hashes`` + ``delete``).
        now: Current Unix epoch seconds (injected for determinism/testing).
        event_bus: The event bus — REQUIRED (a ``GrabReswitched`` is a visible
            trace, never optional).
        dead_after_s: Hard deadline: a torrent seen stalled with no progress for
            longer than this is dead even with an unknown swarm.
        dead_swarm_min_age_s: Age from which a tracker's confirmed 0 seeds
            counts as a dead swarm; a younger torrent waits.
        scope: REQUIRED — what this instance owns in a shared client, or ``None`` (the whole
            client, as before); never defaulted, so a caller
            cannot silently act unscoped. Under a scope a stored hash whose torrent sits
            outside the scope's category belongs to another instance: it is
            skipped with a log line, never switched nor deleted.
        journal: Records one destruction, given the path of the files the client
            is about to delete; called BEFORE the delete. ``None`` journals nothing
            (a caller with no ``app`` store).

    Returns:
        A :class:`ReswitchSummary` with the checked / reswitched counts.
    """
    grabbed = store.wanted.list_grabbed()
    hashes = {row.grabbed_hash.lower() for row in grabbed if row.grabbed_hash}
    if not hashes:
        # No grabbed hash left: every mark is stale.
        store.stall_watch.prune(())
        return ReswitchSummary()

    try:
        own, _foreign = lookup_scoped(torrent_client, hashes, scope)
        by_hash = {t.hash.lower(): t for t in own}
    except Exception as exc:  # noqa: BLE001 — fail-soft: an unreachable client is not our error
        # Nothing was read: no mark is written nor deleted.
        log.warning("acquire.reswitch.client_unavailable", error=str(exc))
        return ReswitchSummary()
    store.stall_watch.prune(hashes)

    checked = 0
    reswitched = 0
    for row in grabbed:
        if row.grabbed_hash is None or row.id is None:
            continue
        item = by_hash.get(row.grabbed_hash.lower())
        # Absence is the reconciliation's job (requeue_missing), not ours: a
        # vanished torrent is not a stall.
        if item is None:
            continue
        checked += 1
        info_hash = row.grabbed_hash.lower()
        age = _grabbed_age_s(item, row.last_search_at or row.enqueued_at, now)
        stalled_for = _stalled_for_s(store, item, now)
        verdict = classify_stall(
            item,
            age,
            dead_after_s=dead_after_s,
            dead_swarm_min_age_s=dead_swarm_min_age_s,
            stalled_for_s=stalled_for,
        )
        if verdict is StallVerdict.HEALTHY:
            store.stall_watch.clear(info_hash)
            continue
        if verdict is StallVerdict.STALLED_RECOVERABLE:
            if stalled_for is None:
                # The first reading of this stall (or progress since the last): it starts now.
                store.stall_watch.mark(info_hash, int(now), item.progress)
            continue

        reason = _dead_reason(item)
        # Atomic append-hash + requeue FIRST — a delete failure afterwards can
        # never leave the hash unrecorded (which would loop back onto it). The
        # clock is reset (enqueued_at = now) so the cutoff does not abandon the
        # reswitched item before it can be re-grabbed (review L1).
        if not store.wanted.requeue_for_reswitch(row.id, row.grabbed_hash, int(now)):
            continue
        _journal(journal, item)
        try:
            torrent_client.delete(row.grabbed_hash, delete_files=True)
        except Exception as exc:  # noqa: BLE001 — the requeue already happened; a lingering dead torrent is harmless
            log.warning(
                "acquire.reswitch.delete_failed",
                info_hash=row.grabbed_hash,
                error=str(exc),
            )
        else:
            _release_obligations(store, info_hash, now, event_bus)
        store.stall_watch.clear(info_hash)
        event_bus.emit(GrabReswitched(media_ref=row.media_ref, old_hash=row.grabbed_hash, reason=reason))
        reswitched += 1
        log.info(
            "acquire.reswitch.switched",
            wanted_id=row.id,
            old_hash=row.grabbed_hash,
            reason=reason,
        )

    return ReswitchSummary(checked=checked, reswitched=reswitched)
