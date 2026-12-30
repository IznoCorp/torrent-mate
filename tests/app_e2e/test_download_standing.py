"""What « En cours » says of a download on the built client, loaded once while the download changes."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

import pytest

from tests.app_e2e.conftest import AppServer

if TYPE_CHECKING:
    from playwright.sync_api import Page, Route, WebSocketRoute

pytestmark = pytest.mark.app_e2e

_TITLE: Final = "An Invented Show"

#: Where a run keeps its screens, for a pull request to show them; none kept without it.
_SCREENS: Final = os.environ.get("APP_E2E_SCREENS")

_RUNGS: Final = ["requested", "searched", "grabbed", "downloading", "arrived", "identified", "shelved", "verified"]

#: Each state the download goes through, and what the card then says.
_STATES: Final = [
    ("running", {"state": "running", "progress": 0.42}, "42 %"),
    ("moved", {"state": "running", "progress": 0.57}, "57 %"),
    ("paused", {"state": "paused", "progress": 0.57}, "paused in qBittorrent"),
    ("still", {"state": "still", "progress": 0.57, "since": time.time() - 900}, "Standing still since"),
    ("silent", {"state": "running", "progress": 0.57, "knownAt": time.time() - 300}, "Last state qBittorrent gave"),
    ("removed", {"state": "removed", "progress": 0.57, "since": time.time() - 60}, "removed from qBittorrent"),
]


def _ladder(download: dict[str, Any]) -> list[dict[str, Any]]:
    """A season's steps, standing on its download.

    Args:
        download: The download.

    Returns:
        The steps, as the server serves them.
    """
    halted = download["state"] in {"paused", "broken", "removed"}
    return [
        {
            "rung": name,
            "state": "done" if place < 3 else "pending" if place > 3 else "waiting" if halted else "now",
            "at": time.time() - 3600 + 60 * place if place < 3 else None,
            **({"download": download} if place == 3 else {}),
        }
        for place, name in enumerate(_RUNGS)
    ]


@pytest.mark.parametrize(("width", "height"), [(390, 844), (1440, 900)])
def test_a_card_left_open_says_each_state_of_its_download(
    app_server: AppServer, signed_in_page: Page, width: int, height: int
) -> None:
    """It said « downloading » with no figure, whatever the torrent became."""
    page = signed_in_page
    page.set_viewport_size({"width": width, "height": height})
    held: dict[str, Any] = {"download": _STATES[0][1]}
    streams: list[WebSocketRoute] = []

    def stream(socket: WebSocketRoute) -> None:
        """Open the page's stream."""
        streams.append(socket)
        socket.send(json.dumps({"type": "ws.hello", "data": {}}))

    def queue(route: Route) -> None:
        """Answer the queue."""
        card = {
            "title": _TITLE,
            "kind": "season",
            "ids": {"tvdb": 41},
            "poster": None,
            "season": 1,
            "episode": None,
            "journeyId": None,
            "acquisitionId": "41",
            "mediaId": None,
            "requesters": [{"id": "somebody", "name": "Somebody Else"}],
            "ladder": _ladder(held["download"]),
        }
        route.fulfill(json={"takeable": [], "inFlight": [card], "blocked": [], "arrivals": [], "outages": []})

    page.context.route_web_socket("**/api/v1/events*", stream)
    page.route("**/api/v1/acquisition/to-handle*", queue)
    page.goto(f"{app_server.origin}/acquisition?tab=now")
    card = page.locator("[data-part='card']", has_text=_TITLE).first
    card.wait_for()
    page.wait_for_load_state("networkidle")

    for told, (name, download, said) in enumerate(_STATES):
        held["download"] = download
        streams[-1].send(json.dumps({"id": f"{told + 1}-0", "type": "DownloadsMoved", "data": {}}))
        card.get_by_text(said).first.wait_for(timeout=3_000)
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        if _SCREENS is not None:
            page.wait_for_timeout(400)
            page.screenshot(path=Path(_SCREENS) / f"download-{name}-{width}.png")
