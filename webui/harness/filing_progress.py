"""A copy onto a disk is readable while it runs: on its card, its journey sheet, the run's page and Système.

« Le pipeline en cours ne finit jamais. » (product-intent §§ 12, 13, 20): a run that copies for an hour named nothing. The
server reads the copy and serves where it stands; the screens only draw it.

What this holds, at 390 px and as a desktop window:

1. `acq-filing-now`: five invented films, one per thing a copy can be doing, each card says its own sentence whole; the
   three whose bytes are counted wear a bar, the one that waits its turn wears none, and the finished one's is full;
2. `sheet-journey-filing`: the copy and its folder stand right under « déplacé sur un disque », whole;
3. `system-runs-filing`: the run's line in Système's list names the medium and says its copy;
4. `run-detail-filing`: under « rangement », the run's page draws the bar, the sentence, the turn and the folder;
5. no page is wider than the screen in any of them.

`TM_SHOTS` names a folder the captures are written to, one per state and width.

Red before the change: no screen says anything of a copy under way.
"""
import asyncio
import json
import os
import pathlib

from common import ACTED, SETTLED, Journal, browser_channel, chrome_launch_args, open_desktop, open_page
from playwright.async_api import async_playwright

SOURCE = pathlib.Path(__file__).resolve().parents[1] / "design/src"
WORDS = json.loads((SOURCE / "i18n/fr.json").read_text(encoding="utf-8"))["surfaces"]
FILING = WORDS["filing"]
MOVED = WORDS["ladder"]["step"].replace("{{name}}", WORDS["ladder"]["steps"]["shelved"])
SHOTS = os.environ.get("TM_SHOTS")
FOLDER = "movies/The Salt Orchard (2024)"

CARDS = """() => [...document.querySelectorAll('#view [data-part="card"]')].map(card => {
  const reason = card.querySelector('[data-part="card/reason"]');
  const edge = card.getBoundingClientRect();
  const box = reason?.getBoundingClientRect();
  return {
    title: card.querySelector('[data-part="card/title"]')?.textContent ?? '',
    reason: reason?.textContent.trim() ?? null,
    whole: box ? box.right <= edge.right + 1 && reason.scrollWidth <= reason.clientWidth + 1
      && reason.scrollHeight <= reason.clientHeight + 1 : null,
    bar: card.querySelector('[data-part="card/progress"]')?.value ?? null,
  };
})"""
ROWS = """() => [...document.querySelectorAll('#sheet [data-part="key-value"]')].map(row => ({
  caption: row.children[0]?.textContent.trim() ?? '',
  whole: row.scrollWidth <= row.clientWidth + 1 && row.getBoundingClientRect().right <= window.innerWidth + 1}))"""
RUN_LINES = """() => [...document.querySelectorAll('[data-region="system/runs"] [data-part="flux/detail"]')]
  .map(node => node.textContent.trim())"""
RUN_PAGE = """() => {
  const filing = document.querySelector('[data-part="run/filing"]');
  if (!filing) return null;
  return {
    step: filing.closest('[data-part="run/step"]')?.dataset.step ?? null,
    line: filing.querySelector('[data-part="run/filing-line"]')?.textContent ?? '',
    details: [...filing.querySelectorAll('[data-part="run/filing-detail"]')].map(node => node.textContent),
    bar: filing.querySelector('progress')?.value ?? null,
    whole: filing.getBoundingClientRect().right <= window.innerWidth + 1,
  };
}"""
WIDER = """() => document.documentElement.scrollWidth - window.innerWidth"""

# Each invented film, the sentence its copy is said in, and whether its bar is drawn, and full.
FILMS = {
    "The Salt Orchard": ("copying", "part"),
    "Paper Lighthouse": ("copyingUnfounded", "part"),
    "Winter Ledger": ("stalled", "part"),
    "A Quiet Quarry": ("waitingAt", None),
    "The Glass Ferry": ("finishing", "full"),
}


def leads(text, key):
    """Whether a sentence is the one a key words: its fixed parts, in order.

    Args:
        text: The rendered sentence.
        key: The key under `surfaces.filing`.

    Returns:
        True when every fixed part of the key's sentence stands in the text, in order.
    """
    at = 0
    for part in FILING[key].replace("}}", "{{").split("{{")[::2]:
        found = (text or "").find(part.strip(), at)
        if found < 0:
            return False
        at = found + len(part.strip())
    return True


