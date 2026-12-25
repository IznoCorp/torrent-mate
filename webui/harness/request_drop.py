"""R1016 — « Abandonner la demande »: a one-off request nothing was grabbed for is dropped where the person stands.

A season asked once from a sheet (a follow of scope `request`) had no way out before it grabbed: its « En cours »
card offered « Suivre » alone, and its journey no cancel. The act is the server's existing `deleteFollow`: its asker
leaves the request, the last one leaving removes it softly — nothing is downloaded, nothing is deleted — and the queue
lists its card no more. A confirmation that names the request comes first (NE-DOIT-PAS-6).

Walked by finger, at 390 px and as a desktop window (1440), on the named states that pose « Les aventures de Tintin »
S03 asked once, nothing grabbed:

1. `acq-card-request-pending`: the card's foot offers « Abandonner la demande », carrying the request's key; the
   followed card beside it (« Silo ») offers no such act — the act is the one-off's;
2. the tap opens a confirmation naming the request and saying nothing was downloaded and nothing is deleted;
   nothing is written; cancelling closes it, writes nothing, and the card stays;
3. confirming is answered by `deleteFollow` alone, and the card leaves « En cours »;
4. `sheet-journey-request-pending`: the journey sheet offers the same act; confirming there is answered by
   `deleteFollow` alone, and the sheet closes with the card it spoke of.

WHAT IT DOES NOT READ: the refusals, the held and failed answers, the act absent without the right or for another
account (vitest, `request-drop.test.ts`).

`TM_SHOTS` names a folder the captures are written to, one per state and width:
`acq-card-request-pending-390.png`, `sheet-journey-request-pending-1440.png`, …

Red when the card's foot or the journey loses the act, or when the confirmation sends anything but `deleteFollow`.
"""

import asyncio
import json
import os
import pathlib

from common import PANEL_IN, SETTLED, Journal, browser_channel, chrome_launch_args, open_desktop, open_page, ready
from playwright.async_api import async_playwright

SOURCE = pathlib.Path(__file__).resolve().parents[1] / "design/src"
WORDS = json.loads((SOURCE / "i18n/fr.json").read_text(encoding="utf-8"))["verbs"]["acquisition"]["requestDrop"]
LABEL = WORDS["act"]
NOTHING = WORDS["bodyAfter"]
ONE_OFF = "Les aventures de Tintin"
FOLLOWED = "Silo"
CARD_STATE = "acq-card-request-pending"
SHEET_STATE = "sheet-journey-request-pending"
OPERATION = "deleteFollow"
SHOTS = os.environ.get("TM_SHOTS")
# How long an answer is let to arrive once the page says it is quiet: a ceiling, never a wait.
ARRIVAL_CEILING = 5000

WRITES = """(before) => window.__mocks.answered().slice(before).filter((call) => call.method !== 'GET')
  .map((call) => `${call.operationId} ${call.status}`)"""
COUNT = """() => window.__mocks.answered().length"""
# The card's foot that drops the request, by the card's title: its words and the key it carries.
FOOT = """(title) => { const foot = document.querySelector(`#view [data-part="card/foot"][data-request-drop="${title}"]`);
  return foot ? { text: foot.textContent.trim(), key: foot.getAttribute('data-follow-key') ?? '' } : null; }"""
LISTED = """(title) => [...document.querySelectorAll('#view [data-part="card/title"]')]
  .some((one) => one.textContent === title)"""
DIALOG = """() => document.querySelector('[data-part="dialog"][data-open]')?.textContent ?? null"""
DIALOG_OPEN = """() => !!document.querySelector('[data-part="dialog"][data-open]')"""
SHEET_ACT = """() => { const act = [...document.querySelectorAll('#sheet[data-open] [data-part="sheet/action"]')]
  .find((one) => one.hasAttribute('data-request-drop'));
  return act ? { text: act.textContent.trim(), key: act.getAttribute('data-follow-key') ?? '' } : null; }"""
SHEET_OPEN = """() => !!document.querySelector('#sheet[data-open] #sheetin [data-part="sheet/title"]')"""
CONFIRM = """() => { const button = document.querySelector('[data-part="dialog"][data-open] [data-part="dialog/button"][data-tone="danger"]');
  if (!button) return false; button.click(); return true; }"""
CANCEL = """() => { const button = document.querySelector('[data-part="dialog"][data-open] [data-part="dialog/button"]:not([data-tone="danger"])');
  if (!button) return false; button.click(); return true; }"""


async def until(page, condition, argument=None):
    """Waits until a condition holds in the page, up to the ceiling, then until the page is quiet.

    Args:
        page: The page.
        condition: A function of the page, as a string.
        argument: What it is given.

    Returns:
        True when it held, False when the ceiling came first — the check that follows says so.
    """
    try:
        await page.wait_for_function(condition, arg=argument, timeout=ARRIVAL_CEILING)
        held = True
    except Exception:  # the ceiling came first: the caller's check reads what the page holds
        held = False
    await ready(page)
    return held


async def go(page, journal, state, width, arrived):
    """Asks for a named state and waits for the page's own word that it arrived.

    Args:
        page: The page.
        journal: The rule's journal.
        state: The named state's id.
        width: The window's width, for the verdicts' names.
        arrived: The condition that says the state's surface is drawn.
    """
    answer = await page.evaluate("(id)=>{try{window.__go(id);return null}catch(error){return String(error)}}", state)
    journal.check(f"{width}: the named state {state} exists", answer is None, answer or "")
    await page.wait_for_timeout(max(SETTLED, PANEL_IN))
    await ready(page)
    await until(page, arrived)


