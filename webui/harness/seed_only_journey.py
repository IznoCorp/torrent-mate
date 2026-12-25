"""R866 — a torrent kept for seeding only ends its journey in words, and every screen that shows it says so.

The operator read « 5 sur 8 · arrive · suivi retiré » on a journey that would never move again, its later rungs
« à venir ». Held here on the named states of `states/seed-only.ts`, at 390 and 1440 px:

1. `acq-closure-kept-for-seeding` / `acq-closure-not-own`: the closed card of « À traiter » says its closure's
   sentence (it will not be filed);
2. `acq-closure-kept-for-seeding-panel` / `acq-closure-not-own-panel`: its journey opens on that sentence, and no
   rung reads « à venir »: the rungs it never reached read « sans objet »;
3. `acq-follow-removed-panel`: a journey in flight whose follow was removed says what happens next (it will still
   be filed);
4. `trk-torrent-seed-only` / `trk-torrent-seed-only-panel`: Trackers → Torrents marks the torrent kept for seeding
   only, and its sheet's « Origine » says it will not be filed;
5. `acq-panel-kept-episode`: the follow's sheet says the episode kept for seeding only, never « en cours
   d'acquisition »;
6. `run-detail-ingest-own-reason`: the passage of an ingest refused on its own reason (row 864) says that reason's
   sentence, by the typed `failedReason`, never the generic refusal.

`TM_SHOTS` names a folder the captures are written to, one per state and width, each cut to the invented medium's
own element (a card, a torrent row, a sheet, a season), so no seeded title shows.

Red before the fix: the closed journey's rungs read « à venir », the torrent reads « cross-seed », the episode
reads « en cours d'acquisition » and the passage says the generic ingest refusal.
"""

import asyncio
import json
import os
import pathlib

from common import Journal, browser_channel, chrome_launch_args, open_desktop, open_page
from playwright.async_api import async_playwright
from searched_nothing_card import go

SOURCE = pathlib.Path(__file__).resolve().parents[1] / "design/src"
WORDS = json.loads((SOURCE / "i18n/fr.json").read_text(encoding="utf-8"))
CARD_WORDS = WORDS["surfaces"]["card"]
CLOSURE = CARD_WORDS["closure"]
FOLLOW_REMOVED = CARD_WORDS["requester"]["followRemovedLine"]
NOT_APPLICABLE = WORDS["surfaces"]["ladder"]["notApplicable"]
TO_COME = WORDS["surfaces"]["ladder"]["upcoming"]
TORRENTS = WORDS["screens"]["torrents"]
EPISODE_KEPT = WORDS["screens"]["media"]["episodeState"]["kept"]
INGEST_REFUSED = WORDS["screens"]["run"]["errors"]["ingest_refused"].split("{{")[0].strip()
SYMLINK = WORDS["reasons"]["step"]["ingest"]["symlink_refused"]
# The invented media of `states/seed-only.ts`, and the release its refused ingest names.
KEPT = "Glass Harbour"
NOT_OWN = "Copper Meridian"
REMOVED = "Quiet Lantern"
RUN_RELEASE = "Glass.Harbour.2031.MULTi.1080p.WEB-DL.H264-NOGRP"
# The origin mark of a torrent kept for seeding only (`torrent-card.ts`).
SEED_ONLY = "seed-only"
SHOTS = os.environ.get("TM_SHOTS")

# The visible text of the open sheet (a journey, a torrent, a media sheet), or of the page when none is open.
SHEET_TEXT = """() => {
  const sheet = document.querySelector('#sheet[data-open]')
    ?? document.querySelector('[data-part="screen"][data-open]');
  return (sheet ?? document.body).innerText;
}"""
# The element a capture is cut to: the open sheet, one card or row by the invented title, or the kept season.
TARGET = """([kind, title]) => {
  const mark = (node) => { document.querySelectorAll('[data-r866-shot]').forEach((one) => one.removeAttribute('data-r866-shot'));
                          if (node) node.setAttribute('data-r866-shot', ''); return !!node; };
  if (kind === 'sheet')
    return mark(document.querySelector('#sheet[data-open]') ?? document.querySelector('[data-part="screen"][data-open]'));
  if (kind === 'card')
    return mark([...document.querySelectorAll('#view [data-part="card"]')]
      .find((one) => one.querySelector('[data-part="card/title"]')?.textContent.trim() === title));
  if (kind === 'row')
    return mark([...document.querySelectorAll('#view [data-part="torrents/row"]')]
      .find((one) => one.querySelector('[data-part="torrents/origin"]')?.dataset.origin === title));
  if (kind === 'season') {
    const layer = document.querySelector('#sheet[data-open]') ?? document.querySelector('[data-part="screen"][data-open]');
    layer?.querySelectorAll('details').forEach((fold) => { fold.open = true; });
    return mark([...(layer?.querySelectorAll('[data-part="season"]') ?? [])]
      .find((one) => one.querySelector('[data-state="kept"]')));
  }
  if (kind === 'legend') {
    const layer = document.querySelector('#sheet[data-open]') ?? document.querySelector('[data-part="screen"][data-open]');
    return mark([...(layer?.querySelectorAll('[data-part="legend"]') ?? [])]
      .find((one) => one.querySelector('[data-state="kept"]')));
  }
  return mark(null);
}"""
LEGEND_STATES = """() => {
  const layer = document.querySelector('#sheet[data-open]') ?? document.querySelector('[data-part="screen"][data-open]');
  return [...(layer?.querySelectorAll('[data-part="legend"] [data-state]') ?? [])].map((entry) => entry.dataset.state);
}"""
KEPT_EPISODES = """() => {
  const layer = document.querySelector('#sheet[data-open]') ?? document.querySelector('[data-part="screen"][data-open]');
  layer?.querySelectorAll('details').forEach((fold) => { fold.open = true; });
  return layer ? layer.querySelectorAll('[data-state="kept"]').length : 0;
}"""
RUN_ERROR = "()=>document.querySelector('[data-part=\"run/error\"]')?.textContent.trim() ?? null"


