"""R-dividers — one painted line between the menu's last visible entry and the appearance.

THE DEFECT, read on the pinned menu at 1024 × 768: no line between « Comptes » and « APPARENCE »,
while every other section has one and 1280 × 800 seemed to show it.

WHAT WAS MEASURED. The separator is the sibling rule `.grp + .grp` (`drawerGroup`). The appearance is
a `.grp`, but it sits OUTSIDE the navigation, after `<nav>` — so the sibling rule never reached it and
its top border was 0 at every width, the phone's included. The line seen at 1280 × 800 was not its
own: it was the top border of the next group INSIDE the navigation's scroll (the maquette's own group),
peeking above the navigation's cut at 544 px when the cut is at 565. At 1024 × 768 the cut falls at
533, on the end of the « Comptes » group, so nothing peeked and the line was gone.

AND THEN TWO LINES. Once the appearance drew its own, a navigation group whose border sat above the
cut while its heading and entries lay below it showed a second line, parallel to the first, with an
empty band between them: the maquette's group at 1280 × 800, and the product's « Configuration » at a
window about 660 px tall (a 1366 × 768 laptop under its browser's bars). A computed style cannot see
that: each border is right on its own. So this rule reads what is PAINTED.

WHAT THIS RULE HOLDS:

1. every `.grp` of the menu after the first has the room for its line: a top border at least 1 px wide;
2. between the bottom of the last navigation entry seen whole and the top of the appearance's heading,
   exactly ONE horizontal line is painted — at 1024 × 768, 1280 × 800 and 1280 × 660 (the pinned
   menu, open), at every window height from 620 to 900 px at 1280 px wide, and at 390 px (the phone's
   drawer, open, at the top of its scroll and at its end);
3. the same single line after the navigation is scrolled down through each of its snap positions, a
   frame apart as a reader's scroll goes, then sent back to its top in ONE frame (a scrollbar drag, a
   Tab wrapping onto the first entry) — at 1280 × 560 and 1280 × 540, where the scroll's end takes a
   group's first entry wholly above the top. An observer alone reads « above the top » and « below the
   cut » as the same ratio 0, so a jump from one to the other crossed no threshold, and the group kept
   the line it had above the top: two lines again.

A LINE IS PAINTED when an element of the drawer draws a top or bottom border at least 1 px wide in a
colour that is not transparent (read through a canvas, never parsed), and the point in the middle of
that border hits the element itself — so a border clipped by the navigation's cut, or covered by
something drawn over it, is not counted.
"""

import asyncio
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from common import Journal, browser_channel, chrome_launch_args, open_desktop, open_page, read_at
from playwright.async_api import async_playwright

PHONE_VIEWPORT = {"width": 390, "height": 844}
DESKTOPS = ((1024, 768), (1280, 800), (1280, 660))
# The heights swept at 1280 px wide, and how long a resize is let settle (the drawer's observers
# report asynchronously, on the frame after the layout moves).
SWEEP_WIDTH = 1280
SWEEP_HEIGHTS = range(620, 901, 10)
SETTLE_MS = 200
# The windows where the scroll's end takes a group's first entry wholly above the navigation's top, and
# how long each snap position is held on the way down (several frames: a scroll the reader drives).
JUMPS = ((1280, 560), (1280, 540))
STEP_MS = 250

# Down through every snap position in turn — each group's start, under the navigation's scroll padding —
# then the end of the scroll.
STEP_DOWN = """async (step) => {
  const nav = document.querySelector('#drawer nav');
  const base = nav.getBoundingClientRect().top + nav.clientTop;
  const padding = parseFloat(getComputedStyle(nav).scrollPaddingTop) || 0;
  const stops = [...nav.querySelectorAll(':scope > .grp')].map(
    (group) => group.getBoundingClientRect().top - base + nav.scrollTop - padding);
  for (const top of [...stops, nav.scrollHeight]) {
    nav.scrollTop = top;
    await new Promise((resolve) => setTimeout(resolve, step));
  }
  return nav.scrollTop;
}"""
TO_TOP = "()=>{document.querySelector('#drawer nav').scrollTop = 0}"

# Every group of the menu, in document order, with its heading and the width of its top border.
READ_GROUPS = """() => [...document.querySelectorAll('#drawer .grp')].map((group) => ({
  title: group.querySelector('.sect')?.textContent.trim() ?? null,
  width: parseFloat(getComputedStyle(group).borderTopWidth),
}))"""

