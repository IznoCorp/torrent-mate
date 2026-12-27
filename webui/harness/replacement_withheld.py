"""R954 — a dead download whose replacement the reswitch holds back says so: since when, and why.

Row 954 (product-intent §§ 2, 8, 12, 13): `torrent-mate#1474` made the reswitch of a dead download WITHHOLD its
replacement in several cases, and no screen said it — the follows tab read « en cours d'acquisition », the downloads tab
« Bloqué », for ever, the reason reaching only a console line and a log. The server now derives the fact once (the
reswitch's record, served on the download and on the journey's « téléchargement » rung); the screens only draw it.

What this holds, at 390 px and as a desktop window:

1. `torrents-replacement-withheld`: the downloads tab's one dead download wears the chip « Remplacement suspendu », no
   other card does, and the legend says the chip's word;
2. `torrent-card-replacement-withheld-long-name`: under a 132-character name the chip and the name both stand whole inside
   the card — the name never clipped, the chip never cut by the card's edge, the page never wider than the screen (§ 12);
3. `torrent-panel-replacement-withheld`: the torrent's sheet says « Remplacement suspendu depuis le … » then « Cause
   constatée le … : <the cause, in words> », whole — no sentence clipped, none wider than the sheet;
4. `acq-replacement-withheld-now`: the invented episode's card in « En cours » says since when, as its reason line, and no other
   card says it;
5. `sheet-journey-replacement-withheld`: the journey sheet says the same two sentences right under « téléchargement », whole
   at 390 px, and no other rung carries them.

`TM_SHOTS` names a folder the captures are written to, one per state and width.

Red before the change: no screen says the replacement is withheld — no chip, no sentence, no reason line.
"""
import asyncio
import json
import os
import pathlib

from common import ACTED, SETTLED, Journal, browser_channel, chrome_launch_args, open_desktop, open_page
from playwright.async_api import async_playwright

SOURCE = pathlib.Path(__file__).resolve().parents[1] / "design/src"
WORDS = json.loads((SOURCE / "i18n/fr.json").read_text(encoding="utf-8"))["surfaces"]
WITHHELD = WORDS["withheld"]
CHIP = WITHHELD["chip"]
CAUSE = WITHHELD["causes"]["all_stalled"]
DOWNLOADING = WORDS["ladder"]["rungs"]["downloading"]
ARRIVED = WORDS["ladder"]["rungs"]["arrived"]
INVENTED_NAME = ("Harbor.Lights.S01E03.The.Night.Shift.Keeps.Its.Own.Counsels.While.The.Lighthouse.Keeper.Learned"
                 ".MULTi.1080p.WEB.EAC3.5.1.x265-NOBODY")
SINCE_LEAD = WITHHELD["since"].split("{{")[0]
CAUSE_LEAD = WITHHELD["cause"].split("{{")[0]
SHOTS = os.environ.get("TM_SHOTS")

CARDS = """() => [...document.querySelectorAll('#view [data-part="torrents/row"]')].map(row => {
  const title = row.querySelector('[data-part="card/title"]');
  const card = row.querySelector('[data-part="card"]') ?? row;
  const chip = row.querySelector('[data-part="torrents/replacement-withheld"]');
  const edge = card.getBoundingClientRect();
  const box = chip?.getBoundingClientRect();
  return {
    entry: row.dataset.entry,
    title: title?.textContent ?? null,
    clipped: title ? title.scrollWidth > title.clientWidth + 1 || getComputedStyle(title).textOverflow === 'ellipsis' : null,
    chip: chip?.textContent.trim() ?? null,
    chipInside: box ? box.left >= edge.left - 1 && box.right <= edge.right + 1 && box.width > 0 : null,
  };
})"""
LEGEND = """() => document.querySelector('#view [data-part="legend"]')?.textContent ?? ''"""
WIDER = """() => document.documentElement.scrollWidth - window.innerWidth"""
# The sheet's own sentences: its notes, and its key-value rows' captions, each with whether the viewport shows it whole.
SHEET = """() => {
  const sheet = document.querySelector('#sheet');
  if (!sheet || !sheet.hasAttribute('data-open')) return null;
  const whole = (node) => node.scrollWidth <= node.clientWidth + 1
    && node.getBoundingClientRect().right <= window.innerWidth + 1 && node.getBoundingClientRect().left >= -1;
  return {
    notes: [...sheet.querySelectorAll('p')].map(node => ({text: node.textContent.trim(), whole: whole(node)})),
    rows: [...sheet.querySelectorAll('[data-part="key-value"]')].map(row => ({
      caption: row.children[0]?.textContent.trim() ?? '', whole: whole(row) && whole(row.children[0])})),
  };
}"""
REASONS = """() => [...document.querySelectorAll('#view [data-part="card/reason"]')].map(node => ({
  text: node.textContent.trim(), card: node.closest('[data-part="card"]')?.textContent.replace(/[ \\n\\t]+/g, ' ').trim() ?? ''}))"""


async def go(page, journal, state):
    """Asks for a named state and holds that it exists."""
    answer = await page.evaluate(
        "(id)=>{try{window.__go(id);return null}catch(error){return String(error)}}", state)
    await page.wait_for_timeout(SETTLED)
    journal.check(f"the named state {state} exists", answer is None, answer or "")


