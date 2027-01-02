"""The shell over the real build: what the menu says is served."""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

import pytest

from personalscraper.app import composition
from personalscraper.app.build_info import BuildInfo
from personalscraper.http_v1.session_cookie import SESSION_COOKIE
from tests.app_e2e.conftest import AppServer

if TYPE_CHECKING:
    from playwright.sync_api import BrowserContext, Page

pytestmark = pytest.mark.app_e2e

#: A deploy's stamp, invented: no commit of this repository.
_SHA: Final = "0123456789abcdef0123456789abcdef01234567"


@pytest.mark.parametrize("width", [390, 1440])
def test_the_menu_says_the_branch_and_commit_a_deploy_stamped(
    width: int, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest, context: BrowserContext
) -> None:
    """Behind v1 the version block names what is served, at a phone's width and a computer's."""
    monkeypatch.setattr(composition, "BUILD_INFO", BuildInfo(version="1.0.0", commit=_SHA))
    # Asked after the stamp is set: the server reads it when it is built.
    server: AppServer = request.getfixturevalue("app_server")
    context.add_cookies([{"name": SESSION_COOKIE, "value": server.owner_session, "url": server.origin}])
    page = context.new_page()
    page.set_viewport_size({"width": width, "height": 900})
    page.goto(server.origin + "/")

    block = page.locator('[data-part="shell/served-identity"]')
    # The block waits for the account's rights: whether the menu is open is the width's to say, not the block's.
    if width < 1024:
        page.locator('[data-part="shell/header"] [data-drawer]').click()
    block.wait_for()

    assert block.get_attribute("data-known") is not None
    assert block.locator("p").nth(1).inner_text() == "prod"
    assert block.locator("p").nth(2).inner_text() == _SHA[:9]


def test_only_a_control_that_can_be_pressed_answers_the_pointer(app_server: AppServer, signed_in_page: Page) -> None:
    """Under the pointer an enabled button changes; a disabled one stays as faded as it was."""
    page = signed_in_page
    page.goto(app_server.origin + "/")
    page.locator('[data-part="shell/header"]').wait_for()
    page.evaluate(
        """() => {
          const probe = document.createElement("div");
          probe.style.cssText = "position:fixed;inset:0;z-index:99999;background:white";
          probe.innerHTML = '<button id="on" class="disabled:opacity-50">on</button>'
            + '<button id="off" class="disabled:opacity-50" disabled>off</button>';
          document.body.append(probe);
        }"""
    )

    def under_the_pointer(control: str) -> str:
        """The opacity a control settles at with the pointer on it."""
        page.locator(control).hover(force=True)
        page.wait_for_timeout(400)
        return str(page.locator(control).evaluate("one => getComputedStyle(one).opacity"))

    assert (under_the_pointer("#on"), under_the_pointer("#off")) == ("0.85", "0.5")
