"""What a rung that passed had to say, for the journey's card and its line in the history.

A rung that does not pass blocks, and its block says why. One that passes with something left for a person (a subtitle
whose video cannot be told, an episode kept under its name) had no place to say it: a journey records its rungs alone.
Its remarks are kept in a file of the data directory, one a journey, which its next scrape replaces.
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

__all__ = ["keep_remarks", "remarks_of"]

log = get_logger("app.tunnels.remarks")

#: Where they are, under the data directory.
_DIR: Final = "tunnel_remarks"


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
    kept = data_dir / _DIR / tunnel_id
    try:
        if not said:
            kept.unlink(missing_ok=True)
            return
        kept.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(kept, capped_reason_codes(said), indent=None)
    except OSError:
        log.warning("tunnel.remarks_not_kept", tunnel_id=tunnel_id, exc_info=True)


def remarks_of(data_dir: Path, tunnel_id: TunnelId) -> tuple[StepReason, ...]:
    """Read the remarks a journey keeps.

    Args:
        data_dir: The pipeline data directory.
        tunnel_id: The journey.

    Returns:
        Them; none when it keeps none, or none that can be read.
    """
    try:
        said = json.loads((data_dir / _DIR / tunnel_id).read_text(encoding="utf-8"))
        return tuple(StepReason(StepReasonCode(one["code"]), one["params"]) for one in said)
    except FileNotFoundError:
        return ()
    except (OSError, ValueError, KeyError, TypeError):
        log.warning("tunnel.remarks_unread", tunnel_id=tunnel_id, exc_info=True)
        return ()
