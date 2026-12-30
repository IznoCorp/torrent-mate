"""The tunnels' domain events: a tunnel queued, admitted, on a rung, blocked, resumed, closed, done (K4b E4, E9).

Codes and typed parameters only, no text (E9: the interface builds each narrative line from a key of
its catalogue). Each tunnel event names the tunnel and its medium — the media key, the season and
the episode (E4) — so a card moves live without a refetch. :class:`PipelineStateChanged` carries the
global levers' state. Registered by being imported (``Event.__init_subclass__``): the rung runner and
the tunnel service import this module, as ``personalscraper.app.services`` does the supervisor's.

Emitted by the rung runner (admitted, a rung entered, blocked, resumed by a rescrape, done) and the
tunnel service (queued, resumed, done when abandoned), always after the write they report is
persisted; the lift watch (P9), the closures (P10) and the levers (P21) emit theirs once they exist.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TypedDict

from personalscraper.app.tunnels.model import BlockReason, ClosureReason, Resumes, Rung, Tunnel, TunnelId
from personalscraper.core.event_bus import Event

__all__ = [
    "DecisionsChanged",
    "PipelineState",
    "PipelineStateChanged",
    "StagingChanged",
    "TunnelAdmitted",
    "TunnelBlocked",
    "TunnelClosed",
    "TunnelClosureSeen",
    "TunnelDone",
    "TunnelIdentity",
    "TunnelProgressed",
    "TunnelQueued",
    "TunnelResumed",
    "identity_of",
]


class PipelineState(StrEnum):
    """What the pipeline is doing: the contract's ``PipelineState``."""

    IDLE = "idle"
    RUNNING = "running"
    QUEUED = "queued"
    PAUSED = "paused"
    STOPPING = "stopping"


class TunnelIdentity(TypedDict):
    """The fields every tunnel event names: the tunnel and its medium (E4)."""

    tunnel_id: TunnelId
    media_key: str | None
    season: int | None
    episode: int | None


def identity_of(tunnel: Tunnel) -> TunnelIdentity:
    """Read the identity a tunnel's events carry.

    Args:
        tunnel: The tunnel.

    Returns:
        Its id, its media key, its season and its episode.
    """
    return TunnelIdentity(
        tunnel_id=tunnel.id,
        media_key=tunnel.media_key,
        season=tunnel.season,
        episode=tunnel.episode,
    )


@dataclass(frozen=True, kw_only=True)
class _TunnelFields:
    """The identity fields of a tunnel event; not an event itself, so the catalogue does not count it.

    Attributes:
        tunnel_id: The tunnel.
        media_key: K3's ``AcquisitionKey`` wire form; ``None`` until the tunnel is identified.
        season: The season it carries, if any.
        episode: The episode it carries, if any.
    """

    tunnel_id: TunnelId
    media_key: str | None
    season: int | None
    episode: int | None


@dataclass(frozen=True, kw_only=True)
class TunnelQueued(Event, _TunnelFields):
    """A tunnel was opened, queued for its first execution."""


@dataclass(frozen=True, kw_only=True)
class TunnelAdmitted(Event, _TunnelFields):
    """An execution of a queued tunnel began: its worker holds the tunnel's lock and climbs."""


@dataclass(frozen=True, kw_only=True)
class TunnelProgressed(Event, _TunnelFields):
    """A tunnel entered a rung.

    Attributes:
        rung: The rung entered.
    """

    rung: Rung


@dataclass(frozen=True, kw_only=True)
class TunnelBlocked(Event, _TunnelFields):
    """A tunnel was blocked on its rung (the last :class:`TunnelProgressed` named it): its execution ended.

    Attributes:
        reason: Why.
        resumes: How the block ends: on its own once its cause lifts, or by hand.
    """

    reason: BlockReason
    resumes: Resumes


@dataclass(frozen=True, kw_only=True)
class TunnelResumed(Event, _TunnelFields):
    """A tunnel's block was lifted: it is queued again on the rung it was blocked on.

    Attributes:
        reason: The reason of the block lifted.
    """

    reason: BlockReason


@dataclass(frozen=True, kw_only=True)
class TunnelClosed(Event, _TunnelFields):
    """A tunnel closed without filing: its release vanished, or a newer choice holds its place.

    Attributes:
        reason: Why.
    """

    reason: ClosureReason


@dataclass(frozen=True, kw_only=True)
class TunnelClosureSeen(Event, _TunnelFields):
    """Somebody marked a tunnel's closure seen: it is no account's to handle any more."""


@dataclass(frozen=True, kw_only=True)
class TunnelDone(Event, _TunnelFields):
    """A tunnel ended: its last rung passed, or it was abandoned off the queue."""


@dataclass(frozen=True, kw_only=True)
class DecisionsChanged(Event):
    """An operator's act moved a decision: resolved, undone, reopened or dismissed.

    Attributes:
        decision_id: The decision.
    """

    decision_id: str


@dataclass(frozen=True, kw_only=True)
class StagingChanged(Event):
    """An operator moved or removed a staged folder: reclassified, put back, discarded or deleted.

    Attributes:
        media_id: The staged medium's id, as the act named it.
    """

    media_id: str


@dataclass(frozen=True, kw_only=True)
class PipelineStateChanged(Event):
    """A global lever moved: paused, resumed, stopping, or the automatic trigger turned on or off.

    Attributes:
        state: The state it is in now.
    """

    state: PipelineState
