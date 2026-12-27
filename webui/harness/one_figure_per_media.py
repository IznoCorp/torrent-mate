"""R754 — one medium, one figure: files outside the count are said apart, never added to « Possédés » (§ 13).

The auditor's screen reading of the preprod (2026-12-23): a show with undated seasons read 1/2 in Incomplets,
« 129 épisodes en médiathèque » on its panel and « Possédés 129 · Complétude 6450 % » on its sheet. The client had
added every held file of a season with no aired count — no dated episode, or a season the catalogue does not list — to
the numerator of a fraction whose denominator does not count them.

THE RULE: a percentage's numerator counts only what its denominator counts. What is held outside that count is said
apart, on its own line, counted, and never added to « Possédés ».

What this holds, on « Les aventures de Tintin » posed with seasons 2 and 3 undated (no episode of them carries a date),
the first season dating its first ten episodes only (6 held among them, the 12th held beyond) and one file in the unlisted
season 1988:

1. `media-held-beyond-count` — the sheet reads « Possédés 6 », « Épisodes diffusés 10 », « Complétude 60 % » and, on its
   own line, « Hors catalogue ou sans date » 16 (1 + 7 + 7 + 1);
2. on that sheet, season 1 reads 6/10 and says « non comptés (1) »: its aired count is known, so the cause of the held
   episode beyond it is not claimed; seasons 2 and 3 say « sans date de diffusion (7) », certain, and season 1988 says
   « hors catalogue (1) », each in the muted tone, with nothing to press;
3. the undated seasons list no dated episode (the server serves `aired: null` only for a season with none), and no
   fraction exceeds what aired, nor any percentage 100;
4. `panel-held-beyond-count` — the follow panel reads 6/10 (the sheet's figure), says the 16 apart in one note, and draws
   the season lines as the sheet does, to the last attribute: one markup for both surfaces.

The arithmetic is pinned apart by `design/src/lib/one-figure-per-media.test.ts` (red on the old sums); this rule holds
what the screens draw of it.
"""
import asyncio
import json
import pathlib
import re

from common import PANEL_IN, SETTLED, Journal, browser_channel, chrome_launch_args, open_page
from playwright.async_api import async_playwright

SOURCE = pathlib.Path(__file__).resolve().parents[1] / "design/src"
WORDS = json.loads((SOURCE / "i18n/fr.json").read_text(encoding="utf-8"))
UNDATED = WORDS["surfaces"]["season"]["undated"]
UNCOUNTED = WORDS["surfaces"]["season"]["uncounted"]
OFF = WORDS["surfaces"]["season"]["offCatalogue"]
APART_LABEL = WORDS["screens"]["media"]["apart"]
OWNED_LABEL = WORDS["screens"]["media"]["ownedPlural"]
AIRED_LABEL = WORDS["screens"]["media"]["airedEpisodes"]
COMPLETENESS_LABEL = WORDS["screens"]["media"]["completeness"]
PANEL_NOTE = WORDS["panels"]["follow"]["apart_other"]

SHEET_STATE = "media-held-beyond-count"
PANEL_STATE = "panel-held-beyond-count"
OWNED, AIRED, PERCENT, APART = 6, 10, 60, 16
UNDATED_SEASONS, UNLISTED_SEASON = (2, 3), 1988
FRACTION = re.compile(r"^(\d+)/(\d+)$")

# One surface's root: the follow panel, or the topmost media sheet.
ROOT = """(scope) => scope === 'panel' ? document.querySelector('#sheet[data-open]')
  : [...document.querySelectorAll('[data-part="screen"][data-open][data-key^="mediaSheet:"]')].pop()"""

# Every season row of one surface: its number, its fraction and the lines drawn under it.
ROWS = f"""(scope) => {{
  const root = ({ROOT})(scope);
  const muted = (() => {{
    const probe = document.createElement('span');
    probe.style.color = 'var(--color-muted-foreground)';
    document.body.appendChild(probe);
    const color = getComputedStyle(probe).color;
    probe.remove();
    return color;
  }})();
  const line = (season, part) => {{
    const node = season.querySelector(`[data-part="${{part}}"]`);
    if (!node) return null;
    const box = node.getBoundingClientRect();
    return {{
      text: node.textContent.replace(/[ \\n\\t]+/g, ' ').trim(),
      shown: box.width > 0 && box.height > 0,
      muted: getComputedStyle(node).color === muted,
      presses: node.querySelectorAll('button, a, [role="button"]').length,
      markup: node.outerHTML,
    }};
  }};
  return [...(root?.querySelectorAll('[data-part="season"]') ?? [])].map((season) => {{
    const summary = season.querySelector('summary');
    const text = (summary?.textContent ?? '').replace(/[ \\n\\t]+/g, ' ').trim();
    return {{
      number: Number((text.match(/(\\d+)/) ?? [])[1]),
      fraction: (summary?.querySelector('.sfr')?.textContent ?? '').trim(),
      undated: line(season, 'season/undated'),
      uncounted: line(season, 'season/uncounted'),
      dates: (season.textContent.match(/\\b(?:19|20)\\d\\d\\b/g) ?? []).length,
      off: line(season, 'season/off-catalogue'),
    }};
  }});
}}"""

# What the sheet's library block says, label by label.
FACTS = f"""() => {{
  const root = ({ROOT})('screen');
  return [...(root?.querySelectorAll('[data-part="key-value"]') ?? [])].map((row) => {{
    const cells = row.querySelectorAll(':scope > span');
    return [cells[0]?.textContent.trim() ?? '', (cells[1]?.textContent ?? '').replace(/[ \\n\\t]+/g, ' ').trim()];
  }});
}}"""

