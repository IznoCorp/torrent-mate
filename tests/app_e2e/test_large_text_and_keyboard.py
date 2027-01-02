"""The phone's own text size and the keyboard, on the built application.

Two readers the ordinary screens forget: one who set the phone's text larger, and one who never touches the screen.
"""

from __future__ import annotations

from typing import Final

import pytest
from playwright.sync_api import Page, expect

from tests.app_e2e.conftest import AppServer
from tests.app_e2e.test_main_screens import _OVERFLOWING, _SCREENS

pytestmark = pytest.mark.app_e2e

#: A word drawn on two lines: its letters are broken because the room it was left is narrower than itself. A release's
#: name and an address are broken anywhere on purpose, and a poster's title has the poster's width.
_BROKEN: Final = r"""() => {
  const found = [];
  const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let node = walk.nextNode(); node; node = walk.nextNode()) {
    const element = node.parentElement;
    if (!element.checkVisibility({visibilityProperty: true}) || element.closest('[data-part^="tile"]')) continue;
    for (const word of node.data.matchAll(/(?<![\p{L}\d.@-])\p{L}{3,14}(?![\p{L}\d.@-])/gu)) {
      const range = document.createRange();
      range.setStart(node, word.index);
      range.setEnd(node, word.index + word[0].length);
      const boxes = [...range.getClientRects()].filter((box) => box.width > 1);
      const lines = new Set(boxes.map((box) => Math.round(box.top)));
      if (lines.size > 1) found.push(word[0]);
    }
  }
  return found;
}"""

#: The name of the bottom bar that is cut by its button.
_CUT_NAMES: Final = """() => [...document.querySelectorAll('#nav button .lb')]
  .filter((name) => name.scrollWidth > name.clientWidth + 1).map((name) => name.textContent)"""

#: Whether the focused control of a list is hidden by what is drawn over it, at its top or at its foot.
_HIDDEN: Final = """() => {
  const held = document.activeElement;
  const port = held.closest('.port');
  if (port === null || port === held) return null;
  const box = held.getBoundingClientRect();
  const room = port.getBoundingClientRect();
  const drawn = (y) => {
    const hit = document.elementFromPoint(box.x + box.width / 2, y);
    return hit !== null && (held.contains(hit) || hit.contains(held));
  };
  return drawn(Math.max(box.top, room.top) + 3) && drawn(Math.min(box.bottom, room.bottom) - 3)
    ? null : `${held.dataset.part} ${Math.round(box.top)}-${Math.round(box.bottom)}`;
}"""

#: The size the page's words are drawn at.
_BODY_SIZE: Final = "() => parseFloat(getComputedStyle(document.querySelector('#port')).fontSize)"


def _open(page: Page, address: str) -> None:
    """Open a screen and wait until its reads are answered.

    Args:
        page: The signed-in page.
        address: The screen's whole address.
    """
    page.goto(address)
    page.locator("#splash").wait_for(state="hidden")
    page.wait_for_load_state("networkidle")


@pytest.mark.parametrize("scale", [1.3, 2])
def test_every_main_screen_follows_the_phones_text_size(
    app_server: AppServer, signed_in_page: Page, scale: float
) -> None:
    """The words grow as the phone asks; nothing leaves the screen, no word is broken, the bar keeps its names."""
    page = signed_in_page
    _open(page, app_server.origin + "/acquisition")
    size = _BODY_SIZE
    ordinary = page.evaluate(size)
    page.context.new_cdp_session(page).send("Emulation.setEmulatedOSTextScale", {"scale": scale})

    defects: dict[str, object] = {}
    for address in _SCREENS:
        _open(page, app_server.origin + address)
        found = {
            name: page.evaluate(read)
            for name, read in (("overflowing", _OVERFLOWING), ("broken", _BROKEN), ("cut", _CUT_NAMES))
        }
        if any(found.values()):
            defects[address] = {name: value for name, value in found.items() if value}

    assert defects == {}
    _open(page, app_server.origin + "/acquisition")
    assert page.evaluate(size) > ordinary * 1.2


def test_what_the_keyboard_reaches_is_never_behind_a_bar(app_server: AppServer, signed_in_page: Page) -> None:
    """Down with Tab, back up with Shift and Tab: the control held is seen, above the tab bar and below the tabs."""
    page = signed_in_page
    hidden: dict[str, list[str]] = {}
    for address in ("/media", "/system", "/settings", "/accounts", "/account"):
        _open(page, app_server.origin + address)
        for key, steps in (("Tab", 32), ("Shift+Tab", 24)):
            for _ in range(steps):
                page.keyboard.press(key)
                found = page.evaluate(_HIDDEN)
                if found is not None:
                    hidden.setdefault(f"{address} {key}", []).append(found)
    assert hidden == {}


def test_a_menu_closed_over_a_full_screen_gives_the_keyboard_back(app_server: AppServer, signed_in_page: Page) -> None:
    """The account's menu over the ranking's page: Escape closes it and its button has the focus again."""
    page = signed_in_page
    page.set_viewport_size({"width": 1440, "height": 900})
    _open(page, app_server.origin + "/settings/ranking")
    avatar = page.locator('button[data-part="avatar"]')
    avatar.focus()
    page.keyboard.press("Enter")
    expect(page.locator("#sheet[data-open]")).to_be_visible()
    page.keyboard.press("Escape")
    expect(page.locator("#sheet[data-open]")).to_have_count(0)
    expect(avatar).to_be_focused()
