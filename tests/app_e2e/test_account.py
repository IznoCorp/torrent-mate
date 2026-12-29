"""The account surfaces: the profile (``readAccount``) and the roster (``readAccounts``), read from v1."""

from __future__ import annotations

from fnmatch import fnmatch
from typing import TYPE_CHECKING, Final

import pytest

from tests.app_e2e.conftest import OWNER_EMAIL, OWNER_NAME, AppServer

if TYPE_CHECKING:
    from playwright.sync_api import Page, Route

pytestmark = pytest.mark.app_e2e

_SIGN_OUT: Final = '[data-part="card/foot"][data-signout="1"]'

#: Profil's reads that answer after the page is drawn, each with what stands once it has.
_LATE_READS: Final = (
    ("**/api/v1/auth/sessions", '[data-part="profile/sessions"]:not([data-state="loading"])'),
    ("**/api/v1/notices", '[data-part="profile/notices"]:not([data-state="loading"])'),
    ("**/api/v1/notifications/preferences", '[data-part="profile/notifications"]:not([data-state="loading"])'),
    ("**/api/v1/notifications/web-config", '[data-part="profile/push-device"][data-support]'),
)


def test_the_profile_shows_the_signed_in_account(app_server: AppServer, signed_in_page: Page) -> None:
    """``/account`` draws the account v1 answers for the session: its name and its e-mail."""
    page = signed_in_page
    with page.expect_response(lambda response: response.url.endswith("/api/v1/auth/me")) as me:
        page.goto(app_server.origin + "/account")

    assert me.value.status == 200
    profile = page.locator('[data-part="flux"]').first
    profile.get_by_text(OWNER_NAME, exact=True).wait_for()
    assert profile.get_by_text(OWNER_EMAIL, exact=True).is_visible()


def test_the_roster_lists_the_owner(app_server: AppServer, signed_in_page: Page) -> None:
    """``/accounts`` draws the accounts v1 answers: the seeded owner is the one row."""
    page = signed_in_page
    with page.expect_response(lambda response: response.url.endswith("/api/v1/accounts")) as roster:
        page.goto(app_server.origin + "/accounts")

    assert roster.value.status == 200
    rows = page.locator('[data-part="accounts/account"]')
    rows.first.wait_for()
    assert rows.count() == 1
    assert OWNER_EMAIL in rows.first.inner_text()


def test_a_role_row_holds_its_words_in_its_middle(app_server: AppServer, signed_in_page: Page) -> None:
    """A role's name sits in the middle of its row, with no strip left under it."""
    page = signed_in_page
    page.goto(app_server.origin + "/accounts")
    rows = page.locator('[data-part="accounts/role"]')
    rows.first.wait_for()

    for row in rows.all():
        box = row.bounding_box()
        name = row.locator('[data-part="flux/name"]').bounding_box()
        assert box is not None and name is not None
        assert name["y"] + name["height"] / 2 == pytest.approx(box["y"] + box["height"] / 2, abs=1)


def _depth(page: Page) -> int:
    """How far down Profil « Sign out » is drawn, whatever the page has scrolled.

    The browser scrolls by itself to hide a jump above the view: the place on the screen alone would miss it.

    Args:
        page: A page opened on Profil.

    Returns:
        The button's distance from the top of the page's content, in pixels.
    """
    depth = page.locator(_SIGN_OUT).evaluate(
        "(button) => { let top = 0; for (let at = button; at; at = at.offsetParent) top += at.offsetTop; return top; }"
    )
    assert isinstance(depth, int)
    return depth


@pytest.mark.parametrize("viewport", [(390, 844), (1440, 900)], ids=["phone", "desktop"])
def test_the_blocks_that_arrive_late_leave_the_sign_out_where_it_was(
    app_server: AppServer, signed_in_page: Page, viewport: tuple[int, int]
) -> None:
    """« Sign out » stands where it will stay before any of Profil's late answers: a tap aimed at it lands on it.

    Args:
        app_server: The running server.
        signed_in_page: The owner's page.
        viewport: The screen's size.
    """
    page = signed_in_page
    page.set_viewport_size({"width": viewport[0], "height": viewport[1]})
    held: list[Route] = []
    answered: set[str] = set()

    def hold(route: Route) -> None:
        """Keep a read waiting, or let it pass once its answer was let go.

        Args:
            route: The read.
        """
        if any(fnmatch(route.request.url, address) for address in answered):
            route.continue_()
        else:
            held.append(route)

    for address, _ in _LATE_READS:
        page.route(address, hold)
    page.goto(app_server.origin + "/account")
    button = page.locator(_SIGN_OUT)
    button.scroll_into_view_if_needed()
    page.wait_for_function("() => document.fonts.status === 'loaded'")
    aimed, depth = button.bounding_box(), _depth(page)
    assert aimed is not None

    moved: dict[str, tuple[float, int]] = {}
    for address, drawn in _LATE_READS:
        # EVERY ASK OF IT: the page may have asked more than once while it waited.
        answered.add(address)
        for route in [one for one in held if fnmatch(one.request.url, address)]:
            held.remove(route)
            route.continue_()
        page.locator(drawn).first.wait_for()
        now = button.bounding_box()
        assert now is not None
        moved[address] = (now["y"] - aimed["y"], _depth(page) - depth)

    assert moved == {address: (pytest.approx(0, abs=1), pytest.approx(0, abs=1)) for address, _ in _LATE_READS}


@pytest.mark.parametrize("viewport", [(390, 844), (1440, 900)], ids=["phone", "desktop"])
def test_an_account_signed_in_on_many_devices_keeps_a_short_page_that_stands_still(
    app_server: AppServer, signed_in_page: Page, viewport: tuple[int, int]
) -> None:
    """Sixty devices draw three and a fold; the next visit keeps their room while the list is read.

    Args:
        app_server: The running server.
        signed_in_page: The owner's page.
        viewport: The screen's size.
    """
    page = signed_in_page
    page.set_viewport_size({"width": viewport[0], "height": viewport[1]})
    sessions = [
        {"id": at, "current": at == 1, "device": f"Browser {at}", "createdAt": at, "lastSeenAt": 1_800_000_000 + at}
        for at in range(1, 62)
    ]
    held: list[Route] = []
    page.route("**/api/v1/auth/sessions", lambda route: route.fulfill(json={"sessions": sessions}))
    page.goto(app_server.origin + "/account")
    fold = page.locator('[data-part="profile/sessions-fold"]')
    fold.wait_for()
    rows = page.locator('[data-part="profile/session"]')
    assert [row.is_visible() for row in rows.all()].count(True) == 4
    fold.locator("summary").click()
    assert page.locator('[data-part="profile/session-end"]:visible').count() == 60

    page.unroute("**/api/v1/auth/sessions")
    page.route("**/api/v1/auth/sessions", held.append)
    page.reload()
    page.locator('[data-part="profile/sessions"][data-state="loading"]').wait_for()
    page.wait_for_function("() => document.fonts.status === 'loaded'")
    for _, drawn in _LATE_READS[1:]:
        page.locator(drawn).first.wait_for()
    waiting = _depth(page)
    for route in held:
        route.fulfill(json={"sessions": sessions})
    fold.wait_for()

    assert _depth(page) == pytest.approx(waiting, abs=1)
