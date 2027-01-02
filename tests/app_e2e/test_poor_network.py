"""A phone whose network comes and goes: open, browse, open a sheet, ask for a medium, follow, mark as seen.

Each act says what became of it and is done once, a list already read stays readable and does not move, the
network's return reads again with no tap, and nothing waits for ever. The network is cut three ways: the browser
says it has none (``set_offline``), a request is refused before the server, and a request is cut after the server
took it. An act kept through a cut of the writes, and a server or a client that stops answering, are held by
``test_acts_kept.py`` and ``test_service_down.py``.
"""

from __future__ import annotations

import json
import time
from contextlib import closing
from pathlib import Path
from typing import TYPE_CHECKING, Final

import pytest

from personalscraper.app.store.store import AppStore
from personalscraper.app.tunnels.model import ClosureReason, Rung, Tunnel, TunnelId
from personalscraper.conf.models.config import Config
from tests.app_e2e.conftest import AppServer
from tests.app_e2e.test_library import _shelve_a_long_library

if TYPE_CHECKING:
    from playwright.sync_api import Page, Request, Route, WebSocketRoute

pytestmark = pytest.mark.app_e2e

_SHOW = "/media/tvdb/404040"
_FOLLOWED = "/api/v1/acquisition/followed"
_NOTICES = "/api/v1/notices"

#: What an act says once it is kept.
_KEPT: Final = "Offline: the action is kept"

#: Longer than the outbox's first tries and than a toast.
_SETTLE_MS: Final = 6_000

#: Past the deadline of a request nothing answers (60 s), with the next try's wait.
_PAST_DEADLINE_MS: Final = 75_000


def _writes(page: Page, end: str) -> list[Request]:
    """Keep the writes a page sends to one address.

    Args:
        page: The page.
        end: How their path ends.

    Returns:
        A list that grows with them.
    """
    sent: list[Request] = []
    page.on("request", lambda one: sent.append(one) if one.method != "GET" and one.url.endswith(end) else None)
    return sent


def _taken_then_cut(route: Route) -> None:
    """Let the server take a write, and cut its answer; let the reads through.

    Args:
        route: The request met.
    """
    if route.request.method == "GET":
        route.fallback()
        return
    route.fetch()
    route.abort("connectionreset")


def _go_to(page: Page, path: str) -> None:
    """Send an open application to an address, as a link inside it does: nothing is loaded again.

    Args:
        page: The page.
        path: The address.
    """
    page.evaluate("(path) => { history.pushState({}, '', path); dispatchEvent(new PopStateEvent('popstate')); }", path)


def test_an_application_opened_without_the_network_says_it_and_comes_back_by_itself(
    app_server: AppServer, signed_in_page: Page
) -> None:
    """The phone has the application and no network: it says so, never the sign-in, then draws the library."""
    page = signed_in_page
    page.goto(app_server.origin + "/media")
    page.get_by_text(app_server.library.movie, exact=True).wait_for()
    # The shell is kept by the worker once the application runs: wait for its bundles.
    page.wait_for_function(
        """async () => {
          for (const name of await caches.keys()) {
            const held = await (await caches.open(name)).keys();
            if (held.some((one) => one.url.endsWith(".js") && one.url.includes("/vite/"))) return true;
          }
          return false;
        }"""
    )
    page.context.set_offline(True)
    page.reload()

    page.get_by_text("Unable to load your account.").wait_for()
    assert page.locator('input[type="password"]:visible').count() == 0

    page.context.set_offline(False)

    page.get_by_text(app_server.library.movie, exact=True).wait_for()


def test_a_sheet_never_read_says_so_without_the_network_and_is_read_at_its_return(
    app_server: AppServer, signed_in_page: Page
) -> None:
    """Its places stayed grey for as long as the network was away: nothing said the sheet was not read."""
    page = signed_in_page
    page.goto(app_server.origin + "/account")
    page.locator("[data-notification-type]").first.wait_for()
    page.context.set_offline(True)
    _go_to(page, _SHOW)

    page.get_by_text("Unable to load this sheet.").wait_for()
    assert page.locator('[data-part="media/main"] [data-skeleton]:visible').count() == 0

    page.context.set_offline(False)

    page.get_by_text("Provider synopsis.").wait_for()
    assert page.get_by_text("Unable to load this sheet.").count() == 0


