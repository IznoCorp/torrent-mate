"""The year a person typed for a film no source dates: when it is asked, where it is kept, how it dates the film.

A film neither TMDB nor its folder dates never passed its verification, whatever was relaunched (product-intent § 6:
a block says what unblocks it). Its refusal says the year is what is missing; the year typed on the card is kept in
the block it lifts, and the verification writes it into the film's sheet, which names the folder. While the film is
still in the staging that year can be corrected: the film goes back to its verification, which replaces the year
typed before, and never one a source gave.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Final

from personalscraper.app.tunnels.blocks import step_reason_kept
from personalscraper.app.tunnels.model import BlockDetails, LiftedBlock, Rung, Tunnel, TunnelState

__all__ = [
    "FIRST_FILM_YEAR",
    "MISSING_YEAR",
    "PARAM_MISSING",
    "awaits_year",
    "correct_year",
    "correctable_year",
    "former_years",
    "last_year_typed",
    "typed_year",
    "year_details",
]

#: The year of the oldest film kept: none is older.
FIRST_FILM_YEAR: Final = 1888

#: The fact of a verification's refusal that names the one thing a person can supply, and its one value.
PARAM_MISSING: Final = "missing"
MISSING_YEAR: Final = "year"

#: The detail a year typed is kept under, in the block it lifts.
DETAIL_TYPED_YEAR: Final = "typed_year"

#: The detail naming the medium the year was typed for: another identity is another film.
DETAIL_TYPED_FOR: Final = "typed_for"

#: The detail that keeps the years typed before it for the same film, separated by a space: the sheet and the folder
#: may still carry one of them.
DETAIL_TYPED_BEFORE: Final = "typed_before"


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
    """The year typed for the film a tunnel carries now.

    A YEAR ANSWERS FOR ONE IDENTITY: corrected into another film, the tunnel forgets it, or an undated film would
    silently be dated by the one it was taken for.

    Args:
        tunnel: The tunnel.

    Returns:
        The year, read off the blocks lifted; ``None`` when none was typed for this film.
    """
    block = _dating(tunnel)
    year = None if block is None else block.details[DETAIL_TYPED_YEAR]
    return year if isinstance(year, int) else None


def _dating(tunnel: Tunnel) -> LiftedBlock | None:
    """The block a year was last typed in for the film the tunnel carries now.

    Args:
        tunnel: The tunnel.

    Returns:
        It; ``None`` when none was typed for this film.
    """
    return next(
        (
            block
            for block in reversed(tunnel.blocks)
            if isinstance(block.details.get(DETAIL_TYPED_YEAR), int)
            and block.details.get(DETAIL_TYPED_FOR) == tunnel.media_key
        ),
        None,
    )


def former_years(tunnel: Tunnel) -> frozenset[int]:
    """The years typed for the film a tunnel carries now that another has replaced.

    Args:
        tunnel: The tunnel.

    Returns:
        Them, the one typed last left out.
    """
    block = _dating(tunnel)
    if block is None:
        return frozenset()
    before = str(block.details.get(DETAIL_TYPED_BEFORE) or "")
    return frozenset(map(int, before.split())) - {typed_year(tunnel)}


def correctable_year(tunnel: Tunnel) -> int | None:
    """The year typed for a tunnel's film, while it can still be corrected.

    Args:
        tunnel: The tunnel.

    Returns:
        The year; ``None`` when none was typed for this film, when it is asked again, when a worker is on it, or
        once it was filed.
    """
    at_rest = tunnel.state in (TunnelState.BLOCKED, TunnelState.QUEUED)
    return typed_year(tunnel) if at_rest and not tunnel.filed and not awaits_year(tunnel) else None


def correct_year(tunnel: Tunnel, year: int, now: int) -> None:
    """Replace the year typed for a tunnel's film, and send the film back to its verification.

    Args:
        tunnel: The tunnel, whose year can be corrected (:func:`correctable_year`).
        year: The right year.
        now: When.
    """
    block, wrong = _dating(tunnel), typed_year(tunnel)
    assert block is not None  # correctable_year answered a year
    before = sorted({*former_years(tunnel), *(() if wrong is None else (wrong,))})
    kept = {**block.details, **year_details(tunnel, year), DETAIL_TYPED_BEFORE: " ".join(map(str, before))}
    tunnel.blocks[tunnel.blocks.index(block)] = replace(block, details=kept)
    if tunnel.state is TunnelState.BLOCKED:
        tunnel.resume(now)
    tunnel.climb_back_to(Rung.VERIFY, now)


def last_year_typed(tunnel: Tunnel) -> int | None:
    """The last year typed on a tunnel, whatever film it was typed for.

    Args:
        tunnel: The tunnel.

    Returns:
        The year; ``None`` when none was typed.
    """
    typed = (block.details.get(DETAIL_TYPED_YEAR) for block in reversed(tunnel.blocks))
    return next((year for year in typed if isinstance(year, int)), None)


def year_details(tunnel: Tunnel, year: int) -> BlockDetails:
    """What the block a typed year lifts keeps of it: the year, and the film it was typed for.

    Args:
        tunnel: The tunnel.
        year: The year typed.

    Returns:
        The details to add to the block's own.
    """
    return {DETAIL_TYPED_YEAR: year, DETAIL_TYPED_FOR: tunnel.media_key}
