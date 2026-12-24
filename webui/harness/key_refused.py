"""Row 948 — a tracker that refuses the key is said on the card and on the follow, in one sentence.

Before: a search every tracker answered by refusing the key drew a blocked card with no reason in
« À traiter », and « Suivis » said « La dernière recherche n'a rien conclu », the words of an outage;
only the Trackers screen said the refusal, and only once the tracker was switched off.

1. `acq-key-refused-todo`: the card stands on « cherché » and says the tracker refuses the key, naming it;
2. `acq-key-refused-follows`: the follow says the SAME sentence, never the inconclusive one;
3. both at 390 px, where the operator reads them.

Red before the fix: neither sentence is drawn (the reason has no words, the follow says « rien conclu »).
"""

import asyncio
import json
import pathlib

from common import SETTLED, Journal, browser_channel, chrome_launch_args, open_page
from playwright.async_api import async_playwright

SOURCE = pathlib.Path(__file__).resolve().parents[1] / "design/src"
WORDS = json.loads((SOURCE / "i18n/fr.json").read_text(encoding="utf-8"))
# The tracker the named states pose, invented.
TRACKER = "Northwind"
# The follow they pose it on.
FOLLOWED = "Wicker"
SAID = WORDS["surfaces"]["ladder"]["searchReasons"]["tracker_key_refused"].replace("{{tracker}}", TRACKER)
INCONCLUSIVE = WORDS["screens"]["acquisition"]["searchInconclusive"]
# The text of the posed follow's own card, wherever the tab draws it.
CARD_TEXT = """(title) => {
  const cards = [...document.querySelectorAll('#view article, #view [data-part$="card"], #view li')];
  const own = cards.filter((one) => (one.textContent ?? '').includes(title));
  own.sort((a, b) => (a.textContent ?? '').length - (b.textContent ?? '').length);
  return own[0]?.textContent?.replace(/\\s+/g, ' ').trim() ?? '';
}"""


async def enter(page, state):
    """Drives a named state; returns the error it raised, or None."""
    answer = await page.evaluate(
        f"()=>{{try{{window.__go('{state}');return null}}catch(error){{return String(error)}}}}"
    )
    await page.wait_for_timeout(SETTLED)
    # The queue and the follows are read again after the pose: wait for their cards, not a fixed time.
    await page.wait_for_function(
        f"() => (document.querySelector('#view')?.textContent ?? '').includes({FOLLOWED!r})", timeout=5_000
    )
    return answer


async def main():
    journal = Journal("Row 948 — a refused tracker key, said on the card and on the follow")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        context, page = await open_page(browser)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        await page.set_viewport_size({"width": 390, "height": 844})

        answer = await enter(page, "acq-key-refused-todo")
        text = await page.evaluate(CARD_TEXT, FOLLOWED)
        journal.check(f"À traiter: the card says « {SAID} »", answer is None and SAID in text, answer or text[:600])

        answer = await enter(page, "acq-key-refused-follows")
        text = await page.evaluate(CARD_TEXT, FOLLOWED)
        journal.check(
            f"Suivis: the follow says the same « {SAID} », never « {INCONCLUSIVE} »",
            answer is None and SAID in text and INCONCLUSIVE not in text,
            answer or text[:300],
        )

        journal.check("no JS error", not errors, str(errors))
        await context.close()
        await browser.close()
    journal.summary()


if __name__ == "__main__":
    asyncio.run(main())
