"""A phone that holds the former application, the day its address serves this one, and the day it is put back.

The former application is stood in for by what made the change fail, read off the one production runs (2027-01-02, the
two real builds played one after the other): a page dated and given no lifetime, a worker that answers every page
from its own ``workbox-precache`` store and waits to be asked, and a page for every address it does not know but those
under ``/api``.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from email.utils import formatdate
from pathlib import Path
from typing import TYPE_CHECKING, Final

import pytest
from starlette.requests import Request
from starlette.responses import Response
from starlette.types import ASGIApp, Receive, Scope, Send

from personalscraper.conf.models.config import Config
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus
from personalscraper.http_v1.session_cookie import SESSION_COOKIE
from personalscraper.http_v1.standalone import build_standalone_v1_app
from tests.app_e2e.conftest import PAGE_TIMEOUT_MS, OfflineProviders, SeededLibrary, running, seed

if TYPE_CHECKING:
    from playwright.sync_api import BrowserContext, Page, Playwright

pytestmark = pytest.mark.app_e2e

_MONTH_S: Final = 30 * 86_400
_FORMER_PAGE: Final = """<!doctype html><title>Former</title><div id="former">former application</div>
<script>
addEventListener("load", () => navigator.serviceWorker.register("/sw.js").then((held) => {
  const ask = (worker) => worker?.postMessage({ type: "SKIP_WAITING" });
  ask(held.waiting);
  held.addEventListener("updatefound", () => {
    const arriving = held.installing;
    arriving.addEventListener("statechange", () => {
      if (arriving.state === "installed" && navigator.serviceWorker.controller) ask(arriving);
    });
  });
  held.update();
  document.addEventListener("visibilitychange", () => void held.update());
}));
</script>"""
_FORMER_WORKER: Final = """
const STORE = `workbox-precache-v2-${self.registration.scope}`;
self.addEventListener("message", (said) => { if (said.data?.type === "SKIP_WAITING") self.skipWaiting(); });
self.addEventListener("install", (event) => event.waitUntil(
  caches.open(STORE).then((store) => store.add("/index.html"))));
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));
self.addEventListener("fetch", (event) => {
  if (event.request.mode !== "navigate") return;
  event.respondWith(caches.match("/index.html", { cacheName: STORE }).then((held) => held || fetch(event.request)));
});
"""
#: The sign-in page of this application, and its document.
SIGN_IN: Final = "#loginform"
DOCUMENT: Final = "#view"
FORMER: Final = "#former"
#: A screen taken back: what makes both applications look for a change.
TAKEN_BACK: Final = "document.dispatchEvent(new Event('visibilitychange'))"


class OneAddress:
    """The two applications behind one address, one at a time."""

    def __init__(self, current: ASGIApp) -> None:
        """Start on the former one.

        Args:
            current: This application's server.
        """
        self._current = current
        self.former = True

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Answer with the application in place.

        Args:
            scope: The connection.
            receive: Its messages.
            send: Where the answer goes.
        """
        if scope["type"] == "http" and self.former:
            await self._answer(Request(scope).url.path)(scope, receive, send)
        elif scope["type"] == "websocket" and self.former:
            await send({"type": "websocket.close"})
        else:
            await self._current(scope, receive, send)

    @staticmethod
    def _answer(path: str) -> Response:
        """What the former application's server answers.

        Args:
            path: The address asked.

        Returns:
            The answer: its page at any address but its worker's and those under ``/api``.
        """
        if path.startswith("/api/"):
            return Response(status_code=404)
        # DATED, AND NOTHING SAID OF HOW LONG IT HOLDS: a browser keeps it for a tenth of its age, three days here.
        dated = {"Last-Modified": formatdate(time.time() - _MONTH_S, usegmt=True)}
        if path == "/sw.js":
            return Response(_FORMER_WORKER, media_type="text/javascript", headers=dated)
        return Response(_FORMER_PAGE, media_type="text/html", headers=dated)


#: Where the stand-in cannot be played in WebKit: the registration its second page asks for never ends there, when the
#: real former application's does (played by hand, opened seven times before the change).
CHROMIUM_ALONE: Final = pytest.mark.parametrize("context", ["chromium"], indirect=True)


