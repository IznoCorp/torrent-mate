"""R633 / R628 — a follow with no catalogue says what its asks found; a held count is never over an unknown total.

Row 633 (the auditor's ruling of 2026-12-22): « Unknown Serial Killers of America », 18 wanted rows, every one searched
and nothing found, no catalogue: its card read « — · Non vérifié · 187 recherches » and no word of what the searches
found. The founding rule stands — no catalogue ⇒ « Non vérifié » — and the card and the panel ADD the count per outcome
of the follow's rows, served by the server, with the next search: « 18 demandes · rien trouvé ».

Row 628: an unknown total prints the held count alone, in words — « 5 épisodes en médiathèque » — never « 5/? » nor « 5/0 ».

What this holds, on `acq-follow-asks`, `acq-panel-follow-asks` and `media-season-unknown-total`, at 390 px and as a
desktop window:

1. the follow's card says « 18 demandes · rien trouvé » and its next search, AND still says « Non vérifié » and its
   187 searches;
2. the follow's panel says the same line and the next search;
3. no season of the held, uncatalogued show prints a fraction over « ? » or « 0 »;
4. row 895, on `acq-follow-asks-badge`: a series with ten episodes aired and none held, ONE ask outstanding, wears the
   badge « 1 » on its tile in the grid, the number the card's « 1 demande » says, never the « 10 » the catalogue lacks.

`TM_SHOTS` names a folder the captures are written to, one per state and width.

Red before the fix: the card says no ask, and the season rows say « n/? »; the tile's badge reads « 10 ».
"""
import asyncio
import json
import os
import pathlib
import re

from common import SETTLED, Journal, browser_channel, chrome_launch_args, open_desktop, open_page
from playwright.async_api import async_playwright

SOURCE = pathlib.Path(__file__).resolve().parents[1] / "design/src"
WORDS = json.loads((SOURCE / "i18n/fr.json").read_text(encoding="utf-8"))
SCREEN = WORDS["screens"]["acquisition"]
FOLLOW = "Unknown Serial Killers of America"
ASK_LINE = SCREEN["asks_other"].replace("{{count}}", "18") + " · " + WORDS["surfaces"]["ladder"]["foundNothing"]
UNVERIFIED = SCREEN["status"]["unverified"]
SEARCHES = SCREEN["searchesMany"].replace("{{count}}", "187")
NEXT_ON = re.compile(re.escape(SCREEN["nextSearchOn"]).replace(re.escape("{{day}}"), r"\d+ \S+"))
UNCATALOGUED = "Les aventures de Tintin"
HELD_WORDS = re.compile(r"\d+ épisodes? en médiathèque")
SHOTS = os.environ.get("TM_SHOTS")
# Row 895: the tile of the follow in the grid, and the badge it wears.
TILE_BADGE = """(title) => {
  const tile = [...document.querySelectorAll('#view [data-part="tile"]')]
    .find(one => one.querySelector('[data-part="tile/title"]')?.textContent.trim() === title);
  return tile ? (tile.querySelector('[data-part="tile/badge"]')?.textContent.trim() ?? '') : null;
}"""
TILE_OF = """() => [...document.querySelectorAll('#view [data-part="tile"]')]
  .find(one => one.querySelector('[data-part="tile/title"]')?.textContent.trim() === '%s')""" % "Unknown Serial Killers of America"

FOLLOW_CARD = """(title) => {
  const heading = [...document.querySelectorAll('#view [data-part="card/title"]')]
    .find(one => one.textContent.trim() === title);
  const card = heading?.closest('[data-part="card"]') ?? heading?.parentElement?.parentElement;
  return card ? card.textContent.replace(/[ \\n\\t]+/g, ' ').trim() : null;
}"""
# The OPEN panel's own text, and nothing when no panel is open or the node read would hold the Suivis list: the card
# behind the panel says the same line, so a read that reached it would pass without the panel's note.
PANEL_TEXT = """() => {
  const node = document.querySelector('#sheetin');
  if (!node || node.closest('#view') || node.querySelector('#view')) return null;
  return node.textContent.replace(/[ \\n\\t]+/g, ' ').trim();
}"""
SEASONS_TEXT = """() => [...document.querySelectorAll('[data-part="season"] summary, [data-part="season"] > :first-child')]
  .map(node => node.textContent.replace(/[ \\n\\t]+/g, ' ').trim())"""


async def go(page, journal, state):
    """Asks for a named state and holds that it exists."""
    answer = await page.evaluate(
        "(id)=>{try{window.__go(id);return null}catch(error){return String(error)}}", state)
    await page.wait_for_timeout(SETTLED)
    journal.check(f"the named state {state} exists", answer is None, answer or "")


