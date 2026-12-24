"""Stall classification for grabbed torrents (reswitch #342).

A followed item can be *grabbed* (a release sent to the torrent client) yet never
progress — the swarm is unreachable (tracker announces seeds that never connect),
the magnet's metadata never resolves, or the payload broke on disk. Such an item
is a silent lie: the acquisition card says « en cours » while nothing moves
(product-intent §2). The auto-reswitch reacts to it, but only after a pure,
testable verdict about *why* a download is stuck — this module is that verdict.

``classify_stall`` maps a :class:`TorrentItem` (+ how long ago it was grabbed, + how
long it has been seen stalled with no progress) to one of three verdicts:

  * ``HEALTHY`` — progressing or in a non-stalled state; leave it alone.
  * ``STALLED_RECOVERABLE`` — stalled, but not seen stalled long enough, and the swarm
    is alive or unknown; give it more time, do not switch yet.
  * ``STALLED_DEAD`` — broken at two readings with no progress between them, stalled
    with no progress for longer than the hard deadline, or a provably dead swarm
    (0 connected seeds, 0 % progress, old enough for the 0 to be believed); switch
    to another release now.

The age since the grab says nothing of a stall (audit A2): a download that ran for
three hours and stalls at this reading has stalled for no time at all. How long the
stall lasted comes from the first reading that saw it, kept by the caller
(``stall_watch``); one reading never switches but on a dead swarm.
"""

from __future__ import annotations

from enum import Enum
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from personalscraper.api.torrent._base import TorrentItem


class StallVerdict(str, Enum):
    """Why (or whether) a grabbed torrent is stuck.

    Attributes:
        HEALTHY: Progressing, or in a non-stalled client state.
        STALLED_RECOVERABLE: Stalled, not long enough / swarm alive-or-unknown — wait.
        STALLED_DEAD: Broken twice, stalled past the hard deadline, or a dead swarm — reswitch.
    """

    HEALTHY = "healthy"
    STALLED_RECOVERABLE = "stalled_recoverable"
    STALLED_DEAD = "stalled_dead"


# qBittorrent download-family states that are NOT making progress: a genuinely
# stalled download (peers list empty) and a magnet whose metadata never resolves.
# Everything else in the download/seed families is either progressing or seeding.
_STALLED_STATES = frozenset({"stalleddl", "metadl"})


#: Minimum age (seconds since the grab) before a tracker's confirmed ``complete=0``
#: counts as a dead swarm. A fresh upload whose uploader has not announced yet is
#: answered 0 by a tracker that is right: the swarm is not dead, it is not born.
#: Before this age the torrent waits, whatever the tracker says, until the hard
#: deadline (row 452; the #342 design « a confirmed 0 switches early » stands,
#: from this age on).
DEAD_SWARM_MIN_AGE_S = 10 * 60


#: Why a torrent was declared dead (machine-stable token, carried by ``GrabReswitched``).
type DeadReason = Literal["broken", "deadline", "dead_swarm"]


def is_stalled(item: TorrentItem) -> bool:
    """Say whether an incomplete torrent reads stalled or broken: no transfer, whatever the cause.

    Args:
        item: The torrent as read from the client.

    Returns:
        ``True`` when it is not complete and is broken, or in a stalled client state.
    """
    return item.progress < 1.0 and (item.error_code is not None or item.state.strip().lower() in _STALLED_STATES)


def classify_stall(
    item: TorrentItem,
    grabbed_age_s: float,
    *,
    dead_after_s: float,
    dead_swarm_min_age_s: float = DEAD_SWARM_MIN_AGE_S,
    stalled_for_s: float | None = None,
) -> StallVerdict:
    """Classify why a grabbed torrent is (not) stuck (:func:`classify_stall_reason`, the verdict alone).

    Args:
        item: The torrent as read from the client.
        grabbed_age_s: Seconds since the release was grabbed.
        dead_after_s: The hard deadline in seconds.
        dead_swarm_min_age_s: The age from which a confirmed 0 seeds counts as a dead swarm.
        stalled_for_s: Seconds since an earlier reading first saw this torrent stalled or broken.

    Returns:
        The :class:`StallVerdict`.
    """
    return classify_stall_reason(
        item,
        grabbed_age_s,
        dead_after_s=dead_after_s,
        dead_swarm_min_age_s=dead_swarm_min_age_s,
        stalled_for_s=stalled_for_s,
    )[0]


