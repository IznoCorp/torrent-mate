"""R-dividers — one painted line above the appearance, and a line above every heading seen.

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

4. no heading of the navigation seen whole goes without its group's line: wherever a group's heading
   is seen whole, its top border is painted — unless that border lies above the navigation's top,
   where nothing above it is left to separate. A group whose line followed its first entry instead
   left its heading, shown on the cut with its entries under it, with no line above it: at 1280 × 560,
   after the jump back to the top, « SYSTÈME » read as the end of « Découvrir », the two groups
   merged. So point 2's single line is counted from the last entry, or heading, seen whole.

A HEADING IS SEEN WHOLE when the INK of its text lies within the navigation's visible area, its padding
box: from the top of its tallest glyph to the bottom of its lowest, measured on the heading's own font
through a canvas and placed on the heading's baseline. Not the box of the text (a range over it): that
is the line box, leading included, and a cut through the leading under the capitals left a heading
read whole — « CONFIGURATION » at 1280 × 680–682, « MAQUETTE » at 1280 × 816–818 — out of this point,
with no line above it. A heading whose capitals the cut slices is not seen whole.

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
# Every 10 px, and every 2 px where the cut runs through a heading: « Configuration » about 672–684 px,
# the maquette's group about 808–820 px.
SWEEP_HEIGHTS = sorted({*range(620, 901, 10), *range(668, 691, 2), *range(804, 827, 2)})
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

# The horizontal lines painted between the last navigation entry, or heading, seen whole and the
# appearance's heading; and the headings seen whole whose line is not painted. A colour's alpha is
# recovered by drawing it over white and over black.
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
  // The navigation's headings whose text is seen whole, in its visible area (its padding box).
  const visibleTop = cut.top + nav.clientTop;
  const visibleBottom = visibleTop + nav.clientHeight;
  // The ink of a heading's text: its glyphs' extent on the font's metrics, placed on the baseline — the
  // content box's bottom, less the half-leading and the font's descent.
  const ink = (element) => {
    const style = getComputedStyle(element);
    const box = element.getBoundingClientRect();
    const bottom = box.bottom - parseFloat(style.paddingBottom) - parseFloat(style.borderBottomWidth);
    context.font = `${style.fontStyle} ${style.fontWeight} ${style.fontSize} ${style.fontFamily}`;
    const words = element.textContent.trim();
    const metrics = context.measureText(style.textTransform === 'uppercase' ? words.toUpperCase() : words);
    const content = metrics.fontBoundingBoxAscent + metrics.fontBoundingBoxDescent;
    const line = style.lineHeight === 'normal' ? content : parseFloat(style.lineHeight);
    const baseline = bottom - (line - content) / 2 - metrics.fontBoundingBoxDescent;
    return {
      top: baseline - metrics.actualBoundingBoxAscent,
      bottom: baseline + metrics.actualBoundingBoxDescent,
      height: metrics.actualBoundingBoxAscent + metrics.actualBoundingBoxDescent,
    };
  };
  const seen = [...nav.querySelectorAll(':scope > .grp')].flatMap((group, index) => {
    const title = group.querySelector(':scope > .sect');
    if (!title || !title.getClientRects().length) return [];
    const box = ink(title);
    return box.height > 0 && box.top >= visibleTop - 0.5 && box.bottom <= visibleBottom + 0.5
      ? [{ group, index, title: title.textContent.trim(), bottom: box.bottom }]
      : [];
  });
  const heading = [...drawer.querySelectorAll('.grp')].find((group) => !nav.contains(group))?.querySelector('.sect');
  if (!whole.length || !heading) return { found: false };
  const from = Math.max(whole[whole.length - 1].getBoundingClientRect().bottom, ...seen.map((one) => one.bottom));
  const to = heading.getBoundingClientRect().top;
  // A heading seen whole without its line: its group, not the first, whose top border lies within the
  // visible area and is not painted there.
  const bare = seen.filter(({ group, index }) => {
    if (index === 0) return false;
    const style = getComputedStyle(group);
    const width = parseFloat(style.borderTopWidth);
    const box = group.getBoundingClientRect();
    const middle = box.top + width / 2;
    if (middle < visibleTop) return false;
    return width < 1 || alpha(style.borderTopColor) < 0.01
      || document.elementFromPoint(box.left + box.width / 2, middle) !== group;
  }).map(({ title }) => title);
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
  return { found: true, from: Math.round(from), to: Math.round(to), lines, seen: seen.map(({ title }) => title), bare };
}"""


