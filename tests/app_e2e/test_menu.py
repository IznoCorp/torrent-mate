"""The side menu behind v1, on a phone: its left edge, and what it dims."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from tests.app_e2e.conftest import AppServer

if TYPE_CHECKING:
    from playwright.sync_api import Page

pytestmark = pytest.mark.app_e2e

#: Where an element's first words start, whatever pads the box around them.
_TEXT_LEFT = """node => {
    const words = document.createRange();
    words.selectNodeContents(node);
    return words.getBoundingClientRect().left;
}"""


def _open_the_menu(page: Page) -> None:
    """Open the drawer from the header and wait until it and its scrim are drawn.

    Args:
        page: A page of the app, on a phone's size.
    """
    page.locator('.topbar [data-drawer="1"]').click()
    page.wait_for_function(
        """() => getComputedStyle(document.querySelector('#scrim')).opacity === '1'
            && Math.abs(document.querySelector('#drawer').getBoundingClientRect().left) < 0.5"""
    )


def test_the_version_block_starts_where_the_group_titles_do(app_server: AppServer, signed_in_page: Page) -> None:
    """The served version's heading shares the left edge of the menu's group titles."""
    page = signed_in_page
    page.goto(app_server.origin + "/media")
    _open_the_menu(page)

    title = page.locator("#drawer .sect").first.evaluate(
        "node => node.getBoundingClientRect().left + parseFloat(getComputedStyle(node).paddingLeft)"
    )
    version = page.locator('[data-part="shell/served-identity"] p').first.evaluate(_TEXT_LEFT)
    assert version == pytest.approx(title, abs=0.5)


def test_the_open_menu_dims_the_tab_bar(app_server: AppServer, signed_in_page: Page) -> None:
    """What the tab bar shows beside the drawer is not what it showed before it opened."""
    page = signed_in_page
    page.goto(app_server.origin + "/media")
    page.locator('[data-part="surface/body"]').get_by_text(app_server.library.movie, exact=True).wait_for()
    bar = page.locator("#nav").bounding_box()
    assert bar is not None
    beside = {"x": bar["width"] - 30, "y": bar["y"] + 4, "width": 24, "height": 24}
    lit = page.screenshot(clip=beside)

    _open_the_menu(page)

    assert page.screenshot(clip=beside) != lit
