"""A list stays where the reader put it (operator, 2027-01-01: « les listes doivent rester immobiles »).

Découvrir was written whole again at every answer of the server: each row was replaced under the finger, and the list
went back up by itself. Played on invented suggestions, in a real browser, at a phone's width.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import TYPE_CHECKING, Any

import pytest

from tests.app_e2e.conftest import AppServer

if TYPE_CHECKING:
    from playwright.sync_api import Browser, BrowserContext, Page, Route, WebSocketRoute

pytestmark = pytest.mark.app_e2e

#: The page one read brings.
PAGE = 20
#: How far the browser may round a place on screen, in pixels.
ROUNDING = 1
#: The rows on screen: each one's title and its top, those leaving aside.
ROWS = """() => Object.fromEntries([...document.querySelectorAll('#sugitems > :not(.gone)')]
  .map((row) => [row.textContent.match(/Kestrel \\d+/)[0], row.getBoundingClientRect().top]))"""


def _suggestion(number: int) -> dict[str, Any]:
    """An invented suggestion.

    Args:
        number: What tells it from the others.

    Returns:
        The suggestion, as the contract shapes it.
    """
    return {
        "id": f"s{number}",
        "title": f"Kestrel {number}",
        "year": 2001,
        "kind": "movie",
        "rating": 7.1,
        "why": {"code": "popular_now", "count": None, "titles": [], "season": None, "airsOn": None},
        "ids": {"tmdb": 9000 + number},
        "poster": None,
        "posterHighDefinition": None,
        "standing": None,
    }


@pytest.fixture
def context(browser: Browser) -> Iterator[BrowserContext]:
    """A French context at a phone's width.

    Args:
        browser: The browser.

    Yields:
        The context.
    """
    opened = browser.new_context(locale="fr-FR", viewport={"width": 390, "height": 844})
    opened.set_default_timeout(5_000)
    yield opened
    opened.close()


def _serve(page: Page) -> list[dict[str, Any]]:
    """Answer the suggestions, page by page, a rejected one leaving the next read.

    Args:
        page: The page.

    Returns:
        What is served, as it stands.
    """
    deck = [_suggestion(number) for number in range(1, 61)]

    def answer(route: Route) -> None:
        request = route.request
        if request.method == "POST":
            gone = request.url.split("/")[-2]
            deck[:] = [one for one in deck if one["id"] != gone]
            route.fulfill(status=204)
            return
        start = int(request.url.split("cursor=")[1].split("&")[0]) if "cursor=" in request.url else 0
        after = start + PAGE
        body = {"suggestions": deck[start:after], "nextCursor": str(after) if after < len(deck) else None}
        route.fulfill(status=200, content_type="application/json", body=json.dumps(body))

    page.route("**/api/v1/acquisition/suggestions**", answer)
    return deck


def _open(app_server: AppServer, page: Page, mode: str) -> None:
    """Open Découvrir in one of its views, scrolled well into its second page.

    Args:
        app_server: The server.
        page: The page.
        mode: The view.
    """
    page.goto(f"{app_server.origin}/discover")
    page.locator(f"[data-sugmode={mode}]").click()
    page.locator("#sugitems > :nth-child(20)").wait_for()
    page.evaluate("document.querySelector('#port').scrollTop = 1e6")
    page.locator("#sugitems > :nth-child(40)").wait_for()
    page.evaluate("document.querySelector('#port').scrollTop = 700")
    page.wait_for_timeout(400)


@pytest.mark.parametrize("mode", ["list", "poster"])
def test_an_answer_of_the_server_touches_no_row(app_server: AppServer, signed_in_page: Page, mode: str) -> None:
    """A page read at the end, and reads of something else: every row on screen is the same one, at the same place."""
    page = signed_in_page
    _serve(page)
    _open(app_server, page, mode)
    before = page.evaluate(ROWS)
    page.evaluate("document.querySelectorAll('#sugitems > *').forEach((row) => { row.sameOne = true; })")
    # A LINK CUT AND BACK has the page read again what it holds: as many answers landing.
    page.evaluate("window.dispatchEvent(new Event('offline')); window.dispatchEvent(new Event('online'))")
    page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    with page.expect_response(lambda response: "cursor=40" in response.url):
        page.evaluate("document.querySelector('#port').scrollTop = 1e6")
    page.locator("#sugitems > :nth-child(60)").wait_for()
    page.evaluate("document.querySelector('#port').scrollTop = 700")
    page.wait_for_timeout(300)
    after = page.evaluate(ROWS)
    assert {title: abs(after[title] - top) for title, top in before.items() if abs(after[title] - top) > ROUNDING} == {}
    replaced = "[...document.querySelectorAll('#sugitems > *')].slice(0, 40).filter((row) => !row.sameOne).length"
    assert page.evaluate(replaced) == 0


#: The host names another build once the page is told so, as it does after a delivery. In the page itself: the service
#: worker answers that read, out of a route's reach.
NEWER_BUILD = """(() => {
  const asked = window.fetch;
  window.fetch = (address, ...rest) => window.newerBuild && String(address).includes('build.json')
    ? Promise.resolve(new Response('{"build": "a-newer-one"}')) : asked.call(window, address, ...rest);
})()"""


@pytest.mark.parametrize("mode", ["list", "poster"])
def test_the_reload_an_update_makes_leaves_the_list_where_it_is_read(
    app_server: AppServer, signed_in_page: Page, mode: str
) -> None:
    """A tab takes a new version by itself: it comes back in its view, on the rows it was read at."""
    page = signed_in_page
    _serve(page)
    page.add_init_script(NEWER_BUILD)
    _open(app_server, page, mode)
    before = page.evaluate(ROWS)
    with page.expect_event("load"):
        page.evaluate("window.newerBuild = true")
        page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
    page.locator(f"[data-sugmode={mode}][data-active=true]").wait_for()
    page.wait_for_function("() => Math.abs(document.querySelector('#port').scrollTop - 700) <= 1")
    page.wait_for_timeout(600)
    after = page.evaluate(ROWS)
    shown = [title for title, top in before.items() if 0 < top < 844]  # noqa: PLR2004 — the phone's own height
    assert {
        title: after[title] - before[title] for title in shown if abs(after[title] - before[title]) > ROUNDING
    } == {}


def test_a_card_held_until_its_panel_opens_is_not_thrown_behind_it(app_server: AppServer, signed_in_page: Page) -> None:
    """The finger that stayed may drift before it leaves: it refuses nothing under the panel it opened."""
    page = signed_in_page
    _serve(page)
    page.goto(f"{app_server.origin}/discover")
    page.locator("[data-sugmode=deck]").click()
    card = page.locator('[data-part="deck/card"][data-depth="0"]')
    title = card.locator("h2, h3, [data-part$=title]").first.inner_text()
    refused: list[str] = []
    page.on("request", lambda request: refused.append(request.url) if request.method == "POST" else None)
    room = card.bounding_box()
    assert room is not None
    middle, height = room["x"] + room["width"] / 2, room["y"] + room["height"] * 0.4
    page.mouse.move(middle, height)
    page.mouse.down()
    page.locator("[data-dropsug]").wait_for()
    page.mouse.move(middle + 130, height, steps=6)
    page.mouse.up()
    page.wait_for_timeout(500)
    assert [url for url in refused if "suggestions" in url] == []
    assert title in card.inner_text()


@pytest.mark.parametrize("side", [-1, 1], ids=["passed", "rejected"])
def test_a_row_swiped_away_moves_nothing_above_it(app_server: AppServer, signed_in_page: Page, side: int) -> None:
    """The row leaves, the ones above stay put, and the next one takes its place."""
    page = signed_in_page
    _serve(page)
    _open(app_server, page, "list")
    before = page.evaluate(ROWS)
    shown = [title for title, top in before.items() if top > 150]  # noqa: PLR2004 — under the page's own head
    above, left, below = shown[0], shown[1], shown[2]
    room = page.locator("#sugitems > *", has_text=left).first.bounding_box()
    assert room is not None
    middle = room["y"] + room["height"] / 2
    page.mouse.move(195, middle)
    page.mouse.down()
    page.mouse.move(195 + side * 60, middle, steps=4)
    page.mouse.move(195 + side * 170, middle, steps=4)
    page.mouse.up()
    page.wait_for_function(
        f"() => document.querySelector('#sugitems > .gone') === null && !({ROWS})()['{left}']"
        if side > 0
        else "() => document.querySelector('#sugitems > .gone') === null"
    )
    page.wait_for_timeout(600)
    after = page.evaluate(ROWS)
    assert abs(after[above] - before[above]) <= ROUNDING
    assert abs(after[below] - before[left]) <= ROUNDING


def test_a_poster_is_passed_from_its_panel(app_server: AppServer, signed_in_page: Page) -> None:
    """The gallery has no swipe: its panel offers both answers, and the list stays where it is."""
    page = signed_in_page
    _serve(page)
    _open(app_server, page, "poster")
    before = page.evaluate(ROWS)
    shown = [title for title, top in before.items() if top > 150]  # noqa: PLR2004 — under the page's own head
    page.locator("#sugitems > *", has_text=shown[1]).first.click(button="right")
    page.locator("[data-dropsug]").wait_for()
    page.locator("[data-passsug]").click()
    page.wait_for_timeout(700)
    after = page.evaluate(ROWS)
    assert abs(after[shown[0]] - before[shown[0]]) <= ROUNDING
    assert abs(after[shown[2]] - before[shown[1]]) <= ROUNDING
    assert after[shown[1]] > after[shown[2]]


#: The opacity an element is painted with.
OPACITY = "(element) => Number(getComputedStyle(element).opacity)"


def test_a_row_under_the_finger_is_never_seen_through(app_server: AppServer, signed_in_page: Page) -> None:
    """Hovered, pressed, then half swiped: a row and its card stay opaque (operator, 2027-01-01)."""
    page = signed_in_page
    _serve(page)
    _open(app_server, page, "list")
    row = page.locator("#sugitems > *").nth(8)
    card = row.locator("[data-part=card]")
    room = row.bounding_box()
    assert room is not None
    middle = room["y"] + room["height"] / 2
    page.mouse.move(195, middle)
    page.mouse.down()
    page.wait_for_timeout(200)
    assert (row.evaluate(OPACITY), card.evaluate(OPACITY)) == (1, 1)
    page.mouse.move(270, middle, steps=4)
    assert (row.evaluate(OPACITY), card.evaluate(OPACITY)) == (1, 1)


@pytest.mark.parametrize("side", [-1, 1], ids=["passed", "rejected"])
def test_the_word_of_a_swipe_is_read_while_the_card_leaves(
    app_server: AppServer, signed_in_page: Page, side: int
) -> None:
    """Whole on a phone's screen at the travel that decides, over a card that stays opaque."""
    page = signed_in_page
    _serve(page)
    page.goto(f"{app_server.origin}/discover")
    page.locator("[data-sugmode=deck]").click()
    card = page.locator('[data-part="deck/card"][data-depth="0"]')
    room = card.bounding_box()
    assert room is not None
    middle, height = room["x"] + room["width"] / 2, room["y"] + room["height"] * 0.4
    page.mouse.move(middle, height)
    page.mouse.down()
    page.wait_for_timeout(200)
    assert card.evaluate(OPACITY) == 1
    # Held by its poster as by its words: shrunk alone, the poster showed the card white around it.
    assert card.locator("[data-mediasheet]").evaluate("(poster) => getComputedStyle(poster).scale") == "none"
    page.mouse.move(middle + side * 95, height, steps=6)
    page.wait_for_timeout(300)
    word = card.locator(".dhint.r" if side > 0 else ".dhint.l")
    said = word.bounding_box()
    assert said is not None
    assert word.evaluate(OPACITY) == 1
    assert said["x"] >= 0
    assert said["x"] + said["width"] <= 390  # noqa: PLR2004 — the phone's own width
    assert card.evaluate(OPACITY) == 1


