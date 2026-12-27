"""R-no-stage — a journey no stage is recorded for SAYS SO, in words, and draws no empty bar (row 758).

The rehearsal's screen reading, finding 7: a card's « Parcours de l'acquisition » opened on an empty bar — the facts
block with no line — above « Une étape non encore atteinte affiche « à venir » », which no line showed. The producer
now draws one note in place of the list (`panel-journey.ts`, « A JOURNEY NO STAGE IS RECORDED FOR SAYS SO »), and a
unit test (`journey-empty.test.ts`) holds it over a hand-made cache. A unit test is no state: this rule reads the
sheet a person would see, through the NAMED STATE that poses a journey with no stage, `sheet-journey-no-stage`.

What this holds, at 390 px and as a desktop window (1440):

1. the state exists and opens the journey sheet, titled;
2. the sheet says « Aucune étape n'est enregistrée pour ce parcours. » — once, in a note;
3. the sheet draws NO facts block and NO line of one: no empty bar with nothing said;
4. the sheet draws no note on the stages to come, which nothing shows;
5. THE CONTRAST, `sheet-journey`: the same sheet over a journey whose stages are recorded draws its lines and its
   note on the stages to come, and never the sentence of no stage — so the sentence is the journey's own word, not a
   line drawn on every sheet.

`TM_SHOTS` names a folder the captures are written to, one per width, named after the state:
`sheet-journey-no-stage-390.png`, `sheet-journey-no-stage-1440.png`.

Red when the sheet falls back to an empty list: the sentence is gone and a bar with no line is drawn.
"""
import asyncio
import json
import os
import pathlib

from common import PANEL_IN, SETTLED, Journal, browser_channel, chrome_launch_args, open_desktop, open_page, ready
from playwright.async_api import async_playwright

SOURCE = pathlib.Path(__file__).resolve().parents[1] / "design/src"
JOURNEY = json.loads((SOURCE / "i18n/fr.json").read_text(encoding="utf-8"))["panels"]["journey"]
NO_STAGE = JOURNEY["noStage"]
PROVENANCE = JOURNEY["provenanceNote"]
STATE = "sheet-journey-no-stage"
CONTRAST = "sheet-journey"
SHOTS = os.environ.get("TM_SHOTS")
# How long the sheet is let to arrive once the page says it is quiet: the panel's entrance, as a ceiling.
ARRIVAL_CEILING = 5000

# WHAT THE OPEN SHEET SAYS: its title, its notes, its facts and the lines of them, read from the document.
SHEET = """() => {
  const sheet = document.querySelector('#sheet[data-open] #sheetin');
  if (!sheet) return null;
  const text = (node) => node.textContent.replace(/[ \\n\\t]+/g, ' ').trim();
  return {
    title: sheet.querySelector('[data-part="sheet/title"]')?.textContent.trim() ?? '',
    notes: [...sheet.querySelectorAll('p')].map(text),
    facts: sheet.querySelectorAll('[data-part="panel"]').length,
    lines: sheet.querySelectorAll('[data-part="key-value"]').length,
  };
}"""


async def go(page, journal, state, width):
    """Asks for a named state, and waits for its sheet to be the open one, titled.

    THE FLOOR, THEN THE PAGE'S OWN WORD: `SETTLED` is the least a state is let to settle, `ready` waits until nothing
    fetches or moves, and the sheet's own title is what says the panel arrived — a read taken on a number alone is
    a bet on the runner.

    Args:
        page: The page.
        journal: The rule's journal.
        state: The named state's id.
        width: The window's width, for the verdicts' names.

    Returns:
        What the open sheet says, or None where none arrived.
    """
    answer = await page.evaluate(
        "(id)=>{try{window.__go(id);return null}catch(error){return String(error)}}", state)
    journal.check(f"{width}: the named state {state} exists", answer is None, answer or "")
    await page.wait_for_timeout(max(SETTLED, PANEL_IN))
    await ready(page)
    try:
        await page.wait_for_function(
            "()=>!!document.querySelector('#sheet[data-open] #sheetin [data-part=\"sheet/title\"]')",
            timeout=ARRIVAL_CEILING)
    except Exception:  # the sheet never opened: the checks below say so with what the page holds
        pass
    await ready(page)
    return await page.evaluate(SHEET)


async def shoot(page, name):
    """Writes the capture of the page as it stands, when a folder is named.

    Args:
        page: The page.
        name: The capture's file name, without its extension.
    """
    if not SHOTS:
        return
    # The design host's note covers the surface: the capture is of the surface, not of it.
    if await page.locator("#toastx").count():
        await page.evaluate("()=>document.querySelector('#toastx')?.click()")
        await page.wait_for_timeout(400)
    # No pointer over a control: a hovered edge draws a handle that is not part of the surface.
    await page.mouse.move(0, 0)
    await page.wait_for_timeout(400)
    await page.screenshot(path=str(pathlib.Path(SHOTS) / f"{name}.png"))


async def main():
    journal = Journal("R-no-stage — a journey no stage is recorded for says so, and draws no empty bar")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        errors = []
        for width, opener in (("390", open_page), ("1440", open_desktop)):
            context, page = await opener(browser)
            page.on("pageerror", lambda error: errors.append(str(error)))
            sheet = await go(page, journal, STATE, width)
            journal.check(f"{width}: the journey sheet is open, titled", sheet is not None and sheet["title"] != "",
                          str(sheet))
            sheet = sheet or {"notes": [], "facts": 0, "lines": 0}
            journal.check(f"{width}: the sheet says « {NO_STAGE} », once",
                          sheet["notes"].count(NO_STAGE) == 1, str(sheet["notes"]))
            journal.check(f"{width}: the sheet draws no facts block and no line of one — no empty bar",
                          sheet["facts"] == 0 and sheet["lines"] == 0, f"{sheet['facts']} blocks, {sheet['lines']} lines")
            journal.check(f"{width}: the sheet draws no note on the stages to come",
                          PROVENANCE not in sheet["notes"], str(sheet["notes"]))
            await shoot(page, f"{STATE}-{width}")
            held = await go(page, journal, CONTRAST, width)
            journal.check(f"{width}: contrast — a journey with stages draws its lines and its note on the stages to come",
                          held is not None and held["lines"] > 0 and PROVENANCE in held["notes"], str(held))
            journal.check(f"{width}: contrast — and never the sentence of no stage",
                          held is not None and NO_STAGE not in held["notes"], str(held))
            await context.close()
        journal.check("no JS error", not errors, str(errors))
        await browser.close()
    journal.summary()


if __name__ == "__main__":
    asyncio.run(main())
