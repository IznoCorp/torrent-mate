"""The follow of a show on its full sheet, and one gesture as one act there and on a switch."""

from __future__ import annotations

import json
from datetime import date
from typing import TYPE_CHECKING

import pytest

from personalscraper.acquire.domain import AiredEpisode, FollowedSeries, SeriesCatalog
from tests.app_e2e.conftest import AppServer, OfflineProviders

if TYPE_CHECKING:
    from playwright.sync_api import Locator, Page, Request, Route, WebSocketRoute

pytestmark = pytest.mark.app_e2e

_SHOW = "/media/tvdb/404040"
_FOLLOWED = "/api/v1/acquisition/followed"
_FOLLOW = f"{_FOLLOWED}/tvdb:404040"

#: Keeps every pause the sheet draws, at each change of the document.
_WATCH_PAUSES = """() => {
  window.pauses = [];
  new MutationObserver(() => window.pauses.push(
    [...document.querySelectorAll('[data-part="sheet/actions"] :is([data-pause], [data-pause-own])')]
      .map((one) => one.textContent.trim()).join("+"),
  )).observe(document, { subtree: true, childList: true, characterData: true, attributes: true });
}"""


def _writes(page: Page) -> list[Request]:
    """Keep the writes a page sends to its follow.

    Args:
        page: The page.

    Returns:
        A list that grows with them.
    """
    sent: list[Request] = []
    page.on("request", lambda request: sent.append(request) if request.method in ("PATCH", "PUT") else None)
    return sent


def _follow(page: Page, app_server: AppServer) -> None:
    """Follow the seeded show as the interface does.

    Args:
        page: A signed-in page.
        app_server: The server.
    """
    answer = page.request.post(
        app_server.origin + _FOLLOWED,
        data={"title": app_server.library.show, "kind": "show", "provider": "tvdb", "providerId": 404040},
        headers={"Origin": app_server.origin, "Idempotency-Key": "follow-the-show"},
    )
    assert answer.status == 200, answer.text()


def _pause(page: Page) -> Locator:
    """Locate the pause of the sheet.

    Args:
        page: The page.

    Returns:
        It.
    """
    return page.locator('[data-part="sheet/actions"] :is([data-pause], [data-pause-own])')


def _middle(button: Locator) -> tuple[float, float]:
    """Bring a button to the middle of the screen, clear of the navigation, and say where the finger goes.

    Args:
        button: The button.

    Returns:
        Its middle.
    """
    button.evaluate("(one) => one.scrollIntoView({ block: 'center' })")
    box = button.bounding_box()
    assert box is not None
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2


@pytest.mark.parametrize("gap", [60, 200, 400])
def test_two_taps_of_one_gesture_pause_once(app_server: AppServer, signed_in_page: Page, gap: int) -> None:
    """A double tap paused, then resumed: the person believed the follow paused."""
    page = signed_in_page
    _follow(page, app_server)
    page.goto(app_server.origin + _SHOW)
    _pause(page).get_by_text("Pause", exact=True).wait_for()
    sent = _writes(page)

    # THE FINGER DOES NOT MOVE: the second tap lands where the first did, whatever is drawn there by then.
    at = _middle(_pause(page))
    page.mouse.click(*at)
    page.wait_for_timeout(gap)
    page.mouse.click(*at)
    page.wait_for_timeout(1_000)

    assert [one.post_data_json for one in sent] == [{"status": "disabled"}]
    assert page.request.get(app_server.origin + _FOLLOWED).json()[0]["status"] == "disabled"

    # RESUMED ON PURPOSE, a moment later.
    page.mouse.click(*at)
    _pause(page).get_by_text("Pause", exact=True).wait_for()
    page.wait_for_timeout(300)
    assert len(sent) == 2


def test_a_show_just_followed_offers_one_pause_and_a_double_tap_leaves_it_followed(
    app_server: AppServer, signed_in_page: Page
) -> None:
    """« Follow » left its place to two pauses until a reload; a second tap there would pause the new follow."""
    page = signed_in_page
    page.goto(app_server.origin + _SHOW)
    follow = page.locator('[data-part="sheet/actions"] [data-follow]')
    follow.wait_for()
    sent = _writes(page)
    at = _middle(follow)
    page.evaluate(_WATCH_PAUSES)

    page.mouse.click(*at)
    page.wait_for_timeout(400)
    page.mouse.click(*at)
    _pause(page).first.wait_for()
    page.wait_for_timeout(1_000)

    drawn = page.evaluate("window.pauses")
    seen = [one for index, one in enumerate(drawn) if index == 0 or one != drawn[index - 1]]
    assert seen in (["", "Pause"], ["Pause"])
    assert sent == []


def test_a_follow_removed_in_another_tab_leaves_an_open_sheet(app_server: AppServer, signed_in_page: Page) -> None:
    """The sheet said the follow active, with its pause, long after its removal."""
    page = signed_in_page
    _follow(page, app_server)
    streams: list[WebSocketRoute] = []

    def stream(socket: WebSocketRoute) -> None:
        """Open the page's stream."""
        streams.append(socket)
        socket.send(json.dumps({"type": "ws.hello", "data": {}}))

    page.context.route_web_socket("**/api/v1/events*", stream)
    page.goto(app_server.origin + _SHOW)
    _pause(page).wait_for()
    page.wait_for_timeout(1_500)

    removed = page.request.delete(
        app_server.origin + _FOLLOW, headers={"Origin": app_server.origin, "Idempotency-Key": "leave-the-show"}
    )
    assert removed.ok, removed.text()
    streams[-1].send(json.dumps({"id": "1-0", "type": "SeriesUnfollowed", "data": {}}))

    page.locator('[data-part="sheet/actions"] [data-follow]').wait_for()
    assert _pause(page).count() == 0


