"""R183 — B-296: a passage's raw output is FOLDED, and what is absent is said.

THE RULING THIS HOLDS. A run's raw output is diagnosis material: DOIT-1 asks the
interface to speak clear French, and a log line is not that. So the narrative of
a passage is its steps, and the raw output is a secondary disclosure — closed
until someone asks for it.

WHAT IS READ, and each hold is a different claim:

  1. AT REST THE LINES ARE NOT RENDERED. Read on the content itself — its
     `offsetParent` and `checkVisibility()` — NOT as « the `open` attribute is
     absent ». An attribute's absence
     is a claim about markup; whether a reader can SEE the lines is the claim
     B-296 makes, and the two part company the moment anything styles the
     element.
  2. A TAP OPENS IT, by a finger, and what appears is the layer's own
     `outputTail` — verbatim, because it is data displayed and not copy. The
     finger is a real touch at the SUMMARY's centre — the element a reader
     aims at — never a `.click()` on the label inside it, which measures no
     target at all.
  3. `outputTail: null` DRAWS THE SENTENCE, never an empty box. A run recorded
     before output capture existed has no log, and an empty frame reads as
     « nothing happened » — §14 asks the interface to say « inconnue » instead.
  4. NOTHING SCROLLS SIDEWAYS, THE LOG INCLUDED. A raw line is wider than
     390 px, and it WRAPS, broken anywhere: § 12 grants no exception to a log.
     RE-AIMED, said out loud: this hold read « the log block is the one allowed
     to scroll sideways » until the operator ruled the log wraps.
  5. EVERY DOOR ON THE PASSAGE'S PATH IS A FINGER'S SIZE (B-535). The fold's
     summary, the screen's « Retour », and the not-found screen's door back
     to the passages each measure at least 44 px tall at 390 px, read by
     `getBoundingClientRect`.
"""
import asyncio
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from common import ACTED, PROTOTYPE, Journal, SETTLED, open_page, browser_channel, chrome_launch_args

from playwright.async_api import async_playwright

# THE STATES OF A PASSAGE'S SCREEN, by the id `window.__go` takes.
DETAIL = "run-detail"
OPENED = "run-detail-log"
NO_LOG = "run-detail-no-log"

# WHAT THE SCREEN CARRIES.
LOG = "run/log"
TOGGLE = "run/log-toggle"

# WHETHER THE LINES ARE RENDERED AT ALL — the claim, and not the attribute.
# `offsetParent` ALONE IS BLIND TO A NATIVE FOLD, and that was measured: Chrome
# hides a closed `<details>`' content with `content-visibility: hidden`, which
# leaves every box laid out, so `offsetParent` stays non-null over lines nobody
# can see. `checkVisibility()` is the browser's own answer to « can a reader see
# this », and it reads that ancestor; both must say yes.
RENDERED = """(part)=>{
  const node = document.querySelector(`[data-part="${part}"]`);
  if (!node) return null;
  return node.offsetParent !== null && node.checkVisibility();
}"""

# WHAT THE BLOCK HOLDS.
TEXT = """(part)=>{
  const node = document.querySelector(`[data-part="${part}"]`);
  return node ? (node.textContent || '').replace(/[ \\n\\t]+/g, ' ').trim() : null;
}"""

# THE SUMMARY THAT CARRIES A PART, scrolled to, and where its centre is — so a
# real touch lands where a reader aims, and what the finger would hit is named.
AIM_SUMMARY = """(part)=>{
  const label = document.querySelector(`[data-part="${part}"]`);
  const summary = label && label.closest('summary');
  if (!summary) return {found: false};
  summary.scrollIntoView({block: 'center'});
  const box = summary.getBoundingClientRect();
  const x = box.left + box.width / 2, y = box.top + box.height / 2;
  const hit = document.elementFromPoint(x, y);
  return {found: true, x, y, reachable: Boolean(hit) && (hit === summary || summary.contains(hit)),
          covered: hit ? (hit.dataset.part || hit.tagName) : 'nothing'};
}"""

