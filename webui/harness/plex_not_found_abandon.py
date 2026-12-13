"""R532 — « Abandonner » is the third act of a medium Plex never shows (DOIT-7), on both widths.

Plex found nothing for a filed folder: « Corriger » is refused while it shows none and « Revérifier »
blocks again, so the card needs a way out. « Abandonner » ends the journey, the medium staying filed
as it is, after a confirmation that names it (NE-DOIT-PAS-6).

Walked by finger, on the named states `acq-card-plex-not-found` and `acq-resolution-plex-not-found`, at
390 px (the phone) and 1280 px (out of the prototype's frame):

1. THE CARD OFFERS THREE FEET, in order — « Corriger », « Revérifier », « Abandonner » — on one line,
   each inside the viewport AND inside its card, none cut, and nothing lies over them once the list is
   scrolled to its end;
2. ITS PANEL offers « Abandonner » too (one card, one behaviour);
3. THE TAP OPENS A CONFIRMATION naming the medium, and nothing is written; cancelling writes nothing and
   the card stays;
4. CONFIRMING IS ANSWERED BY `abandonJourney` ALONE: the card leaves « À traiter », and the message says
   the medium stays filed;
5. THE RESOLUTION SCREEN draws the three acts, inside the viewport and none cut; confirming there is
   answered by `abandonJourney` alone, the screen is left, and the card is gone from the list it returns to.

WHAT IT DOES NOT READ: the refusals, the held and failed answers (vitest, `plex-abandon-verb.test.ts`).
"""
import asyncio

from common import ACTED, PANEL_IN, PHONE, PROTOTYPE, SETTLED, Journal, browser_channel, chrome_launch_args, open_page, read_at
from playwright.async_api import async_playwright

FOLDER = "Star Trek: Strange New Worlds (2022)"
CARD_STATE = "acq-card-plex-not-found"
RESOLUTION_STATE = "acq-resolution-plex-not-found"
OPERATION = "abandonJourney"
VIEWS = {
    "mobile": PHONE,
    "desktop": {**PHONE, "viewport": {"width": 1280, "height": 800}, "is_mobile": False, "has_touch": False},
}

WRITES = """(before) => window.__mocks.answered().slice(before).filter((call) => call.method !== 'GET')
  .map((call) => `${call.operationId} ${call.status}`)"""
COUNT = """() => window.__mocks.answered().length"""
CARD = """(title) => document.querySelector(`#view [data-part="card/foot"][data-plex-abandon="${title}"]`)
  ?.closest('[data-part="card"]')"""
# Each button of a row: its words, its box, and whether its words are cut.
BOXES = """([selector]) => [...document.querySelectorAll(selector)].map((one) => {
  const box = one.getBoundingClientRect();
  return { text: one.textContent.trim(), left: Math.round(box.left), right: Math.round(box.right),
    top: Math.round(box.top), height: Math.round(box.height),
    cut: one.scrollWidth > one.clientWidth + 1 || one.scrollHeight > one.clientHeight + 1 }; })"""
DIALOG = """() => document.querySelector('[data-part="dialog"][data-open]')?.textContent ?? null"""
TOAST = """() => document.querySelector('#toast')?.textContent ?? ''"""
LISTED = """(title) => [...document.querySelectorAll('#view [data-part="card/title"]')]
  .some((one) => one.textContent === title)"""
PANEL = """() => [...document.querySelectorAll('[data-part="sheet/action"]')]
  .filter((one) => one.getClientRects().length)
  .map((one) => [one.textContent.trim(), [...one.attributes].map((a) => a.name).filter((n) => n.startsWith('data-plex') || n.startsWith('data-journey'))])"""
# Scrolls every scrolling box above the card to its end, as a finger reaching the last card does.
TO_END = """(node) => { for (let box = node.parentElement; box; box = box.parentElement)
  if (box.scrollHeight > box.clientHeight + 1) box.scrollTop = box.scrollHeight; }"""
