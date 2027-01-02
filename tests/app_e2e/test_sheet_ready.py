"""A sheet opens on its final picture (operator, 2026-12-30: « une autre image remplaçait le poster »).

The built application against the lane's server, whose answers are given a poster and a wide picture. What is
recorded is what the sheet's banner draws at every frame from the tap on, at a phone's width and at a desktop's.
"""

from __future__ import annotations

import json
import struct
import zlib
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from tests.app_e2e.conftest import PAGE_TIMEOUT_MS, AppServer

if TYPE_CHECKING:
    from playwright.sync_api import Browser, BrowserContext, Page

pytestmark = pytest.mark.app_e2e

#: Two pictures put beside the bundles, which the browser may keep. NO REQUEST IS INTERCEPTED: a browser whose
#: requests are keeps no picture, and a poster the list already drew would be asked again.
POSTER, WIDE, MISSING = "/vite/lane-poster.png", "/vite/lane-wide.png", "/vite/lane-wide-missing.png"
#: What leads to the film's sheet, on the surface in view.
LINK = "[data-mediasheet='Heat']:not([inert] *)"
#: Where a sheet is opened from.
LISTS = ("library", "follows", "search")

#: What the follows' list holds.
FOLLOW = {
    **{"title": "Heat", "kind": "movie", "ids": {"tmdb": 949}, "year": 1995, "poster": None, "status": "acquiring"},
    **{"addedAt": 1_767_090_000, "searches": 1, "requesters": [{"id": "a", "name": "Camille", "via": "follow"}]},
}

#: Gives every medium of an answer the two pictures, notes the sheet's reads, holds them back when ``window.slow``, and
#: records the banner at every frame once ``window.opening``.
RECORDER = """
    window.frames_ = [];
    window.asked = [];
    const real = window.fetch;
    const illustrated = (value) => {
      if (Array.isArray(value)) return value.map(illustrated);
      if (value === null || typeof value !== "object") return value;
      const drawn = Object.fromEntries(Object.entries(value).map(([name, one]) => [name, illustrated(one)]));
      return { ...drawn, ...("poster" in value ? { poster: POSTER } : {}), ...("hero" in value ? { hero: WIDE } : {}) };
    };
    window.fetch = async (...asked) => {
      const address = String(asked[0].url ?? asked[0]);
      const path = address.split("?")[0];
      const [sheet, follows] = [path.endsWith("/media/tmdb/949"), path.endsWith("/acquisition/followed")];
      if (sheet) window.asked.push(address);
      const answer = await real(...asked);
      if (sheet && window.slow) await new Promise((done) => setTimeout(done, 2000));
      if (!sheet && !follows && !/\\/library\\/items|\\/acquisition\\/search/.test(path)) return answer;
      const body = follows ? [FOLLOW] : await answer.json();
      return new Response(JSON.stringify(illustrated(body)), { status: answer.status, headers: answer.headers });
    };
    const record = () => {
      const band = window.opening && document.querySelector("[data-part='hero/background']");
      if (band) window.frames_.push({
        at: performance.now(),
        height: Math.round(band.getBoundingClientRect().height),
        title: Math.round(document.querySelector("[data-part='hero/title']").offsetTop),
        pictures: [...band.querySelectorAll("img")].map((one) => ({
          name: one.src.includes("wide") ? "wide" : "poster",
          here: one.complete && one.naturalWidth > 0,
          opacity: Number(getComputedStyle(one.closest("[data-part='hero/wide']") ?? one).opacity),
        })),
      });
      requestAnimationFrame(record);
    };
    requestAnimationFrame(record);
"""