# HOW TALL A TARGET IS, found by a selector — the box a finger has to land in.
TARGET_HEIGHT = """(selector)=>{
  const node = document.querySelector(selector);
  if (!node) return null;
  const box = node.getBoundingClientRect();
  return {height: Math.round(box.height * 10) / 10, width: Math.round(box.width * 10) / 10,
          text: (node.textContent || '').replace(/[ \\n\\t]+/g, ' ').trim()};
}"""

# THE FLOOR A FINGER NEEDS, in CSS pixels.
TOUCH_FLOOR = 44

# THE TARGETS ON A PASSAGE'S PATH, each by the selector that finds it.
FOLD_SUMMARY = 'summary:has([data-part="run/log-toggle"])'
RUN_BACK = '[data-part="screen"][data-key^="run:"] [data-part="screen/back"]'
# RE-AIMED OUT LOUD (the navigation lot, N6): the door is the screen's own
# Retour, a button with no `data-go`.
NOT_FOUND_DOOR = '[data-part="run/not-found"] button'

# A RUN NOBODY HOLDS — a stale link's shape.
UNKNOWN_RUN = "nobody"

# WHAT THE LAYER ANSWERED FOR THE RUN ON SCREEN: its own output, to compare
# against what the fold reveals.
ANSWERED_TAIL = """async ()=>{
  const uid = location.pathname.split('/').pop();
  const answer = await fetch('/api/v1/pipeline/history/' + uid);
  const detail = answer.ok ? await answer.json() : null;
  return detail ? detail.outputTail : null;
}"""

# WHO SCROLLS SIDEWAYS: nothing may, the block included. The screen
# scrolls inside its own viewport, so « the page » is read twice — the document
# and the screen's viewport — and either one spilling sideways is the defect.
SCROLLS = """(part)=>{
  const node = document.querySelector(`[data-part="${part}"]`);
  const spills = (element) => Boolean(element) && element.scrollWidth > element.clientWidth + 1;
  const viewport = document.querySelector('[data-part="screen"][data-open] [data-part="viewport"]');
  return {
    block: node ? spills(node) : null,
    blockCanScroll: node ? ['auto', 'scroll'].includes(getComputedStyle(node).overflowX) : null,
    page: spills(document.scrollingElement) || spills(viewport),
    viewport: Boolean(viewport),
  };
}"""


async def drive(journal, page, state):
    """Drives one named state and holds that the table declares it.

    Args:
        journal: The run's journal.
        page: The prototype's page.
        state: The named state's id.

    Returns:
        Whether the state could be driven.
    """
    try:
        await page.evaluate("(id)=>window.__go(id)", state)
        reached, detail = True, ""
    except Exception as error:  # noqa: BLE001 — the message IS the measurement
        reached, detail = False, str(error).splitlines()[0]
    journal.check(f"{state} is a state the table declares", reached, detail)
    await page.wait_for_timeout(SETTLED)
    return reached