# The feet whose centre a finger would not land on, and what lies over them.
COVERED = """(node) => [...node.querySelectorAll('[data-part="card/foot"]')].flatMap((one) => {
  const box = one.getBoundingClientRect();
  return [0.1, 0.5, 0.9].map((share) => document.elementFromPoint(box.left + box.width * share, box.top + box.height / 2))
    .filter((hit) => hit !== one && !one.contains(hit)).map((hit) => `${one.textContent.trim()} under ${hit?.tagName}.${hit?.className}`.slice(0, 120)); })"""
# The card's own frame, which the feet must end inside.
FRAME = """(node) => ({ left: node.getBoundingClientRect().left, right: node.getBoundingClientRect().right })"""
# The design note lies over the page until closed, and hides the « + » while it stands.
HUSH = """() => { if ((document.querySelector('#toast')?.textContent ?? '').includes('conception'))
  document.querySelector('.toast.show button')?.click() }"""
STILL_OPEN = """() => !!document.querySelector('[data-part="screen"][data-key^="resolution:"][data-open]')"""


async def hush(page):
    """Closes the design note if it stands, so nothing is measured with it over the page."""
    await page.evaluate(HUSH)
    await page.wait_for_timeout(SETTLED)


async def settled_in(page, state, wait=SETTLED):
    """Asks for a named state, then closes the prototype's own design note."""
    await read_at(page, state, "() => true", wait=wait)
    await page.evaluate("()=>document.querySelector('#toastx')?.click()")
    await page.wait_for_timeout(SETTLED)


async def tap_dialog(page, danger):
    """Taps the confirmation's destructive button, or its way out."""
    selector = ('[data-part="dialog"][data-open] [data-part="dialog/button"][data-tone="danger"]' if danger
                else '[data-part="dialog"][data-open] [data-dialog-dismiss]')
    await page.click(selector)
    await page.wait_for_timeout(ACTED + SETTLED)