def test_a_pause_refused_because_the_follow_is_gone_redraws_the_sheet_and_says_so(
    app_server: AppServer, signed_in_page: Page
) -> None:
    """The tap answered « the change did not go through » and left its button."""
    page = signed_in_page
    _follow(page, app_server)
    page.goto(app_server.origin + _SHOW)
    _pause(page).wait_for()
    removed = page.request.delete(
        app_server.origin + _FOLLOW, headers={"Origin": app_server.origin, "Idempotency-Key": "leave-the-show"}
    )
    assert removed.ok, removed.text()

    _pause(page).click()

    page.get_by_text("is no longer followed").wait_for()
    page.locator('[data-part="sheet/actions"] [data-follow]').wait_for()
    assert _pause(page).count() == 0


@pytest.mark.parametrize("gap", [60, 200, 400])
def test_two_taps_of_one_gesture_turn_a_switch_once(app_server: AppServer, signed_in_page: Page, gap: int) -> None:
    """Every switch is one component: turned at the tap, it was turned back as soon as its write had answered."""
    page = signed_in_page
    page.goto(app_server.origin + "/account")
    switch = page.locator('[data-notification-type] [role="switch"]').first
    switch.wait_for()
    before = switch.get_attribute("aria-checked")
    at = _middle(switch)

    page.mouse.click(*at)
    page.wait_for_timeout(gap)
    page.mouse.click(*at)
    page.wait_for_timeout(1_000)
    assert switch.get_attribute("aria-checked") != before

    page.mouse.click(*at)
    page.wait_for_timeout(500)
    assert switch.get_attribute("aria-checked") == before


def test_a_switch_turned_back_by_a_refusal_ignores_the_tap_already_on_its_way(
    app_server: AppServer, signed_in_page: Page
) -> None:
    """The refusal comes under the finger: the tap meant the state before it, and wrote the change again."""
    page = signed_in_page
    asked: list[Route] = []
    page.route("**/api/v1/notifications/preferences/*", asked.append)
    page.goto(app_server.origin + "/account")
    switch = page.locator('[data-notification-type] [role="switch"]').first
    switch.wait_for()
    before = switch.get_attribute("aria-checked")
    at = _middle(switch)
    page.mouse.click(*at)
    page.wait_for_timeout(1_000)

    asked[0].fulfill(status=503, content_type="application/problem+json", body="{}")
    page.locator(f'[data-notification-type] [role="switch"][aria-checked="{before}"]:not([disabled])').first.wait_for()
    page.wait_for_timeout(100)
    page.mouse.click(*at)
    page.wait_for_timeout(300)

    assert len(asked) == 1
    assert switch.get_attribute("aria-checked") == before


@pytest.mark.parametrize("width", [390, 1440])
def test_a_switch_keeps_its_place_when_the_line_above_it_is_answered(
    app_server: AppServer, signed_in_page: Page, width: int
) -> None:
    """The device's line was crushed to one line while awaited, and pushed the switches down under the finger."""
    page = signed_in_page
    page.set_viewport_size({"width": width, "height": 844})
    held: list[Route] = []
    page.route("**/api/v1/notifications/web-config", held.append)
    page.goto(app_server.origin + "/account")
    switch = page.locator('[data-notification-type] [role="switch"]').first
    switch.wait_for()
    # Every other block has answered: what moves from here on is moved by the line held.
    page.wait_for_timeout(1_500)
    top = "(one) => one.getBoundingClientRect().top + window.scrollY"
    before = switch.evaluate(top)

    assert held
    for route in held:
        route.continue_()
    page.locator('[data-part="profile/push-device"][data-support]').wait_for()

    assert switch.evaluate(top) == pytest.approx(before, abs=1)


@pytest.fixture
def an_ended_show(monkeypatch: pytest.MonkeyPatch) -> None:
    """Have the provider announce the seeded show ended, its two episodes the library holds being all it aired.

    Args:
        monkeypatch: Pytest's monkeypatch fixture.
    """

    def poll(shows: list[FollowedSeries], registry: object, *, today: date) -> list[SeriesCatalog]:
        ref = shows[0].media_ref
        aired = [AiredEpisode(ref, 1, one, date(2022, 4, one), "") for one in (1, 2)]
        return [SeriesCatalog(None, ref, "Ended", aired)]

    monkeypatch.setattr(OfflineProviders, "registry", lambda self: object(), raising=False)
    monkeypatch.setattr("personalscraper.acquire.airing.poll_catalog", poll)


@pytest.mark.usefixtures("an_ended_show")
def test_an_ended_show_held_whole_is_not_followed_and_the_person_is_told_why(
    app_server: AppServer, signed_in_page: Page
) -> None:
    """Followed, it would leave at the next pass without a word: the tap says so, and offers « Follow » again."""
    page = signed_in_page
    page.goto(app_server.origin + _SHOW)
    follow = page.locator('[data-part="sheet/actions"] [data-follow]')
    follow.wait_for()

    page.mouse.click(*_middle(follow))

    page.get_by_text("This show has ended and your library already has every episode").wait_for()
    follow.wait_for()
    assert page.request.get(app_server.origin + _FOLLOWED).json() == []
