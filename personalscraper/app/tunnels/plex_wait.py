"""How long a filed medium's Plex check may last, for the rung that waits and the card that says until when.

A check waits for something asked of Plex to show: the scan of a folder it does not list, a correction, a folder
scraped again. « Revérifier » on a match nothing was asked about since is another case: the item is there and has
its answer, so it is read once more after the scan just asked, then blocks again.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

from personalscraper.app.tunnels.model import MOVING_STATES, Rung, Tunnel

__all__ = [
    "CAUSE_NOT_FOUND",
    "DETAIL_CAUSE",
    "DETAIL_MATCH_SENT",
    "DETAIL_RATING_KEY",
    "DETAILS_JUDGED",
    "PLEX_WAIT_S",
    "RECHECK_WAIT_S",
    "PlexCheck",
    "asked_again_only",
    "judged",
    "plex_check",
]

#: How long the rung waits, from its entry, for Plex to scan the folder (or to apply a match) before
#: it asks the operator, in seconds.
PLEX_WAIT_S: Final = 15 * 60

#: How long a check asked again of a match nothing changed waits, in seconds. What Plex does change shows within
#: 10 to 35 s of the scan (read on the real server, 2026-12-29): past that, the item it shows is its answer.
RECHECK_WAIT_S: Final = 45

#: How often the supervisor looks again at a check that waits, in seconds (``watch.poll_interval_s``'s default): the
#: answer of a bound is read at the look after it.
_LOOK_S: Final = 60

#: The block detail naming Plex's item, which a correction re-matches.
DETAIL_RATING_KEY: Final = "rating_key"

#: The block detail saying why a ``plex_match`` block waits for the operator.
DETAIL_CAUSE: Final = "cause"

#: The cause of a folder Plex still shows no item for after the wait: nothing was matched.
CAUSE_NOT_FOUND: Final = "not_found"

#: The detail of a lifted ``plex_match`` block saying a correction was sent to Plex when it was lifted.
DETAIL_MATCH_SENT: Final = "match_sent"

#: The keys of a ``plex_match`` block that name the medium held and the one Plex matched: what a person judges.
DETAILS_JUDGED: Final = ("held_key", "match_key", "match_guid", "match_title", "match_year")


def judged(details: Mapping[str, Any]) -> dict[str, Any]:
    """What a person judges of a ``plex_match`` block: the medium held, and the one Plex matched.

    Args:
        details: The block's details.

    Returns:
        Each key of :data:`DETAILS_JUDGED`, ``None`` where the block names none: two blocks that say the same
        pose the same question.
    """
    return {key: details.get(key) for key in DETAILS_JUDGED}


@dataclass(frozen=True, slots=True)
class PlexCheck:
    """A Plex check under way.

    Attributes:
        since: When it began, or was asked for while it waits its turn, epoch seconds.
        until: When its answer comes at the latest; ``None`` while it waits its turn.
    """

    since: int
    until: int | None


def asked_again_only(tunnel: Tunnel) -> bool:
    """Whether a tunnel's Plex check is asked again of a match nothing was asked of Plex about since.

    Args:
        tunnel: The tunnel, on its Plex rung.

    Returns:
        Whether its last ``plex_match`` block named an item Plex shows, and was lifted by a relaunch alone: no
        correction sent, no other rung climbed since. What Plex did not show waits for its scan.
    """
    lifted = tunnel.lifted_match
    if lifted is None or lifted.details.get(DETAIL_MATCH_SENT) or lifted.details.get(DETAIL_CAUSE) == CAUSE_NOT_FOUND:
        return False
    if lifted.details.get(DETAIL_RATING_KEY) is None:
        return False
    return all(stay.rung is Rung.PLEX for stay in tunnel.rungs if stay.entered_at >= lifted.resumed_at)


def plex_check(tunnel: Tunnel) -> PlexCheck | None:
    """The Plex check a tunnel is on.

    Args:
        tunnel: The tunnel.

    Returns:
        It; ``None`` for a tunnel not queued or running on its Plex rung.
    """
    if tunnel.rung is not Rung.PLEX or tunnel.state not in MOVING_STATES:
        return None
    stay = tunnel.rungs[-1] if tunnel.rungs else None
    if stay is None or stay.left_at is not None:
        return PlexCheck(tunnel.updated_at, None)
    # STILL WAITING PAST THE SHORT BOUND: Plex moved the item since, and the rung waits as for a correction.
    outlived = tunnel.waiting and tunnel.updated_at - stay.entered_at >= RECHECK_WAIT_S
    bound = RECHECK_WAIT_S if asked_again_only(tunnel) and not outlived else PLEX_WAIT_S
    return PlexCheck(stay.entered_at, stay.entered_at + bound + _LOOK_S)
