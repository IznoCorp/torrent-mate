"""A long list whose next page does not arrive, on the built application.

Each list is read to its first page, then scrolled or asked on while the next page is aborted or answered 503: the
rows read stay, at their place, the failure is said at the foot with a way to ask again, the page is not asked in a
loop, and it arrives once the network is back. The data are invented.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final
from urllib.parse import parse_qs, urlsplit

import pytest

from tests.app_e2e.conftest import AppServer
from tests.app_e2e.test_people_studios_sagas import (
    CROWD_STUDIO,
    DESKTOP,
    LARGE_STUDIO,
    PHONE,
    PROLIFIC,
    Explored,
    explored,  # noqa: F401 — a fixture
)

if TYPE_CHECKING:
    from playwright.sync_api import Browser, Page, Route

pytestmark = pytest.mark.app_e2e

#: Rows a page of an invented list holds.
PAGE: Final = 40
#: How long a loop is given to show itself.
QUIET_MS: Final = 1_500
#: A rounding, in pixels.
ROUNDING: Final = 1

FAILED: Final = '[data-part="load-error"]'
_SCREEN: Final = '[data-part="screen"][data-open]'

#: Brings the foot of a list into view.
TO_FOOT: Final = "(foot) => document.querySelector(foot).scrollIntoView({block: 'end'})"

#: Where a row stands: named by a selector, or by the text it begins with.
ROW_TOP: Final = """window.__rowTop = (row) => {
  const found = row.startsWith('[') ? document.querySelector(row) : [...document.querySelectorAll('body *')]
    .find((one) => !one.children.length && one.textContent.trim() === row);
  return found ? found.getBoundingClientRect().top : null;
}"""


@dataclass
class Cut:
    """The next page of a list, refused until it is let through.

    The first ask is held until the test has read where the rows stand; every later one is refused at once.

    Attributes:
        how: ``"abort"``, as a network that drops, or ``"503"``, as a server that fails.
        down: Whether the page is still refused.
        asked: How many times it was asked.
        held: The first ask, waiting to be refused.
    """

    how: str
    down: bool = True
    asked: int = field(default=0)
    held: list[Route] = field(default_factory=list)

    def refused(self, route: Route) -> bool:
        """Count one ask of the next page, and hold or refuse it while it is down.

        Args:
            route: The request.

        Returns:
            Whether it is this object's to answer.
        """
        self.asked += 1
        if not self.down:
            return False
        if self.asked == 1:
            self.held.append(route)
        else:
            self._refuse(route)
        return True

    def fail(self, page: Page) -> None:
        """Refuse the ask held, once it has come.

        Args:
            page: The page that asks.
        """
        for _ in range(200):
            if self.held:
                break
            page.wait_for_timeout(50)
        self._refuse(self.held.pop())

    def _refuse(self, route: Route) -> None:
        """Refuse one ask.

        Args:
            route: The request.
        """
        if self.how == "abort":
            route.abort()
        else:
            route.fulfill(status=503, content_type="application/json", body="{}")


@pytest.fixture(params=["abort", "503"])
def cut(request: pytest.FixtureRequest) -> Cut:
    """The way the next page fails.

    Args:
        request: The parameter.

    Returns:
        The cut.
    """
    return Cut(request.param)


@pytest.fixture(params=[PHONE, DESKTOP], ids=["390", "1440"])
def viewport(request: pytest.FixtureRequest) -> dict[str, int]:
    """The two widths.

    Args:
        request: The parameter.

    Returns:
        The viewport.
    """
    return dict(request.param)


@pytest.fixture
def page(app_server: AppServer, signed_in_page: Page, viewport: dict[str, int]) -> Page:
    """The owner's page at one width.

    Args:
        app_server: The server.
        signed_in_page: The signed-in page.
        viewport: The width.

    Returns:
        The page.
    """
    signed_in_page.set_viewport_size(viewport)  # type: ignore[arg-type]
    signed_in_page.add_init_script(ROW_TOP)
    return signed_in_page


def _offset(route: Route, name: str = "offset") -> int:
    """Read where the page asked begins.

    Args:
        route: The request.
        name: The parameter saying it.

    Returns:
        Its value, 0 where absent.
    """
    return int(parse_qs(urlsplit(route.request.url).query).get(name, ["0"])[0])


def _fulfil(route: Route, body: object) -> None:
    """Answer a request with a body.

    Args:
        route: The request.
        body: What is answered.
    """
    route.fulfill(status=200, content_type="application/json", body=json.dumps(body))


def _said_and_not_looped(page: Page, cut: Cut, row: str, scope: str = "") -> None:
    """Refuse the next page: it is said at the foot, the row read stands where it stood, and it is not asked again.

    Args:
        page: The page.
        cut: The next page.
        row: The row read.
        scope: The screen the list is on.
    """
    page.wait_for_timeout(200)
    before = page.evaluate("(row) => window.__rowTop(row)", row)
    assert before is not None
    cut.fail(page)
    page.locator(f"{scope} {FAILED}".strip()).wait_for()
    page.wait_for_timeout(QUIET_MS)
    assert cut.asked == 1
    after = page.evaluate("(row) => window.__rowTop(row)", row)
    assert after is not None, "the rows read are gone"
    assert abs(after - before) <= ROUNDING


def _network_back(page: Page, cut: Cut) -> None:
    """Let the next page through and tell the page its network is back.

    Args:
        page: The page.
        cut: The refused page.
    """
    cut.down = False
    page.evaluate("window.dispatchEvent(new Event('online'))")


def test_the_results_of_a_search_stay_when_more_do_not_arrive(app_server: AppServer, page: Page, cut: Cut) -> None:
    """« Show more » of a search."""

    def answer(route: Route) -> None:
        start = _offset(route)
        if start and cut.refused(route):
            return
        results = [
            {
                "title": f"Kestrel {number}",
                "year": 2001,
                "kind": "movie",
                "overview": "",
                "owned": False,
                "followed": False,
                "ids": {"tmdb": 9000 + number},
                "poster": None,
            }
            for number in range(start, start + 20)
        ]
        _fulfil(route, {"total": 40, "shown": start + 20, "results": results})

    page.route("**/api/v1/acquisition/search?*", answer)
    page.goto(f"{app_server.origin}/add?q=kestrel")
    more = page.locator('[data-part="result/more"]')
    more.wait_for()
    row = "Kestrel 19"
    page.evaluate(TO_FOOT, '[data-part="result/more"]')
    more.click()
    _said_and_not_looped(page, cut, row)

    cut.down = False
    page.locator(f"{FAILED} button").click()
    page.get_by_text("Kestrel 39", exact=True).wait_for()
    assert page.locator(FAILED).count() == 0


def _viewing(number: int) -> dict[str, Any]:
    """One invented viewing of a film.

    Args:
        number: What tells it from the others, the newest first.

    Returns:
        The viewing, as the contract shapes it.
    """
    return {
        "id": 10_000 - number,
        "person": {"id": 1, "name": "Invented Viewer", "circle": "owner", "me": True},
        "played": {"kind": "movie", "title": f"Kestrel {number}", "year": 2001},
        "startedAt": 1_700_000_000 - number * 7_200,
        "finished": True,
        "marked": False,
    }


def test_the_history_keeps_its_rows_and_does_not_ask_again_and_again(
    app_server: AppServer, page: Page, cut: Cut
) -> None:
    """« History », whose next page is taken by itself."""

    def answer(route: Route) -> None:
        start = _offset(route)
        if start and cut.refused(route):
            return
        _fulfil(route, {"total": 2 * PAGE, "viewings": [_viewing(n) for n in range(start, start + PAGE)]})

    page.route("**/api/v1/playback/viewings?*", answer)
    page.goto(f"{app_server.origin}/playback?watch=history")
    page.locator('[data-part="playback/more"]').wait_for()
    row = f"Kestrel {PAGE - 1}"
    page.evaluate(TO_FOOT, '[data-part="playback/more"]')
    _said_and_not_looped(page, cut, row)

    _network_back(page, cut)
    page.get_by_text(f"Kestrel {PAGE}", exact=True).first.wait_for()
    assert page.locator(FAILED).count() == 0


def _medium(number: int) -> dict[str, Any]:
    """One invented film of the library.

    Args:
        number: What tells it from the others.

    Returns:
        The film, as the contract shapes a library item.
    """
    return {
        "title": f"Kestrel {number}",
        "category": "movies",
        "overview": None,
        "ids": {"tmdb": 9000 + number},
        "poster": None,
        "year": 2001,
        "kind": "movie",
        "status": None,
        "showStatus": None,
        "addedAt": 1_700_000_000 - number,
    }


def test_the_library_keeps_its_rows_and_the_next_page_arrives(app_server: AppServer, page: Page, cut: Cut) -> None:
    """The library's list, whose next page is taken by itself."""

    def answer(route: Route) -> None:
        number = _offset(route, "page")
        if number and cut.refused(route):
            return
        items = [_medium(n) for n in range(number * PAGE, (number + 1) * PAGE)]
        _fulfil(route, {"total": 2 * PAGE, "matching": 2 * PAGE, "loaded": 2 * PAGE, "items": items})

    page.route("**/api/v1/library/items?*", answer)
    page.goto(f"{app_server.origin}/media?mode=list")
    page.get_by_text("Kestrel 0", exact=True).first.wait_for()
    row = f"Kestrel {PAGE - 1}"
    # The list is windowed: its last rows are drawn once it is scrolled to them.
    page.evaluate("document.querySelector('#libload').scrollIntoView({block: 'end'})")
    page.get_by_text(row, exact=True).first.wait_for()
    _said_and_not_looped(page, cut, row)

    _network_back(page, cut)
    page.wait_for_function("() => !document.querySelector('[data-part=\"load-error\"]')")
    page.evaluate("document.querySelector('#port').scrollTop += 600")
    page.get_by_text(f"Kestrel {PAGE}", exact=True).first.wait_for()