# The panel's text, its notes and its meta line.
PANEL_TEXT = f"""() => (({ROOT})('panel')?.textContent ?? '').replace(/[ \\n\\t]+/g, ' ').trim()"""


def said(template, count):
    """A line's words for one count."""
    return template.replace("{{count}}", str(count))


def row_of(rows, number):
    """One season's row, or None."""
    return next((row for row in rows if row["number"] == number), None)


def plain(line, text):
    """Whether a line reads `text`, drawn, muted, with nothing to press."""
    return line is not None and line["text"] == text and line["shown"] and line["muted"] and line["presses"] == 0


def exceeding(rows):
    """The rows whose fraction claims more than aired."""
    return [row for row in rows if FRACTION.match(row["fraction"])
            and int(FRACTION.match(row["fraction"]).group(1)) > int(FRACTION.match(row["fraction"]).group(2))]


def season_lines(journal, rows, where):
    """The season lines the two surfaces share."""
    first = row_of(rows, 1)
    journal.check(f"{where}: season 1 reads {OWNED}/{AIRED} and says « {said(UNCOUNTED, 1)} », no « sans date » over it",
                  first is not None and first["fraction"] == f"{OWNED}/{AIRED}"
                  and plain(first["uncounted"], said(UNCOUNTED, 1))
                  and first["undated"] is None and first["off"] is None, str(first))
    for number in UNDATED_SEASONS:
        row = row_of(rows, number)
        journal.check(f"{where}: season {number} says « {said(UNDATED, 7)} » under its row",
                      row is not None and plain(row["undated"], said(UNDATED, 7)) and row["off"] is None
                      and row["uncounted"] is None, str(row))
    unlisted = row_of(rows, UNLISTED_SEASON)
    journal.check(f"{where}: season {UNLISTED_SEASON} says « {said(OFF, 1)} », and no « sans date » beside it",
                  unlisted is not None and plain(unlisted["off"], said(OFF, 1)) and unlisted["undated"] is None
                  and unlisted["uncounted"] is None,
                  str(unlisted))
    journal.check(f"{where}: no season's fraction exceeds what aired", bool(rows) and not exceeding(rows),
                  str(exceeding(rows)))


async def main():
    journal = Journal("R754 — one medium, one figure: files outside the count are said apart")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        context, page = await open_page(browser)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))

        # ── 1–3. the sheet ─────────────────────────────────────────────────
        answer = await page.evaluate(
            "(id)=>{try{window.__go(id);return null}catch(error){return String(error)}}", SHEET_STATE)
        await page.wait_for_timeout(PANEL_IN + SETTLED + SETTLED)
        journal.check(f"the named state {SHEET_STATE} exists", answer is None, answer or "")
        facts = dict(await page.evaluate(FACTS))
        journal.check(f"{SHEET_STATE}: « {OWNED_LABEL} » reads {OWNED}, never what is held outside the count",
                      facts.get(OWNED_LABEL) == str(OWNED), str(facts))
        journal.check(f"{SHEET_STATE}: « {AIRED_LABEL} » reads {AIRED}", facts.get(AIRED_LABEL) == str(AIRED), str(facts))
        percent = facts.get(COMPLETENESS_LABEL, "")
        journal.check(f"{SHEET_STATE}: « {COMPLETENESS_LABEL} » reads {PERCENT} % and never above 100",
                      percent == f"{PERCENT} %" and int(re.sub(r"\D", "", percent) or "0") <= 100, percent)
        journal.check(f"{SHEET_STATE}: its own line « {APART_LABEL} » counts the {APART} files apart",
                      facts.get(APART_LABEL) == str(APART), str(facts))
        sheet_rows = await page.evaluate(ROWS, "screen")
        season_lines(journal, sheet_rows, SHEET_STATE)
        # A season served with no aired count has no dated episode in the sheet either: its rows carry no year, while the
        # first season, whose episodes are dated, does (so the check is not vacuous).
        journal.check(f"{SHEET_STATE}: season 1 lists dated episodes, seasons {UNDATED_SEASONS} list none",
                      (row_of(sheet_rows, 1) or {}).get("dates", 0) > 0
                      and all((row_of(sheet_rows, number) or {}).get("dates", 1) == 0 for number in UNDATED_SEASONS),
                      str([(row["number"], row["dates"]) for row in sheet_rows]))

        # ── 4. the panel ───────────────────────────────────────────────────
        answer = await page.evaluate(
            "(id)=>{try{window.__go(id);return null}catch(error){return String(error)}}", PANEL_STATE)
        await page.wait_for_timeout(PANEL_IN + SETTLED + SETTLED)
        journal.check(f"the named state {PANEL_STATE} exists", answer is None, answer or "")
        text = await page.evaluate(PANEL_TEXT)
        journal.check(f"{PANEL_STATE}: the panel reads {OWNED}/{AIRED}, the sheet's figure",
                      f"{OWNED}/{AIRED}" in text, text[:300])
        journal.check(f"{PANEL_STATE}: the panel says the {APART} files apart, in one note",
                      said(PANEL_NOTE, APART) in text, text[:300])
        panel_rows = await page.evaluate(ROWS, "panel")
        season_lines(journal, panel_rows, PANEL_STATE)
        for number in UNDATED_SEASONS:
            sheet, panel = row_of(sheet_rows, number), row_of(panel_rows, number)
            journal.check(f"the panel's « sans date » line of season {number} is the sheet's, to its last attribute",
                          sheet is not None and panel is not None and sheet["undated"] is not None
                          and panel["undated"] is not None and sheet["undated"]["markup"] == panel["undated"]["markup"],
                          f"{sheet and sheet['undated']} · {panel and panel['undated']}")

        await context.close()
        await browser.close()
    journal.summary(errors)


if __name__ == "__main__":
    asyncio.run(main())
