"""R611 — a search that found nothing is not « en vol », and its follow says its own next search.

Row 585 (I-01..I-08): « The Dick Van Dyke Show » had been searched seven times and found nothing; its card in
« En cours » read « 3 sur 8 · attrape ». Row 611 (the auditor's ruling A, 2026-12-22): « En vol » holds what MOVES —
a search that found nothing leaves « En cours », the tab's count and the bar's, and is read on the follow, whose
card says the date the pass searches its rows again — the row's own back-off, never the scheduler's next fire,
which skips it (« Prochaine recherche à 3 h 40 » beside a row due on the 25th was a lie).

What this holds, on `acq-searched-nothing-now` and `acq-searched-nothing-follows` at 390 px and as a desktop window:

1. « En cours » draws neither posed row, and still draws the cards that move;
2. the tab's count node exists and is the number of cards drawn; on the empty « En cours » the tab is on the bar and
   its count node is absent (the bar draws none for a zero);
3. the follow's card in « Suivis » says the DAY of its own next search (the season's, in seven days), never the
   slot of the scheduler's next fire;
4. on `acq-panel-unverified-seasons`, the follow panel paints the seasons Plex has not checked « non vérifié » and its
   legend says so, as the media sheet does (§ 13), never « en attente de torrent »;
5. on `acq-closed-never-lived`, a closed card that lived none of its first four rungs reads « clos » alone: no
   ladder figure and no strip (RE-AIMED OUT LOUD, row 869: a closed card draws no ladder position at all, so
   neither the first rung it skipped, « 1 sur 8 », nor « 5 sur 8 »; the ladder stays in its journey).

`TM_SHOTS` names a folder the captures are written to, one per state and width.

Red before the fix: « En cours » draws both rows, the follow's card says the fire's slot, the closed card « 1 sur 8 »
(and, before row 869, « 5 sur 8 » with its strip).
"""
import asyncio
import datetime
import json
import os
import pathlib

from common import (SETTLED, Journal, browser_channel, card_of, chrome_launch_args, fire_slots, open_desktop, open_page,
                    ready)
from playwright.async_api import async_playwright

SOURCE = pathlib.Path(__file__).resolve().parents[1] / "design/src"
WORDS = json.loads((SOURCE / "i18n/fr.json").read_text(encoding="utf-8"))["surfaces"]
SCREENS = json.loads((SOURCE / "i18n/fr.json").read_text(encoding="utf-8"))["screens"]["acquisition"]
OWN_DAY = SCREENS["nextSearchOn"]
EMPTY = SCREENS["nowEmpty"]
NEXT_SEARCH = SCREENS["nextSearch"]
CLOCK = WORDS["clock"]["timeOfDay"]
NEVER_LIVED = "S.W.A.T."
CLOSED = WORDS["ladder"]["closed"]
CLOSED = WORDS["ladder"]["closed"]
# The posed rows and in how many days each one's own cadence searches it again (`states/searched-nothing.ts`).
POSED = {"This City Is Ours": 3, "Silo|S03": 7}
# The panel of the follow whose seasons Plex has not checked (`acq-panel-unverified-seasons`, Silo from S02).
EPISODE_STATE = json.loads((SOURCE / "i18n/fr.json").read_text(encoding="utf-8"))["screens"]["media"]["episodeState"]
# The follow whose card says the date of its own season's next search.
FOLLOW = "L'Odyssée"
FOLLOW_DAYS = 7
# The show whose later seasons no check has reached (`acq-panel-unverified-seasons`).
UNCHECKED = "Silo"
SHOTS = os.environ.get("TM_SHOTS")

CARDS = """() => [...document.querySelectorAll('#view [data-part="card"]:not([data-outage])')]
  .map(card => ({
    key: window.__seedKeyOf(card),
    chip: card.querySelector('[data-part="chip"]')?.textContent.trim() ?? '',
    figure: card.querySelector('.frac')?.textContent.trim() ?? '',
    strip: card.querySelector('[data-part="card/strip"]') !== null,
    reason: card.querySelector('[data-part="card/reason"]')?.textContent.trim() ?? '',
  }))"""
# The « En cours » tab: whether it is on the bar, and its count — null where the count node is missing, never 0
# (the bar draws no node for a zero count, so a missing node must not read as one).
TAB = """() => {
  const tab = document.querySelector('[data-acqtab="now"]');
  const node = tab?.querySelector('[data-part="segment/count"]') ?? null;
  return { tab: tab !== null, count: node === null ? null : Number(node.textContent) };
}"""
FOLLOW_CARD = """(title) => {
  const heading = [...document.querySelectorAll('#view [data-part="card/title"]')]
    .find(one => one.textContent.trim() === title);
  const card = heading?.closest('[data-part="card"]') ?? heading?.parentElement?.parentElement;
  return card ? card.textContent.replace(/\\s+/g, ' ').trim() : null;
}"""