#: The least opacity each card of the pile is painted with while one leaves and those under it come up.
PILE = """() => {
  const cards = [1, 2].map((depth) => document.querySelector(`[data-part="deck/card"][data-depth="${depth}"]`));
  window.pile = cards.map((card) => Number(getComputedStyle(card).opacity));
  const end = performance.now() + 900;
  const read = () => {
    window.pile = cards.map((card, at) => Math.min(window.pile[at], Number(getComputedStyle(card).opacity)));
    if (performance.now() < end) requestAnimationFrame(read);
  };
  read();
}"""
#: The page's own ground, as the browser computes it.
GROUND = """() => {
  const probe = document.body.appendChild(Object.assign(document.createElement('i'), { className: 'bg-background' }));
  const ground = getComputedStyle(probe).backgroundColor;
  probe.remove();
  return ground;
}"""
#: The colour that shades a card under the pile, and how much of it.
SHADE = (
    "(card) => { const over = getComputedStyle(card, '::after'); return [over.backgroundColor, Number(over.opacity)]; }"
)


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_no_card_of_the_pile_is_seen_through(app_server: AppServer, signed_in_page: Page, theme: str) -> None:
    """The two under the top one stay opaque, at rest and while they come up; a shade of the page says their depth."""
    page = signed_in_page
    _serve(page)
    page.emulate_media(color_scheme="dark" if theme == "dark" else "light")
    page.goto(f"{app_server.origin}/discover")
    page.locator("[data-sugmode=deck]").click()
    page.wait_for_timeout(600)
    at = [page.locator(f'[data-part="deck/card"][data-depth="{depth}"]') for depth in range(3)]
    assert [card.evaluate(OPACITY) for card in at] == [1, 1, 1]
    shades = [card.evaluate(SHADE) for card in at]
    assert {colour for colour, _ in shades} == {page.evaluate(GROUND)}
    assert 0 == shades[0][1] < shades[1][1] < shades[2][1] < 1
    room = at[0].bounding_box()
    assert room is not None
    middle, height = room["x"] + room["width"] / 2, room["y"] + room["height"] * 0.4
    page.evaluate(PILE)
    page.mouse.move(middle, height)
    page.mouse.down()
    page.mouse.move(middle - 150, height, steps=6)
    page.mouse.up()
    page.wait_for_timeout(950)
    assert page.evaluate("window.pile") == [1, 1]


