"""The tunnel and what it is made of (K4b, DESIGN § 2.2, § 2.5, § 2.6, § 2.8).

A tunnel is one RELEASE — a torrent, or a folder dropped in the staging by hand — carried from its
completion to its Plex match. Its id is opaque: the wire key of its journey and its closure (ruling
O-1 A). The closed sets here are the ones ``013_tunnels.sql`` CHECKs. Times are epoch seconds.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import NewType

__all__ = [
    "BlockDetails",
    "BlockReason",
    "ClosureReason",
    "FiledRelease",
    "FilingUnit",
    "LiftedBlock",
    "Resumes",
    "Rung",
    "RungEntry",
    "RungState",
    "Tunnel",
    "TunnelId",
    "TunnelKind",
    "TunnelState",
]

#: A tunnel's opaque id, the wire key of its journey and closure (O-1 A).
TunnelId = NewType("TunnelId", str)

#: What a block names beside its reason (BK1): the tracker and its threshold, the provider, a size.
type BlockDetails = dict[str, str | int | float | None]


class Rung(StrEnum):
    """The engine's steps a tunnel climbs, in the order it runs them."""

    INGEST = "ingest"
    SORT = "sort"
    CLEAN = "clean"
    SCRAPE = "scrape"
    CLEANUP = "cleanup"
    ENFORCE = "enforce"
    VERIFY = "verify"
    TRAILERS = "trailers"
    DISPATCH = "dispatch"
    PLEX = "plex"


class TunnelState(StrEnum):
    """Where a tunnel stands: waiting its turn, running, blocked, or ended one way or the other."""

    QUEUED = "queued"
    RUNNING = "running"
    BLOCKED = "blocked"
    CLOSED = "closed"
    DONE = "done"


class TunnelKind(StrEnum):
    """What a release carries, as the wanted row names it."""

    MOVIE = "movie"
    EPISODE = "episode"
    SEASON = "season"


class Resumes(StrEnum):
    """How a block ends: on its own once its cause lifts, or by a person's hand."""

    AUTO = "auto"
    HAND = "hand"


class BlockReason(StrEnum):
    """Why a tunnel is blocked (DESIGN § 2.5), the contract's ``JourneyStage.reason``.

    The first eight are external causes a probe can see lift; the last three wait on a judgement.
    """

    RATIO_BELOW_THRESHOLD = "ratio_below_threshold"
    INSUFFICIENT_SPACE = "insufficient_space"
    CONTENT_MISSING = "content_missing"
    LIBRARY_FULL = "library_full"
    TRACKER_UNREACHABLE = "tracker_unreachable"
    PROVIDER_UNREACHABLE = "provider_unreachable"
    PLEX_UNREACHABLE = "plex_unreachable"
    CLIENT_UNREACHABLE = "client_unreachable"
    IDENTITY_PENDING = "identity_pending"
    PLEX_MATCH = "plex_match"
    STEP_ERROR = "step_error"


class ClosureReason(StrEnum):
    """Why a tunnel closed without filing (DESIGN § 2.6, § 2.8)."""

    TORRENT_REMOVED = "torrent_removed"
    FILES_ABSENT = "files_absent"
    SUPERSEDED = "superseded"


class RungState(StrEnum):
    """How a tunnel's stay on one rung went."""

    RUNNING = "running"
    DONE = "done"
    BLOCKED = "blocked"


@dataclass(frozen=True, slots=True)
class RungEntry:
    """One stay of a tunnel on one rung: the journey's times (SR4).

    Attributes:
        rung: The rung.
        state: How the stay went, or ``running`` while it lasts.
        entered_at: When the tunnel entered it.
        left_at: When it left it; ``None`` while it is there.
    """

    rung: Rung
    state: RungState
    entered_at: int
    left_at: int | None = None


@dataclass(frozen=True, slots=True)
class LiftedBlock:
    """A block the tunnel was resumed from (BK2's trace).

    Attributes:
        rung: The rung it was blocked on.
        reason: Why.
        details: What the block named beside its reason.
        blocked_at: When it was blocked.
        resumed_at: When it was resumed.
    """

    rung: Rung
    reason: BlockReason
    details: BlockDetails
    blocked_at: int
    resumed_at: int


@dataclass(slots=True)
class Tunnel:
    """One release's way from its completion to its Plex match (DESIGN § 2.2).

    Attributes:
        id: The opaque id.
        created_at: When the tunnel was opened.
        updated_at: When it last moved.
        info_hash: Its torrent's hash; ``None`` for a folder dropped in the staging by hand.
        wanted_id: The acquisition's wanted row; ``None`` for a direct add.
        followed_id: The follow it belongs to, if any.
        media_key: K3's ``AcquisitionKey`` wire form; ``None`` until identified.
        kind: What the release carries; ``None`` until known.
        season: The season it carries, if any.
        episode: The episode it carries, if any.
        release_name: The release's name.
        chosen_at: The release's choice date (DESIGN § 2.8).
        staging_path: Its folder in the staging.
        rung: The rung it is on; ``None`` before the first.
        state: Where it stands.
        block_reason: Why it is blocked, while it is.
        resumes: How that block ends.
        blocked_since: When it was blocked.
        block_details: What the block names beside its reason.
        failed_step: The step whose error blocked it (``step_error``).
        closure_reason: Why it closed.
        closed_at: When it closed.
        closure_winner: The release line in place when it closed ``superseded``.
        rungs: Every stay on a rung, oldest first.
        blocks: Every block it was resumed from, oldest first.
    """

    id: TunnelId
    created_at: int
    updated_at: int
    info_hash: str | None = None
    wanted_id: int | None = None
    followed_id: int | None = None
    media_key: str | None = None
    kind: TunnelKind | None = None
    season: int | None = None
    episode: int | None = None
    release_name: str | None = None
    chosen_at: int | None = None
    staging_path: str | None = None
    rung: Rung | None = None
    state: TunnelState = TunnelState.QUEUED
    block_reason: BlockReason | None = None
    resumes: Resumes | None = None
    blocked_since: int | None = None
    block_details: BlockDetails = field(default_factory=dict)
    failed_step: Rung | None = None
    closure_reason: ClosureReason | None = None
    closed_at: int | None = None
    closure_winner: str | None = None
    rungs: list[RungEntry] = field(default_factory=list)
    blocks: list[LiftedBlock] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class FilingUnit:
    """What one filing places: a film, or one episode of a show (DESIGN § 2.8).

    Attributes:
        media_key: The medium's ``AcquisitionKey`` wire form.
        season: The episode's season; ``None`` for a film.
        episode: The episode; ``None`` for a film.
    """

    media_key: str
    season: int | None = None
    episode: int | None = None


@dataclass(frozen=True, slots=True)
class FiledRelease:
    """The release in place for one unit, written at each tunnel filing (ruling O-2 A).

    Attributes:
        unit: What was filed.
        tunnel_id: The tunnel that filed it.
        info_hash: Its torrent's hash; ``None`` for a folder dropped by hand.
        release_name: The release's name.
        chosen_at: The release's choice date.
        filed_at: When it was filed.
    """

    unit: FilingUnit
    tunnel_id: TunnelId
    info_hash: str | None
    release_name: str
    chosen_at: int
    filed_at: int
