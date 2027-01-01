"""What WebKit and Firefox did otherwise than Chromium, and no more: the rest of the lane plays in Chromium alone.

Found by a reading of every screen in the three engines (2027-01-01).
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from tests.app_e2e.conftest import AppServer
from tests.app_e2e.test_lists_hold_still import READ, ROUNDING, ROWS, SEEN, _medium, _open, _serve

if TYPE_CHECKING:
    from playwright.sync_api import Browser, BrowserContext, Page, Playwright

pytestmark = pytest.mark.app_e2e

#: The least a field measures for a finger, in pixels: what the text fields beside the lists of choices measure.
FIELD_HEIGHT = 39
#: An invented poster.
PICTURE = '<svg xmlns="http://www.w3.org/2000/svg" width="200" height="300"><rect width="200" height="300"/></svg>'
#: The ring of what holds the focus, or of the box drawn around it.
RING = """() => [document.activeElement, document.activeElement.parentElement]
  .some((node) => getComputedStyle(node).outlineStyle === 'solid')"""


@pytest.fixture(scope="module", params=["webkit", "firefox"])
def browser(playwright_driver: Playwright, request: pytest.FixtureRequest) -> Iterator[Browser]:
    """One of the two other engines, in the place of the lane's Chromium.

    Args:
        playwright_driver: Playwright.
        request: The engine asked for.

    Yields:
        The browser.
    """
    engine = getattr(playwright_driver, request.param)
    if not Path(engine.executable_path).exists():
        # A pull request's lane installs Chromium alone; the nightly one installs the three, and plays these.
        pytest.skip(f"{request.param} is not installed here")
    launched = engine.launch()
    try:
        yield launched
    finally:
        launched.close()


@pytest.fixture
def context(browser: Browser) -> Iterator[BrowserContext]:
    """A French context at a phone's width, without the service worker.

    Once it holds the page, Playwright's routes are not asked in these engines, and the invented answers go unserved.

    Args:
        browser: The browser.

    Yields:
        The context.
    """
    opened = browser.new_context(locale="fr-FR", viewport={"width": 390, "height": 844}, service_workers="block")
    opened.set_default_timeout(5_000)
    yield opened
    opened.close()


def test_a_row_held_by_its_poster_is_swiped_away(app_server: AppServer, signed_in_page: Page) -> None:
    """Firefox picked the picture up, and the row stayed; a mouse's click then opened what had just left."""
    page = signed_in_page
    page.route("**/kestrel.svg", lambda route: route.fulfill(content_type="image/svg+xml", body=PICTURE))
    for one in _serve(page):
        one["poster"] = f"{app_server.origin}/kestrel.svg"
    _open(app_server, page, "list")
    page.evaluate("document.querySelector('#port').scrollTop = 0")
    row = page.locator("#sugitems > :nth-child(2)")
    title = row.locator("[data-part='card/title']").inner_text()
    box = row.locator("img").bounding_box()
    assert box is not None
    across, down = box["x"] + 20, box["y"] + 40
    page.mouse.move(across, down)
    page.mouse.down()
    page.mouse.move(across + 60, down, steps=4)
    page.mouse.move(across + 140, down, steps=4)
    page.mouse.up()
    page.wait_for_timeout(600)
    assert title not in page.evaluate(ROWS)
    assert page.url == f"{app_server.origin}/discover"


def test_a_list_of_choices_is_as_tall_as_the_fields_beside_it(app_server: AppServer, signed_in_page: Page) -> None:
    """WebKit gives a list of choices no padding above nor below: it measured 26 px."""
    page = signed_in_page
    page.goto(f"{app_server.origin}/acquisition/rules/new")
    page.locator("#creation-criterion").wait_for()
    heights = page.evaluate("[...document.querySelectorAll('select')].map((one) => one.getBoundingClientRect().height)")
    assert heights
    assert min(heights) >= FIELD_HEIGHT


@pytest.mark.parametrize(
    ("address", "field"),
    [("/acquisition/rules/new", "#creation-criterion"), ("/media", "#libq")],
    ids=["form", "search"],
)
def test_the_keyboard_s_ring_is_drawn_on_a_field(
    app_server: AppServer, signed_in_page: Page, address: str, field: str
) -> None:
    """A field reached by the keyboard shows it, and one reached by a finger stays as it is drawn."""
    page = signed_in_page
    page.goto(f"{app_server.origin}{address}")
    page.locator(field).wait_for()
    page.locator(field).dispatch_event("pointerdown")
    page.locator(field).focus()
    assert not page.evaluate(RING)
    page.keyboard.press("Tab")
    page.locator(field).focus()
    assert page.evaluate(RING)


@pytest.mark.parametrize("step", [40, -40], ids=["down", "up"])
def test_a_row_that_leaves_during_a_scroll_leaves_the_scroll_alone(
    app_server: AppServer, signed_in_page: Page, step: int
) -> None:
    """WebKit jumped a whole row, its scroll not being announced yet; Firefox lost a step of the wheel."""
    page = signed_in_page
    asked = "**/api/v1/acquisition/followed*"
    held = [_medium(number) for number in range(1, 41)]
    page.route(asked, lambda route: route.fulfill(status=200, content_type="application/json", body=json.dumps(held)))
    page.clock.install()
    page.goto(f"{app_server.origin}/acquisition")
    page.locator("#port [data-part='card/body']").nth(7).wait_for()
    page.evaluate("document.querySelector('#port').scrollTop = 1800")
    page.wait_for_timeout(400)
    before = page.evaluate(READ)

    del held[3]
    page.evaluate(SEEN, "hidden")
    page.clock.fast_forward("02:00")
    page.mouse.move(200, 500)
    steps = 12
    for turn in range(steps):
        page.mouse.wheel(0, step)
        if turn == 2:  # noqa: PLR2004 — the scroll is under way
            page.evaluate(SEEN, "visible")
        page.wait_for_timeout(40)
    page.wait_for_timeout(600)
    after = page.evaluate("""() => Object.fromEntries(
      [...document.querySelectorAll('#port [data-part="card/body"][data-panel]')]
        .map((row) => [row.dataset.panel, row.getBoundingClientRect().top]))""")
    assert page.locator("#port [data-part='card/body']").count() == len(held)
    travelled = {round(after[name] - top) for name, top in before.items()}
    assert travelled
    assert all(abs(one + step * steps) <= ROUNDING for one in travelled), travelled
