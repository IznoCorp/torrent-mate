"""R-row960 — the panel says which rule binds an obligation, and never an old date for a met it no longer is.

An obligation snapshots its tracker's rule when it is added. A row written under a looser rule than the
tracker's today was judged met by the old floor alone (row 960). The server now judges every row under the
stricter of the two, floor by floor, and serves which rule binds (`ruleShown`), the written rule and today's,
and the date of a stamp the binding rule no longer holds (`metEarlierAt`). The panel says the binding rule in
the one rule formatter, and never « terminée le <ancienne date> » for a row met only since.

WHAT IS READ, at 390 and on desktop, on the named states posed on an INVENTED entry (no real title, tracker
nor figure), the states of `RULE_CASES` in `harness/states/trackers.ts`:

1. `torrent-panel-rule-today-stricter` — « Règle appliquée » names today's rule, stricter than the written
   one; the « Obligation » line says it had been met under the written rule, with that date, and runs;
2. `torrent-panel-rule-written-stricter` — « Règle appliquée » names the written rule, stricter than today's;
3. `torrent-panel-rule-mixed` — « Règle appliquée » names the stricter of the two, floor by floor, and both;
4. `torrent-panel-rule-met-since` — the « Obligation » line says met by the ratio, with no date;
5. `torrent-panel-ratio-time-or-ratio` (R-row907's state, rule unchanged) — no « Règle appliquée » line;
6. on each of the four states, the « Ratio qui libère » line names the floor of the rule applied and never
   the tracker's: the written rule may bind, and then the floor is not the tracker's today.

A capture of each state is written for the pull request (`torrent-rule-<width>-<state>`).
"""

import asyncio
import json
import pathlib

from common import PANEL_IN, Journal, browser_channel, chrome_launch_args, open_desktop, open_page, read_at, shot
from playwright.async_api import async_playwright

SOURCE = pathlib.Path(__file__).resolve().parents[1] / "design/src"
WORDS = json.loads((SOURCE / "i18n/fr.json").read_text(encoding="utf-8"))
PANEL_WORDS = WORDS["screens"]["torrents"]["panel"]
DURATION_WORDS = WORDS["settingValue"]["duration"]
RULE_LABEL = PANEL_WORDS.get("ruleShown", "<no copy>")
OBLIGATION_LABEL = PANEL_WORDS["obligation"]
FREES_LABEL = PANEL_WORDS["ratioFrees"]
# The figures of every `RULE_CASES` state (`harness/states/trackers.ts`): the binding floor 1.0 and the margin 0.1.
FREES_SAID = PANEL_WORDS.get("ratioFreesValue", "<no copy>")
for slot, figure in (("ratio", "1,10"), ("floor", "1,0"), ("margin", "0,1")):
    FREES_SAID = FREES_SAID.replace("{{" + slot + "}}", figure)
# The word the line must not use for a floor the written rule may have set.
TRACKER_WORD = "tracker"
WIDTHS = {"390": {"width": 390, "height": 844}, "desktop": None}
# The posed `metEarlierAt` of `torrent-panel-rule-today-stricter`, as the panel's day formatter writes it.
MET_EARLIER_DAY = "29 septembre"  # french-ok: rendered output the rule asserts (1790700000, 16:40 UTC)


def fill(template: str, **values: str) -> str:
    """Fill a catalogue sentence's `{{name}}` slots.

    Args:
        template: The sentence, as the catalogue holds it.
        **values: What each slot names.

    Returns:
        The sentence.
    """
    for name, value in values.items():
        template = template.replace("{{" + name + "}}", value)
    return template


def rule(ratio: str, days: int) -> str:
    """A time-or-ratio rule in the catalogue's words, as the one rule formatter writes it.

    Args:
        ratio: The ratio floor, written to one decimal.
        days: The seed time owed, in whole days.

    Returns:
        The rule in words.
    """
    time = fill(DURATION_WORDS["d_one" if days == 1 else "d_other"], count=str(days))
    return fill(PANEL_WORDS["rule"]["time_or_ratio"], ratio=ratio, time=time)


