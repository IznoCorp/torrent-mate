"""Auto-reswitch of a dead-stalled grab (reswitch #342).

A grabbed torrent that never progresses — the swarm is unreachable, the payload
broke, or it has been stuck past the deadline — leaves the acquisition card
claiming « en cours » while nothing moves (product-intent §2, a silent lie).
This pass reacts to it:

  * classify every ``grabbed`` row against its live torrent-client state
    (:func:`~personalscraper.acquire._stall.classify_stall_reason`) and against the
    first reading that saw it stalled (``stall_watch``, audit A2): a stalled or
    broken reading with no mark, or with progress gained since the mark, writes a
    fresh mark and switches nothing; a reading not stalled deletes the mark;
  * for each ``STALLED_DEAD`` verdict — atomically remember the dead release AND
    requeue the row (:meth:`requeue_for_reswitch`), write the intent to destroy its
    files (§ 7, audit A3), remove the dead torrent and its files from the client,
    close the intent (the act's row, or ``unknown:`` when the delete raised), and emit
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
    emitted. A delete that raised settles nothing, and its outcome is unknown (the client may have acted
    before it raised): the intent is closed ``unknown:``, never ``failed:`` (« nothing destroyed »), and the
    summary names the torrent and the error. The client answers a delete before
    its files are gone: the settlement follows the gesture, not the disk.

A switch therefore needs a stall that LASTED: two readings, stalled or broken,
more than the deadline apart with no progress between them, or a dead swarm
(0 confirmed seeds, 0 % progress, older than ``DEAD_SWARM_MIN_AGE_S``), the one
case a single reading switches. The age since the grab is never a stall.

A pass switches nothing at all ([d95a32] point 2, audit 12 RS-3 and RS-4, row 717) unless what a switch needs
is read POSITIVELY: the save folder of every incomplete grab said, and the folder it writes to (the client's
stated download path) present, on a mounted volume
(:func:`~personalscraper.core.sqlite.is_mounted`) with more free space than the torrent still has to receive
(a torrent in error is then the release's fault, not a full or absent disk's); not every one of two incomplete
grabs or more broken (:func:`~personalscraper.core.source_absent.every_content_missing`); the client readable,
its network connection read up (transfer info ``connected`` or ``firewalled``, ruling B), and the whole client
read transferring something, up or down, for any torrent; and not every one of two incomplete grabs or more
judged dead in the same pass (``all_stalled``, the wave-2 rule of production: a client that uploads proves
nothing about the swarm of the downloads that stall; another incomplete grab that still progresses does, and two
confirmed dead swarms alone are one tracker's shared answer, not two dead releases). Otherwise it burns no hash
and says why in its summary's ``withheld``; a pass with nothing incomplete has nothing to judge and withholds
nothing. A pass withheld for the connection, the transfers or every incomplete grab judged dead KEEPS every mark
and dates it now (ruling D; the exception for a
download that received nothing is below): a grab is
switched only after a FULL deadline without progress counted from the last withheld pass, so the end of an
outage deletes nothing. A pass withheld for the download root or the broken grabs deletes the marks, as the
time it could not judge is no stall time. The first pass that reads the client connected after a silence longer
than :data:`MAX_PASS_GAP_S`, or with no such pass recorded, dates every mark now and switches nothing
(``pass_gap``, R1). A grab judged dead whose size, or whose download path, the client does not say stays,
counted and named in ``size_unknown`` / ``download_path_unknown``; the others are judged. Such a grab still
counts as judged dead for ``all_stalled``: the count is of the verdicts, not of the switches.

Every stall mark of a pass is written BEFORE its first switch (row 19, the wave-2 rule of production): a mark
that cannot be read or written is no reading, and the pass switches nothing (``marks_unreadable``). A switch
that raises after the ones before it stops the pass there: each switch done keeps its ``GrabReswitched`` and its
place in the summary.

A pass that holds back the replacement of a download judged dead says it where the screens read it (row 954,
``reswitch_withheld``): the cause, the first pass that held it back and the last. It is written AFTER the pass's
decision and changes nothing of it. A withholding dates the marks again, so the next pass reads that download
merely stalled: the record STAYS, as it was, until a pass switches the download, reads it with progress beyond
what it had, complete or neither stalled nor broken, or no longer finds it among the grabbed torrents the client
reports. A pass that read nothing of the grabs (``client_unavailable``) leaves it as it was.

A DOWNLOAD THAT RECEIVED NOTHING (0 %, no byte) owes its tracker nothing and loses nothing by being replaced:
the ``client_idle`` and ``all_stalled`` withholdings, which judge one instant, do not hold it back once it has
stood the whole deadline and the network is PROVED to have worked since its stall began (:func:`_network_proved_at`:
a byte moving now or seen by the frequent reader, or a torrent that received data and completed). Its mark is
then kept, never dated again by those two. Every other withholding (connection, disk, pass gap, client down)
stands whatever was proved. A download that received anything keeps the rules above.

A DOWNLOAD THAT RECEIVED DATA stays in the client, ``seeding_owed``, when its tracker counts seeding on the
part downloaded and it is not met, and ``rules_unknown`` when what it owes is not known (``seed_hold``,
:func:`~personalscraper.acquire.obligations.seed_hold`). The person's own removal stays possible.

A switch given ``other_release`` asks it BEFORE anything is written: no other release (or a search that did not
conclude) keeps the torrent, said ``no_other_release`` / ``search_unanswered``.

:func:`reswitch_due` is what the supervisor's frequent reader asks between two scheduled passes: whether a pass
asked now would date a new stall of an empty download, or switch one.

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
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Literal, Protocol

from personalscraper.acquire._stall import (
    DEAD_SWARM_MIN_AGE_S,
    DeadReason,
    StallVerdict,
    classify_stall_reason,
    is_stalled,
)
from personalscraper.acquire._stall_watch import connection_read_gap
from personalscraper.acquire.delete_authority import FilesReading, obligation_state
from personalscraper.acquire.domain import DOWNLOAD_SWITCHED
from personalscraper.acquire.entry_settlement import release_entry
from personalscraper.acquire.events import GrabReswitched
from personalscraper.acquire.file_footprint import FileFootprints
from personalscraper.api.torrent._base import client_name, list_whole, lookup_scoped, triage_skip_reason
from personalscraper.core import disk_space
from personalscraper.core.delete_permit import ObligationState
from personalscraper.core.outages import OUTAGES
from personalscraper.core.source_absent import every_content_missing
from personalscraper.core.sqlite import is_mounted, names_a_volume
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.acquire._ports import AcquireStore
    from personalscraper.acquire.domain import WantedItem
    from personalscraper.acquire.obligations import SeedHold
    from personalscraper.api.torrent._base import TorrentItem
    from personalscraper.conf.models.api_config import ClientScope
    from personalscraper.core.event_bus import EventBus
    from personalscraper.core.identity import MediaRef

log = get_logger("acquire.reswitch")

# Default hard deadline: a torrent seen stalled with no progress for longer than
# this is declared dead even when swarm health is unknown. A dead swarm (0 known seeds, 0 % progress, older
# than ``DEAD_SWARM_MIN_AGE_S``) is switched early regardless — this only bounds
# the "stuck despite a swarm" case so a genuinely slow-but-alive download is
# given real time first.
DEFAULT_DEAD_AFTER_S = 2 * 60 * 60  # 2 hours

#: How many incomplete grabs, all read broken, speak of a shared cause (an absent or full volume) ([d95a32] point 2).
_SHARED_CAUSE_MIN = 2

#: The longest time between two passes that still covers a stall (row 717, R1): the grab pass's scheduled
#: cadence (every 12 h, ``app/schedulers/jobs.py``) plus one hour. The first pass after a longer silence, or
#: with no pass recorded, dates every mark now and switches nothing: what no pass read is no stall time.
MAX_PASS_GAP_S = 13 * 60 * 60

#: Why a pass switched nothing at all: every incomplete grab read broken; the save folder of one absent, not
#: said, on no mounted volume, or on a volume whose free space could not be read or is less than what the
#: torrent still has to receive; the client unreadable, its network connection not read as up (disconnected,
#: unreadable, or a value that is none of the known ones), or read transferring nothing or not read at all; or
#: the first pass that reads the client connected after a silence longer than :data:`MAX_PASS_GAP_S` (R1);
#: two incomplete grabs or more, every one judged dead in the same pass; or a stall mark that could not be read or
#: written before the first switch; or the client's connection read up by its frequent reader for less than one
#: whole deadline (``connection_recent``, row 732).
type WithheldBecause = Literal[
    "all_broken",
    "all_stalled",
    "marks_unreadable",
    "download_root_absent",
    "download_root_unknown",
    "download_root_unmounted",
    "free_space_unreadable",
    "disk_full",
    "client_unavailable",
    "client_disconnected",
    "connection_unreadable",
    "connection_unknown",
    "client_idle",
    "transfer_unreadable",
    "pass_gap",
    "connection_recent",
]

#: The shortest time between two passes :func:`reswitch_due` asks for.
ASK_EVERY_S = 30 * 60

#: The withholdings a proof of the network lifts for a download that received nothing.
_LIFTED_BY_PROOF = frozenset({"client_idle", "all_stalled"})

#: What qBittorrent's transfer info reads while its network connection works: the deadline rule runs only then.
_CONNECTED = frozenset({"connected", "firewalled"})

#: Where a raising switch stopped the pass: before its requeue (that grab was not replaced) or after it (the grab was
#: replaced, requeued and its hash burnt, and what followed raised: the torrent client is to be checked).
type StoppedWhere = Literal["before_switch", "after_switch"]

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

    def connection_status(self) -> str:
        """Return the client's network connection word, from its transfer info (``connected``…)."""
        ...

    def transfer_rate(self) -> int | None:
        """Return the bytes per second the whole client transfers, up and down, or ``None`` when not served."""
        ...