@pytest.mark.parametrize("thrown", [0, 1], ids=["as it opens", "once a card was passed"])
def test_a_card_in_hand_stays_there_when_the_server_answers(
    app_server: AppServer, signed_in_page: Page, thrown: int
) -> None:
    """The pile was written whole at every answer: the card went back to its place, and its swipe decided nothing."""
    page = signed_in_page
    deck = _serve(page)
    streams: list[WebSocketRoute] = []

    def stream(socket: WebSocketRoute) -> None:
        """Open the page's stream."""
        streams.append(socket)
        socket.send(json.dumps({"type": "ws.hello", "data": {}}))

    page.context.route_web_socket("**/api/v1/events*", stream)
    page.goto(f"{app_server.origin}/discover")
    page.locator("[data-sugmode=deck]").click()
    page.wait_for_timeout(600)
    card = page.locator('[data-part="deck/card"][data-depth="0"]')
    room = card.bounding_box()
    assert room is not None
    middle, height = room["x"] + room["width"] / 2, room["y"] + room["height"] * 0.4
    for _ in range(thrown):
        page.mouse.move(middle, height)
        page.mouse.down()
        page.mouse.move(middle - 150, height, steps=6)
        page.mouse.up()
        page.wait_for_timeout(700)
    page.mouse.move(middle, height)
    page.mouse.down()
    page.mouse.move(middle + 60, height, steps=6)
    held = card.element_handle()
    assert held is not None
    # ONE TITLE LEFT MEANWHILE, the last of the three that are drawn: what is under the card in hand changes.
    deck[:] = [one for one in deck if one["id"] != f"s{3 + thrown}"]
    with page.expect_response("**/api/v1/acquisition/suggestions"):
        streams[-1].send(json.dumps({"id": "1-0", "type": "SuggestionsChanged", "data": {}}))
    page.wait_for_timeout(500)
    assert held.evaluate("(card) => [card.isConnected, card.dataset.depth]") == [True, "0"]
    assert held.evaluate("(card) => new DOMMatrix(getComputedStyle(card).transform).e") == pytest.approx(
        60, abs=ROUNDING
    )
    under = '[...document.querySelectorAll(\'[data-part="deck/card"]\')].map((one) => one.textContent).join(" ")'
    assert f"Kestrel {3 + thrown} " not in page.evaluate(under).replace("\n", " ")


