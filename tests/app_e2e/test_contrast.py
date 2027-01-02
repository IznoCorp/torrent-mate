"""Every page, sheet and panel in both themes: each word and each sign stands out from what is behind it.

WHAT IS MEASURED IS WHAT IS PAINTED. The ink is the one the browser computed, its opacities included; the ground is
read in a capture taken with the inks hidden, so a tint, a gradient or a picture counts for what it is.
"""

from __future__ import annotations

import base64
from typing import TYPE_CHECKING, Any, Final

import pytest

from tests.app_e2e.conftest import AppServer

if TYPE_CHECKING:
    from playwright.sync_api import Page

pytestmark = pytest.mark.app_e2e

#: Every page the owner opens, by address.
_PAGES: Final = (
    "/acquisition?tab=now",
    "/acquisition?tab=todo",
    "/acquisition?tab=follows",
    "/media",
    "/media?view=gallery",
    "/media/tmdb/949",
    "/media/tvdb/404040",
    "/releases/Heat",
    "/trackers",
    "/trackers?list=trackers",
    "/trackers?list=rwk",
    "/discover",
    "/playback",
    "/playback?watch=history",
    "/system",
    "/system?section=runs",
    "/system?section=disks",
    "/system?section=pipeline",
    "/system?section=schedulers",
    "/system?section=index",
    "/system?section=dependencies",
    "/system?section=services",
    "/maintenance",
    "/settings",
    "/settings/ranking",
    "/quality/global",
    "/account",
    "/accounts",
    "/accounts/new",
    "/accounts/roles/new",
    "/add",
    "/no-access",
    "/nowhere",
)

#: The pages whose panels are opened, one of each kind a page offers.
_WITH_PANELS: Final = (
    "/acquisition?tab=follows",
    "/acquisition?tab=todo",
    "/media",
    "/trackers",
    "/trackers?list=trackers",
    "/discover",
    "/playback?watch=history",
    "/maintenance",
    "/settings",
    "/account",
)

#: The words and the signs in sight: their ink as it is painted, their place, what they are. Left out: a control that
#: is off or waits for its answer, the brand's own mark, a picture's faint watermark.
_INKS: Final = r"""() => {
  const canvas = document.createElement("canvas").getContext("2d", { willReadFrequently: true });
  const painted = (colour) => {
    canvas.clearRect(0, 0, 1, 1); canvas.fillStyle = colour; canvas.fillRect(0, 0, 1, 1);
    const [red, green, blue, alpha] = canvas.getImageData(0, 0, 1, 1).data;
    return [red, green, blue, alpha / 255];
  };
  const seen = (one) => one.checkVisibility({ visibilityProperty: true, opacityProperty: true });
  const off = (one) => one.closest("[inert],script,style,:disabled,[aria-disabled=true],[aria-busy=true],"
    + "[data-act-taken],[data-gesture-held],[data-part='skip-link']");
  const faded = (one) => {
    let all = 1;
    for (let at = one; at; at = at.parentElement) all *= +getComputedStyle(at).opacity;
    return all;
  };
  const onTop = (one, box) => {
    const hit = document.elementFromPoint((box.left + box.right) / 2, (box.top + box.bottom) / 2);
    // A drawing that lets the finger through is judged by what carries it.
    let taker = one; while (taker && getComputedStyle(taker).pointerEvents === "none") taker = taker.parentElement;
    return hit && taker && (hit.contains(taker) || taker.contains(hit));
  };
  const named = (one) => one.closest("[data-part]")?.dataset.part ?? one.tagName.toLowerCase();
  const inks = [];
  const keep = (one, box, colour, need, sign) => {
    const ink = painted(colour); ink[3] *= faded(one);
    if (ink[3] > 0) inks.push({ ink, need, sign, box: [box.left, box.top, box.width, box.height], part: named(one) });
  };
  const words = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let word; (word = words.nextNode());) {
    const one = word.parentElement;
    if (!word.data.trim() || !seen(one) || off(one)) continue;
    const range = document.createRange(); range.selectNodeContents(word);
    const box = [...range.getClientRects()].find((line) => line.width > 2 && line.height > 2 && onTop(one, line));
    const style = getComputedStyle(one), size = parseFloat(style.fontSize);
    const large = size >= 24 || (size >= 18.66 && +style.fontWeight >= 700);
    if (box) keep(one, box, style.color, large ? 3 : 4.5, word.data.trim().slice(0, 40));
  }
  for (const sign of document.querySelectorAll("svg")) {
    const box = sign.getBoundingClientRect();
    if (!seen(sign) || off(sign) || box.width < 6 || !onTop(sign, box)) continue;
    if (["brand/mark", "shell/device", "card/poster-fallback"].includes(named(sign))) continue;
    const line = sign.querySelector("path,circle,line,polyline,rect") ?? sign, style = getComputedStyle(line);
    const colour = style.stroke !== "none" ? style.stroke : style.fill;
    if (colour !== "none" && box.width <= 60) keep(line, box, colour, 3, "a sign");
  }
  return inks;
}"""

