"""The sign-in surface: the page the server puts in front of the application, against v1's ``signIn``."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from tests.app_e2e.conftest import OWNER_EMAIL, OWNER_PASSWORD, AppServer

if TYPE_CHECKING:
    from playwright.sync_api import BrowserContext, Page

pytestmark = pytest.mark.app_e2e

_GATE = '[data-part="login"]'


def _submit_password(page: Page, email: str, password: str) -> int:
    """Open the password door, fill it and send it.

    Args:
        page: A page showing the gate.
        email: The e-mail typed.
        password: The password typed.

    Returns:
        The status v1 answered the sign-in with.
    """
    page.click('[data-part="login/password-disclosure"]')
    page.fill('#loginform input[name="username"]', email)
    page.fill('#loginform input[name="password"]', password)
    with page.expect_response(lambda response: response.url.endswith("/api/v1/auth/login")) as answered:
        page.click('[data-part="login/submit"]')
    return answered.value.status


def test_a_visitor_lands_on_the_gate(app_server: AppServer, context: BrowserContext) -> None:
    """With no session, the server answers the sign-in page, ``401``, and none of the application."""
    page = context.new_page()
    arrival = page.goto(app_server.origin + "/")

    assert arrival is not None and arrival.status == 401
    assert page.locator(_GATE).is_visible()
    assert page.locator('[data-part="login/plex-submit"]').is_visible()
    assert page.locator('script[type="module"]').count() == 0


def test_plex_refusing_is_said_in_plex_s_words(app_server: AppServer, context: BrowserContext) -> None:
    """The code of a refused sign-in is both doors': at Plex's, nothing is said of a password nobody typed."""
    page = context.new_page()
    page.route(
        "**/api/v1/auth/plex/start",
        lambda route: route.fulfill(
            status=401, content_type="application/problem+json", body='{"status": 401, "code": "auth.refused"}'
        ),
    )
    page.goto(app_server.origin + "/")

    page.click('[data-part="login/plex-submit"]')

    refusal = page.locator('[data-part="login/plex-refusal"]')
    refusal.wait_for()
    assert "serveur Plex" in refusal.inner_text() or "Plex server" in refusal.inner_text()


def test_the_owner_signs_in_with_the_password(app_server: AppServer, context: BrowserContext) -> None:
    """The fallback password signs the owner in: v1 sets the session and the page gives way to the app."""
    page = context.new_page()
    page.goto(app_server.origin + "/")

    status = _submit_password(page, OWNER_EMAIL, OWNER_PASSWORD)

    assert status == 200
    page.wait_for_url("**/acquisition")
    page.locator(_GATE).wait_for(state="hidden")
    assert any(cookie["name"] == "tm_v1_session" for cookie in context.cookies())


def test_a_wrong_password_keeps_the_gate(app_server: AppServer, context: BrowserContext) -> None:
    """A refused password is said in place: the page stays, the e-mail typed is kept, and no session opens."""
    page = context.new_page()
    page.goto(app_server.origin + "/")

    status = _submit_password(page, OWNER_EMAIL, OWNER_PASSWORD + " wrong")

    assert status == 401
    page.locator("#loginerr").wait_for(state="visible")
    assert page.locator(_GATE).is_visible()
    assert "refus" not in page.url
    assert page.locator('#loginform input[name="username"]').input_value() == OWNER_EMAIL
    assert page.locator('#loginform input[name="password"]').input_value() == ""
    assert not any(cookie["name"] == "tm_v1_session" for cookie in context.cookies())
