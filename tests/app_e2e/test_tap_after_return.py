"""A control that looks ready takes the tap: the card that comes back, and every act one gesture asks once."""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable, Iterator
from contextlib import closing
from typing import TYPE_CHECKING

import pytest

from personalscraper.acquire.domain import FollowedSeries, WantedItem
from personalscraper.acquire.refusals import RefusalCause, SearchRefusals
from personalscraper.acquire.store import build_acquire_store
from personalscraper.app.store.store import AppStore
from personalscraper.app.tunnels.model import Rung, Tunnel, TunnelId
from personalscraper.conf.models.config import Config
from personalscraper.core.identity import MediaRef
from personalscraper.http_v1.session_cookie import SESSION_COOKIE
from tests._real_archives import damaged_at
from tests.app_e2e.conftest import PAGE_TIMEOUT_MS, AppServer
from tests.app_e2e.test_archives_kept import _VIDEO, _WHOLE, _run

if TYPE_CHECKING:
    from playwright.sync_api import Browser, BrowserContext, Locator, Page, WebSocketRoute

pytestmark = pytest.mark.app_e2e

_RELAUNCH = "[data-journey-requeue]"

#: A control nothing says to be waiting: neither disabled, nor busy, nor held.
_READY = ":not(:disabled):not([aria-busy='true']):not([data-gesture-held])"

#: Longer than a double tap and than what the interface takes to give a control back.
_AT_REST_MS = 1_200


@pytest.fixture
def context(browser: Browser) -> Iterator[BrowserContext]:
    """A phone: 390 pixels wide, and fingers for taps."""
    opened = browser.new_context(locale="en-US", viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True)
    opened.set_default_timeout(PAGE_TIMEOUT_MS)
    try:
        yield opened
    finally:
        opened.close()


@pytest.fixture
def stops_again(app_server: AppServer, signed_in_page: Page, test_config: Config) -> Iterator[Callable[[], None]]:
    """« To handle » open on a journey its archive stops; called, the journey runs, stops again and its card returns."""
    folder = test_config.paths.staging_dir / "001-MOVIES" / "Harbour (1999)"
    folder.mkdir(parents=True)
    (folder / "film.rar").write_bytes(damaged_at(_WHOLE, _VIDEO))
    tunnel = Tunnel(id=TunnelId("a"), created_at=900, updated_at=900, info_hash="ab" * 20)
    tunnel.release_name, tunnel.rung, tunnel.staging_path = "Harbour.1999.1080p.WEB-GRP", Rung.CLEAN, str(folder)
    page = signed_in_page
    streams: list[WebSocketRoute] = []

    def stream(socket: WebSocketRoute) -> None:
        """Open the page's stream."""
        streams.append(socket)
        socket.send(json.dumps({"type": "ws.hello", "data": {}}))

    page.context.route_web_socket("**/api/v1/events*", stream)
    with closing(AppStore(test_config.app_db_path)) as store:
        store.tunnels.save(tunnel)
        _run(store, test_config)
        page.goto(app_server.origin + "/acquisition")
        tab = re.compile("^To handle")
        page.get_by_role("tab", name=tab).or_(page.get_by_role("button", name=tab)).click()
        page.locator(_RELAUNCH).wait_for()
        page.wait_for_timeout(_AT_REST_MS)

        def again() -> None:
            """Run the journey to its stop, and have the page told."""
            _run(store, test_config)
            streams[-1].send(json.dumps({"id": "1-0", "type": "TunnelBlocked", "data": {}}))

        yield again


def _a_refused_search(config: Config) -> None:
    """Have « To handle » hold another card: a film whose every release is too large.

    Args:
        config: The server's configuration.
    """
    now = int(time.time())
    ref = MediaRef(tmdb_id=9100)
    refused = SearchRefusals(raw=1, causes={RefusalCause.OVER_SIZE: 1}, max_release_size_gb=15)
    with closing(build_acquire_store(config.acquire)) as store:
        followed = store.follow.add(FollowedSeries(media_ref=ref, title="Quiet Harbour", added_at=now, kind="movie"))
        wanted = store.wanted.add(
            WantedItem(media_ref=ref, kind="movie", status="pending", enqueued_at=now, followed_id=followed)
        )
        store.wanted.record_search_outcome(wanted, "all_filtered", 0, refusals=refused)


def _sent(page: Page, method: str, end: str) -> list[str]:
    """Keep the requests a page sends to the addresses with an ending.

    Args:
        page: The page.
        method: Their method.
        end: How their path ends.

    Returns:
        A list that grows with them.
    """
    sent: list[str] = []
    page.on(
        "request",
        lambda one: sent.append(one.url) if one.method == method and one.url.split("?")[0].endswith(end) else None,
    )
    return sent


