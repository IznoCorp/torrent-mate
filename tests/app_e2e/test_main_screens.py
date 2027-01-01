"""Every main screen at a phone's width: no page error, nothing sideways, its controls in reach.

What is read is the drawing, never the data: each surface's own file reads what v1 answers.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

import pytest

from tests.app_e2e.conftest import AppServer

if TYPE_CHECKING:
    from playwright.sync_api import Page

pytestmark = pytest.mark.app_e2e

#: The main screens, by address: the menu's pages, and the full screens they open.
_SCREENS: Final = (
    "/acquisition",
    "/media",
    "/trackers",
    "/discover",
    "/playback",
    "/playback?watch=history",
    "/system",
    "/maintenance",
    "/settings",
    "/settings/ranking",
    "/account",
    "/accounts",
    "/add",
    "/media/tmdb/949",
)

#: The full screens: they are laid over the frame, its bar and its « + » included.
_FULL_SCREENS: Final = ("/settings/ranking", "/add", "/media/tmdb/949")

#: The screens the bottom bar leads to: the bar must be drawn there, not only uncovered.
_BAR_SCREENS: Final = ("/acquisition", "/media", "/trackers", "/discover")

#: The controls that are drawn on the page and that a tap at their centre does not reach.
_COVERED: Final = """() => {
  const controls = [...document.querySelectorAll('#nav button, #fab')].filter((element) => element.checkVisibility());
  return controls.filter((element) => {
    const box = element.getBoundingClientRect();
    const hit = document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2);
    return !hit || !element.contains(hit);
  }).map((element) => element.id || element.dataset.page);
}"""

#: What leaves the window sideways: the document itself, or the page's own scrolling area.
_OVERFLOWING: Final = """() =>
  [document.documentElement, ...document.querySelectorAll('main, [data-part="screen-media/body"]')]
    .filter((element) => element.scrollWidth > element.clientWidth + 1 || element.scrollWidth > innerWidth + 1)
    .map((element) => `${element.tagName}#${element.id} ${element.scrollWidth} > ${element.clientWidth}`)"""


def test_every_main_screen_holds_at_a_phone_width(app_server: AppServer, signed_in_page: Page) -> None:
    """Each screen is drawn without a page error or a sideways overflow, its bar and its « + » in reach."""
    page = signed_in_page
    raised: list[str] = []
    page.on("pageerror", lambda error: raised.append(str(error)))

    defects: dict[str, object] = {}
    for address in _SCREENS:
        raised.clear()
        page.goto(app_server.origin + address)
        # The opening screen is gone and the reads have been answered: what is measured is the screen.
        page.locator("#splash").wait_for(state="hidden")
        page.wait_for_load_state("networkidle")
        found = {
            "raised": list(raised),
            "overflowing": page.evaluate(_OVERFLOWING),
            "covered": [] if address in _FULL_SCREENS else page.evaluate(_COVERED),
            "empty": len(page.locator("main").first.inner_text().strip()) == 0,
            "no bar": address in _BAR_SCREENS and not page.locator("#nav button").first.is_visible(),
        }
        if any(found.values()):
            defects[address] = {name: value for name, value in found.items() if value}

    assert defects == {}
    # The « + » is drawn on some of these screens: a build that lost it would leave nothing to cover.
    page.goto(app_server.origin + "/acquisition")
    page.locator("#fab").wait_for()