def test_a_search_asked_without_the_network_says_so_and_answers_at_its_return(
    app_server: AppServer, signed_in_page: Page
) -> None:
    """The count stayed a grey line until the network came back, with no word and no way to try again."""
    page = signed_in_page
    page.goto(app_server.origin + "/add")
    page.locator("#addq").wait_for()
    page.wait_for_load_state("networkidle")
    page.context.set_offline(True)
    page.locator("#addq").fill("Fargo")
    page.keyboard.press("Enter")

    page.get_by_text("Unable to load the search.").wait_for()

    page.context.set_offline(False)

    page.get_by_text("1996 · Movie").wait_for()
    assert page.get_by_text("Unable to load the search.").count() == 0


def test_a_list_already_read_stays_and_does_not_move_through_a_cut(
    app_server: AppServer, signed_in_page: Page, test_config: Config
) -> None:
    """Scrolled, the network gone, another page and back, then its return: the same titles at the same place."""
    assert test_config.indexer.db_path is not None
    _shelve_a_long_library(Path(test_config.indexer.db_path))
    page = signed_in_page
    page.goto(app_server.origin + "/media")
    page.locator("#libitems :is([data-part='tile'], [data-part='card/body'])").first.wait_for()
    page.wait_for_load_state("networkidle")
    page.locator("#port").evaluate("(port) => port.scrollTo({ top: 1500, behavior: 'instant' })")
    page.wait_for_timeout(1_000)
    read = "() => [document.querySelector('#port').scrollTop, document.querySelector('#libitems').innerText]"
    at = page.evaluate(read)
    assert at[0] > 0

    page.context.set_offline(True)
    page.wait_for_timeout(1_000)
    assert page.evaluate(read) == at
    # A TITLE OPENED AND LEFT: the list is as it was, whatever the sheet could read.
    page.mouse.click(195, 420)
    page.wait_for_url("**/media/**")
    page.wait_for_timeout(1_000)
    page.go_back()
    page.wait_for_url("**/media")
    page.wait_for_timeout(1_000)
    assert page.evaluate(read) == at
    assert page.get_by_text("Unable to load the library.").count() == 0

    page.context.set_offline(False)
    page.wait_for_timeout(_SETTLE_MS)

    assert page.evaluate(read) == at


@pytest.mark.parametrize("cut", ["before the server", "after the server took it"])
def test_a_film_asked_through_a_cut_is_asked_once_and_said(
    app_server: AppServer, signed_in_page: Page, cut: str
) -> None:
    """« Add » with the link cut: the result says it waits, then that it is followed, and one follow exists."""
    page = signed_in_page
    sent = _writes(page, _FOLLOWED)
    page.goto(app_server.origin + "/add?q=Fargo")
    result = page.locator("[data-panel]").filter(has_text="Movie · TMDB").filter(has_text="Fargo")
    result.click()
    handler = _taken_then_cut if cut.startswith("after") else lambda route: route.abort("connectionfailed")
    page.route(f"**{_FOLLOWED}", handler)
    page.locator("[data-add]").click()

    page.get_by_text(_KEPT).wait_for()
    result.get_by_text("Add waiting to be sent").wait_for()
    page.unroute(f"**{_FOLLOWED}")

    result.get_by_text("Already followed").wait_for()
    assert [one["title"] for one in page.request.get(app_server.origin + _FOLLOWED).json()] == ["Fargo"]
    assert len({one.headers["idempotency-key"] for one in sent}) == 1
    tried = len(sent)
    page.wait_for_timeout(_SETTLE_MS)
    assert len(sent) == tried


