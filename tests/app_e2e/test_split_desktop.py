"""On a desktop an index stays beside its section (choice 5A of 2027-01-01), and a screen leaves the account reachable.

What a phone does with the same pages is ``test_system_index.py``'s.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from tests.app_e2e.conftest import AppServer

if TYPE_CHECKING:
    from playwright.sync_api import Page

pytestmark = pytest.mark.app_e2e


def test_each_index_stays_beside_the_section_named_and_retour_leaves_the_page(
    app_server: AppServer, signed_in_page: Page
) -> None:
    """The default section is named, choosing replaces the address, Retour leaves the page."""
    page = signed_in_page
    page.set_viewport_size({"width": 1440, "height": 900})
    page.goto(app_server.origin + "/media")
    page.wait_for_load_state("networkidle")
    for menu, default, other, address in (
        ("sys", "system?section=services", '[data-part="topic"][data-system-section="disks"]', "system?section=disks"),
        ("maint", "maintenance?topic=overview", '[data-maintopic="scan"]', "maintenance?topic=scan"),
        ("cfg", "settings?rubric=", '[data-topic="secrets"]', "settings?rubric=secrets"),
    ):
        page.locator(f'#drawer [data-navgo="{menu}"]').click()
        page.wait_for_url(f"**/{default}*")
        page.locator(other).click()
        page.wait_for_url(f"**/{address}")
        assert page.locator(other).get_attribute("aria-current") == "true"
        assert page.locator('[data-part="screen/back"]').count() == 0
        page.go_back()
        page.wait_for_url("**/media")


def test_a_screen_leaves_the_account_reachable(app_server: AppServer, signed_in_page: Page) -> None:
    """Over a screen the avatar answers the mouse and stands in the order of Tab."""
    page = signed_in_page
    page.set_viewport_size({"width": 1440, "height": 900})
    page.goto(app_server.origin + "/settings/ranking")
    page.locator('[data-part="screen"][data-open]').wait_for()
    assert page.evaluate("() => !document.querySelector('[data-part=\"shell/header\"]').inert")
    page.locator('[data-part="avatar"]').click()
    page.locator("#sheet[data-open]").wait_for()