def _record(number: int) -> dict[str, Any]:
    """One invented line of the journal of deletions.

    Args:
        number: What tells it from the others, the newest first.

    Returns:
        The line, as the contract shapes it.
    """
    return {
        "at": 1_700_000_000 - number * 7_200,
        "op": "delete",
        "actor": "web",
        "path": f"films/Kestrel {number} (2001)",
        "title": f"Kestrel {number}",
        "runUid": None,
    }


def test_the_journal_keeps_its_rows_and_the_next_page_arrives(app_server: AppServer, page: Page, cut: Cut) -> None:
    """The journal of deletions, whose next page is taken by itself."""

    def answer(route: Route) -> None:
        start = _offset(route)
        if start and cut.refused(route):
            return
        _fulfil(route, {"total": 2 * PAGE, "rows": [_record(n) for n in range(start, start + PAGE)]})

    page.route("**/api/v1/maintenance/destructive-log?*", answer)
    page.goto(f"{app_server.origin}/maintenance?topic=overview")
    rows = page.locator('[data-part="flux"] > li')
    rows.nth(PAGE - 1).wait_for()
    row = '[data-part="flux"] > li:nth-child(1)'
    page.evaluate("(row) => document.querySelector(row).parentElement.nextElementSibling.scrollIntoView()", row)
    _said_and_not_looped(page, cut, row)

    _network_back(page, cut)
    rows.nth(PAGE).wait_for()
    assert page.locator(FAILED).count() == 0


