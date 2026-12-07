"""R-row227b — the two runs of a command that deletes align their labels the same way (row 227).

« Lancer à blanc » was centred and « Lancer pour de vrai », stacked under it, started at the left edge
with its « après l'essai » pill pushed to the right: the pill took all the free room of its button.

WHAT IS READ, on `library-clean`'s panel, at 1440 out of the frame and at 390: in each button, what it
draws (its label, then its pill) leaves the same room on both sides, and the pill stands the button's
own gap after the label — spread to the two edges, the room is equal on both sides and the label still
is not centred.
"""
import asyncio

from common import PANEL_IN, SETTLED, Journal, open_desktop, open_page, browser_channel, chrome_launch_args
from playwright.async_api import async_playwright

WIDTHS = {"desktop": None, "390": {"width": 390, "height": 844}}
# A sub-pixel layout rounds; more than this is another alignment.
TOLERANCE_PX = 1

READ = """() => [...document.querySelectorAll('#sheetin [data-part="sheet/action"]')].map(button => {
  const drawn = [...button.childNodes].map(node => {
    const range = document.createRange();
    range.selectNode(node);
    return range.getBoundingClientRect();
  });
  const box = button.getBoundingClientRect();
  return {
    text: button.textContent,
    sides: (drawn[0].left - box.left) - (box.right - drawn.at(-1).right),
    beyondGap: drawn.slice(1).map((rect, i) => rect.left - drawn[i].right - parseFloat(getComputedStyle(button).columnGap)),
  };
})"""


async def main():
    journal = Journal("R-row227b — a command's two runs align their labels the same way")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        errors = []
        for name, viewport in WIDTHS.items():
            context, page = await (open_desktop(browser) if viewport is None else open_page(browser, viewport=viewport))
            page.on("pageerror", lambda error: errors.append(str(error)))
            await page.evaluate("(id)=>window.__go(id)", "maintenance-topic")
            await page.wait_for_timeout(SETTLED)
            await page.evaluate("()=>window.__panel.produce('action', 'library-clean')")
            await page.wait_for_timeout(PANEL_IN)
            buttons = await page.evaluate(READ)
            journal.check(f"{name}: the panel offers both runs", len(buttons) == 2, str(buttons))
            for button in buttons:
                journal.check(f"{name} · {button['text']}: what the button draws is centred, as one group",
                              abs(button["sides"]) <= TOLERANCE_PX
                              and all(abs(extra) <= TOLERANCE_PX for extra in button["beyondGap"]), str(button))
            await context.close()
        await browser.close()
    journal.summary(errors)


if __name__ == "__main__":
    asyncio.run(main())
