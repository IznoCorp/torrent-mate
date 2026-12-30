"""What a rung that passed had to say, for the journey's card and its line in the history.

A rung that does not pass blocks, and its block says why. One that passes with something left for a person (a subtitle
whose video cannot be told, an episode kept under its name) had no place to say it: a journey records its rungs alone.
Its remarks are kept in a file of the data directory, one a journey, which its next scrape replaces; why its trailer
did not come is kept in one beside it, which its next look for a trailer replaces; the follow its passed Plex check
ended, in a third.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path
from typing import Final

from personalscraper.app.tunnels.model import TunnelId
from personalscraper.io_utils import atomic_write_json
from personalscraper.logger import get_logger
from personalscraper.pipeline_history import capped_reason_codes
from personalscraper.reports.reasons import PROBLEM_CODES, StepReason, StepReasonCode

__all__ = [
    "add_remarks",
    "follow_remark_of",
    "keep_follow_remark",
    "keep_remarks",
    "keep_trailer_remark",
    "remarks_of",
    "trailer_remark_of",
]

log = get_logger("app.tunnels.remarks")

#: Where they are, under the data directory.
_DIR: Final = "tunnel_remarks"

#: What the name of a trailer's file adds to its journey's.
_TRAILER: Final = ".trailer"

#: What the name of a follow's file adds to its journey's.
_FOLLOW: Final = ".follow"


def keep_remarks(data_dir: Path, tunnel_id: TunnelId, name: str, reasons: Iterable[StepReason]) -> None:
    """Keep what the scrape of a journey left for a person; the last one's stand alone.

    One that cannot be written is logged: a remark is never a condition of the journey.

    Args:
        data_dir: The pipeline data directory.
        tunnel_id: The journey.
        name: The medium's folder, which each reason names.
        reasons: What the scrape said; those that say no problem are left out, and so is each image or sheet not put in
            place (its ``part``): the journey's card says them together, and twenty of them would hide the rest here.
    """
    said = [
        StepReason(one.code, {"name": name, **one.params})
        for one in reasons
        if one.code in PROBLEM_CODES and "part" not in one.params
    ]
    _keep(data_dir, tunnel_id, said)


def add_remarks(data_dir: Path, tunnel_id: TunnelId, reasons: Iterable[StepReason]) -> None:
    """Add what the filing of a journey has to say to what its scrape left for a person.

    Args:
        data_dir: The pipeline data directory.
        tunnel_id: The journey.
        reasons: What the filing said; one said already is not said twice.
    """
    said = list(remarks_of(data_dir, tunnel_id))
    new = [one for one in reasons if one not in said]
    if new:
        _keep(data_dir, tunnel_id, [*said, *new])


def keep_trailer_remark(data_dir: Path, tunnel_id: TunnelId, reasons: Iterable[StepReason]) -> None:
    """Keep why a journey went on without its trailer; none forgets it.

    Args:
        data_dir: The pipeline data directory.
        tunnel_id: The journey.
        reasons: What the trailers step said.
    """
    _keep(data_dir, f"{tunnel_id}{_TRAILER}", list(reasons))


def trailer_remark_of(data_dir: Path, tunnel_id: TunnelId) -> tuple[StepReason, ...]:
    """Read why a journey went on without its trailer.

    Args:
        data_dir: The pipeline data directory.
        tunnel_id: The journey.

    Returns:
        The reasons; none when none is kept, or none that can be read.
    """
    return _kept(data_dir, f"{tunnel_id}{_TRAILER}")


def keep_follow_remark(data_dir: Path, tunnel_id: TunnelId, reason: StepReason) -> None:
    """Keep the follow a journey ended.

    Args:
        data_dir: The pipeline data directory.
        tunnel_id: The journey.
        reason: Whose follow ended.
    """
    _keep(data_dir, f"{tunnel_id}{_FOLLOW}", [reason])


def follow_remark_of(data_dir: Path, tunnel_id: TunnelId) -> tuple[StepReason, ...]:
    """Read the follow a journey ended.

    Args:
        data_dir: The pipeline data directory.
        tunnel_id: The journey.

    Returns:
        The reason; none when it ended none, or none that can be read.
    """
    return _kept(data_dir, f"{tunnel_id}{_FOLLOW}")


def _keep(data_dir: Path, name: str, said: list[StepReason]) -> None:
    """Write one file of remarks, or remove it when there is none.

    Args:
        data_dir: The pipeline data directory.
        name: The file's name.
        said: The remarks.
    """
    kept = data_dir / _DIR / name
    try:
        if not said:
            kept.unlink(missing_ok=True)
            return
        kept.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(kept, capped_reason_codes(said), indent=None)
    except OSError:
        log.warning("tunnel.remarks_not_kept", name=name, exc_info=True)


def remarks_of(data_dir: Path, tunnel_id: TunnelId) -> tuple[StepReason, ...]:
    """Read the remarks a journey keeps.

    Args:
        data_dir: The pipeline data directory.
        tunnel_id: The journey.

    Returns:
        Them; none when it keeps none, or none that can be read.
    """
    return _kept(data_dir, tunnel_id)


def _kept(data_dir: Path, name: str) -> tuple[StepReason, ...]:
    """Read one file of remarks.

    Args:
        data_dir: The pipeline data directory.
        name: The file's name.

    Returns:
        The remarks; none when there is no file, or none that can be read.
    """
    try:
        said = json.loads((data_dir / _DIR / name).read_text(encoding="utf-8"))
        return tuple(StepReason(StepReasonCode(one["code"]), one["params"]) for one in said)
    except FileNotFoundError:
        return ()
    except (OSError, ValueError, KeyError, TypeError):
        log.warning("tunnel.remarks_unread", name=name, exc_info=True)
        return ()
