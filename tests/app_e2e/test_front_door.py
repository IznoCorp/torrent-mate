"""The server's front door over the real build: what a visitor is given, and the ways in and out.

The Plex sign-ins run v1's own ``PlexSignInService`` over the unit suite's fakes (plex.tv replayed
from captures, a stand-in Plex server); plex.tv's page opens in a window answered here.
"""

from __future__ import annotations

import dataclasses
import json
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final

import pytest

from personalscraper.api.plex_account import PlexAccountClient
from personalscraper.app.accounts.plex_sign_in import PlexSignInService
from personalscraper.app.services import AppServices
from personalscraper.conf.environment import Environment
from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus
from personalscraper.http_v1.app import V1_PREFIX
from personalscraper.http_v1.interface import PUBLIC_FILES
from personalscraper.http_v1.session_cookie import SESSION_COOKIE
from personalscraper.http_v1.standalone import build_standalone_v1_app
from tests.app_e2e.conftest import (
    OWNER_EMAIL,
    OWNER_PASSWORD,
    PAGE_TIMEOUT_MS,
    AppServer,
    running,
)
from tests.unit.app.accounts.test_plex_sign_in import SERVER_TOKEN, USER_TOKEN, _Clock, _PlexTv, _Server

if TYPE_CHECKING:
    from playwright.sync_api import Browser, BrowserContext, Page, Route

pytestmark = pytest.mark.app_e2e

_REFUSALS: Final = json.loads(
    (Path(__file__).resolve().parents[2] / "webui" / "design" / "src" / "i18n" / "en.json").read_text("utf-8")
)["refusals"]


@dataclass(frozen=True)
class PlexDoor:
    """A production server on an empty account store, plex.tv faked.

    Attributes:
        origin: Where it answers.
        plextv: The stand-in plex.tv.
        services: The services the server answers with.
    """

    origin: str
    plextv: _PlexTv
    services: AppServices


def _capture_clock() -> Callable[[], float]:
    """A running clock set at the captured PIN's creation: the captures' PIN is alive, and checks spaced.

    Returns:
        The clock.
    """
    captured, started = _Clock().now, time.monotonic()
    return lambda: captured + time.monotonic() - started


