"""R-row147d — a card keeps its design gap between its top and its ladder (row 147).

The ladder stands at the column's bottom (`strip` is `mt-auto`, `ui/variants/card.ts`), so its own top
margin computes to nothing when the column is full. The gap the card draws between its top block and
the ladder is `cardTop`'s own bottom margin (`[&:has(+_.strip)]:mb-4`): without it a full card draws
its ladder against its title block, and the band rule (`card_no_empty_band.py`), which reads the space
UNDER the column, passes all the same.

WHAT IS READ, on `acq-now-loaded` (poster cards), `acq-card-dropped-by-hand` (a folder card) and
`acq-todo-loaded` (cards with a foot, « À traiter »), at 1440 out of the frame and at 390: for every
card that has a ladder, `strip.top - top.bottom` is at least the design's gap. THE GAP IS READ, not
written here: it is the project's `--spacing-4` token as the document resolves it, the value the strip's
own margin drew before the ladder moved (`mt-4`), never the margin of the card under test, which would
read zero the day the class goes.
"""
import asyncio

from common import SETTLED, Journal, open_desktop, open_page, browser_channel, chrome_launch_args
from playwright.async_api import async_playwright

STATES = ("acq-now-loaded", "acq-card-dropped-by-hand", "acq-todo-loaded")
WIDTHS = {"desktop": None, "390": {"width": 390, "height": 844}}
# A sub-pixel layout rounds; more than this is a gap lost.
TOLERANCE_PX = 0.5

READ = """(tolerance) => {
  const probe = document.createElement('div');
  probe.style.cssText = 'position:absolute;visibility:hidden;height:var(--spacing-4)';
  document.body.appendChild(probe);
  const gap = probe.getBoundingClientRect().height;
  probe.remove();
  const faults = [], footed = [];
  let cards = 0;
  for (const card of document.querySelectorAll('#view [data-region="acquisition/body"] [data-part="card"]')) {
    if (card.getClientRects().length === 0) continue;
    const top = card.querySelector('[data-part="card/top"]');
    const strip = card.querySelector('[data-part="card/strip"]');
    if (!top || !strip) continue;
    cards += 1;
    if (card.querySelector('[data-part="card/foot"]')) footed.push(1);
    const between = strip.getBoundingClientRect().top - top.getBoundingClientRect().bottom;
    const title = card.querySelector('[data-part="card/title"]')?.textContent.trim().slice(0, 40);
    if (between < gap - tolerance) faults.push(`${title}: ${between.toFixed(1)}px between top and ladder, the design says ${gap}px`);
  }
  return {cards, footed: footed.length, gap, faults};
}"""


async def main():
    journal = Journal("R-row147d — a card keeps its design gap between its top and its ladder")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        errors = []
        for name, viewport in WIDTHS.items():
            context, page = await (open_desktop(browser) if viewport is None else open_page(browser, viewport=viewport))
            page.on("pageerror", lambda error: errors.append(str(error)))
            for state in STATES:
                await page.evaluate("(id)=>window.__go(id)", state)
                await page.wait_for_timeout(SETTLED)
                read = await page.evaluate(READ, TOLERANCE_PX)
                journal.check(f"{name} · {state}: cards with a ladder were read, the design gap is a real length",
                              read["cards"] > 0 and read["gap"] > 0, f"{read['cards']} cards, gap {read['gap']}px")
                if state == "acq-todo-loaded":
                    journal.check(f"{name} · {state}: some of them carry a foot", read["footed"] > 0,
                                  f"{read['footed']} with a foot")
                journal.check(f"{name} · {state}: no card draws its ladder closer than the design gap",
                              read["faults"] == [], "\n      ".join(read["faults"]))
            await context.close()
        await browser.close()
    journal.summary(errors)


if __name__ == "__main__":
    asyncio.run(main())
