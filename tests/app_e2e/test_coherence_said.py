"""The nightly check of what the screens say, run by the worker and read in System: clean, an anomaly, a silent client."""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import TYPE_CHECKING, Final

import pytest

from personalscraper.api.torrent import _factory
from personalscraper.app.accounts.ids import AccountId
from personalscraper.app.store.store import AppStore
from personalscraper.app.supervisor import worker
from personalscraper.app.supervisor.model import RunKind, RunRequest, RunTrigger, ScheduledJob
from personalscraper.conf.models.config import Config
from personalscraper.core.sqlite import apply_migrations
from tests.app_e2e.conftest import AppServer

if TYPE_CHECKING:
    from playwright.sync_api import Page

pytestmark = pytest.mark.app_e2e

_MIGRATIONS: Final = Path(__file__).resolve().parents[2] / "personalscraper" / "acquire" / "migrations"

#: Each world: whether the client answers, whether a follow carries no id, what the passage then says.
_WORLDS: Final = {
    "clean": (True, False, ["Nothing found.", "not read at night"]),
    "anomaly": (True, True, ["1 anomaly found.", "Follow with no identifier, which detection skips (1): Invented Show"]),
    "silent": (False, False, ["The torrent client could not be read"]),
}


class _Client:
    """A torrent client that holds nothing."""

    def get_all_hashes(self) -> set[str]:
        """Answer no torrent.

        Returns:
            The empty set.
        """
        return set()


def _run_the_check(config: Config) -> None:
    """Have the worker run the job as the scheduler asks it.

    Args:
        config: The configuration the server serves.
    """
    store = AppStore(config.app_db_path)
    try:
        request = RunRequest.ask(
            RunKind.JOB, RunTrigger.SCHEDULE, ScheduledJob("coherence-check"), AccountId("account-a"), 100.0
        )
        store.runs.insert(request)
        request.admit(os.getpid(), 100.0)
        store.runs.save(request)
        assert worker.run_request(request.uid, config=config, settings=object(), store=store) == 0  # type: ignore[arg-type]
    finally:
        store.close()


@pytest.mark.parametrize("world", list(_WORLDS))
def test_system_says_what_the_nightly_check_found(
    world: str, test_config: Config, app_server: AppServer, signed_in_page: Page, monkeypatch: pytest.MonkeyPatch
) -> None:
    """System lists the job and its passage, which says it rightly on a phone and on a desktop."""
    answers, anomaly, said = _WORLDS[world]

    def build(*_args: object, **_kwargs: object) -> _Client:
        """Stand for the configured client."""
        if not answers:
            raise ConnectionError("silent")
        return _Client()

    monkeypatch.setattr(_factory, "build_active_torrent_client", build)
    assert test_config.acquire.db_path is not None
    with closing(sqlite3.connect(test_config.acquire.db_path)) as conn:
        apply_migrations(conn, _MIGRATIONS)
        if anomaly:
            conn.execute(
                "INSERT INTO followed_series (id, media_ref_json, title, active, kind, added_at, poster_url) "
                "VALUES (1, ?, 'Invented Show', 1, 'movie', 0, 'https://example.invalid/p.jpg')",
                (json.dumps({}),),
            )
        conn.commit()
    _run_the_check(test_config)
    page = signed_in_page
    captures = os.environ.get("COHERENCE_CAPTURES")

    for width, height in ((390, 844), (1440, 900)):
        page.set_viewport_size({"width": width, "height": height})
        page.goto(app_server.origin + "/system?section=schedulers")
        row = page.get_by_text("Checking what the screens say").first
        row.wait_for()
        row.scroll_into_view_if_needed()
        if captures:
            page.screenshot(path=f"{captures}/{world}-jobs-{width}.png")
        # The job's row says how its last pass ended; the passage, opened from the runs, says what it found.
        page.goto(app_server.origin + "/system?section=runs")
        passage = page.get_by_text("Checking what the screens say").first
        passage.wait_for()
        if captures:
            page.screenshot(path=f"{captures}/{world}-runs-{width}.png")
        passage.click()
        page.locator('[data-part="run/coherence"]').wait_for()
        body = page.locator("body").inner_text()
        for words in said:
            assert words in body
        assert "Nothing found." not in body or world == "clean"
        if captures:
            # The page slides in: a capture is taken once it has settled.
            page.wait_for_timeout(1_000)
            page.screenshot(path=f"{captures}/{world}-run-{width}.png", full_page=True)
