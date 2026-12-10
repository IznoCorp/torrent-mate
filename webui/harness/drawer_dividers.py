"""R-dividers — every group of the menu after the first opens on its rule, the appearance included.

THE DEFECT, read on the pinned menu at 1024 × 768: no line between
« Comptes » and « APPARENCE », while every other section has one and 1280 × 800 seemed to show it.

WHAT WAS MEASURED. The separator is the sibling rule `.grp + .grp` (`drawerGroup`). The appearance is
a `.grp`, but it sits OUTSIDE the navigation, after `<nav>` — so the sibling rule never reached it and
its top border was 0 at every width, the phone's included. The line seen at 1280 × 800 was not its
own: it was the top border of the next group INSIDE the navigation's scroll (the maquette's own group),
peeking above the navigation's cut at 544 px when the cut is at 565. At 1024 × 768 the cut falls at
533, on the end of the « Comptes » group, so nothing peeked and the line was gone.

WHAT THIS RULE HOLDS, at 1024 × 768 and 1280 × 800 (the pinned menu, open) and at 390 px (the
phone's drawer, open): every `.grp` of the menu after the first draws a top border at least 1 px wide,
in the colour the other groups' separators are drawn in.
"""

import asyncio
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from common import Journal, browser_channel, chrome_launch_args, open_desktop, open_page, read_at
from playwright.async_api import async_playwright

PHONE_VIEWPORT = {"width": 390, "height": 844}
DESKTOPS = ((1024, 768), (1280, 800))

# Every group of the menu, in document order, with its heading and its top border as painted.
READ_GROUPS = """() => [...document.querySelectorAll('#drawer .grp')].map((group) => {
  const style = getComputedStyle(group);
  return {
    title: group.querySelector('.sect')?.textContent.trim() ?? null,
    width: parseFloat(style.borderTopWidth),
    color: style.borderTopColor,
  };
})"""


def unruled(groups):
    """Names the groups after the first that draw no separator, or draw it in another colour.

    Args:
        groups: The menu's groups as `READ_GROUPS` reads them, in document order.

    Returns:
        The headings of the groups whose separator is missing or off-colour.
    """
    following = groups[1:]
    colours = {group["color"] for group in following if group["width"] >= 1}
    reference = next(iter(colours)) if len(colours) == 1 else None
    return [group["title"] for group in following if group["width"] < 1 or group["color"] != reference]


async def main():
    """Reads the menu's separators on the two desktops and on the phone.

    Returns:
        Nothing; the journal exits non-zero on any violation.
    """
    journal = Journal("R-dividers — every group of the menu after the first opens on its rule")
    errors = []
    async with async_playwright() as p:
        browser = await p.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        for width, height in DESKTOPS:
            context, page = await open_desktop(browser, width, height)
            page.on("pageerror", lambda error: errors.append(str(error)))
            groups = await page.evaluate(READ_GROUPS)
            journal.check(
                f"{width} × {height}, pinned menu: every group after the first opens on its rule",
                len(groups) > 1 and not unruled(groups),
                str(groups),
            )
            await context.close()

        context, page = await open_page(browser, viewport=PHONE_VIEWPORT, is_mobile=True, has_touch=True)
        page.on("pageerror", lambda error: errors.append(str(error)))
        groups = await read_at(page, "drawer-navigation", READ_GROUPS)
        journal.check(
            "390 px, the drawer: every group after the first opens on its rule",
            len(groups) > 1 and not unruled(groups),
            str(groups),
        )
        await context.close()
        await browser.close()
    journal.summary(errors)


asyncio.run(main())
