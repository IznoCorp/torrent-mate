"""On a desktop what is chosen stands beside its list, and a screen leaves the account reachable.

An index beside its section (choice 5A of 2027-01-01), the follows beside their panel (choice 2B).

What a phone does with the same pages is ``test_system_index.py``'s.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest

from tests.app_e2e.conftest import AppServer

if TYPE_CHECKING:
    from playwright.sync_api import Page

pytestmark = pytest.mark.app_e2e

#: The panel beside its list, and never over it.
_BESIDE = "#sheet[data-docked]:not([data-open])"

#: The row whose panel is shown.
_CHOSEN = "[data-part=card][data-chosen]"


def test_each_index_stays_beside_the_section_named_and_back_leaves_the_page(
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


def _follows(server: AppServer, page: Page, width: int) -> None:
    """Open the follows, three films in them.

    Args:
        server: The server.
        page: The page.
        width: The window's width.
    """
    held: dict[str, Any] = {
        **{"kind": "movie", "year": 2031, "poster": None, "showStatus": None, "addedAt": 1790000000},
        **{"searches": 1, "nextAirDate": None, "owned": 0, "aired": 1, "status": "to_grab", "requesters": []},
    }
    follows = [
        {**held, "title": title, "ids": {"tmdb": number}}
        for number, title in enumerate(("Invented Avocet", "Invented Bittern", "Invented Curlew"), start=9001)
    ]
    page.route("**/api/v1/acquisition/followed", lambda route: route.fulfill(json=follows))
    page.set_viewport_size({"width": width, "height": 900})
    page.goto(server.origin + "/acquisition?tab=follows")


def test_a_follow_is_read_beside_its_list_and_no_row_is_an_entry(app_server: AppServer, signed_in_page: Page) -> None:
    """The first row by default, unnamed; the arrows walk the rows; the history holds the page once."""
    from playwright.sync_api import expect  # noqa: PLC0415 — absent from the jobs that run no browser

    page = signed_in_page
    _follows(app_server, page, 1280)
    expect(page.locator(_BESIDE)).to_contain_text("Invented Avocet")
    assert "panel=" not in page.url
    entries = page.evaluate("history.length")
    assert not page.evaluate("document.querySelector('#port').inert")

    page.locator("[data-part=card]", has_text="Invented Bittern").locator("[data-part='card/body']").click()
    expect(page.locator(_BESIDE)).to_contain_text("Invented Bittern")
    page.wait_for_url("**/acquisition?*panel=*9002*")
    page.keyboard.press("ArrowDown")
    expect(page.locator(_CHOSEN)).to_contain_text("Invented Curlew")
    expect(page.locator(_BESIDE)).to_contain_text("Invented Curlew")
    page.wait_for_url("**/acquisition?*panel=*9003*")

    page.reload()
    expect(page.locator(_BESIDE)).to_contain_text("Invented Curlew")
    expect(page.locator(_CHOSEN)).to_have_count(1)
    assert page.evaluate("history.length") == entries

    page.locator('#drawer [data-navgo="lib"]').click()
    page.wait_for_url("**/media*")
    expect(page.locator("#sheet[data-docked]")).to_have_count(0)
    page.go_back()
    expect(page.locator(_BESIDE)).to_contain_text("Invented Curlew")


def test_under_1280_a_follow_opens_over_its_list(app_server: AppServer, signed_in_page: Page) -> None:
    """Nothing opens by itself, and Retour closes the panel first, as on a phone."""
    from playwright.sync_api import expect  # noqa: PLC0415 — absent from the jobs that run no browser

    page = signed_in_page
    _follows(app_server, page, 1279)
    row = page.locator("[data-part=card]", has_text="Invented Bittern")
    expect(row).to_be_visible()
    expect(page.locator("#sheet:is([data-open], [data-docked])")).to_have_count(0)
    row.locator("[data-part='card/body']").click()
    expect(page.locator("#sheet[data-open]")).to_contain_text("Invented Bittern")
    page.go_back()
    expect(page.locator("#sheet[data-open]")).to_have_count(0)
    assert "/acquisition" in page.url
