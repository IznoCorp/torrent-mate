"""What stays open on the built client while something moves elsewhere: loaded once, never loaded again."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

import pytest

from personalscraper.app.accounts.actor import RoleKind
from personalscraper.app.accounts.ids import AccountId, RoleId
from personalscraper.app.accounts.model import Account, Role
from personalscraper.app.accounts.rights import Right
from personalscraper.app.composition import build_app_services
from personalscraper.app.store.store import AppStore
from personalscraper.config import Settings
from personalscraper.core.event_bus import EventBus
from personalscraper.http_v1.session_cookie import SESSION_COOKIE
from personalscraper.i18n import Language
from tests.app_e2e.conftest import AppServer

if TYPE_CHECKING:
    from playwright.sync_api import BrowserContext, Page, Route, WebSocketRoute

    from personalscraper.conf.models.config import Config

pytestmark = pytest.mark.app_e2e

_TITLE: Final = "An Invented Film"

#: Where a run keeps its screens, for a pull request to show them; none kept without it.
_SCREENS: Final = os.environ.get("APP_E2E_SCREENS")

_SIZES: Final = [(390, 844), (1440, 900)]


def _rungs(*, filed: bool) -> list[dict[str, Any]]:
    """A journey's steps, one of a download under way or one of a film just filed.

    Args:
        filed: Whether the film is filed.

    Returns:
        The steps, as the server serves them.
    """
    names = ["requested", "searched", "grabbed", "downloading", "arrived", "identified", "shelved", "verified"]
    done = names[: names.index("verified")] if filed else names[:2]
    under_way = names[len(done)]
    return [
        {
            "rung": name,
            "state": "done" if name in done else "now" if name == under_way else "pending",
            "at": time.time() - 3600 + 60 * place if name in done or name == under_way else None,
            "reason": None,
        }
        for place, name in enumerate(names)
    ]


class _Acquisitions:
    """The acquisition reads, answered in the page: what they hold moves, and so does the right to see it."""

    def __init__(self, page: Page) -> None:
        """Answer the reads and hold the page's stream.

        Args:
            page: The page, not opened yet.
        """
        self.filed = False
        self.seen = True
        self._streams: list[WebSocketRoute] = []
        self._told = 0
        page.context.route_web_socket("**/api/v1/events*", self._stream)
        page.route("**/api/v1/acquisition/to-handle*", self._queue)
        page.route("**/api/v1/acquisition/journeys/*", self._journey)

    def _stream(self, socket: WebSocketRoute) -> None:
        """Open the page's stream.

        Args:
            socket: The stream.
        """
        self._streams.append(socket)
        socket.send(json.dumps({"type": "ws.hello", "data": {}}))

    def _queue(self, route: Route) -> None:
        """Answer the queue.

        Args:
            route: The request.
        """
        card = {
            "title": _TITLE,
            "kind": "movie",
            "ids": {"tmdb": 41},
            "poster": None,
            "season": None,
            "episode": None,
            "journeyId": "tunnel-41",
            "acquisitionId": "41",
            "mediaId": None,
            "requesters": [{"id": "somebody", "name": "Somebody Else"}],
            "ladder": _rungs(filed=self.filed),
        }
        cards = [card] if self.seen else []
        route.fulfill(json={"takeable": [], "inFlight": cards, "blocked": [], "arrivals": [], "outages": []})

    def _journey(self, route: Route) -> None:
        """Answer the journey, or refuse it as the server refuses one the account may not see.

        Args:
            route: The request.
        """
        if self.seen:
            route.fulfill(json=_rungs(filed=self.filed))
        else:
            refusal = {"title": "Bad Request", "status": 400, "detail": "", "code": "request.invalid"}
            route.fulfill(status=400, json={**refusal, "params": {"keys": ["journeyId"]}})

    def tell(self, event: str) -> None:
        """Send an event to the page.

        Args:
            event: Its type.
        """
        self._told += 1
        self._streams[-1].send(json.dumps({"id": f"{self._told}-0", "type": event, "data": {}}))


def _keep(page: Page, name: str) -> None:
    """Keep the screen when the run is asked to.

    Args:
        page: The page.
        name: The screen's name.
    """
    if _SCREENS is not None:
        page.wait_for_timeout(600)
        page.screenshot(path=Path(_SCREENS) / f"{name}.png")


@pytest.mark.parametrize(("width", "height"), _SIZES)
def test_a_journey_left_open_climbs_then_closes_when_its_medium_is_hidden(
    app_server: AppServer, signed_in_page: Page, width: int, height: int
) -> None:
    """It said « downloading » to the end of the filing, and named a medium the account could see no more."""
    page = signed_in_page
    page.set_viewport_size({"width": width, "height": height})
    acquisitions = _Acquisitions(page)
    page.goto(f"{app_server.origin}/acquisition?panel=ladder:41")
    sheet = page.locator("#sheetin")
    sheet.get_by_text(_TITLE).first.wait_for()
    page.wait_for_load_state("networkidle")
    before = sheet.inner_text()
    _keep(page, f"journey-before-{width}")

    acquisitions.filed = True
    acquisitions.tell("TunnelProgressed")
    page.wait_for_function(
        "(before) => document.querySelector('#sheetin').innerText !== before", arg=before, timeout=2_000
    )
    _keep(page, f"journey-after-{width}")

    acquisitions.seen = False
    acquisitions.tell("AccountRightsChanged")
    page.get_by_text("Your rights have changed").wait_for(timeout=2_000)
    page.locator("#sheet[data-open]").wait_for(state="detached")
    # THE LIST UNDER IT TOO; the closed sheet keeps its last markup, off the screen.
    page.wait_for_function(
        """(title) => {
          const page = document.body.cloneNode(true);
          page.querySelector('#sheet').remove();
          return !page.textContent.includes(title);
        }""",
        arg=_TITLE,
        timeout=2_000,
    )
    _keep(page, f"rights-withdrawn-{width}")


@pytest.mark.parametrize(("width", "height"), _SIZES)
def test_the_grid_of_follows_left_open_counts_what_is_asked_elsewhere(
    app_server: AppServer, signed_in_page: Page, width: int, height: int
) -> None:
    """Five of ten missing episodes are asked on another screen: the tile, left open, says five are missing."""
    from playwright.sync_api import expect  # noqa: PLC0415

    page = signed_in_page
    page.set_viewport_size({"width": width, "height": height})
    acquisitions = _Acquisitions(page)
    acquisitions.seen = False
    follow: dict[str, Any] = {
        **{"title": "Invented Harbour", "kind": "show", "ids": {"tvdb": 9001}, "year": 2022, "poster": None},
        **{"showStatus": "ended", "addedAt": 1, "nextAirDate": None, "searches": 1, "owned": 36, "aired": 46},
        **{"status": "to_grab", "requesters": [{"id": "somebody", "name": "Somebody Else"}]},
    }
    page.route("**/api/v1/acquisition/followed", lambda route: route.fulfill(json=[follow]))
    page.goto(f"{app_server.origin}/acquisition?tab=follows")
    page.locator("[data-fmode=grid]").click()
    badge = page.locator("[data-part=grid] [data-part='tile/badge']")
    expect(badge).to_have_text("10")
    page.wait_for_load_state("networkidle")
    _keep(page, f"follows-grid-before-{width}")

    follow.update(status="acquiring", onItsWay=5)
    acquisitions.tell("WantedEnqueued")
    expect(badge).to_have_text("5", timeout=5_000)
    _keep(page, f"follows-grid-after-{width}")


#: What a member's role carries of the acquisitions, and what each account of the play has besides.
_MEMBER: Final = frozenset(
    {
        Right.LIBRARY_READ,
        Right.ACQUISITION_REQUEST,
        Right.ACQUISITION_FOLLOW,
        Right.ACQUISITION_PILOT_OWN,
        Right.ACQUISITION_QUALITY_OWN,
        Right.ACQUISITION_TODO_VIEW,
    }
)
_SEES_OTHERS: Final = _MEMBER | {Right.ACQUISITION_SEE_OTHERS}


def _session(config: Config, account_id: str, rights: frozenset[Right] | None) -> tuple[str, str]:
    """Open a session for the owner, or for a new account of a role of its own.

    Args:
        config: The server's configuration.
        account_id: The new account's id.
        rights: Its role's rights; None for the server's owner, its Admin.

    Returns:
        The session's token and the account's id.
    """
    services = build_app_services(config, Settings(_env_file=None), event_bus=EventBus())  # type: ignore[call-arg]
    store = AppStore(config.app_db_path)
    try:
        account = services.credentials.owner_account_id()
        assert account is not None
        if rights is not None:
            role = Role(id=RoleId(f"role-{account_id}"), name=account_id, kind=RoleKind.ORDINARY, rights=rights)
            store.roles.insert_role(role, now=1.0)
            account = AccountId(account_id)
            store.accounts.insert_account(
                Account(
                    id=account,
                    name=account_id,
                    email=f"{account_id}@example.org",
                    avatar="",
                    role_id=role.id,
                    password_hash=None,
                    created_at=1.0,
                    updated_at=1.0,
                    language=Language.EN,
                )
            )
        return services.credentials.open_proven_session(account, user_agent="app-e2e").session_token, str(account)
    finally:
        store.close()
        services.close()


def _stopped(title: str, number: int, asker: str, reason: str) -> dict[str, Any]:
    """A film stopped on its ladder, as the server serves it.

    Args:
        title: Its title.
        number: What its ids are made of.
        asker: Who asked for it.
        reason: Why it is stopped.

    Returns:
        The card.
    """
    rungs = _rungs(filed=False)
    for rung in rungs:
        if rung["rung"] == "identified":
            rung.update(state="blocked", reason=reason, resumes="hand", blockedSince=int(time.time()) - number)
        elif rung["rung"] in {"requested", "searched", "grabbed", "downloading", "arrived"}:
            rung.update(state="done", at=time.time() - 3600)
    return {
        **{"title": title, "kind": "movie", "ids": {"tmdb": number}, "poster": None, "season": None, "episode": None},
        **{"journeyId": f"tunnel-{number}", "acquisitionId": str(number), "mediaId": f"{number:016x}"},
        **{"requesters": [{"id": asker, "name": asker}], "ladder": rungs},
        **({"failedStep": "scrape"} if reason == "step_error" else {}),
    }


@pytest.mark.parametrize(("width", "height"), _SIZES)
@pytest.mark.parametrize(
    ("name", "rights", "offered", "listed"),
    [
        ("admin", None, ["Their Step", "My Step", "Their Name"], 3),
        ("reader", _SEES_OTHERS, ["My Step"], 3),
        ("pilot", _SEES_OTHERS | {Right.ACQUISITION_PILOT_ANY}, ["Their Step", "My Step"], 3),
        ("alone", _MEMBER, ["My Step"], 1),
    ],
)
def test_the_badge_the_tab_and_the_first_view_say_what_the_account_can_do(
    app_server: AppServer,
    test_config: Config,
    context: BrowserContext,
    name: str,
    rights: frozenset[Right] | None,
    offered: list[str],
    listed: int,
    width: int,
    height: int,
) -> None:
    """Another's card counts for who may settle it, not for who only reads it; « All » shows the rest."""
    from playwright.sync_api import expect  # noqa: PLC0415

    token, me = _session(test_config, name, rights)
    context.add_cookies([{"name": SESSION_COOKIE, "value": token, "url": app_server.origin}])
    page = context.new_page()
    page.set_viewport_size({"width": width, "height": height})
    acquisitions = _Acquisitions(page)
    cards = [
        _stopped("Their Step", 51, "somebody", "step_error"),
        _stopped("My Step", 52, me, "step_error"),
        _stopped("Their Name", 53, "somebody", "identity_pending"),
    ]
    # AS THE SERVER FILTERS IT: an account that may not see others' is served its own alone.
    sees_others = rights is None or Right.ACQUISITION_SEE_OTHERS in rights
    served = [card for card in cards if sees_others or card["requesters"][0]["id"] == me]
    queue = {"takeable": [], "inFlight": [], "blocked": [], "arrivals": served, "outages": [], "lostSeeds": []}
    page.route("**/api/v1/acquisition/to-handle*", lambda route: route.fulfill(json=queue))

    page.goto(f"{app_server.origin}/acquisition?tab=todo")

    titles = page.locator("main [data-part='card/title']:visible, #port [data-part='card/title']:visible")
    pill = page.locator("[data-todo-filter-pill]")
    count = str(len(offered))
    expect(page.locator("[data-acqtab=todo] [data-part='segment/count']")).to_have_text(count)
    # The bar's button on a phone, the side navigation's entry on a desktop.
    expect(page.locator("a[data-navgo=acq]:visible, button[data-page=acq]:visible").first).to_contain_text(count)
    expect(pill).to_have_text(f"For you{count}")
    expect(titles).to_have_count(len(offered))
    assert sorted(titles.all_inner_texts()) == sorted(offered)
    _keep(page, f"todo-{name}-yours-{width}")

    pill.click()
    # BY THE KEYBOARD: a tap is refused while the panel slides in, and the robot is quicker than the slide.
    page.locator("[data-todo-filter=all]").press("Enter")
    whole = "All" if listed == len(offered) else f"All, {count} for you"
    expect(pill).to_have_text(f"{whole}{listed}")
    expect(titles).to_have_count(listed)
    # THE PILL STAYS WHOLE on a phone: nothing of the zone is cut nor makes the page scroll sideways.
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    _keep(page, f"todo-{name}-all-{width}")

    # SETTLED ELSEWHERE while the list is open: every figure follows the event by itself.
    queue["arrivals"] = [card for card in served if card["title"] != "My Step"]
    acquisitions.tell("TunnelProgressed")
    expect(titles).to_have_count(listed - 1)
    left = page.locator("[data-acqtab=todo] [data-part='segment/count']")
    if len(offered) == 1:
        expect(left).to_have_count(0)
    else:
        expect(left).to_have_text(str(len(offered) - 1))