class ReswitchJournal(Protocol):
    """The destruction journal of a switch, as the composition root wires it (acquire/ never imports the journal)."""

    def reachable(self) -> bool:
        """Say whether the journal answers, asked BEFORE the files go."""
        ...

    def intent(self, path: Path) -> None:
        """Write the intent to delete *path*, before the act; MUST raise when the row could not be written."""
        ...

    def close(self, path: Path, *, unknown: bool) -> None:
        """Close the intent on *path*: the act's own row, or the ``unknown:`` row when the act raised (R3).

        Best-effort: an intent no row closes reads as an act stopped part-way.
        """
        ...


@dataclass(frozen=True)
class _Reading:
    """One grabbed row read against its live torrent, before anything is written."""

    wanted_id: int
    media_ref: MediaRef
    grabbed_hash: str
    item: TorrentItem
    verdict: StallVerdict
    reason: DeadReason | None
    stalled_for: float | None


@dataclass(frozen=True)
class SwitchedDownload:
    """One dead download the pass removed, and the request it left to be taken again.

    Attributes:
        wanted_id: The request.
        old_hash: The dead torrent's hash.
        name: Its name.
    """

    wanted_id: int
    old_hash: str
    name: str


@dataclass(frozen=True)
class ReplacedDownload:
    """What is told of a dead download switched.

    Attributes:
        media_ref: The title's provider ids.
        kind: ``movie`` or ``show``.
        title: The title, with its season and episode.
        old_hash: The dead torrent's hash.
        stopped: The dead release's name.
        release: The name of the release taken instead; ``None`` while none was taken.
    """

    media_ref: MediaRef
    kind: Literal["movie", "show"]
    title: str
    old_hash: str
    stopped: str
    release: str | None


@dataclass(frozen=True)
class ReswitchSummary:
    """Counts of one reswitch pass (feeds the run row / CLI output).

    Attributes:
        checked: How many ``grabbed`` rows with a live torrent were classified.
        reswitched: How many were dead-stalled and switched to another release.
        withheld: Why the pass switched nothing at all, ``None`` when it did not withhold.
        kept: Why each switch that removed its torrent without the files kept them (compared by no
            equality: the counts are the pass's result, the reasons its explanation).
        delete_raised: Each delete that raised, its outcome unknown (R3): the torrent's name and the error's
            class (compared by no equality, as ``kept``).
        size_unknown: The name of each incomplete grab judged dead but left in place because the client does not
            say its size, so the room on its disk cannot be read (compared by no equality, as ``kept``).
        download_path_unknown: The name of each incomplete grab judged dead but left in place because the client
            does not state the folder it writes to, so that volume cannot be read (compared by no equality).
        stopped: The grab a raising switch stopped the pass on: its torrent's name, the error's class, and whether
            it raised before its requeue (not replaced) or after it (replaced, then an error followed); ``None``
            when the pass ran to its end. The grabs after it wait for the next pass (compared by no equality, as
            ``kept``).
    """

    checked: int = 0
    reswitched: int = 0
    withheld: WithheldBecause | None = None
    kept: tuple[KeptBecause, ...] = field(default=(), compare=False)
    delete_raised: tuple[tuple[str, str], ...] = field(default=(), compare=False)
    size_unknown: tuple[str, ...] = field(default=(), compare=False)
    download_path_unknown: tuple[str, ...] = field(default=(), compare=False)
    stopped: tuple[str, str, StoppedWhere] | None = field(default=None, compare=False)
    #: The name of each dead download kept because no other release is offered (compared by no equality).
    no_other_release: tuple[str, ...] = field(default=(), compare=False)
    #: The name of each dead download kept because the search for another release did not conclude.
    search_unanswered: tuple[str, ...] = field(default=(), compare=False)
    #: The name of each dead download kept because its tracker is still owed its seeding.
    seeding_owed: tuple[str, ...] = field(default=(), compare=False)
    #: The name of each dead download kept because what its tracker is owed is not known.
    rules_unknown: tuple[str, ...] = field(default=(), compare=False)
    #: The wanted rows switched, for the caller to search at once (compared by no equality).
    switched_rows: tuple[int, ...] = field(default=(), compare=False)
    #: Each dead download removed, for those who follow its title to be told (compared by no equality).
    switched: tuple[SwitchedDownload, ...] = field(default=(), compare=False)


