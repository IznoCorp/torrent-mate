"""What one arrival sweep opened, kept for the run follower (K4b P8, DESIGN O-7 A).

With ``pipeline.tunnels.enabled`` a pipeline run asked (``runPipeline``, CLI ``run``, a manual poke)
is answered by one arrival sweep, settled at once, with no worker and no ``pipeline_run`` row: the CLI
follower has no step to print. The supervisor writes the tunnels the sweep opened here, under the
request's uid, BEFORE it settles the request, so a follower that sees the settlement finds them, and
prints one line per tunnel.

A record is a small JSON list in ``<data_dir>/sweeps/<uid>.json``, written atomically. Records older
than :data:`SWEEP_RECORD_TTL_S` are pruned at each sweep: a follower reads its record within seconds
of the settlement, and several followers of one joined request may read it.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Final

from personalscraper.logger import get_logger

__all__ = ["SWEEP_RECORD_TTL_S", "read_sweep", "record_sweep", "sweeps_dir_for"]

log = get_logger("app.supervisor.sweeps")

#: How long a sweep's record is kept (seconds): a day, well past any follower's poll.
SWEEP_RECORD_TTL_S: Final = 86_400

_SUBDIR: Final = "sweeps"


def sweeps_dir_for(data_dir: Path) -> Path:
    """The directory of the sweep records.

    Args:
        data_dir: The configured data directory (``paths.data_dir``).

    Returns:
        ``<data_dir>/sweeps/`` (created by :func:`record_sweep`).
    """
    return data_dir / _SUBDIR


def _record_path(data_dir: Path, uid: str) -> Path:
    """The record of one request.

    Args:
        data_dir: The data directory.
        uid: The swept request's uid.

    Returns:
        Its file.
    """
    return sweeps_dir_for(data_dir) / f"{uid}.json"


def record_sweep(data_dir: Path, uids: list[str], opened: list[str], now: float | None = None) -> None:
    """Write the tunnels one sweep opened under each request it answered, pruning the old records.

    Args:
        data_dir: The data directory.
        uids: The requests the sweep answered.
        opened: The ids of the tunnels it opened, in the order opened.
        now: The epoch the prune is judged at; the wall clock by default.

    Raises:
        OSError: The record could not be written.
    """
    directory = sweeps_dir_for(data_dir)
    directory.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(opened)
    for uid in uids:
        target = _record_path(data_dir, uid)
        staged = target.with_suffix(".json.tmp")
        staged.write_text(payload, encoding="utf-8")
        os.replace(staged, target)
    cutoff = (time.time() if now is None else now) - SWEEP_RECORD_TTL_S
    for old in directory.glob("*.json"):
        try:
            if old.stat().st_mtime < cutoff:
                old.unlink(missing_ok=True)
        except OSError:  # a record pruned by a peer, or unreadable: the next sweep tries again
            log.debug("sweeps.prune_skipped", path=str(old))


def read_sweep(data_dir: Path, uid: str) -> list[str] | None:
    """Read the tunnels the sweep that answered a request opened.

    Args:
        data_dir: The data directory.
        uid: The request's uid.

    Returns:
        The tunnel ids, in the order opened (empty when it opened none); ``None`` when no sweep
        answered the request (a batch run), or its record cannot be read.
    """
    try:
        loaded = json.loads(_record_path(data_dir, uid).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(loaded, list):
        return None
    return [str(tunnel_id) for tunnel_id in loaded]
