"""A pass that fails its job records its step as failed (journeys of 2026-12-25, the run page of a prime).

A prime whose search concluded nothing exits 1, but the search's step was recorded before that, with the
default « success »: the run's page read « échoué » over three steps « faite ». The step is read as the
job's recorder receives it.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import cast

import pytest

from personalscraper.acquire.service import RunSummary
from personalscraper.app.supervisor.acquisition_execution import AcquisitionEngine, run_acquisition_job
from personalscraper.app.supervisor.model import AcquisitionJob, JobKind


@dataclass
class _Searched:
    """What a search pass answers."""

    available: int = 0
    waiting: int = 0
    waiting_tried: int = 0
    waiting_removed: int = 0
    unverified: int = 0
    abandoned: int = 0
    skipped: int = 0
    absorbed: int = 0
    unverified_causes: Mapping[str, int] = field(default_factory=dict)


class _Search:
    """A search pass that answers what it was built with."""

    def __init__(self, searched: _Searched) -> None:
        """Keep the answer.

        Args:
            searched: What every search answers.
        """
        self._searched = searched

    def run_search(self, *, limit: int | None, followed_id: int | None, before_release: bool = False) -> _Searched:
        """Answer the built summary.

        Args:
            limit: The rows asked.
            followed_id: The follow asked.
            before_release: Whether a film ahead of its release is searched too.

        Returns:
            The summary.
        """
        return self._searched


class _Grab:
    """A grab pass that says it was called, and for which follow."""

    def __init__(self) -> None:
        """Hold no call yet."""
        self.asked: list[int | None] = []

    def run(self, **asked: object) -> RunSummary:
        """Take one release.

        Args:
            asked: What the job asked.

        Returns:
            One release taken.
        """
        self.asked.append(cast("int | None", asked.get("followed_id")))
        return RunSummary(grabbed=1)


def _steps(searched: _Searched) -> tuple[int, list[tuple[str, str]]]:
    """Run one search job and return its exit code and the steps it recorded.

    Args:
        searched: What the search answers.

    Returns:
        The exit code, and each step's ``(name, status)``.
    """
    recorded: list[tuple[str, str]] = []

    def record(
        command: str,
        counts: dict[str, int],
        status: str = "success",
        *,
        wanted_ids: object = (),
        reasons: object = (),
    ) -> None:
        """Keep the step.

        Args:
            command: Its name.
            counts: Its numbers.
            status: Its outcome.
            wanted_ids: The rows a detection opened.
            reasons: What the pass has to say.
        """
        recorded.append((command, status))

    engine = AcquisitionEngine(search=_Search(searched), grab=_Grab())  # type: ignore[arg-type]
    code = run_acquisition_job(AcquisitionJob(JobKind.SEARCH, followed_id=1), engine, run_uid="uid", record=record)  # type: ignore[arg-type]
    return code, recorded


def test_a_search_that_concluded_nothing_records_its_step_failed() -> None:
    """Every row unverified: the job exits 1, and the step that failed it says so."""
    code, steps = _steps(_Searched(unverified=2))

    assert code == 1
    assert steps == [("search", "error")]


def test_a_search_that_concluded_records_its_step_done() -> None:
    """A row found and another unverified: the search concluded, the job and its steps succeed."""
    code, steps = _steps(_Searched(available=1, unverified=1))

    assert code == 0
    assert steps == [("search", "success"), ("grab", "success")]


@pytest.mark.parametrize(
    ("followed_id", "available", "taken"),
    [(1, 1, [1]), (1, 0, []), (None, 1, [])],
    ids=["asked by hand", "asked by hand, nothing found", "the schedule's"],
)
def test_a_search_asked_by_hand_takes_at_once_what_it_found(
    followed_id: int | None, available: int, taken: list[int | None]
) -> None:
    """The operator, 2026-12-31: the release found no longer waits for the next scheduled pass, up to twelve hours."""
    grab = _Grab()
    engine = AcquisitionEngine(search=_Search(_Searched(available=available)), grab=grab)  # type: ignore[arg-type]

    code = run_acquisition_job(AcquisitionJob(JobKind.SEARCH, followed_id=followed_id), engine, run_uid="uid")  # type: ignore[arg-type]

    assert (code, grab.asked) == (0, taken)


def test_a_search_that_concluded_nothing_names_its_cause() -> None:
    """Journeys of 2026-12-25: a prime whose search concluded nothing was worded « code de sortie 1 ».

    The job says why it exits 1, as the code its row is closed under.
    """
    from personalscraper.core.run_history_port import RunErrorCode

    causes: list[RunErrorCode] = []
    engine = AcquisitionEngine(search=_Search(_Searched(unverified=2)))  # type: ignore[arg-type]

    code = run_acquisition_job(
        AcquisitionJob(JobKind.SEARCH, followed_id=1),
        engine,
        run_uid="uid",
        on_failure=causes.append,  # type: ignore[arg-type]
    )

    assert (code, causes) == (1, [RunErrorCode.SEARCH_INCONCLUSIVE])