def _received_nothing(item: TorrentItem) -> bool:
    """Say whether the client states the torrent received not one byte: it then owes its tracker nothing.

    Args:
        item: The torrent as read from the client.

    Returns:
        ``True`` only on both readings stated: 0 % progress and 0 bytes downloaded. A doubt is ``False``.
    """
    return item.progress == 0.0 and item.downloaded_bytes == 0


def _network_proved_at(store: AcquireStore, torrent_client: _StallClient, now: float) -> float | None:
    """Return when the client's network was last PROVED to work, ``None`` when nothing proves it.

    Three facts count, each read positively: bytes moving now; bytes the frequent reader saw move
    (:func:`record_client_connection`, kept in the store across restarts); a torrent of the whole client that
    received data and completed (a cross-seed is « completed » on adding, having received nothing). A
    reading that fails is no proof.

    Args:
        store: The acquire store.
        torrent_client: The torrent client.
        now: Current Unix epoch seconds.

    Returns:
        Unix epoch seconds of the latest proof, or ``None``.
    """
    seen: list[float] = []
    if _transfer_withheld(torrent_client) is None:
        seen.append(now)
    moved = store.stall_watch.moved_at()
    if moved is not None:
        seen.append(moved)
    try:
        listed = list_whole(torrent_client)
    except Exception as exc:  # noqa: BLE001 — a listing that fails proves nothing
        log.warning("acquire.reswitch.proof_unread", error=type(exc).__name__)
        listed = []
    seen.extend(one.completion_on for one in listed if one.completion_on and one.downloaded_bytes)
    return max((at for at in seen if at <= now), default=None)


def _proved_dead(
    store: AcquireStore,
    torrent_client: _StallClient,
    readings: Collection[_Reading] | None,
    now: float,
    dead_after_s: float,
) -> frozenset[str]:
    """List the dead downloads a proof of the network lets switch though the pass's instant reading would not.

    Args:
        store: The acquire store.
        torrent_client: The torrent client.
        readings: The pass's readings, ``None`` when they could not be read.
        now: Current Unix epoch seconds.
        dead_after_s: The hard deadline of a stall, which the download must have stood whatever the rule
            that read it dead.

    Returns:
        The lower-case hash of each that received nothing, stalled past the deadline, with a proof newer
        than the start of its stall.
    """
    candidates = [
        (read, read.stalled_for)
        for read in readings or ()
        if read.verdict is StallVerdict.STALLED_DEAD
        and _received_nothing(read.item)
        and read.stalled_for is not None
        and read.stalled_for > dead_after_s
    ]
    if not candidates:
        return frozenset()
    proved_at = _network_proved_at(store, torrent_client, now)
    if proved_at is None:
        return frozenset()
    return frozenset(read.grabbed_hash.lower() for read, stalled in candidates if proved_at > now - stalled)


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


def _free_bytes(path: str) -> int:
    """Read the free space of the volume *path* is on.

    Args:
        path: A folder on the volume.

    Returns:
        The bytes free.

    Raises:
        OSError: The volume could not be read.
    """
    return disk_space.usage(path).free


def _root_withheld(item: TorrentItem) -> WithheldBecause | None:
    """Say why the download root of an incomplete torrent cannot be read as able to receive it (RS-4 a b).

    A torrent in error is the release's fault only when its root is positively read: its save folder said, and
    the folder it WRITES to while incomplete (the client's stated download path, auditor ruling 2: qBittorrent's
    incomplete folder sits apart from the save folder) present, on a mounted volume
    (:func:`~personalscraper.core.sqlite.is_mounted`: a folder left on the system disk under an unmounted
    volume's path is not one; a root under no volume's path is the system disk's own, always there), with
    more free space than the torrent still has to receive (its size times what is left). A free-space reading
    that raises is no reading. A download path the client does not state is not read here: that grab alone
    stays, said by the pass (``download_path_unknown``).

    Args:
        item: An incomplete torrent as the client reported it.

    Returns:
        ``download_root_unknown``, ``download_root_absent``, ``download_root_unmounted``,
        ``free_space_unreadable`` or ``disk_full``, else ``None``.
    """
    if not item.save_path:
        return "download_root_unknown"
    written = item.download_path
    if not written:
        return None
    if not os.path.isdir(written):
        return "download_root_absent"
    if names_a_volume(written) and not is_mounted(written):
        return "download_root_unmounted"
    try:
        free = _free_bytes(written)
    except Exception as exc:  # noqa: BLE001 — a volume that cannot be read is not read roomy
        log.warning("acquire.reswitch.free_space_unreadable", info_hash=item.hash, error=type(exc).__name__)
        return "free_space_unreadable"
    to_receive = max(0.0, item.size_bytes * (1.0 - item.progress))
    return None if free > to_receive else "disk_full"


def _withheld(incomplete: Collection[TorrentItem]) -> WithheldBecause | None:
    """Say why this pass must switch nothing at all, from the incomplete grabbed torrents it read.

    Args:
        incomplete: The incomplete grabbed torrents the client reported, of this instance.

    Returns:
        The first download root not read able to receive its torrent (:func:`_root_withheld`),
        ``all_broken`` when two or more were read and every one reads broken, else ``None``.
    """
    for item in incomplete:
        root = _root_withheld(item)
        if root is not None:
            return root
    broken = sum(1 for item in incomplete if item.error_code is not None)
    # One broken download alone is no shared cause: it takes the mark rule like any other.
    if every_content_missing(broken, len(incomplete), at_least=_SHARED_CAUSE_MIN):
        return "all_broken"
    return None


