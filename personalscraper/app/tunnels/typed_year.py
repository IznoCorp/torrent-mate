"""The year a person typed for a film no source dates: when it is asked, where it is kept, how it dates the film.

A film neither TMDB nor its folder dates never passed its verification, whatever was relaunched (product-intent § 6:
a block says what unblocks it). Its refusal says the year is what is missing; the year typed on the card is kept in
the block it lifts, and the verification writes it into the film's sheet, which names the folder.
"""

from __future__ import annotations

from typing import Final

from personalscraper.app.tunnels.blocks import step_reason_kept
from personalscraper.app.tunnels.model import Rung, Tunnel, TunnelState

__all__ = [
    "DETAIL_TYPED_YEAR",
    "FIRST_FILM_YEAR",
    "MISSING_YEAR",
    "PARAM_MISSING",
    "awaits_year",
    "typed_year",
]

#: The year of the oldest film kept: none is older.
FIRST_FILM_YEAR: Final = 1888

#: The fact of a verification's refusal that names the one thing a person can supply, and its one value.
PARAM_MISSING: Final = "missing"
MISSING_YEAR: Final = "year"

#: The detail a year typed is kept under, in the block it lifts.
DETAIL_TYPED_YEAR: Final = "typed_year"


def awaits_year(tunnel: Tunnel) -> bool:
    """Say whether a tunnel waits on the year of its film.

    Args:
        tunnel: The tunnel.

    Returns:
        ``True`` when its verification refused the film for its year alone being unknown.
    """
    if tunnel.state is not TunnelState.BLOCKED or tunnel.rung is not Rung.VERIFY:
        return False
    reason = step_reason_kept(tunnel.block_details)
    return reason is not None and reason.params.get(PARAM_MISSING) == MISSING_YEAR


def typed_year(tunnel: Tunnel) -> int | None:
    """The last year typed for a tunnel's film.

    Args:
        tunnel: The tunnel.

    Returns:
        The year, read off the blocks lifted; ``None`` when none was typed.
    """
    for block in reversed(tunnel.blocks):
        year = block.details.get(DETAIL_TYPED_YEAR)
        if isinstance(year, int):
            return year
    return None
