"""Whether Plex shows what a filing brought, read from the journey that filed it (``acquisition.arrived``).

Nothing here asks Plex: a journey's last rung is the check that Plex shows the medium, or the episodes it carries, and
``app.db`` keeps how it ended. An arrival is « available » once that rung passed.

Meanwhile the arrival waits in the environment's :class:`~.push_memory.PushMemory` (:class:`WaitingArrivals`): the
worker that filed it is long gone when Plex answers, and the supervisor that tells it may have been restarted.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import asdict, dataclass
from enum import Enum, auto
from typing import TYPE_CHECKING, Final, Protocol

from personalscraper.app.tunnels.model import Rung, RungState, Tunnel, TunnelId, TunnelState
from personalscraper.logger import get_logger

if TYPE_CHECKING:
    from personalscraper.app.notifications.push_memory import PushMemory
    from personalscraper.app.store.store import AppStore

__all__ = ["WAIT_AT_MOST_S", "Arrival", "ArrivalJourneys", "PlexWord", "WaitingArrivals", "plex_word", "plex_word_in"]

log = get_logger("app.notifications.arrivals")

#: How long an arrival waits for Plex's word, in seconds; past it, it is said as filed.
WAIT_AT_MOST_S: Final = 30 * 60


class PlexWord(Enum):
    """What is known of a filing in Plex."""

    SHOWN = auto()
    """Plex shows it."""
    AWAITED = auto()
    """The check is still to end."""
    UNPROVEN = auto()
    """No check will say it, or Plex did not show it: it is filed, and nothing more is known."""
    GONE = auto()
    """Its files left the library before anybody was told."""


class ArrivalJourneys(Protocol):
    """The reads of the journeys (``TunnelRepository``)."""

    def get(self, tunnel_id: TunnelId) -> Tunnel | None:
        """Read one journey."""
        ...

    def on_staging_path(self, staging_path: str) -> list[Tunnel]:
        """Read every journey opened on a staging folder."""
        ...


def plex_word_in(store: AppStore, journey_id: str | None, episodes: Collection[tuple[int, int]]) -> PlexWord:
    """Say what the journeys of an environment know of a filing in Plex.

    Args:
        store: The environment's ``app.db``.
        journey_id: The journey whose dispatch filed it, if one did.
        episodes: The episodes it brought.

    Returns:
        The word.
    """
    return plex_word(store.tunnels, journey_id, episodes)


def plex_word(journeys: ArrivalJourneys, journey_id: str | None, episodes: Collection[tuple[int, int]]) -> PlexWord:
    """Say what the journeys know of a filing in Plex.

    The episodes of one show share its staging folder: the dispatch of one files them all, and each journey then checks
    its own. They are announced together, so the word waits for every one of them.

    Args:
        journeys: The journeys.
        journey_id: The journey whose dispatch filed it; ``None`` for a pass over the whole staging, which checks
            nothing in Plex.
        episodes: The episodes it brought.

    Returns:
        The word.
    """
    filing = None if journey_id is None else journeys.get(TunnelId(journey_id))
    if filing is None:
        return PlexWord.UNPROVEN
    words = [_word_of(filing)]
    if filing.staging_path is not None:
        words += [
            _word_of(other)
            for other in journeys.on_staging_path(filing.staging_path)
            if other.id != filing.id and other.state is not TunnelState.CLOSED and _carries(other, episodes)
        ]
    return next(
        (word for word in (PlexWord.GONE, PlexWord.UNPROVEN, PlexWord.AWAITED) if word in words), PlexWord.SHOWN
    )


def _carries(journey: Tunnel, episodes: Collection[tuple[int, int]]) -> bool:
    """Whether a journey carries one of the episodes.

    Args:
        journey: The journey.
        episodes: The episodes.

    Returns:
        Whether it does, by what its release holds, else by what was asked.
    """
    return any(one in episodes for one in (*journey.carried, (journey.season, journey.episode)))


def _word_of(journey: Tunnel) -> PlexWord:
    """Say what one journey knows.

    Args:
        journey: The journey.

    Returns:
        The word. A journey abandoned before its check ended, or with no Plex to ask, proved nothing.
    """
    if journey.state is TunnelState.CLOSED:
        return PlexWord.GONE
    if journey.state is TunnelState.DONE:
        last = journey.rungs[-1] if journey.rungs else None
        passed = last is not None and last.rung is Rung.PLEX and last.state is RungState.DONE
        return PlexWord.SHOWN if passed else PlexWord.UNPROVEN
    if journey.state is TunnelState.BLOCKED and journey.rung is Rung.PLEX:
        return PlexWord.UNPROVEN
    return PlexWord.AWAITED


#: What the memory's entry of an arrival that waits starts with.
_WAITING: Final = "arrival-waiting:"

#: How long one is kept: a supervisor stopped for weeks still tells it.
_KEPT_S: Final = 60 * 24 * 3600


@dataclass(frozen=True, slots=True)
class Arrival:
    """A filing that put media in the library, as its push will say it.

    Attributes:
        key: The medium, its episodes and its run: what it is told once by.
        code: The push code of a medium Plex shows.
        params: The code's parameters.
        link: The page the tap opens.
        object_key: What the push is about, which the device's tag carries.
        accounts: Who it is for.
        filed_at: When it was filed, epoch seconds.
        journey_id: The journey whose dispatch filed it, if one did.
        episodes: The episodes it brought.
        sending: The code it was being sent under when this was written; ``None`` before.
        folder: The folder it was filed into, when the filing names one.
    """

    key: str
    code: str
    params: Mapping[str, str | float | None]
    link: str
    object_key: str
    accounts: tuple[str, ...]
    filed_at: float
    journey_id: str | None
    episodes: tuple[tuple[int, int], ...]
    sending: str | None = None
    folder: str | None = None


class WaitingArrivals:
    """The arrivals that wait for Plex, kept by the environment."""

    def __init__(self, memory: PushMemory) -> None:
        """Bind them to the memory.

        Args:
            memory: The environment's.
        """
        self._memory = memory

    def keep(self, arrival: Arrival) -> bool:
        """Write an arrival, in place of what was written of it.

        Args:
            arrival: It.

        Returns:
            Whether it is kept; ``False`` for a memory that cannot be written, which would lose it.
        """
        self._memory.remember(f"{_WAITING}{arrival.key}", asdict(arrival), _KEPT_S)
        return self.holds(arrival.key)

    def holds(self, key: str) -> bool:
        """Say whether an arrival waits.

        Args:
            key: Its key.

        Returns:
            Whether it does.
        """
        return self._memory.recall(f"{_WAITING}{key}") is not None

    def forget(self, key: str) -> None:
        """Remove an arrival: it was told, or is never to be.

        Args:
            key: Its key.
        """
        self._memory.forget(f"{_WAITING}{key}")

    def all(self) -> list[Arrival]:
        """Read those that wait, the first filed first.

        Returns:
            Them; an entry another version wrote otherwise is left out and logged.
        """
        found = []
        for entry, value in self._memory.recall_under(_WAITING).items():
            try:
                if not isinstance(value, dict):
                    raise TypeError("not an object")
                lists = {
                    "accounts": tuple(value["accounts"]),
                    "episodes": tuple((season, number) for season, number in value["episodes"]),
                }
                found.append(Arrival(**{**value, **lists}))
            except (KeyError, TypeError, ValueError) as exc:
                log.warning("arrival_unreadable", entry=entry, error=str(exc))
        return sorted(found, key=lambda arrival: arrival.filed_at)
