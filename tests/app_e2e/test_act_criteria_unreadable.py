"""A request whose stored criteria cannot be read: searched, it stays queued, nothing crashes and nothing is taken.

A film is added from its sheet, its request's criteria are broken in the store, and the worker runs the searches the
taps queued (:mod:`tests.app_e2e.taking_world`). No screen names the cause: it is a log line alone, a known gap. What
this proves is the rest: every screen still draws, the request is kept, and the search asked by hand says it asked no
tracker. The title and the release are invented.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from typing import TYPE_CHECKING, Final

import pytest

from personalscraper.conf.models.config import Config
from tests.app_e2e.conftest import AppServer
from tests.app_e2e.panel_world import screen
from tests.app_e2e.several_world import streaming
from tests.app_e2e.taking_world import FILM, FILM_ID, Client, client, film_release, wanted, work

if TYPE_CHECKING:
    from playwright.sync_api import Browser

pytestmark = pytest.mark.app_e2e

__all__ = ["client"]

_CARD: Final = '[data-part="card"]'
_BROKEN: Final = "{broken"


def test_a_request_with_unreadable_criteria_is_kept_and_every_screen_still_draws(
    client: Client, app_server: AppServer, browser: Browser, test_config: Config
) -> None:
    """Searched twice: pending still, nothing taken, and no read of any screen fails."""
    play = streaming(test_config, client)
    play.member()
    release = film_release(size_gb=8, freeleech=True)

    with screen(browser, app_server, app_server.owner_session, "criteria-unreadable") as view:
        failed: list[tuple[int, str]] = []
        view.page.on("response", lambda seen: failed.append((seen.status, seen.url)) if seen.status >= 500 else None)
        view.go(f"/media/tmdb/{FILM_ID}?kind=movie")
        view.tap('[data-part="media/add"]')
        view.until(f"“{FILM}” added to your list")
        assert test_config.acquire.db_path is not None
        with closing(sqlite3.connect(test_config.acquire.db_path)) as conn, conn:
            assert conn.execute("UPDATE wanted SET criteria_json = ?", (_BROKEN,)).rowcount == 1
        assert work(play, [release]) == [0]

        view.go("/acquisition?tab=follows")
        view.until(FILM, "1 waiting · inconclusive.", "Not verified", part=_CARD)
        view.keep("follows")
        view.tap(_CARD)
        view.until("Not verified", "Search now", "1 waiting · inconclusive.", part="#sheetin")
        view.keep("panel")
        view.page.locator("#sheetin").get_by_role("button", name="Search now").click()
        view.until(f"“{FILM}”: search queued")
        assert work(play, [release]) == [0]
        view.until(f"“{FILM}”: no tracker was asked.")
        view.keep("searched-by-hand")

        view.go("/acquisition?tab=now")
        view.until(FILM, "choosing the release", part=_CARD)
        view.go("/acquisition?tab=todo")
        view.until("Nothing is blocked.")
        view.go(f"/media/tmdb/{FILM_ID}?kind=movie")
        view.until(FILM, "See the acquisition in progress")

    assert failed == []
    assert [(row["status"], row["criteria_json"], row["attempts"]) for row in wanted(play)] == [("pending", _BROKEN, 2)]
    assert client.progress == {}