LOOSE, STRICT, HALF, LONG_LOOSE = rule("0,0", 3), rule("1,0", 3), rule("0,5", 3), rule("0,0", 4)
# Each state: its id part, the « Règle appliquée » line it reads, and its « Obligation » line (None: unread).
CASES = [
    (
        "today-stricter",
        fill(PANEL_WORDS.get("ruleShownToday", "<no copy>"), rule=STRICT, written=LOOSE),
        fill(PANEL_WORDS.get("obligationMetEarlier", "<no copy>"), date=MET_EARLIER_DAY),
    ),
    ("written-stricter", fill(PANEL_WORDS.get("ruleShownWritten", "<no copy>"), rule=STRICT, today=HALF), None),
    (
        "mixed",
        fill(PANEL_WORDS.get("ruleShownMixed", "<no copy>"), rule=rule("1,0", 4), written=LONG_LOOSE, today=STRICT),
        None,
    ),
    (
        "met-since",
        fill(PANEL_WORDS.get("ruleShownToday", "<no copy>"), rule=STRICT, written=LOOSE),
        PANEL_WORDS.get("obligationMetNowBy", {}).get("ratio", "<no copy>"),
    ),
]

PANEL = """([rule, obligation, frees]) => {
  const sheet = document.querySelector('#sheet');
  if (!sheet || !sheet.hasAttribute('data-open')) return null;
  const facts = Object.fromEntries([...sheet.querySelectorAll('[data-part="key-value"]')]
    .map(row => [...row.children].map(cell => cell.textContent.trim())));
  return {rule: facts[rule] ?? null, obligation: facts[obligation] ?? null, frees: facts[frees] ?? null};
}"""


async def main():
    """Read each named state's panel at each width and journal what its rule and obligation lines say."""
    journal = Journal("R-row960 — the panel says which rule binds an obligation")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        errors = []
        for width, viewport in WIDTHS.items():
            context, page = await (open_desktop(browser) if viewport is None else open_page(browser, viewport=viewport))
            page.on("pageerror", lambda error: errors.append(str(error)))
            for part, said, obligation in CASES:
                panel = await read_at(
                    page, f"torrent-panel-rule-{part}", PANEL, [RULE_LABEL, OBLIGATION_LABEL, FREES_LABEL], wait=PANEL_IN
                )
                await shot(page, f"torrent-rule-{width}-{part}")
                journal.check(
                    f"{width} · {part}: its « {RULE_LABEL} » line reads {said!r}",
                    panel is not None and panel["rule"] == said,
                    repr(panel and panel["rule"]),
                )
                journal.check(
                    f"{width} · {part}: its « {FREES_LABEL} » line reads {FREES_SAID!r}, naming no tracker",
                    panel is not None
                    and panel["frees"] == FREES_SAID
                    and TRACKER_WORD not in (panel["frees"] or "").lower(),
                    repr(panel and panel["frees"]),
                )
                if obligation is not None:
                    journal.check(
                        f"{width} · {part}: its « {OBLIGATION_LABEL} » line reads {obligation!r}",
                        panel is not None and panel["obligation"] == obligation,
                        repr(panel and panel["obligation"]),
                    )
            panel = await read_at(
                page, "torrent-panel-ratio-time-or-ratio", PANEL, [RULE_LABEL, OBLIGATION_LABEL, FREES_LABEL], wait=PANEL_IN
            )
            journal.check(
                f"{width} · the written rule and today's alike: no « {RULE_LABEL} » line",
                panel is not None and panel["rule"] is None,
                repr(panel and panel["rule"]),
            )
            await context.close()
        await browser.close()
    journal.summary(errors)


if __name__ == "__main__":
    asyncio.run(main())
