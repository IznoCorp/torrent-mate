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
    requeue the row (:meth:`requeue_for_reswitch`), write the intent to destroy its
    files (§ 7, audit A3), remove the dead torrent and its files from the client,
    close the intent (the act's row, or ``failed:``), and emit
    :class:`~personalscraper.acquire.events.GrabReswitched`. The files stay
    ([d95a32] point 3, audit 12) when any of these holds, each named by a
    :data:`KeptBecause` code: another entry of the WHOLE client holds any of them
    (:class:`~personalscraper.acquire.file_footprint.FileFootprints`, the operator's
    removal's own rule); a running cross-seed or an open publication keeps them; the
    obligation is unknown or unreadable (operator ruling O-3 B: the files leave only on a
    known fact, :func:`~personalscraper.acquire.delete_authority.obligation_state`); the
    journal does not answer or the torrent has no content path (nothing is removed
    untraced); then nothing is journaled. After a delete call that did not raise, the removal is
    settled at the gesture as the operator's own removal settles it
    (:func:`~personalscraper.acquire.entry_settlement.release_entry`): obligations
    released « removedHere », pairs stopped, gone mark claimed, ``TorrentRemoved``
    emitted. A delete that raised settles nothing. The client answers a delete before
    its files are gone: the settlement follows the gesture, not the disk.

A switch therefore needs a stall that LASTED: two readings, stalled or broken,
more than the deadline apart with no progress between them, or a dead swarm
(0 confirmed seeds, 0 % progress, older than ``DEAD_SWARM_MIN_AGE_S``), the one
case a single reading switches. The age since the grab is never a stall.

A pass switches nothing at all ([d95a32] point 2, audit 12 RS-3) when the save folder of an
incomplete grab is absent, when the client cannot be read, or when it reads two incomplete
grabs or more and every one is broken, or every one is stalled or broken
(:func:`~personalscraper.core.source_absent.every_content_missing`, ingest's own
count): an absent or full download volume, a connection lost, not as many dead releases. It writes
no mark, deletes every existing one (the time it could not judge is no stall time,
so the clock restarts at the next reading it can trust), burns no hash, and says
why in its summary's ``withheld``.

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

import os
from collections.abc import Collection
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Literal, Protocol

from personalscraper.acquire._stall import DEAD_SWARM_MIN_AGE_S, StallVerdict, classify_stall_reason, is_stalled
from personalscraper.acquire.delete_authority import FilesReading, obligation_state
from personalscraper.acquire.entry_settlement import release_entry
from personalscraper.acquire.events import GrabReswitched
from personalscraper.acquire.file_footprint import FileFootprints
from personalscraper.api.torrent._base import list_whole, lookup_scoped
from personalscraper.core.delete_permit import ObligationState
from personalscraper.core.source_absent import every_content_missing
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

#: How many incomplete grabs, all read broken, speak of a shared cause (an absent or full volume) ([d95a32] point 2).
_SHARED_CAUSE_MIN = 2

#: Why a pass switched nothing at all: every incomplete grab read broken or stalled, the save folder of one
#: absent, or the client unreadable.
type WithheldBecause = Literal["all_broken", "all_stalled", "download_root_absent", "client_unavailable"]

#: Why a switch removed the dead torrent WITHOUT its files: a running cross-seed or an open publication, another
#: entry of the whole client on the same files, a listing that failed, an obligation unknown or unreadable
#: (O-3 B), a journal that does not answer, a torrent with no content path to journal.
type KeptBecause = Literal[
    "shared", "held_elsewhere", "listing_failed", "obligation_unknown", "journal_unavailable", "no_content_path"
]


class _StallClient(Protocol):
    """The torrent-client surface the reswitch pass needs (structural)."""

    def get_by_hashes(self, hashes: set[str]) -> list[TorrentItem]:
        """Return the client's records for a specific hash set."""
        ...

    def get_all_hashes(self) -> set[str]:
        """Return the hash of every entry the client holds, whoever's."""
        ...

    def delete(self, hash: str, *, delete_files: bool = False) -> None:  # matches client API
        """Remove a torrent (optionally its files) from the client."""
        ...


class ReswitchJournal(Protocol):
    """The destruction journal of a switch, as the composition root wires it (acquire/ never imports the journal)."""

    def reachable(self) -> bool:
        """Say whether the journal answers, asked BEFORE the files go."""
        ...

    def intent(self, path: Path) -> None:
        """Write the intent to delete *path*, before the act; raises when it could not be written."""
        ...

    def close(self, path: Path, *, failed: bool) -> None:
        """Close the intent on *path*: the act's own row, or the ``failed:`` row when the act raised."""
        ...


@dataclass(frozen=True)
class ReswitchSummary:
    """Counts of one reswitch pass (feeds the run row / CLI output).

    Attributes:
        checked: How many ``grabbed`` rows with a live torrent were classified.
        reswitched: How many were dead-stalled and switched to another release.
        withheld: Why the pass switched nothing at all, ``None`` when it did not withhold.
        kept: Why each switch that removed its torrent without the files kept them (compared by no
            equality: the counts are the pass's result, the reasons its explanation).
    """

    checked: int = 0
    reswitched: int = 0
    withheld: WithheldBecause | None = None
    kept: tuple[KeptBecause, ...] = field(default=(), compare=False)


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
    added = _grabbed_at(item, fallback_ts)
    if added is None:
        return 0.0
    return max(0.0, now - added)


def _grabbed_at(item: TorrentItem, fallback_ts: int | None) -> float | None:
    """When the torrent was grabbed: the client's add time, else the wanted row's (one rule, [d95a32] point 9).

    Args:
        item: The torrent as read from the client.
        fallback_ts: The row's ``last_search_at`` or ``enqueued_at`` (Unix epoch).

    Returns:
        Unix epoch seconds, or ``None`` when neither is known.
    """
    return item.added_on.timestamp() if item.added_on is not None else fallback_ts


def _stalled_for_s(store: AcquireStore, item: TorrentItem, now: float, fallback_ts: int | None) -> float | None:
    """Seconds the torrent has been seen stalled with no progress, or ``None`` if never.

    A mark counts only while it still describes this torrent: progress gained since
    it was written voids it, and so does a mark older than the torrent's grab time
    (left by an earlier torrent of the same hash) — the client's add time, else the
    row's, as :func:`_grabbed_age_s` reads it.

    Args:
        store: The acquire store (reads ``stall_watch``).
        item: The torrent as read from the client.
        now: Current Unix epoch seconds.
        fallback_ts: The row's ``last_search_at`` or ``enqueued_at`` (Unix epoch).

    Returns:
        The stall's duration, or ``None`` when no live mark exists.
    """
    mark = store.stall_watch.get(item.hash.lower())
    if mark is None or item.progress > mark.progress:
        return None
    grabbed_at = _grabbed_at(item, fallback_ts)
    if grabbed_at is not None and mark.stalled_since < grabbed_at:
        return None
    return max(0.0, now - mark.stalled_since)


def _withheld(items: Collection[TorrentItem]) -> WithheldBecause | None:
    """Say why this pass must switch nothing at all, from the grabbed torrents it read.

    Args:
        items: The grabbed torrents the client reported, of this instance.

    Returns:
        ``download_root_absent`` when the save folder of an incomplete one is absent,
        ``all_broken`` when two or more incomplete ones were read and every one reads
        broken, ``all_stalled`` when two or more were read and every one reads stalled or
        broken (a lost connection stalls them all together, audit 12 RS-3), else ``None``.
    """
    incomplete = [item for item in items if item.progress < 1.0]
    if any(item.save_path and not os.path.isdir(item.save_path) for item in incomplete):
        return "download_root_absent"
    broken = sum(1 for item in incomplete if item.error_code is not None)
    # One broken download alone is no shared cause: it takes the mark rule like any other.
    if every_content_missing(broken, len(incomplete), at_least=_SHARED_CAUSE_MIN):
        return "all_broken"
    stalled = sum(1 for item in incomplete if is_stalled(item))
    if every_content_missing(stalled, len(incomplete), at_least=_SHARED_CAUSE_MIN):
        return "all_stalled"
    return None


def _keeps_files(torrent_client: _StallClient, item: TorrentItem, reading: FilesReading) -> KeptBecause | None:
    """Say why the dead torrent must leave the client without its files, ``None`` when they may go ([d95a32] point 3).

    They stay when a running cross-seed or an open publication keeps them, when the obligation is
    unknown or unreadable (O-3 B: the files leave only on a known fact; an unmet one on an incomplete
    download is known, and goes), or when another entry of the WHOLE client holds any of them (the
    operator's removal's rule). Unsure keeps.

    Args:
        torrent_client: The torrent client, listed whole (every instance's entries, not a sandbox's own).
        item: The dead torrent.
        reading: Its obligation reading (:func:`obligation_state`).

    Returns:
        The reason the files must stay, or ``None``.
    """
    info_hash = item.hash.lower()
    if reading.shared:
        return "shared"
    if reading.unreadable or reading.state is ObligationState.UNKNOWN:
        return "obligation_unknown"
    try:
        listed = list_whole(torrent_client)
    except Exception as exc:  # noqa: BLE001 — fail-safe: a client that cannot list keeps the files
        log.warning("acquire.reswitch.listing_failed", info_hash=info_hash, error=type(exc).__name__)
        return "listing_failed"
    return "held_elsewhere" if FileFootprints(torrent_client).held_elsewhere(item, (info_hash,), listed) else None


def _trace_intent(journal: ReswitchJournal | None, item: TorrentItem) -> KeptBecause | None:
    """Write the intent to delete the files, or say why they must stay: nothing is removed untraced (audit 12 RS-6).

    Args:
        journal: The destruction journal, or ``None`` when the caller has none.
        item: The torrent about to be deleted with its files.

    Returns:
        ``no_content_path`` (the save path is the shared download root, not what the delete removes),
        ``journal_unavailable`` (none, one that does not answer, or an intent that could not be written),
        or ``None`` when the intent is written and the act may go.
    """
    if item.content_path is None:
        return "no_content_path"
    try:
        if journal is None or not journal.reachable():
            return "journal_unavailable"
        journal.intent(item.content_path)
    except Exception as exc:  # noqa: BLE001 — a journal that cannot answer or write is not one
        log.error("acquire.reswitch.journal_failed", info_hash=item.hash, error=str(exc))
        return "journal_unavailable"
    return None


def _close_intent(journal: ReswitchJournal | None, item: TorrentItem, *, failed: bool) -> None:
    """Close the intent written for the torrent: the act's own row, or the ``failed:`` row.

    Args:
        journal: The journal the intent was written to.
        item: The torrent whose delete ran.
        failed: Whether the delete raised.
    """
    if journal is None or item.content_path is None:
        return
    try:
        journal.close(item.content_path, failed=failed)
    except Exception as exc:  # noqa: BLE001 — the intent stays open: it reads as an act stopped in the middle
        log.error("acquire.reswitch.journal_close_failed", info_hash=item.hash, error=str(exc))


def reswitch_stalled(
    store: AcquireStore,
    torrent_client: _StallClient,
    now: float,
    *,
    event_bus: EventBus,
    scope: ClientScope | None,
    dead_after_s: float = DEFAULT_DEAD_AFTER_S,
    dead_swarm_min_age_s: float = DEAD_SWARM_MIN_AGE_S,
    journal: ReswitchJournal | None = None,
) -> ReswitchSummary:
    """Switch every dead-stalled grabbed release for a fresh one (reswitch #342).

    Args:
        store: The acquire store (reads ``list_grabbed``; writes via
            ``requeue_for_reswitch``).
        torrent_client: The torrent client (``get_by_hashes``, ``get_all_hashes`` + ``delete``).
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
        journal: Traces the destruction of the files: the intent BEFORE the delete, the act's row or
            the ``failed:`` row after it. ``None``, or a journal that does not answer, keeps the files:
            nothing is removed untraced.

    Returns:
        A :class:`ReswitchSummary` with the checked / reswitched counts, why the pass switched nothing
        when it withheld, and why the files of each switch were kept.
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
        # Nothing was read: no mark is written nor deleted, and the pass says why it switched nothing.
        log.warning("acquire.reswitch.client_unavailable", error=str(exc))
        return ReswitchSummary(withheld="client_unavailable")
    store.stall_watch.prune(hashes)

    withheld = _withheld(list(by_hash.values()))
    if withheld is not None:
        # An absent or full download volume, not as many dead releases: no mark, no switch, no hash burnt.
        # The time this pass could not judge is no stall time: every mark goes, and the clock restarts at
        # the next reading it can trust ([d95a32]-[9b3b65] point A).
        store.stall_watch.prune(())
        log.warning("acquire.reswitch.withheld", reason=withheld, count=len(by_hash))
        return ReswitchSummary(checked=len(by_hash), withheld=withheld)

    checked = 0
    reswitched = 0
    kept: list[KeptBecause] = []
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
        stalled_for = _stalled_for_s(store, item, now, row.last_search_at or row.enqueued_at)
        verdict, dead_reason = classify_stall_reason(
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

        # Atomic append-hash + requeue FIRST — a delete failure afterwards can
        # never leave the hash unrecorded (which would loop back onto it). The
        # clock is reset (enqueued_at = now) so the cutoff does not abandon the
        # reswitched item before it can be re-grabbed (review L1).
        if not store.wanted.requeue_for_reswitch(row.id, row.grabbed_hash, int(now)):
            continue
        reading = obligation_state(store, info_hash, added_on=item.added_on)
        # The intent is written BEFORE the act; what could not be traced keeps the files.
        kept_because = _keeps_files(torrent_client, item, reading) or _trace_intent(journal, item)
        if kept_because is not None:
            log.info("acquire.reswitch.files_kept", info_hash=row.grabbed_hash, reason=kept_because)
            kept.append(kept_because)
        failed = False
        try:
            torrent_client.delete(row.grabbed_hash, delete_files=kept_because is None)
        except Exception as exc:  # noqa: BLE001 — the requeue already happened; a lingering dead torrent is harmless
            failed = True
            log.warning(
                "acquire.reswitch.delete_failed",
                info_hash=row.grabbed_hash,
                error=str(exc),
            )
        else:
            # The application removed it: settled at the gesture, as the operator's removal is, never
            # left to the sweep, which would say « gone from the client » ([d95a32] point 10, corrected).
            tracker = reading.obligation.source_tracker if reading.obligation is not None else None
            release_entry(info_hash, tracker, store=store, event_bus=event_bus, clock=lambda: now)
        if kept_because is None:
            _close_intent(journal, item, failed=failed)
        store.stall_watch.clear(info_hash)
        reason = dead_reason or "deadline"  # a STALLED_DEAD verdict always names its rule
        event_bus.emit(GrabReswitched(media_ref=row.media_ref, old_hash=row.grabbed_hash, reason=reason))
        reswitched += 1
        log.info(
            "acquire.reswitch.switched",
            wanted_id=row.id,
            old_hash=row.grabbed_hash,
            reason=reason,
        )

    return ReswitchSummary(checked=checked, reswitched=reswitched, kept=tuple(kept))
