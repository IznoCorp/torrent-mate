"""R-row147b — the sheet of a release dropped by hand claims no kind (rows 147 and 529).

The real v1 server serves `kind: null` for a folder dropped in the ingest directory whose name and
directory say nothing: nothing says what it is. The sheet of that card drew « Série · — épisodes » and
« Aucune donnée de saison connue pour cette série… » — two claims nothing made (report-142's capture,
`sheet-1-*.png`). Row 147 drew it as a film instead; row 529 withdrew that too, because « Film » was
still a claim nothing made (a season pack was labelled « Film »). A release whose kind nothing says draws
no kind word at all, no fraction and no seasons note: the sheet still draws no seasons, as a film does.

WHAT IS READ, on `acq-card-dropped-by-hand` (the mock world's posed release, `kind: null`, no identity),
at both widths: the card's body is tapped, and the sheet it opens must say neither « Film » nor « Série »
and carry none of the series claims. The card is tapped as an operator taps it, so the panel is the one
the delegation opens, never one the rule builds.
"""
import asyncio
import json
import pathlib

from common import PANEL_IN, SETTLED, Journal, open_page, open_desktop, ready, browser_channel, chrome_launch_args
from playwright.async_api import async_playwright

SOURCE = pathlib.Path(__file__).resolve().parents[1] / "design/src"
FOLLOW = json.loads((SOURCE / "i18n/fr.json").read_text(encoding="utf-8"))["panels"]["follow"]
FOLDER = "Pluto.FRENCH.DVDRip.XviD-TMDEV"
WIDTHS = {"desktop": {"width": 1440, "height": 900}, "390": {"width": 390, "height": 844}}

READ = """() => {
  const sheet = document.querySelector('#sheet[data-open]');
  const text = (node) => node?.textContent.replace(/\\s+/g, ' ').trim() ?? '';
  return { open: !!sheet, text: text(sheet) };
}"""


async def main():
    journal = Journal("R-row147b — the sheet of a release dropped by hand claims no kind")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        errors = []
        for name, viewport in WIDTHS.items():
            context, page = await (open_desktop(browser) if name == "desktop" else open_page(browser, viewport=viewport))
            page.on("pageerror", lambda error: errors.append(str(error)))
            await page.evaluate("()=>window.__go('acq-card-dropped-by-hand')")
            await page.wait_for_timeout(SETTLED)
            await page.locator(f'[data-part="card"][data-acquisition="{FOLDER}"] [data-part="card/body"]').click()
            await page.wait_for_timeout(PANEL_IN)
            await ready(page)
            read = await page.evaluate(READ)
            journal.check(f"{name}: the card opens its sheet", read["open"], read["text"][:120])
            journal.check(f"{name}: the sheet does not say « {FOLLOW['film']} »", FOLLOW["film"] not in read["text"],
                          read["text"][:160])
            journal.check(f"{name}: the sheet does not say « {FOLLOW['series']} »",
                          f"{FOLLOW['series']} ·" not in read["text"] and not read["text"].startswith(FOLLOW["series"]),
                          read["text"][:160])
            journal.check(f"{name}: the sheet does not say there is no season data",
                          FOLLOW["noSeasonData"] not in read["text"], read["text"][:160])
            await context.close()
        await browser.close()
    journal.summary(errors)


if __name__ == "__main__":
    asyncio.run(main())