# What the run drew of the scheduler's slots: the header's text, and the fire the status served, worded as the page
# words an hour (`nextSearchClock`) — null when no search is scheduled.
SLOTS = """() => {
  const fire = window.__queries.getQueryData(['/api/v1/acquisition/status'])?.nextSearch ?? null;
  const at = fire === null ? null : new Date(fire);
  return {
    header: document.querySelector('#view [data-part="cadence"]')?.textContent ?? '',
    served: at === null ? null : window.__i18n.t('surfaces.clock.timeOfDay',
      {hour: at.getHours(), minute: String(at.getMinutes()).padStart(2, '0')}),
  };
}"""

PANEL = """() => ({
  cells: [...document.querySelectorAll('[data-part="season"] [data-part="episode"]')].map(cell => cell.dataset.state),
  legend: [...document.querySelectorAll('[data-part="legend"] [data-state]')].map(node => node.textContent.trim()),
})"""


def day_in(days):
    """The day, as the interface says it, `days` from now."""
    moment = datetime.datetime.now() + datetime.timedelta(days=days)
    return f"{moment.day} {['janvier', 'février', 'mars', 'avril', 'mai', 'juin', 'juillet', 'août', 'septembre', 'octobre', 'novembre', 'décembre'][moment.month - 1]}"


async def go(page, journal, state):
    """Asks for a named state, waits until the page says it has arrived, and holds that it exists.

    THE FLOOR IS NOT THE ARRIVAL. A state that opens a panel draws the seasons only once the completeness query
    answers; under a throttled CPU the read at `SETTLED` met the panel open and empty (row 890: `cells []`, `legend []`
    at 390 and at 1440, shard 1/4 of run 51638526248). `ready` is the page saying that nothing is fetching, mutating
    or moving any more, so every reading below is of the state, not of its first frame.
    """
    answer = await page.evaluate(
        "(id)=>{try{window.__go(id);return null}catch(error){return String(error)}}", state)
    await page.wait_for_timeout(SETTLED)
    await ready(page)
    journal.check(f"the named state {state} exists", answer is None, answer or "")


# The tallest scrolling container's overflow, in CSS pixels: what the viewport hides of a list or of a sheet.
HIDDEN = """() => Math.max(0, ...[...document.querySelectorAll('*')]
  .filter(node => /(auto|scroll)/.test(getComputedStyle(node).overflowY))
  .map(node => node.scrollHeight - node.clientHeight))"""
# Clear of the floating button and the bottom bar, once the list fits.
FOOT = 140
# A window never taller than this: a runaway measure must not grow the capture without end.
TALLEST = 6000


async def fit(page):
    """Grows the window until nothing of the surface is hidden by its foot, and returns the size to restore.

    A capture of a scrolling list is of the list whole, not of what one window shows of it: a card cut by the
    window's foot, or covered by the floating button, is a defect of the picture.

    Args:
        page: The page.

    Returns:
        The viewport the page had.
    """
    size = dict(page.viewport_size)
    height = size["height"]
    for _ in range(6):
        hidden = await page.evaluate(HIDDEN)
        if hidden <= 0 or height >= TALLEST:
            break
        height = min(TALLEST, height + hidden)
        await page.set_viewport_size({"width": size["width"], "height": height})
        await page.wait_for_timeout(500)
    await page.set_viewport_size({"width": size["width"], "height": min(TALLEST, height + FOOT)})
    await page.wait_for_timeout(500)
    return size


async def shoot(page, name, card=None):
    """Writes a capture when a folder is named: the page whole, or one card whole when `card` names its acquisition."""
    if not SHOTS:
        return
    # The design note's toast covers the foot of the list: the capture is of the surface, not of it.
    for _ in range(1):
        if not await page.locator("#toastx").count():
            break
        await page.evaluate("()=>document.querySelector('#toastx')?.click()")
        await page.wait_for_timeout(400)
    # No pointer over a control: a hovered edge draws a handle that is not part of the surface.
    await page.mouse.move(0, 0)
    await page.wait_for_timeout(400)
    path = str(pathlib.Path(SHOTS) / f"{name}.png")
    if card is None:
        size = await fit(page)
        await page.screenshot(path=path)
        await page.set_viewport_size(size)
    else:
        target = page.locator(await card_of(page, card)).first
        # CENTRED in the viewport, so neither the floating button nor the tab bar covers the card's foot.
        await target.evaluate("(node)=>node.scrollIntoView({block:'center'})")
        await page.wait_for_timeout(400)
        box = await target.bounding_box()
        await page.screenshot(path=path, clip=box)


async def read_cards(page, journal, width):
    """Holds that « En cours » draws neither posed row, and still the cards that move."""
    cards = await page.evaluate(CARDS)
    drawn = {one["key"] for one in cards}
    for key in POSED:
        journal.check(f"{width}: « {key} » is not in « En cours »", key not in drawn, str(sorted(drawn)))
    journal.check(f"{width}: « En cours » still draws the cards that move", len(cards) > 0, str(cards))
    tab = await page.evaluate(TAB)
    journal.check(f"{width}: the tab's count ({tab['count']}) is the number of cards drawn ({len(cards)})",
                  tab["tab"] and tab["count"] == len(cards), f"{tab} against {len(cards)} cards")


