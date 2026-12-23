"""R-fab-row — the floating « + » never covers a row's revealed « Retirer » (row 836, L6).

The auditor's battery (2026-12-23): on « Suivis » at 390 px, the row under the
« + » swiped open shows its « Retirer » under the button — a finger aiming at
the removal lands on « ajouter un média ». The page's bottom clearance (R-fab)
only holds at full scroll; a row resting anywhere under the button was not
covered by anything.

What this holds, at 390 px, on the named state `acq-follows-list`:

1. a follow row is brought under the « + » (its box meets the button's), the
   « + » drawn;
2. swiped open leftwards, its revealed « Retirer » (`data-action="remove"`)
   shows, and the « + » is not visible (the row resting open owns the bottom
   corner), so a tap at the removal's centre lands on the removal
   (`elementFromPoint`);
3. swiped closed again, the « + » comes back.

Red without the fix: the « + » stays visible over the open row, and
`elementFromPoint` at the removal's centre answers the button.
"""
import asyncio
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from common import ACTED, SETTLED, Journal, browser_channel, chrome_launch_args, open_page
from remove_verb import finger_swipe

from playwright.async_api import async_playwright

FOLLOWS = "acq-follows-list"

# The « + », as drawn: present, not hidden, and visible to a finger.
FAB = """()=>{const fab = document.querySelector('#fab');
  if (!fab || fab.hidden) return null;
  const box = fab.getBoundingClientRect();
  return {left: box.left, right: box.right, top: box.top, bottom: box.bottom,
          visible: getComputedStyle(fab).visibility === 'visible'};}"""

# BRINGS A ROW UNDER THE « + »: the scroller is moved so the first row whose
# middle can reach the button's middle sits there. Answers the row's index and
# its box, or null when no row can be brought there.
UNDER_FAB = """()=>{
  const fab = document.querySelector('#fab').getBoundingClientRect();
  const port = document.querySelector('#port');
  const rows = [...document.querySelectorAll('#view [data-part="swipe"]')];
  const middle = (fab.top + fab.bottom) / 2;
  for (const [index, row] of rows.entries()) {
    const box = row.getBoundingClientRect();
    port.scrollTop += (box.top + box.height / 2) - middle;
    const after = row.getBoundingClientRect();
    if (after.top < fab.bottom && fab.top < after.bottom)
      return {index, x: after.left + after.width / 2, y: after.top + after.height / 2};
  }
  return null;}"""

# THE REVEALED REMOVAL of one row, and what a finger at its centre lands on.
REMOVAL = """(index)=>{
  const row = document.querySelectorAll('#view [data-part="swipe"]')[index];
  const act = row && row.querySelector('[data-part="swipe/action"][data-action="remove"]');
  if (!act) return null;
  const box = act.getBoundingClientRect();
  const x = box.left + box.width / 2, y = box.top + box.height / 2;
  const hit = document.elementFromPoint(x, y);
  return {x, y, width: box.width, onRemoval: !!hit && act.contains(hit),
          hit: hit ? (hit.id || hit.getAttribute('data-part') || hit.tagName) : null};}"""


async def main():
    journal = Journal("R-fab-row — the « + » never covers a row's revealed « Retirer »")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        errors = []
        context, page = await open_page(browser)
        page.on("pageerror", lambda error: errors.append(str(error)))
        answer = await page.evaluate(
            "(id)=>{try{window.__go(id);return null}catch(error){return String(error)}}", FOLLOWS)
        await page.wait_for_timeout(SETTLED)
        await page.evaluate("()=>document.querySelector('#toastx')?.click()")
        await page.wait_for_timeout(ACTED)
        journal.check(f"the named state {FOLLOWS} exists", answer is None, answer or "")

        fab = await page.evaluate(FAB)
        journal.check("the « + » is drawn on « Suivis »", fab is not None and fab["visible"], repr(fab))
        row = await page.evaluate(UNDER_FAB)
        await page.wait_for_timeout(ACTED)
        journal.check("a follow row is brought under the « + »", row is not None, repr(row))
        if row is not None:
            # LEFTWARD: the removal sits in the row's RIGHT drawer, the « + »'s corner.
            await finger_swipe(page, (row["x"] + 100, row["y"]), (row["x"] - 60, row["y"]))
            await page.wait_for_timeout(ACTED)
            removal = await page.evaluate(REMOVAL, row["index"])
            fab = await page.evaluate(FAB)
            journal.check("the swipe reveals the row's « Retirer »",
                          removal is not None and removal["width"] > 0, repr(removal))
            journal.check("while the row rests open the « + » is not visible",
                          fab is None or not fab["visible"], repr(fab))
            journal.check("a tap at the removal's centre lands on the removal, never on the « + »",
                          removal is not None and removal["onRemoval"], repr(removal))
            await finger_swipe(page, (row["x"] - 60, row["y"]), (row["x"] + 100, row["y"]))
            await page.wait_for_timeout(ACTED)
            fab = await page.evaluate(FAB)
            journal.check("the row swiped closed, the « + » comes back",
                          fab is not None and fab["visible"], repr(fab))

        journal.check("no page error", not errors, "; ".join(errors[:3]))
        await context.close()
        await browser.close()
    journal.summary()


if __name__ == "__main__":
    asyncio.run(main())
