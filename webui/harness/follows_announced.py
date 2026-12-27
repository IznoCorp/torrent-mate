"""A show none of whose episodes has aired reads « Annoncé » with its first episode's date.

THE SERVER SERVES IT (operator, 2026-12-13): a follow whose catalogue holds future episodes only is derived
`announced` — not `unverified`, a verification owed on a show with nothing yet to verify — and its `nextAirDate`
is the first episode's date. The named state `acq-follows-announced` poses one through the mock layer's own dial.

WHAT IT READS, and each fails differently:

  1. THE LAYER SERVES THE FOLLOW `announced`, with the date the dial gave and no count of aired episodes. Held
     first: every hold below is vacuous over a list whose follow still reads another status.
  2. ITS ROW SAYS « Annoncé » AND THE DAY AND MONTH of that date — and not « Non vérifié ».
  3. ANOTHER FOLLOW KEEPS ITS OWN STATUS WORD, so a build that drew « Annoncé » on every card would not pass hold 2.
  4. THE GROUPED MODE gathers it in its own group, its card keeping the chip and the date.
  5. NO ERROR IS RAISED, at either width.

The state is read at a phone's width and at a desktop's; the two captures the pull request carries are taken here,
once the holds are read.
"""

import asyncio
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from common import Journal, SCREENSHOTS, SETTLED, open_page, browser_channel, chrome_launch_args, shot

from playwright.async_api import async_playwright

STATE = "acq-follows-announced"
# The seed's own follow the state's dial turns announced, and the date it gives.
ANNOUNCED = "President Curtis"
FIRST_AIR = "2026-12-25"
# What the row says of it: the word, and the day and month of the date (the media sheets' short month).
WORD = "Annoncé"  # french-ok: the interface's word, which this rule asserts
DAY = "25 déc."  # french-ok: the interface's date, which this rule asserts
GROUP = "Annoncées"  # french-ok: the interface's heading, which this rule asserts
UNVERIFIED_WORD = "Non vérifié"  # french-ok: the interface's word, which this rule asserts

# WHAT THE LAYER HOLDS: each follow's title, status, first air date and aired count.
FOLLOWS = """()=>(window.__followActions?.all() || []).map((one) => ({
  title: one.title, status: one.status, next: one.nextAirDate, aired: one.aired ?? null}))"""

# THE GROUPED MODE, turned on the way a finger turns it: the switch's own button.
GROUPED = """()=>document.querySelector('[data-fmode="group"]')?.click()"""

# WHAT THE GROUPED MODE DRAWS: each section's heading and the cards under it, by title.
SECTIONS = """()=>[...document.querySelectorAll('#view [data-part="section"]')].map((section) => ({
  heading: (section.querySelector('[data-part="section/title"], h2, h3, header')?.textContent || '').replace(/[ \\n\\t]+/g, ' ').trim(),
  text: (section.textContent || '').replace(/[ \\n\\t]+/g, ' ').trim()}))"""

# WHAT ONE ROW SAYS, found by the title its card carries: the visible text of that card.
ROW_OF = """(title)=>{
  const card = [...document.querySelectorAll('#view [data-part="card"]')].find(
    (one) => (one.querySelector('[data-part="card/title"]')?.textContent || '').trim() === title);
  return card ? (card.textContent || '').replace(/[ \\n\\t]+/g, ' ').trim() : null;}"""

# THE CARD (OR ITS SECTION) BROUGHT TO THE TOP OF THE VISIBLE LIST, so that the capture starts on a whole card and shows
# what the rule reads. The sticky tabs cover the scroller's own top: the list's visible top is where they end.
SCROLL_TO = """async ([title, section])=>{
  const card = [...document.querySelectorAll('#view [data-part="card"]')].find(
    (one) => (one.querySelector('[data-part="card/title"]')?.textContent || '').trim() === title);
  const target = section ? card?.closest('[data-part="section"]') : card;
  if (!target) return;
  const top = document.querySelector('.viewtabs')?.getBoundingClientRect().bottom ?? 0;
  let scroller = target.parentElement;
  while (scroller && !/(auto|scroll)/.test(getComputedStyle(scroller).overflowY)) scroller = scroller.parentElement;
  const moved = scroller || document.scrollingElement;
  moved.style.scrollBehavior = 'auto';
  // AS MANY PASSES AS THE LIST NEEDS: a row measured as it scrolls in moves what lies below it.
  for (let pass = 0; pass < 4; pass += 1) {
    moved.scrollTop += target.getBoundingClientRect().top - top - 8;
    await new Promise((resolve) => setTimeout(resolve, 150));
  }}"""