async def read_empty(page, journal, width):
    """Holds the empty « En cours »: its sentence, and no count on the tab."""
    text = await page.evaluate("()=>document.querySelector('#view')?.textContent ?? ''")
    journal.check(f"{width}: the empty « En cours » says « {EMPTY} »", EMPTY in text, text[:200])
    tab = await page.evaluate(TAB)
    journal.check(f"{width}: the tab is on the bar and carries no count", tab["tab"] and tab["count"] is None, str(tab))


async def read_slots(page, journal, where):
    """Reads the sentences that would say the fire's slot, from the hours the run drew — never an hour typed here.

    Args:
        page: The page, on the follows tab.
        journal: The rule's journal.
        where: What the caller says of the reading, to name its check.

    Returns:
        One sentence per hour the header draws, and the served fire's.
    """
    drawn = await page.evaluate(SLOTS)
    slots = fire_slots(NEXT_SEARCH, CLOCK, drawn["header"], drawn["served"])
    journal.check(f"{where}: the run draws the hours the fire's slot is read from",
                  len(slots) > 0, f"header « {drawn['header']} », fire served {drawn['served']}")
    return slots


async def read_follow(page, journal, width):
    """Holds that the follow's card says its own next search, never the fire that skips it."""
    text = await page.evaluate(FOLLOW_CARD, FOLLOW) or ""
    expected = OWN_DAY.replace("{{day}}", day_in(FOLLOW_DAYS))
    journal.check(f"{width}: « {FOLLOW} » says its own next search — « {expected} »", expected in text, text)
    slots = await read_slots(page, journal, f"{width}: « {FOLLOW} »")
    journal.check(f"{width}: « {FOLLOW} » does not say the fire's slot — « {slots} »",
                  not any(slot in text for slot in slots), text)


COMPLETENESS = """async (title) => {
  const follows = await (await fetch('/api/v1/acquisition/followed')).json();
  const follow = follows.find(one => one.title === title);
  const key = 'tvdb:' + follow.ids.tvdb;
  return { key, body: await (await fetch('/api/v1/acquisition/followed/' + key + '/completeness')).json() };
}"""


async def read_panel(page, journal, width):
    """Holds that the panel paints the seasons Plex has not checked « non vérifié », and says so in its legend."""
    panel = await page.evaluate(PANEL)
    if SHOTS and width == "1440":
        # THE ANSWER THE PANEL PAINTED, kept beside the captures: what the layer served for the follow's seasons.
        served = await page.evaluate(COMPLETENESS, UNCHECKED)
        (pathlib.Path(SHOTS) / "completeness-silo.json").write_text(
            json.dumps(served["body"], indent=1, ensure_ascii=False), encoding="utf-8")
    cells = set(panel["cells"])
    journal.check(f"{width}: the panel paints « unverified » cells", "unverified" in cells, str(panel))
    journal.check(f"{width}: it paints no « pending » cell for a season no torrent is awaited for",
                  "pending" not in cells, str(panel))
    journal.check(f"{width}: the legend says « {EPISODE_STATE['unverified']} », not « {EPISODE_STATE['pending']} »",
                  EPISODE_STATE["unverified"] in panel["legend"] and EPISODE_STATE["pending"] not in panel["legend"],
                  str(panel))


async def main():
    journal = Journal("R611 — a search that found nothing is not in flight, and its follow says its own next search")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        errors = []
        for width, opener in (("390", open_page), ("1440", open_desktop)):
            context, page = await opener(browser)
            page.on("pageerror", lambda error: errors.append(str(error)))
            await go(page, journal, "acq-searched-nothing-now")
            await read_cards(page, journal, width)
            await shoot(page, f"searched-nothing-now-{width}")
            await go(page, journal, "acq-now-idle")
            await read_empty(page, journal, width)
            await shoot(page, f"now-empty-{width}")
            await go(page, journal, "acq-searched-nothing-follows")
            await read_follow(page, journal, width)
            await shoot(page, f"searched-nothing-follows-{width}")
            await go(page, journal, "acq-panel-unverified-seasons")
            await read_panel(page, journal, width)
            await shoot(page, f"panel-unverified-{width}")
            await go(page, journal, "acq-closed-never-lived")
            card = {one["key"]: one for one in await page.evaluate(CARDS)}.get(NEVER_LIVED)
            journal.check(f"{width}: the closed card that never lived reads « {CLOSED} » alone, no figure, no strip",
                          card is not None and card["chip"] == CLOSED and card["figure"] == "" and not card["strip"],
                          str(card))
            journal.check(f"{width}: it says « {CLOSED} »", card["chip"] == CLOSED, str(card))
            await shoot(page, f"closed-never-lived-{width}", NEVER_LIVED)
            await context.close()
        journal.check("no JS error", not errors, str(errors))
        await browser.close()
    journal.summary()


if __name__ == "__main__":
    asyncio.run(main())
