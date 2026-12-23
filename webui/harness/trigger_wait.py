"""R537 — with the automatic trigger off, a complete download waits apart, and « À traiter » draws ONE card for it.

Row 403: The Rookie on tm-design, eight seasons downloaded and « arrivé » not
reached, the trigger off — « En cours » drew them « En vol » though nothing
would take them, and « À traiter » said that what « En cours » holds advances.
The operator's method (« À traiter »): one card for the hold, with its cause,
where it is settled — Système's switch when a person turned it off, the
configuration otherwise — and the auto-resume once it is back on.

What this holds, for each reason (the configuration, a person):

1. on `acq-now-trigger-*`, « En cours » draws the two complete downloads in a
   section of their own, not « En vol », each card saying why it waits; « En
   vol » keeps the others;
2. on `acq-todo-trigger-*`, « À traiter » draws ONE card for the hold, marked
   with its reason: its title, its subtitle counting the two downloads, its
   reason line the cause and the auto-resume — and none of the downloads;
3. its foot: a person's off leads to Système's pipeline section, and lands
   there; the configuration's offers no door (no lever turns it on);
4. the tab's count is the cards it draws, the hold counted once, and the bar's
   badge, read from the Médiathèque, says the same number;
5. the trigger on (`acq-now-loaded`), « En cours » draws no waiting section.

Red before row 403: no state poses the trigger off with downloads complete, and
« En cours » drew them under « En vol ».
"""
import asyncio
import json
import pathlib

from common import ACTED, SETTLED, Journal, browser_channel, chrome_launch_args, open_page
from playwright.async_api import async_playwright

SOURCE = pathlib.Path(__file__).resolve().parents[1] / "design/src"
WORDS = json.loads((SOURCE / "i18n/fr.json").read_text(encoding="utf-8"))
ACQUISITION = WORDS["screens"]["acquisition"]
HOLD = ACQUISITION["triggerHold"]
# The downloads the states pose complete and in no tunnel.
HELD = ["Silo|S03", "Furious"]
# Each reason, and the states that show it.
REASONS = [
    ("configuration", "acq-now-trigger-config-off", "acq-todo-trigger-config-off"),
    ("person", "acq-now-trigger-off", "acq-todo-trigger-off"),
]

SECTIONS = """() => [...document.querySelectorAll('#view [data-region="acquisition/body"] section')]
  .map(section => ({
    part: section.dataset.part ?? '',
    title: section.querySelector('[data-part="section/title"]')?.textContent.trim() ?? '',
    cards: [...section.querySelectorAll('[data-part="card"]:not([data-outage])')].map(card => ({
      key: window.__seedKeyOf(card),
      reason: card.querySelector('[data-part="card/reason"]')?.textContent.trim() ?? '',
    })),
  }))"""
HOLDS = """() => [...document.querySelectorAll('#view [data-region="acquisition/body"] [data-trigger-hold]')]
  .map(card => ({
    reason: card.dataset.triggerHold,
    title: card.querySelector('[data-part="card/title"]')?.textContent.trim() ?? '',
    subtitle: card.querySelector('[data-part="card/subtitle"]')?.textContent.trim() ?? '',
    text: card.querySelector('[data-part="card/reason"]')?.textContent.trim() ?? '',
    door: [...card.querySelectorAll('[data-part="card/foot"]')].map(foot => ({
      label: foot.textContent.trim(), go: foot.dataset.go ?? '', dial: foot.dataset.dial ?? '' })),
  }))"""
MEDIA = """() => [...document.querySelectorAll('#view [data-region="acquisition/body"] [data-part="card"]:not([data-outage])')]
  .map(card => window.__seedKeyOf(card))"""
CARDS = """() => document.querySelectorAll('#view [data-region="acquisition/body"] [data-part="card"]').length"""
EMPTY = """() => document.querySelector('#view [data-region="acquisition/body"] [data-part="empty-state"]') !== null"""
BADGE = """() => {
  const badge = document.querySelector('#nav button[data-page="acq"] [data-part="shell/tab-badge"]');
  return badge ? Number(badge.textContent.trim()) : 0;
}"""
COUNT = """(tab) => {
  const count = document.querySelector(`[data-acqtab="${tab}"] [data-part="segment/count"]`);
  return count ? Number(count.textContent.trim()) : null;
}"""
FOCUSED = """() => document.activeElement?.dataset?.section ?? null"""


def filled(sentence, **values):
    """A sentence of `fr.json` with its values put in."""
    for name, value in values.items():
        sentence = sentence.replace("{{" + name + "}}", str(value))
    return sentence


async def go(page, journal, state):
    """Asks for a named state and holds that it exists."""
    answer = await page.evaluate(
        "(id)=>{try{window.__go(id);return null}catch(error){return String(error)}}", state)
    await page.wait_for_timeout(SETTLED)
    journal.check(f"the named state {state} exists", answer is None, answer or "")


