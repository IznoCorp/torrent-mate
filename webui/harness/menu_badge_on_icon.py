"""R-row227c — the menu button's count sits on its icon's corner (row 227).

The badge's corner placement is written for an icon's box, and the menu's was placed on the whole 44 px
button around the icon: the count floated up and to the right of the three bars, touching nothing.

WHAT IS READ, on `menu-system-badge` at 390 (a desktop pins the menu and draws no such button): the
icon's top-right corner lies under the badge.
"""
import asyncio

from common import SETTLED, Journal, open_page, browser_channel, chrome_launch_args
from playwright.async_api import async_playwright

READ = """() => {
  const button = document.querySelector('[data-part="shell/header"] [data-drawer]');
  const badge = button.querySelector('[data-part="shell/menu-badge"]')?.getBoundingClientRect();
  const icon = button.querySelector('svg').getBoundingClientRect();
  return badge ? {left: badge.left - icon.right, right: badge.right - icon.right,
                  top: badge.top - icon.top, bottom: badge.bottom - icon.top} : null;
}"""


async def main():
    journal = Journal("R-row227c — the menu button's count sits on its icon's corner")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        errors = []
        context, page = await open_page(browser, viewport={"width": 390, "height": 844})
        page.on("pageerror", lambda error: errors.append(str(error)))
        await page.evaluate("(id)=>window.__go(id)", "menu-system-badge")
        await page.wait_for_timeout(SETTLED)
        read = await page.evaluate(READ)
        journal.check("390: the menu button carries its count", read is not None, str(read))
        journal.check("390: the icon's top-right corner lies under the count",
                      read is not None and read["left"] < 0 < read["right"] and read["top"] < 0 < read["bottom"],
                      f"the count's edges from that corner: {read}")
        await context.close()
        await browser.close()
    journal.summary(errors)


if __name__ == "__main__":
    asyncio.run(main())