def test_an_answer_landing_under_a_held_card_leaves_it_in_the_hand(app_server: AppServer, signed_in_page: Page) -> None:
    """The sources' outcome rebuilt the whole pile: the card dragged was another one, back at rest."""
    page = signed_in_page
    _serve(page)
    waiting: list[Route] = []
    page.route("**/api/v1/acquisition/recommendation-sources", waiting.append)
    page.goto(f"{app_server.origin}/discover")
    page.locator("[data-sugmode=deck]").click()
    card = page.locator('[data-part="deck/card"][data-depth="0"]')
    room = card.bounding_box()
    assert room is not None
    middle, height = room["x"] + room["width"] / 2, room["y"] + room["height"] * 0.4
    page.mouse.move(middle, height)
    page.mouse.down()
    page.mouse.move(middle + 60, height, steps=4)
    with page.expect_response("**/recommendation-sources"):
        for route in waiting:
            route.fallback()
    page.wait_for_timeout(300)
    page.mouse.move(middle + 95, height, steps=3)
    page.wait_for_timeout(300)
    assert "translateX(95px)" in (card.get_attribute("style") or "")
    assert card.locator(".dhint.r").evaluate(OPACITY) == 1


#: What is read in the scrolling view, by what each row opens: the rows that start under the page's own head.
READ = """() => Object.fromEntries([...document.querySelectorAll('#port [data-part="card/body"][data-panel]')]
  .map((body) => [body.dataset.panel, body.getBoundingClientRect().top]).filter(([, top]) => top > 260 && top < 700))"""
