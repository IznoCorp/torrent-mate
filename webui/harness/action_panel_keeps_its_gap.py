"""R-row224 — a maintenance command's chip keeps the panel's block gap under it (row 224).

The chip is an inline box closing the panel's identity, and the facts box that follows it carries a
bottom margin only: nothing stood between the two, so « supprime » sat ON the box's border. The other
blocks of that panel are `--spacing-7` apart, and so is this one.

WHAT IS READ, on a command that deletes and on one that only reads, at 1440 out of the frame and at
390: `facts.top - chip.bottom` is the project's `--spacing-7` token as the document resolves it, never
the margin of the box under test, which would read zero the day the class goes.
"""
import asyncio

from common import PANEL_IN, SETTLED, Journal, open_desktop, open_page, browser_channel, chrome_launch_args
from playwright.async_api import async_playwright

COMMANDS = ("library-clean", "library-status")
WIDTHS = {"desktop": None, "390": {"width": 390, "height": 844}}
# A sub-pixel layout rounds; more than this is another gap.
TOLERANCE_PX = 0.5

READ = """() => {
  const probe = document.createElement('div');
  probe.style.cssText = 'position:absolute;visibility:hidden;height:var(--spacing-7)';
  document.body.appendChild(probe);
  const gap = probe.getBoundingClientRect().height;
  probe.remove();
  const title = [...document.querySelectorAll('[data-part="sheet/title"]')].find(n => n.getClientRects().length);
  const chip = title?.parentElement.querySelector(':scope > [data-part="chip"]');
  const facts = chip?.nextElementSibling;
  const between = facts ? facts.getBoundingClientRect().top - chip.getBoundingClientRect().bottom : null;
  return {gap, between, facts: facts?.dataset.part ?? null};
}"""


async def main():
    journal = Journal("R-row224 — a maintenance command's chip keeps the panel's block gap under it")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        errors = []
        for name, viewport in WIDTHS.items():
            context, page = await (open_desktop(browser) if viewport is None else open_page(browser, viewport=viewport))
            page.on("pageerror", lambda error: errors.append(str(error)))
            for command in COMMANDS:
                await page.evaluate("(id)=>window.__go(id)", "maintenance-topic")
                await page.wait_for_timeout(SETTLED)
                await page.evaluate("(id)=>window.__panel.produce('action', id)", command)
                await page.wait_for_timeout(PANEL_IN)
                read = await page.evaluate(READ)
                journal.check(f"{name} · {command}: the chip has the facts box under it",
                              read["facts"] == "panel" and read["gap"] > 0, str(read))
                journal.check(f"{name} · {command}: they are the panel's block gap apart",
                              read["between"] is not None and abs(read["between"] - read["gap"]) <= TOLERANCE_PX,
                              f"{read['between']}px between chip and box, the panel's gap is {read['gap']}px")
            await context.close()
        await browser.close()
    journal.summary(errors)


if __name__ == "__main__":
    asyncio.run(main())
