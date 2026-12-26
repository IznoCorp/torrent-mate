"""The system's domain event: a service or a dependency changed state (E3).

Codes and ids only, no text (E9). Registered by being imported (``Event.__init_subclass__``), which
``personalscraper.app.services`` does like the accounts' E8.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from personalscraper.app.store.component_repository import ComponentKind
from personalscraper.core.event_bus import Event


class ServiceState(StrEnum):
    """What a component is said to be: the contract's ``ComponentState``.

    ``app.db`` keeps the two judged states and holds nothing for ``unknown``.
    """

    REACHABLE = "reachable"
    OFFLINE = "offline"
    UNKNOWN = "unknown"


@dataclass(frozen=True, kw_only=True)
class ServiceStateChanged(Event):
    """A service or a dependency changed state: one per transition, never one per look.

    Attributes:
        component: Its id: ``web``, ``supervisor``, ``autodeploy``, ``redis``, ``qbittorrent``,
            ``plex``, ``tmdb`` or ``tvdb``.
        kind: A service or a dependency.
        state: What it is now.
        since: Since when (epoch seconds); ``None`` for ``unknown``.
        key_refused: Whether an offline dependency refuses the key it is given, which is not a silence.
    """

    component: str
    kind: ComponentKind
    state: ServiceState
    since: float | None
    key_refused: bool = False
