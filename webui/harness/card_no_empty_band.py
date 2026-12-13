"""R-row147 — a card draws no empty band under its last line (row 147).

The « En vol » card of « En cours » has no foot: nothing is offered on a medium that moves. Its column
ended at the strip, and the card's own minimum height held a band of nothing under it, desktop and 390
(report-142's capture, `now-1-*.png`). A card with a foot has no such band because the foot fills it.

WHAT IS READ, on `acq-now-loaded` (posters), `acq-card-identity-unknown` (a folder) and `acq-card-dropped-by-hand` (a
folder with no sub-line, as the real v1 server serves a release dropped by hand), for every card of « En vol » at both widths: the space between the
bottom of the content column's last child, plus the column's own bottom padding, and the card's bottom
edge. The poster or the folder beside the column may be the taller one — then the card is that tall and
the band is theirs, which is why the column is made to fill the card instead: a band under the strip is
the column's, and the column stretches to the card's height.

A card is at fault when more than a pixel of nothing stands under the column's last child beyond its
padding.
"""
import asyncio

from common import SETTLED, Journal, open_desktop, open_page, browser_channel, chrome_launch_args
from playwright.async_api import async_playwright

# What the capture of the row showed: the desktop width, and the phone's own.
STATES = ("acq-now-loaded", "acq-card-identity-unknown", "acq-card-dropped-by-hand")
WIDTHS = {"desktop": {"width": 1440, "height": 900}, "390": {"width": 390, "height": 844}}
# A sub-pixel layout rounds; more than this is a band.
TOLERANCE_PX = 1

READ = """() => {
  const faults = [];
  let cards = 0;
  for (const card of document.querySelectorAll('#view [data-region="acquisition/body"] [data-part="card"]')) {
    if (card.getClientRects().length === 0) continue;
    const column = card.querySelector('.ccol');
    const last = column?.lastElementChild;
    if (!column || !last) continue;
    cards += 1;
    const box = card.getBoundingClientRect();
    const padding = parseFloat(getComputedStyle(column).paddingBottom);
    const lastBottom = last.getBoundingClientRect().bottom;
    const band = box.bottom - 1 /* the card's border */ - lastBottom - padding;
    const title = card.querySelector('[data-part="card/title"]')?.textContent.trim().slice(0, 40);
    if (band > %d) faults.push(`${title}: ${band.toFixed(1)}px of nothing under ${last.dataset.part ?? last.className}`);
  }
  return {cards, faults};
}""" % TOLERANCE_PX


async def main():
    journal = Journal("R-row147 — a card draws no empty band under its last line")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        errors = []
        for name, viewport in WIDTHS.items():
            context, page = await (open_desktop(browser) if name == "desktop" else open_page(browser, viewport=viewport))
            page.on("pageerror", lambda error: errors.append(str(error)))
            for state in STATES:
                await page.evaluate("(id)=>window.__go(id)", state)
                await page.wait_for_timeout(SETTLED)
                read = await page.evaluate(READ)
                journal.check(f"{name} · {state}: « En vol » cards were read", read["cards"] > 0,
                              f"{read['cards']} cards")
                journal.check(f"{name} · {state}: no card draws a band under its last line",
                              read["faults"] == [], "\n      ".join(read["faults"]))
            await context.close()
        await browser.close()
    journal.summary(errors)


if __name__ == "__main__":
    asyncio.run(main())
