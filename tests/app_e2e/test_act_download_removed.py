"""A running download removed from the Trackers page: every screen says it left, and that it is sought again.

A film is added from its sheet, the worker takes a release for it, and the torrent is removed from its panel while it
downloads (:mod:`tests.app_e2e.taking_world`). The title and the release are invented.
"""

from __future__ import annotations

import json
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
_SHEET: Final = f"/media/tmdb/{FILM_ID}?kind=movie"
_GONE: Final = "The download was gone before it was filed: searching for a release again."


def test_a_running_download_removed_is_said_gone_on_every_screen(
    client: Client, app_server: AppServer, browser: Browser, test_config: Config
) -> None:
    """Removed at 40 %: no screen says it still downloads, nor that the search found nothing."""
    play = streaming(test_config, client)
    play.member()
    with play.library() as index:  # a full scan has read every disk: the library can say what it holds
        index.conn.execute(
            "INSERT INTO scan_run (mode, status, started_at, finished_at, generation, stats_json)"
            " VALUES ('full', 'ok', 1, 2, 1, ?)",
            (json.dumps({"disks_unfinished": []}),),
        )
    with play.acquire() as store:
        store.mark_compared()  # the seed sweep has read this store against the client

    with screen(browser, app_server, app_server.owner_session, "download-removed") as view:
        view.go(_SHEET)
        view.tap('[data-part="media/add"]')
        view.until(f"“{FILM}” added to your list")
        assert work(play, [film_release(size_gb=8, freeleech=True)]) == [0]
        (info_hash,) = client.progress
        view.go("/acquisition?tab=now")
        view.until(FILM, "downloading · 40%", part=_CARD)

        view.go("/trackers")
        view.tap(_CARD)
        view.tap("#sheetin [data-torrent-remove]")
        view.until("Remove from qBittorrent?", "Its files stay on the disk unless you tick the box.")
        view.keep("confirm")
        view.page.get_by_role("button", name="Remove", exact=True).last.click()
        view.until(f"“{FILM}” left qBittorrent.", "Nothing in progress on any tracker.")
        view.keep("removed")
        assert client.deleted == [(info_hash, False)]

        view.go("/acquisition?tab=now")
        view.until(FILM, "removed from qBittorrent", "Searched again once confirmed", part=_CARD, gone=("downloading",))
        view.keep("in-progress")
        view.go("/acquisition?tab=follows")
        view.until(_GONE, part=_CARD, gone=("nothing found", "Being acquired"))
        view.keep("follows")
        view.tap(_CARD)
        view.until("Removed from qBittorrent", part="#sheetin", gone=("nothing found", "Being acquired"))
        view.page.locator("#sheetin").get_by_role("button", name="Search now").first.wait_for()
        assert view.page.locator("#sheetin").get_by_role("button", name="Search now").count() == 1
        view.keep("panel")
        view.go(_SHEET)
        view.until(FILM, "See the request", gone=("Download in progress",))
        view.keep("sheet")
        view.go("/acquisition?tab=todo")
        view.until("Nothing is blocked.")

    # The request keeps its torrent until the removal is confirmed; the engine then queues it again by itself.
    assert [(row["status"], row["grabbed_hash"]) for row in wanted(play)] == [("grabbed", info_hash)]
    with play.acquire() as store:
        reading = store.download_readings.get(info_hash)
        assert reading is not None and reading.removed_at is not None
        assert store.seed.find_active_by_hash(info_hash) is None