#: The application hidden, or shown again.
SEEN = """(state) => {
  Object.defineProperty(document, 'visibilityState', { value: state, configurable: true });
  document.dispatchEvent(new Event('visibilitychange'));
}"""
#: An engine that keeps no place by itself, as an older iPhone's.
NO_ANCHORING = "document.querySelector('#port').style.overflowAnchor = 'none'"


def _medium(number: int) -> dict[str, Any]:
    """An invented film, as the library and the follows both show it.

    Args:
        number: What tells it from the others.

    Returns:
        The film, as the contract shapes a library item and a follow.
    """
    return {
        # THREE DIGITS: a list put in the order of the titles keeps the numbers' own.
        "title": f"Kestrel {100 + number}",
        "category": "movies",
        "overview": None,
        "ids": {"tmdb": 9000 + number},
        "poster": None,
        "year": 2001,
        "kind": "movie",
        "status": "pending",
        "showStatus": None,
        "addedAt": 1_700_000_000 - number,
        "nextAirDate": None,
        "searches": 0,
    }


@pytest.mark.parametrize(
    ("address", "asked"),
    [("/acquisition", "**/api/v1/acquisition/followed*"), ("/media?mode=list", "**/api/v1/library/items*")],
    ids=["written_as_markup", "windowed"],
)
def test_a_row_that_leaves_or_comes_above_moves_nothing_read(
    app_server: AppServer, signed_in_page: Page, address: str, asked: str
) -> None:
    """Another account's act, in the next answer: every row read stays at its place, with no help of the browser."""
    page = signed_in_page
    held = [_medium(number) for number in range(1, 41)]

    def answer(route: Route) -> None:
        whole = {"total": len(held), "matching": len(held), "loaded": len(held), "items": held, "unidentified": []}
        body = whole if "library" in asked else held
        route.fulfill(status=200, content_type="application/json", body=json.dumps(body))

    page.route(asked, answer)
    page.clock.install()
    page.goto(f"{app_server.origin}{address}")
    page.locator("#port [data-part='card/body']").nth(7).wait_for()
    page.evaluate(NO_ANCHORING)
    page.evaluate("document.querySelector('#port').scrollTop = 1500")
    page.wait_for_timeout(400)
    before = page.evaluate(READ)
    assert len(before) > 1

    gone = held.pop(3)
    _read_again(page, asked)
    assert _moves(before, page.evaluate(READ)) == {}

    held.insert(3, gone)
    _read_again(page, asked)
    assert _moves(before, page.evaluate(READ)) == {}


