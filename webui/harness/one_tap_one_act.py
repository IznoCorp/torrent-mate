"""Taps that keep coming on one act write ONCE, for the medium the first one aimed at.

Played on dev and by an independent reader (2026-12-26): three taps on « Ajouter » 600 ms apart asked for two films,
five asked for three. Each tap waited long enough for what the last one had uncovered: the act closed its panel, the
next tap opened the next film's, and the one after hit its « Ajouter ». `lib/tap-guard.ts` holds the page's side.

WHAT IT READS, with real touches over CDP on the built interface, each from a fresh state:

  1. EVERY ACT A PANEL CARRIES THAT WRITES AND LEAVES THE PLACE TO ANOTHER MEDIUM: « Ajouter » and « Pas intéressé »
     in Découvrir, « Chercher maintenant », « Ne plus chercher » and « Retirer de la liste » in Suivis. A burst sends
     exactly one write, and it names the first medium. The writes are read at `fetch`, whoever answers them.
  2. A PERSON GOING FAST LOSES NOTHING: open, « Ajouter », open the next card, « Ajouter », 550 ms apart.
  3. NOR AT ONE PLACE AFTER A PAUSE: the card a burst's place opened is acted in once the finger has rested.
  4. A KEY IS NO FINGER: « Ajouter » from the keyboard, right after a burst, writes.
  5. NO TAP ACTS ON WHAT CAME UNDER IT (replayed on dev, 2026-12-26): a list that closes up brings the next card's own
     « Marquer comme vu » under the finger, and a message its « Annuler ». A burst marks
     one card and undoes nothing; « Annuler » is taken once the finger has rested.
  6. A TAP THAT IS NOT TAKEN SHOWS NO SIGN OF IT (seen on dev, 2026-12-26: « Retirer de la liste » dimmed under two
     taps 200 ms apart and asked nothing). While the panel slides, no control wears the pressed state under the
     finger; once it is still, the same tap dims the button and removes the follow, once.

By default the bursts slower than a panel's slide, where the defect lived, and one faster. `TM_TAPS=all` plays the
whole grid, 2, 3 and 5 taps at seven gaps, and prints each count.
"""
import asyncio
import os
import pathlib
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from common import Journal, browser_channel, chrome_launch_args, open_page

from playwright.async_api import async_playwright

DISCOVER = {"page": "discover", "phase": "ready"}
FOLLOWS = {"page": "acq", "phase": "ready", "acqTab": "follows"}
DISCOVER_CARD = '#view [data-part="suggestion/wrap"]'
FOLLOW_CARD = '#view [data-part="card"]'

# WHERE THE ACT IS, by the attribute its verb answers, and the write it sends.
ACTS = [
    ("Ajouter", DISCOVER, DISCOVER_CARD, "Ajouter", "POST"),  # french-ok: the button's words, from fr.json
    ("Pas intéressé", DISCOVER, DISCOVER_CARD, "Pas intéressé", "POST"),  # french-ok: the button's words, from fr.json
    ("Chercher maintenant", FOLLOWS, FOLLOW_CARD, "Chercher maintenant", "POST"),  # french-ok: the button's words
    ("Ne plus chercher", FOLLOWS, FOLLOW_CARD, "Ne plus chercher", "PATCH"),  # french-ok: the button's words
    ("Retirer", FOLLOWS, FOLLOW_CARD, "Retirer", "DELETE"),  # french-ok: the button's words, from fr.json
]
WHOLE_GRID = [(count, gap) for count in (2, 3, 5) for gap in (100, 180, 250, 400, 500, 600, 800)]
BURSTS = WHOLE_GRID if os.environ.get("TM_TAPS") == "all" else [(3, 250), (5, 500), (3, 600), (5, 600), (5, 800)]

# How long the panel is left to arrive before the burst: more than its slide, and more than a chain's pause.
ARRIVED_MS = 1100
# What a person going fast leaves between two taps: just over the panel's slide.
FAST_MS = 550
# A finger that rested: over the guard's chain.
RESTED_MS = 1100

