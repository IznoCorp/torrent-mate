"""R-row880 — a torrent that owes seeding never reads « no deadline » (row 880).

Trackers → Torrents drew « Aucune échéance » for a torrent whose tracker's rule makes it owe days of
seeding: the words were false, something is owed and its date is not recorded. The server now serves
what the deadline is (`Download.deadlineState`, and `rulesTracker` for the tracker whose seeding rules
are not written), and the card and the panel word each state. Unknown is never free.

WHAT IS READ, at 390 and on desktop, on the named states posed on an INVENTED entry (no real title,
tracker nor figure):

1. `torrent-card-deadline-<state>` — the card's deadline mark says the state's own words, the served
   tracker named where the rules are missing, and carries the served state;
2. `torrent-panel-deadline-<state>` — the panel's « Échéance » line says the same words, and its
   « Obligation » line follows the same state, never « aucune » beside it;
3. its « Échéance » value, wrapped or not, ends at the row's right edge with its neighbours: every line of
   its text ends there, none starts beside the caption (review 1457 c1, at 390 the rules sentence wraps);
4. no card nor panel reads the old « none » words, whose key is gone.

A capture of each state is written for the pull request (`torrent-deadline-<width>-<state>`).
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
SCREENS = json.loads((SOURCE / "i18n/fr.json").read_text(encoding="utf-8"))["screens"]
TORRENT_WORDS = SCREENS["torrents"]
STATE_WORDS = TORRENT_WORDS.get("deadlineStates", {})
DEADLINE_LABEL = TORRENT_WORDS["panel"]["deadline"]
OBLIGATION_LABEL = TORRENT_WORDS["panel"]["obligation"]
# The invented tracker the named states pose (`INVENTED_TRACKER` of `harness/states/trackers.ts`).
INVENTED_TRACKER = "rivertrack"
# Each named state's id part, the served state it poses, the tracker its words name, the panel key of
# its « Obligation » line (no obligation row is bound to the invented entry).
STATES = (
    ("owed-undated", "owedUndated", None, "obligationUnrecorded"),
    ("rules-unwritten", "rulesUnwritten", INVENTED_TRACKER, "obligationRulesUnwritten"),
    ("rules-unknown", "rulesUnknown", None, "obligationUnknown"),
    ("seed-time-unknown", "seedTimeUnknown", None, "obligationRunning"),
)
WIDTHS = {"390": {"width": 390, "height": 844}, "desktop": None}

CARD = """() => {
  const mark = document.querySelector('#view [data-part="torrents/row"] [data-part="torrents/deadline"]');
  return mark ? {text: mark.textContent.trim(), state: mark.dataset.deadlineState ?? null} : null;
}"""
PANEL = """([label, owed]) => {
  const sheet = document.querySelector('#sheet');
  if (!sheet || !sheet.hasAttribute('data-open')) return null;
  const facts = Object.fromEntries([...sheet.querySelectorAll('[data-part="key-value"]')]
    .map(row => [...row.children].map(cell => cell.textContent.trim())));
  // EVERY LINE OF THE DEADLINE VALUE ENDS AT THE ROW'S RIGHT EDGE: a wrapped value read line by line.
  const row = [...sheet.querySelectorAll('[data-part="key-value"]')]
    .find(r => r.firstElementChild?.textContent.trim() === label);
  let edges = null;
  if (row) {
    const range = document.createRange();
    range.selectNodeContents(row.lastElementChild);
    const right = row.getBoundingClientRect().right;
    edges = [...range.getClientRects()].filter(rect => rect.width > 0).map(rect => Math.round(right - rect.right));
  }
  return {line: facts[label] ?? null, obligation: facts[owed] ?? null, edges};
}"""


def words_of(state, tracker):
    """The words a state says, its tracker named.

    Args:
        state: The served deadline state.
        tracker: The tracker its words name, if any.

    Returns:
        The sentence, or a marker when the catalogue has none.
    """
    return STATE_WORDS.get(state, "<no copy>").replace("{{tracker}}", tracker or "")


async def main():
    journal = Journal("R-row880 — a torrent that owes seeding never reads « no deadline »")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        errors = []
        for width, viewport in WIDTHS.items():
            context, page = await (open_desktop(browser) if viewport is None else open_page(browser, viewport=viewport))
            page.on("pageerror", lambda error: errors.append(str(error)))
            for part, state, tracker, owed_key in STATES:
                said = words_of(state, tracker)
                card = await read_at(page, f"torrent-card-deadline-{part}", CARD, wait=SETTLED)
                await shot(page, f"torrent-deadline-{width}-card-{part}")
                journal.check(
                    f"{width} · card {part}: its deadline mark says « {said} », state {state}",
                    card == {"text": said, "state": state},
                    repr(card),
                )
                panel = await read_at(
                    page, f"torrent-panel-deadline-{part}", PANEL, [DEADLINE_LABEL, OBLIGATION_LABEL], wait=PANEL_IN
                )
                await shot(page, f"torrent-deadline-{width}-panel-{part}")
                journal.check(
                    f"{width} · panel {part}: its « {DEADLINE_LABEL} » line says « {said} »",
                    panel is not None and panel["line"] == said,
                    repr(panel and panel["line"]),
                )
                edges = panel and panel["edges"]
                journal.check(
                    f"{width} · panel {part}: every line of its « {DEADLINE_LABEL} » value ends at the right edge",
                    bool(edges) and all(gap <= 2 for gap in edges),
                    f"gaps to the right edge, line by line: {edges!r}",
                )
                owed = TORRENT_WORDS["panel"].get(owed_key, "<no copy>")
                journal.check(
                    f"{width} · panel {part}: its « {OBLIGATION_LABEL} » line says « {owed} », never « aucune »",
                    panel is not None and panel["obligation"] == owed,
                    repr(panel and panel["obligation"]),
                )
            await context.close()
        await browser.close()
    journal.check(
        "the old « none » words are gone from the catalogue",
        "noDeadline" not in TORRENT_WORDS,
        repr(TORRENT_WORDS.get("noDeadline")),
    )
    journal.summary(errors)


if __name__ == "__main__":
    asyncio.run(main())