def _png(shade: tuple[int, int, int], width: int, height: int) -> bytes:
    """A picture whose bands grow lighter downwards.

    Args:
        shade: The colour of its top.
        width: Its width.
        height: Its height.

    Returns:
        The file.
    """

    def chunk(name: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + name + body + struct.pack(">I", zlib.crc32(name + body))

    rows = b"".join(
        b"\x00" + bytes(min(255, one + 12 * (line * 10 // height)) for one in shade) * width for line in range(height)
    )
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b"")


@pytest.fixture(autouse=True)
def _pictures(published_client: Path) -> None:
    """Put the two pictures where the server serves files.

    Args:
        published_client: The served folder.
    """
    (published_client / POSTER.lstrip("/")).write_bytes(_png((150, 40, 40), 500, 750))
    (published_client / WIDE.lstrip("/")).write_bytes(_png((30, 90, 120), 1280, 720))


@pytest.fixture(params=[390, 1440])
def width(request: pytest.FixtureRequest) -> int:
    """The page's width.

    Args:
        request: The fixture request.

    Returns:
        A phone's, then a desktop's.
    """
    asked: int = request.param
    return asked


@pytest.fixture
def context(browser: Browser, width: int) -> Iterator[BrowserContext]:
    """A context at that width.

    Args:
        browser: The browser.
        width: The page's width.

    Yields:
        The context.
    """
    opened = browser.new_context(
        locale="fr-FR",
        viewport={"width": width, "height": 844},
        service_workers="block",
    )
    opened.set_default_timeout(PAGE_TIMEOUT_MS)
    yield opened
    opened.close()


def _open_list(page: Page, origin: str, where: str, *, wide: str = WIDE) -> None:
    """Open a list holding the film.

    Args:
        page: The page.
        origin: The server's origin.
        where: Which list.
        wide: The wide picture its sheet is given.
    """
    from playwright.sync_api import expect  # noqa: PLC0415 — absent from the jobs that run no browser

    drawn = {"POSTER": POSTER, "WIDE": wide, "FOLLOW": FOLLOW}
    page.add_init_script("".join(f"const {name} = {json.dumps(value)};" for name, value in drawn.items()) + RECORDER)
    page.goto(origin + {"library": "/media", "follows": "/acquisition?tab=follows", "search": "/add"}[where])
    if where == "search":
        page.locator("[data-part=screen] input").first.fill("Heat")
        page.locator("[data-part=screen] input").first.press("Enter")
    expect(page.locator(LINK).first).to_be_visible()
    # THE ROW IS THERE BEFORE ITS POSTER: what the sheet draws first is the picture the list has already drawn.
    page.wait_for_function(
        "(poster) => [...document.images].some((one) => one.src.endsWith(poster) && one.complete && one.naturalWidth)",
        arg=POSTER,
    )


def _asked(page: Page) -> list[str]:
    """What was asked of the film's sheet since the page was loaded.

    Args:
        page: The page.

    Returns:
        The addresses, in order.
    """
    asked: list[str] = page.evaluate("window.asked")
    return asked


def _tap(page: Page, *, slow: bool) -> list[dict[str, Any]]:
    """Open the film's sheet and record its banner until it stands still.

    Args:
        page: The page, on a list.
        slow: Whether the sheet's answer takes two seconds more.

    Returns:
        Every frame of the banner.
    """
    page.evaluate("(slow) => { window.slow = slow; window.opening = true; }", slow)
    page.locator(LINK).first.click()
    page.wait_for_timeout(3800 if slow else 1500)
    frames: list[dict[str, Any]] = page.evaluate("window.frames_")
    assert frames
    return frames


def _covered(frame: dict[str, Any]) -> bool:
    """Whether a picture covers the banner whole.

    Args:
        frame: One frame.

    Returns:
        True when one is here and opaque.
    """
    return any(one["here"] and one["opacity"] == 1 for one in frame["pictures"])


@pytest.mark.parametrize("where", LISTS)
def test_read_ahead_the_sheet_draws_one_picture_ever(app_server: AppServer, signed_in_page: Page, where: str) -> None:
    """The list was looked at for a moment: the wide picture stands from the first frame, and no disk was opened."""
    page = signed_in_page
    _open_list(page, app_server.origin, where)
    page.wait_for_timeout(2000)  # the page is still, then idle; the sheet, then its picture
    ahead = "/api/v1/media/tmdb/949?kind=movie&ahead=true"
    assert _asked(page) == [ahead]

    frames = _tap(page, slow=False)

    assert {one["name"] for frame in frames for one in frame["pictures"]} == {"wide"}
    assert all(_covered(frame) for frame in frames)
    assert len({(frame["height"], frame["title"]) for frame in frames}) == 1
    assert _asked(page) == [ahead, "/api/v1/media/tmdb/949?kind=movie"], "opened, it is asked once, for its folder"


@pytest.mark.parametrize("where", LISTS)
def test_not_ready_the_poster_stays_until_the_wide_picture_covers_it(
    app_server: AppServer, signed_in_page: Page, where: str
) -> None:
    """A connection that saves data reads nothing ahead; the sheet takes two seconds and never shows an empty band."""
    page = signed_in_page
    page.add_init_script("Object.defineProperty(navigator, 'connection', { value: { saveData: true } })")
    _open_list(page, app_server.origin, where)
    page.wait_for_timeout(1000)
    assert _asked(page) == []

    frames = _tap(page, slow=True)

    assert [one["name"] for one in frames[0]["pictures"]] == ["poster"]
    assert all(_covered(frame) for frame in frames)
    assert len({(frame["height"], frame["title"]) for frame in frames}) == 1
    fade = [(frame["at"], one["opacity"]) for frame in frames for one in frame["pictures"] if one["name"] == "wide"]
    risen = [opacity for _, opacity in fade]
    assert risen == sorted(risen)
    assert risen[-1] == 1
    under = [at for at, opacity in fade if opacity < 1]
    assert 400 < under[-1] - under[0] < 800, "it takes 0.6 s"


def test_with_movement_refused_the_change_is_direct(app_server: AppServer, signed_in_page: Page) -> None:
    """The wide picture is laid whole over the poster."""
    signed_in_page.emulate_media(reduced_motion="reduce")
    signed_in_page.add_init_script("Object.defineProperty(navigator, 'connection', { value: { saveData: true } })")
    _open_list(signed_in_page, app_server.origin, "library")
    frames = _tap(signed_in_page, slow=True)
    drawn = [{one["name"]: one["opacity"] for one in frame["pictures"]} for frame in frames]
    assert (drawn[0], drawn[-1]) == ({"poster": 1}, {"poster": 1, "wide": 1})
    assert all(opacity == 1 for frame in drawn for opacity in frame.values())


def test_a_wide_picture_that_fails_leaves_the_poster(app_server: AppServer, signed_in_page: Page) -> None:
    """Its file cannot be loaded: nothing takes the poster's place."""
    _open_list(signed_in_page, app_server.origin, "library", wide=MISSING)
    frames = _tap(signed_in_page, slow=False)
    assert {one["name"] for frame in frames for one in frame["pictures"]} == {"poster"}
    assert all(_covered(frame) for frame in frames)
