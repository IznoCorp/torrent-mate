"""R-row440 — a torrent's row draws no blank band under its last line (row 440).

The « Torrents » list of « Trackers » drew a band of nothing under the last line of each row on
desktop, the same band K6 reported and K7's proof captured (`P14-1-torrents-desktop.png`). A torrent
card has no strip and no foot: its column ends at the marks line, and on a wide window the whole
entry fits on a few lines — less than the card's minimum height, which a poster or a folder is there
to fill. What the text does not fill stood under it as a band, the folder alone at the top left.

WHAT IS READ, on `torrents-list` and `torrent-card-unlinked` (a folder), `torrent-card-film` (a poster),
at both widths: for every row, the space between the bottom of the content column's last child and the
card's bottom edge, against the space above the column's first child. A row is at fault when more than a
pixel more stands under the last line than above the first: the card's spare height is shared evenly,
never left under the text.

THE CENTRING IS THE TORRENT ROW'S ALONE. On `lib-list` (poster cards), `lib-incomplete-yearless`,
`acq-follows-list` and `discover-full`, at both widths, a card outside a torrent row whose column ends on
its top keeps the top where it was: a margin-top of zero. A rule widened to the shared column moved all
of them (review of the first version of this fix).
"""
import asyncio

from common import SETTLED, Journal, open_desktop, open_page, browser_channel, chrome_launch_args
from playwright.async_api import async_playwright

STATES = ("torrents-list", "torrent-card-unlinked", "torrent-card-film")
# The families that keep their text at the top: library, follows and discover cards.
KEPT_STATES = ("lib-list", "lib-incomplete-yearless", "acq-follows-list", "discover-full")
WIDTHS = {"desktop": {"width": 1440, "height": 900}, "390": {"width": 390, "height": 844}}
# A sub-pixel layout rounds; more than this is a band.
TOLERANCE_PX = 1

READ = """() => {
  const faults = [];
  let rows = 0;
  for (const row of document.querySelectorAll('#view [data-part="torrents/row"]')) {
    const card = row.querySelector('[data-part="card"]');
    if (!card || card.getClientRects().length === 0) continue;
    const column = card.querySelector('.ccol');
    const last = column?.lastElementChild;
    if (!column || !last) continue;
    rows += 1;
    const box = card.getBoundingClientRect();
    const below = box.bottom - 1 /* the card's border */ - last.getBoundingClientRect().bottom;
    const above = column.firstElementChild.getBoundingClientRect().top - box.top - 1;
    const band = below - above;
    const title = card.querySelector('[data-part="card/title"]')?.textContent.trim().slice(0, 40);
    if (band > %d) faults.push(`${title}: ${band.toFixed(1)}px more under the last line than above the first`);
  }
  return {rows, faults};
}""" % TOLERANCE_PX

READ_KEPT = """() => {
  const moved = [];
  let cards = 0;
  for (const card of document.querySelectorAll('#view [data-part="card"]')) {
    if (card.closest('[data-part="torrents/row"]') || card.getClientRects().length === 0) continue;
    const top = card.querySelector('.ccol')?.lastElementChild;
    if (!top || !top.classList.contains('ctop')) continue;
    cards += 1;
    const margin = parseFloat(getComputedStyle(top).marginTop);
    if (margin !== 0) {
      const title = card.querySelector('[data-part="card/title"]')?.textContent.trim().slice(0, 40);
      moved.push(`${title}: margin-top ${margin.toFixed(1)}px`);
    }
  }
  return {cards, moved};
}"""


async def main():
    journal = Journal("R-row440 — a torrent's row draws no blank band under its last line")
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
                journal.check(f"{name} · {state}: the rows were read", read["rows"] > 0, f"{read['rows']} rows")
                journal.check(f"{name} · {state}: no row draws a band under its last line",
                              read["faults"] == [], "\n      ".join(read["faults"]))
            for state in KEPT_STATES:
                await page.evaluate("(id)=>window.__go(id)", state)
                await page.wait_for_timeout(SETTLED)
                read = await page.evaluate(READ_KEPT)
                journal.check(f"{name} · {state}: the cards with a lone top were read", read["cards"] > 0,
                              f"{read['cards']} cards")
                journal.check(f"{name} · {state}: no card outside a torrent row has its top moved",
                              read["moved"] == [], "\n      ".join(read["moved"][:5]))
            await context.close()
        await browser.close()
    journal.summary(errors)


if __name__ == "__main__":
    asyncio.run(main())
