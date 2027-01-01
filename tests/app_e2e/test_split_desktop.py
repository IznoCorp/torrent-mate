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


def test_the_acts_beside_the_list_stay_while_the_seasons_are_read(app_server: AppServer, signed_in_page: Page) -> None:
    """Nobody touches the page: a show's acts went up by 140 px when its seasons landed."""
    from playwright.sync_api import expect  # noqa: PLC0415 — absent from the jobs that run no browser

    page, numbers = signed_in_page, list(range(1, 9))
    seasons = [{"number": one, "episodes": 8, "airDate": "2021-01-01", "offCatalogue": []} for one in (1, 2, 3)]
    follow: dict[str, Any] = {
        **{"title": "Invented Dunlin", "kind": "show", "ids": {"tvdb": 9004}, "year": 2022, "poster": None},
        **{"status": "acquiring", "showStatus": "ended", "addedAt": 1790000000, "nextAirDate": None, "searches": 1},
        **{"owned": 8, "aired": 24, "requesters": []},
    }
    answer = {
        **{"seasons": seasons, "owned": {"1": numbers}, "aired": {"1": 8, "2": 8, "3": 8}, "offCatalogue": {}},
        **{"tally": {"aired": 24, "owned": 8}, "heldAired": {"1": 8}, "missing": {"2": numbers, "3": numbers}},
        "onItsWay": {"3": numbers},
    }
    held: list[Any] = []
    page.route("**/api/v1/acquisition/followed", lambda route: route.fulfill(json=[follow]))
    page.route("**/api/v1/media/tvdb/9004/seasons*", held.append)
    counted = [{"season": one, "aired": 8, "owned": 0, "episodes": [], "setAside": 0} for one in (1, 2, 3)]
    page.route("**/api/v1/acquisition/followed/*/completeness", lambda route: route.fulfill(json={"seasons": counted}))
    page.set_viewport_size({"width": 1440, "height": 900})
    page.goto(app_server.origin + "/acquisition?tab=follows")
    expect(page.locator(_BESIDE).locator("[data-part='season/awaited']")).to_be_attached()
    page.wait_for_timeout(500)  # every other read has landed
    tops = """() => [...document.querySelectorAll("#sheet [data-part='sheet/actions'] button")].map(
        (one) => [one.textContent.trim(), Math.round(one.getBoundingClientRect().top)])"""
    before = page.evaluate(tops)
    assert len(before) > 2
    lines = [top for _, top in before]
    assert len(set(lines)) < len(lines), "no two acts share a line"
    whole = "(acts) => acts.every((one) => one.scrollWidth <= one.clientWidth && one.clientHeight < 48)"
    assert page.locator("#sheet [data-part='sheet/action']").evaluate_all(whole)

    for route in held:
        route.fulfill(json=answer)
    expect(page.locator(_BESIDE).locator("[data-part=season]")).to_have_count(3)
    assert page.evaluate(tops) == before
    first = page.locator("#sheet [data-part=season]").first.bounding_box()
    assert first is not None and first["y"] + first["height"] < 900


def test_a_whole_row_answers_the_click_beside_the_panel(app_server: AppServer, signed_in_page: Page) -> None:
    """The margins above and under its text did nothing: a tenth of a row, a third where its name holds on one line."""
    from playwright.sync_api import expect  # noqa: PLC0415 — absent from the jobs that run no browser

    page = signed_in_page
    _follows(app_server, page, 1440)
    expect(page.locator(_BESIDE)).to_contain_text("Invented Avocet")
    deaf = page.locator("[data-part=card]").evaluate_all(
        """(cards) => cards.flatMap((card) => {
          const { left, top, width, height } = card.getBoundingClientRect();
          const points = [];
          for (let x = left + 2; x < left + width - 2; x += 8)
            for (let y = top + 2; y < top + height - 2; y += 3) points.push([x, y]);
          return points.filter(([x, y]) => !document.elementFromPoint(x, y)?.closest("button, a"));
        }).length"""
    )
    assert deaf == 0
    row = page.locator("[data-part=card]", has_text="Invented Curlew")
    box = row.bounding_box()
    assert box is not None
    page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] - 3)
    expect(page.locator(_BESIDE)).to_contain_text("Invented Curlew")
