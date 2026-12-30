"""What stays open on the built client while something moves elsewhere: loaded once, never loaded again."""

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

_TITLE: Final = "An Invented Film"

#: Where a run keeps its screens, for a pull request to show them; none kept without it.
_SCREENS: Final = os.environ.get("APP_E2E_SCREENS")

_SIZES: Final = [(390, 844), (1440, 900)]


def _rungs(*, filed: bool) -> list[dict[str, Any]]:
    """A journey's steps, one of a download under way or one of a film just filed.

    Args:
        filed: Whether the film is filed.

    Returns:
        The steps, as the server serves them.
    """
    names = ["requested", "searched", "grabbed", "downloading", "arrived", "identified", "shelved", "verified"]
    done = names[: names.index("verified")] if filed else names[:2]
    under_way = names[len(done)]
    return [
        {
            "rung": name,
            "state": "done" if name in done else "now" if name == under_way else "pending",
            "at": time.time() - 3600 + 60 * place if name in done or name == under_way else None,
            "reason": None,
        }
        for place, name in enumerate(names)
    ]


class _Acquisitions:
    """The acquisition reads, answered in the page: what they hold moves, and so does the right to see it."""

    def __init__(self, page: Page) -> None:
        """Answer the reads and hold the page's stream.

        Args:
            page: The page, not opened yet.
        """
        self.filed = False
        self.seen = True
        self._streams: list[WebSocketRoute] = []
        self._told = 0
        page.context.route_web_socket("**/api/v1/events*", self._stream)
        page.route("**/api/v1/acquisition/to-handle*", self._queue)
        page.route("**/api/v1/acquisition/journeys/*", self._journey)

    def _stream(self, socket: WebSocketRoute) -> None:
        """Open the page's stream.

        Args:
            socket: The stream.
        """
        self._streams.append(socket)
        socket.send(json.dumps({"type": "ws.hello", "data": {}}))

    def _queue(self, route: Route) -> None:
        """Answer the queue.

        Args:
            route: The request.
        """
        card = {
            "title": _TITLE,
            "kind": "movie",
            "ids": {"tmdb": 41},
            "poster": None,
            "season": None,
            "episode": None,
            "journeyId": "tunnel-41",
            "acquisitionId": "41",
            "mediaId": None,
            "requesters": [{"id": "somebody", "name": "Somebody Else"}],
            "ladder": _rungs(filed=self.filed),
        }
        cards = [card] if self.seen else []
        route.fulfill(json={"takeable": [], "inFlight": cards, "blocked": [], "arrivals": [], "outages": []})

    def _journey(self, route: Route) -> None:
        """Answer the journey, or refuse it as the server refuses one the account may not see.

        Args:
            route: The request.
        """
        if self.seen:
            route.fulfill(json=_rungs(filed=self.filed))
        else:
            refusal = {"title": "Bad Request", "status": 400, "detail": "", "code": "request.invalid"}
            route.fulfill(status=400, json={**refusal, "params": {"keys": ["journeyId"]}})

    def tell(self, event: str) -> None:
        """Send an event to the page.

        Args:
            event: Its type.
        """
        self._told += 1
        self._streams[-1].send(json.dumps({"id": f"{self._told}-0", "type": event, "data": {}}))


def _keep(page: Page, name: str) -> None:
    """Keep the screen when the run is asked to.

    Args:
        page: The page.
        name: The screen's name.
    """
    if _SCREENS is not None:
        page.wait_for_timeout(600)
        page.screenshot(path=Path(_SCREENS) / f"{name}.png")


@pytest.mark.parametrize(("width", "height"), _SIZES)
def test_a_journey_left_open_climbs_then_closes_when_its_medium_is_hidden(
    app_server: AppServer, signed_in_page: Page, width: int, height: int
) -> None:
    """It said « downloading » to the end of the filing, and named a medium the account could see no more."""
    page = signed_in_page
    page.set_viewport_size({"width": width, "height": height})
    acquisitions = _Acquisitions(page)
    page.goto(f"{app_server.origin}/acquisition?panel=ladder:41")
    sheet = page.locator("#sheetin")
    sheet.get_by_text(_TITLE).first.wait_for()
    page.wait_for_load_state("networkidle")
    before = sheet.inner_text()
    _keep(page, f"journey-before-{width}")

    acquisitions.filed = True
    acquisitions.tell("TunnelProgressed")
    page.wait_for_function(
        "(before) => document.querySelector('#sheetin').innerText !== before", arg=before, timeout=2_000
    )
    _keep(page, f"journey-after-{width}")

    acquisitions.seen = False
    acquisitions.tell("AccountRightsChanged")
    page.get_by_text("Your rights have changed").wait_for(timeout=2_000)
    page.locator("#sheet[data-open]").wait_for(state="detached")
    # THE LIST UNDER IT TOO; the closed sheet keeps its last markup, off the screen.
    page.wait_for_function(
        """(title) => {
          const page = document.body.cloneNode(true);
          page.querySelector('#sheet').remove();
          return !page.textContent.includes(title);
        }""",
        arg=_TITLE,
        timeout=2_000,
    )
    _keep(page, f"rights-withdrawn-{width}")