async def now_holds_apart(page, journal, reason, state):
    """Check 1: « En cours » draws the complete downloads apart, each saying why."""
    await go(page, journal, state)
    await page.wait_for_timeout(ACTED)
    sections = await page.evaluate(SECTIONS)
    waiting = [one for one in sections if one["part"] == "section/trigger-waiting"]
    flying = [one for one in sections if one["part"] == "section"]
    keys = sorted(card["key"] for one in waiting for card in one["cards"])
    journal.check(f"{state}: « En cours » draws the complete downloads in « {ACQUISITION['triggerWaiting']} »",
                  len(waiting) == 1 and waiting[0]["title"] == ACQUISITION["triggerWaiting"] and keys == sorted(HELD),
                  str([(one["part"], one["title"], [card["key"] for card in one["cards"]]) for one in sections]))
    expected = ACQUISITION["triggerWaitingReason"][reason]
    reasons = [card["reason"] for one in waiting for card in one["cards"]]
    journal.check(f"{state}: each waiting card says « {expected} »",
                  reasons and all(expected in text for text in reasons), str(reasons))
    in_flight = {card["key"] for one in flying for card in one["cards"]}
    journal.check(f"{state}: « {ACQUISITION['inflight']} » keeps the others, not the complete downloads",
                  in_flight and not set(HELD) & in_flight, str(sorted(in_flight)))


async def todo_draws_one_hold(page, journal, reason, state):
    """Checks 2 to 4: « À traiter » draws ONE card for the hold, counted once, its door per reason."""
    await go(page, journal, state)
    await page.wait_for_timeout(ACTED)
    holds = await page.evaluate(HOLDS)
    journal.check(f"{state}: « À traiter » draws ONE card for the hold, marked « {reason} »",
                  [one["reason"] for one in holds] == [reason], str(holds))
    card = holds[0] if holds else {"title": "", "subtitle": "", "text": "", "door": []}
    journal.check(f"{state}: its title — « {HOLD['title']} »", card["title"] == HOLD["title"], card["title"])
    waiting = filled(HOLD["waiting_other"], count=len(HELD))
    journal.check(f"{state}: its subtitle counts the downloads it holds — « {waiting} »",
                  card["subtitle"] == waiting, card["subtitle"])
    journal.check(f"{state}: its reason line says the cause, where it is settled, and the auto-resume",
                  HOLD["cause"][reason] in card["text"] and HOLD["lift"][reason] in card["text"], card["text"])
    door = [{"label": HOLD["door"], "go": "sys", "dial": "pipeline"}] if reason == "person" else []
    journal.check(f"{state}: its foot — {door or 'no door, no lever turns the configuration on'}",
                  card["door"] == door, str(card["door"]))
    media = await page.evaluate(MEDIA)
    journal.check(f"{state}: none of the downloads it holds is drawn in « À traiter »",
                  not set(HELD) & set(media), str(media))
    journal.check(f"{state}: no empty text beside the hold", not await page.evaluate(EMPTY), "")
    count = await page.evaluate(COUNT, "todo")
    cards = await page.evaluate(CARDS)
    journal.check(f"{state}: « À traiter » counts the cards it draws, the hold once",
                  count == cards and cards >= 1, f"count {count}, cards {cards}")

    if reason == "person":
        await page.evaluate("""()=>document.querySelector(
          '#view [data-trigger-hold] [data-part="card/foot"][data-go="sys"]')?.click()""")
        await page.wait_for_timeout(SETTLED)
        landed = await page.evaluate(FOCUSED)
        journal.check(f"{state}: « {HOLD['door']} » lands on Système's pipeline section",
                      landed == "pipeline", f"focused section {landed}")
        await go(page, journal, state)
        await page.wait_for_timeout(ACTED)

    await page.evaluate("()=>document.querySelector('#nav button[data-page=\"lib\"]')?.click()")
    await page.wait_for_timeout(ACTED)
    await page.evaluate("()=>window.__mocks.quiet()")
    badge = await page.evaluate(BADGE)
    journal.check(f"{state}: read from the Médiathèque, the bar's badge says « À traiter »'s count, the hold once",
                  count is not None and count > 0 and badge == count, f"badge {badge}, count {count}")


async def main():
    journal = Journal("R537 — with the automatic trigger off, a complete download waits apart, "
                      "and « À traiter » draws ONE card for it")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        context, page = await open_page(browser)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))

        for reason, now_state, todo_state in REASONS:
            await now_holds_apart(page, journal, reason, now_state)
            await todo_draws_one_hold(page, journal, reason, todo_state)

        await go(page, journal, "acq-now-loaded")
        await page.wait_for_timeout(ACTED)
        parts = [one["part"] for one in await page.evaluate(SECTIONS)]
        journal.check("the trigger on, « En cours » draws no waiting section",
                      "section/trigger-waiting" not in parts, str(parts))

        journal.check("no JS error", not errors, str(errors))
        await context.close()
        await browser.close()
    journal.summary()


if __name__ == "__main__":
    asyncio.run(main())