async def shoot(page, name, selector=None):
    """Writes a capture when a folder is named: the page, or one element when `selector` names it."""
    if not SHOTS:
        return
    # The design note's toast covers the foot of a phone's screen: the capture is of the surface, not of it.
    if await page.locator("#toastx").count():
        await page.evaluate("()=>document.querySelector('#toastx')?.click()")
        await page.wait_for_timeout(400)
    await page.mouse.move(0, 0)
    await page.wait_for_timeout(400)
    path = str(pathlib.Path(SHOTS) / f"{name}.png")
    if selector is None:
        await page.screenshot(path=path)
        return
    target = page.locator(selector).first
    await target.evaluate("(node)=>node.scrollIntoView({block:'center'})")
    await page.wait_for_timeout(300)
    await page.screenshot(path=path, clip=await target.bounding_box())


async def read_list(page, journal, width):
    """Holds that the one dead download wears the chip, the others none, and the legend says its word."""
    cards = await page.evaluate(CARDS)
    wearing = [card for card in cards if card["chip"] is not None]
    journal.check(f"{width}: exactly one card of {len(cards)} wears the chip « {CHIP} »",
                  len(wearing) == 1 and wearing[0]["chip"] == CHIP and len(cards) > 1, str(wearing))
    journal.check(f"{width}: the chip stands inside its card", bool(wearing) and wearing[0]["chipInside"] is True,
                  str(wearing))
    legend = await page.evaluate(LEGEND)
    journal.check(f"{width}: the legend says « {CHIP} »", CHIP in legend, legend)


async def read_long_name(page, journal, width):
    """Holds that the chip and a 132-character name both stand whole in the card."""
    cards = await page.evaluate(CARDS)
    card = cards[0] if len(cards) == 1 else None
    journal.check(f"{width}: the 132-character name is whole, never clipped",
                  card is not None and card["title"] == INVENTED_NAME and not card["clipped"], repr(card))
    journal.check(f"{width}: the chip « {CHIP} » stands whole inside the card beside it",
                  card is not None and card["chip"] == CHIP and card["chipInside"] is True, repr(card))
    wider = await page.evaluate(WIDER)
    journal.check(f"{width}: the page is no wider than the screen ({wider} px over)", wider <= 0, str(wider))


async def read_panel(page, journal, width):
    """Holds the torrent's sheet: both sentences, whole, the cause in words."""
    sheet = await page.evaluate(SHEET)
    notes = (sheet or {}).get("notes", [])
    since = next((note for note in notes if note["text"].startswith(SINCE_LEAD)), None)
    cause = next((note for note in notes if note["text"].startswith(CAUSE_LEAD)), None)
    journal.check(f"{width}: the sheet says « {SINCE_LEAD}… »", since is not None, repr(notes))
    journal.check(f"{width}: then the cause last read, in words — « {CAUSE} »",
                  cause is not None and cause["text"].endswith(CAUSE), repr(notes))
    journal.check(f"{width}: both sentences are whole, none wider than the sheet",
                  since is not None and cause is not None and since["whole"] and cause["whole"], repr(notes))


async def read_card(page, journal, width):
    """Holds that the season's card says since when, and no other card does."""
    reasons = await page.evaluate(REASONS)
    said = [one for one in reasons if one["text"].startswith(SINCE_LEAD)]
    journal.check(f"{width}: one card of « En cours » says « {SINCE_LEAD}… » as its reason line",
                  len(said) == 1 and "Harbor Lights" in said[0]["card"], repr(reasons))


async def read_journey(page, journal, width):
    """Holds the journey sheet: the two sentences right under « téléchargement », whole, and nowhere else."""
    sheet = await page.evaluate(SHEET)
    rows = (sheet or {}).get("rows", [])
    captions = [row["caption"] for row in rows]
    at = captions.index(DOWNLOADING) if DOWNLOADING in captions else -1
    after = captions[at + 1:at + 3] if at >= 0 else []
    journal.check(f"{width}: the two sentences stand right under « {DOWNLOADING} »",
                  len(after) == 2 and after[0].startswith(SINCE_LEAD) and after[1].startswith(CAUSE_LEAD)
                  and after[1].endswith(CAUSE) and captions[at + 3:at + 4] == [ARRIVED], repr(captions))
    journal.check(f"{width}: no other row says it",
                  sum(caption.startswith((SINCE_LEAD, CAUSE_LEAD)) for caption in captions) == 2, repr(captions))
    journal.check(f"{width}: both rows are whole, none wider than the sheet",
                  len(after) == 2 and all(row["whole"] for row in rows[at + 1:at + 3]), repr(rows[at + 1:at + 3]))


async def main():
    journal = Journal("R954 — a dead download whose replacement is held back says since when, and why")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        errors = []
        for width, opener in (("390", open_page), ("1440", open_desktop)):
            context, page = await opener(browser)
            page.on("pageerror", lambda error: errors.append(str(error)))
            await go(page, journal, "torrents-replacement-withheld")
            await read_list(page, journal, width)
            await shoot(page, f"torrents-replacement-withheld-{width}")
            await go(page, journal, "torrent-card-replacement-withheld-long-name")
            await read_long_name(page, journal, width)
            await shoot(page, f"torrent-card-long-name-{width}", '#view [data-part="torrents/row"]')
            await go(page, journal, "torrent-panel-replacement-withheld")
            await page.wait_for_timeout(ACTED)
            await read_panel(page, journal, width)
            await shoot(page, f"torrent-panel-{width}")
            await go(page, journal, "acq-replacement-withheld-now")
            await read_card(page, journal, width)
            await shoot(page, f"acq-card-{width}")
            await go(page, journal, "sheet-journey-replacement-withheld")
            await page.wait_for_timeout(ACTED)
            await read_journey(page, journal, width)
            await shoot(page, f"journey-sheet-{width}")
            await context.close()
        journal.check("no JS error", not errors, str(errors))
        await browser.close()
    journal.summary()


if __name__ == "__main__":
    asyncio.run(main())
