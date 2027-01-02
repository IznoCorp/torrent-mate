"""A film asked for, refused by the size ceiling, then by the free-only list: each time named on every screen.

The film is added from its sheet on the built application over the real v1 server, and the searches that follow run
through the worker's body with the real detection, search and grab (:mod:`tests.app_e2e.taking_world`). The title
and the releases are invented.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

import pytest

from personalscraper.acquire.cost_limits import CostLimits
from personalscraper.conf.models.config import Config
from tests.app_e2e.conftest import AppServer
from tests.app_e2e.panel_world import Screen, screen
from tests.app_e2e.several_world import streaming
from tests.app_e2e.taking_world import FILM, FILM_ID, Client, client, film_release, wanted, work

if TYPE_CHECKING:
    from playwright.sync_api import Browser

pytestmark = pytest.mark.app_e2e

__all__ = ["client"]

_CARD: Final = '[data-part="card"]'
_SHEET: Final = f"/media/tmdb/{FILM_ID}?kind=movie"


def _search_again(view: Screen) -> None:
    """Swipe the film's card open and tap its « Search »."""
    view.go("/acquisition?tab=follows")
    view.until(FILM, part=_CARD)
    view.page.wait_for_timeout(700)
    box = view.page.locator(_CARD).last.bounding_box()
    assert box is not None
    middle = box["y"] + box["height"] / 2
    view.page.mouse.move(box["x"] + 40, middle)
    view.page.mouse.down()
    view.page.mouse.move(box["x"] + 300, middle, steps=20)
    view.page.mouse.up()
    view.keep("swiped")
    view.tap('[data-swipeact="chercher"]')


def test_a_film_over_the_ceiling_then_off_the_free_list_says_which_each_time(
    client: Client,
    app_server: AppServer,
    browser: Browser,
    test_config: Config,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Refused above 2 GB; the ceiling gone, refused on a tracker taken for its free releases only."""
    monkeypatch.setattr(test_config.acquire, "max_film_size_gb", 2.0)
    play = streaming(test_config, client)
    play.member()

    with screen(browser, app_server, app_server.owner_session, "film-refused") as view:
        view.go(_SHEET)
        view.tap('[data-part="media/add"]')
        view.until(f"“{FILM}” added to your list")
        assert work(play, [film_release(size_gb=8, freeleech=False)], limits=CostLimits(max_film_gb=2.0)) == [0]
        said = "Searched: 1 release above the maximum size of a film (2 GB)."
        view.go(_SHEET)
        view.until("Download above 2 GB", "See the request")
        view.keep("ceiling-sheet")
        view.go("/acquisition?tab=follows")
        view.until("1 waiting · above 2 GB", "Waiting for a torrent", part=_CARD)
        view.keep("ceiling-follows")
        view.tap(_CARD)
        view.until(said, "Open the maximum size of a film", part="#sheetin")
        view.keep("ceiling-panel")
        view.go("/acquisition?tab=todo")
        view.until(said, "above 2 GB", part=_CARD)
        view.keep("ceiling-todo")
        view.go("/acquisition?tab=now")
        view.until("Nothing in progress.")
        assert [(row["status"], row["grabbed_hash"]) for row in wanted(play)] == [("pending", None)]
        assert client.progress == {}

        monkeypatch.setattr(test_config.acquire, "max_film_size_gb", None)
        monkeypatch.setattr(test_config.acquire, "freeleech_only_trackers", ["c411"])
        _search_again(view)
        limits = CostLimits(freeleech_only=frozenset({"c411"}))
        assert work(play, [film_release(size_gb=8, freeleech=False)], limits=limits) == [0]
        said = "Searched: 1 release not freeleech on C411."
        view.go(_SHEET)
        view.until("Download not freeleech", "See the request", gone=("above 2 GB",))
        view.keep("free-sheet")
        view.go("/acquisition?tab=follows")
        view.until("1 waiting · not freeleech", "Waiting for a torrent", part=_CARD, gone=("above",))
        view.keep("free-follows")
        view.tap(_CARD)
        view.until(said, "Open the freeleech rule", "2 searches", part="#sheetin", gone=("above 2 GB",))
        view.keep("free-panel")
        view.go("/acquisition?tab=todo")
        view.until(said, "not freeleech", part=_CARD, gone=("above",))
        view.keep("free-todo")

    assert [(row["status"], row["grabbed_hash"], row["attempts"]) for row in wanted(play)] == [("pending", None, 2)]
    assert client.progress == {}