#: The same page without its inks: what is behind them.
_WITHOUT_INK: Final = """*, *::before, *::after {
  color: transparent !important; -webkit-text-fill-color: transparent !important; caret-color: transparent !important;
  transition: none !important; animation: none !important;
}
svg * { stroke: transparent !important; fill: transparent !important; }"""

#: The inks that do not stand out, with what they reach. A word is judged on the weakest quarter of its ground, a sign
#: on the middle of it: a badge may cover its corner.
_WEAK: Final = r"""async ([capture, inks]) => {
  const picture = await createImageBitmap(await (await fetch("data:image/png;base64," + capture)).blob());
  const canvas = new OffscreenCanvas(picture.width, picture.height);
  const drawn = canvas.getContext("2d", { willReadFrequently: true }); drawn.drawImage(picture, 0, 0);
  const light = (colour) => {
    const [red, green, blue] = colour.map((value) => value / 255)
      .map((value) => value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4);
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue;
  };
  return inks.flatMap(({ ink, need, sign, box, part }) => {
    const [left, top, width, height] = box.map(Math.round);
    // What leaves the capture has no ground to read.
    const [x, y] = [Math.max(0, left), Math.max(0, top)];
    const [right, bottom] = [Math.min(picture.width, left + width), Math.min(picture.height, top + height)];
    const ground = drawn.getImageData(x, y, right - x, bottom - y).data;
    const ratios = [];
    for (let at = 0; at < ground.length; at += 4 * 7) {
      const under = [ground[at], ground[at + 1], ground[at + 2]];
      const over = under.map((value, channel) => ink[channel] * ink[3] + value * (1 - ink[3]));
      const [a, b] = [light(under), light(over)];
      ratios.push((Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05));
    }
    ratios.sort((a, b) => a - b);
    const ratio = ratios[Math.floor(ratios.length * (sign === "a sign" ? 0.5 : 0.25))];
    return ratio < need - 0.01 ? [`${part} « ${sign} » in ${ink.slice(0, 3)}: ${ratio.toFixed(2)} of ${need}`] : [];
  });
}"""

#: The controls that open a panel: the pills of a list, and the buttons of a page that lead to one.
_OPENERS: Final = (
    "[aria-haspopup=dialog], [data-more], [data-account], [data-maintact], [data-secret], "
    "[data-tracker-open], [data-trackers-selector], [data-obligation-selector], [data-discover-header], "
    "[data-playback-filter], [data-sort]"
)

#: Opens the nth kind of panel the page offers, and names it; an empty answer when it offers no more.
_OPEN_PANEL: Final = """([openers, nth]) => {
  const kinds = new Map();
  for (const one of document.querySelectorAll(openers)) {
    const kind = Object.keys(one.dataset).find((name) => name !== "part") ?? one.dataset.part ?? one.id;
    if (one.checkVisibility() && !one.closest("[inert]") && !kinds.has(kind)) kinds.set(kind, one);
  }
  const [kind, one] = [...kinds][nth] ?? [""];
  one?.scrollIntoView({ block: "center" });
  one?.click();
  return kind;
}"""

