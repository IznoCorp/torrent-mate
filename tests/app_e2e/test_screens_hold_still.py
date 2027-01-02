"""The lists and the sheet hold still while they are read (operator, 2026-12-30: « les écrans sautent »).

The built application on contract-shaped answers of an invented show: no engine moves a journey through its eight
steps on demand. What is measured is the layout, in a real browser, at a phone's width and at a desktop's.
"""

from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Iterator
from contextlib import closing
from typing import TYPE_CHECKING, Any

import pytest

from personalscraper.conf.models.config import Config
from tests.app_e2e.conftest import PAGE_TIMEOUT_MS, AppServer
from tests.app_e2e.test_lists_hold_still import SEEN

if TYPE_CHECKING:
    from playwright.sync_api import Browser, BrowserContext, Page, Route, WebSocketRoute

pytestmark = pytest.mark.app_e2e

RUNGS = ("requested", "searched", "grabbed", "downloading", "arrived", "identified", "shelved", "verified")
IDS = {"tvdb": 9001}
SINCE = 1_767_090_000
GIB = 1024**3
#: What a copy under way says of itself.
COPY = {
    "item": "Kestrel S04",
    "disk": "Disk1",
    "folder": "series/Kestrel",
    "bytesTotal": 42 * GIB,
    "bytesDone": 12 * GIB,
    "since": SINCE,
    "etaSeconds": 700,
    "position": None,
    "queueLength": None,
}
#: Every step of a journey that « En cours » draws: its rung, how it stands there, and what it adds to the card. The
#: figures are the longest a card says.
STEPS: dict[str, tuple[str, str, dict[str, Any]]] = {
    "asked": ("searched", "pending", {}),
    "tracker silent": ("searched", "waiting", {"reason": "tracker_unreachable", "resumes": "auto", "tracker": "c411"}),
    "trackers silent": ("grabbed", "waiting", {"reason": "tracker_unreachable", "resumes": "auto", "tracker": "a, b"}),
    "downloading": ("downloading", "now", {}),
    **{
        f"download {name}": ("downloading", rung, {"download": {"progress": 0.42, "since": SINCE, **said}})
        for name, rung, said in (
            ("running", "now", {"state": "running"}),
            ("queued", "now", {"state": "queued"}),
            ("paused", "waiting", {"state": "paused"}),
            ("still", "now", {"state": "still"}),
            ("in error", "waiting", {"state": "broken"}),
            ("removed", "waiting", {"state": "removed"}),
            ("unheard", "waiting", {"state": "paused", "knownAt": SINCE}),
        )
    },
    "queued": ("arrived", "waiting", {"reason": "queued"}),
    "held": ("arrived", "waiting", {"reason": "medium_held"}),
    "paused": ("arrived", "waiting", {"reason": "pipeline_paused"}),
    "disk wait": ("shelved", "waiting", {"filing": {**COPY, "state": "waiting", "position": 12, "queueLength": 14}}),
    "resuming": ("shelved", "now", {"filing": {**COPY, "state": "resuming"}}),
    "copying": ("shelved", "now", {"filing": {**COPY, "state": "copying"}}),
    "barely begun": (
        *("shelved", "now"),
        {"filing": {**COPY, "state": "copying", "bytesDone": 1021 * GIB // 1024, "etaSeconds": 72 * 60}},
    ),
    "under a gibibyte": (
        *("shelved", "now"),
        {"filing": {**COPY, "state": "copying", "bytesDone": 888 * GIB // 1024, "bytesTotal": 999 * GIB // 1024}},
    ),
    "no estimate": ("shelved", "now", {"filing": {**COPY, "state": "copying", "etaSeconds": None}}),
    "stalled": ("shelved", "now", {"filing": {**COPY, "state": "stalled"}}),
    "finishing": ("shelved", "now", {"filing": {**COPY, "state": "finishing"}}),
    "plex": ("verified", "now", {}),
    "plex wait": ("verified", "waiting", {}),
}


def _card(season: int, rung: str, state: str, stage: dict[str, Any], title: str = "Kestrel") -> dict[str, Any]:
    """A season's card as the queue serves it.

    Args:
        season: The season.
        rung: The rung it stands on.
        state: How it stands there.
        stage: What the rung says beside its state.
        title: The show's title.

    Returns:
        The card.
    """
    at = RUNGS.index(rung)
    plex = {"since": SINCE, **({"until": SINCE + 1800} if state == "now" else {})}
    return {
        "title": title,
        "kind": "show",
        "ids": IDS,
        "season": season,
        "episode": None,
        "acquisitionId": str(season),
        "journeyId": f"j{season}",
        "mediaId": f"m{season}" if "filing" in stage else None,
        "poster": None,
        "trigger": "manual",
        "requesters": [{"id": "a", "name": "Camille", "via": "follow"}],
        **({"plexCheck": plex} if rung == "verified" else {}),
        "ladder": [
            {
                "rung": name,
                "at": SINCE if index < at else None,
                "state": "done" if index < at else state if index == at else "pending",
                **(stage if index == at else {}),
            }
            for index, name in enumerate(RUNGS)
        ],
    }


@pytest.fixture(params=[360, 390, 1440])
def context(browser: Browser, request: pytest.FixtureRequest) -> Iterator[BrowserContext]:
    """A French context at a small phone's width, a phone's, then a desktop's.

    Args:
        browser: The browser.
        request: The fixture request, whose parameter is the width.

    Yields:
        The context.
    """
    opened = browser.new_context(locale="fr-FR", viewport={"width": request.param, "height": 844})
    opened.set_default_timeout(PAGE_TIMEOUT_MS)
    yield opened
    opened.close()


def _answer(page: Page, answers: dict[str, Any]) -> None:
    """Answer some reads, by what their address ends with; the server answers the others.

    Args:
        page: The page.
        answers: The answers, read at each request.
    """

    def answer(route: Route) -> None:
        path = route.request.url.split("?")[0]
        held = next((body for end, body in answers.items() if path.endswith(end)), None)
        if route.request.method == "GET" and held is not None:
            route.fulfill(status=200, content_type="application/json", body=json.dumps(held))
        else:
            route.continue_()

    page.route("**/api/v1/**", answer)


def _heights(page: Page) -> list[int]:
    """The height of each card drawn.

    Args:
        page: The page.

    Returns:
        Them, in pixels.
    """
    heights: list[int] = page.locator("[data-part=card]").evaluate_all(
        "(cards) => cards.map((one) => Math.round(one.getBoundingClientRect().height))"
    )
    return heights


@pytest.mark.parametrize("title", ["Kestrel", "The Long and Winding Chronicle of the Kestrels of Invented Harbour"])
def test_a_card_keeps_its_height_at_every_step(
    test_config: Config, app_server: AppServer, signed_in_page: Page, title: str
) -> None:
    """A sentence, a bar and an act come and go: the card under it stays where it was, in the longer language."""
    from playwright.sync_api import expect  # noqa: PLC0415 — absent from the jobs that run no browser

    with closing(sqlite3.connect(test_config.app_db_path)) as database, database:
        database.execute("UPDATE account SET language = 'fr'")
    page, queue = signed_in_page, {"takeable": [], "arrivals": [], "blocked": [], "outages": [], "lostSeeds": []}
    _answer(page, {"/acquisition/to-handle": queue, "/acquisition/followed": []})
    heights, lines = {}, {}
    for name, (rung, state, stage) in STEPS.items():
        queue["inFlight"] = [_card(4, rung, state, stage, title), _card(5, "searched", "pending", {})]
        page.goto(f"{app_server.origin}/acquisition")
        page.get_by_role("tab").nth(1).click()
        expect(page.locator("[data-part=card]")).to_have_count(2)
        heights[name] = _heights(page)
        lines[name] = page.locator("[data-part='card/reason']").first.evaluate(
            "(room) => Math.round(room.getBoundingClientRect().height / parseFloat(getComputedStyle(room).lineHeight))"
        )
    assert {name for name, count in lines.items() if count != 1} == set()
    assert len({tuple(both) for both in heights.values()}) == 1, heights


#: The steps a journey's sheet lists, its rungs and the lines under « rangé », in their order.
WALK = (*RUNGS[:6], "sorted", "metadata", "trailer", "moved", "verified")


def _walked(at: int, since: float, filing: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """A journey's rungs once it stands on one step of its sheet.

    Args:
        at: The step's place in ``WALK``.
        since: Since when it stands there.
        filing: What its copy onto a disk says of itself.

    Returns:
        The rungs, the steps of « rangé » inside theirs.
    """

    def stage(rung: str, place: int) -> dict[str, Any]:
        """One line, by its place beside the step stood on."""
        state = "done" if place < at else "now" if place == at else "pending"
        return {"rung": rung, "state": state, "at": SINCE if place < at else since if place == at else None}

    moved, verified = WALK.index("moved"), WALK.index("verified")
    steps = [
        stage("sorted", 6),
        {**stage("enriched", 8), "steps": [stage("metadata", 7), stage("posters", 7), stage("trailer", 8)]},
        stage("shelved", moved),
    ]
    running = at in range(6, verified)
    shelved = {"rung": "shelved", "at": since if running else SINCE if at >= verified else None, "steps": steps}
    shelved["state"] = "now" if running else "done" if at >= verified else "pending"
    if filing is not None:
        shelved["filing"] = filing
    return [*(stage(rung, place) for place, rung in enumerate(RUNGS[:6])), shelved, stage("verified", verified)]


def test_a_journey_holds_still_from_its_ask_to_its_end(
    test_config: Config, app_server: AppServer, signed_in_page: Page
) -> None:
    """Its sheet left open: a step begins, a copy runs or ends, and no line, note nor button moves."""
    with closing(sqlite3.connect(test_config.app_db_path)) as database, database:
        database.execute("UPDATE account SET language = 'fr'")
    page, queue = signed_in_page, {"takeable": [], "arrivals": [], "blocked": [], "outages": [], "lostSeeds": []}
    answers: dict[str, Any] = {"/acquisition/to-handle": queue, "/acquisition/followed": []}
    _answer(page, answers)
    tops: dict[str, list[int]] = {}
    copies = {name: said["filing"] for name, (_, _, said) in STEPS.items() if "filing" in said}
    walks: list[tuple[str, int, float, dict[str, Any] | None]] = [
        *(
            (f"{name} {ago} s", at, time.time() - ago, None)
            for at, name in enumerate(WALK)
            for ago in (5, 65, 11_000, 85_000)
        ),
        *((name, WALK.index("moved"), time.time() - 240, filing) for name, filing in copies.items()),
        ("ended", len(WALK), SINCE, None),
    ]
    for name, at, since, filing in walks:
        ladder = _walked(at, since, filing)
        queue["inFlight"] = [{**_card(4, "requested", "now", {}), "ladder": ladder}]
        answers["/acquisition/journeys/j4"] = ladder
        page.goto(f"{app_server.origin}/acquisition?panel=ladder:4")
        rows = page.locator("[data-part=key-value]")
        rows.nth(11).wait_for()
        tops[name] = rows.evaluate_all(
            """(rows) => {
              const [ladder, top] = [rows[0].parentElement, (one) => one.getBoundingClientRect().top];
              const button = [...document.querySelectorAll(".sheet button")].find(
                (one) => ladder.compareDocumentPosition(one) & Node.DOCUMENT_POSITION_FOLLOWING);
              const read = [...rows.slice(0, 12), ladder.nextElementSibling, button];
              return read.map((one) => Math.round(top(one) - top(rows[0])));
            }"""
        )
    # A PIXEL IS A ROUNDING: the rows' heights are fractions.
    moved = {
        name: rows
        for name, rows in tops.items()
        if any(abs(top - still) > 1 for top, still in zip(rows, tops["ended"], strict=True))
    }
    assert moved == {}


def test_the_sheet_opens_without_moving_what_it_drew(app_server: AppServer, signed_in_page: Page) -> None:
    """Its reads land one after the other: nothing already drawn is pushed (0.45 at 390 px before)."""
    from playwright.sync_api import expect  # noqa: PLC0415 — absent from the jobs that run no browser

    page, numbers = signed_in_page, list(range(1, 9))
    seasons = [{"number": one, "episodes": 8, "airDate": "2021-01-01", "offCatalogue": []} for one in (1, 2, 3)]
    follow = {
        **{"title": "Kestrel", "kind": "show", "ids": IDS, "year": 2022, "poster": None, "status": "acquiring"},
        **{"showStatus": "ended", "addedAt": SINCE, "nextAirDate": None, "searches": 1, "owned": 8, "aired": 24},
        "requesters": [{"id": "a", "name": "Camille", "via": "follow"}],
    }
    _answer(
        page,
        {
            # ANOTHER FIRST: on a desktop the first row's panel stands beside the list, its reads done.
            "/acquisition/followed": [{**follow, "title": "Harrier", "ids": {"tvdb": 9002}}, follow],
            "/media/tvdb/9001": {
                **{"title": "Kestrel", "kind": "show", "ids": IDS, "year": 2022, "owned": True, "runtime": 35},
                **{"rating": None, "genres": [], "directors": [], "creators": ["Jane Maker"], "status": None},
                **{"trailer": None, "poster": None, "episodes": {}, "seasons": seasons, "lacks": [], "owed": []},
                "overview": "A kitchen, three seasons, and all that keeps them apart. " * 9,
                "cast": [{"name": f"Actor {one}", "character": f"Role {one}"} for one in range(8)],
            },
            "/seasons": {
                **{"seasons": seasons, "owned": {"1": numbers}, "aired": {"1": 8, "2": 8, "3": 8}},
                **{"tally": {"aired": 24, "owned": 8}, "heldAired": {"1": 8}, "offCatalogue": {}},
                **{"missing": {"2": numbers, "3": numbers}, "onItsWay": {"3": numbers}},
            },
        },
    )
    page.add_init_script(
        """
        const late = [[/media\\/tvdb\\/9001(\\?|$)/, 600], [/\\/seasons/, 1000]];
        const real = window.fetch;
        window.fetch = async (...asked) => {
          const answer = await real(...asked);
          const wait = late.find(([address]) => address.test(String(asked[0].url ?? asked[0])))?.[1];
          if (window.opening && wait) await new Promise((done) => setTimeout(done, wait));
          return answer;
        };
        window.shift = 0;
        new PerformanceObserver((list) => {
          for (const one of list.getEntries()) if (window.opening) window.shift += one.value;
        }).observe({ type: "layout-shift" });
        """
    )
    page.goto(f"{app_server.origin}/acquisition?tab=follows")
    poster = page.locator("[data-part=card]", has_text="Kestrel").locator("[data-mediasheet]").first
    expect(poster).to_be_visible()
    page.wait_for_load_state("networkidle")
    page.evaluate("window.opening = true")
    poster.click()
    expect(page.locator("[data-part=season]").first).to_be_attached()
    expect(page.locator("[data-part='media/waits']")).to_have_count(0)
    page.wait_for_timeout(300)  # the last frame's shift is reported after it is drawn
    assert page.evaluate("window.shift") < 0.02


@pytest.mark.parametrize("requesters", [[], [{"id": "a", "name": "Camille", "via": "follow"}]], ids=["alone", "theirs"])
def test_a_follow_keeps_its_height_from_its_ask_to_its_downloads(
    app_server: AppServer, signed_in_page: Page, requesters: list[dict[str, str]]
) -> None:
    """Its line of asks and its chip change: the follow under it stays where it was, « Suivre aussi » on it or not."""
    from playwright.sync_api import expect  # noqa: PLC0415 — absent from the jobs that run no browser

    page, follows = signed_in_page, [{}, {}]
    _answer(page, {"/acquisition/followed": follows})
    asks = {"foundNothing": 0, "allFiltered": 0, "inconclusive": 0, "notSearched": 5, "foundOthers": 0}
    held = {
        **{"kind": "show", "year": 2022, "poster": None, "showStatus": "ended", "addedAt": SINCE, "searches": 1},
        **{
            "nextAirDate": None,
            "owned": 10,
            "aired": 46,
            "requesters": requesters,
        },
    }
    states: dict[str, dict[str, Any]] = {
        "verifying": {"status": "verifying", "askCounts": asks},
        "asked": {"status": "acquiring", "askCounts": asks, "onItsWay": 36},
        "coming": {"status": "acquiring", "onItsWay": 36},
        "unverified": {"status": "unverified", "askCounts": asks},
        "held": {"status": "up_to_date", "owned": 46},
    }
    heights = {}
    for name, state in states.items():
        follows[0] = {**held, "title": "Kestrel", "ids": IDS, **state}
        follows[1] = {**held, "title": "Lapwing", "ids": {"tvdb": 9002}, "status": "up_to_date", "owned": 46}
        page.goto(f"{app_server.origin}/acquisition?tab=follows")
        expect(page.locator("[data-part=card]")).to_have_count(2)
        heights[name] = _heights(page)
    assert len({tuple(sorted(both)) for both in heights.values()}) == 1, heights


def test_a_cut_link_moves_nothing(app_server: AppServer, signed_in_page: Page) -> None:
    """« Hors ligne » lies over the page's foot: it pushed each page by its height, and back on the return."""
    from playwright.sync_api import expect  # noqa: PLC0415 — absent from the jobs that run no browser

    page = signed_in_page
    _answer(page, {"/acquisition/followed": []})
    page.goto(f"{app_server.origin}/acquisition?tab=follows")
    expect(page.locator("[data-part='shell/connection-mark'][data-connection=connected]")).to_be_attached()
    tops = "() => ['#port', '#view'].map((one) => document.querySelector(one).getBoundingClientRect().top)"
    before = page.evaluate(tops)
    # THE BROWSER SAYS IT HAS NO NETWORK: no socket stub whose handler closes one, which hung once the page closed.
    page.context.set_offline(True)
    notice = page.locator("[data-part='shell/connection-notice']")
    expect(notice).to_be_visible()
    assert page.evaluate(tops) == before
    # NOTHING TAPPED IS UNDER IT: the floating act stays above, the bars below, and the page's end scrolls clear of it.
    covered = page.evaluate(
        """() => {
          const said = document.querySelector("[data-part='shell/connection-notice']").getBoundingClientRect();
          const tapped = [...document.querySelectorAll(".bottombar button, #fab")].filter((one) => {
            const box = one.getBoundingClientRect();
            const top = document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2);
            return box.width > 0 && !one.contains(top);
          });
          const room = parseFloat(getComputedStyle(document.querySelector("#port")).paddingBottom);
          return [tapped.length, room >= said.height];
        }"""
    )
    assert covered == [0, True]
    page.context.set_offline(False)


def test_the_panel_of_a_follow_opens_at_its_height(app_server: AppServer, signed_in_page: Page) -> None:
    """Its seasons land after it: the panel grew under the finger from 569 to 658 px."""
    from playwright.sync_api import expect  # noqa: PLC0415 — absent from the jobs that run no browser

    page, seasons = signed_in_page, [1, 2, 3, 4, 5]
    follow = {
        **{"title": "Kestrel", "kind": "show", "ids": IDS, "year": 2022, "poster": None, "status": "verifying"},
        **{"showStatus": "ended", "addedAt": SINCE, "nextAirDate": None, "searches": 0, "owned": None, "aired": None},
        "requesters": [{"id": "a", "name": "Camille", "via": "follow"}],
    }
    listed = [{"number": one, "episodes": 9, "airDate": "2021-01-01", "offCatalogue": []} for one in seasons]
    _answer(
        page,
        {
            "/acquisition/followed": [follow],
            "/seasons": {
                **{"seasons": listed, "owned": {}, "aired": {str(one): 9 for one in seasons}, "heldAired": {}},
                **{"tally": {"aired": 45, "owned": 0}, "offCatalogue": {}, "missing": {}, "onItsWay": {}},
            },
            "/completeness": {
                "seasons": [{"season": one, "aired": 9, "owned": 0, "episodes": [], "setAside": 0} for one in seasons]
            },
        },
    )
    page.add_init_script(
        """
        const real = window.fetch;
        window.fetch = async (...asked) => {
          const answer = await real(...asked);
          const late = /completeness|\\/seasons/.test(String(asked[0].url ?? asked[0]));
          if (late) await new Promise((done) => setTimeout(done, 1500));
          return answer;
        };
        """
    )
    page.goto(f"{app_server.origin}/acquisition?tab=follows")
    page.locator("[data-part='card/body']").first.click()
    awaited = page.locator("[data-part='season/awaited']")
    expect(awaited).to_be_attached()
    page.wait_for_timeout(700)  # the panel's own rise
    height = "() => Math.round(document.querySelector('.sheet').getBoundingClientRect().height)"
    before = page.evaluate(height)
    expect(page.locator("[data-part=season]")).to_have_count(5)
    expect(awaited).to_have_count(0)
    assert page.evaluate(height) == before


#: The steps the sheet's show goes through while it is left open: none, then each a season's card says.
SHEET_STEPS: tuple[str | None, ...] = (
    None,
    "asked",
    "tracker silent",
    "download running",
    "download paused",
    "disk wait",
    "copying",
    "plex",
    None,
)


def test_the_buttons_of_a_sheet_stay_under_the_finger(app_server: AppServer, signed_in_page: Page) -> None:
    """A season moves from step to step on the open sheet: no season's line grows, and no button moves."""
    from playwright.sync_api import expect  # noqa: PLC0415 — absent from the jobs that run no browser

    page, streams, numbers = signed_in_page, [], list(range(1, 9))
    seasons = [{"number": one, "episodes": 8, "airDate": "2021-01-01", "offCatalogue": []} for one in (1, 2, 3)]
    follow = {
        **{"title": "Kestrel", "kind": "show", "ids": IDS, "year": 2022, "poster": None, "status": "acquiring"},
        **{"showStatus": "ended", "addedAt": SINCE, "nextAirDate": None, "searches": 1, "owned": 8, "aired": 24},
        "requesters": [{"id": "a", "name": "Camille", "via": "follow"}],
    }
    queue: dict[str, Any] = {"takeable": [], "arrivals": [], "blocked": [], "outages": [], "lostSeeds": []}
    queue["inFlight"] = []
    held: dict[str, Any] = {
        **{"seasons": seasons, "owned": {"1": numbers}, "aired": {"1": 8, "2": 8, "3": 8}},
        **{"tally": {"aired": 24, "owned": 8}, "heldAired": {"1": 8}, "offCatalogue": {}},
        **{"missing": {"2": numbers, "3": numbers}, "onItsWay": {}},
    }
    _answer(
        page,
        {
            "/acquisition/to-handle": queue,
            "/acquisition/followed": [follow],
            "/media/tvdb/9001": {
                **{"title": "Kestrel", "kind": "show", "ids": IDS, "year": 2022, "owned": True, "runtime": 35},
                **{"rating": None, "genres": [], "directors": [], "creators": ["Jane Maker"], "status": None},
                **{"trailer": None, "poster": None, "episodes": {}, "seasons": seasons, "lacks": [], "owed": []},
                "overview": "A kitchen, three seasons, and all that keeps them apart. " * 9,
                "cast": [{"name": f"Actor {one}", "character": f"Role {one}"} for one in range(8)],
            },
            "/seasons": held,
        },
    )

    def stream(socket: WebSocketRoute) -> None:
        streams.append(socket)
        socket.send(json.dumps({"type": "ws.hello", "data": {}}))

    page.context.route_web_socket("**/api/v1/events*", stream)
    page.goto(f"{app_server.origin}/media/tvdb/9001?kind=show")
    expect(page.locator("[data-part=season]")).to_have_count(3)
    button = page.locator("[data-part='sheet/actions'] button[data-del]")
    expect(button).to_be_visible()
    page.wait_for_timeout(1500)  # the screen has landed: its parts still arriving move what is measured
    # WHERE A FINGER IS: the button in the lower half of the screen.
    button.evaluate("(one) => one.scrollIntoView({ block: 'center' })")
    parts = """() => [...document.querySelectorAll("[data-part='media/held'] > *, [data-part='media/held'] > div > *")]
        .map((one) => [one.dataset.part ?? one.tagName, Math.round(one.getBoundingClientRect().height)])"""
    lines = "() => [...document.querySelectorAll('[data-part=season] > summary')].map((one) => one.offsetHeight)"
    tops, heights, drawn = {}, {}, {}
    for at, name in enumerate(SHEET_STEPS):
        if name is None:
            queue["inFlight"], held["onItsWay"] = [], {}
        else:
            rung, state, stage = STEPS[name]
            queue["inFlight"], held["onItsWay"] = [_card(3, rung, state, stage)], {"3": numbers}
        streams[-1].send(json.dumps({"type": "TunnelProgressed", "id": f"1-{at + 1}", "data": {}}))
        page.wait_for_timeout(2600)  # past the figures' spacing, and the read
        tops[f"{at} {name}"] = round(button.bounding_box()["y"])
        heights[f"{at} {name}"] = page.evaluate(lines)
        drawn[f"{at} {name}"] = page.evaluate(parts)
    assert len({tuple(all_) for all_ in heights.values()}) == 1, heights
    assert max(tops.values()) - min(tops.values()) <= 1, (tops, drawn)


def test_the_identification_of_a_sheet_comes_in_below_what_is_read(app_server: AppServer, signed_in_page: Page) -> None:
    """The engine settles who the show is while its sheet is open: neither the facts nor a button moves.

    The block « Identification » came in above « Informations » and the actions, and the sheet jumped 245 px under a
    reader who touched nothing.
    """
    from playwright.sync_api import expect  # noqa: PLC0415 — absent from the jobs that run no browser

    page, streams = signed_in_page, []
    decisions: dict[str, Any] = {"pending": [], "settled": []}
    decided = {
        **{"id": 7, "folder": "Kestrel", "title": "Kestrel", "kind": "show", "mediaId": None, "state": "resolved"},
        **{"settledBy": "engine", "at": SINCE, "candidates": []},
        "choice": {"provider": "tvdb", "id": 9001, "title": "Kestrel", "via": "pick"},
    }
    _answer(
        page,
        {
            "/decisions/": decisions,
            "/media/tvdb/9001": {
                **{"title": "Kestrel", "kind": "show", "ids": IDS, "year": 2022, "owned": True, "runtime": 35},
                **{"rating": None, "genres": [], "directors": [], "creators": ["Jane Maker"], "status": None},
                **{"trailer": None, "poster": None, "episodes": {}, "seasons": [], "lacks": [], "owed": []},
                "overview": "A kitchen, and all that keeps it apart. " * 9,
                "cast": [{"name": f"Actor {one}", "character": f"Role {one}"} for one in range(8)],
            },
        },
    )

    def stream(socket: WebSocketRoute) -> None:
        streams.append(socket)
        socket.send(json.dumps({"type": "ws.hello", "data": {}}))

    page.context.route_web_socket("**/api/v1/events*", stream)
    page.goto(f"{app_server.origin}/media/tvdb/9001?kind=show")
    button = page.locator("[data-part='sheet/actions'] button[data-del]")
    expect(button).to_be_visible()
    expect(page.locator("[data-part='decision/none']")).to_be_attached()
    page.wait_for_timeout(1500)  # the screen has landed
    button.evaluate("(one) => one.scrollIntoView({ block: 'center' })")
    places = """() => [...document.querySelectorAll("[data-part='sheet/actions'] button, [data-part='key-value']")]
        .filter((one) => one.closest("[data-part^='decision']") === null)
        .map((one) => Math.round(one.getBoundingClientRect().y))"""
    before = page.evaluate(places)
    decisions["settled"] = [decided]
    streams[-1].send(json.dumps({"type": "DecisionsChanged", "id": "1-1", "data": {}}))
    expect(page.locator("[data-part=decision]")).to_be_attached()
    page.wait_for_timeout(500)
    assert page.evaluate(places) == before


def _playback(at: int, **said: object) -> dict[str, Any]:
    """One playback of an invented film, by an invented person.

    Args:
        at: What tells it apart.
        said: What it says beside.

    Returns:
        The playback.
    """
    return {
        "playId": f"p{at}",
        "person": {"id": at, "name": f"Person {at}", "avatar": None, "circle": "home", "me": False},
        "device": {"id": at, "name": f"Screen {at}", "kind": "television"},
        "played": {"kind": "movie", "title": f"Kestrel {at}", "year": 2022, "poster": None},
        **{"state": "playing", "positionMs": 60_000, "positionAt": time.time(), "durationMs": 6_000_000},
        **{"startedAt": SINCE, "atHome": True, "delivery": "direct", "kbps": 8000},
        **{"commandable": False, "stoppable": False},
        **said,
    }


def test_the_rows_of_what_plays_hold_still(app_server: AppServer, signed_in_page: Page) -> None:
    """A pause, a wait and a newcomer move no row already drawn, and the account filter opens from the history."""
    from playwright.sync_api import expect  # noqa: PLC0415 — absent from the jobs that run no browser

    page, streams = signed_in_page, []
    now: dict[str, Any] = {"plex": "heard", "heardAt": SINCE, "playbacks": [_playback(1), _playback(2)]}
    people = [_playback(at)["person"] for at in (1, 2)]
    _answer(
        page,
        {
            "/playback/now": now,
            "/playback/viewings": {"total": 0, "viewings": []},
            "/playback/viewings/choices": {"people": people, "devices": [], "since": SINCE},
        },
    )

    def stream(socket: WebSocketRoute) -> None:
        streams.append(socket)
        socket.send(json.dumps({"type": "ws.hello", "data": {}}))

    page.context.route_web_socket("**/api/v1/events*", stream)
    page.goto(f"{app_server.origin}/playback")
    rows = page.locator("[data-play]")
    expect(rows).to_have_count(2)
    # ON A DESKTOP THE DETAIL STANDS BESIDE THE LIST, its first row open; a phone draws the list alone.
    size = page.viewport_size
    assert size is not None
    expect(page.locator("[data-part='playback/detail']")).to_have_count(1 if size["width"] >= 1440 else 0)
    boxes = """() => [...document.querySelectorAll("[data-play]")].map((one) => {
        const box = one.getBoundingClientRect();
        return [one.dataset.play, Math.round(box.top), Math.round(box.height)];
    })"""
    before = page.evaluate(boxes)
    steps = (
        [_playback(1, state="paused"), _playback(2)],
        [_playback(1, state="buffering"), _playback(2, positionMs=3_000_000)],
        # THE SERVER LISTS THE NEWCOMER FIRST; it is drawn last.
        [_playback(3), _playback(1), _playback(2, state="paused")],
    )
    for at, playbacks in enumerate(steps):
        now["playbacks"] = playbacks
        streams[-1].send(json.dumps({"type": "PlaybackChanged", "id": f"1-{at + 1}", "data": {}}))
        page.wait_for_timeout(2600)  # past the figures' spacing, and the read
        assert page.evaluate(boxes)[:2] == before, at
    expect(rows).to_have_count(3)
    page.get_by_role("tab", name="Historique").or_(page.get_by_role("tab", name="History")).click()
    page.locator("[data-playback-filter=person]").click()
    expect(page.get_by_role("radio")).to_have_count(3)


def test_a_cut_link_freezes_the_bars_of_what_plays(app_server: AppServer, signed_in_page: Page) -> None:
    """A bar that went on would claim a place nobody reports; one that went back would unsay what was read."""
    from playwright.sync_api import expect  # noqa: PLC0415 — absent from the jobs that run no browser

    page = signed_in_page
    _answer(page, {"/playback/now": {"plex": "heard", "heardAt": SINCE, "playbacks": [_playback(1)]}})
    page.goto(f"{app_server.origin}/playback")
    bar = page.locator("[data-play] progress")
    expect(bar).to_have_count(1)
    expect(page.locator("[data-part='shell/connection-mark'][data-connection=connected]")).to_be_attached()
    place = "() => document.querySelector('[data-play] progress').value"
    page.wait_for_timeout(3000)
    played = page.evaluate(place)
    assert played > 61_000, played
    # THE BROWSER SAYS IT HAS NO NETWORK, and the app lets its stream go itself: no socket stub, no handler that
    # closes one, which left a sync call waiting for ever on a page that had closed.
    page.context.set_offline(True)
    try:
        expect(page.locator("[data-part='shell/connection-notice']")).to_be_visible()
        frozen = page.evaluate(place)
        assert frozen >= played, (played, frozen)
        page.wait_for_timeout(3000)
        assert page.evaluate(place) == frozen
    finally:
        page.context.set_offline(False)


@pytest.mark.parametrize("step", [0, -15], ids=["at rest", "during a scroll"])
def test_a_synopsis_that_grows_above_moves_nothing_read(app_server: AppServer, signed_in_page: Page, step: int) -> None:
    """One hand holds the place: a second one, for the acts alone, gave the move back on a desktop."""
    from playwright.sync_api import expect  # noqa: PLC0415 — absent from the jobs that run no browser

    page = signed_in_page
    sentence = "A kitchen, and all that keeps it apart. "
    medium: dict[str, Any] = {
        **{"title": "Kestrel", "kind": "show", "ids": IDS, "year": 2022, "owned": True, "runtime": 35},
        **{"rating": None, "genres": [], "directors": [], "creators": ["Jane Maker"], "status": None},
        **{"trailer": None, "poster": None, "episodes": {}, "seasons": [], "lacks": [], "owed": []},
        "overview": sentence * 60,
        "cast": [{"name": f"Actor {one}", "character": f"Role {one}"} for one in range(60)],
    }
    held: dict[str, Any] = {
        **{"seasons": [], "owned": {}, "aired": {}, "tally": {"aired": 0, "owned": 0}, "heldAired": {}},
        **{"offCatalogue": {}, "missing": {}, "onItsWay": {}},
    }
    _answer(page, {"/media/tvdb/9001": medium, "/seasons": held})
    page.clock.install()
    page.goto(f"{app_server.origin}/media/tvdb/9001?kind=show")
    act = page.locator("[data-part='sheet/actions'] button[data-del]")
    expect(act).to_be_visible()
    page.wait_for_timeout(1500)  # the screen has landed
    # THE SYNOPSIS STARTS ABOVE THE SCREEN, and an act is on it: what is read on a phone, beside it on a desktop.
    size = page.viewport_size
    assert size is not None
    is_phone = size["width"] < 768  # noqa: PLR2004 — where the desktop's frame starts
    read = act if is_phone else page.get_by_text("Jane Maker")
    read.evaluate(
        """(one, top) => {
          one.closest("[data-part='viewport']").scrollTop += one.getBoundingClientRect().top - top;
        }""",
        500 if is_phone else 300,
    )
    page.wait_for_timeout(400)
    before = read.bounding_box()
    assert before is not None

    medium["overview"] = sentence * 90
    page.evaluate(SEEN, "hidden")
    page.clock.fast_forward("02:00")
    page.mouse.move(size["width"] / 2, 400)
    page.evaluate(SEEN, "visible")
    steps = 12
    for _ in range(steps):
        if step:
            page.mouse.wheel(0, step)
        page.wait_for_timeout(40)
    page.wait_for_timeout(800)
    after = read.bounding_box()
    assert after is not None
    assert page.content().count(sentence.strip()) == 90  # noqa: PLR2004 — the longer synopsis is drawn
    assert abs(after["y"] - before["y"] + step * steps) <= 1

    # A STEP OF THE WHEEL NOT ANNOUNCED YET when the synopsis grows once more: the second hand took it back.
    moved = read.evaluate(
        """async (one, sentence) => {
          const from = one.getBoundingClientRect().top;
          const said = [...document.querySelectorAll("p")].find((text) => text.textContent.startsWith(sentence));
          one.closest("[data-part='viewport']").scrollTop -= 30;
          said.textContent += said.textContent;
          await new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)));
          return one.getBoundingClientRect().top - from;
        }""",
        sentence.strip(),
    )
    assert abs(moved - 30) <= 1


def test_a_season_that_leaves_above_moves_no_act_of_the_sheet(app_server: AppServer, signed_in_page: Page) -> None:
    """The episodes of a closed season are not read: they stand, unseen, over the acts, and never move."""
    from playwright.sync_api import expect  # noqa: PLC0415 — absent from the jobs that run no browser

    page, numbers = signed_in_page, list(range(1, 11))
    size = page.viewport_size
    if size is None or size["width"] >= 768:  # noqa: PLR2004 — where the desktop's frame starts
        pytest.skip("on a desktop the acts stand beside the seasons, and the column of the seasons is the one held")
    seasons = [{"number": one, "episodes": 10, "airDate": "2021-01-01", "offCatalogue": []} for one in (1, 2, 3)]
    medium: dict[str, Any] = {
        **{"title": "Kestrel", "kind": "show", "ids": IDS, "year": 2022, "owned": True, "runtime": 35},
        **{"rating": None, "genres": [], "directors": [], "creators": ["Jane Maker"], "status": None},
        **{"trailer": None, "poster": None, "seasons": seasons, "lacks": [], "owed": []},
        **{"overview": "A kitchen. ", "cast": []},
        "episodes": {
            season: [{"number": one, "title": f"Part {one}", "airDate": "2021-01-01"} for one in numbers]
            for season in "123"
        },
    }
    held: dict[str, Any] = {
        **{"seasons": seasons, "owned": dict.fromkeys("123", numbers), "aired": dict.fromkeys("123", 10)},
        **{"tally": {"aired": 30, "owned": 30}, "heldAired": dict.fromkeys("123", 10)},
        **{"offCatalogue": {}, "missing": {}, "onItsWay": {}},
    }
    _answer(page, {"/media/tvdb/9001": medium, "/seasons": held})
    page.clock.install()
    page.goto(f"{app_server.origin}/media/tvdb/9001?kind=show")
    expect(page.locator("[data-part=season]")).to_have_count(3)
    for line in page.locator("[data-part=season]").all():
        if line.get_attribute("open") is not None:
            line.locator("summary").first.click()
    page.wait_for_timeout(1500)  # the screen has landed
    assert page.locator("details:not([open]) [data-part='episode/row']").count() > 0
    act = page.locator("[data-part='sheet/actions'] button[data-del]")
    line = page.locator("[data-part=season] > summary").last
    line.evaluate(
        """(one) => {
          const view = one.closest("[data-part='viewport']");
          view.scrollTop += one.getBoundingClientRect().bottom - view.getBoundingClientRect().top;
        }"""
    )
    page.wait_for_timeout(400)
    expect(act).to_be_in_viewport()
    before = act.bounding_box()
    assert before is not None

    del seasons[0]
    page.evaluate(SEEN, "hidden")
    page.clock.fast_forward("02:00")
    page.evaluate(SEEN, "visible")
    expect(page.locator("[data-part=season]")).to_have_count(2)
    page.wait_for_timeout(600)
    after = act.bounding_box()
    assert after is not None
    assert abs(after["y"] - before["y"]) <= 1
