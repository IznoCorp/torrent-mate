"""R-row224b — the numbers of the iOS install steps stand inside their box, clear of its bar (row 224).

The list wears `guidance()`, whose horizontal padding is a paragraph's. An ordered list draws its
numbers OUTSIDE its items, in that padding, and a number is wider than it: it sat on the left bar.

WHAT IS READ, on `profile-install-ios` with the steps opened, at 1440 out of the frame and at 390:
each number's own box, asked of the browser (`::marker` has no rectangle a script can read), starts at
least `--spacing-5` right of the bar — the padding the box keeps on its other side.
"""
import asyncio

from common import SETTLED, Journal, open_desktop, open_page, browser_channel, chrome_launch_args
from playwright.async_api import async_playwright

STEPS = '[data-part="profile/install-steps"]'
WIDTHS = {"desktop": None, "390": {"width": 390, "height": 844}}
# A sub-pixel layout rounds; more than this is a number back against the bar.
TOLERANCE_PX = 0.5

BOX = """() => {
  const probe = document.createElement('div');
  probe.style.cssText = 'position:absolute;visibility:hidden;height:var(--spacing-5)';
  document.body.appendChild(probe);
  const gap = probe.getBoundingClientRect().height;
  probe.remove();
  const list = document.querySelector('[data-part="profile/install-steps"]');
  return {gap, bar: list.getBoundingClientRect().left + parseFloat(getComputedStyle(list).borderLeftWidth),
          items: list.children.length};
}"""


async def number_lefts(context, page):
    """Reads where each number of the list starts.

    Args:
        context: The page's browser context.
        page: The page, the steps drawn.

    Returns:
        The left edge of each `::marker` box, in CSS pixels of the viewport.
    """
    session = await context.new_cdp_session(page)
    await session.send("DOM.enable")
    root = (await session.send("DOM.getDocument"))["root"]
    found = await session.send("DOM.querySelector", {"nodeId": root["nodeId"], "selector": STEPS})
    described = await session.send("DOM.describeNode", {"nodeId": found["nodeId"], "depth": -1})
    lefts = []
    for item in described["node"].get("children", []):
        for pseudo in item.get("pseudoElements", []):
            if pseudo.get("pseudoType") == "marker":
                model = await session.send("DOM.getBoxModel", {"backendNodeId": pseudo["backendNodeId"]})
                lefts.append(model["model"]["border"][0])
    return lefts


async def main():
    journal = Journal("R-row224b — the numbers of the iOS install steps stand clear of their box's bar")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        errors = []
        for name, viewport in WIDTHS.items():
            context, page = await (open_desktop(browser) if viewport is None else open_page(browser, viewport=viewport))
            page.on("pageerror", lambda error: errors.append(str(error)))
            await page.evaluate("(id)=>window.__go(id)", "profile-install-ios")
            await page.wait_for_timeout(SETTLED)
            await page.click('[data-part="profile/install-action"]')
            await page.wait_for_timeout(SETTLED)
            box = await page.evaluate(BOX)
            lefts = await number_lefts(context, page)
            clear = [round(left - box["bar"], 2) for left in lefts]
            journal.check(f"{name}: a number was read for every step",
                          box["items"] > 0 and len(clear) == box["items"], f"{len(clear)} of {box['items']}")
            journal.check(f"{name}: no number starts closer to the bar than the box's own padding",
                          bool(clear) and min(clear) >= box["gap"] - TOLERANCE_PX,
                          f"{clear}px right of the bar, at least {box['gap']}px owed")
            await context.close()
        await browser.close()
    journal.summary(errors)


if __name__ == "__main__":
    asyncio.run(main())
