"""R536 — a tracker's outage is ONE card in « À traiter »; the media it holds stay in « En cours ».

The operator's ruling A of 2026-12-10: « Une seule carte pour la panne (« C411
injoignable — 9 recherches en attente »), avec sa cause, où la régler, et la
reprise automatique ; les médias touchés restent dans « En cours » avec la
raison sur leur carte. » The Rookie's searches, each left inconclusive by one
outage, had made a card each.

What this holds:

1. on `acq-tracker-outage`, « À traiter » draws ONE outage card for c411: its
   title names the tracker as the interface does (« C411 », never its key),
   its subtitle the three searches it holds, its reason line the cause and the
   lift, its foot « Voir le tracker » leading to c411 on the Trackers page —
   and none of the three media it holds;
2. the tab's count is the cards it draws, the outage counted once, and the
   bar's badge, read from the Médiathèque, says the same number;
3. on `acq-tracker-outage-now`, « En cours » draws the three media, each card
   saying the search waits on c411;
4. on `acq-tracker-outage-lifted`, c411 answers again: the outage card is gone.

Red before the ruling: no state poses an outage, and a search the outage held
drew no reason on its card.
"""
import asyncio
import json
import pathlib

from common import ACTED, SETTLED, Journal, browser_channel, chrome_launch_args, open_page
from playwright.async_api import async_playwright

SOURCE = pathlib.Path(__file__).resolve().parents[1] / "design/src"
WORDS = json.loads((SOURCE / "i18n/fr.json").read_text(encoding="utf-8"))
OUTAGE = WORDS["screens"]["acquisition"]["outage"]
DOOR = WORDS["screens"]["acquisition"]["ratioReasonTracker"]
SEARCH_REASON = WORDS["surfaces"]["ladder"]["searchReasons"]["tracker_unreachable"]
TRACKER = "c411"
# How the interface names it: the settings' subjects, never the configuration key.
NAME = WORDS["settings"]["subjects"][TRACKER]
HELD = ["This City Is Ours", "President Curtis", "Silo|S03"]
WAITING = 3

OUTAGES = """() => [...document.querySelectorAll('#view [data-region="acquisition/body"] [data-outage]')]
  .map(card => ({
    tracker: card.dataset.outage,
    title: card.querySelector('[data-part="card/title"]')?.textContent.trim() ?? '',
    subtitle: card.querySelector('[data-part="card/subtitle"]')?.textContent.trim() ?? '',
    reason: card.querySelector('[data-part="card/reason"]')?.textContent.trim() ?? '',
    door: [...card.querySelectorAll('[data-part="card/foot"]')].map(foot => ({
      label: foot.textContent.trim(), go: foot.dataset.go ?? '', dial: foot.dataset.dial ?? '' })),
  }))"""
MEDIA = """() => [...document.querySelectorAll('#view [data-region="acquisition/body"] [data-part="card"]:not([data-outage])')]
  .map(card => ({
    key: window.__seedKeyOf(card),
    reason: card.querySelector('[data-part="card/reason"]')?.textContent.trim() ?? '',
  }))"""
BADGE = """() => {
  const badge = document.querySelector('#nav button[data-page="acq"] [data-part="shell/tab-badge"]');
  return badge ? Number(badge.textContent.trim()) : 0;
}"""
COUNT = """(tab) => {
  const count = document.querySelector(`[data-acqtab="${tab}"] [data-part="segment/count"]`);
  return count ? Number(count.textContent.trim()) : null;
}"""


def filled(sentence, **values):
    """A sentence of `fr.json` with its values put in."""
    for name, value in values.items():
        sentence = sentence.replace("{{" + name + "}}", str(value))
    return sentence


def opening(sentence):
    """The words a sentence opens with, before any value it names."""
    return sentence.split("{{")[0].strip()


async def go(page, journal, state):
    """Asks for a named state and holds that it exists."""
    answer = await page.evaluate(
        "(id)=>{try{window.__go(id);return null}catch(error){return String(error)}}", state)
    await page.wait_for_timeout(SETTLED)
    journal.check(f"the named state {state} exists", answer is None, answer or "")


async def main():
    journal = Journal("R536 — a tracker's outage is ONE card in « À traiter »; the media it holds stay in « En cours »")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        context, page = await open_page(browser)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))

        await go(page, journal, "acq-tracker-outage")
        outages = await page.evaluate(OUTAGES)
        media = await page.evaluate(MEDIA)
        journal.check(f"« À traiter » draws ONE outage card, for {TRACKER}",
                      [one["tracker"] for one in outages] == [TRACKER], str(outages))
        card = outages[0] if outages else {"title": "", "subtitle": "", "reason": "", "door": []}
        journal.check(f"its title names the tracker — « {filled(OUTAGE['title'], tracker=NAME)} »",
                      card["title"] == filled(OUTAGE["title"], tracker=NAME), card["title"])
        journal.check(f"its subtitle counts the searches it holds — « {filled(OUTAGE['waiting_other'], count=WAITING)} »",
                      card["subtitle"] == filled(OUTAGE["waiting_other"], count=WAITING), card["subtitle"])
        journal.check("its reason line says the cause and the lift",
                      opening(OUTAGE["causeSince"]) in card["reason"]
                      and filled(OUTAGE["lift"], tracker=TRACKER) in card["reason"], card["reason"])
        journal.check(f"its foot « {DOOR} » leads to {TRACKER} on the Trackers page",
                      card["door"] == [{"label": DOOR, "go": "trackers", "dial": f"trackers:{TRACKER}"}],
                      str(card["door"]))
        journal.check("none of the media it holds is drawn in « À traiter »",
                      not set(HELD) & {one["key"] for one in media}, str([one["key"] for one in media]))
        count = await page.evaluate(COUNT, "todo")
        journal.check("« À traiter » counts the cards it draws, the outage once",
                      count == len(media) + len(outages), f"count {count}, cards {len(media)} + {len(outages)}")
        await page.evaluate("()=>document.querySelector('#nav button[data-page=\"lib\"]')?.click()")
        await page.wait_for_timeout(ACTED)
        await page.evaluate("()=>window.__mocks.quiet()")
        badge = await page.evaluate(BADGE)
        journal.check("read from the Médiathèque, the bar's badge says « À traiter »'s count, the outage once",
                      count is not None and count > 0 and badge == count, f"badge {badge}, count {count}")

        await go(page, journal, "acq-tracker-outage-now")
        await page.wait_for_timeout(ACTED)
        now = {one["key"]: one["reason"] for one in await page.evaluate(MEDIA)}
        expected = filled(SEARCH_REASON, tracker=TRACKER)
        journal.check(f"« En cours » draws the three media, each saying « {expected} »",
                      all(expected in now.get(key, "") for key in HELD), str({key: now.get(key) for key in HELD}))
        journal.check("« En cours » draws no outage card", not await page.evaluate(OUTAGES), "")

        await go(page, journal, "acq-tracker-outage-lifted")
        await page.wait_for_timeout(ACTED)
        journal.check(f"once {TRACKER} answers again, the outage card is gone",
                      not await page.evaluate(OUTAGES), str(await page.evaluate(OUTAGES)))

        journal.check("no JS error", not errors, str(errors))
        await context.close()
        await browser.close()
    journal.summary()


if __name__ == "__main__":
    asyncio.run(main())
