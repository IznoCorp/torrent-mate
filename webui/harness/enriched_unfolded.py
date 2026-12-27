"""R411 — the ladder's words, and the four lines under « rangé dans la médiathèque » (row 867).

RE-AIMED (operator, 2026-12-23, answer A of row 867, replacing L24 OPEN 5 = B): under « rangé dans la
médiathèque » the journey sheet draws four flat lines, in his words — trié par catégorie · métadonnées
écrites · bande-annonce récupérée · déplacé sur un disque. « enrichi » and its three parts are no longer
drawn; the metadata line merges the metadata and the posters the journey read serves (the auditor's
safeguard): done only when both are done, in error while either failed — naming the one that failed —
and in progress while either runs. The card's ladder keeps its eight rungs.

WHAT IS READ:

  1. `sheet-journey-enriched-unfolded`: right under « rangé dans la médiathèque » stand its four lines, in
     the operator's order, each spelled from the ladder's one vocabulary (`surfaces.ladder`);
  2. the metadata line's state is the merge of the metadata and the posters the journey read holds (the
     posters run there: it reads in progress, never done), and the trailer's line its own;
  3. every line says its state in words: a done one its time, a running one « en cours depuis … », one
     not reached « à venir » — never « — » for all three;
  4. `sheet-journey-posters-failed`: the posters failed, the metadata line reads in error and names
     « affiches » with its cause — a failed poster fetch is never hidden behind a done metadata;
  5. every line of the sheet is a word of that vocabulary — a rung or a step — never one typed elsewhere;
  6. on « En cours » (`acq-card-rungs`), every card's figure counts the eight rungs and its chip names a
     rung — the four lines are the sheet's alone.
"""
import asyncio
import json
import pathlib
import re

from common import PANEL_IN, SETTLED, Journal, open_page, read_at, browser_channel, chrome_launch_args, running_lead
from playwright.async_api import async_playwright

SOURCE = pathlib.Path(__file__).resolve().parents[1] / "design/src"
WORDS = json.loads((SOURCE / "i18n/fr.json").read_text(encoding="utf-8"))
LADDER = WORDS["surfaces"]["ladder"]
# The decision block shares the sheet; its rows are R401's to read.
BLOCK_ROWS = {WORDS["surfaces"]["decision"][key] for key in ("chosen", "among", "by", "when", "state")}
SUBJECT = "President Curtis"
PIP = {"done": "success", "now": "info", "waiting": "waiting", "blocked": "danger",
       "aside": "neutral", "skipped": "neutral", "pending": "neutral"}
RUNG_COUNT = len(LADDER["rungs"])
# The four lines under « rangé », in the operator's order, by their keys.
LINES = ["sorted", "metadata", "trailer", "shelved"]
# The parts the metadata line merges.
MERGED = ("metadata", "posters")
# The state a merged line takes when none of its parts failed, the first present winning.
MERGE_ORDER = ("now", "waiting", "aside", "pending", "skipped")


def step_word(token):
    """A line under « rangé », as the vocabulary spells it.

    Args:
        token: The step's key.

    Returns:
        The line's name.
    """
    return LADDER["step"].replace("{{name}}", LADDER["steps"][token])


def merged_state(parts):
    """The metadata line's state, from the served metadata and posters (the auditor's safeguard).

    Args:
        parts: The served parts of the enrichment.

    Returns:
        The state the metadata line must show.
    """
    states = [part["state"] for part in parts if part["rung"] in MERGED]
    if "blocked" in states:
        return "blocked"
    return next((state for state in MERGE_ORDER if state in states), "done")


VOCABULARY = {*LADDER["rungs"].values()} | {step_word(token) for token in LADDER["steps"]}

# THE JOURNEY READ IS CACHED BY THE ID THE SHEET IS ADDRESSED BY (served-state P2), read off the served card.
SHEET = """async (subject) => ({
  rows: [...document.querySelectorAll('#sheet[data-open] [data-part="key-value"]')].map((row) => ({
    name: row.querySelector(':scope > span')?.textContent.trim(),
    tone: row.querySelector('[data-part="status-dot"]')?.dataset.tone ?? null,
    value: row.querySelectorAll(':scope > span')[1]?.textContent.trim()})),
  stages: window.__queries.getQueryData(['/api/v1/acquisition/journeys', await window.__ladderOf(subject)]) ?? []})"""

CARDS = """() => [...document.querySelectorAll('#view [data-part="card"]')].map((card) => ({
  text: card.textContent.replace(/[ \\n\\t]+/g, ' '),
  chips: [...card.querySelectorAll('[data-part="chip"]')].map((chip) => chip.textContent.trim())}))"""