# A DESKTOP WINDOW, OUT OF THE FRAME the phone mock-up draws on a wide window (as `desktop_library.py` reads it).
OUT_OF_FRAME = "try{localStorage.setItem('tm-desktop-switch','out-of-the-frame')}catch(e){}"
DESKTOP = {
    "viewport": {"width": 1280, "height": 800},
    "device_scale_factor": 1,
    "is_mobile": False,
    "has_touch": False,
}
# THE DESKTOP CAPTURE KEEPS THE MAIN COLUMN: the side menu's footer says which build the host serves, and nothing here.
MAIN_COLUMN = {"x": 288, "y": 0, "width": 992, "height": 800}
# THE DESIGN NOTE'S TOAST covers the foot of the list on the host that serves the maquette: closed before a capture.
CLOSE_THE_NOTE = """()=>document.querySelector('#toastx')?.click()"""


async def capture_card(page, name, clip, section):
    """Captures the announced card, brought into view, the design note closed.

    Args:
        page: The Playwright page.
        name: The capture's name.
        clip: The part of the window captured, or `None` for the whole of it.
        section: Whether the section holding the card is brought into view, rather than the card.
    """
    await page.evaluate(CLOSE_THE_NOTE)
    await page.evaluate(SCROLL_TO, [ANNOUNCED, section])
    await page.wait_for_timeout(SETTLED)
    if clip is None:
        await shot(page, name)
        return
    SCREENSHOTS.mkdir(parents=True, exist_ok=True)
    await page.screenshot(path=str(SCREENSHOTS / f"{name}.png"), clip=clip)


async def read(browser, journal, label, clip=None, out_of_frame=False, **context_options):
    """Reads the state at one width, then captures it.

    Args:
        browser: A launched Playwright browser.
        journal: The rule's journal.
        label: The width's name, for the checks and the capture.
        clip: The part of the window the captures keep, or `None` for the whole of it.
        out_of_frame: Whether the window leaves the phone mock-up (a desktop's).
        **context_options: The browser context's overrides (the desktop's).
    """
    context, page = await open_page(browser, **context_options)
    if out_of_frame:
        await context.add_init_script(OUT_OF_FRAME)
        await page.reload(wait_until="load")
        await page.evaluate("()=>window.__loadingDone?.()")
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))

    await page.evaluate("(id)=>window.__go(id)", STATE)
    await page.wait_for_timeout(SETTLED)
    await page.wait_for_timeout(SETTLED)

    follows = await page.evaluate(FOLLOWS)
    posed = [one for one in follows if one["status"] == "announced"]
    journal.check(
        f"{label}: the layer serves exactly the follow the state poses announced, with its first air date",
        [(one["title"], one["next"], one["aired"]) for one in posed] == [(ANNOUNCED, FIRST_AIR, None)],
        str(posed))

    row = await page.evaluate(ROW_OF, ANNOUNCED)
    journal.check(f"{label}: the announced follow is drawn in the list", row is not None and ANNOUNCED in row, str(row))
    journal.check(
        f"{label}: and its row says « {WORD} » with the day and month of its first episode",
        row is not None and WORD in row and DAY in row, str(row))
    journal.check(
        f"{label}: and never « {UNVERIFIED_WORD} »", row is not None and UNVERIFIED_WORD not in row, str(row))

    other = next((one["title"] for one in follows if one["status"] == "up_to_date" and one["aired"] is not None), None)
    other_row = await page.evaluate(ROW_OF, other) if other else None
    journal.check(
        f"{label}: another follow keeps its own word, « {WORD} » is not on every card",
        other_row is not None and WORD not in other_row, f"{other}: {other_row}")

    await capture_card(page, f"follows-announced-list-{label}", clip, False)

    await page.evaluate(GROUPED)
    await page.wait_for_timeout(SETTLED)
    sections = await page.evaluate(SECTIONS)
    own = [one for one in sections if ANNOUNCED in one["text"]]
    journal.check(
        f"{label}: the grouped mode gathers it in a section of its own, its card keeping the date",
        len(own) == 1 and own[0]["heading"] == GROUP and DAY in own[0]["text"], str(own))
    await capture_card(page, f"follows-announced-group-{label}", clip, True)

    journal.check(f"{label}: and drawing the list raises no error", not errors, str(errors))
    await context.close()


async def main():
    journal = Journal("A show none of whose episodes has aired reads announced")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        await read(browser, journal, "mobile")
        await read(browser, journal, "desktop", clip=MAIN_COLUMN, out_of_frame=True, **DESKTOP)
        await browser.close()
    journal.summary()


if __name__ == "__main__":
    asyncio.run(main())
