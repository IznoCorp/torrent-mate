"""Auto-reswitch of a dead-stalled grab (reswitch #342).

A grabbed torrent that never progresses — the swarm is unreachable, the payload
broke, or it has been stuck past the deadline — leaves the acquisition card
claiming « en cours » while nothing moves (product-intent §2, a silent lie).
This pass reacts to it:

  * classify every ``grabbed`` row against its live torrent-client state
    (:func:`~personalscraper.acquire._stall.classify_stall`);
  * for each ``STALLED_DEAD`` verdict — atomically remember the dead release AND
    requeue the row (:meth:`requeue_for_reswitch`), remove the dead torrent from
    the client, and emit :class:`~personalscraper.acquire.events.GrabReswitched`.

The next SEARCH+GRAB cycle then re-searches, ranks EXCLUDING the remembered hash
(the exclusion is threaded into BOTH passes), and grabs a DIFFERENT release —
the requeued ``pending`` row is promoted by the search pass first, then grabbed.
A row whose torrent has *vanished* is NOT our job — that is the reconciliation's
``requeue_missing`` (absence, not stall) — so we skip any grabbed hash the client
no longer reports.

Nothing is replaced or deleted on a guess (v0 never-lose, wave 2):

  * a pass switches nothing unless the client's own transfer info reads its network
    connection ``connected`` in that same pass (any other word, none, or an error:
    the whole pass is withheld);
  * a pass switches nothing when two incomplete grabs or more would ALL be switched
    together (a connection or a volume lost, not as many dead releases);
  * the deadline counts from the first pass that read the torrent stalled with no
    progress (a ``stall_since:`` mark in ``watch_state``), never from the grab: a
    withheld pass dates every mark again, so the end of a cut deletes nothing before
    a full deadline has passed in a connected client;
  * the files go only when the WHOLE client was listed and no other entry holds
    them; a listing that fails switches nothing, a torrent with no content path is
    removed with its files kept;
  * a mark that cannot be read or written is no reading: nothing is switched.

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
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, cast

from personalscraper.acquire._stall import DEAD_SWARM_MIN_AGE_S, StallVerdict, classify_stall
from personalscraper.acquire.events import GrabReswitched
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.api.torrent._base import TorrentItem
    from personalscraper.core.event_bus import EventBus
    from personalscraper.core.identity import MediaRef

log = get_logger("acquire.reswitch")

# Default hard deadline: a torrent stalled longer than this is declared dead even
# when swarm health is unknown. A dead swarm (0 known seeds, 0 % progress, older
# than ``DEAD_SWARM_MIN_AGE_S``) is switched early regardless — this only bounds
# the "stuck despite a swarm" case so a genuinely slow-but-alive download is
# given real time first.
DEFAULT_DEAD_AFTER_S = 2 * 60 * 60  # 2 hours

#: The only transfer-info word under which a stall is judged: any other word (``firewalled``,
#: ``disconnected``, none) or a failed read withholds the whole pass (orchestrator ruling, wave 2).
_CONNECTED = "connected"

#: ``watch_state`` namespaces of the stall marks: when a torrent was first read stalled, and its progress then.
_STALL_SINCE = "stall_since:"
_STALL_PROGRESS = "stall_progress:"

#: How many incomplete grabs, all to be switched together, speak of a shared cause rather than dead releases.
_SHARED_CAUSE_MIN = 2

#: qBittorrent states read as « stalled »: a stall mark is kept only while the torrent reads one of them (or broken).
_STALLED_STATES = frozenset({"stalleddl", "metadl"})


class _StallClient(Protocol):
    """The torrent-client surface the reswitch pass needs (structural)."""

    def get_by_hashes(self, hashes: set[str]) -> "list[TorrentItem]":
        """Return the client's records for a specific hash set."""
        ...

    def get_all_hashes(self) -> set[str]:
        """Return the hash of every torrent the client lists."""
        ...

    def delete(self, hash: str, *, delete_files: bool = False) -> None:  # noqa: A002 — matches client API
        """Remove a torrent (optionally its files) from the client."""
        ...


@dataclass(frozen=True)
class ReswitchSummary:
    """Counts of one reswitch pass (feeds the run row / CLI output).

    Attributes:
        checked: How many ``grabbed`` rows with a live torrent were classified.
        reswitched: How many were dead-stalled and switched to another release.
        withheld: Why the pass switched nothing at all (``client_not_connected``,
            ``all_stalled``, ``listing_failed``, ``marks_unreadable``), or ``None``.
    """

    checked: int = 0
    reswitched: int = 0
    withheld: str | None = None


def _dead_reason(item: "TorrentItem") -> str:
    """Name why a torrent was declared dead (machine-stable token for the event)."""
    if item.error_reason is not None:
        return "broken"
    if item.progress == 0.0 and item.swarm_seeds == 0:
        return "dead_swarm"
    return "deadline"


def _grabbed_age_s(item: "TorrentItem", fallback_ts: int | None, now: float) -> float:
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