@pytest.fixture
def opened(explored: Explored, browser: Browser, viewport: dict[str, int]) -> Iterator[Page]:  # noqa: F811
    """The owner's page over the posed provider, at one width.

    Args:
        explored: The server.
        browser: The browser.
        viewport: The width.

    Yields:
        The page.
    """
    from personalscraper.http_v1.session_cookie import SESSION_COOKIE

    context = browser.new_context(locale="en-US", viewport=viewport)  # type: ignore[arg-type]
    context.set_default_timeout(15_000)
    context.add_cookies([{"name": SESSION_COOKIE, "value": explored.sessions["owner"], "url": explored.origin}])
    page = context.new_page()
    page.add_init_script(ROW_TOP)
    try:
        yield page
    finally:
        context.close()


def _cut_second_page(page: Page, address: str, cut: Cut) -> None:
    """Refuse the second page of the films of one list.

    Args:
        page: The page.
        address: The list's address, as a glob.
        cut: The refusal.
    """

    def answer(route: Route) -> None:
        asked = parse_qs(urlsplit(route.request.url).query)
        if asked["kind"] == ["movie"] and asked["page"] == ["2"] and cut.refused(route):
            return
        route.fallback()

    page.route(address, answer)


def _tile_read(page: Page) -> tuple[str, Callable[[], int]]:
    """Wait for the first page of a list of posters.

    Args:
        page: The page.

    Returns:
        The selector of its first tile, and what counts the tiles drawn.
    """
    tiles = page.locator(f'{_SCREEN} [data-part="tile"][data-provider-id]')
    tiles.first.wait_for()
    first = tiles.first.get_attribute("data-provider-id")
    return f'[data-part="tile"][data-provider-id="{first}"]', tiles.count


@pytest.mark.parametrize("address", [f"/person/{PROLIFIC}", f"/studio/{CROWD_STUDIO}"], ids=["person", "studio_whole"])
def test_a_list_read_whole_keeps_its_titles_when_a_page_does_not_arrive(
    explored: Explored,  # noqa: F811
    opened: Page,
    cut: Cut,
    address: str,
) -> None:
    """A person's titles and a small studio's, every page taken one after the other."""
    page = opened
    _cut_second_page(page, "**/titles?*", cut)
    page.goto(explored.origin + address)
    row, _ = _tile_read(page)
    _said_and_not_looped(page, cut, row, _SCREEN)

    _network_back(page, cut)
    page.wait_for_function("() => !document.querySelector('[data-part=\"load-error\"]')")
    # The whole list read, the head counts it.
    page.locator(f'{_SCREEN} [data-part="explore/meter"]').wait_for()


def test_a_studio_read_by_pages_keeps_its_titles_when_more_do_not_arrive(
    explored: Explored,  # noqa: F811
    opened: Page,
    cut: Cut,
) -> None:
    """« Show more » of a large studio."""
    page = opened
    _cut_second_page(page, "**/titles?*", cut)
    page.goto(f"{explored.origin}/studio/{LARGE_STUDIO}?kind=movie")
    row, count = _tile_read(page)
    more = page.locator(f'{_SCREEN} [data-part="explore/more"]')
    more.wait_for()
    page.evaluate(TO_FOOT, '[data-part="explore/more"]')
    more.click()
    _said_and_not_looped(page, cut, row, _SCREEN)
    drawn = count()

    cut.down = False
    page.locator(f"{_SCREEN} {FAILED} button").click()
    page.wait_for_function("() => !document.querySelector('[data-part=\"load-error\"]')")
    page.wait_for_function(
        '(drawn) => document.querySelector(\'[data-part="screen"][data-open] [data-part="explore/more"]:enabled\')'
        ' && document.querySelectorAll(\'[data-part="screen"][data-open] [data-part="tile"]\').length >= drawn',
        arg=drawn,
    )
    assert cut.asked > 1