def under_shelved(seen):
    """The rows drawn right under « rangé dans la médiathèque », and the served steps of that rung.

    Args:
        seen: The sheet's rows and the journey read, as `SHEET` returns them.

    Returns:
        The four rows under the rung (fewer when absent), the served steps, and the enrichment's parts.
    """
    shelved = next((stage for stage in seen["stages"] if stage["rung"] == "shelved"), {})
    steps = shelved.get("steps", [])
    enriched = next((step for step in steps if step["rung"] == "enriched"), {})
    names = [row["name"] for row in seen["rows"]]
    rung = LADDER["rungs"]["shelved"]
    at = names.index(rung) if rung in names else -1
    drawn = seen["rows"][at + 1:at + 1 + len(LINES)] if at >= 0 else []
    return drawn, steps, enriched.get("steps", [])


async def main():
    journal = Journal("R411 — the ladder's words, and the four lines under « rangé dans la médiathèque »")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        context, page = await open_page(browser)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))

        seen = await read_at(page, "sheet-journey-enriched-unfolded", SHEET, SUBJECT, wait=PANEL_IN + SETTLED)
        drawn, steps, parts = under_shelved(seen)
        journal.check("the journey read holds the metadata, the posters and the trailer",
                      sorted(part["rung"] for part in parts) == ["metadata", "posters", "trailer"], str(parts))
        journal.check("right under « rangé dans la médiathèque », its four lines in the operator's order",
                      [row["name"] for row in drawn] == [step_word(token) for token in LINES],
                      str([row["name"] for row in drawn]))
        served = {step["rung"]: step["state"] for step in steps}
        trailer = next((part["state"] for part in parts if part["rung"] == "trailer"), None)
        wanted = {"sorted": served.get("sorted"), "metadata": merged_state(parts),
                  "trailer": trailer, "shelved": served.get("shelved")}
        journal.check("the metadata line merges the metadata and the posters: in progress while the posters run",
                      len(drawn) == len(LINES) and wanted["metadata"] == "now"
                      and drawn[1]["tone"] == PIP["now"], str((wanted["metadata"], drawn[1:2])))
        journal.check("each line with the state its journey holds",
                      len(drawn) == len(LINES)
                      and all(row["tone"] == PIP[wanted[token]] for row, token in zip(drawn, LINES)),
                      str([(row["tone"], wanted[token]) for row, token in zip(drawn, LINES)]))
        # 3. Each line says its state in words, the interface wording the epochs served (K4b-G3):
        # « en cours depuis » is the catalogue's lead.
        running = running_lead(WORDS)
        upcoming = LADDER["upcoming"]

        def says(state, value):
            """Whether a line's value says its state in words."""
            if state == "done":
                return bool(re.search(r"\d{1,2} h \d{2}", value or ""))
            if state == "now":
                return (value or "").startswith(running)
            return value == upcoming

        mute = [(row["name"], wanted[token], row["value"]) for row, token in zip(drawn, LINES)
                if not says(wanted[token], row["value"])]
        journal.check("every line says its state in words — a time, « en cours depuis … », « à venir »",
                      len(drawn) == len(LINES) and mute == [], str(mute))
        names = [row["name"] for row in seen["rows"]]
        stray = [name for name in names if name not in VOCABULARY and name not in BLOCK_ROWS]
        journal.check("every ladder line of the sheet is a word of the one vocabulary", stray == [], str(stray))

        # 4. THE POSTERS FAILED: the metadata line reads in error and names them, with their cause.
        failed = await read_at(page, "sheet-journey-posters-failed", SHEET, SUBJECT, wait=PANEL_IN + SETTLED)
        drawn, _, parts = under_shelved(failed)
        posters = next((part for part in parts if part["rung"] == "posters"), {})
        said = LADDER["partFailedCause"].replace("{{parts}}", LADDER["parts"]["posters"]).replace(
            "{{cause}}", LADDER["causeShort"].get(posters.get("reason", ""), ""))
        metadata = next((row for row in drawn if row["name"] == step_word("metadata")), {})
        journal.check("the journey read holds posters failed beside a done metadata",
                      posters.get("state") == "blocked"
                      and any(part["rung"] == "metadata" and part["state"] == "done" for part in parts), str(parts))
        journal.check(f"the metadata line reads in error and says « {said} »",
                      metadata.get("tone") == PIP["blocked"] and metadata.get("value") == said, str(metadata))

        cards = await read_at(page, "acq-card-rungs", CARDS)
        counted = LADDER["figure"].split("{{position}}")[1].replace("{{count}}", str(RUNG_COUNT))
        fractions = [card for card in cards if counted not in card["text"]]
        journal.check(f"every card on « En cours » counts the {RUNG_COUNT} rungs, never the lines",
                      cards and fractions == [], str([card["text"][:60] for card in fractions]))
        # A chip names the rung in the present until it is done, then in the past (ruling A of row 415).
        rungs = set(LADDER["rungs"].values()) | set(LADDER["rungsInProgress"].values())
        journal.check("every card names a rung, never a step",
                      all(any(chip in rungs for chip in card["chips"]) for card in cards),
                      str([card["chips"] for card in cards]))

        await context.close()
        await browser.close()
    journal.summary(errors)


if __name__ == "__main__":
    asyncio.run(main())