def _connection_withheld(torrent_client: _StallClient) -> WithheldBecause | None:
    """Say why the client's network connection forbids judging a stall, ``None`` when it is read up.

    The deadline rule runs only on a POSITIVE reading: qBittorrent's transfer info says ``connected`` or
    ``firewalled``. A lost connection stalls every download alike, and the pass cannot tell that from as
    many dead releases (audit 12 RS-3, ruling B): disconnected, a read that raised, no reading at all or a
    value of another kind switch nothing.

    Args:
        torrent_client: The torrent client; ``connection_status`` is its transfer-info reading.

    Returns:
        ``client_disconnected``, ``connection_unreadable`` or ``connection_unknown``, else ``None``.
    """
    try:
        status = torrent_client.connection_status()
    except Exception as exc:  # noqa: BLE001 — a connection that cannot be read is not read up
        if not OUTAGES.silent(client_name(torrent_client), exc):
            log.warning("acquire.reswitch.connection_unreadable", error=type(exc).__name__)
        return "connection_unreadable"
    OUTAGES.answered(client_name(torrent_client))
    word = status.strip().lower() if isinstance(status, str) else ""
    if word in _CONNECTED:
        return None
    return "client_disconnected" if word == "disconnected" else "connection_unknown"


def _transfer_withheld(torrent_client: _StallClient) -> WithheldBecause | None:
    """Say why the client's transfers forbid judging a stall, ``None`` when it is read transferring (doubt d).

    A client that moves bytes, up or down, for any torrent, has a working network; it still proves nothing about
    the swarm of the downloads that stall, which :func:`_all_stalled` judges. One that transfers nothing, or whose
    rate cannot be read (a read that raised, no rate served, a value of another kind), proves no network and judges
    nothing.

    Args:
        torrent_client: The torrent client; ``transfer_rate`` is its whole-client rate.

    Returns:
        ``client_idle`` or ``transfer_unreadable``, else ``None``.
    """
    try:
        rate = torrent_client.transfer_rate()
    except Exception as exc:  # noqa: BLE001 — a rate that cannot be read is not read transferring
        log.warning("acquire.reswitch.transfer_unreadable", error=type(exc).__name__)
        return "transfer_unreadable"
    if isinstance(rate, bool) or not isinstance(rate, int) or rate < 0:
        return "transfer_unreadable"
    return None if rate > 0 else "client_idle"


def _covered(store: AcquireStore, now: float) -> bool:
    """Say whether the last pass that read the client connected is close enough for the marks to count (R1).

    It only reads: the pass is recorded once its own writes have gone through (round 1 finding 3), so a pass
    that fails on the store is no read pass and the next one still sees the gap.

    Args:
        store: The acquire store (``stall_watch``'s read-pass record).
        now: Current Unix epoch seconds.

    Returns:
        ``False`` when no pass is recorded, the last one is later than now, or more than
        :data:`MAX_PASS_GAP_S` ago: the marks then cover time no pass read.
    """
    last = store.stall_watch.read_pass()
    return last is not None and 0 <= now - last <= MAX_PASS_GAP_S


def _streak_covers(store: AcquireStore, now: float, dead_after_s: float) -> bool:
    """Say whether the client's connection was up for one whole deadline, as its frequent reader saw it (row 732).

    Two passes are hours apart: an outage that began and ended between them stalls a download for a time no
    pass read, and the second pass, reading the client connected and another torrent transferring, would
    replace a lone grab for it. The supervisor reads the connection on its watch cadence
    (:func:`record_client_connection`); a grab is replaced only when every such read found it up for
    *dead_after_s*. Where no frequent reader ever ran (a command run by hand with no supervisor) nothing is
    known of the time between two passes, and the pass judges as it did; so does it when the reader's last
    read is older than the whole deadline and than its own gap (a supervisor stopped since): that reader
    recorded nothing of the time the pass judges, and a read left in the store would otherwise withhold
    every pass run by hand for ever.

    Args:
        store: The acquire store (``stall_watch``'s connected streak).
        now: Current Unix epoch seconds.
        dead_after_s: The hard deadline of a stall.

    Returns:
        ``False`` when a reader recorded the connection within the deadline and its streak is ended,
        stale, or shorter than the deadline.
    """
    streak = store.stall_watch.connection_streak()
    if streak is None:
        return True
    last, since = streak
    gap_s = store.stall_watch.connection_read_gap()
    if now - last > max(dead_after_s, gap_s):
        return True
    if since is None or not 0 <= now - last <= gap_s:
        return False
    return now - since >= dead_after_s


def record_client_connection(
    store: AcquireStore, torrent_client: object, now: float, *, cadence_s: float | None = None
) -> None:
    """Read the client's network connection once and record it, for the reswitch's streak (row 732).

    The supervisor calls it on its watch cadence. A connection that is not read up, whatever the cause,
    ends the streak; a store that cannot be written is logged, and the stale read then withholds the
    next pass by itself.

    Args:
        store: The acquire store (writes ``stall_watch``'s connected streak).
        torrent_client: The torrent client; ``connection_status`` is its transfer-info reading.
        now: Current Unix epoch seconds.
        cadence_s: Seconds between two calls (``watch.poll_interval_s``): two reads of one streak may be a
            few cycles apart, whatever the cadence. ``None`` keeps the default gap.
    """
    up = _connection_withheld(torrent_client) is None  # type: ignore[arg-type]
    moving = up and _transfer_withheld(torrent_client) is None  # type: ignore[arg-type]
    try:
        store.stall_watch.record_connection(int(now), up, connection_read_gap(cadence_s))
        if moving:
            store.stall_watch.record_moved(int(now))
    except Exception as exc:  # noqa: BLE001 — the watch cycle goes on; a stale read withholds by itself
        log.warning("acquire.reswitch.connection_unrecorded", error=type(exc).__name__)


def _restamp(store: AcquireStore, items: Collection[TorrentItem], now: float, *, keep_empty: bool = False) -> None:
    """Date every stall mark now, after a pass that withheld (audit 12 RS-3, ruling D): kept, never pruned.

    The time the pass could not judge is no stall time, and a grab is switched only after a FULL deadline
    without progress counted from the last withheld pass: the end of an outage deletes nothing.

    Args:
        store: The acquire store (writes ``stall_watch``).
        items: The torrents the pass read.
        now: Current Unix epoch seconds.
        keep_empty: Keep the mark of a download that received nothing (the ``client_idle`` and
            ``all_stalled`` withholdings): its stall is dated once, and a proof of the network ends its wait.
    """
    for item in items:
        if keep_empty and is_stalled(item) and _received_nothing(item):
            if _stalled_for_s(store, item, now, None) is None:
                store.stall_watch.mark(item.hash.lower(), int(now), item.progress)
        elif is_stalled(item):
            store.stall_watch.mark(item.hash.lower(), int(now), item.progress)
        else:
            store.stall_watch.clear(item.hash.lower())