async def go(page, journal, state, width):
    """Asks for a named state, holds that it exists and that the page fits the screen."""
    answer = await page.evaluate(
        "(id)=>{try{window.__go(id);return null}catch(error){return String(error)}}", state)
    await page.wait_for_timeout(SETTLED + ACTED)
    journal.check(f"the named state {state} exists", answer is None, answer or "")
    wider = await page.evaluate(WIDER)
    journal.check(f"{width}: {state} is no wider than the screen", wider <= 0, str(wider))


async def shoot(page, name):
    """Writes a capture when a folder is named."""
    if not SHOTS:
        return
    # The design note's toast covers the foot of a phone's screen: the capture is of the surface, not of it.
    if await page.locator("#toastx").count():
        await page.evaluate("()=>document.querySelector('#toastx')?.click()")
        await page.wait_for_timeout(400)
    await page.screenshot(path=str(pathlib.Path(SHOTS) / f"{name}.png"))


async def read_cards(page, journal, width):
    """Holds each film's sentence, whole, and its bar."""
    cards = {card["title"]: card for card in await page.evaluate(CARDS)}
    for title, (key, bar) in FILMS.items():
        card = cards.get(title)
        journal.check(f"{width}: « {title} » says its copy ({key}), whole",
                      card is not None and leads(card["reason"], key) and card["whole"] is True, repr(card))
        value = None if card is None else card["bar"]
        drawn = value is None if bar is None else value == 1 if bar == "full" else value is not None and 0 < value < 1
        journal.check(f"{width}: « {title} » draws {'no bar' if bar is None else 'its bar'}",
                      card is not None and drawn, repr(card))


async def read_journey(page, journal, width):
    """Holds the copy and its folder right under the move onto a disk."""
    rows = await page.evaluate(ROWS)
    captions = [row["caption"] for row in rows]
    at = captions.index(MOVED) if MOVED in captions else -1
    under = rows[at + 1:at + 3] if at >= 0 else []
    journal.check(f"{width}: the copy and its folder stand right under « {MOVED} »",
                  len(under) == 2 and leads(under[0]["caption"], "copying") and FOLDER in under[1]["caption"],
                  repr(captions))
    journal.check(f"{width}: both are whole", len(under) == 2 and all(row["whole"] for row in under), repr(under))


async def read_run(page, journal, width):
    """Holds the run's page: the copy under its « rangement »."""
    filing = await page.evaluate(RUN_PAGE)
    journal.check(f"{width}: the run's page says its copy under the step that makes it",
                  filing is not None and filing["step"] == "dispatch" and leads(filing["line"], "copying")
                  and filing["whole"], repr(filing))
    journal.check(f"{width}: its bar, its turn and its folder are drawn",
                  filing is not None and filing["bar"] is not None and 0 < filing["bar"] < 1
                  and len(filing["details"]) == 2 and leads(filing["details"][0], "turn")
                  and FOLDER in filing["details"][1], repr(filing))


async def main():
    journal = Journal("a copy onto a disk is readable while it runs")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        errors = []
        for width, opener in (("390", open_page), ("1440", open_desktop)):
            context, page = await opener(browser)
            page.on("pageerror", lambda error: errors.append(str(error)))
            await go(page, journal, "acq-filing-now", width)
            await read_cards(page, journal, width)
            await shoot(page, f"acq-filing-{width}")
            await go(page, journal, "sheet-journey-filing", width)
            await read_journey(page, journal, width)
            await shoot(page, f"journey-filing-{width}")
            await go(page, journal, "system-runs-filing", width)
            lines = await page.evaluate(RUN_LINES)
            journal.check(f"{width}: the run's line in Système says what it copies and how far it is",
                          any("The Salt Orchard" in line and leads(line, "copying") for line in lines), repr(lines[:3]))
            await page.evaluate("()=>document.querySelector('[data-region=\"system/runs\"]')?.scrollIntoView()")
            await shoot(page, f"system-runs-filing-{width}")
            await go(page, journal, "run-detail-filing", width)
            await read_run(page, journal, width)
            await shoot(page, f"run-filing-{width}")
            await context.close()
        journal.check("no JS error", not errors, str(errors))
        await browser.close()
    journal.summary()


if __name__ == "__main__":
    asyncio.run(main())