async def main():
    """Reads the fold: closed, opened by a finger, absent, and its scrolling."""
    journal = Journal("R183 — B-296: a passage's raw output is folded, and what "
                      "is absent is said")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        context, page = await open_page(browser)

        # 1 — AT REST, THE LINES ARE NOT RENDERED.
        await drive(journal, page, DETAIL)
        journal.check("the fold is offered", await page.evaluate(RENDERED, TOGGLE) is True,
                      f"{await page.evaluate(RENDERED, TOGGLE)}")
        journal.check("and at rest its lines are NOT rendered",
                      await page.evaluate(RENDERED, LOG) in (False, None),
                      f"{await page.evaluate(RENDERED, LOG)}")

        # 5 — THE FOLD'S SUMMARY AND THE SCREEN'S « RETOUR » ARE A FINGER'S SIZE.
        for claim, selector in (("the fold's summary", FOLD_SUMMARY), ("the run screen's back door", RUN_BACK)):
            box = await page.evaluate(TARGET_HEIGHT, selector)
            journal.check(f"{claim} is at least {TOUCH_FLOOR} px tall",
                          box is not None and box["height"] >= TOUCH_FLOOR, f"{box}")

        # 2 — A TAP OPENS IT, and what appears is the layer's own output.
        aim = await page.evaluate(AIM_SUMMARY, TOGGLE)
        await page.wait_for_timeout(SETTLED)
        aim = await page.evaluate(AIM_SUMMARY, TOGGLE)
        journal.check("the fold is reachable by a finger", bool(aim.get("reachable")), f"{aim}")
        if aim.get("reachable"):
            await page.touchscreen.tap(aim["x"], aim["y"])
        await page.wait_for_timeout(ACTED)
        journal.check("and a tap renders the lines",
                      await page.evaluate(RENDERED, LOG) is True,
                      f"{await page.evaluate(RENDERED, LOG)}")
        tail = await page.evaluate(ANSWERED_TAIL)
        shown = await page.evaluate(TEXT, LOG)
        # THE WHOLE TAIL, not its last characters: a block that dropped the
        # head of the output still ends the same way, and « verbatim » is a
        # claim about every line. Whitespace is collapsed on both sides, since
        # the part is read as text.
        whole = "" if not tail else " ".join(str(tail).replace("\xa0", "\x00").split()).replace("\x00", "\xa0")
        journal.check("what it shows is the run's own output, verbatim and WHOLE",
                      bool(shown) and bool(whole) and shown == whole,
                      f"shown {len(shown or '')} characters, answered {len(whole)}; "
                      f"first difference at {next((index for index, (left, right) in enumerate(zip(shown or '', whole)) if left != right), min(len(shown or ''), len(whole)))}")

        # 4 — NOTHING SCROLLS SIDEWAYS, THE LOG INCLUDED: its lines wrap.
        scrolling = await page.evaluate(SCROLLS, LOG)
        journal.check("the log wraps: its block neither scrolls nor spills sideways",
                      scrolling["blockCanScroll"] is False and scrolling["block"] is False, f"{scrolling}")
        journal.check("and the page itself does not",
                      scrolling["viewport"] and scrolling["page"] is False, f"{scrolling}")

        # 3 — A RUN WITH NO OUTPUT SAYS SO, and draws no empty box.
        await drive(journal, page, NO_LOG)
        said = await page.evaluate(TEXT, LOG)
        toggle = await page.evaluate(RENDERED, TOGGLE)
        journal.check("a passage whose output was not kept says so",
                      bool(said) and "non conservée" in said.lower(), f"{said!r}")
        journal.check("and offers no fold onto an empty box", toggle in (False, None),
                      f"{toggle}")

        # 5 — THE NOT-FOUND DOOR, reached as a stale link reaches it: cold.
        await page.goto(PROTOTYPE.rstrip("/") + "/run/" + UNKNOWN_RUN, wait_until="load")
        await page.evaluate("()=>window.__loadingDone?.()")
        await page.wait_for_timeout(SETTLED)
        box = await page.evaluate(TARGET_HEIGHT, NOT_FOUND_DOOR)
        journal.check(f"the not-found screen's door back to the passages is at least {TOUCH_FLOOR} px tall",
                      box is not None and box["height"] >= TOUCH_FLOOR, f"{box}")

        # AND THE STATE THAT STANDS FOR THE FOLD OPEN renders its lines.
        await drive(journal, page, OPENED)
        journal.check("the opened state really is opened",
                      await page.evaluate(RENDERED, LOG) is True,
                      f"{await page.evaluate(RENDERED, LOG)}")

        await context.close()
        await browser.close()
    journal.summary()


if __name__ == "__main__":
    asyncio.run(main())