def _reads_stalled(item: "TorrentItem") -> bool:
    """Tell whether one reading shows an incomplete torrent stalled or broken (what a stall mark follows).

    Args:
        item: The torrent as read from the client.

    Returns:
        True when it is incomplete and broken, or in a stalled state.
    """
    return item.progress < 1.0 and (item.error_reason is not None or item.state.strip().lower() in _STALLED_STATES)


def _withheld_because(torrent_client: object, candidates: int, live: "list[TorrentItem]") -> str | None:
    """Say why this pass must switch nothing at all, or ``None`` when it may switch its candidates.

    Args:
        torrent_client: The client; its ``connection_status()`` is read only when there is a candidate.
        candidates: How many grabs this pass would switch.
        live: Every grabbed torrent the client reported in this pass.

    Returns:
        ``"all_stalled"`` when two incomplete grabs or more would all be switched together,
        ``"client_not_connected"`` when the transfer info does not read ``connected`` (or cannot be read),
        else ``None``.
    """
    if not candidates:
        return None
    incomplete = sum(1 for item in live if item.progress < 1.0)
    if incomplete >= _SHARED_CAUSE_MIN and candidates >= incomplete:
        return "all_stalled"
    read = getattr(torrent_client, "connection_status", None)
    try:
        status = read() if callable(read) else None
    except Exception as exc:  # noqa: BLE001 — an unreadable connection is no « connected » reading
        log.warning("acquire.reswitch.connection_unreadable", error=str(exc))
        return "client_not_connected"
    return None if status == _CONNECTED else "client_not_connected"


def _list_whole(torrent_client: _StallClient) -> "list[TorrentItem] | None":
    """List every entry of the WHOLE client (the sandboxes' included), or ``None`` when it cannot be listed.

    Args:
        torrent_client: The client; ``list_whole()`` when it has one, else every hash it lists.

    Returns:
        The entries, or ``None`` on a failed read (no reading: nothing is switched, row 667).
    """
    try:
        whole = getattr(torrent_client, "list_whole", None)
        if callable(whole):
            return cast("list[TorrentItem]", whole())
        return torrent_client.get_by_hashes(torrent_client.get_all_hashes())
    except Exception as exc:  # noqa: BLE001 — a whole listing that fails is no reading of who shares the files
        log.warning("acquire.reswitch.listing_failed", error=str(exc))
        return None


def _files_are_ours_alone(whole: "list[TorrentItem]", item: "TorrentItem") -> bool:
    """Tell whether the dead torrent's files may go with it: no other entry of the WHOLE client holds them.

    A torrent with no content path is a doubt: its files are kept. Another entry with no content path may sit on
    the same files, so its sharing is unread: the files are kept too (row 667). The disks are case-insensitive,
    so paths are compared case-folded.

    Args:
        whole: Every entry of the whole client, read in this pass.
        item: The dead torrent.

    Returns:
        True only when the listing holds the dead torrent itself, every other entry has a content path and none
        shares the dead one's path (same path, inside or around it), compared case-folded.
    """
    if item.content_path is None or not str(item.content_path):
        return False
    if not any(other.hash.lower() == item.hash.lower() for other in whole):
        # A whole listing without the dead torrent itself (an empty one included) is no reading (wave 3, W2).
        return False
    mine = _folded(item.content_path)
    for other in whole:
        if other.hash.lower() == item.hash.lower():
            continue
        if other.content_path is None or not str(other.content_path):
            return False
        theirs = _folded(other.content_path)
        if theirs == mine or theirs.startswith(mine + os.sep) or mine.startswith(theirs + os.sep):
            return False
    return True


def _folded(path: Path | str) -> str:
    """Fold a content path for a comparison on a case-insensitive disk.

    Args:
        path: A content path as the client reports it.

    Returns:
        The path, normalized (no trailing separator, no ``.`` segment) and case-folded.
    """
    return str(Path(path)).casefold()


