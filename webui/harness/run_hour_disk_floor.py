"""R-row906/905 — a late end says its hour on the list, a passage points at its own card, a disk says its floor.

Three facts the server did not serve, now served and drawn:

1. THE LIST'S HOUR (row 906 a). A passage that succeeded, then whose Plex check failed after it, read « réussi, puis
   la vérification Plex a échoué » on the list with no hour, while its page said it: the list's steps served no
   end. Read: the row of the passage whose step the layer serves ``endedAfterRun`` ends with « , <heure> ».
2. THE PASSAGE'S CARD (row 906 b). « Ce que ce passage a laissé » pointed at « À traiter » as a whole. Read: with
   the passage's card in « À traiter », the pointer names that card and a finger on it lands on it, highlighted;
   with the card gone, the pointer is the tab's, never a card's.
3. THE DISK'S FLOOR (row 905). « de la place » at 97 % full said nothing of the floor the engine holds a disk to.
   Read: Système's staging row and a library disk's each state their own floor, as the layer serves it.
"""
import asyncio
import json
import re
from pathlib import Path

from common import PANEL_IN, SETTLED, Journal, open_page, ready, browser_channel, chrome_launch_args
from playwright.async_api import async_playwright

FR = json.loads((Path(__file__).resolve().parent.parent / "design/src/i18n/fr.json").read_text(encoding="utf-8"))
RUN_WORDS = FR["screens"]["run"]
CARD_LINK = RUN_WORDS["leftBehindCardLink"]
TAB_LINK = RUN_WORDS["leftBehindLink"]
# « , 05 h 35 » — the late words end with the hour (surfaces.clock.timeOfDay).
HOUR_AT_END = re.compile(r", \d{2} h \d{2}$")

LATE_ROW = """async ()=>{
  const answer = await (await fetch('/api/v1/pipeline/history')).json();
  const run = (answer.runs || []).find((one) => (one.steps || []).some((step) => step.endedAfterRun));
  if (!run) return null;
  const row = document.querySelector(`[data-run="${run.runUid}"]`);
  const value = row && row.querySelector('[data-part="flux/value"]');
  const late = run.steps.find((step) => step.endedAfterRun);
  return {runUid: run.runUid, endedAt: late.endedAt ?? null,
          word: value ? value.textContent.replace(/\\s+/g, ' ').trim() : null};
}"""
POINTER = """()=>{
  const node = document.querySelector('[data-region="run/body"] [data-part="cross-reference"]');
  return node ? {dial: node.dataset.dial, text: node.textContent.replace(/\\s+/g, ' ').trim()} : null;
}"""
LANDED = """()=>({
  todo: document.querySelector('[data-acqtab="todo"]')?.getAttribute('aria-selected') === 'true',
  landed: [...document.querySelectorAll('#view [data-part="card"][data-landed]')].map((card) => card.dataset.acquisition),
})"""
DISKS = """async ()=>{
  const served = await (await fetch('/api/v1/maintenance/disks')).json();
  const heading = document.querySelector('#view [data-section="disks"]');
  const facts = [];
  for (let node = heading?.nextElementSibling; node && !node.matches('h2'); node = node.nextElementSibling)
    facts.push(...[...node.querySelectorAll('li')].map(row => row.textContent.replace(/\\s+/g, ' ').trim()));
  return {served, facts};
}"""


def giga(size):
    """A floor as the line writes it, for the round seeds: « 20 Go », « 400 Go »."""
    return f"{size // 10**9} Go"


async def opened(browser, journal, state, part):
    """A page on a named state, its given part drawn; None when it never draws (a named failure)."""
    context, page = await open_page(browser)
    await page.evaluate("(id)=>window.__go(id)", state)
    await page.wait_for_timeout(PANEL_IN + SETTLED)
    try:
        await page.locator(part).first.wait_for(timeout=10000)
    except Exception as error:  # the state never drew: a named failure, never a pass
        journal.check(f"{state}: draws {part}", False, str(error).splitlines()[0])
        await context.close()
        return None, None
    await ready(page)
    return context, page


async def main():
    journal = Journal("R-row906/905 — the list's hour, the passage's card, the disk's floor")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        errors = []

        # ── 1. the list's hour ─────────────────────────────────────────────
        context, page = await opened(browser, journal, "system-runs-late-failure", "[data-run]")
        if page is not None:
            row = await page.evaluate(LATE_ROW)
            journal.check("system-runs-late-failure: the layer lists the late step with its end",
                          row is not None and row["endedAt"] is not None, str(row))
            journal.check("system-runs-late-failure: the list row's late words end with the hour",
                          row is not None and bool(row["word"]) and bool(HOUR_AT_END.search(row["word"])), str(row))
            await context.close()

        # ── 2. the passage's card ──────────────────────────────────────────
        context, page = await opened(browser, journal, "run-detail-left-card", '[data-part="cross-reference"]')
        if page is not None:
            page.on("pageerror", lambda error: errors.append(str(error)))
            pointer = await page.evaluate(POINTER)
            names_card = pointer is not None and pointer["dial"].startswith("todo:") and CARD_LINK in pointer["text"]
            journal.check("run-detail-left-card: the pointer names the passage's card in « À traiter »",
                          names_card, str(pointer))
            if names_card:
                await page.locator('[data-region="run/body"] [data-part="cross-reference"]').tap()
                await page.wait_for_timeout(PANEL_IN + SETTLED * 2)
                landed = await page.evaluate(LANDED)
                journal.check("run-detail-left-card: a finger on it lands on « À traiter », on that card",
                              landed["todo"] and landed["landed"] == [pointer["dial"].split(":", 1)[1]], str(landed))
            await context.close()

        context, page = await opened(browser, journal, "run-detail-left-card-gone", '[data-part="run/outcome"]')
        if page is not None:
            pointer = await page.evaluate(POINTER)
            journal.check("run-detail-left-card-gone: no pointer at a card that is gone, the tab's pointer kept",
                          pointer is not None and pointer["dial"] == "todo" and CARD_LINK not in pointer["text"]
                          and TAB_LINK in pointer["text"], str(pointer))
            await context.close()

        # ── 3. the disk's floor ────────────────────────────────────────────
        context, page = await opened(browser, journal, "system", '#view [data-section="disks"]')
        if page is not None:
            read = await page.evaluate(DISKS)
            staging = next((disk for disk in read["served"] if disk["id"] == "staging"), None)
            library = next((disk for disk in read["served"] if disk["id"] != "staging"), None)
            for disk, label in ((staging, "Staging"), (library, library and library["id"])):
                said = [fact for fact in read["facts"] if label and fact.startswith(label)]
                journal.check(f"system: the {label} row states its own floor, « seuil {disk and giga(disk['floorBytes'])} »",
                              disk is not None and len(said) == 1 and f"seuil {giga(disk['floorBytes'])}" in said[0],
                              str(said or read["facts"]))
            journal.check("system: the two floors are the two keys the layer serves, not one",
                          staging is not None and library is not None
                          and staging["floorBytes"] != library["floorBytes"], str(read["served"]))
            await context.close()

        await browser.close()
    journal.summary(errors)


if __name__ == "__main__":
    asyncio.run(main())
