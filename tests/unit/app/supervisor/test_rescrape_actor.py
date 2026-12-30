"""Who a rescrape's journal rows say acted (row 536 D20).

The sheet's « Re-scraper » was journaled « par la maintenance », the actor of the Maintenance page's own
commands, beside deletions the same operator made that read « depuis l'interface ». A rescrape signs its rows with
the surface of the ask: the interface for a web request, the command line for a hand command, the maintenance
for anything else.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from rich.console import Console

from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.supervisor import worker
from personalscraper.app.supervisor.execution import rescrape_item
from personalscraper.app.supervisor.model import RunKind, RunOptions, RunRequest, RunTrigger
from personalscraper.core.app_store import ensure_app_schema
from personalscraper.indexer.db import ensure_library_schema
from personalscraper.maintenance.rescraper import LibraryRescrapeResult


class _Journal:
    """A destructive journal that keeps what it is told."""

    def __init__(self) -> None:
        """Start empty."""
        self.rows: list[dict[str, Any]] = []

    def record(self, **row: Any) -> None:
        """Keep one row.

        Args:
            **row: The row's columns.
        """
        self.rows.append(row)

    def reachable(self) -> bool:
        """Answer.

        Returns:
            Always ``True``.
        """
        return True


def _migrated_index(test_config: Any) -> Path:
    """Create the configured indexer DB, migrated.

    Args:
        test_config: The synthetic configuration.

    Returns:
        Its path.
    """
    db_path = test_config.indexer.db_path
    db_path.parent.mkdir(parents=True, exist_ok=True)
    ensure_library_schema(db_path)
    ensure_app_schema(test_config.app_db_path)
    return db_path


def _rescrape_with(test_config: Any, monkeypatch: pytest.MonkeyPatch, **kwargs: Any) -> list[dict[str, Any]]:
    """Run ``rescrape_item`` over a fake engine that journals one row the way the rescraper does.

    Args:
        test_config: The synthetic configuration.
        monkeypatch: The patcher.
        **kwargs: ``rescrape_item``'s own extra arguments.

    Returns:
        The rows the journal was told.
    """
    _migrated_index(test_config)
    journal = _Journal()

    def fake_rescrape(*args: object, **given: Any) -> LibraryRescrapeResult:
        given["journal"].record(op="metadata-refresh", path="/m/Primer (2004)/Primer.nfo", actor="maintenance")
        return LibraryRescrapeResult(
            rescraped_at="2026",
            disk_filter=None,
            category_filter=None,
            only_filter=None,
            dry_run=False,
            fixed_count=1,
            skipped_count=0,
            error_count=0,
            candidate_count=1,
        )

    @contextmanager
    def run_row(config: object, command: str):
        yield MagicMock()

    @contextmanager
    def step_boundary(config: object, settings: object):
        yield SimpleNamespace(event_bus=MagicMock(), provider_registry=MagicMock(), destruction=journal)

    monkeypatch.setattr("personalscraper.maintenance.rescraper.rescrape_library", fake_rescrape)
    rescrape_item(
        test_config,
        MagicMock(),
        42,
        console=Console(quiet=True),
        run_row=run_row,
        step_boundary=step_boundary,
        **kwargs,
    )
    return journal.rows


def test_a_rescrape_signs_its_rows_with_the_surface_that_asked(test_config, monkeypatch: pytest.MonkeyPatch) -> None:
    """The sheet's rescrape is « depuis l'interface »: the actor given replaces the maintenance's."""
    rows = _rescrape_with(test_config, monkeypatch, journal_actor="web")

    assert [(row["op"], row["actor"]) for row in rows] == [("metadata-refresh", "web")]


def test_a_rescrape_nobody_signed_keeps_the_maintenance_actor(test_config, monkeypatch: pytest.MonkeyPatch) -> None:
    """No surface named: the rows keep the actor the rescraper writes."""
    rows = _rescrape_with(test_config, monkeypatch)

    assert [row["actor"] for row in rows] == ["maintenance"]


@pytest.mark.parametrize(
    ("trigger", "actor"),
    [(RunTrigger.WEB, "web"), (RunTrigger.CLI, "cli"), (RunTrigger.SCRAPE_RESOLVE, None), (RunTrigger.SYSTEM, None)],
)
def test_the_worker_names_the_surface_of_the_request(
    test_config, monkeypatch: pytest.MonkeyPatch, trigger: RunTrigger, actor: str | None
) -> None:
    """A web request is the interface, a hand command the command line; any other ask has no surface to name."""
    _migrated_index(test_config)
    request = RunRequest.ask(RunKind.RESCRAPE, trigger, RunOptions(item_id=42), AccountId("account-admin"), 1000.0)
    seen: dict[str, Any] = {}

    def fake(*args: object, **given: Any) -> int:
        seen.update(given)
        return 0

    monkeypatch.setattr(worker, "rescrape_item", fake)

    worker._run_rescrape(test_config, MagicMock(), request)

    assert seen["journal_actor"] == actor


def test_the_run_names_the_medium_it_is_about(test_config, monkeypatch: pytest.MonkeyPatch) -> None:
    """« Nouvelle identification d'un titre » said of which title nothing: the row now holds it, as a passage's does."""
    db_path = _migrated_index(test_config)
    with closing(sqlite3.connect(db_path)) as conn, conn:
        conn.execute(
            "INSERT INTO media_item (id, kind, title, title_sort, category_id, date_created, date_modified)"
            " VALUES (42, 'movie', 'The Varenne Mists', 'varenne', 'movies', 0, 0)"
        )
    given: list[str | None] = []

    def named(uid: object, *, trigger: RunTrigger, options_json: str | None = None) -> None:
        given.append(options_json)

    monkeypatch.setattr(worker, "request_run_row", named)
    monkeypatch.setattr(worker, "rescrape_item", lambda *args, **kwargs: 0)
    for item in (42, 43):
        options = RunOptions(item_id=item)
        request = RunRequest.ask(RunKind.RESCRAPE, RunTrigger.SYSTEM, options, AccountId("account-admin"), 1000.0)
        worker._run_rescrape(test_config, MagicMock(), request)

    assert given == ['{"subject": "The Varenne Mists"}', None], "a title the index does not hold is left to the rescrape"
