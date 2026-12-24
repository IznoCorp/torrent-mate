"""The ``catalogue`` job settles ``error`` when every show it tried failed (audit J-12).

A job that answered code 0 with nothing refreshed and every attempt failed read ``success`` on its
row: a provider outage or a locked store went unseen until a screen showed a stale catalogue.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

from personalscraper.acquire.catalogue import CatalogueRefreshReport
from personalscraper.app.jobs import catalogue
from personalscraper.conf.models.config import Config
from personalscraper.core.event_bus import EventBus


class _Row:
    """A run row that remembers the counts it was given."""

    def __init__(self) -> None:
        self.counts: list[dict[str, int]] = []

    def record_counts(self, counts: dict[str, int]) -> None:
        """Remember one set of counts."""
        self.counts.append(counts)


def _boundary(context: SimpleNamespace) -> Any:
    """A ``step_boundary`` that opens *context* and nothing else."""

    @contextmanager
    def opened(*_args: object, **_kwargs: object) -> Iterator[SimpleNamespace]:
        yield context

    return opened


def _run(test_config: Config, tmp_path: Path, report: CatalogueRefreshReport) -> tuple[Any, _Row]:
    """Run the job over a refresh that answers *report*."""
    test_config.acquire.db_path = tmp_path / "acquire.db"
    test_config.indexer.db_path = tmp_path / "library.db"
    (tmp_path / "library.db").touch()
    row = _Row()
    result = catalogue.run(
        test_config,
        MagicMock(),
        event_bus=EventBus(),
        row=row,
        step_boundary=_boundary(SimpleNamespace(provider_registry=MagicMock(), event_bus=EventBus())),
        refresh=MagicMock(return_value=report),
    )
    return result, row


def test_a_run_in_which_every_show_tried_failed_gives_1_with_its_counts(test_config: Config, tmp_path: Path) -> None:
    """Three shows tried, none refreshed: the row ends ``error``, and still says what the run did."""
    result, row = _run(test_config, tmp_path, CatalogueRefreshReport(refreshed=0, failed=3, skipped=1, remaining=2))

    counts = {"refreshed": 0, "failed": 3, "skipped": 1, "remaining": 2}
    assert (result.code, result.counts) == (1, counts)
    assert row.counts == [counts]


@pytest.mark.parametrize(
    "report",
    [
        CatalogueRefreshReport(refreshed=0, failed=0, skipped=0, remaining=0),
        CatalogueRefreshReport(refreshed=0, failed=0, skipped=3, remaining=0),
        CatalogueRefreshReport(refreshed=1, failed=5, skipped=0, remaining=0),
    ],
    ids=["nothing-due", "only-skipped", "one-refreshed-of-six"],
)
def test_a_run_that_tried_nothing_or_refreshed_one_gives_0(
    test_config: Config, tmp_path: Path, report: CatalogueRefreshReport
) -> None:
    """Nothing due, shows skipped for want of a provider, or one show refreshed: still a success."""
    result, _row = _run(test_config, tmp_path, report)

    assert result.code == 0