def reswitch_stalled(
    store: "AcquireStore",
    torrent_client: _StallClient,
    now: float,
    *,
    event_bus: "EventBus",
    dead_after_s: float = DEFAULT_DEAD_AFTER_S,
    dead_swarm_min_age_s: float = DEAD_SWARM_MIN_AGE_S,
) -> ReswitchSummary:
    """Switch every dead-stalled grabbed release for a fresh one (reswitch #342).

    Args:
        store: The acquire store (reads ``list_grabbed``; writes via
            ``requeue_for_reswitch``).
        torrent_client: The torrent client (``get_by_hashes`` + ``delete``).
        now: Current Unix epoch seconds (injected for determinism/testing).
        event_bus: The event bus — REQUIRED (a ``GrabReswitched`` is a visible
            trace, never optional).
        dead_after_s: Hard deadline past which a still-stalled torrent is dead
            even with an unknown swarm.
        dead_swarm_min_age_s: Age from which a tracker's confirmed 0 seeds
            counts as a dead swarm; a younger torrent waits.

    Returns:
        A :class:`ReswitchSummary` with the checked / reswitched counts.
    """
    grabbed = store.wanted.list_grabbed()
    hashes = {row.grabbed_hash.lower() for row in grabbed if row.grabbed_hash}
    if not hashes:
        return ReswitchSummary()

    try:
        by_hash = {t.hash.lower(): t for t in torrent_client.get_by_hashes(hashes)}
    except Exception as exc:  # noqa: BLE001 — fail-soft: an unreachable client is not our error
        log.warning("acquire.reswitch.client_unavailable", error=str(exc))
        return ReswitchSummary()

    try:
        since = store.watch.get_marks(_STALL_SINCE)
        progress_then = store.watch.get_marks(_STALL_PROGRESS)
    except Exception as exc:  # noqa: BLE001 — a mark that cannot be read is no reading: switch nothing
        log.warning("acquire.reswitch.marks_unreadable", error=str(exc))
        return ReswitchSummary(withheld="marks_unreadable")

    checked = 0
    live: list[TorrentItem] = []
    candidates: list[tuple[int, str, MediaRef, TorrentItem]] = []
    stalled_keys: set[str] = set()
    new_since: dict[str, float] = {}
    new_progress: dict[str, float] = {}
    for row in grabbed:
        if row.grabbed_hash is None or row.id is None:
            continue
        key = row.grabbed_hash.lower()
        item = by_hash.get(key)
        # Absence is the reconciliation's job (requeue_missing), not ours: a
        # vanished torrent is not a stall.
        if item is None:
            continue
        checked += 1
        live.append(item)
        if not _reads_stalled(item):
            continue
        stalled_keys.add(key)
        # The stall's clock starts at the first reading that saw it, and again at any progress since.
        fresh = key not in since or item.progress > progress_then.get(key, 0.0)
        if fresh:
            new_since[key], new_progress[key] = now, item.progress
        age = _grabbed_age_s(item, row.last_search_at or row.enqueued_at, now)
        verdict = classify_stall(item, age, dead_after_s=dead_after_s, dead_swarm_min_age_s=dead_swarm_min_age_s)
        if verdict is not StallVerdict.STALLED_DEAD:
            continue
        # The age since the grab is no stall: the deadline counts from the mark. A broken torrent takes the same
        # guard (an earlier reading saw it stalled or broken, no progress since, longer than the deadline); only a
        # dead swarm (progress 0, no seed, old enough) switches on one reading (wave 3, W1).
        dead_swarm = item.progress == 0.0 and item.swarm_seeds == 0 and age >= dead_swarm_min_age_s
        if not dead_swarm and (fresh or now - since[key] <= dead_after_s):
            continue
        candidates.append((row.id, row.grabbed_hash, row.media_ref, item))

    stale = set(since) - stalled_keys
    withheld = _withheld_because(torrent_client, len(candidates), live)
    whole: list[TorrentItem] | None = None
    if withheld is None and candidates:
        whole = _list_whole(torrent_client)
        withheld = "listing_failed" if whole is None else None
    if withheld is not None:
        # Ruling D: a withheld pass dates every stall mark now, so a full deadline must pass in a connected client.
        new_since = dict.fromkeys(stalled_keys, now)
        new_progress = {k: new_progress.get(k, progress_then.get(k, 0.0)) for k in stalled_keys}
    try:
        store.watch.set_marks(_STALL_SINCE, new_since, delete=stale)
        store.watch.set_marks(_STALL_PROGRESS, new_progress, delete=stale)
    except Exception as exc:  # noqa: BLE001 — a mark that cannot be written is no reading: switch nothing
        log.warning("acquire.reswitch.marks_unwritable", error=str(exc))
        return ReswitchSummary(checked=checked, withheld="marks_unreadable")
    if withheld is not None:
        log.warning("acquire.reswitch.withheld", reason=withheld, candidates=len(candidates))
        return ReswitchSummary(checked=checked, withheld=withheld)

    reswitched = 0
    for row_id, grabbed_hash, media_ref, item in candidates:
        reason = _dead_reason(item)
        # Atomic append-hash + requeue FIRST — a delete failure afterwards can
        # never leave the hash unrecorded (which would loop back onto it). The
        # clock is reset (enqueued_at = now) so the cutoff does not abandon the
        # reswitched item before it can be re-grabbed (review L1).
        if not store.wanted.requeue_for_reswitch(row_id, grabbed_hash, int(now)):
            continue
        delete_files = _files_are_ours_alone(whole or [], item)
        try:
            torrent_client.delete(grabbed_hash, delete_files=delete_files)
        except Exception as exc:  # noqa: BLE001 — the requeue already happened; a lingering dead torrent is harmless
            log.warning(
                "acquire.reswitch.delete_failed",
                info_hash=grabbed_hash,
                error=str(exc),
            )
        event_bus.emit(GrabReswitched(media_ref=media_ref, old_hash=grabbed_hash, reason=reason))
        reswitched += 1
        log.info(
            "acquire.reswitch.switched",
            wanted_id=row_id,
            old_hash=grabbed_hash,
            reason=reason,
            files_deleted=delete_files,
        )

    return ReswitchSummary(checked=checked, reswitched=reswitched)