def _keeps_files(torrent_client: _StallClient, item: TorrentItem, reading: FilesReading) -> KeptBecause | None:
    """Say why the dead torrent must leave the client without its files, ``None`` when they may go ([d95a32] point 3).

    They stay when a running cross-seed or an open publication keeps them, when the obligation is
    unknown or unreadable (O-3 B: the files leave only on a known fact; an unmet one on an incomplete
    download is known, and goes), or when another entry of the WHOLE client holds any of them (the
    operator's removal's rule). Unsure keeps: a listing that raises, or one that does not hold the torrent
    itself (R2), is a failed listing.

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
    if info_hash not in {entry.hash.lower() for entry in listed}:
        # The torrent the pass has just read is missing from it (R2): an empty or partial answer, not a whole one.
        log.warning("acquire.reswitch.listing_failed", info_hash=info_hash, error="torrent_not_listed")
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


def _close_intent(journal: ReswitchJournal | None, item: TorrentItem, *, unknown: bool) -> None:
    """Close the intent written for the torrent: the act's own row, or the ``unknown:`` row (R3).

    Args:
        journal: The journal the intent was written to.
        item: The torrent whose delete ran.
        unknown: Whether the delete raised: what it destroyed is not known.
    """
    if journal is None or item.content_path is None:
        return
    try:
        journal.close(item.content_path, unknown=unknown)
    except Exception as exc:  # noqa: BLE001 — the intent stays open: it reads as an act stopped in the middle
        log.error("acquire.reswitch.journal_close_failed", info_hash=item.hash, error=str(exc))


def _pass_withheld(
    store: AcquireStore,
    torrent_client: _StallClient,
    by_hash: dict[str, TorrentItem],
    now: float,
    dead_after_s: float = DEFAULT_DEAD_AFTER_S,
) -> WithheldBecause | None:
    """Read what a switch needs positively, and say why this pass must switch nothing, ``None`` when it may judge.

    A download root not read able to receive its torrent (absent, unsaid, unmounted, unreadable or full space)
    or every incomplete grab broken deletes every mark: the time the pass could not judge is no stall time,
    and the clock restarts at the next reading it can trust ([d95a32]-[9b3b65] point A). A connection not
    read up (ruling B) or a client not read transferring (doubt d) KEEPS every mark and dates it now (ruling D).
    When the last pass that read the connection up is unknown or older than :data:`MAX_PASS_GAP_S` (R1), every
    mark is dated now and the pass switches nothing (``pass_gap``). When the client's frequent reader did not see
    its connection up for one whole deadline (:func:`_streak_covers`, row 732), the marks are kept and dated now
    like any connection withholding (``connection_recent``). A pass that reads the connection up and
    withholds is recorded as a read pass after its marks are dated; one that judges is recorded by
    :func:`reswitch_stalled` after its last write.

    Args:
        store: The acquire store (``stall_watch``).
        torrent_client: The torrent client.
        by_hash: The grabbed torrents the client reported, of this instance, by lower-case hash.
        now: Current Unix epoch seconds.
        dead_after_s: The hard deadline of a stall, which the connected streak must cover.

    Returns:
        The reason, logged, or ``None``.
    """
    incomplete = [item for item in by_hash.values() if item.progress < 1.0]
    withheld = _withheld(incomplete)
    if withheld is not None:
        store.stall_watch.prune(())
    else:
        connection = _connection_withheld(torrent_client)
        withheld = connection
        if withheld is None and not _covered(store, now):
            # The first pass after a silence longer than the cadence allows (R1): the marks' age is not stall time,
            # and the pass switches nothing, a single-reading dead swarm included.
            withheld = "pass_gap"
            store.stall_watch.restamp_all(int(now))
        if withheld is None and not _streak_covers(store, now, dead_after_s):
            withheld = "connection_recent"
        withheld = withheld or _transfer_withheld(torrent_client)
        if withheld is not None:
            _restamp(store, by_hash.values(), now, keep_empty=withheld in _LIFTED_BY_PROOF)
            if connection is None:
                # Read connected, its marks dated: the next pass counts from here (recorded last, finding 3).
                store.stall_watch.record_read_pass(int(now))
    if withheld is not None:
        log.warning("acquire.reswitch.withheld", reason=withheld, count=len(by_hash))
    return withheld


#: The triage's answers that say a torrent is marked kept for seeding.
_KEPT_MARKS = frozenset({"seed_pure", "seed_only", "ratio"})


def _read_grabs(
    store: AcquireStore,
    grabbed: Collection[WantedItem],
    by_hash: dict[str, TorrentItem],
    now: float,
    dead_after_s: float,
    dead_swarm_min_age_s: float,
) -> list[_Reading]:
    """Read every grabbed row against its live torrent and its stall mark, writing nothing.

    Args:
        store: The acquire store (reads ``stall_watch``).
        grabbed: The grabbed wanted rows.
        by_hash: The grabbed torrents the client reported, of this instance, by lower-case hash.
        now: Current Unix epoch seconds.
        dead_after_s: The hard deadline of a stall.
        dead_swarm_min_age_s: The age from which a confirmed 0 seeds counts as a dead swarm.

    Returns:
        One reading per grabbed row whose torrent the client reported.
    """
    readings: list[_Reading] = []
    for row in grabbed:
        item = by_hash.get(row.grabbed_hash.lower()) if row.grabbed_hash else None
        # Absence is the reconciliation's job (requeue_missing), not ours: a vanished torrent is not a stall.
        if item is None or row.id is None or row.grabbed_hash is None:
            continue
        fallback_ts = row.last_search_at or row.enqueued_at
        stalled_for = _stalled_for_s(store, item, now, fallback_ts)
        verdict, dead_reason = classify_stall_reason(
            item,
            _grabbed_age_s(item, fallback_ts, now),
            dead_after_s=dead_after_s,
            dead_swarm_min_age_s=dead_swarm_min_age_s,
            stalled_for_s=stalled_for,
        )
        readings.append(_Reading(row.id, row.media_ref, row.grabbed_hash, item, verdict, dead_reason, stalled_for))
    return readings


def _all_stalled(readings: Collection[_Reading]) -> bool:
    """Say whether two incomplete grabs or more are every one judged dead in this pass (row 16, wave 2 of production).

    A client that uploads proves nothing about the swarm of the downloads that stall: what proves it is another
    incomplete grab that still progresses. Two confirmed dead swarms alone are one tracker answering 0 complete
    copies for everything, a shared cause: switching would burn every grab's hash and the next release's too. The
    count is of the verdicts, not of the switches: a dead grab left for an unknown size or download path counts.

    Args:
        readings: The pass's readings.

    Returns:
        ``True`` when at least :data:`_SHARED_CAUSE_MIN` grabs are incomplete and every one is ``STALLED_DEAD``.
    """
    incomplete = [read for read in readings if read.item.progress < 1.0]
    return len(incomplete) >= _SHARED_CAUSE_MIN and all(
        read.verdict is StallVerdict.STALLED_DEAD for read in incomplete
    )


def _try_read_grabs(
    store: AcquireStore,
    grabbed: Collection[WantedItem],
    by_hash: dict[str, TorrentItem],
    now: float,
    dead_after_s: float,
    dead_swarm_min_age_s: float,
) -> list[_Reading] | None:
    """Read the grabs ahead of the pass's guards, so a withholding can say which downloads it holds back (row 954).

    Pure reading, and ahead of any write of the pass: the verdicts are those the guards would judge, before a
    withholding dates the marks again. A read that raises changes nothing of the pass: the caller reads again
    where the pass needs it, and the pass decides as it always did.

    Args:
        store: The acquire store (reads ``stall_watch``).
        grabbed: The grabbed wanted rows.
        by_hash: The grabbed torrents the client reported, of this instance, by lower-case hash.
        now: Current Unix epoch seconds.
        dead_after_s: The hard deadline of a stall.
        dead_swarm_min_age_s: The age from which a confirmed 0 seeds counts as a dead swarm.

    Returns:
        The readings, or ``None`` when they could not be read.
    """
    try:
        return _read_grabs(store, grabbed, by_hash, now, dead_after_s, dead_swarm_min_age_s)
    except Exception as exc:  # noqa: BLE001 — only the record is lost; the pass reads again and decides
        log.warning("acquire.reswitch.withheld_unread", error_class=type(exc).__name__)
        return None


def _record_withheld(
    store: AcquireStore,
    readings: Collection[_Reading] | None,
    reason: WithheldBecause | None,
    now: float,
    left: Mapping[str, str] | None = None,
) -> None:
    """Settle which downloads the reswitch holds the replacement of back, after the pass's decision (row 954).

    Written AFTER the decision and changing nothing of it: a store that raises is logged, never raised. A pass
    that read nothing of the grabs (``readings`` ``None``) leaves the record as it was. Else every download read
    stalled or broken (a complete one reads healthy) stands, with its progress: a row of the record stays while
    its download stands with no progress beyond what it had, and leaves otherwise. A download no longer grabbed
    (switched, or its row requeued) does not stand. Under a withholding the verdicts are those read BEFORE it
    dated the marks again, and the downloads judged dead among them are recorded.

    Args:
        store: The acquire store (writes ``reswitch_withheld``).
        readings: The pass's readings, ``None`` when they could not be read.
        reason: The pass's ``withheld`` code, ``None`` when it held nothing back.
        now: Current Unix epoch seconds.
        left: Lower-case hash → ``size_unknown`` or ``download_path_unknown``, for each download a pass that
            judged left in place though dead: said where the screens read it, like a withholding (rows 994-998).
    """
    if readings is None:
        return
    try:
        grabbed = {row.grabbed_hash.lower() for row in store.wanted.list_grabbed() if row.grabbed_hash}
        standing = {
            read.grabbed_hash.lower(): read.item.progress
            for read in readings
            if read.grabbed_hash.lower() in grabbed and read.verdict is not StallVerdict.HEALTHY
        }
        dead = {read.grabbed_hash.lower() for read in readings if read.verdict is StallVerdict.STALLED_DEAD}
        store.stall_watch.settle_withheld(reason, standing, dead, int(now), left)
    except Exception as exc:  # noqa: BLE001 — the record is advisory: the pass's outcome stands
        log.warning("acquire.reswitch.withheld_unrecorded", error_class=type(exc).__name__)


def _room_unread(item: TorrentItem) -> Literal["download_path_unknown", "size_unknown"] | None:
    """Say why the room an incomplete dead torrent needs cannot be read, ``None`` when it can.

    Args:
        item: A torrent judged dead.

    Returns:
        ``download_path_unknown`` when the client does not state the folder it writes to (auditor ruling 2),
        ``size_unknown`` when it does not say its size (round 1 finding 2), else ``None``.
    """
    if item.progress < 1.0 and not item.download_path:
        return "download_path_unknown"
    if item.progress < 1.0 and item.size_bytes <= 0:
        return "size_unknown"
    return None


def _write_marks(store: AcquireStore, readings: Collection[_Reading], now: float) -> list[_Reading]:
    """Write every stall mark of the pass BEFORE its first switch (row 19, wave 2 of production).

    A healthy reading clears its mark; the first stalled reading of a stall (or one with progress since), dead or
    not, writes a fresh mark; a dead reading keeps its mark through the pass, as production does: a grab the pass
    does not switch (the pass stopped, or its requeue refused) keeps its stall clock. The mark of a grab switched
    in this pass goes at a later pass, by the prune before any switch, once its hash is no longer a grabbed row.

    Args:
        store: The acquire store (writes ``stall_watch``).
        readings: The pass's readings.
        now: Current Unix epoch seconds.

    Returns:
        The readings judged ``STALLED_DEAD``, in their order.

    Raises:
        Exception: A mark that could not be written; the caller then switches nothing.
    """
    dead: list[_Reading] = []
    for read in readings:
        info_hash = read.grabbed_hash.lower()
        if read.verdict is StallVerdict.HEALTHY:
            store.stall_watch.clear(info_hash)
        else:
            if read.stalled_for is None:
                # The first reading of this stall (or progress since the last): it starts now, a dead swarm read
                # once included (production writes every fresh stall's mark).
                store.stall_watch.mark(info_hash, int(now), read.item.progress)
            if read.verdict is StallVerdict.STALLED_DEAD:
                dead.append(read)
    return dead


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
    files_reading: Callable[[TorrentItem], FilesReading] | None = None,
    other_release: Callable[[int, str, str], bool | None] | None = None,
    seed_hold: Callable[[TorrentItem], SeedHold | None] | None = None,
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
            the ``unknown:`` row after it. ``None``, or a journal that does not answer, keeps the files:
            nothing is removed untraced.
        files_reading: Reads what the files of a dead grab owe, under the delete permit's own economies
            and tracker resolver (:meth:`DeleteAuthority.files_reading`). ``None`` (no authority wired)
            reads the store with no tracker's rules known: nothing is then read free, so only a known
            unmet obligation lets the files go.
        other_release: Says, for a wanted row, its dead hash and its torrent's name, whether another release
            is offered; ``None`` when the search did not conclude. ``None`` for the argument asks nothing.
        seed_hold: Says why a dead download that received data must stay in the client
            (:meth:`DeleteAuthority.seed_hold`). ``None`` (no authority wired) knows no tracker's rules:
            every such download stays, ``rules_unknown``.

    Returns:
        A :class:`ReswitchSummary` with the checked / reswitched counts, why the pass switched nothing
        when it withheld, and why the files of each switch were kept.
    """
    grabbed = store.wanted.list_grabbed()
    hashes = {row.grabbed_hash.lower() for row in grabbed if row.grabbed_hash}
    if not hashes:
        # No grabbed hash left: every mark is stale, and no download is held back.
        store.stall_watch.prune(())
        _record_withheld(store, (), None, now)
        return ReswitchSummary()

    try:
        own, _foreign = lookup_scoped(torrent_client, hashes, scope)
        # Row 855: a torrent MARKED kept for seeding (the triage's ``seed_pure`` unscoped, ``seed_only``
        # under a scope) is no download to replace. Read dead, it was deleted with its files and its row
        # requeued like any other, against the mark. It is left as an absent one is: the pass reads nothing
        # of it. A torrent of the scope's category that lacks the instance tags is still read: the stored
        # hash says it is this instance's grab.
        by_hash = {t.hash.lower(): t for t in own if triage_skip_reason(t, scope) not in _KEPT_MARKS}
    except Exception as exc:  # noqa: BLE001 — fail-soft: an unreachable client is not our error
        # Nothing was read, and the time no pass read is no stall time (R1): every mark is dated now, none
        # deleted. The pass says why it switched nothing.
        log.warning("acquire.reswitch.client_unavailable", error=str(exc))
        store.stall_watch.restamp_all(int(now))
        return ReswitchSummary(withheld="client_unavailable")
    early: list[_Reading] | None = None
    # ``None``: every dead download is judged. Else the proved ones alone, and why the others are held back.
    only: frozenset[str] | None = None
    lifted: WithheldBecause | None = None
    try:
        store.stall_watch.prune(hashes)
        # Nothing incomplete, nothing to judge (doubt e): the marks of the complete ones are cleared below.
        judged = any(item.progress < 1.0 for item in by_hash.values())
        # The verdicts, read before any withholding dates the marks again: they say which downloads it holds back.
        early = _try_read_grabs(store, grabbed, by_hash, now, dead_after_s, dead_swarm_min_age_s) if judged else None
        if judged:
            withheld = _pass_withheld(store, torrent_client, by_hash, now, dead_after_s)
            if withheld == "client_idle":
                proved = _proved_dead(store, torrent_client, early, now, dead_after_s)
                if proved:
                    only, lifted, withheld = proved, withheld, None
            if withheld is not None:
                _record_withheld(store, early, withheld, now)
                return ReswitchSummary(checked=len(by_hash), withheld=withheld)
        # Read every grab first: the guards below judge the whole pass, and nothing is written before they have.
        readings = (
            early
            if early is not None
            else _read_grabs(store, grabbed, by_hash, now, dead_after_s, dead_swarm_min_age_s)
        )
        if only is None and _all_stalled(readings):
            proved = _proved_dead(store, torrent_client, readings, now, dead_after_s)
            if proved:
                only, lifted = proved, "all_stalled"
                _restamp(store, by_hash.values(), now, keep_empty=True)
        if only is None and _all_stalled(readings):
            # Every incomplete grab judged dead together: the marks are kept and dated now (ruling D), as the
            # connection's withholding does; the client was read connected, so this is a read pass.
            _restamp(store, by_hash.values(), now, keep_empty=True)
            store.stall_watch.record_read_pass(int(now))
            log.warning("acquire.reswitch.withheld", reason="all_stalled", count=len(by_hash))
            _record_withheld(store, readings, "all_stalled", now)
            return ReswitchSummary(checked=len(readings), withheld="all_stalled")
        dead = _write_marks(store, readings, now)
    except Exception as exc:  # noqa: BLE001 — a mark that cannot be read or written is no reading: switch nothing
        log.warning("acquire.reswitch.marks_unreadable", error_class=type(exc).__name__, error=str(exc))
        _record_withheld(store, early, "marks_unreadable", now)
        return ReswitchSummary(checked=len(by_hash), withheld="marks_unreadable")

    reswitched = 0
    kept: list[KeptBecause] = []
    delete_raised: list[tuple[str, str]] = []
    size_unknown: list[str] = []
    download_path_unknown: list[str] = []
    # The dead downloads this pass leaves in place, each with its own cause, for the screens (rows 994-998).
    left: dict[str, str] = {}
    # A switch that raised stops the pass: what it did is said, and the pass is no read pass (round 2 finding 1).
    failed = False
    stopped: tuple[str, str, StoppedWhere] | None = None
    no_other: list[str] = []
    unanswered: list[str] = []
    owed: list[str] = []
    unruled: list[str] = []
    switched_rows: list[int] = []
    switched: list[SwitchedDownload] = []
    for read in dead:
        item, info_hash = read.item, read.grabbed_hash.lower()
        if only is not None and info_hash not in only:
            left[info_hash] = str(lifted)
            continue
        unread = _room_unread(item)
        if unread == "download_path_unknown":
            # The volume an incomplete torrent writes to is its stated download path (auditor ruling 2): one the
            # client does not state is no reading. This grab stays, said; the others are judged.
            log.info("acquire.reswitch.download_path_unknown", info_hash=info_hash)
            download_path_unknown.append(item.name)
            left[info_hash] = "download_path_unknown"
            continue
        if unread == "size_unknown":
            # A size the client does not say is no reading of room on the disk (round 1 finding 2): this grab
            # stays, said; the others are judged, so a magnet without metadata never holds every switch.
            log.info("acquire.reswitch.size_unknown", info_hash=info_hash)
            size_unknown.append(item.name)
            left[info_hash] = "size_unknown"
            continue

        if item.progress > 0 or item.downloaded_bytes:
            hold = "rules_unknown" if seed_hold is None else seed_hold(item)
            if hold is not None:
                log.info("acquire.reswitch.kept_for_seeding", info_hash=info_hash, reason=hold)
                (owed if hold == "seeding_owed" else unruled).append(item.name)
                left[info_hash] = hold
                continue

        if other_release is not None:
            try:
                offered = other_release(read.wanted_id, info_hash, item.name)
            except Exception as exc:  # noqa: BLE001 — a search that raises has not concluded: the torrent stays
                log.warning("acquire.reswitch.search_failed", info_hash=info_hash, error=type(exc).__name__)
                offered = None
            if offered is not True:
                cause = "no_other_release" if offered is False else "search_unanswered"
                log.info("acquire.reswitch.kept_without_replacement", info_hash=info_hash, reason=cause)
                (no_other if offered is False else unanswered).append(item.name)
                left[info_hash] = cause
                continue

        try:
            # The obligation and the listing are read BEFORE anything is written (R4): one that raises leaves the
            # row grabbed, its hash unburnt, the torrent in the client.
            # Judged with the delete permit's own rules: a stamped row whose rules are not written reads
            # UNKNOWN, never FREE, and keeps the files (said ``obligation_unknown``).
            reading = (
                files_reading(item)
                if files_reading is not None
                else obligation_state(store, info_hash, added_on=item.added_on, rule_unknown=True, economies={})
            )
            kept_because = _keeps_files(torrent_client, item, reading)
            # Atomic append-hash + requeue before the delete — a delete failure afterwards can
            # never leave the hash unrecorded (which would loop back onto it). The
            # clock is reset (enqueued_at = now) so the cutoff does not abandon the
            # reswitched item before it can be re-grabbed (review L1).
            if not store.wanted.requeue_for_reswitch(read.wanted_id, read.grabbed_hash, int(now)):
                continue
        except Exception as exc:  # noqa: BLE001 — the switches done keep their trace; this one and the rest wait
            log.warning(
                "acquire.reswitch.switch_failed", info_hash=info_hash, error_class=type(exc).__name__, error=str(exc)
            )
            failed = True
            stopped = (item.name, type(exc).__name__, "before_switch")
            break
        # The row is requeued and its hash burnt: from here the switch is done, and it is said whatever follows.
        try:
            store.wanted.record_grab_failure(read.wanted_id, DOWNLOAD_SWITCHED, int(now))
            # The intent is written BEFORE the act; what could not be traced keeps the files.
            kept_because = kept_because or _trace_intent(journal, item)
            if kept_because is not None:
                log.info("acquire.reswitch.files_kept", info_hash=read.grabbed_hash, reason=kept_because)
                kept.append(kept_because)
            unknown = False
            try:
                torrent_client.delete(read.grabbed_hash, delete_files=kept_because is None)
            except Exception as exc:  # noqa: BLE001 — the requeue already happened; the outcome is said, not guessed
                # The client may have acted before it raised (R3): what was destroyed is not known, and the pass
                # says so.
                unknown = True
                delete_raised.append((item.name, type(exc).__name__))
                log.warning(
                    "acquire.reswitch.delete_failed",
                    info_hash=read.grabbed_hash,
                    error=str(exc),
                )
            else:
                # The application removed it: settled at the gesture, as the operator's removal is, never
                # left to the sweep, which would say « gone from the client » ([d95a32] point 10, corrected).
                tracker = reading.obligation.source_tracker if reading.obligation is not None else None
                release_entry(info_hash, tracker, store=store, event_bus=event_bus, clock=lambda: now)
            if kept_because is None:
                _close_intent(journal, item, unknown=unknown)
        except Exception as exc:  # noqa: BLE001 — this switch is done and said below; the rest of the pass waits
            log.warning(
                "acquire.reswitch.switch_failed", info_hash=info_hash, error_class=type(exc).__name__, error=str(exc)
            )
            failed = True
            stopped = (item.name, type(exc).__name__, "after_switch")
        reason = read.reason or "deadline"  # a STALLED_DEAD verdict always names its rule
        event_bus.emit(GrabReswitched(media_ref=read.media_ref, old_hash=read.grabbed_hash, reason=reason))
        reswitched += 1
        switched_rows.append(read.wanted_id)
        switched.append(SwitchedDownload(read.wanted_id, info_hash, item.name))
        log.info(
            "acquire.reswitch.switched",
            wanted_id=read.wanted_id,
            old_hash=read.grabbed_hash,
            reason=reason,
        )
        if failed:
            break

    if judged and not failed:
        try:
            # Every read and write of a pass that read the client connected went through: it is a read pass (R1).
            store.stall_watch.record_read_pass(int(now))
        except Exception as exc:  # noqa: BLE001 — unrecorded, the next pass reads a gap and switches nothing
            log.warning("acquire.reswitch.read_pass_unrecorded", error=type(exc).__name__)
    # The pass held nothing back: a download read moving, complete, switched or gone leaves the record (row 954).
    _record_withheld(store, readings, None, now, left)
    return ReswitchSummary(
        checked=len(readings),
        reswitched=reswitched,
        kept=tuple(kept),
        delete_raised=tuple(delete_raised),
        size_unknown=tuple(size_unknown),
        download_path_unknown=tuple(download_path_unknown),
        stopped=stopped,
        no_other_release=tuple(no_other),
        search_unanswered=tuple(unanswered),
        seeding_owed=tuple(owed),
        rules_unknown=tuple(unruled),
        switched_rows=tuple(switched_rows),
        switched=tuple(switched),
    )


