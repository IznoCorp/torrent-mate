"""R-row1005 — the downloads list card says the SERVED judgement of an obligation, as its panel does.

The list card read « en cours » from `satisfiedAt` alone, and a row met by the seed time since a stricter
rule bound it is served with `satisfiedAt` null and `satisfiedBy` set (row 960): its card said « Obligation
en cours », with no date, beside a panel saying « terminée, par le temps de partage » (row 1005). The card,
the panel, the legend, the removal confirmation and the alert now read ONE derivation
(`features/trackers/obligation-state.ts`). The hours a torrent has shared are floored, never rounded up
beside a « Partage dû » they have not reached (finding B).

WHAT IS READ, at 390 and on desktop, on the named states posed on an INVENTED entry (no real title,
tracker nor figure), the `OBLIGATION_CASES` of `design/src/harness/states/trackers.ts`:

1. `torrent-card-obligation-<case>` — the card wears « Obligation en cours » exactly when the obligation is
   owed, « Obligation terminée » exactly when it is met, never both nor neither, with a due date only while
   it is owed; the legend names the same one;
2. `torrent-panel-obligation-<case>` — the panel's « Obligation » line says the same state in its own words,
   and a met obligation draws no « Échéance » line;
3. `torrent-panel-obligation-owed` — 71.68 h shared beside 72 h due reads « 71 h », never « 72 h ».

A capture of each state is written for the pull request (`obligation-state-<width>-card-<case>`,
`obligation-state-<width>-panel-<case>`).
"""

import asyncio
import json
import pathlib

from common import (
    PANEL_IN,
    SETTLED,
    Journal,
    browser_channel,
    chrome_launch_args,
    open_desktop,
    open_page,
    read_at,
    shot,
)
from playwright.async_api import async_playwright

SOURCE = pathlib.Path(__file__).resolve().parents[1] / "design/src"
TORRENT_WORDS = json.loads((SOURCE / "i18n/fr.json").read_text(encoding="utf-8"))["screens"]["torrents"]
PANEL_WORDS = TORRENT_WORDS["panel"]
OBLIGATION_LABEL = PANEL_WORDS["obligation"]
DEADLINE_LABEL = PANEL_WORDS["deadline"]
OBSERVED_LABEL = PANEL_WORDS["observed"]
OPEN_WORDS = TORRENT_WORDS["obligationOpen"]
DONE_WORDS = TORRENT_WORDS["obligationDone"]
# The posed `metEarlierAt` of `met-earlier`, as the panel's day formatter writes it (1790700000, 16:40 UTC).
MET_EARLIER_DAY = "29 septembre"  # french-ok: rendered output the rule asserts
# The hours the owed state's torrent has shared (71.68 h), floored: never the 72 h it owes.
SHARED_SAID = PANEL_WORDS["observedSeedTime"].replace("{{hours}}", "71")
# Each state: its id part, the state both the card and the panel must say, the panel's « Obligation » line.
CASES = (
    ("owed", "running", PANEL_WORDS["obligationRunning"]),
    ("met-seed-time", "met", PANEL_WORDS["obligationMetNowBy"]["seedTime"]),
    ("met-ratio", "met", PANEL_WORDS["obligationMetNowBy"]["ratio"]),
    ("met-earlier", "running", PANEL_WORDS["obligationMetEarlier"].replace("{{date}}", MET_EARLIER_DAY)),
)
WIDTHS = {"390": {"width": 390, "height": 844}, "desktop": None}

CARD = """() => {
  const row = document.querySelector('#view [data-part="torrents/row"]');
  if (!row) return null;
  const part = (name) => row.querySelector(`[data-part="${name}"]`);
  return {
    open: part('torrents/obligation-open')?.textContent.trim() ?? null,
    done: part('torrents/obligation-done')?.textContent.trim() ?? null,
    deadline: part('torrents/deadline')?.textContent.trim() ?? null,
    legend: [...document.querySelectorAll('#view [data-part="legend"] span')].map(span => span.textContent.trim()),
  };
}"""
PANEL = """([obligation, deadline, observed]) => {
  const sheet = document.querySelector('#sheet');
  if (!sheet || !sheet.hasAttribute('data-open')) return null;
  const facts = Object.fromEntries([...sheet.querySelectorAll('[data-part="key-value"]')]
    .map(row => [...row.children].map(cell => cell.textContent.trim())));
  return {obligation: facts[obligation] ?? null, deadline: facts[deadline] ?? null, observed: facts[observed] ?? null};
}"""


def legend_says(card, words):
    """Whether the legend over the list names a code.

    Args:
        card: What the card reading returned.
        words: The code's words.

    Returns:
        True when one of the legend's entries carries the words.
    """
    return any(words in entry for entry in card["legend"])


async def main():
    """Read each named state's card and panel at each width and journal the state each says."""
    journal = Journal("R-row1005 — the downloads list card says the served judgement of the obligation")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        errors = []
        for width, viewport in WIDTHS.items():
            context, page = await (open_desktop(browser) if viewport is None else open_page(browser, viewport=viewport))
            page.on("pageerror", lambda error: errors.append(str(error)))
            for part, state, said in CASES:
                running = state == "running"
                card = await read_at(page, f"torrent-card-obligation-{part}", CARD, wait=SETTLED)
                await shot(page, f"obligation-state-{width}-card-{part}")
                journal.check(
                    f"{width} · card {part}: wears « {OPEN_WORDS if running else DONE_WORDS} » and not the other",
                    card is not None
                    and (card["open"], card["done"]) == ((OPEN_WORDS, None) if running else (None, DONE_WORDS)),
                    repr(card and (card["open"], card["done"])),
                )
                journal.check(
                    f"{width} · card {part}: its legend names « {OPEN_WORDS if running else DONE_WORDS} » and not the other",
                    card is not None
                    and legend_says(card, OPEN_WORDS) == running
                    and legend_says(card, DONE_WORDS) == (not running),
                    repr(card and card["legend"]),
                )
                journal.check(
                    f"{width} · card {part}: a due date is drawn only while the obligation is owed",
                    card is not None and (card["deadline"] is not None) == running,
                    repr(card and card["deadline"]),
                )
                panel = await read_at(
                    page,
                    f"torrent-panel-obligation-{part}",
                    PANEL,
                    [OBLIGATION_LABEL, DEADLINE_LABEL, OBSERVED_LABEL],
                    wait=PANEL_IN,
                )
                await shot(page, f"obligation-state-{width}-panel-{part}")
                journal.check(
                    f"{width} · panel {part}: its « {OBLIGATION_LABEL} » line says « {said} », the card's state",
                    panel is not None and panel["obligation"] == said,
                    repr(panel and panel["obligation"]),
                )
                journal.check(
                    f"{width} · panel {part}: its « {DEADLINE_LABEL} » line is drawn only while the obligation is owed",
                    panel is not None and (panel["deadline"] is not None) == running,
                    repr(panel and panel["deadline"]),
                )
                if part == "owed":
                    journal.check(
                        f"{width} · panel {part}: 71.68 h shared read « {SHARED_SAID} », never 72 h beside the 72 h due",
                        panel is not None
                        and SHARED_SAID in (panel["observed"] or "")
                        and "72" not in (panel["observed"] or ""),
                        repr(panel and panel["observed"]),
                    )
            await context.close()
        await browser.close()
    journal.summary(errors)


if __name__ == "__main__":
    asyncio.run(main())
