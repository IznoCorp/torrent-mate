"""A film the library holds, asked again: the « + » screen and the sheet say what the server says, while they stand."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from tests.app_e2e.conftest import AppServer

if TYPE_CHECKING:
    from playwright.sync_api import Page, WebSocketRoute

pytestmark = pytest.mark.app_e2e

_FILM = "tmdb:949"

#: How long the interface lets what it has just drawn settle before it takes a tap there.
_SETTLED_MS = 800


def _titles(page: Page) -> list[str]:
    """The results on screen, in their order.

    Args:
        page: The page.

    Returns:
        What each card's panel is opened by, and its title.
    """
    return page.locator('[data-part="result/list"] [data-panel^="add:"]').all_inner_texts()


def test_a_replacement_given_up_elsewhere_is_offered_again_in_its_place(
    app_server: AppServer, signed_in_page: Page
) -> None:
    """The screen kept its own list of what it asked, and said « asked » for as long as the page lived."""
    page = signed_in_page
    streams: list[WebSocketRoute] = []

    def stream(socket: WebSocketRoute) -> None:
        """Open a page's stream."""
        streams.append(socket)
        socket.send(json.dumps({"type": "ws.hello", "data": {}}))

    page.context.route_web_socket("**/api/v1/events*", stream)
    page.goto(f"{app_server.origin}/add?q=heat")
    page.locator('[data-panel="add:0"]').first.click()
    act = page.locator('[data-replace="0"]')
    act.wait_for()
    order = _titles(page)
    page.wait_for_timeout(_SETTLED_MS)
    act.click()
    page.get_by_role("dialog").wait_for()
    page.wait_for_timeout(_SETTLED_MS)
    with page.expect_response(lambda one: one.url.endswith("/acquisition/replacements")) as asked:
        page.get_by_role("dialog").get_by_role("button", name="Replace", exact=True).click()
    assert asked.value.ok, asked.value.text()

    # ITS SHEET leads to the request, and offers no second one.
    sheet = page.context.new_page()
    sheet.goto(f"{app_server.origin}/media/tmdb/949")
    sheet.locator('[data-part="sheet/action"][data-panel]').wait_for()
    assert sheet.locator("[data-replacefilm]").count() == 0

    page.locator('[data-panel="add:0"]').first.click()
    page.locator('[data-replace="0"]:disabled').wait_for()
    # GIVEN UP FROM ANOTHER DEVICE, this panel open.
    gone = page.request.delete(
        f"{app_server.origin}/api/v1/acquisition/followed/{_FILM}",
        headers={"Origin": app_server.origin, "Idempotency-Key": "give-it-up"},
    )
    assert gone.ok, gone.text()
    for one in streams:
        one.send(json.dumps({"id": "1-0", "type": "SeriesUnfollowed", "data": {}}))

    page.locator('[data-replace="0"]:not(:disabled)').wait_for()
    assert _titles(page) == order
    sheet.locator('[data-replacefilm="949"]').wait_for()