def _tap(page: Page, control: Locator) -> tuple[float, float]:
    """Put a finger on the middle of a control, and say where."""
    box = control.bounding_box()
    assert box is not None
    at = (box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.touchscreen.tap(*at)
    return at


@pytest.mark.parametrize("after", [40, 500, 1_000])
def test_a_relaunch_is_taken_as_soon_as_its_card_is_back(
    signed_in_page: Page, stops_again: Callable[[], None], after: int
) -> None:
    """The button came back active and dropped every tap for a second (dev, 2026-12-30)."""
    page = signed_in_page
    sent = _sent(page, "POST", "/requeue")
    relaunch = page.locator(_RELAUNCH)
    at = _tap(page, relaunch)
    relaunch.wait_for(state="detached")
    page.wait_for_timeout(_AT_REST_MS)

    stops_again()
    page.locator(_RELAUNCH + _READY).wait_for()
    page.wait_for_timeout(after)
    page.touchscreen.tap(*at)

    page.wait_for_timeout(300)
    assert len(sent) == 2


def test_a_relaunch_back_where_another_card_had_been_looks_held_until_it_takes_a_tap(
    signed_in_page: Page, test_config: Config, stops_again: Callable[[], None]
) -> None:
    """It stood at full strength and dropped a tap for 450 ms: the other card had its place (dev, 2026-12-30)."""
    page = signed_in_page
    _a_refused_search(test_config)
    page.reload()
    page.get_by_role("tab", name=re.compile("^To handle")).or_(
        page.get_by_role("button", name=re.compile("^To handle"))
    ).click()
    relaunch = page.locator(_RELAUNCH)
    relaunch.wait_for()
    page.wait_for_timeout(_AT_REST_MS)
    sent = _sent(page, "POST", "/requeue")
    at = _tap(page, relaunch)
    relaunch.wait_for(state="detached")
    page.wait_for_timeout(_AT_REST_MS)
    under = page.evaluate("([x, y]) => document.elementFromPoint(x, y)?.closest('[data-part=\"card\"]')?.innerText", at)
    assert "Quiet Harbour" in (under or ""), "the other card took the place"

    # WHAT IS PAINTED, frame by frame, from the button's return.
    page.evaluate(
        """([selector, ready]) => {
            window.frames_seen = [];
            const look = () => {
                const button = document.querySelector(selector);
                if (button !== null) window.frames_seen.push(button.matches(ready));
                requestAnimationFrame(look);
            };
            requestAnimationFrame(look);
        }""",
        [_RELAUNCH, _READY],
    )
    stops_again()
    page.locator(_RELAUNCH + _READY).wait_for()
    assert page.evaluate("window.frames_seen[0]") is False, "never ready before it takes a tap"
    page.touchscreen.tap(*at)
    page.wait_for_timeout(300)

    assert len(sent) == 2


def test_a_held_switch_stays_dimmed_under_the_mouse(app_server: AppServer, browser: Browser) -> None:
    """The hover lit it back to 85 % while it dropped every click (dev, 2026-12-30)."""
    desktop = browser.new_context(locale="en-US", viewport={"width": 1440, "height": 900})
    try:
        desktop.add_cookies([{"name": SESSION_COOKIE, "value": app_server.owner_session, "url": app_server.origin}])
        page = desktop.new_page()
        page.goto(app_server.origin + "/account")
        switch = page.locator('[data-notification-type] [role="switch"]').first
        switch.wait_for()
        page.wait_for_timeout(_AT_REST_MS)
        switch.click()
        # Answered, and held for the end of the gesture alone.
        held = page.locator("[role='switch'][data-gesture-held]:not(:disabled):not([aria-busy='true'])")
        held.wait_for()
        page.wait_for_timeout(250)

        assert held.evaluate("(one) => [one.matches(':hover'), getComputedStyle(one).opacity]") == [True, "0.5"]
    finally:
        desktop.close()


def test_a_double_tap_relaunches_once_though_the_card_is_back_between_the_two(
    signed_in_page: Page, stops_again: Callable[[], None]
) -> None:
    """Back within the gesture, the button is drawn held; the moment it looks ready, it takes the tap."""
    page = signed_in_page
    sent = _sent(page, "POST", "/requeue")
    relaunch = page.locator(_RELAUNCH)
    at = _tap(page, relaunch)
    relaunch.wait_for(state="detached")
    stops_again()
    relaunch.wait_for()
    assert page.locator(_RELAUNCH + _READY).count() == 0
    page.touchscreen.tap(*at)
    page.wait_for_timeout(100)
    assert len(sent) == 1

    page.locator(_RELAUNCH + _READY).wait_for()
    page.touchscreen.tap(*at)
    page.wait_for_timeout(300)
    assert len(sent) == 2


@pytest.mark.parametrize(
    ("path", "control", "method", "end"),
    [
        # What turns: a switch.
        ("/account", '[data-notification-type] [role="switch"]', "PUT", "/obligation.met"),
        # A verb that keeps its meaning.
        ("/media/tmdb/949", "[data-rescrape]", "POST", "/rescrape"),
        # An act a component asks with a handler of its own.
        ("/accounts/roles/new", '[data-part="creation/submit"]', "POST", "/roles"),
    ],
    ids=["switch", "verb", "form"],
)
def test_a_control_takes_a_tap_the_moment_it_looks_ready(
    app_server: AppServer, signed_in_page: Page, path: str, control: str, method: str, end: str
) -> None:
    """Given back by a fast answer, it looked active and dropped the tap, whatever held it."""
    page = signed_in_page
    page.goto(app_server.origin + path)
    button = page.locator(control).first
    button.wait_for()
    if end == "/roles":
        page.route(
            "**/api/v1/roles", lambda one: one.fulfill(status=503) if one.request.method == "POST" else one.continue_()
        )
        page.locator('[data-part="role-create/name"]').fill("Neighbour")
    button.evaluate("(one) => one.scrollIntoView({ block: 'center', behavior: 'instant' })")
    page.wait_for_timeout(_AT_REST_MS)
    sent = _sent(page, method, end)

    _tap(page, button)
    page.wait_for_timeout(50)
    while not button.evaluate("(one, ready) => one.matches(ready)", _READY):
        page.wait_for_timeout(5)
    # THE REFUSAL SAID ABOVE IT may have moved it under the navigation.
    button.evaluate("(one) => one.scrollIntoView({ block: 'center', behavior: 'instant' })")
    _tap(page, button)
    page.wait_for_timeout(300)

    assert len(sent) == 2, sent