AIM = """([selector, words])=>{
  const one = [...document.querySelectorAll(selector)]
    .filter((node) => !words || (node.textContent || '').includes(words))
    .find((node) => {
      const box = node.getBoundingClientRect();
      return box.width > 0 && box.top > 60 && box.bottom < 790;});
  if (!one) return null;
  const box = one.getBoundingClientRect();
  return {x: box.left + box.width / 2, y: box.top + box.height / 2};}"""

FRESH = """(state)=>{
  window.__reset();
  applyState(state);
  window.__store.write({sugMode: 'list'});
  window.__store.touch();
  document.querySelector('#toastx')?.click();}"""

# THE WRITES, SEEN AT `fetch`: a mock, a refusal or an outage answers after this.
WATCH_WRITES = """()=>{
  window.__writes = [];
  const asked = window.fetch;
  window.fetch = function (input, options) {
    const method = (options?.method || input?.method || 'GET').toUpperCase();
    const address = typeof input === 'string' ? input : (input.url || String(input));
    if (method !== 'GET') {
      const seen = {method, address: address.replace(location.origin, ''), body: String(options?.body || '')};
      window.__writes.push(seen);
      if (input instanceof Request) void input.clone().text().then((text) => { seen.body = text; });
    }
    return asked.apply(this, arguments);
  };}"""


# THE NEXT CARD'S OWN BUTTON, where the list closes up under the finger.
SEEN_BUTTON = '#view [data-closure-seen]'
# The named state whose list holds two closures, each with its button.
TODO = "acq-closure-two-one-title"


class Finger:
    """One finger on the page, tapping by real touch events."""

    def __init__(self, page, session):
        """Binds the finger to a page.

        Args:
            page: The page.
            session: Its CDP session.
        """
        self.page = page
        self.session = session

    async def tap(self, at):
        """Taps a place: down, 30 ms, up.

        Args:
            at: The place, `x` and `y`.
        """
        await self.session.send("Input.dispatchTouchEvent",
                                {"type": "touchStart", "touchPoints": [{"x": at["x"], "y": at["y"], "id": 1}]})
        await asyncio.sleep(0.03)
        await self.session.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})

    async def burst(self, at, count, gap):
        """Taps a place several times, evenly, from landing to landing.

        Args:
            at: The place.
            count: How many taps.
            gap: The milliseconds between two landings.
        """
        began = time.perf_counter()
        for number in range(count):
            wait = began + number * gap / 1000 - time.perf_counter()
            if wait > 0:
                await asyncio.sleep(wait)
            await self.tap(at)
        await self.page.wait_for_timeout(700)


async def open_act(page, finger, state, card, words):
    """Shows a list afresh, opens its first card's panel and finds the act in it.

    Args:
        page: The page.
        finger: The finger.
        state: The state the list is read in.
        card: The card's selector.
        words: The act's words.

    Returns:
        The act's place, or None when the panel does not carry it.
    """
    await page.evaluate(FRESH, state)
    await page.wait_for_timeout(900)
    first = await page.evaluate(AIM, [card, None])
    if first is None:
        return None
    # LOW IN THE CARD, where no other control of its own stands.
    await finger.tap({"x": first["x"], "y": first["y"] + 20})
    await page.wait_for_timeout(ARRIVED_MS)
    return await page.evaluate(AIM, ['#sheetin [data-part="sheet/action"]', words])


# WHAT THE FINGER PRESSES, AND HOW IT IS DRAWN: every control the browser holds `:active`, with its opacity.
PRESSED = """()=>[...document.querySelectorAll('button:active, a:active, [data-panel]:active')]
  .map((one) => ({words: (one.textContent || '').trim().slice(0, 30), opacity: Number(getComputedStyle(one).opacity)}))"""


async def press(finger, at):
    """Holds a finger down long enough for its press to be drawn, reads what is drawn, and lifts it.

    Args:
        finger: The finger.
        at: The place.

    Returns:
        The controls pressed, with their opacity.
    """
    await finger.session.send("Input.dispatchTouchEvent",
                              {"type": "touchStart", "touchPoints": [{"x": at["x"], "y": at["y"], "id": 1}]})
    await asyncio.sleep(0.14)
    pressed = await finger.page.evaluate(PRESSED)
    await finger.session.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    return pressed


