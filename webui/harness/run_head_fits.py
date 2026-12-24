"""R-row904b — a passage's head fits its phone: nothing of it is cut nor pushed off the edge.

A passage that succeeded, then whose Plex check failed or got blocked after it, says both in its outcome chip
(row 904), and the chip is long. Beside it at 390, the facts column (what started the passage, when it ended, how
long it took) was squeezed to a sliver and its words ran past the screen's edge: « déclencheme… » cut.

WHAT IS READ, at 390, on the two late states and on two ordinary ones (the chip's longest words among them): the
run page proven drawn (its outcome, which only the passage's body draws), then every line box of every text in
the head row, against the row's own box. A line box past the row's right edge is a word cut or pushed off.
"""
import asyncio

from common import PANEL_IN, SETTLED, Journal, open_page, ready, browser_channel, chrome_launch_args
from playwright.async_api import async_playwright

OUTCOME = '[data-region="run/body"] [data-part="run/outcome"]'
# The head row: the outcome chip and the facts beside it, in the one box they share.
READ = """(selector) => {
  const row = document.querySelector(selector)?.parentElement;
  if (!row) return null;
  const edge = row.getBoundingClientRect();
  const walker = document.createTreeWalker(row, NodeFilter.SHOW_TEXT);
  const past = [];
  let texts = 0;
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    if (!node.textContent.trim()) continue;
    texts += 1;
    const range = document.createRange();
    range.selectNodeContents(node);
    for (const box of range.getClientRects()) {
      if (box.right > edge.right + 1 || box.left < edge.left - 1) past.push(node.textContent.trim().slice(0, 30));
    }
  }
  return { texts, past, right: edge.right, viewport: window.innerWidth };
}"""
STATES = ("run-detail-late-failure", "run-detail-late-blocked", "run-detail-timed-out", "run-detail-running")


async def main():
    journal = Journal("R-row904b — a passage's head fits its phone")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        errors = []
        for state in STATES:
            context, page = await open_page(browser)
            page.on("pageerror", lambda error: errors.append(str(error)))
            await page.evaluate("(id)=>window.__go(id)", state)
            await page.wait_for_timeout(PANEL_IN + SETTLED)
            try:
                await page.locator(OUTCOME).wait_for(timeout=10000)
            except Exception as error:  # the passage never drew: a named failure, never a pass
                journal.check(f"{state}: the passage's page draws its outcome", False, str(error).splitlines()[0])
                await context.close()
                continue
            await ready(page)
            read = await page.evaluate(READ, OUTCOME)
            journal.check(f"{state}: the head row holds its outcome and its facts",
                          read is not None and read["texts"] >= 2, str(read))
            journal.check(f"{state}: at 390 no word of the head row runs past its edge",
                          read is not None and read["texts"] >= 2 and not read["past"]
                          and read["right"] <= read["viewport"], str(read))
            await context.close()
        await browser.close()
    journal.summary(errors)


if __name__ == "__main__":
    asyncio.run(main())