def classify_stall_reason(
    item: TorrentItem,
    grabbed_age_s: float,
    *,
    dead_after_s: float,
    dead_swarm_min_age_s: float = DEAD_SWARM_MIN_AGE_S,
    stalled_for_s: float | None = None,
) -> tuple[StallVerdict, DeadReason | None]:
    """Classify why a grabbed torrent is (not) stuck, and by which rule it is dead.

    Args:
        item: The torrent as read from the client. ``item.error_code`` marks a
            broken torrent (qBittorrent ``error`` / ``missingFiles``);
            ``item.progress`` is 0.0–1.0; ``item.swarm_seeds`` is the tracker's
            complete-copies count (``0`` = dead swarm, ``None`` = unknown).
        grabbed_age_s: Seconds since the release was grabbed. Used only for the
            dead swarm's minimum age, never for the deadline.
        dead_after_s: The hard deadline in seconds. A torrent seen stalled or broken
            with no progress for longer than this is ``STALLED_DEAD`` regardless of
            swarm knowledge.
        dead_swarm_min_age_s: The age from which a confirmed 0 seeds counts as a
            dead swarm. A younger torrent waits: its tracker may answer 0 only
            because the uploader has not announced yet.
        stalled_for_s: Seconds since an earlier reading first saw this torrent
            stalled or broken, with no progress gained since; ``None`` when no
            earlier reading did (this reading is the first).

    Returns:
        The :class:`StallVerdict`, and for ``STALLED_DEAD`` the rule that decided it (one derivation: the
        reason is never re-read from the torrent afterwards), else ``None``.
    """
    # A torrent the client reads complete has nothing left to download: it is HEALTHY whatever its state. A
    # stalledDL or metaDL reading of a complete torrent is no stall, and the reswitch deletes files (F1).
    if item.progress >= 1.0:
        return StallVerdict.HEALTHY, None

    # A broken torrent (data vanished, tracker error) takes the stalled torrent's
    # guard: it is switched only once an earlier reading saw it stalled or broken
    # with no progress since, longer than the deadline ago. One reading, or two
    # close together, can be a transient state (a download root unmounted for a
    # while reads missingFiles on every incomplete torrent; the reswitch also
    # withholds every switch when all of them read broken). A 100 %-done torrent is never
    # switched: it is the pipeline's / reconciliation's business and may be seeding
    # under a min-seed obligation; the reswitch deletes files, so it must never
    # discard a complete download over a transient error state (review M2). A
    # complete-but-errored torrent falls through to the state check below →
    # HEALTHY (left alone).
    if item.error_code is not None and item.progress < 1.0:
        if stalled_for_s is not None and stalled_for_s > dead_after_s:
            return StallVerdict.STALLED_DEAD, "broken"
        return StallVerdict.STALLED_RECOVERABLE, None

    state = item.state.strip().lower()
    if state not in _STALLED_STATES:
        return StallVerdict.HEALTHY, None

    # Stalled with no progress for longer than the hard deadline → dead even if the
    # swarm is unknown.
    if stalled_for_s is not None and stalled_for_s > dead_after_s:
        return StallVerdict.STALLED_DEAD, "deadline"

    # Never started AND a provably dead swarm (0 known seeds) → dead now; there is
    # nothing to wait for. ``swarm_seeds is None`` (unknown) does NOT qualify —
    # only a confirmed 0 switches early, and only once the torrent is old enough
    # for the 0 to be more than a fresh upload not announced yet.
    if item.progress == 0.0 and item.swarm_seeds == 0 and grabbed_age_s >= dead_swarm_min_age_s:
        return StallVerdict.STALLED_DEAD, "dead_swarm"

    # Not stalled long enough, and the swarm is alive or unknown → give it more time.
    return StallVerdict.STALLED_RECOVERABLE, None
