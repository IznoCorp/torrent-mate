"""R-row907 — the panel never says a ratio that frees nothing (row 907).

A torrent's panel drew « Ratio qui libère 1,10 » for an obligation of a time-only tracker: no ratio frees
it, so the figure was false. The server now serves no `requiredRatio` where the row's rule is time-only or
unknown, and the panel draws the line only where a ratio frees the obligation, saying its margin.

WHAT IS READ, at 390 and on desktop, on the named states posed on an INVENTED entry (no real title,
tracker nor figure) owing a running obligation (floor 1.0):

1. `torrent-panel-ratio-time-or-ratio` — the « Ratio qui libère » line says the ratio and what makes it:
   « 1,10 = minimum de la règle appliquée 1,0 + marge 0,1 »;
2. `torrent-panel-ratio-time-only` — no « Ratio qui libère » line, the seed time owed still said.

A capture of each state is written for the pull request (`torrent-ratio-<width>-<state>`).
"""

import asyncio
import json
import pathlib

from common import PANEL_IN, Journal, browser_channel, chrome_launch_args, open_desktop, open_page, read_at, shot
from playwright.async_api import async_playwright

SOURCE = pathlib.Path(__file__).resolve().parents[1] / "design/src"
PANEL_WORDS = json.loads((SOURCE / "i18n/fr.json").read_text(encoding="utf-8"))["screens"]["torrents"]["panel"]
FREES_LABEL = PANEL_WORDS["ratioFrees"]
OWED_LABEL = PANEL_WORDS["seedOwed"]
# The figures the named state poses (`RATIO_RULES` of `harness/states/trackers.ts`), in the catalogue's words.
FREES_SAID = PANEL_WORDS.get("ratioFreesValue", "<no copy>").replace("{{ratio}}", "1,10")
FREES_SAID = FREES_SAID.replace("{{floor}}", "1,0").replace("{{margin}}", "0,1")
OWED_SAID = PANEL_WORDS["hours"].replace("{{hours}}", "72")
WIDTHS = {"390": {"width": 390, "height": 844}, "desktop": None}

PANEL = """([frees, owed]) => {
  const sheet = document.querySelector('#sheet');
  if (!sheet || !sheet.hasAttribute('data-open')) return null;
  const facts = Object.fromEntries([...sheet.querySelectorAll('[data-part="key-value"]')]
    .map(row => [...row.children].map(cell => cell.textContent.trim())));
  return {frees: facts[frees] ?? null, owed: facts[owed] ?? null};
}"""


async def main():
    journal = Journal("R-row907 — the panel never says a ratio that frees nothing")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        errors = []
        for width, viewport in WIDTHS.items():
            context, page = await (open_desktop(browser) if viewport is None else open_page(browser, viewport=viewport))
            page.on("pageerror", lambda error: errors.append(str(error)))
            for part, frees in (("time-or-ratio", FREES_SAID), ("time-only", None)):
                panel = await read_at(
                    page, f"torrent-panel-ratio-{part}", PANEL, [FREES_LABEL, OWED_LABEL], wait=PANEL_IN
                )
                await shot(page, f"torrent-ratio-{width}-{part}")
                journal.check(
                    f"{width} · {part}: its « {FREES_LABEL} » line reads {frees!r}",
                    panel is not None and panel["frees"] == frees,
                    repr(panel and panel["frees"]),
                )
                journal.check(
                    f"{width} · {part}: its « {OWED_LABEL} » line says « {OWED_SAID} »",
                    panel is not None and panel["owed"] == OWED_SAID,
                    repr(panel and panel["owed"]),
                )
            await context.close()
        await browser.close()
    journal.summary(errors)


if __name__ == "__main__":
    asyncio.run(main())