@pytest.mark.parametrize("way", ["offline", "taken then cut"])
def test_a_follow_through_a_cut_follows_once_and_is_said(app_server: AppServer, signed_in_page: Page, way: str) -> None:
    """« Follow » with no network, or its answer lost: kept, said, then followed once, with no tap."""
    page = signed_in_page
    sent = _writes(page, _FOLLOWED)
    page.goto(app_server.origin + _SHOW)
    follow = page.locator('[data-part="sheet/actions"] [data-follow]')
    follow.wait_for()
    if way == "offline":
        page.context.set_offline(True)
    else:
        page.route(f"**{_FOLLOWED}", _taken_then_cut)
    follow.click()
    page.get_by_text(_KEPT).wait_for()
    if way == "offline":
        page.context.set_offline(False)
    else:
        page.unroute(f"**{_FOLLOWED}")

    page.locator('[data-part="sheet/actions"] :is([data-pause], [data-pause-own])').first.wait_for()
    assert [one["title"] for one in page.request.get(app_server.origin + _FOLLOWED).json()] == ["Outer Range"]
    assert len({one.headers["idempotency-key"] for one in sent}) == 1


def _closed_journey(test_config: Config) -> None:
    """Write a journey that closed without filing, for « To handle » to tell.

    Args:
        test_config: The server's configuration.
    """
    tunnel = Tunnel(id=TunnelId("a"), created_at=900, updated_at=900, info_hash="ab" * 20)
    tunnel.release_name, tunnel.rung = "Harbour.1999.1080p.WEB-GRP", Rung.CLEAN
    tunnel.close(ClosureReason.SUPERSEDED, "Harbour.1999.2160p.WEB-GRP", 950)
    with closing(AppStore(test_config.app_db_path)) as store:
        store.tunnels.save(tunnel)


@pytest.mark.parametrize("way", ["offline", "taken then cut"])
def test_a_card_marked_as_seen_through_a_cut_is_marked_once_and_leaves(
    app_server: AppServer, signed_in_page: Page, test_config: Config, way: str
) -> None:
    """« Mark as seen » with no answer: the card leaves, the act is said kept, sent once and never drawn again."""
    _closed_journey(test_config)
    page = signed_in_page
    sent = _writes(page, "/closure/seen")
    page.goto(app_server.origin + "/acquisition?tab=todo")
    card = page.locator('[data-part="card/body"]').filter(has_text="Harbour")
    card.click()
    seen = page.locator('[data-part="sheet/action"]', has_text="Mark as seen")
    seen.wait_for()
    if way == "offline":
        page.context.set_offline(True)
    else:
        page.route("**/closure/seen", _taken_then_cut)
    seen.click()

    page.get_by_text(_KEPT).wait_for()
    card.wait_for(state="detached")
    if way == "offline":
        page.context.set_offline(False)
    else:
        page.unroute("**/closure/seen")

    page.wait_for_timeout(_SETTLE_MS)
    assert card.count() == 0
    assert len({one.headers["idempotency-key"] for one in sent}) == 1
    assert not page.locator('[data-part="shell/connection-notice"]').is_visible()
    page.reload()
    page.locator("[data-acqtab]").first.wait_for()
    page.wait_for_load_state("networkidle")
    assert card.count() == 0


def _notify(test_config: Config, owner: str, now: float) -> None:
    """Raise one notice for an account.

    Args:
        test_config: The server's configuration.
        owner: The account's id.
        now: When.
    """
    with closing(AppStore(test_config.app_db_path)) as store:
        store.notices.insert_notice(owner, "account.sign_in.device", {"device": "Firefox · Linux"}, now=now)


