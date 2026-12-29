"""The account surfaces: the profile (``readAccount``) and the roster (``readAccounts``), read from v1."""

from __future__ import annotations

import json
from fnmatch import fnmatch
from typing import TYPE_CHECKING, Final

import pytest

from tests.app_e2e.conftest import OWNER_EMAIL, OWNER_NAME, AppServer

if TYPE_CHECKING:
    from playwright.sync_api import Page, Route

pytestmark = pytest.mark.app_e2e

_SIGN_OUT: Final = '[data-part="card/foot"][data-signout="1"]'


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


#: What Profil's late reads answer on an account in use: several devices, unread notices, a state that ended since.
_LATE_ANSWERS: Final = {
    "**/api/v1/auth/sessions": {
        "sessions": [
            {"id": at, "current": at == 1, "device": f"Browser {at}", "createdAt": at, "lastSeenAt": 1_700_000_000 + at}
            for at in range(1, 4)
        ]
    },
    "**/api/v1/notices": {
        "notices": [
            {"id": 5, "code": "system.supervisor.boot_refused", "params": {}, "createdAt": 1_700_000_500},
            *(
                {
                    "id": at,
                    "code": "account.sign_in.device",
                    "params": {"device": f"Browser {at}"},
                    "createdAt": 1_700_000_000 + at,
                }
                for at in range(4, 0, -1)
            ),
        ]
    },
    "**/api/v1/system/services": [
        {"id": "supervisor", "state": "reachable", "since": None, "checkedAt": 1_700_001_000}
    ],
}

#: Each late read, the ones only the notices ask for last.
_LATE: Final = (
    "**/api/v1/auth/sessions",
    "**/api/v1/notices",
    "**/api/v1/notifications/preferences",
    "**/api/v1/notifications/web-config",
    "**/api/v1/system/services",
)

#: The acting buttons that stand under Profil's late blocks.
_ACTS: Final = ("[data-signout]", '[data-part="profile/notices-mark"]', "[data-session-end]")

#: Writes at each frame how far down the page each acting button is drawn, from the first frame it is.
_WATCH: Final = """(acts) => {
  window.depths = {};
  const look = () => {
    for (const act of acts) {
      const button = document.querySelector(act);
      if (!button) continue;
      let top = 0;
      for (let at = button; at; at = at.offsetParent) top += at.offsetTop;
      const seen = (window.depths[act] ??= []);
      if (seen.at(-1) !== top) seen.push(top);
    }
    requestAnimationFrame(look);
  };
  requestAnimationFrame(look);
}"""


@pytest.mark.parametrize("viewport", [(390, 844), (1440, 900)], ids=["phone", "desktop"])
@pytest.mark.parametrize("order", [_LATE, _LATE[::-1]], ids=["in-order", "reversed"])
@pytest.mark.parametrize("refused", [None, "**/api/v1/auth/sessions"], ids=["all-answer", "one-refused"])
def test_a_button_under_late_blocks_never_moves_once_drawn(
    app_server: AppServer, signed_in_page: Page, viewport: tuple[int, int], order: tuple[str, ...], refused: str | None
) -> None:
    """An account with several devices and notices, its answers landing one after the other: no act slides away.

    Args:
        app_server: The running server.
        signed_in_page: The owner's page.
        viewport: The screen's size.
        order: The reads, in the order they answer.
        refused: The read that fails, if one does.
    """
    page = signed_in_page
    page.set_viewport_size({"width": viewport[0], "height": viewport[1]})
    held: list[Route] = []
    answered: set[str] = set()

    def answer(route: Route, address: str) -> None:
        """Let one read be answered.

        Args:
            route: The read.
            address: Its address.
        """
        if address == refused:
            route.fulfill(status=500, json={})
        elif address in _LATE_ANSWERS:
            route.fulfill(json=_LATE_ANSWERS[address])
        else:
            route.continue_()

    def hold(route: Route) -> None:
        """Keep a read waiting until its turn.

        Args:
            route: The read.
        """
        address = next(one for one in _LATE if fnmatch(route.request.url, one))
        if address in answered:
            answer(route, address)
        else:
            held.append(route)

    for address in _LATE:
        page.route(address, hold)
    page.add_init_script(f"({_WATCH})({json.dumps(_ACTS)})")
    page.goto(app_server.origin + "/account")
    page.locator('[data-part="profile/session-awaited"]').wait_for()
    for address in order:
        assert page.locator(_SIGN_OUT).count() == 0
        answered.add(address)
        for route in [one for one in held if fnmatch(one.request.url, address)]:
            held.remove(route)
            answer(route, address)
        page.wait_for_timeout(100)

    page.locator(_SIGN_OUT).wait_for()
    page.locator(_ACTS[1]).wait_for()
    page.locator('[data-part="profile/notice-ended"]').wait_for()
    page.wait_for_timeout(300)
    depths = page.evaluate("() => window.depths")
    assert set(depths) == set(_ACTS if refused is None else _ACTS[:2])
    assert {act: len(seen) for act, seen in depths.items()} == dict.fromkeys(depths, 1), depths


def test_a_read_that_never_answers_does_not_keep_the_sign_out_away(app_server: AppServer, signed_in_page: Page) -> None:
    """« Sign out » is drawn after its longest wait, five seconds, over a block still awaited."""
    page = signed_in_page
    held: list[Route] = []
    page.route("**/api/v1/notices", held.append)
    page.goto(app_server.origin + "/account")
    page.locator('[data-part="profile/session"]').first.wait_for()
    assert page.locator(_SIGN_OUT).count() == 0

    page.locator(_SIGN_OUT).wait_for(timeout=8000)

    assert held and page.locator('[data-part="profile/notices"][data-state="loading"]').count() == 1


def test_an_account_signed_in_on_many_devices_shows_a_few_and_ends_any(
    app_server: AppServer, signed_in_page: Page
) -> None:
    """Sixty other devices draw three and a fold, which holds the way to end each of the rest."""
    page = signed_in_page
    sessions = [
        {"id": at, "current": at == 1, "device": f"Browser {at}", "createdAt": at, "lastSeenAt": 1_700_000_000 + at}
        for at in range(1, 62)
    ]
    page.route("**/api/v1/auth/sessions", lambda route: route.fulfill(json={"sessions": sessions}))
    page.goto(app_server.origin + "/account")
    fold = page.locator('[data-part="profile/sessions-fold"]')
    fold.wait_for()
    assert page.locator('[data-part="profile/session"]:visible').count() == 4
    page.locator(_SIGN_OUT).wait_for()

    fold.locator("summary").click()

    assert page.locator("[data-session-end]:visible").count() == 60
