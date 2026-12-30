"""What became of the media a detection opened: found available, taken, or not searched yet.

A detection opens the wanted rows of what is new and records their ids on its step (``wanted_ids``). A check a
person asked searches and grabs them at once; after a scheduled detection, the scheduled passes take it from
there, minutes or hours later. The figures « X détectés, Y disponibles, Z récupérés » are therefore read here,
from those very rows, at each reading of the run, one still running included: they say what the passes really did
for these media, and start none.

- ``available``: a search found a release that can be taken, whether it has been taken since or not;
- ``grabbed``: a release was taken;
- ``unsearched``: no search has reached the medium yet, so the two figures above cannot speak for it.

An episode its season absorbed is read from the season's row, whose release brings it.

What was searched and is not taken says why (``not_taken``): what the search refused (the size ceiling, a
freeleech-only tracker, the language…), why the grab took nothing, or that the trackers did not answer.
"""

from __future__ import annotations

import dataclasses
import sqlite3
from collections.abc import Mapping, Sequence
from contextlib import closing
from pathlib import Path
from typing import Final

from personalscraper.acquire.domain import grab_failure_of, was_searched
from personalscraper.acquire.refusals import SearchRefusals
from personalscraper.app.history.run_reader import NotTaken, PipelineStepRecord, RunRow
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
#: The outcome of a search that found a release to take.
_FOUND: Final = "available"


@dataclasses.dataclass(frozen=True)
class _Row:
    """What the figures read of one wanted row.

    Attributes:
        status: Where it stands.
        taken: Whether it holds the torrent of a release taken.
        searched: Whether a search ever reached it.
        absorbed_by: The season row that carries it, if any.
        outcome: What its last search concluded, if one did.
        found: How many releases that search kept; ``None`` when it concluded nothing.
        refusals: What that search refused, as stored.
        grab_reason: Why its last grab took nothing, if one was tried.
    """

    status: str
    taken: bool
    searched: bool
    absorbed_by: int | None
    outcome: str | None = None
    found: int | None = None
    refusals: str | None = None
    grab_reason: str | None = None

    @property
    def available(self) -> bool:
        """Whether a search found it a release: taken since, waiting to be, or being taken right now."""
        return self.taken or self.status == _FOUND or (self.status == "searching" and self.outcome == _FOUND)

    @property
    def unsearched(self) -> bool:
        """Whether no search has concluded on it yet: none started, or its first one is running right now."""
        waiting = self.status == "pending" and not self.searched
        return not self.taken and (waiting or (self.status == "searching" and self.outcome is None))


def with_what_became(acquire_db: Path, row: RunRow) -> RunRow:
    """Add to a detection's step what the search and grab passes did for the media it opened.

    Args:
        acquire_db: ``acquire.db``, opened read-only.
        row: A run as ``pipeline_run`` holds it.

    Returns:
        The run with ``available``, ``grabbed`` and ``unsearched`` in its detection's counts, and beside them why
        what was searched is not taken; the run itself when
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
        "available": sum(1 for one in held if one.available),
        "grabbed": sum(1 for one in held if one.taken),
        "unsearched": sum(1 for one in held if one.unsearched),
    }
    return dataclasses.replace(step, counts={**(step.counts or {}), **figures}, not_taken=_not_taken(held))


def _not_taken(rows: Sequence[_Row]) -> tuple[NotTaken, ...]:
    """Why the media searched and still waiting are not taken, one entry per cause.

    Args:
        rows: The rows that speak for the detected media.

    Returns:
        The causes, the most frequent first. Two searches the same demands refused are one cause, their counts
        summed.
    """
    causes: dict[object, NotTaken] = {}
    for one in rows:
        if one.taken or not one.searched or one.status not in ("pending", _FOUND):
            continue
        failure = grab_failure_of(one.grab_reason)
        refusals = None if one.status == _FOUND else SearchRefusals.from_json(one.refusals)
        if refusals is not None and one.found is None:
            refusals = refusals.of_unconcluded_search()
        key: object
        if failure is not None:
            key, mine = ("grab", failure), NotTaken(1, grab_failure=failure)
        elif one.status == _FOUND:
            # Found, and no grab was tried yet: nothing refused it, so nothing is said of it.
            continue
        elif refusals is not None:
            key = (
                "refused",
                refusals.raw == 0,
                frozenset(refusals.causes),
                refusals.accepted_audio,
                refusals.max_release_size_gb,
                refusals.max_release_size_for,
                refusals.freeleech_only_trackers,
            )
            mine = NotTaken(1, refusals=refusals)
        elif one.found is None:
            key, mine = "inconclusive", NotTaken(1, inconclusive=True)
        else:
            key, mine = "nothing", NotTaken(1)
        held = causes.get(key)
        causes[key] = mine if held is None else _together(held, mine)
    return tuple(sorted(causes.values(), key=lambda cause: -cause.count))


def _together(held: NotTaken, more: NotTaken) -> NotTaken:
    """Two media one cause holds back, as one entry.

    Args:
        held: The entry so far.
        more: One more, of the same cause.

    Returns:
        The entry; what the two searches found and refused is summed.
    """
    summed = held.refusals
    if held.refusals is not None and more.refusals is not None:
        mine, theirs = held.refusals, more.refusals
        summed = dataclasses.replace(
            mine,
            raw=mine.raw + theirs.raw,
            causes={cause: count + theirs.causes.get(cause, 0) for cause, count in mine.causes.items()},
        )
    return dataclasses.replace(held, count=held.count + more.count, refusals=summed)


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
                "SELECT id, status, grabbed_hash, last_search_at, absorbed_by, last_search_outcome, last_search_found,"  # noqa: S608
                # A search made since a failed grab says its own verdict: the grab's reason is then history.
                " last_search_refusals_json,"
                " CASE WHEN last_grab_at >= COALESCE(last_search_at, 0) THEN last_grab_reason END"
                f" FROM wanted WHERE id IN ({marks})",
                chunk,
            )
            for wanted_id, status, grabbed_hash, searched_at, absorbed_by, outcome, *rest in found:
                searched = was_searched(searched_at, outcome)
                rows[int(wanted_id)] = _Row(
                    str(status), grabbed_hash is not None, searched, absorbed_by, outcome, *rest
                )
        asked = {one.absorbed_by for one in rows.values() if one.absorbed_by is not None}
    return rows
