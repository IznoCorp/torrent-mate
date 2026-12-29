"""The end of an act that waited its turn is said by one tab, however many are open and whichever learns of it first."""

from __future__ import annotations

import json
import time
from typing import TYPE_CHECKING, Any

import pytest

from tests.app_e2e.conftest import AppServer

if TYPE_CHECKING:
    from playwright.sync_api import Page, Route, WebSocketRoute

pytestmark = pytest.mark.app_e2e

#: Keeps every sentence a tab says.
_HEAR = """() => {
  window.heard = [];
  new MutationObserver(() => {
    const said = document.querySelector("#toastmsg")?.textContent;
    if (said && said !== window.heard.at(-1)) window.heard.push(said);
  }).observe(document, { subtree: true, childList: true, characterData: true });
}"""

#: Remembers an act as the tab it was asked in does.
_ASK_HERE = """(uid) => localStorage.setItem("tm-asked-plex-checks",
  JSON.stringify({ [uid]: { kind: "act", title: "", asked: Date.now() / 1000 } }))"""


@pytest.mark.parametrize("asked_here", [True, False], ids=["asked on this device", "asked on another"])
def test_the_end_of_an_act_is_said_by_one_tab_of_the_device_it_was_asked_on(
    app_server: AppServer, signed_in_page: Page, asked_here: bool
) -> None:
    """Two tabs learn of it at the same instant: both said it. One asked on another device is still said by each."""
    act: dict[str, Any] = {
        "uid": "act-1", "verb": "delete_library", "title": "Heat", "state": "queued", "askedAt": time.time(),
        "settledAt": None, "waitReason": None, "outcome": None, "reason": None, "correctionBlock": None,
        "owedUntil": None, "tracker": None, "foldersDeleted": 0, "foldersPartlyDeleted": 0, "plexFollows": False,
        "ref": None, "mediaId": None, "journeyId": None, "decisionId": None, "cancellable": True, "mine": True,
    }  # fmt: skip
    streams: list[WebSocketRoute] = []

    def answer(route: Route) -> None:
        """Serve the act as it stands."""
        route.fulfill(json={"acts": [act]})

    def stream(socket: WebSocketRoute) -> None:
        """Open a tab's stream."""
        streams.append(socket)
        socket.send(json.dumps({"type": "ws.hello", "data": {}}))

    context = signed_in_page.context
    context.route("**/api/v1/acts", answer)
    context.route_web_socket("**/api/v1/events*", stream)
    tabs = [signed_in_page, context.new_page()]
    for tab in tabs:
        with tab.expect_response("**/api/v1/acts"):
            tab.goto(app_server.origin + "/media")
        tab.wait_for_load_state("networkidle")
        tab.evaluate(_HEAR)
    if asked_here:
        tabs[0].evaluate(_ASK_HERE, act["uid"])

    act.update(state="settled", outcome="done", settledAt=time.time())
    for socket in streams[-2:]:
        socket.send(json.dumps({"id": "1-0", "type": "RunSettled", "data": {}}))
    tabs[0].wait_for_timeout(2_000)

    said = [sum("Heat" in one for one in tab.evaluate("window.heard")) for tab in tabs]
    assert sorted(said) == ([0, 1] if asked_here else [1, 1]), said
