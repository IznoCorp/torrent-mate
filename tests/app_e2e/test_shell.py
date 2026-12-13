"""The shell over the real build: what the menu says is served."""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

import pytest

from personalscraper.app import composition
from personalscraper.app.build_info import BuildInfo
from personalscraper.http_v1.session_cookie import SESSION_COOKIE
from tests.app_e2e.conftest import AppServer

if TYPE_CHECKING:
    from playwright.sync_api import BrowserContext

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
    if not block.is_visible():
        page.locator('[data-part="shell/header"] [data-drawer]').click()
    block.wait_for()

    assert block.get_attribute("data-known") is not None
    assert block.locator("p").nth(1).inner_text() == "prod"
    assert block.locator("p").nth(2).inner_text() == _SHA[:9]