#: The causes a held-back download is looked at again for as soon as a proof comes, without waiting.
_RETRIED_ON_PROOF = frozenset({"client_idle", "all_stalled"})


def reswitch_due(
    store: AcquireStore,
    torrent_client: _StallClient,
    now: float,
    *,
    scope: ClientScope | None,
    dead_after_s: float = DEFAULT_DEAD_AFTER_S,
) -> bool:
    """Say whether a grab pass asked NOW would date the stall of an empty download, or switch one.

    The scheduled passes are twelve hours apart; the supervisor's frequent reader asks this, so a download
    that received nothing is switched once its deadline and a proof of the network are there. It is asked at
    most every :data:`ASK_EVERY_S`. A download held back for another cause than the missing proof (no other
    release, a disk…) asks again only one deadline after that cause was last read. It decides nothing: the
    pass judges everything again.

    Args:
        store: The acquire store (writes when it last asked).
        torrent_client: The torrent client.
        now: Current Unix epoch seconds.
        scope: What this instance owns in a shared client, or ``None``.
        dead_after_s: The hard deadline of a stall.

    Returns:
        ``True`` when a pass is to be asked; the ask is then recorded.
    """
    asked_at = store.stall_watch.asked_at()
    if asked_at is not None and 0 <= now - asked_at < ASK_EVERY_S:
        return False
    rows = {row.grabbed_hash.lower(): row for row in store.wanted.list_grabbed() if row.grabbed_hash}
    if not rows:
        return False
    own, _foreign = lookup_scoped(torrent_client, set(rows), scope)
    held = store.stall_watch.withheld(list(rows))
    proved_at: float | None = None
    proof_read = False
    for item in own:
        info_hash = item.hash.lower()
        if triage_skip_reason(item, scope) in _KEPT_MARKS or not (is_stalled(item) and _received_nothing(item)):
            continue
        record = held.get(info_hash)
        if record is not None and record.reason not in _RETRIED_ON_PROOF and now - record.read_at < dead_after_s:
            continue
        row = rows[info_hash]
        stalled_for = _stalled_for_s(store, item, now, row.last_search_at or row.enqueued_at)
        if stalled_for is not None:
            if stalled_for <= dead_after_s:
                continue
            if not proof_read:
                proved_at, proof_read = _network_proved_at(store, torrent_client, now), True
            if proved_at is None or proved_at <= now - stalled_for:
                continue
        store.stall_watch.record_asked(int(now))
        return True
    return False
