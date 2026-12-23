"""R407 — identification in progress is read on the card (L24 S3, OPEN 3 = A).

The operator, 2026-09-29, « A »: no global « en ce moment » for the scrape
activity — production's « Scrapes en cours » panel is not redrawn; what is being
identified now reads on EACH medium's card, from its own journey.

WHAT IS READ, on « En cours » (`acq-card-rungs`), for the card the layer lays at
« identifié » running (« Furious »):

  1. the medium's own journey read (`/api/v1/acquisition/journeys/{journeyId}`, by the
     key its card serves — K4b-G1) holds
     the rung « identifié » in the state `now`;
  2. its card's chip names that rung, in the present tense (« identification »,
     the rung is running; « identifié » is for a finished one — operator, 2026-12-12,
     ruling A of row 415), in the running tone — never done, never blocked;
  3. its journey sheet draws the same rung running, with the running rung's
     words (« en cours depuis … »);
  4. nothing asks a global activity: no call to `/api/v1/decisions/activity`, and
     no shipped module names it.
"""
import asyncio
import json
import pathlib

from common import ACTED, PANEL_IN, SETTLED, Journal, open_page, read_at, browser_channel, chrome_launch_args, running_lead
from playwright.async_api import async_playwright

SOURCE = pathlib.Path(__file__).resolve().parents[1] / "design/src"
WORDS = json.loads((SOURCE / "i18n/fr.json").read_text(encoding="utf-8"))
IDENTIFIED = WORDS["surfaces"]["ladder"]["rungs"]["identified"]
# THE CHIP names the rung running in the present; the sheet's row keeps the past-tense name.
IDENTIFYING = WORDS["surfaces"]["ladder"]["rungsInProgress"]["identified"]
SUBJECT = "Furious"
SHIPPED = [path for path in SOURCE.rglob("*") if path.suffix in {".ts", ".tsx"}
           and "node_modules" not in path.parts]

CARD = """async (subject) => {
  const card = [...document.querySelectorAll('#view [data-part="card"]')]
    .find((one) => one.querySelector('[data-part="card/title"]')?.textContent.trim() === subject);
  const chips = [...(card?.querySelectorAll('[data-part="chip"]') ?? [])]
    .map((chip) => ({label: chip.textContent.trim(), tone: chip.dataset.tone}));
  const stages = window.__queries.getQueryData(['/api/v1/acquisition/journeys', await window.__ladderOf(subject)]) ?? null;
  return {card: !!card, chips, stages};
}"""

# THE JOURNEY IS READ BY THE KEY ITS CARD SERVES (K4b-G1), never by a title: the
# card is found in the answers the screen drew from, and its journey cached under the
# id its sheet is addressed by (served-state P2), as the sheet caches it.
JOURNEY = """async (subject) => {
  const held = [['/api/v1/acquisition/to-handle'], ['/api/v1/staging/media']]
    .flatMap((queryKey) => window.__queries.getQueriesData({queryKey}))
    .flatMap(([, answer]) => Object.values(answer ?? {}).filter(Array.isArray).flat());
  const card = held.find((one) => one.title === subject);
  return window.__queries.fetchQuery({queryKey: ['/api/v1/acquisition/journeys', await window.__ladderOf(subject)],
    queryFn: () => fetch('/api/v1/acquisition/journeys/' + encodeURIComponent(card.journeyId))
      .then((answer) => answer.json())});
}"""

SHEET = """(rung) => {
  const row = [...document.querySelectorAll('#sheet[data-open] [data-part="key-value"]')]
    .find((one) => one.querySelector('span')?.textContent.trim() === rung);
  return row ? {tone: row.querySelector('[data-part="status-dot"]')?.dataset.tone,
                value: row.querySelectorAll(':scope > span')[1]?.textContent.trim()} : null;
}"""


async def main():
    journal = Journal("R407 — identification in progress is read on the card")
    named = [str(path.relative_to(SOURCE)) for path in SHIPPED
             if "decisions/activity" in path.read_text(encoding="utf-8")]
    journal.check("no shipped module asks a global identification activity", named == [], str(named))
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        context, page = await open_page(browser)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))

        await read_at(page, "acq-card-rungs", "() => true")
        await page.evaluate(JOURNEY, SUBJECT)
        await page.wait_for_timeout(ACTED)
        seen = await page.evaluate(CARD, SUBJECT)
        journal.check(f"« {SUBJECT} »'s card is on « En cours »", seen["card"], str(seen["card"]))
        rung = next((stage for stage in seen["stages"] or [] if stage["rung"] == "identified"), None)
        journal.check("its own journey holds « identifié » running", rung is not None and rung["state"] == "now",
                      str(rung))
        journal.check("its card's chip names « identification », in the running tone",
                      any(chip["label"] == IDENTIFYING and chip["tone"] == "info" for chip in seen["chips"]),
                      str(seen["chips"]))

        await page.evaluate("(subject) => window.__ladderOf(subject).then((id)=>window.__panel.produce('ladder', id))", SUBJECT)
        await page.wait_for_timeout(PANEL_IN + SETTLED)
        row = await page.evaluate(SHEET, IDENTIFIED)
        journal.check("its journey sheet draws « identifié » running, with the running rung's words",
                      row is not None and rung is not None and row["tone"] == "info"
                      and (row["value"] or "").startswith(running_lead(WORDS)),
                      str({"row": row, "journey": rung}))

        calls = await page.evaluate("() => window.__mocks.answered().map((call) => call.path)")
        journal.check("no call asks a global activity", not any("activity" in path for path in calls),
                      str([path for path in calls if "decision" in path]))

        await context.close()
        await browser.close()
    journal.summary(errors)


if __name__ == "__main__":
    asyncio.run(main())