def test_the_notices_marked_read_through_a_cut_can_be_marked_again_later(
    app_server: AppServer, signed_in_page: Page, test_config: Config
) -> None:
    """Held and then sent, the button stayed off: the notices that came next could not be marked read."""
    page = signed_in_page
    streams: list[WebSocketRoute] = []

    def stream(socket: WebSocketRoute) -> None:
        """Open the page's stream."""
        streams.append(socket)
        socket.send(json.dumps({"type": "ws.hello", "data": {}}))

    page.context.route_web_socket("**/api/v1/events*", stream)
    owner: str = page.request.get(app_server.origin + "/api/v1/auth/me").json()["id"]
    _notify(test_config, owner, time.time() - 60)
    page.goto(app_server.origin + "/account")
    notices = page.locator('[data-part="profile/notices"]')
    mark = notices.get_by_role("button", name="Mark all as read")
    mark.wait_for()
    page.route(f"**{_NOTICES}/read", lambda route: route.abort("connectionfailed"))
    mark.click()
    notices.locator('[data-part="profile/notices-held"]').wait_for()
    page.unroute(f"**{_NOTICES}/read")
    page.wait_for_function("""() => document.querySelector('[data-part="profile/notices"]').dataset.unread === "0\"""")

    _notify(test_config, owner, time.time())
    streams[-1].send(json.dumps({"id": "1-0", "type": "OwnAccountMoved", "data": {}}))

    notices.locator("[data-unread]").wait_for()
    mark.click()
    page.wait_for_function("""() => document.querySelector('[data-part="profile/notices"]').dataset.unread === "0\"""")


def test_a_kept_act_whose_sender_is_not_named_is_sent_once_the_silence_ends(
    app_server: AppServer, signed_in_page: Page
) -> None:
    """The question « who is signed in » swallowed, the queue waited on it for ever and its button stayed busy."""
    page = signed_in_page
    page.goto(app_server.origin + _SHOW)
    follow = page.locator('[data-part="sheet/actions"] [data-follow]')
    follow.wait_for()
    page.route(f"**{_FOLLOWED}", lambda route: route.abort("connectionfailed"))
    swallowed: list[Route] = []
    # THE FIRST QUESTION IS NEVER ANSWERED, as on a network that takes a request and loses it.
    page.route("**/api/v1/auth/me", lambda route: swallowed.append(route) if not swallowed else route.fallback())
    follow.click()
    page.get_by_text(_KEPT).wait_for()
    page.unroute(f"**{_FOLLOWED}")

    page.locator('[data-part="sheet/actions"] :is([data-pause], [data-pause-own])').first.wait_for(
        timeout=_PAST_DEADLINE_MS
    )
    assert swallowed


def test_an_application_opened_on_a_slow_network_waits_and_then_draws(
    app_server: AppServer, signed_in_page: Page
) -> None:
    """Nothing answered yet: neither the sign-in nor a failure, and the library once the answers come."""
    page = signed_in_page
    held: list[Route] = []
    page.route("**/api/v1/auth/me", held.append)
    page.goto(app_server.origin + "/media")
    page.wait_for_timeout(_SETTLE_MS)

    assert page.locator('input[type="password"]:visible').count() == 0
    assert page.get_by_text("Unable to load your account.").count() == 0

    for route in held:
        route.continue_()
    page.unroute("**/api/v1/auth/me")

    page.get_by_text(app_server.library.movie, exact=True).wait_for()


def test_a_follow_on_a_slow_network_is_sent_once_however_often_it_is_tapped(
    app_server: AppServer, signed_in_page: Page
) -> None:
    """The answer late, the control holds: the second tap asks nothing."""
    page = signed_in_page
    sent = _writes(page, _FOLLOWED)
    page.goto(app_server.origin + _SHOW)
    follow = page.locator('[data-part="sheet/actions"] [data-follow]')
    follow.wait_for()
    page.wait_for_load_state("networkidle")
    held: list[Route] = []
    page.route(
        f"**{_FOLLOWED}", lambda route: held.append(route) if route.request.method == "POST" else route.fallback()
    )
    follow.evaluate("(one) => one.scrollIntoView({ block: 'center', behavior: 'instant' })")
    page.wait_for_timeout(1_000)
    box = follow.bounding_box()
    assert box is not None
    at = (box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.mouse.click(*at)
    page.wait_for_timeout(_SETTLE_MS)
    page.mouse.click(*at)
    page.wait_for_timeout(1_000)

    assert len(sent) == 1
    held[0].continue_()

    page.locator('[data-part="sheet/actions"] :is([data-pause], [data-pause-own])').first.wait_for()
    assert len(sent) == 1