def test_a_row_that_leaves_right_after_a_scroll_up_moves_none_above_it(
    app_server: AppServer, signed_in_page: Page
) -> None:
    """The rows a scroll up uncovered are read like the others: the first one on screen is not pushed down."""
    page = signed_in_page
    asked = "**/api/v1/acquisition/followed*"
    # Under the tabs, which stay pinned over the list.
    read = READ.replace("top > 260", "top > 139")
    held = [_medium(number) for number in range(1, 41)]
    page.route(asked, lambda route: route.fulfill(status=200, content_type="application/json", body=json.dumps(held)))
    page.clock.install()
    page.goto(f"{app_server.origin}/acquisition")
    page.locator("#port [data-part='card/body']").nth(7).wait_for()
    page.evaluate(NO_ANCHORING)
    page.evaluate("document.querySelector('#port').scrollTop = 1800")
    page.wait_for_timeout(400)
    page.evaluate("document.querySelector('#port').scrollTop = 1435")
    page.wait_for_timeout(400)
    before = page.evaluate(read)
    first, second = sorted(before, key=lambda panel: before[panel])[:2]

    del held[int(second.rsplit(":", 1)[-1]) - 9001]
    _read_again(page, asked)
    assert page.evaluate(read)[first] == pytest.approx(before[first], abs=1)


def test_a_suggestion_that_leaves_above_moves_nothing_read(app_server: AppServer, signed_in_page: Page) -> None:
    """Nothing is pinned over this list: the page's heading, which does not scroll, says nothing of its place."""
    page = signed_in_page
    deck = _serve(page)
    page.clock.install()
    page.goto(f"{app_server.origin}/discover")
    page.locator("[data-sugmode=list]").click()
    page.locator("#sugitems > :nth-child(20)").wait_for()
    page.evaluate(NO_ANCHORING)
    page.evaluate("document.querySelector('#port').scrollTop = 1500")
    page.wait_for_timeout(400)
    before = {title: top for title, top in page.evaluate(ROWS).items() if 200 < top < 700}  # noqa: PLR2004 — on screen
    assert len(before) > 1

    del deck[3]
    _read_again(page, "**/api/v1/acquisition/suggestions*")
    assert _moves(before, page.evaluate(ROWS)) == {}


def test_the_gallery_keeps_its_line_when_a_whole_one_leaves_above(app_server: AppServer, signed_in_page: Page) -> None:
    """Each poster bears its place in the list, which changes: it is the same poster all the same."""
    page = signed_in_page
    deck = _serve(page)
    page.clock.install()
    page.goto(f"{app_server.origin}/discover")
    page.locator("[data-sugmode=poster]").click()
    page.locator("#sugitems > :nth-child(20)").wait_for()
    page.evaluate("document.querySelector('#port').scrollTop = 600")
    page.wait_for_timeout(400)
    tops = """() => Object.fromEntries([...document.querySelectorAll('#sugitems [data-panel]')]
      .map((one) => [one.dataset.panel, one.getBoundingClientRect().top])
      .filter(([, top]) => top > 150 && top < 700))"""
    lines = page.evaluate(
        "() => new Set([...document.querySelectorAll('#sugitems > *')].slice(0, 8)"
        ".map((one) => one.getBoundingClientRect().left)).size"
    )
    before = page.evaluate(tops)
    assert len(before) > 1

    del deck[:lines]
    _read_again(page, "**/api/v1/acquisition/suggestions*")
    assert _moves(before, page.evaluate(tops)) == {}


def test_a_card_that_leaves_the_pile_in_the_hand_decides_for_no_other(
    app_server: AppServer, signed_in_page: Page
) -> None:
    """Released to the right, it rejected the next card, which nobody had seen."""
    page = signed_in_page
    deck = _serve(page)
    told: list[str] = []
    page.on("request", lambda request: told.append(request.url) if request.method != "GET" else None)
    page.clock.install()
    page.goto(f"{app_server.origin}/discover")
    page.locator("[data-sugmode=deck]").click()
    card = page.locator('[data-part="deck/card"][data-depth="0"]')
    room = card.bounding_box()
    assert room is not None
    middle, height = room["x"] + room["width"] / 2, room["y"] + room["height"] * 0.4
    page.mouse.move(middle, height)
    page.mouse.down()
    page.mouse.move(middle + 60, height, steps=4)

    del deck[0]
    _read_again(page, "**/api/v1/acquisition/suggestions*")
    page.mouse.move(middle + 120, height, steps=4)
    page.mouse.up()
    page.clock.fast_forward("00:02")
    page.wait_for_timeout(500)
    assert [url for url in told if "/suggestions/" in url] == []


