"""An act kept through a cut of the network: it leaves by itself, once, and what it came to is said and drawn."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from tests.app_e2e.conftest import AppServer

if TYPE_CHECKING:
    from playwright.sync_api import Page, Request, Route

pytestmark = pytest.mark.app_e2e

_SHOW = "/media/tvdb/404040"
_FOLLOWED = "/api/v1/acquisition/followed"


def _refuse_posts(route: Route) -> None:
    """Cut the writes, and let the reads through.

    Args:
        route: The request met.
    """
    if route.request.method == "POST":
        route.abort("connectionfailed")
    else:
        route.fallback()


def _follow_while_cut(page: Page, app_server: AppServer) -> list[Request]:
    """Follow the seeded show from its sheet while its write cannot leave.

    Args:
        page: A signed-in page.
        app_server: The server.

    Returns:
        The follows asked, which grow as they are sent again.
    """
    asked: list[Request] = []
    page.on("request", lambda one: asked.append(one) if one.method == "POST" and one.url.endswith(_FOLLOWED) else None)
    page.goto(app_server.origin + _SHOW)
    page.route(f"**{_FOLLOWED}", _refuse_posts)
    page.locator('[data-part="sheet/actions"] [data-follow]').click()
    page.get_by_text("Offline: the action is kept").wait_for()
    return asked


def test_a_kept_act_leaves_by_itself_once_requests_pass_again(app_server: AppServer, signed_in_page: Page) -> None:
    """Neither offline nor online was announced: it stayed on the device until the page was loaded again."""
    page = signed_in_page
    asked = _follow_while_cut(page, app_server)
    waiting = page.locator('[data-part="sheet/actions"] button[disabled]', has_text="waiting to be sent")
    waiting.wait_for()
    page.wait_for_timeout(3_000)
    page.unroute(f"**{_FOLLOWED}")

    page.get_by_text("“Outer Range” added to your follows").first.wait_for()
    page.locator('[data-part="sheet/actions"] :is([data-pause], [data-pause-own])').first.wait_for()
    tried = len(asked)
    page.wait_for_timeout(6_000)
    assert len(asked) == tried
    assert len({one.headers["idempotency-key"] for one in asked}) == 1


def test_a_kept_act_is_still_drawn_as_waiting_after_a_reload_without_the_network(
    app_server: AppServer, signed_in_page: Page
) -> None:
    """The sheet said « inactive » and offered « Follow » over a follow kept on the device."""
    page = signed_in_page
    _follow_while_cut(page, app_server)
    page.reload()

    page.locator('[data-part="sheet/actions"] button[disabled]', has_text="waiting to be sent").wait_for()
    assert page.locator("[data-follow]").count() == 0


@pytest.mark.parametrize("late", [False, True], ids=["read at once", "read late"])
def test_a_follow_kept_through_a_cut_is_drawn_and_said_after_a_reload(
    app_server: AppServer, signed_in_page: Page, late: bool
) -> None:
    """The show was followed, and its sheet said « inactive » and offered « Follow » until another reload."""
    page = signed_in_page
    asked = _follow_while_cut(page, app_server)
    page.unroute(f"**{_FOLLOWED}")

    # WHAT THE FOLLOWS WERE BEFORE THE WRITE, landing after it: a read under way when the kept act leaves.
    def answer_late(route: Route) -> None:
        """Answer the first read of the follows with what they were when it was asked."""
        if route.request.method != "GET" or page.evaluate("window.readLate"):
            return route.fallback()
        page.evaluate("window.readLate = true")
        before = route.fetch()
        page.wait_for_timeout(1_500)
        return route.fulfill(response=before)

    if late:
        page.route(f"**{_FOLLOWED}*", answer_late)
    page.reload()

    page.locator('[data-part="sheet/actions"] :is([data-pause], [data-pause-own])').first.wait_for()
    page.get_by_text("“Outer Range” added to your follows").first.wait_for()
    # The late read lands before anything is concluded: left in flight, it failed in the test that came next.
    page.unroute_all(behavior="wait")
    assert page.locator("[data-follow]").count() == 0
    assert len({one.headers["idempotency-key"] for one in asked}) == 1
    assert len(asked) == 2