@pytest.fixture
def production(test_config: Config, published_client: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[PlexDoor]:
    """v1's process as production runs it on the day: no account yet, the Plex door the only way in.

    Args:
        test_config: The synthetic configuration on a fresh ``tmp`` data directory.
        published_client: The served folder.
        monkeypatch: Sets the environment.

    Yields:
        The running server.
    """
    monkeypatch.setenv("PERSONALSCRAPER_ENV", "prod")
    web = test_config.web.model_copy(update={"cookie_secure": False, "plex_forward_url": "https://tm.example.org/"})
    config = test_config.model_copy(update={"web": web})
    config.paths.data_dir.mkdir(parents=True, exist_ok=True)
    app = build_standalone_v1_app(
        config,
        Settings(_env_file=None),
        event_bus=EventBus(),
        interface=published_client,  # type: ignore[call-arg]
    )
    v1 = next(route.app for route in app.routes if getattr(route, "path", None) == V1_PREFIX)  # type: ignore[attr-defined]
    services: AppServices = v1.state.services  # type: ignore[attr-defined]
    plextv = _PlexTv()
    door = PlexSignInService(
        services.app_store,
        services.credentials,
        vault=None,
        client_factory=lambda product, client_id: PlexAccountClient(
            product=product,
            client_identifier=client_id,
            session=plextv,  # type: ignore[arg-type]
        ),
        server=_Server(),
        server_token=SERVER_TOKEN,
        environment=Environment.PROD,
        forward_url=web.plex_forward_url,
        bus=services.event_bus,
        clock=_capture_clock(),
    )
    v1.state.services = dataclasses.replace(services, plex_sign_in=door)  # type: ignore[attr-defined]
    with running(app) as origin:
        yield PlexDoor(origin=origin, plextv=plextv, services=services)


def _answer_as_plex_page(route: Route) -> None:
    """Answer plex.tv's sign-in page, so nothing leaves the machine.

    Args:
        route: The intercepted request.
    """
    route.fulfill(status=200, content_type="text/html", body="<!doctype html><title>Plex</title>")


def _press_plex(context: BrowserContext, page: Page) -> None:
    """Press the Plex door, its window answered here.

    Args:
        context: The browser context.
        page: A page showing the sign-in page.
    """
    context.route("https://app.plex.tv/**", _answer_as_plex_page)
    with page.expect_popup():
        page.click('[data-part="login/plex-submit"]')


def test_the_owner_makes_the_first_admin_by_plex_from_the_served_page(
    production: PlexDoor, context: BrowserContext
) -> None:
    """The day itself: no account, the server's owner signs in with Plex and lands where they were going."""
    assert production.services.credentials.owner_account_id() is None
    production.plextv.pending_then_claimed()
    page = context.new_page()
    arrival = page.goto(production.origin + "/accounts")
    assert arrival is not None and arrival.status == 401

    _press_plex(context, page)

    page.locator('[data-part="login/plex-pending"]').wait_for()
    assert page.locator('[data-part="login/plex-reopen"]').get_attribute("href", timeout=5000)
    page.wait_for_url("**/accounts")
    rows = page.locator('[data-part="accounts/account"]')
    rows.first.wait_for()
    assert rows.count() == 1
    me = page.evaluate("async () => (await fetch('/api/v1/auth/me')).json()")
    assert me["role"]["kind"] == "admin"
    assert production.services.credentials.owner_account_id() is not None


def test_a_plex_identity_without_access_is_refused_in_words(production: PlexDoor, context: BrowserContext) -> None:
    """A refusal is said on the page, which stays, and opens no session."""
    production.plextv.resources[USER_TOKEN] = []
    page = context.new_page()
    page.goto(production.origin + "/")

    _press_plex(context, page)

    refusal = page.locator('[data-part="login/plex-refusal"]')
    refusal.wait_for()
    assert refusal.inner_text() == _REFUSALS["auth"]["refused"]
    assert page.locator('[data-part="login/plex-pending"]').is_hidden()
    assert not any(cookie["name"] == SESSION_COOKIE for cookie in context.cookies())


def test_plex_not_answering_opens_the_password(production: PlexDoor, context: BrowserContext) -> None:
    """plex.tv down: the page says it and offers the door of last resort."""
    production.plextv.down = True
    page = context.new_page()
    page.goto(production.origin + "/")

    context.route("https://app.plex.tv/**", _answer_as_plex_page)
    page.click('[data-part="login/plex-submit"]')

    page.locator('[data-part="login/plex-unreachable"]').wait_for()
    assert page.locator("#loginform").is_visible()


def test_the_password_waits_behind_its_link(app_server: AppServer, context: BrowserContext) -> None:
    """Closed at first; opened by the link; the secret shown only on its button."""
    page = context.new_page()
    page.goto(app_server.origin + "/")
    assert page.locator("#loginform").is_hidden()

    page.click('[data-part="login/password-disclosure"]')

    field = page.locator('#loginform input[name="password"]')
    field.fill("shown on request")
    assert field.get_attribute("type") == "password"
    page.click('[data-part="login/password-reveal"]')
    assert field.get_attribute("type") == "text"
    page.click('[data-part="login/password-disclosure"]')
    assert page.locator("#loginform").is_hidden()
    assert field.get_attribute("type") == "password"


def test_a_former_address_signs_in_to_the_home(app_server: AppServer, context: BrowserContext) -> None:
    """A phone left on an address of the former application is not brought back to it once signed in."""
    page = context.new_page()
    arrival = page.goto(app_server.origin + "/medias")
    assert arrival is not None and arrival.status == 404

    page.click('[data-part="login/password-disclosure"]')
    page.fill('#loginform input[name="username"]', OWNER_EMAIL)
    page.fill('#loginform input[name="password"]', OWNER_PASSWORD)
    page.click('[data-part="login/submit"]')

    page.wait_for_url("**/acquisition")


def test_a_former_address_signed_in_links_home(app_server: AppServer, signed_in_page: Page) -> None:
    """The application's not-found page, under ``404``, with its link home — no address bar needed."""
    page = signed_in_page
    arrival = page.goto(app_server.origin + "/medias")
    assert arrival is not None and arrival.status == 404
    assert page.url.endswith("/medias")

    page.locator('[data-part="card/foot"][data-go="acq"]').click()

    page.wait_for_url("**/acquisition")


def _profile_drawn_whole(page: Page) -> None:
    """Wait until every block of Profil that arrives after the page is there: each pushes « Sign out » down.

    A tap aimed at the button as one arrived landed beside it. The driver pressed again at the same place at once,
    which the interface refuses on what has just come under a finger (``tap-guard.ts``): nobody was signed out.

    Args:
        page: A page opened on Profil.
    """
    for block in (
        '[data-part="profile/push-device"][data-support]',
        '[data-part="profile/sessions"]:not([data-state="loading"])',
        '[data-part="profile/notices"]:not([data-state="loading"])',
    ):
        page.locator(block).wait_for()


@pytest.mark.parametrize("viewport", [(390, 844), (1440, 900)], ids=["phone", "desktop"])
def test_a_deep_link_signs_in_opens_and_signs_out(
    app_server: AppServer, browser: Browser, viewport: tuple[int, int]
) -> None:
    """A screen address asked signed out opens once signed in; signed out again, the door is closed.

    Closed means the sign-in page on the next load, and no bundle for the browser that just held one.
    """
    context = browser.new_context(locale="en-US", viewport={"width": viewport[0], "height": viewport[1]})
    context.set_default_timeout(PAGE_TIMEOUT_MS)
    try:
        page = context.new_page()
        arrival = page.goto(app_server.origin + "/accounts/new")
        assert arrival is not None and arrival.status == 401

        page.click('[data-part="login/password-disclosure"]')
        page.fill('#loginform input[name="username"]', OWNER_EMAIL)
        page.fill('#loginform input[name="password"]', OWNER_PASSWORD)
        page.click('[data-part="login/submit"]')

        page.wait_for_url("**/accounts/new")
        page.locator('[data-part="creation/submit"]').wait_for()
        bundle = page.locator('script[type="module"]').get_attribute("src")
        assert bundle and page.request.get(app_server.origin + bundle).status == 200

        page.goto(app_server.origin + "/account")
        _profile_drawn_whole(page)
        with page.expect_response(lambda response: response.url.endswith("/api/v1/auth/logout")):
            page.click('[data-part="card/foot"][data-signout="1"]')
        page.locator('[data-part="login"]').wait_for()

        again = page.reload()
        assert again is not None and again.status == 401
        assert page.locator("#loginform").count() == 1
        assert page.locator('script[type="module"]').count() == 0
        assert page.request.get(app_server.origin + bundle).status == 401
    finally:
        context.close()


def _status(origin: str, address: str, session: str | None) -> int:
    """Ask the server for one address, as no browser would remember it.

    Args:
        origin: The server.
        address: The path.
        session: The session cookie's value, or None.

    Returns:
        The status.
    """
    request = urllib.request.Request(origin + address)
    if session is not None:
        request.add_header("Cookie", f"{SESSION_COOKIE}={session}")
    try:
        with urllib.request.urlopen(request, timeout=10) as answer:  # the lane's own loopback server
            return answer.status
    except urllib.error.HTTPError as refusal:
        return refusal.code


def test_every_file_of_the_build_is_behind_the_session_but_the_public_list(
    app_server: AppServer, published_client: Path
) -> None:
    """The real build, swept with no cookie then with a revoked one; the mocks' artwork is not in it."""
    files = sorted(
        f"/{path.relative_to(published_client).as_posix()}" for path in published_client.rglob("*") if path.is_file()
    )
    assert any(address.startswith("/vite/") for address in files)
    assert not any(address.startswith("/assets/") for address in files)
    assert set(PUBLIC_FILES) <= {
        *files,
        "/login.css",
        "/host.css",
        "/favicon.svg",
        "/apple-touch-icon.png",
        "/pwa-192.png",
        "/pwa-512.png",
        "/maskable-192.png",
        "/maskable-512.png",
    }

    for session in (None, "a-session-nobody-holds"):
        for address in files:
            expected = 200 if address in PUBLIC_FILES else 401
            assert _status(app_server.origin, address, session) == expected, (address, session)
        for address in PUBLIC_FILES:
            assert _status(app_server.origin, address, session) == 200, (address, session)
    for address in files:
        assert _status(app_server.origin, address, app_server.owner_session) == 200, address