@pytest.mark.parametrize("side", [1, -1])
def test_a_row_that_leaves_the_list_in_the_hand_decides_for_no_other(
    app_server: AppServer, signed_in_page: Page, side: int
) -> None:
    """Released to a side, it decided for the next row, which had taken its place."""
    page = signed_in_page
    rows = _serve(page)
    told: list[str] = []
    page.on("request", lambda request: told.append(request.url) if request.method != "GET" else None)
    page.goto(f"{app_server.origin}/discover")
    page.locator("[data-sugmode=list]").click()
    page.locator("#sugitems > :nth-child(20)").wait_for()
    page.wait_for_timeout(400)
    drawn = "() => [...document.querySelectorAll('#sugitems [data-panel]')].map((one) => one.dataset.panel)"
    before = page.evaluate(drawn)
    room = page.locator("#sugitems [data-panel]").nth(1).bounding_box()
    assert room is not None
    middle, height = room["x"] + room["width"] / 2, room["y"] + room["height"] / 2
    page.mouse.move(middle, height)
    page.mouse.down()
    page.mouse.move(middle + side * 60, height, steps=4)

    del rows[1]
    _read_again(page, "**/api/v1/acquisition/suggestions*")
    page.mouse.move(middle + side * 130, height, steps=4)
    page.mouse.up()
    page.wait_for_timeout(800)
    assert [url for url in told if "/suggestions/" in url] == []
    assert page.evaluate(drawn)[:9] == [before[0], *before[2:10]]


def test_a_fold_half_under_the_head_opens_where_it_is(app_server: AppServer, signed_in_page: Page) -> None:
    """What the reader opens pushes down what is under it, and its heading stays under the finger."""
    page = signed_in_page
    _serve(page)
    page.goto(f"{app_server.origin}/discover")
    page.locator("[data-sugmode=list]").click()
    page.locator("#sugitems > :nth-child(20)").wait_for()
    page.evaluate("""() => {
      const folds = document.createElement('div');
      folds.id = 'folds';
      folds.innerHTML = [...Array(40).keys()]
        .map((at) => `<details><summary>Kestrel ${at}</summary><p>A season.</p></details>`).join('');
      // ONE BY ONE: the page's own rules refuse a style written in its markup.
      for (const one of folds.querySelectorAll('summary')) one.style.height = '48px';
      for (const one of folds.querySelectorAll('p')) one.style.height = '200px';
      document.querySelector('#sugitems').before(folds);
    }""")
    tenth = page.locator("#folds summary").nth(10)
    head = page.evaluate("document.querySelector('#port').getBoundingClientRect().top")
    page.evaluate("(by) => document.querySelector('#port').scrollBy(0, by)", tenth.bounding_box()["y"] - head + 20)  # type: ignore[index]
    page.wait_for_timeout(400)
    top = tenth.bounding_box()["y"]  # type: ignore[index]
    page.mouse.click(195, top + 38)
    page.wait_for_timeout(400)
    assert page.evaluate("document.querySelectorAll('#folds details[open]').length") == 1
    assert tenth.bounding_box()["y"] == pytest.approx(top, abs=1)  # type: ignore[index]


def _read_again(page: Page, asked: str) -> None:
    """Have the page read its list again, as an application come back to does.

    Args:
        page: The page.
        asked: The list's address.
    """
    page.evaluate(SEEN, "hidden")
    page.clock.fast_forward("02:00")
    with page.expect_response(asked):
        page.evaluate(SEEN, "visible")
    page.wait_for_timeout(500)


def _moves(before: dict[str, float], after: dict[str, float]) -> dict[str, float | None]:
    """What moved on the screen between two readings.

    Args:
        before: The rows read, each with its top.
        after: The same, later.

    Returns:
        How far each one moved, a rounding aside; None for one that is no longer there.
    """
    moved = {name: after[name] - top if name in after else None for name, top in before.items()}
    return {name: move for name, move in moved.items() if move is None or abs(move) > ROUNDING}