async def walk(browser, journal, name, view, errors):
    """One viewport: the card, its panel, the confirmation, then the resolution screen."""
    context, page = await open_page(browser, **view)
    if name == "desktop":
        # OUT OF THE PROTOTYPE'S PHONE FRAME, as the desktop rules read it: framed, a 1280 px window
        # draws the phone.
        await context.add_init_script("try{localStorage.setItem('tm-desktop-switch','out-of-the-frame')}catch(e){}")
        await page.reload(wait_until="load")
        await page.evaluate("()=>window.__loadingDone?.()")
        await page.evaluate("()=>document.querySelector('#toastx')?.click()")
    page.on("pageerror", lambda error: errors.append(str(error)))
    width = view["viewport"]["width"]

    await settled_in(page, CARD_STATE)
    card = (await page.evaluate_handle(CARD, FOLDER)).as_element()
    journal.check(f"{name}: the not-found card offers « Abandonner »", card is not None)
    if card is None:
        await context.close()
        return
    await page.wait_for_timeout(SETTLED * 2)
    await hush(page)
    await page.wait_for_function("() => { const fab = document.querySelector('#fab'); return !!fab && !fab.hidden }")
    await card.evaluate(TO_END)
    await page.wait_for_timeout(SETTLED)
    covered = await card.evaluate(COVERED)
    journal.check(f"{name}: scrolled to the end, nothing lies over a foot", covered == [], str(covered))
    feet = await card.evaluate(
        """(node) => [...node.querySelectorAll('[data-part="card/foot"]')].map((one) => one.textContent.trim())""")
    boxes = await page.evaluate(BOXES, [
        f'#view [data-part="card/foot"][data-plex-correct="{FOLDER}"], '
        f'#view [data-part="card/foot"][data-journey-requeue="{FOLDER}"], '
        f'#view [data-part="card/foot"][data-plex-abandon="{FOLDER}"]'])
    journal.check(f"{name}: three feet, in order", len(feet) == 3 and [box["text"] for box in boxes] == feet, str(feet))
    journal.check(f"{name}: the three feet sit on one line, inside the {width} px viewport, none cut",
                  len(boxes) == 3 and len({box["top"] for box in boxes}) == 1
                  and all(0 <= box["left"] and box["right"] <= width and not box["cut"] for box in boxes)
                  and all(a["right"] <= b["left"] for a, b in zip(boxes, boxes[1:])), str(boxes))
    # INSIDE THE CARD, not merely inside the window: the row keeps the card's own inset on its right.
    frame = await card.evaluate(FRAME)
    journal.check(f"{name}: the three feet end inside their card, its inset kept",
                  all(box["right"] <= frame["right"] - 8 for box in boxes), f"card {frame}, feet {[b['right'] for b in boxes]}")

    # THE PANEL offers it too (one card, one behaviour).
    await card.evaluate("""(node) => node.querySelector('[data-part="card/body"]').click()""")
    await page.wait_for_timeout(PANEL_IN + SETTLED)
    offered = await page.evaluate(PANEL)
    journal.check(f"{name}: the card's panel offers « Abandonner »",
                  any("data-plex-abandon" in verbs for _, verbs in offered), str(offered))

    await settled_in(page, CARD_STATE)
    foot = f'#view [data-part="card/foot"][data-plex-abandon="{FOLDER}"]'
    await hush(page)
    await (await page.query_selector(foot)).evaluate(TO_END)
    await page.wait_for_timeout(SETTLED)
    before = await page.evaluate(COUNT)
    await page.click(foot)
    await page.wait_for_timeout(ACTED)
    text = await page.evaluate(DIALOG)
    journal.check(f"{name}: the tap opens a confirmation naming the medium, nothing written",
                  text is not None and FOLDER in text and await page.evaluate(WRITES, before) == [], repr(text))
    await tap_dialog(page, danger=False)
    journal.check(f"{name}: cancelling writes nothing and the card stays",
                  await page.evaluate(DIALOG) is None and await page.evaluate(WRITES, before) == []
                  and await page.evaluate(LISTED, FOLDER))
    await page.click(foot)
    await page.wait_for_timeout(ACTED)
    await tap_dialog(page, danger=True)
    writes = await page.evaluate(WRITES, before)
    journal.check(f"{name}: confirming is answered by {OPERATION} alone", writes == [f"{OPERATION} 200"], str(writes))
    journal.check(f"{name}: the card leaves « À traiter »", not await page.evaluate(LISTED, FOLDER))
    said = await page.evaluate(TOAST)
    journal.check(f"{name}: and it is said", FOLDER in said, repr(said))

    # THE RESOLUTION SCREEN, from a fresh world.
    await page.close()
    page = await context.new_page()
    page.on("pageerror", lambda error: errors.append(str(error)))
    await page.goto(PROTOTYPE, wait_until="load")
    await page.evaluate("()=>window.__loadingDone?.()")
    await page.evaluate("()=>document.querySelector('#toastx')?.click()")
    await settled_in(page, RESOLUTION_STATE, wait=SETTLED * 3)
    await hush(page)
    row = await page.evaluate(BOXES, ['[data-part="screen"] [data-part="sheet/actions"] [data-part="sheet/action"]'])
    journal.check(f"{name}: the screen draws the three acts, inside the viewport, none cut",
                  len(row) == 3 and all(0 <= box["left"] and box["right"] <= width and not box["cut"] for box in row),
                  str(row))
    address = await page.evaluate("() => location.pathname")
    before = await page.evaluate(COUNT)
    await page.click(f'[data-part="screen"] [data-plex-abandon="{FOLDER}"]')
    await page.wait_for_timeout(ACTED)
    await tap_dialog(page, danger=True)
    writes = await page.evaluate(WRITES, before)
    after = await page.evaluate("() => location.pathname")
    still = await page.evaluate(STILL_OPEN)
    journal.check(f"{name}: confirming on the screen is answered by {OPERATION} alone",
                  writes == [f"{OPERATION} 200"], str(writes))
    journal.check(f"{name}: the resolution screen is left", address.startswith("/resolution/")
                  and not after.startswith("/resolution/") and not still, f"{address} → {after}, open: {still}")
    journal.check(f"{name}: and the card is gone from the list it returns to", not await page.evaluate(LISTED, FOLDER))
    await context.close()


async def main():
    journal = Journal("R532 — « Abandonner » on a medium Plex never shows")
    errors = []
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        for name, view in VIEWS.items():
            await walk(browser, journal, name, view, errors)
        await browser.close()
    journal.summary(errors)


if __name__ == "__main__":
    asyncio.run(main())