async def shoot(page, journal, name, kind, title=None):
    """Cuts the capture to the invented medium's own element, when a folder is named, and holds that it was found."""
    found = await page.evaluate(TARGET, [kind, title])
    journal.check(f"{name}: the element to capture is drawn ({kind})", found)
    if not SHOTS or not found:
        return
    await page.mouse.move(0, 0)
    await page.evaluate("()=>document.querySelector('#toastx')?.click()")
    await page.wait_for_timeout(400)
    target = page.locator("[data-r866-shot]").first
    await target.evaluate("(node)=>node.scrollIntoView({block:'center'})")
    await page.wait_for_timeout(300)
    await target.screenshot(path=str(pathlib.Path(SHOTS) / f"{name}.png"))


async def closed(page, journal, size, reason, title):
    """Holds a journey the triage closed: its card's sentence, then its sheet's first line and no rung to come."""
    sentence = CLOSURE[reason]
    await go(page, journal, f"acq-closure-{reason.replace('_', '-')}")
    text = await page.evaluate("()=>document.querySelector('#view')?.innerText ?? ''")
    journal.check(f"the card of « {title} » says « {sentence[:50]}… »", sentence.rstrip(".") in text, "")
    await shoot(page, journal, f"closure-{reason}-{size}", "card", title)
    await go(page, journal, f"acq-closure-{reason.replace('_', '-')}-panel")
    await page.wait_for_timeout(600)
    sheet = await page.evaluate(SHEET_TEXT)
    journal.check("its journey opens on the closure's sentence", sentence.rstrip(".") in sheet, sheet[:200])
    journal.check(f"its rungs not reached read « {NOT_APPLICABLE} »", NOT_APPLICABLE in sheet, "")
    journal.check(f"no rung reads « {TO_COME} »", TO_COME not in sheet, "")
    await shoot(page, journal, f"closure-{reason}-panel-{size}", "sheet")


async def readings(page, journal, size):
    """Holds every state's reading on one window and captures each."""
    await closed(page, journal, size, "kept_for_seeding", KEPT)
    await closed(page, journal, size, "not_own", NOT_OWN)

    await go(page, journal, "acq-follow-removed-panel")
    await page.wait_for_timeout(600)
    sheet = await page.evaluate(SHEET_TEXT)
    journal.check(f"a removed follow's journey says « {FOLLOW_REMOVED} »", FOLLOW_REMOVED in sheet, sheet[:200])
    await shoot(page, journal, f"follow-removed-panel-{size}", "sheet")

    await go(page, journal, "trk-torrent-seed-only")
    text = await page.evaluate("()=>document.querySelector('#view')?.innerText ?? ''")
    journal.check(f"Trackers → Torrents marks it « {TORRENTS['seedOnly']} »", TORRENTS["seedOnly"] in text, "")
    await shoot(page, journal, f"torrent-seed-only-{size}", "row", SEED_ONLY)
    await go(page, journal, "trk-torrent-seed-only-panel")
    await page.wait_for_timeout(600)
    sheet = await page.evaluate(SHEET_TEXT)
    journal.check(
        "its sheet's « Origine » says it will not be filed", TORRENTS["seedOnlyLine"].rstrip(".") in sheet, sheet[:200]
    )
    await shoot(page, journal, f"torrent-seed-only-panel-{size}", "sheet")

    await go(page, journal, "acq-panel-kept-episode")
    await page.wait_for_timeout(600)
    kept = await page.evaluate(KEPT_EPISODES)
    journal.check("the follow's sheet draws the kept episode in its own state", kept >= 1, str(kept))
    legend = await page.evaluate(LEGEND_STATES)
    journal.check(f"its legend names the state « {EPISODE_KEPT} »", "kept" in legend, str(legend))
    await shoot(page, journal, f"kept-episode-{size}", "season")
    await shoot(page, journal, f"kept-episode-legend-{size}", "legend")

    await go(page, journal, "run-detail-ingest-own-reason")
    await page.wait_for_timeout(600)
    error = await page.evaluate(RUN_ERROR) or ""
    expected = SYMLINK.split("{{path}}")[1].split(":")[0].strip()
    journal.check(
        f"the passage says the reason's own sentence — « …{expected}… »",
        RUN_RELEASE in error and expected in error,
        error,
    )
    journal.check("never the generic ingest refusal", INGEST_REFUSED not in error, error)
    await shoot(page, journal, f"run-ingest-own-reason-{size}", "sheet")


async def main():
    journal = Journal("R866 — a torrent kept for seeding only ends its journey in words, on every screen")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        errors = []
        context, page = await open_page(browser)
        page.on("pageerror", lambda error: errors.append(str(error)))
        await readings(page, journal, 390)
        await context.close()
        context, page = await open_desktop(browser, 1440, 1100)
        page.on("pageerror", lambda error: errors.append(str(error)))
        await readings(page, journal, 1440)
        await context.close()
        journal.check("no JS error", not errors, str(errors))
        await browser.close()
    journal.summary()


if __name__ == "__main__":
    asyncio.run(main())