def one_line(painted):
    """Says whether exactly one line is painted between the last whole entry, or heading, and the appearance.

    Args:
        painted: The reading of `READ_PAINTED`.

    Returns:
        True when the reading found its two ends and exactly one line between them.
    """
    return painted["found"] and len(painted["lines"]) == 1


async def check_lines(journal, page, point, where):
    """Reads the painted lines and checks point 2 (or 3) and point 4 on them.

    Args:
        journal: The rule's journal.
        page: The page, the menu shown.
        point: The number of the single-line point this reading proves, 2 or 3.
        where: What the page shows, for the checks' names.
    """
    painted = await page.evaluate(READ_PAINTED)
    journal.check(
        f"{point}: {where}: one line between the last whole entry, or heading, and the appearance",
        one_line(painted),
        str(painted),
    )
    journal.check(
        f"4: {where}: every heading seen whole has its line",
        painted["found"] and not painted["bare"],
        str(painted),
    )


async def main():
    """Reads the menu's separators on the desktops, through a sweep of heights, after a jump, and on the phone.

    Returns:
        Nothing; the journal exits non-zero on any violation.
    """
    journal = Journal("R-dividers — one painted line above the appearance, and a line above every heading seen")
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
            await check_lines(journal, page, 2, f"{width} × {height}, pinned menu")
            await context.close()

        context, page = await open_desktop(browser, SWEEP_WIDTH, SWEEP_HEIGHTS[0])
        page.on("pageerror", lambda error: errors.append(str(error)))
        doubled = {}
        bare = {}
        for height in SWEEP_HEIGHTS:
            await page.set_viewport_size({"width": SWEEP_WIDTH, "height": height})
            await page.wait_for_timeout(SETTLE_MS)
            painted = await page.evaluate(READ_PAINTED)
            if not one_line(painted):
                doubled[height] = painted.get("lines")
            if not painted["found"] or painted["bare"]:
                bare[height] = painted.get("bare")
        sweep = f"{SWEEP_WIDTH} px wide, heights {SWEEP_HEIGHTS[0]}–{SWEEP_HEIGHTS[-1]} (every 2 px through the cut headings)"
        journal.check(f"2: {sweep}: one line at every height", not doubled, str(dict(list(doubled.items())[:6])))
        journal.check(
            f"4: {sweep}: every heading seen whole has its line at every height",
            not bare,
            str(dict(list(bare.items())[:6])),
        )
        await context.close()

        for width, height in JUMPS:
            context, page = await open_desktop(browser, width, height)
            page.on("pageerror", lambda error: errors.append(str(error)))
            end = await page.evaluate(STEP_DOWN, STEP_MS)
            await page.evaluate(TO_TOP)
            await page.wait_for_timeout(SETTLE_MS * 3)
            where = (
                f"{width} × {height}, down through every snap position to {end} px, then back to the top in one frame"
            )
            await check_lines(journal, page, 3, where)
            await context.close()

        context, page = await open_page(browser, viewport=PHONE_VIEWPORT, is_mobile=True, has_touch=True)
        page.on("pageerror", lambda error: errors.append(str(error)))
        groups = await read_at(page, "drawer-navigation", READ_GROUPS)
        journal.check(
            "1: 390 px, the drawer: every group after the first has the room for its line",
            len(groups) > 1 and all(group["width"] >= 1 for group in groups[1:]),
            str(groups),
        )
        await check_lines(journal, page, 2, "390 px, the drawer at the top of its scroll")
        await page.evaluate("()=>{const nav=document.querySelector('#drawer nav');nav.scrollTop=nav.scrollHeight}")
        await page.wait_for_timeout(SETTLE_MS * 2)
        await check_lines(journal, page, 2, "390 px, the drawer at the end of its scroll")
        await context.close()
        await browser.close()
    journal.summary(errors)


if __name__ == "__main__":
    asyncio.run(main())