async def refused_press_shows_nothing(page, finger, journal):
    """« Retirer de la liste » pressed while its panel arrives, twice, then once it is still.

    Args:
        page: The page.
        finger: The finger.
        journal: Where the holds are recorded.
    """
    act = await open_act(page, finger, FOLLOWS, FOLLOW_CARD, "Retirer")  # french-ok: the button's words
    await page.evaluate(FRESH, FOLLOWS)
    await page.wait_for_timeout(900)
    card = await page.evaluate(AIM, [FOLLOW_CARD, None])
    await writes_of(page)
    await finger.tap({"x": card["x"], "y": card["y"] + 20})
    await page.wait_for_timeout(180)
    first = await press(finger, act)
    second = await press(finger, act)
    refused = await writes_of(page)
    journal.check("« Retirer » pressed twice while its panel arrives asks nothing", not refused,
                  f"{[one['address'] for one in refused]}")
    journal.check("and no control under the finger is dimmed as if it had been taken",
                  len(first + second) > 0 and all(one["opacity"] == 1 for one in first + second),
                  f"{first} then {second}")
    await page.wait_for_timeout(RESTED_MS)
    taken = await press(finger, act)
    await page.wait_for_timeout(700)
    seen = await writes_of(page)
    journal.check("the panel still, the same press is worn and removes the follow, once",
                  any("Retirer" in one["words"] and one["opacity"] < 1 for one in taken)  # french-ok: the button's words
                  and [one["method"] for one in seen] == ["DELETE"],
                  f"{taken}, {[one['method'] + ' ' + one['address'] for one in seen]}")


async def writes_of(page):
    """The writes seen since the last reading.

    Args:
        page: The page.

    Returns:
        Them, emptied.
    """
    return await page.evaluate("()=>window.__writes.splice(0)")


