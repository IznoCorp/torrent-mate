"""Only a control is ever drawn held: a page, a block or a placeholder dimmed whole reads as a page that blinks."""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

import pytest

from tests.app_e2e.conftest import PAGE_TIMEOUT_MS, AppServer
from tests.app_e2e.test_library import _shelve_a_long_library
from tests.app_e2e.test_main_screens import _SCREENS

if TYPE_CHECKING:
    from collections.abc import Iterator

    from playwright.sync_api import Browser, BrowserContext, Page, Route

    from personalscraper.conf.models.config import Config

pytestmark = pytest.mark.app_e2e

#: Longer than anything the guard holds.
_SETTLED_MS: Final = 1_200

#: Keeps whatever is drawn held, from the page's first instant: what it is, and whether it is a control alone.
_RECORD: Final = """() => {
  const CONTROL = 'button, a, input, select, textarea, summary, [role="button"], [role="switch"], [role="option"]';
  window.held = [];
  new MutationObserver((changes) => {
    for (const { target } of changes) {
      if (!target.hasAttribute('data-gesture-held')) continue;
      const alone = target.matches(CONTROL) && target.querySelector(CONTROL) === null;
      window.held.push({ alone, what: target.cloneNode(false).outerHTML.replace(/ class="[^"]*"/, '') });
    }
  }).observe(document, { subtree: true, attributes: true, attributeFilter: ['data-gesture-held'] });
}"""

#: Lays a button over the whole page that leaves at its tap: what it covered has just come under the finger.
_VEIL: Final = """() => {
  const veil = document.createElement('button');
  veil.id = 'veil';
  veil.style.cssText = 'position:fixed;inset:0;z-index:2147483647;opacity:0';
  veil.addEventListener('click', (event) => { event.stopPropagation(); veil.remove(); });
  document.body.append(veil);
}"""


@pytest.fixture(params=[390, 1440])
def context(browser: Browser, request: pytest.FixtureRequest) -> Iterator[BrowserContext]:
    """A phone, then a desktop, both keeping what is drawn held."""
    size = {"width": request.param, "height": 844 if request.param == 390 else 900}
    opened = browser.new_context(locale="en-US", viewport=size, has_touch=True)
    opened.set_default_timeout(PAGE_TIMEOUT_MS)
    opened.add_init_script(f"({_RECORD})()")
    try:
        yield opened
    finally:
        opened.close()


def _held(page: Page) -> list[dict[str, Any]]:
    """What was drawn held since the page opened."""
    found: list[dict[str, Any]] = page.evaluate("window.held")
    return found


def _open_library(page: Page, app_server: AppServer) -> None:
    """Open the library on its two titles, at rest."""
    page.goto(app_server.origin + "/media")
    page.locator('[data-part="tile"]').first.wait_for()
    page.wait_for_timeout(_SETTLED_MS)


@pytest.mark.parametrize("slow", [False, True], ids=["read", "awaited"])
def test_a_sheet_opens_at_full_strength(app_server: AppServer, signed_in_page: Page, slow: bool) -> None:
    """The whole sheet, picture and text, stood at 50 % for 450 ms at each opening (dev, 2026-12-30)."""
    page = signed_in_page
    _open_library(page, app_server)
    if slow:
        # Its lines are still awaited: a placeholder stands under the finger.
        page.route("**/api/v1/media/**", lambda route: _late(page, route))
    for title in range(2):
        page.locator('[data-part="tile"]').nth(title).click()
        page.locator('[data-region="screen-media/body"]').wait_for()
        page.wait_for_timeout(_SETTLED_MS)
        page.go_back()
        page.wait_for_timeout(_SETTLED_MS)

    assert _held(page) == []


def _late(page: Page, route: Route) -> None:
    """Answer a read a while after it was asked."""
    page.wait_for_timeout(600)
    route.continue_()


def test_the_library_sorted_anew_does_not_blink(
    app_server: AppServer, signed_in_page: Page, test_config: Config
) -> None:
    """The list dimmed under the finger that had just chosen its order (dev, 2026-12-30)."""
    assert test_config.indexer.db_path is not None
    _shelve_a_long_library(Path(test_config.indexer.db_path))
    page = signed_in_page
    _open_library(page, app_server)
    page.route("**/api/v1/library/items?**", lambda route: _late(page, route))
    orders = page.locator("#sheet [data-setsort]")
    for choice in range(3):
        page.locator("[data-sort]").click()
        orders.first.wait_for()
        page.wait_for_timeout(_SETTLED_MS)
        orders.nth(choice).click()
        page.wait_for_timeout(2 * _SETTLED_MS)

    assert [one for one in _held(page) if "toast" not in one["what"]] == []


def test_the_cast_does_not_blink(app_server: AppServer, signed_in_page: Page) -> None:
    """The strip of portraits dimmed whole at 1440 (dev, 2026-12-30)."""
    page = signed_in_page

    def with_a_cast(route: Route) -> None:
        """Answer the sheet with three people in it."""
        answered = route.fetch()
        people = [{"name": f"Person {rank}", "role": "Role"} for rank in range(3)]
        route.fulfill(response=answered, json={**answered.json(), "cast": people})

    page.route(re.compile(r"/api/v1/media/tmdb/949(\?.*)?$"), with_a_cast)
    page.goto(app_server.origin + "/media/tmdb/949")
    portrait = page.locator('[data-part="cast/avatar"]').first
    portrait.scroll_into_view_if_needed()
    page.wait_for_timeout(_SETTLED_MS)
    box = portrait.bounding_box()
    assert box is not None
    page.evaluate(_VEIL)
    page.touchscreen.tap(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.wait_for_timeout(_SETTLED_MS)

    assert page.locator("#veil").count() == 0
    assert _held(page) == []


def test_nothing_larger_than_a_control_is_ever_drawn_held(app_server: AppServer, signed_in_page: Page) -> None:
    """Over every main screen, whatever has just come under a finger: a control alone is dimmed, or nothing."""
    page = signed_in_page
    size = page.viewport_size
    assert size is not None
    larger: dict[str, list[str]] = {}
    controls = 0
    for address in _SCREENS:
        page.goto(app_server.origin + address)
        page.locator("#splash").wait_for(state="hidden")
        page.wait_for_load_state("networkidle")
        for across in (0.3, 0.5, 0.8):
            for down in range(1, 7):
                page.evaluate(_VEIL)
                page.touchscreen.tap(size["width"] * across, size["height"] * down / 7)
                page.wait_for_timeout(80)
                # A key ends the gesture: the next place owes nothing to this one.
                page.keyboard.press("Shift")
        found = _held(page)
        controls += sum(one["alone"] for one in found)
        if wide := sorted({one["what"] for one in found if not one["alone"]}):
            larger[address] = wide

    assert larger == {}
    assert controls > 0, "the acts that came under the finger are still drawn held"