async def shoot(page, name, mark=None, tight=True):
    """Writes a capture when a folder is named: the page as it stands, or the element `mark` names, centred.

    Args:
        page: The page.
        name: The capture's file name, without its extension.
        mark: A JS function returning the element to centre in the window; none captures the window as it stands.
        tight: Whether the capture is clipped to the element, or is the window with the element centred.
    """
    if not SHOTS:
        return
    # The design host's note covers the surface: the capture is of the surface, not of it.
    if await page.locator("#toastx").count():
        await page.evaluate("()=>document.querySelector('#toastx')?.click()")
        await page.wait_for_timeout(400)
    path = str(pathlib.Path(SHOTS) / f"{name}.png")
    clip = None
    if mark is not None:
        await page.evaluate(f"()=>{{const node=({mark})(); node.setAttribute('data-shot','1'); "
                            "node.scrollIntoView({block:'center'});}")
        await page.wait_for_timeout(400)
        box = await page.locator('[data-shot="1"]').first.bounding_box()
        pad = 2
        clip = {"x": max(0, box["x"] - pad), "y": max(0, box["y"] - pad),
                "width": box["width"] + 2 * pad, "height": box["height"] + 2 * pad} if tight else None
        await page.evaluate("()=>document.querySelector('[data-shot=\"1\"]')?.removeAttribute('data-shot')")
    # No pointer over a control: a hovered edge draws a handle that is not part of the surface.
    await page.mouse.move(0, 0)
    await page.wait_for_timeout(400)
    await page.screenshot(path=path, clip=clip) if clip else await page.screenshot(path=path)


CARD_OF = """() => {
  const heading = [...document.querySelectorAll('#view [data-part="card/title"]')]
    .find(one => one.textContent.trim() === '%s');
  return heading.closest('[data-part="card"]');
}""" % FOLLOW
# The block that holds the seasons: the held count of each, and their episodes.
SEASONS_OF = """() => document.querySelector('[data-part="season"]').parentElement"""
# The side panel of a desktop window: the tallest ancestor of its title that is not the window.
PANEL_OF = """() => {
  let node = [...document.querySelectorAll('*')].find(one => one.children.length === 0
    && one.textContent.trim() === '%s' && one.getBoundingClientRect().left > window.innerWidth / 2);
  while (node && !(node.getBoundingClientRect().height >= window.innerHeight * 0.9
    && node.getBoundingClientRect().width < window.innerWidth * 0.5)) node = node.parentElement;
  return node;
}""" % FOLLOW


async def main():
    journal = Journal("R633 — a follow with no catalogue says what its asks found; R628 — no count over an unknown total")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        errors = []
        for width, opener in (("390", open_page), ("1440", open_desktop)):
            context, page = await opener(browser)
            page.on("pageerror", lambda error: errors.append(str(error)))
            await go(page, journal, "acq-follow-asks")
            card = await page.evaluate(FOLLOW_CARD, FOLLOW) or ""
            journal.check(f"{width}: the card says « {ASK_LINE} »", ASK_LINE in card, card)
            journal.check(f"{width}: the card says its next search", NEXT_ON.search(card) is not None, card)
            journal.check(f"{width}: the card still says « {UNVERIFIED} »", UNVERIFIED in card, card)
            journal.check(f"{width}: the card still says « {SEARCHES} »", SEARCHES in card, card)
            await shoot(page, f"follow-asks-card-{width}", CARD_OF)
            await go(page, journal, "acq-panel-follow-asks")
            panel = await page.evaluate(PANEL_TEXT)
            journal.check(f"{width}: the follow's panel is open, apart from the Suivis list", panel is not None, "")
            panel = panel or ""
            journal.check(f"{width}: the panel says « {ASK_LINE} »", ASK_LINE in panel, panel)
            journal.check(f"{width}: the panel says the next search", NEXT_ON.search(panel) is not None, panel)
            await shoot(page, f"follow-asks-panel-{width}", PANEL_OF if width == "1440" else None)
            await go(page, journal, "media-season-unknown-total")
            seasons = await page.evaluate(SEASONS_TEXT)
            journal.check(f"{width}: the held seasons are drawn", len(seasons) > 0, str(seasons))
            journal.check(f"{width}: no season prints « n/? » nor « n/0 »",
                          not any(re.search(r"\d+/(\?|0)\b", one) for one in seasons), str(seasons))
            journal.check(f"{width}: a held season says its count in words",
                          any(HELD_WORDS.search(one) for one in seasons), str(seasons))
            await shoot(page, f"season-unknown-total-{width}", SEASONS_OF)
            await go(page, journal, "acq-follow-asks-badge")
            badge = await page.evaluate(TILE_BADGE, FOLLOW)
            journal.check(f"{width}: the follow's tile is drawn in the grid", badge is not None, str(badge))
            journal.check(f"{width}: the tile's badge says the one ask, « 1 », not the ten episodes unheld",
                          badge == "1", str(badge))
            await shoot(page, f"follow-asks-badge-{width}", TILE_OF)
            await context.close()
        journal.check("no JS error", not errors, str(errors))
        await browser.close()
    journal.summary()


if __name__ == "__main__":
    asyncio.run(main())