async def main():
    """Plays the bursts, the fast person and the keyboard."""
    journal = Journal("one tap is one act, at any pace")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        context, page = await open_page(browser)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        await page.evaluate(WATCH_WRITES)
        finger = Finger(page, await context.new_cdp_session(page))

        for name, state, card, words, method in ACTS:
            aimed = None
            for count, gap in BURSTS:
                act = await open_act(page, finger, state, card, words)
                if act is None:
                    journal.check(f"« {name} » is in the panel", False, "no such act under a finger")
                    break
                await writes_of(page)
                await finger.burst(act, count, gap)
                seen = await writes_of(page)
                # THE FIRST MEDIUM: what one write alone named, on the first burst, is what every burst names.
                subject = [one["method"] + " " + one["address"] + " " + one["body"][:120] for one in seen]
                aimed = aimed or subject[:1]
                journal.check(f"« {name} » {count} taps {gap} ms apart: one write, for the first medium",
                              len(seen) == 1 and seen[0]["method"] == method and subject == aimed,
                              f"{len(seen)} write(s): {subject}")

        await refused_press_shows_nothing(page, finger, journal)

        # A PERSON GOING FAST: four taps, each on what they see, at two places.
        act = await open_act(page, finger, DISCOVER, DISCOVER_CARD, "Ajouter")  # french-ok: the button's words
        await writes_of(page)
        await finger.tap(act)
        await page.wait_for_timeout(FAST_MS)
        await finger.tap(await page.evaluate(AIM, [DISCOVER_CARD, None]))
        await page.wait_for_timeout(FAST_MS)
        await finger.tap(await page.evaluate(
            AIM, ['#sheetin [data-part="sheet/action"]', "Ajouter"]))  # french-ok: the button's words
        await page.wait_for_timeout(700)
        seen = await writes_of(page)
        journal.check("open, add, open the next card, add, at two places: both films are asked for",
                      len({one["body"] for one in seen}) == 2 and len(seen) == 2, f"{[one['body'][:60] for one in seen]}")

        # ONE PLACE, AND A PAUSE before acting in what the burst opened.
        act = await open_act(page, finger, DISCOVER, DISCOVER_CARD, "Ajouter")  # french-ok: the button's words
        await writes_of(page)
        await finger.burst(act, 3, 600)
        await page.wait_for_timeout(RESTED_MS)
        await finger.tap(act)
        await page.wait_for_timeout(700)
        seen = await writes_of(page)
        journal.check("the same place after a pause: the panel now there is acted in",
                      len({one["body"] for one in seen}) == 2 and len(seen) == 2, f"{[one['body'][:60] for one in seen]}")

        # A KEY, in the panel a burst opened and may not act in.
        act = await open_act(page, finger, DISCOVER, DISCOVER_CARD, "Ajouter")  # french-ok: the button's words
        await writes_of(page)
        await finger.burst(act, 3, 600)
        await page.evaluate("""()=>[...document.querySelectorAll('#sheetin [data-part="sheet/action"]')]
          .find((one) => (one.textContent || '').includes('Ajouter'))?.focus()""")  # french-ok: the button's words
        await page.keyboard.press("Enter")
        await page.wait_for_timeout(700)
        seen = await writes_of(page)
        journal.check("a key right after a burst is taken",
                      len({one["body"] for one in seen}) == 2 and len(seen) == 2, f"{[one['body'][:60] for one in seen]}")

        # A LIST THAT CLOSES UP: the next card's button takes the place of the one tapped.
        for count, gap in ((2, 250), (2, 500), (3, 500), (3, 800)):
            await page.evaluate("(id)=>window.__go(id)", TODO)
            await page.wait_for_timeout(900)
            offered = await page.evaluate("""(selector)=>{
              const all = document.querySelectorAll(selector);
              all[0]?.scrollIntoView({block: 'center', behavior: 'instant'});
              return all.length;}""", SEEN_BUTTON)
            await page.wait_for_timeout(300)
            act = await page.evaluate(AIM, [SEEN_BUTTON, None])
            if act is None or offered < 2:
                journal.check("two cards offer « Marquer comme vu »", False,  # french-ok: the button's words
                              f"{offered} offered")
                break
            await writes_of(page)
            await finger.burst(act, count, gap)
            seen = await writes_of(page)
            journal.check(f"« Marquer comme vu » {count} taps {gap} ms apart: one card, never the next",
                          len(seen) == 1, f"{[one['address'] for one in seen]}")

        # A MESSAGE THAT ARRIVES UNDER THE FINGER: its « Annuler » is not what the burst was for.
        act = await open_act(page, finger, DISCOVER, DISCOVER_CARD, "Pas intéressé")  # french-ok: the button's words
        await writes_of(page)
        await finger.tap(act)
        await page.wait_for_timeout(500)
        undo = await page.evaluate(AIM, ["#toast button", "Annuler"])  # french-ok: the button's words
        journal.check("the rejection offers « Annuler »", undo is not None, str(undo))
        if undo is not None:
            await page.wait_for_timeout(RESTED_MS)
            await writes_of(page)
            await finger.tap(undo)
            await page.wait_for_timeout(700)
            rested = await writes_of(page)
            journal.check("« Annuler » after a pause is taken", [one["method"] for one in rested] == ["DELETE"],
                          f"{rested}")
            # AND IN A CHAIN AT THAT PLACE, it is not: the taps begin before the message lands.
            await page.evaluate(FRESH, DISCOVER)
            await page.wait_for_timeout(900)
            await writes_of(page)
            chain = asyncio.create_task(finger.burst(undo, 3, 400))
            await page.evaluate("""()=>setTimeout(()=>window.__toast.show(
              {message: 'x', undo: () => { window.__undone = true; }}), 200)""")
            await chain
            undone = await page.evaluate("()=>window.__undone === true")
            journal.check("« Annuler » that arrives under a chain is not taken", not undone, str(undone))

        await browser.close()
    journal.summary(errors)


if __name__ == "__main__":
    asyncio.run(main())
