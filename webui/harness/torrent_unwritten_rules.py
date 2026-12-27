"""R-row1019 — a torrent whose obligation has no written rule says « règles non renseignées », not a duration.

An obligation whose tracker's seeding rules are not written is served `seedRule` unknown with floors of 0
(`Obligation.seedRule`). The panel drew it as « Partage dû 0 h » and « Obligation en cours », and the card as
« Obligation en cours »: a duration and a progress that do not exist. The card, the panel and the removal
confirmations now read ONE judgement (`features/trackers/obligation-state.ts`, `stateOf` answering `unknown`)
and say what the Trackers already say.

WHAT IS READ, at 390 and on desktop, on the named states posed on an INVENTED entry (no real title, tracker nor
figure) whose obligation is unknown and whose deadline is served `rulesUnwritten`, as the server serves the pair:

1. `torrent-card-unwritten-rules` — the card wears neither « Obligation en cours » nor « Obligation terminée »,
   its legend names neither, and the deadline mark says the rules are not written, with no date;
2. `torrent-panel-unwritten-rules` — the panel's « Obligation » line and its « Partage dû » line say « règles non
   renseignées », no line says « 0 h », none draws « Ratio qui libère », and the « Échéance » line is the served
   state's words;
3. `torrent-remove-confirm-unwritten-rules` — « Retirer de qBittorrent » on it opens a confirmation that names the
   tracker's rules as not written and says TorrentMate does not know whether the torrent must still be shared, and
   that removing it stops its sharing without being able to say the obligation was fulfilled: no « en cours », no
   « libérée », no « infraction ».

A capture of each state is written for the pull request (`unwritten-rules-<width>-card`, `-panel`, `-dialog`).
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
OWED_LABEL = PANEL_WORDS["seedOwed"]
RATIO_LABEL = PANEL_WORDS["ratioFrees"]
DEADLINE_LABEL = PANEL_WORDS["deadline"]
UNWRITTEN = PANEL_WORDS["obligationRulesUnwritten"]
RUNNING = PANEL_WORDS["obligationRunning"]
HOURS_ZERO = PANEL_WORDS["hours"].replace("{{hours}}", "0")
OPEN_WORDS = TORRENT_WORDS["obligationOpen"]
DONE_WORDS = TORRENT_WORDS["obligationDone"]
# The deadline the server serves with the rules unwritten, naming the invented tracker of the named state.
INVENTED_TRACKER = "rivertrack"
DEADLINE_SAID = TORRENT_WORDS["deadlineStates"]["rulesUnwritten"].replace("{{tracker}}", INVENTED_TRACKER)
REMOVE_WORDS = json.loads((SOURCE / "i18n/fr.json").read_text(encoding="utf-8"))["verbs"]["trackers"]["remove"]
DIALOG_HEAD = REMOVE_WORDS["obligationUnwritten"].replace("{{tracker}}", INVENTED_TRACKER).replace("\xa0", " ")
DIALOG_BODY = REMOVE_WORDS["obligationUnwrittenBody"].strip().replace("\xa0", " ")
RUNNING_DIALOG = REMOVE_WORDS["obligation"].replace("{{tracker}}", INVENTED_TRACKER).replace("\xa0", " ")
# What the application cannot promise for a rule it does not know: a release, a breach, a fulfilled obligation.
PROMISES = ("libérée", "infraction", "clôt", "remplie avant")  # french-ok: rendered words the rule refuses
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
DIALOG = """() => {
  const open = document.querySelector('[data-part="dialog"][data-open]');
  return open ? open.textContent.replace(/\\u00a0/g, ' ').replace(/[ \\n\\t]+/g, ' ').trim() : null;
}"""
PANEL = """([obligation, owed, ratio, deadline]) => {
  const sheet = document.querySelector('#sheet');
  if (!sheet || !sheet.hasAttribute('data-open')) return null;
  const facts = Object.fromEntries([...sheet.querySelectorAll('[data-part="key-value"]')]
    .map(row => [...row.children].map(cell => cell.textContent.trim())));
  return {
    obligation: facts[obligation] ?? null, owed: facts[owed] ?? null, ratio: facts[ratio] ?? null,
    deadline: facts[deadline] ?? null, values: Object.values(facts),
  };
}"""


async def main():
    """Read each named state's card and panel at each width and journal what they say."""
    journal = Journal("R-row1019 — an obligation with no written rule says its rules are not written")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        errors = []
        for width, viewport in WIDTHS.items():
            context, page = await (open_desktop(browser) if viewport is None else open_page(browser, viewport=viewport))
            page.on("pageerror", lambda error: errors.append(str(error)))
            card = await read_at(page, "torrent-card-unwritten-rules", CARD, wait=SETTLED)
            await shot(page, f"unwritten-rules-{width}-card")
            journal.check(
                f"{width} · card: wears neither « {OPEN_WORDS} » nor « {DONE_WORDS} »",
                card is not None and card["open"] is None and card["done"] is None,
                repr(card and (card["open"], card["done"])),
            )
            journal.check(
                f"{width} · card: its legend names neither « {OPEN_WORDS} » nor « {DONE_WORDS} »",
                card is not None and not any(OPEN_WORDS in entry or DONE_WORDS in entry for entry in card["legend"]),
                repr(card and card["legend"]),
            )
            journal.check(
                f"{width} · card: its deadline mark says « {DEADLINE_SAID} », with no date",
                card is not None and card["deadline"] == DEADLINE_SAID,
                repr(card and card["deadline"]),
            )
            panel = await read_at(
                page,
                "torrent-panel-unwritten-rules",
                PANEL,
                [OBLIGATION_LABEL, OWED_LABEL, RATIO_LABEL, DEADLINE_LABEL],
                wait=PANEL_IN,
            )
            await shot(page, f"unwritten-rules-{width}-panel")
            journal.check(
                f"{width} · panel: its « {OBLIGATION_LABEL} » line says « {UNWRITTEN} », never « {RUNNING} »",
                panel is not None and panel["obligation"] == UNWRITTEN,
                repr(panel and panel["obligation"]),
            )
            journal.check(
                f"{width} · panel: its « {OWED_LABEL} » line says « {UNWRITTEN} », never a duration",
                panel is not None and panel["owed"] == UNWRITTEN,
                repr(panel and panel["owed"]),
            )
            journal.check(
                f"{width} · panel: no line says « {HOURS_ZERO} » and none draws « {RATIO_LABEL} »",
                panel is not None
                and panel["ratio"] is None
                and not any(HOURS_ZERO in value for value in panel["values"]),
                repr(panel and (panel["ratio"], panel["values"])),
            )
            journal.check(
                f"{width} · panel: its « {DEADLINE_LABEL} » line says « {DEADLINE_SAID} »",
                panel is not None and panel["deadline"] == DEADLINE_SAID,
                repr(panel and panel["deadline"]),
            )
            dialog = await read_at(page, "torrent-remove-confirm-unwritten-rules", DIALOG, wait=SETTLED)
            await shot(page, f"unwritten-rules-{width}-dialog")
            journal.check(
                f"{width} · dialog: says « {DIALOG_HEAD} » and that TorrentMate does not know whether it must still be shared",
                dialog is not None and DIALOG_HEAD in dialog and DIALOG_BODY in dialog,
                repr(dialog),
            )
            journal.check(
                f"{width} · dialog: never says « {RUNNING_DIALOG} » nor promises a release or a fulfilled obligation",
                dialog is not None
                and RUNNING_DIALOG not in dialog
                and not any(promise in dialog for promise in PROMISES),
                repr(dialog),
            )
            await context.close()
        await browser.close()
    journal.summary(errors)


if __name__ == "__main__":
    asyncio.run(main())