# The horizontal lines painted between the last navigation entry seen whole and the appearance's
# heading. A colour's alpha is recovered by drawing it over white and over black.
READ_PAINTED = """() => {
  const canvas = document.createElement('canvas');
  canvas.width = canvas.height = 1;
  const context = canvas.getContext('2d', { willReadFrequently: true });
  const over = (color, background) => {
    context.fillStyle = background;
    context.fillRect(0, 0, 1, 1);
    context.fillStyle = color;
    context.fillRect(0, 0, 1, 1);
    return context.getImageData(0, 0, 1, 1).data[0];
  };
  const alpha = (color) => 1 - (over(color, '#fff') - over(color, '#000')) / 255;
  const drawer = document.querySelector('#drawer');
  const nav = drawer.querySelector('nav');
  const cut = nav.getBoundingClientRect();
  const whole = [...nav.querySelectorAll('a, button')].filter((entry) => {
    const box = entry.getBoundingClientRect();
    return box.height > 0 && box.top >= cut.top - 0.5 && box.bottom <= cut.bottom + 0.5;
  });
  const heading = [...drawer.querySelectorAll('.grp')].find((group) => !nav.contains(group))?.querySelector('.sect');
  if (!whole.length || !heading) return { found: false };
  const from = whole[whole.length - 1].getBoundingClientRect().bottom;
  const to = heading.getBoundingClientRect().top;
  const lines = [];
  for (const element of drawer.querySelectorAll('*')) {
    const style = getComputedStyle(element);
    const box = element.getBoundingClientRect();
    if (box.width < 1) continue;
    for (const [width, color, y] of [
      [parseFloat(style.borderTopWidth), style.borderTopColor, box.top],
      [parseFloat(style.borderBottomWidth), style.borderBottomColor, box.bottom - parseFloat(style.borderBottomWidth)],
    ]) {
      if (width < 1 || alpha(color) < 0.01) continue;
      const middle = y + width / 2;
      if (middle <= from || middle >= to) continue;
      if (document.elementFromPoint(box.left + box.width / 2, middle) !== element) continue;
      lines.push({ y: Math.round(y * 10) / 10, of: element.querySelector('.sect')?.textContent.trim() ?? element.tagName });
    }
  }
  return { found: true, from: Math.round(from), to: Math.round(to), lines };
}"""


def one_line(painted):
    """Says whether exactly one line is painted between the last whole entry and the appearance.

    Args:
        painted: The reading of `READ_PAINTED`.

    Returns:
        True when the reading found its two ends and exactly one line between them.
    """
    return painted["found"] and len(painted["lines"]) == 1


async def main():
    """Reads the menu's separators on the desktops, through a sweep of heights, and on the phone.

    Returns:
        Nothing; the journal exits non-zero on any violation.
    """
    journal = Journal("R-dividers — one painted line between the menu's last visible entry and the appearance")
    errors = []
    async with async_playwright() as p:
        browser = await p.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        for width, height in DESKTOPS:
            context, page = await open_desktop(browser, width, height)
            page.on("pageerror", lambda error: errors.append(str(error)))
            groups = await page.evaluate(READ_GROUPS)
            journal.check(
                f"1: {width} × {height}, pinned menu: every group after the first has the room for its line",
                len(groups) > 1 and all(group["width"] >= 1 for group in groups[1:]),
                str(groups),
            )
            painted = await page.evaluate(READ_PAINTED)
            journal.check(
                f"2: {width} × {height}, pinned menu: one line between the last whole entry and the appearance",
                one_line(painted),
                str(painted),
            )
            await context.close()

        context, page = await open_desktop(browser, SWEEP_WIDTH, SWEEP_HEIGHTS[0])
        page.on("pageerror", lambda error: errors.append(str(error)))
        doubled = {}
        for height in SWEEP_HEIGHTS:
            await page.set_viewport_size({"width": SWEEP_WIDTH, "height": height})
            await page.wait_for_timeout(SETTLE_MS)
            painted = await page.evaluate(READ_PAINTED)
            if not one_line(painted):
                doubled[height] = painted.get("lines")
        journal.check(
            f"2: {SWEEP_WIDTH} px wide, heights {SWEEP_HEIGHTS[0]}–{SWEEP_HEIGHTS[-1]}: one line at every height",
            not doubled,
            str(dict(list(doubled.items())[:6])),
        )
        await context.close()

        for width, height in JUMPS:
            context, page = await open_desktop(browser, width, height)
            page.on("pageerror", lambda error: errors.append(str(error)))
            end = await page.evaluate(STEP_DOWN, STEP_MS)
            await page.evaluate(TO_TOP)
            await page.wait_for_timeout(SETTLE_MS * 3)
            painted = await page.evaluate(READ_PAINTED)
            journal.check(
                f"3: {width} × {height}, down through every snap position to {end} px, then back to the top in "
                "one frame: one line between the last whole entry and the appearance",
                one_line(painted),
                str(painted),
            )
            await context.close()

        context, page = await open_page(browser, viewport=PHONE_VIEWPORT, is_mobile=True, has_touch=True)
        page.on("pageerror", lambda error: errors.append(str(error)))
        groups = await read_at(page, "drawer-navigation", READ_GROUPS)
        journal.check(
            "1: 390 px, the drawer: every group after the first has the room for its line",
            len(groups) > 1 and all(group["width"] >= 1 for group in groups[1:]),
            str(groups),
        )
        painted = await page.evaluate(READ_PAINTED)
        journal.check(
            "2: 390 px, the drawer at the top of its scroll: one line between the last whole entry and the appearance",
            one_line(painted),
            str(painted),
        )
        await page.evaluate("()=>{const nav=document.querySelector('#drawer nav');nav.scrollTop=nav.scrollHeight}")
        await page.wait_for_timeout(SETTLE_MS * 2)
        painted = await page.evaluate(READ_PAINTED)
        journal.check(
            "2: 390 px, the drawer at the end of its scroll: one line between the last whole entry and the appearance",
            one_line(painted),
            str(painted),
        )
        await context.close()
        await browser.close()
    journal.summary(errors)


asyncio.run(main())