#: How many panels stand open: at the foot of a phone, beside the list on a desktop.
_PANELS_OPEN: Final = """() => [...document.querySelectorAll("#sheet, [role=dialog], [data-part='split/detail']")]
  .filter((one) => !one.inert && one.checkVisibility({ visibilityProperty: true })).length"""

#: Nothing slides nor fades any more; what turns for as long as a wait lasts is no movement to wait for.
_AT_REST: Final = """() => document.getAnimations().every((one) =>
  one.playState !== "running" || one.effect.getComputedTiming().endTime === Infinity)"""


def _weak(page: Page, judge: Page) -> dict[str, list[str]]:
    """Measure what is in sight, in both themes.

    Args:
        page: The page as it is drawn.
        judge: A blank page that reads the captures: the application's own policy forbids it there.

    Returns:
        The inks that do not stand out, by theme; a theme where all do is absent.
    """
    found: dict[str, list[str]] = {}
    for theme in ("dark", "light"):
        page.evaluate("(theme) => { document.documentElement.dataset.theme = theme; }", theme)
        # The inks fade in under their new theme: what is read is where they stop.
        page.evaluate("() => void document.body.offsetWidth")
        page.wait_for_function(_AT_REST)
        inks: list[dict[str, Any]] = page.evaluate(_INKS)
        assert inks, f"nothing was read at {page.url}: {page.locator('body').inner_text()[:200]!r}"
        # A sheet built by script: the application's policy refuses an inline one.
        page.evaluate(
            "(rules) => { const all = new CSSStyleSheet(); all.replaceSync(rules);"
            " document.adoptedStyleSheets = [all]; }",
            _WITHOUT_INK,
        )
        capture = base64.b64encode(page.screenshot()).decode()
        page.evaluate("() => { document.adoptedStyleSheets = []; }")
        if weak := judge.evaluate(_WEAK, [capture, inks]):
            found[theme] = sorted(set(weak))
    return found


def _settled(page: Page, address: str) -> None:
    """Open an address and wait for its drawing.

    Args:
        page: The page.
        address: The whole address.
    """
    page.goto(address)
    page.locator("#splash").wait_for(state="hidden")
    page.wait_for_load_state("networkidle")


@pytest.mark.parametrize("width", [390, 1440], ids=["phone", "desktop"])
def test_every_word_and_sign_stands_out_in_both_themes(app_server: AppServer, signed_in_page: Page, width: int) -> None:
    """4.5 for a word, 3 for a large one or a sign, on every page and every kind of panel."""
    page = signed_in_page
    # Tall: what is under the fold is measured too.
    page.set_viewport_size({"width": width, "height": 1800})
    page.emulate_media(reduced_motion="reduce")
    context = page.context.browser
    assert context is not None
    judge = context.new_page()
    weak: dict[str, dict[str, list[str]]] = {}
    try:
        for address in _PAGES:
            _settled(page, app_server.origin + address)
            if found := _weak(page, judge):
                weak[address] = found
        opened = 0
        for address in _WITH_PANELS:
            nth = 0
            while True:
                _settled(page, app_server.origin + address)
                kind = page.evaluate(_OPEN_PANEL, [_OPENERS, nth])
                if not kind:
                    break
                page.wait_for_load_state("networkidle")
                # The panel slides in: it is measured once at its place.
                page.wait_for_function(_AT_REST)
                opened += page.evaluate(_PANELS_OPEN)
                if found := _weak(page, judge):
                    weak[f"{address} > {kind}"] = found
                nth += 1
    finally:
        judge.close()

    assert weak == {}
    assert opened > 5, "the panels were not opened"
