"""What a member meets of what its rights do not open, on the built client: nothing, whatever the way there."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

import pytest

from tests.app_e2e.conftest import AppServer

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from playwright.sync_api import Page, Route, WebSocketRoute

pytestmark = pytest.mark.app_e2e

#: Where a run keeps its screens, for a pull request to show them; none kept without it.
_SCREENS: Final = os.environ.get("APP_E2E_SCREENS")

_SIZES: Final = [(390, 844), (1440, 900)]

_MEMBER: Final = ["library.read", "acquisition.request", "acquisition.follow"]

#: Every address a member's rights do not open, pages then the screens over them.
_CLOSED: Final = (
    "/trackers",
    "/system",
    "/maintenance",
    "/settings",
    "/accounts",
    "/settings/ranking",
    "/accounts/new",
    "/accounts/roles/new",
)

_TITLE: Final = "An Invented Show"

#: What is said as a page leaves with its right.
_PAGE_GONE: Final = "Your rights have changed: this page is no longer available."


@pytest.fixture(autouse=True)
def _answers_ended(signed_in_page: Page) -> Iterator[None]:
    """Let every answer under way end before the page closes.

    The page asks who is signed in again as it is told its rights moved: an answer cut by the closing page raised
    in the setup of the test that followed, which had nothing to do with it.

    Args:
        signed_in_page: The test's page.

    Yields:
        Nothing, for the test's time.
    """
    yield
    signed_in_page.unroute_all(behavior="wait")


class _Member:
    """The signed-in account read as a member's: its rights move, and the page is told."""

    def __init__(self, page: Page) -> None:
        """Answer the account's read and hold the page's stream.

        Args:
            page: The page, not opened yet.
        """
        self.rights = list(_MEMBER)
        self._streams: list[WebSocketRoute] = []
        self._told = 0
        page.context.route_web_socket("**/api/v1/events*", self._stream)
        page.route("**/api/v1/auth/me", self._me)

    def _stream(self, socket: WebSocketRoute) -> None:
        """Open the page's stream.

        Args:
            socket: The stream.
        """
        self._streams.append(socket)
        socket.send(json.dumps({"type": "ws.hello", "data": {}}))

    def _me(self, route: Route) -> None:
        """Answer who is signed in, on a member's role.

        Args:
            route: The request.
        """
        account = route.fetch().json()
        role = {"id": "member", "name": "Member", "kind": "ordinary", "rights": self.rights}
        route.fulfill(json={**account, "name": "Somebody", "email": "somebody@example.org", "role": role})

    def move(self, *rights: str) -> None:
        """Give the member exactly these rights, and tell the page.

        Args:
            rights: The rights.
        """
        self.rights = list(rights)
        self._told += 1
        event = {"id": f"{self._told}-0", "type": "AccountRightsChanged", "data": {}}
        self._streams[-1].send(json.dumps(event))


def _keep(page: Page, name: str) -> None:
    """Keep the screen when the run is asked to.

    Args:
        page: The page.
        name: The screen's name.
    """
    if _SCREENS is not None:
        page.wait_for_timeout(600)
        page.screenshot(path=Path(_SCREENS) / f"{name}.png")


def _one_follow(page: Page, seen: Callable[[], bool]) -> None:
    """Answer the follows with one show's, its sheet served to whoever reads the library.

    Args:
        page: The page.
        seen: Whether the account sees it now.
    """
    show: dict[str, Any] = {"title": _TITLE, "kind": "show", "ids": {"tvdb": 77}, "year": 2031, "poster": None}
    follow = {
        **show,
        "status": "to_grab",
        "owned": 0,
        "aired": 46,
        "nextAirDate": None,
        "searches": 1,
        "showStatus": None,
        "addedAt": 1790000000,
        "requesters": [{"id": "somebody", "name": "Somebody Else"}],
    }
    page.route(
        "**/api/v1/acquisition/followed",
        lambda route: route.fulfill(json=[follow] if seen() else []),
    )
    page.route("**/api/v1/acquisition/followed/*/completeness", lambda route: route.fulfill(json={"seasons": []}))
    page.route("**/api/v1/media/tvdb/77/seasons*", lambda route: route.fulfill(json={"seasons": []}))
    # THE MEDIUM'S OWN SHEET STAYS: whoever reads the library may read it.
    page.route("**/api/v1/media/tvdb/77?*", lambda route: route.fulfill(json={**show, "seasons": []}))


def _answer(page: Page, origin: str, address: str) -> str:
    """Open an address, and read what it answers.

    Args:
        page: The page.
        origin: The server.
        address: The address.

    Returns:
        The note it draws, the address taken out of it.
    """
    page.goto(origin + address)
    # A SCREEN STANDS OVER ITS PAGE, refused too: the last note is the one on top.
    note = page.locator('[data-part="empty-state"]').last
    note.wait_for()
    assert "reserved" not in page.locator("body").inner_text().lower()
    said = note.inner_text()
    assert address in said
    return said.replace(address, "")