async def shoot(page, name):
    """Writes the capture of the page as it stands, when a folder is named.

    Args:
        page: The page.
        name: The capture's file name, without its extension.
    """
    if not SHOTS:
        return
    if await page.locator("#toastx").count():
        await page.evaluate("()=>document.querySelector('#toastx')?.click()")
        await ready(page)
    await page.mouse.move(0, 0)
    await ready(page)
    await page.screenshot(path=str(pathlib.Path(SHOTS) / f"{name}.png"))


async def confirm_answered(page, journal, width, where):
    """Confirms the open dialog and reads that `deleteFollow` alone answered it.

    Args:
        page: The page.
        journal: The rule's journal.
        width: The window's width.
        where: Where the act was tapped, for the verdict's name.
    """
    before = await page.evaluate(COUNT)
    confirmed = await page.evaluate(CONFIRM)
    await until(page, f"() => window.__mocks.answered().length > {before}")
    writes = await page.evaluate(WRITES, before)
    journal.check(
        f"{width}: confirming on {where} is answered by {OPERATION} alone",
        confirmed and writes == [f"{OPERATION} 200"],
        str(writes),
    )


async def main():
    journal = Journal("R1016 — « Abandonner la demande » drops a one-off nothing was grabbed for, where he stands")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        errors = []
        for width, opener in (("390", open_page), ("1440", open_desktop)):
            context, page = await opener(browser)
            page.on("pageerror", lambda error: errors.append(str(error)))

            # 1. THE CARD'S FOOT, the one-off's alone.
            await go(page, journal, CARD_STATE, width, f"() => ({FOOT})({json.dumps(ONE_OFF)}) !== null")
            foot = await page.evaluate(FOOT, ONE_OFF)
            journal.check(
                f"{width}: the one-off's card offers « {LABEL} », carrying its key",
                foot is not None and foot["text"] == LABEL and ":" in foot["key"],
                str(foot),
            )
            journal.check(
                f"{width}: the followed card offers no such act",
                await page.evaluate(LISTED, FOLLOWED) and await page.evaluate(FOOT, FOLLOWED) is None,
                "",
            )
            await page.evaluate(
                '(title)=>document.querySelector(`#view [data-part="card"] [data-request-drop="${title}"]`)'
                "?.closest('[data-part=\"card\"]')?.scrollIntoView({block:'center'})",
                ONE_OFF,
            )
            await ready(page)
            await shoot(page, f"{CARD_STATE}-{width}")

            # 2. THE CONFIRMATION, and the way out of it.
            before = await page.evaluate(COUNT)
            await page.click(f'#view [data-part="card/foot"][data-request-drop="{ONE_OFF}"]')
            await until(page, DIALOG_OPEN)
            text = await page.evaluate(DIALOG)
            journal.check(
                f"{width}: the tap opens a confirmation naming the request, nothing downloaded, nothing deleted",
                text is not None and ONE_OFF in text and NOTHING.strip() in text,
                repr(text),
            )
            journal.check(f"{width}: and nothing is written yet", await page.evaluate(WRITES, before) == [], "")
            cancelled = await page.evaluate(CANCEL)
            await until(page, f"() => !({DIALOG_OPEN})()")
            journal.check(
                f"{width}: cancelling closes it, writes nothing, and the card stays",
                cancelled
                and await page.evaluate(DIALOG) is None
                and await page.evaluate(WRITES, before) == []
                and await page.evaluate(LISTED, ONE_OFF),
                "",
            )

            # 3. CONFIRMED: deleteFollow, and the card leaves « En cours ».
            await page.click(f'#view [data-part="card/foot"][data-request-drop="{ONE_OFF}"]')
            await until(page, DIALOG_OPEN)
            await confirm_answered(page, journal, width, "the card")
            await until(page, f"() => !({LISTED})({json.dumps(ONE_OFF)})")
            journal.check(f"{width}: the card leaves « En cours »", not await page.evaluate(LISTED, ONE_OFF), "")

            # 4. THE JOURNEY SHEET offers the same act, and confirming there drops it too.
            await go(page, journal, SHEET_STATE, width, f"() => ({SHEET_ACT})() !== null")
            act = await page.evaluate(SHEET_ACT)
            journal.check(
                f"{width}: the journey sheet offers « {LABEL} », carrying the same key",
                act is not None and act["text"] == LABEL and ":" in act["key"],
                str(act),
            )
            # THE ACT IN THE CAPTURE: at 390 the sheet's acts lie below its ladder.
            await page.evaluate(
                """()=>document.querySelector('#sheet[data-open] [data-part="sheet/action"][data-request-drop]')"""
                "?.scrollIntoView({block:'center'})"
            )
            await ready(page)
            await shoot(page, f"{SHEET_STATE}-{width}")
            await page.click('#sheet[data-open] [data-part="sheet/action"][data-request-drop]')
            await until(page, DIALOG_OPEN)
            await confirm_answered(page, journal, width, "the journey sheet")
            await until(page, f"() => !({SHEET_OPEN})()")
            journal.check(
                f"{width}: the sheet closes with the card it spoke of", not await page.evaluate(SHEET_OPEN), ""
            )
            await context.close()
        journal.check("no JS error", not errors, str(errors))
        await browser.close()
    journal.summary()


if __name__ == "__main__":
    asyncio.run(main())