@pytest.fixture(params=["chromium", "webkit"])
def context(playwright_driver: Playwright, request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[BrowserContext]:
    """An Android's engine, then an iPhone's, each with its profile on disk, as a phone has.

    Args:
        playwright_driver: Playwright.
        request: The engine asked for.
        tmp_path: Where the profile goes.

    Yields:
        The browser's context, closed after the test.
    """
    engine = getattr(playwright_driver, request.param)
    if not Path(engine.executable_path).exists():
        pytest.skip(f"{request.param} is not installed here")
    opened = engine.launch_persistent_context(
        str(tmp_path / "profile"), locale="fr-FR", viewport={"width": 390, "height": 844}
    )
    opened.set_default_timeout(PAGE_TIMEOUT_MS)
    try:
        yield opened
    finally:
        opened.close()


@pytest.fixture
def address(test_config: Config, published_client: Path) -> Iterator[tuple[OneAddress, str, str]]:
    """The address both applications are served at, in turn.

    Args:
        test_config: The synthetic configuration.
        published_client: This application's published build.

    Yields:
        What is served there, its origin, and a live session of this application.
    """
    config = test_config.model_copy(update={"web": test_config.web.model_copy(update={"cookie_secure": False})})
    session = seed(config, SeededLibrary())
    served = OneAddress(
        build_standalone_v1_app(
            config,
            Settings(_env_file=None),  # type: ignore[call-arg]
            event_bus=EventBus(),
            interface=published_client,
            providers=OfflineProviders(),  # type: ignore[arg-type]
        )
    )
    with running(served) as origin:  # type: ignore[arg-type]
        yield served, origin, session


def _holding_the_former(context: BrowserContext, origin: str) -> Page:
    """A page of the former application, its worker installed and answering.

    Args:
        context: The browser.
        origin: The address.

    Returns:
        The page, open.
    """
    page = context.new_page()
    page.goto(origin + "/")
    page.evaluate("navigator.serviceWorker.ready.then(() => 1)")
    page.wait_for_function("navigator.serviceWorker.controller !== null")
    return page


def _stores(page: Page) -> list[str]:
    """The worker's stores this browser holds.

    Args:
        page: Any page of the address.

    Returns:
        Their names.
    """
    names: list[str] = page.evaluate("caches.keys()")
    return names


@CHROMIUM_ALONE
def test_opened_after_the_change_it_is_this_application(
    address: tuple[OneAddress, str, str], context: BrowserContext
) -> None:
    """With no gesture, and on the next opening too: the page reloaded was the former one's, kept by the browser."""
    served, origin, _ = address
    _holding_the_former(context, origin).close()
    served.former = False

    for _opening in range(2):
        page = context.new_page()
        page.goto(origin + "/")
        page.locator(SIGN_IN).wait_for(state="attached", timeout=PAGE_TIMEOUT_MS)
        page.wait_for_timeout(1_000)
        assert page.locator(FORMER).count() == 0
        assert not [name for name in _stores(page) if name.startswith("workbox-precache")]
        page.close()


def test_left_open_it_becomes_this_application_once_taken_back(
    address: tuple[OneAddress, str, str], context: BrowserContext
) -> None:
    """A phone taken out of a pocket: the page under the eyes is replaced."""
    served, origin, _ = address
    page = _holding_the_former(context, origin)
    served.former = False

    page.evaluate(TAKEN_BACK)

    page.locator(SIGN_IN).wait_for(state="attached", timeout=PAGE_TIMEOUT_MS)


def test_put_back_over_the_sign_in_page_it_takes_its_place_too(
    address: tuple[OneAddress, str, str], context: BrowserContext
) -> None:
    """The change leaves every phone on that page: nobody can sign in from it once the former one is back."""
    served, origin, _ = address
    served.former = False
    page = context.new_page()
    page.goto(origin + "/")
    page.locator(SIGN_IN).wait_for(state="attached")
    page.evaluate("navigator.serviceWorker.ready.then(() => 1)")
    page.wait_for_function("navigator.serviceWorker.controller !== null")
    page.evaluate(TAKEN_BACK)
    page.wait_for_timeout(1_000)
    assert page.locator(SIGN_IN).count() == 1, "this application still answers: the page stays"
    served.former = True

    page.evaluate(TAKEN_BACK)

    page.locator(FORMER).wait_for(timeout=PAGE_TIMEOUT_MS)


def test_the_former_application_put_back_takes_its_place_again(
    address: tuple[OneAddress, str, str], context: BrowserContext
) -> None:
    """The way back: the page left open said for good that it was no longer up to date."""
    served, origin, session = address
    served.former = False
    context.add_cookies([{"name": SESSION_COOKIE, "value": session, "url": origin}])
    page = context.new_page()
    page.goto(origin + "/")
    page.locator(DOCUMENT).wait_for(state="attached")
    page.evaluate("navigator.serviceWorker.ready.then(() => 1)")
    page.wait_for_function("navigator.serviceWorker.controller !== null")
    served.former = True

    page.evaluate(TAKEN_BACK)

    page.locator(FORMER).wait_for(timeout=PAGE_TIMEOUT_MS)
    page.close()
    again = context.new_page()
    again.goto(origin + "/acquisition")
    again.locator(FORMER).wait_for(timeout=PAGE_TIMEOUT_MS)