@pytest.mark.parametrize(("width", "height"), _SIZES)
def test_an_address_the_member_does_not_open_answers_as_one_that_does_not_exist(
    app_server: AppServer, signed_in_page: Page, width: int, height: int
) -> None:
    """Each said what the page was, that it was reserved, and to whom."""
    page = signed_in_page
    page.set_viewport_size({"width": width, "height": height})
    _Member(page)
    nowhere = _answer(page, app_server.origin, "/nowhere")
    _keep(page, f"nowhere-{width}")
    for address in _CLOSED:
        assert _answer(page, app_server.origin, address) == nowhere, address
        if address in ("/trackers", "/accounts/new"):
            _keep(page, f"closed{address.replace('/', '-')}-{width}")
    page.get_by_role("button", name="Go to").last.click()
    page.wait_for_url("**/acquisition")


def test_a_right_given_draws_its_page_and_withdrawn_takes_it_away(app_server: AppServer, signed_in_page: Page) -> None:
    """The page stands on its address: it appears by itself, and leaves by itself."""
    page = signed_in_page
    member = _Member(page)
    _answer(page, app_server.origin, "/system")
    member.move(*_MEMBER, "system.view")
    page.locator('[data-part="empty-state"]').wait_for(state="detached", timeout=2_000)
    page.locator('[data-part="system/index"]').wait_for()
    member.move(*_MEMBER)
    page.locator('[data-part="empty-state"]').wait_for(timeout=2_000)
    page.get_by_text(_PAGE_GONE).wait_for(timeout=2_000)


@pytest.mark.parametrize(("width", "height"), _SIZES)
def test_a_page_taken_away_says_so_and_closes_the_panel_open_over_it(
    app_server: AppServer, signed_in_page: Page, width: int, height: int
) -> None:
    """The member's own follow stood open over the library its page had become, and no word said why."""
    page = signed_in_page
    page.set_viewport_size({"width": width, "height": height})
    member = _Member(page)
    _one_follow(page, lambda: True)
    page.goto(f"{app_server.origin}/acquisition")
    page.locator("#view").get_by_text(_TITLE).first.click()
    shown = page.locator("#sheet:is([data-open], [data-docked])")
    shown.get_by_text(_TITLE).first.wait_for()

    member.move("library.read")

    page.get_by_text(_PAGE_GONE).wait_for(timeout=2_000)
    shown.wait_for(state="detached")
    page.wait_for_url("**/media")
    _keep(page, f"page-gone-{width}")
    # THE ENTRY THE PANEL STOOD ON went with it: the page is the library's, and stays so.
    page.wait_for_timeout(600)
    assert page.evaluate("location.pathname") == "/media"
    assert page.locator('[data-part="empty-state"]', has_text="/acquisition").count() == 0


@pytest.mark.parametrize(("width", "height"), _SIZES)
def test_the_profile_lists_what_the_member_may_do_alone(
    app_server: AppServer, signed_in_page: Page, width: int, height: int
) -> None:
    """« What it cannot do » named every page and act the menu had stopped showing."""
    page = signed_in_page
    page.set_viewport_size({"width": width, "height": height})
    _Member(page)
    page.goto(app_server.origin + "/account")
    held = page.locator('[data-part="profile/right-held"]')
    held.first.wait_for()
    assert held.count() == len(_MEMBER)
    assert page.locator('[data-part="profile/right-lacking"]').count() == 0
    held.first.scroll_into_view_if_needed()
    _keep(page, f"profile-{width}")


@pytest.mark.parametrize(("width", "height"), _SIZES)
def test_a_follow_left_open_closes_when_its_medium_is_hidden(
    app_server: AppServer, signed_in_page: Page, width: int, height: int
) -> None:
    """It stood with the other account's title, and « Acquired » over none of 46 episodes."""
    page = signed_in_page
    page.set_viewport_size({"width": width, "height": height})
    member = _Member(page)
    member.rights = [*_MEMBER, "acquisition.see.others"]
    _one_follow(page, lambda: "acquisition.see.others" in member.rights)
    page.goto(f"{app_server.origin}/acquisition")
    page.locator("#view").get_by_text(_TITLE).first.click()
    # Beside its list on a desktop, over it on a phone.
    shown = page.locator("#sheet:is([data-open], [data-docked])")
    shown.get_by_text(_TITLE).first.wait_for()
    _keep(page, f"follow-before-{width}")

    member.move(*_MEMBER)
    page.get_by_text("Your rights have changed").wait_for(timeout=2_000)
    shown.wait_for(state="detached")
    _keep(page, f"follow-closed-{width}")
