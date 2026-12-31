"""Système is an index on a phone: one line a section, each a page of its own, Back giving the index again."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from tests.app_e2e.conftest import AppServer

if TYPE_CHECKING:
    from playwright.sync_api import Page

pytestmark = pytest.mark.app_e2e

#: The page's own scroll offset.
_DEPTH = "() => document.querySelector('#port').scrollTop"


def test_a_section_is_a_page_of_its_own_and_back_gives_the_index_again(
    app_server: AppServer, signed_in_page: Page
) -> None:
    """A line opens its section at its address; Back is the index at the same depth; the address alone opens it."""
    page = signed_in_page
    page.set_viewport_size({"width": 390, "height": 500})
    page.goto(app_server.origin + "/system")
    index = page.locator('[data-part="system/index"]')
    index.wait_for()
    page.wait_for_load_state("networkidle")
    assert page.locator('[data-part="system/index"] [data-part="topic"]').count() >= 10
    line = page.locator('[data-system-section="dependencies"]')
    line.scroll_into_view_if_needed()
    depth = page.evaluate(_DEPTH)
    assert depth > 0

    line.click()
    page.locator('[data-section="dependencies"]').wait_for()
    assert page.url.endswith("/system?section=dependencies")
    assert index.count() == 0
    assert page.evaluate(_DEPTH) == 0

    page.go_back()
    index.wait_for()
    page.wait_for_function("depth => document.querySelector('#port').scrollTop === depth", arg=depth)
    assert page.url.endswith("/system")

    # THE PAGE'S OWN WAY BACK is the same step. A control back under the last tap is taken after 450 ms (`tap-guard.ts`).
    page.wait_for_timeout(500)
    line.click()
    page.locator("[data-system-index]").click()
    index.wait_for()
    assert page.url.endswith("/system")

    # AN ADDRESS TYPED opens the section; its way back gives the index, nothing of it behind.
    page.goto(app_server.origin + "/system?section=disks")
    page.locator('[data-section="disks"]').wait_for()
    page.locator("[data-system-index]").click()
    index.wait_for()
    assert page.url.endswith("/system")

    # THE MENU NAMES THE INDEX, whatever section was last read.
    page.locator('[data-system-section="services"]').click()
    page.locator('[data-section="services"]').wait_for()
    page.locator('#nav [data-page="lib"]').click()
    page.locator('.topbar [data-drawer="1"]').click()
    page.locator('#drawer [data-navgo="sys"]').click()
    index.wait_for()
