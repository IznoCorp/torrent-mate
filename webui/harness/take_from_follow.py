"""R225 — a found release is taken from its follow's sheet, which says when it will be taken anyway.

What waits to be taken leaves « En cours »; the act stays on the follow's sheet,
and the sheet says what the machine will do without it: « trouvé, récupéré à la
prochaine passe, à <heure> » when the server states the next search, or « trouvé,
sans recherche automatique programmée » when it states none.

WHAT IT HOLDS, on the real world at rest, for the first release the queue holds
to be taken of a medium the operator follows:

  the sentence  the follow's sheet reads the server's `nextSearch`: the instant's
                clock time, or the none-scheduled sentence when it is null. The
                cadence is never the source of the hour.
  the act       the same sheet offers « Récupérer maintenant » for that title.
  the take      a tap sends THAT FOLLOW's grab — `grabForFollow`, at the
                follow's own address, the backend's « claim now » — and the
                sheet opened again on that title no longer carries the sentence.
                RE-AIMED OUT LOUD: it counted `takeQueued`, an operation the
                backend never served; the per-follow grab is the one it does.

WHAT IT DOES NOT READ: the queue's optimistic move on the tap (R123's), or the
panel's other actions.
"""
import asyncio

from common import ACTED, KEY_OF_JS, PANEL_IN, SETTLED, Journal, open_page, browser_channel, chrome_launch_args
from playwright.async_api import async_playwright

SENTENCE = "récupéré à la prochaine passe, à "  # french-ok: the sheet's own words, asserted present

# The next slot of a daily cron « M H1,H2 * * * » after the page's clock, read
# independently of the interface's own derivation.
NEXT_SLOT = """() => {
  const status = window.__queries.getQueryData(["/api/v1/acquisition/status"]);
  const matched = /^(\\d+)\\s+([\\d,]+)\\s+\\*\\s+\\*\\s+\\*$/.exec(String(status?.cadence ?? "").trim());
  if (!matched) return null;
  const minute = Number(matched[1]);
  const hours = matched[2].split(",").map(Number).sort((a, b) => a - b);
  const now = new Date();
  const hour = hours.find((one) => one > now.getHours()
    || (one === now.getHours() && minute > now.getMinutes())) ?? hours[0];
  return { hour, minute: String(minute).padStart(2, "0") };
}"""

# The sentence the sheet owes the server's `nextSearch`, worded by the page's own
# catalogue: none scheduled when it is null, else the instant's clock time.
NEXT_SENTENCE = """() => {
  const next = window.__queries.getQueryData(["/api/v1/acquisition/status"])?.nextSearch ?? null;
  if (next === null) return window.__i18n.t("panels.follow.foundNoNextPass");
  const at = new Date(next);
  return window.__i18n.t("panels.follow.foundNextPassAt", { at: window.__i18n.t("surfaces.clock.timeOfDay",
    { hour: at.getHours(), minute: String(at.getMinutes()).padStart(2, "0") }) });
}"""

SHEET = """() => {
  const sheet = document.querySelector('#sheetin');
  const take = [...document.querySelectorAll('#sheetin [data-part="sheet/action"]')]
    .find((one) => 'take' in one.dataset);
  return { text: sheet ? sheet.innerText.replace(/[ \\n\\t]+/g, ' ') : '', take: take ? take.dataset.take : null };
}"""

# THE FOLLOW IS ADDRESSED BY ITS MEDIUM'S KEY (K3-G1), read off the follows' own answer.
SENT = "async (title) => {" + KEY_OF_JS + """
  const follow = (await (await fetch('/api/v1/acquisition/followed')).json()).find((one) => one.title === title);
  const key = follow ? keyOf(follow) : null;
  return (window.__mocks?.answered?.() || [])
    .filter((call) => call.operationId === "grabForFollow" && call.method === "POST"
      && decodeURIComponent(call.path) === `/api/v1/acquisition/followed/${key}/grab`).length; }"""


async def open_follow(page, title):
    """Raises the follow's sheet about a title, and reads it."""
    await page.evaluate("()=>window.__panel?.close?.()")
    await page.wait_for_timeout(SETTLED)
    await page.evaluate("(title)=>window.__panel.produce('media', title)", title)
    await page.wait_for_timeout(PANEL_IN + SETTLED)
    return await page.evaluate(SHEET)


async def main():
    """Runs the rule."""
    journal = Journal("R225 — a found release is taken from its follow's sheet")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        context, page = await open_page(browser)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        await page.evaluate("()=>window.__go('acq-follows-list')")
        await page.wait_for_timeout(SETTLED)

        takeable = await page.evaluate("""()=>{
          const followed = (window.__followActions?.all() || []).map((one) => one.title);
          return (window.__queue?.().takeable || []).map((one) => one.title)
            .filter((title) => followed.includes(title));}""")
        journal.check("the queue holds a release of a followed medium to be taken, so the walk has a subject",
                      bool(takeable), str(takeable))
        title = takeable[0] if takeable else ""
        slot = await page.evaluate(NEXT_SLOT)
        journal.check("the scheduler's cadence is read", slot is not None, str(slot))
        expected = await page.evaluate(NEXT_SENTENCE)

        read = await open_follow(page, title)
        journal.check(f"« {title} »'s sheet states the next search the server answers",
                      expected in read["text"], f"{expected} — {read['text'][:240]}")
        journal.check(f"« {title} »'s sheet offers « Récupérer maintenant »",
                      read["take"] == title, str(read["take"]))

        before = await page.evaluate(SENT, title)
        await page.evaluate("""()=>[...document.querySelectorAll('#sheetin [data-part="sheet/action"]')]
          .find((one) => 'take' in one.dataset)?.click()""")
        await page.wait_for_timeout(ACTED + SETTLED)
        after = await page.evaluate(SENT, title)
        journal.check("the tap sends that follow's grab", after == before + 1, f"{before} → {after}")
        again = await open_follow(page, title)
        journal.check("the sheet opened again no longer says it waits for the next pass",
                      SENTENCE not in again["text"], again["text"][:240])

        journal.check("no JS error", not errors, str(errors))
        await context.close()
        await browser.close()
    journal.summary()


if __name__ == "__main__":
    asyncio.run(main())
