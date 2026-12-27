"""What a restart does to the work under way: which of it goes on, and which the restart stops.

A restart takes the supervisor, whose workers run the requests. What becomes of them is PM2's
``treekill`` of that app, read as PM2 has it now and never as the committed file declares it: the two
differed on dev, where the restart killed a running ``library-index`` its question had said nothing of.

- ``treekill`` off: the supervisor alone stops, its workers go on and the next supervisor adopts them;
- ``treekill`` on: every worker stops with it. A tunnel is asked again and climbs on from its rung;
  any other request is settled ``killed`` and nothing starts it again.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum

from personalscraper.app.supervisor.model import MaintenanceJob, RunKind, RunRequest


class RestartFate(StrEnum):
    """What becomes of a request under way when the supervisor restarts."""

    #: It is not touched.
    CONTINUES = "continues"
    #: It is cut, then taken up where it was.
    RESUMES = "resumes"
    #: It is cut, and nothing starts it again.
    STOPPED = "stopped"
    #: PM2 did not answer: it may be cut.
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class WorkUnderWay:
    """One request under way, and what a restart does to it.

    Attributes:
        kind: What it runs.
        command: The maintenance action or the scheduled job it runs; ``None`` for any other kind.
        dry_run: Whether it is a trial, which writes nothing.
        fate: What becomes of it.
    """

    kind: RunKind
    command: str | None
    dry_run: bool
    fate: RestartFate


def work_under_way(running: Iterable[RunRequest], *, takes_workers: bool | None) -> tuple[WorkUnderWay, ...]:
    """Say of each running request what a restart does to it.

    Args:
        running: The requests under way.
        takes_workers: Whether stopping the supervisor stops its workers; ``None`` when PM2 does not say.

    Returns:
        One line per request, in the order given.
    """
    return tuple(_line(request, takes_workers) for request in running)


def _line(request: RunRequest, takes_workers: bool | None) -> WorkUnderWay:
    """Say what a restart does to one request.

    Args:
        request: The request.
        takes_workers: Whether stopping the supervisor stops its workers; ``None`` when unknown.

    Returns:
        Its line.
    """
    command, dry_run = None, False
    if request.kind in (RunKind.MAINTENANCE, RunKind.JOB):
        asked = request.asked_job
        command = asked.action if isinstance(asked, MaintenanceJob) else asked.job
        dry_run = isinstance(asked, MaintenanceJob) and asked.dry_run
    elif request.kind in (RunKind.PIPELINE, RunKind.RESCRAPE):
        dry_run = request.options.dry_run
    if takes_workers is None:
        fate = RestartFate.UNKNOWN
    elif not takes_workers:
        fate = RestartFate.CONTINUES
    else:
        fate = RestartFate.RESUMES if request.kind is RunKind.TUNNEL else RestartFate.STOPPED
    return WorkUnderWay(kind=request.kind, command=command, dry_run=dry_run, fate=fate)
