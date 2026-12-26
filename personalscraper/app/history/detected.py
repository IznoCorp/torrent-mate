"""What became of the media a detection opened: found available, taken, or not searched yet.

A detection searches nothing: it opens the wanted rows of what is new and records their ids on its step
(``wanted_ids``). The scheduled search and grab passes take it from there, minutes or hours later. The figures
« X détectés, Y disponibles, Z récupérés » of a detection are therefore read here, from those very rows, at each
reading of the run: they say what the passes really did for these media, and start none.

- ``available``: a search found a release that can be taken, whether it has been taken since or not;
- ``grabbed``: a release was taken;
- ``unsearched``: no search has reached the medium yet, so the two figures above cannot speak for it.

An episode its season absorbed is read from the season's row, whose release brings it.
"""

from __future__ import annotations

import dataclasses
import sqlite3
from collections.abc import Mapping, Sequence
from contextlib import closing
from pathlib import Path
from typing import Final

from personalscraper.app.history.run_reader import PipelineStepRecord, RunRow
from personalscraper.core.sqlite import connect_read_only
from personalscraper.logger import get_logger

__all__ = ["DETECT_COMMAND", "with_what_became"]

log = get_logger("app.history.detected")

#: The step a detection records, alone or as the first pass of a follow's amorce.
DETECT_COMMAND: Final = "follow-detect"

#: How many rows one statement asks for.
_CHUNK: Final = 500
#: How many hops from an absorbed row to the one that carries it; a chain is one hop, a bound stops a loop.
_MAX_HOPS: Final = 4


@dataclasses.dataclass(frozen=True)
class _Row:
    """What the figures read of one wanted row.

    Attributes:
        status: Where it stands.
        taken: Whether it holds the torrent of a release taken.
        searched: Whether a search ever reached it.
        absorbed_by: The season row that carries it, if any.
    """

    status: str
    taken: bool
    searched: bool
    absorbed_by: int | None


def with_what_became(acquire_db: Path, row: RunRow) -> RunRow:
    """Add to a detection's step what the search and grab passes did for the media it opened.

    Args:
        acquire_db: ``acquire.db``, opened read-only.
        row: A run as ``pipeline_run`` holds it.

    Returns:
        The run with ``available``, ``grabbed`` and ``unsearched`` in its detection's counts; the run itself when
        it is no detection, when its detection opened nothing or recorded no row (one older than this record), or
        when the store cannot be read: a figure is never invented.
    """
    if not any(step.name == DETECT_COMMAND and step.wanted_ids for step in row.steps):
        return row
    try:
        with closing(connect_read_only(acquire_db)) as conn:
            steps = tuple(_with_figures(conn, step) for step in row.steps)
    except sqlite3.Error as exc:
        log.warning("app.history.detected_unread", run_uid=row.run_uid, error=str(exc))
        return row
    return dataclasses.replace(row, steps=steps)


def _with_figures(conn: sqlite3.Connection, step: PipelineStepRecord) -> PipelineStepRecord:
    """One step with its figures, when it is a detection's that opened rows.

    Args:
        conn: ``acquire.db``, read-only.
        step: The step.

    Returns:
        The step.
    """
    if step.name != DETECT_COMMAND or not step.wanted_ids:
        return step
    rows = _rows_of(conn, step.wanted_ids)
    carried = [_carrier(rows, wanted_id) for wanted_id in step.wanted_ids]
    held = [one for one in carried if one is not None]
    figures = {
        "available": sum(1 for one in held if one.taken or one.status == "available"),
        "grabbed": sum(1 for one in held if one.taken),
        "unsearched": sum(1 for one in held if one.status == "pending" and not one.searched and not one.taken),
    }
    return dataclasses.replace(step, counts={**(step.counts or {}), **figures})


def _carrier(rows: Mapping[int, _Row], wanted_id: int) -> _Row | None:
    """The row that speaks for a detected medium: its own, or its season's when that one absorbed it.

    Args:
        rows: The rows read.
        wanted_id: The medium's own row.

    Returns:
        The row; ``None`` when it was dropped with its follow.
    """
    row = rows.get(wanted_id)
    for _ in range(_MAX_HOPS):
        if row is None or row.absorbed_by is None or row.status != "absorbed":
            break
        row = rows.get(row.absorbed_by, row)
    return row


def _rows_of(conn: sqlite3.Connection, wanted_ids: Sequence[int]) -> dict[int, _Row]:
    """Read the detected media's rows, and the season rows that absorbed some of them.

    Args:
        conn: ``acquire.db``, read-only.
        wanted_ids: The media's rows.

    Returns:
        The rows that exist, by id.
    """
    rows: dict[int, _Row] = {}
    asked = set(wanted_ids)
    for _ in range(_MAX_HOPS):
        batch = sorted(asked - rows.keys())
        if not batch:
            break
        for start in range(0, len(batch), _CHUNK):
            chunk = batch[start : start + _CHUNK]
            marks = ", ".join("?" for _ in chunk)
            found = conn.execute(
                "SELECT id, status, grabbed_hash, last_search_at, absorbed_by "
                f"FROM wanted WHERE id IN ({marks})",  # noqa: S608 — marks only, every value is bound
                chunk,
            )
            for wanted_id, status, grabbed_hash, searched_at, absorbed_by in found:
                rows[int(wanted_id)] = _Row(str(status), grabbed_hash is not None, searched_at is not None, absorbed_by)
        asked = {one.absorbed_by for one in rows.values() if one.absorbed_by is not None}
    return rows
