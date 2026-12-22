"""R585 — a row whose search found nothing says its verdict and its next search, never a rung it has not reached.

Row 585 (I-01, I-02, I-03, I-08): « The Dick Van Dyke Show » had been searched seven times and found nothing; its
card in « En cours » read « 3 sur 8 · attrape » — the grab it had not reached, in the present — with no verdict
and no date, and the follow panel's season row read « attrapé ».

What this holds, on `acq-searched-nothing-now` at 390 px and as a desktop window:

1. both posed cards stand on the search: « 2 sur 8 », the chip « rien trouvé », never « attrape »;
2. each card's reason line says the search found nothing and the DAY of its own next search — the film's in three
   days, the season's in seven, never one date for both;
3. on `acq-searched-nothing-panel`, the season's row on the follow panel says « rien trouvé », never « attrapé »;
4. on `acq-closed-never-lived`, a closed card that lived none of its first four rungs stands on « arrivé » —
   « 5 sur 8 · clos » — never on the first rung it skipped (« 1 sur 8 »).

`TM_SHOTS` names a folder the captures are written to, one per state and width.

Red before the fix: the cards read « 3 sur 8 · attrape », the row « attrapé », the closed card « 1 sur 8 ».
"""
import asyncio
import datetime
import json
import os
import pathlib

from common import SETTLED, Journal, browser_channel, chrome_launch_args, open_desktop, open_page
from playwright.async_api import async_playwright

SOURCE = pathlib.Path(__file__).resolve().parents[1] / "design/src"
WORDS = json.loads((SOURCE / "i18n/fr.json").read_text(encoding="utf-8"))["surfaces"]
NOTHING = WORDS["ladder"]["foundNothing"]
GRAB_PRESENT = WORDS["ladder"]["rungsInProgress"]["grabbed"]
GRAB_PAST = WORDS["ladder"]["rungs"]["grabbed"]
VERDICT = WORDS["card"]["searchVerdict"]
FIGURE = WORDS["ladder"]["figure"].replace("{{position}}", "2").replace("{{count}}", "8")
NEVER_LIVED = "S.W.A.T."
CLOSED_FIGURE = WORDS["ladder"]["figure"].replace("{{position}}", "5").replace("{{count}}", "8")
CLOSED = WORDS["ladder"]["closed"]
# The posed rows and in how many days each one's own cadence searches it again (`states/searched-nothing.ts`).
POSED = {"This City Is Ours": 3, "Silo|S03": 7}
SHOTS = os.environ.get("TM_SHOTS")

CARDS = """() => [...document.querySelectorAll('#view [data-part="card"][data-acquisition]')]
  .map(card => ({
    key: card.dataset.acquisition,
    chip: card.querySelector('[data-part="chip"]')?.textContent.trim() ?? '',
    figure: card.querySelector('.frac')?.textContent.trim() ?? '',
    reason: card.querySelector('[data-part="card/reason"]')?.textContent.trim() ?? '',
  }))"""
STANDING = """() => [...document.querySelectorAll('[data-part="season/standing"]')].map(node => node.textContent.trim())"""


def day_in(days):
    """The day, as the interface says it, `days` from now."""
    moment = datetime.datetime.now() + datetime.timedelta(days=days)
    return f"{moment.day} {['janvier', 'février', 'mars', 'avril', 'mai', 'juin', 'juillet', 'août', 'septembre', 'octobre', 'novembre', 'décembre'][moment.month - 1]}"


async def go(page, journal, state):
    """Asks for a named state and holds that it exists."""
    answer = await page.evaluate(
        "(id)=>{try{window.__go(id);return null}catch(error){return String(error)}}", state)
    await page.wait_for_timeout(SETTLED)
    journal.check(f"the named state {state} exists", answer is None, answer or "")


async def shoot(page, name, card=None):
    """Writes a capture when a folder is named: the page, or one card whole when `card` names its acquisition."""
    if not SHOTS:
        return
    # The design note's toast covers the foot of the list: the capture is of the surface, not of it.
    for _ in range(1):
        if not await page.locator("#toastx").count():
            break
        await page.evaluate("()=>document.querySelector('#toastx')?.click()")
        await page.wait_for_timeout(400)
    await page.wait_for_timeout(400)
    path = str(pathlib.Path(SHOTS) / f"{name}.png")
    if card is None:
        await page.screenshot(path=path)
    else:
        target = page.locator(f'[data-part="card"][data-acquisition="{card}"]').first
        # CENTRED in the viewport, so neither the floating button nor the tab bar covers the card's foot.
        await target.evaluate("(node)=>node.scrollIntoView({block:'center'})")
        await page.wait_for_timeout(400)
        box = await target.bounding_box()
        await page.screenshot(path=path, clip=box)


async def read_cards(page, journal, width):
    """Holds what the two posed cards say."""
    cards = {one["key"]: one for one in await page.evaluate(CARDS)}
    for key, days in POSED.items():
        card = cards.get(key, {"chip": "", "figure": "", "reason": ""})
        journal.check(f"{width}: « {key} » stands on the search, « {FIGURE} »", card["figure"] == FIGURE, str(card))
        journal.check(f"{width}: « {key} » says « {NOTHING} », never « {GRAB_PRESENT} »", card["chip"] == NOTHING, str(card))
        expected = VERDICT.replace("{{day}}", day_in(days))
        journal.check(f"{width}: « {key} » says its own next search — « {expected} »", card["reason"] == expected,
                      card["reason"])


async def main():
    journal = Journal("R585 — a row whose search found nothing says its verdict and its next search")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        errors = []
        for width, opener in (("390", open_page), ("1440", open_desktop)):
            context, page = await opener(browser)
            page.on("pageerror", lambda error: errors.append(str(error)))
            await go(page, journal, "acq-searched-nothing-now")
            await read_cards(page, journal, width)
            await shoot(page, f"searched-nothing-now-{width}")
            await go(page, journal, "acq-searched-nothing-panel")
            standing = await page.evaluate(STANDING)
            journal.check(f"{width}: the panel's season row says « {NOTHING} », never « {GRAB_PAST} »",
                          standing == [NOTHING], str(standing))
            await shoot(page, f"searched-nothing-panel-{width}")
            await go(page, journal, "acq-closed-never-lived")
            card = {one["key"]: one for one in await page.evaluate(CARDS)}.get(NEVER_LIVED, {"chip": "", "figure": ""})
            journal.check(f"{width}: the closed card that never lived stands on « arrivé », « {CLOSED_FIGURE} »",
                          card["figure"] == CLOSED_FIGURE, str(card))
            journal.check(f"{width}: it says « {CLOSED} »", card["chip"] == CLOSED, str(card))
            await shoot(page, f"closed-never-lived-{width}", NEVER_LIVED)
            await context.close()
        journal.check("no JS error", not errors, str(errors))
        await browser.close()
    journal.summary()


if __name__ == "__main__":
    asyncio.run(main())
