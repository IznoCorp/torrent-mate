"""R207 — one ladder, from the wish to Plex, read by the card and the journey sheet.

Three lists used to answer « where is this medium »: the card's five-position
strip, the journey's five stages and the pipeline's nine steps. The ladder is
ONE list of eight rungs — demandé, cherché sur les trackers, release choisie,
téléchargé, copié dans la zone de tri, identifié, rangé dans la médiathèque,
vérifié dans Plex (operator, 2026-12-23, answer A of row 867) — and the card's
strip and the journey sheet are two READERS of it (§13: one derivation per
question).

What this holds, at the phone's real width:

1. THE CARD. On `acq-card-rungs` (« En vol ») and `acq-todo-loaded` (« À
   traiter »), every card on the ladder draws eight cells,
   its strip does not overflow, and line 2 names the current rung WHOLE (§12:
   nothing essential truncated) after its figure « étape n sur 8 », n being the
   current cell's position.
2. THE AGREEMENT. For every such card, the journey sheet opened on the same
   medium names the same current rung — the card and the sheet cannot disagree
   because they read one list. RE-AIMED OUT LOUD: the sheet is opened in the
   state that drew its card. It was opened in the LAST state for every card, so
   a card of the first state was read against the other world's journey, and
   agreed only while the reset re-read the queue under the previous state's
   scenario — an accident the frame's boot list carried, gone with it.
   RE-AIMED OUT LOUD (maquette-season-recovery, DECIDED 1): a journey is one
   ACQUISITION's, not a title's — the sheet is opened on the key the card
   carries (`data-acquisition`, « Silo|S03 »). Opened by title, Silo's season
   card was read against the title's own journey, another acquisition.
3. THE ORDER. The sheet draws the eight rungs in the ruled order, read from the
   i18n resources by their keys, and opens « rangé dans la médiathèque » into its
   four lines — trié par catégorie, métadonnées écrites, bande-annonce récupérée,
   déplacé sur un disque — from the same answer, right under it. RE-AIMED OUT LOUD
   (row 867, replacing L24 OPEN 5 = B): « enrichi » and its three parts were drawn
   there; R411 holds the four lines' states.
4. THE REASON. On `acq-card-blocked`, the card stopped on « identifié » is
   `blocked` there and carries its reason in full.

FIVE RUNGS, NOT EIGHT, ON THE CARDS (RULINGS 2, re-read): the cards live in
« En vol » and « À traiter », and there the real rows stand on téléchargement,
arrivé, identifié, rangé and vérifié dans Plex. RE-AIMED OUT LOUD: this hold
read six rungs on « En cours » alone, reached through the rows waiting to be
taken, found nothing and shelved today — which left « En cours ». No row is
invented to fill the picture; the eight are read whole on the sheet, where they
all exist. « vérifié dans Plex » is reached on the cards by ONE row, Star Trek's,
and that row is ruling 6's DERIVATION of its real settled row — a settled row
carrying no match to confirm joins neither list.

5. NO WISH OR SEARCH DONE WITHOUT ITS DATE (round one, A5). « demandé » and
   « cherché » are passed only on the date the row carries: on every such
   card's sheet, either one passed has a time. The later rungs' times come from
   the journey's shared template, an older defect this does not read.
6. A FOLDER DROPPED BY HAND STARTS AT « ARRIVÉ ». Nobody asked for it, searched
   it, took it or downloaded it: on its card the four rungs before « arrivé »
   are not passed.

7. THE FIGURE STANDS AT THE STRIP'S END (row 867, option A, the auditor's condition (i); control
   round c4, finding 1). On every card on the ladder the DRAWN figure — the `.frac` of the strip's
   row, never the visually hidden copy the state line keeps for a screen reader — exists, says the
   expected « étape n sur 8 », starts at or after the strip's right edge, shares the strip's line,
   and its row does not overflow. Read at 390 px and at 320 px, the narrowest phone, on the two
   lists, then on a desktop window on the two lists and behind the dim of the journey sheet's two
   states (finding 3: the cards behind it are the same cards, drawn the same way).

THE CHIP'S TENSE (operator, 2026-12-12, ruling A of row 415): the card's chip names the current
rung in the PRESENT while it has not run yet or is running (« étape 5 sur 8 · copie dans la zone de
tri », « étape 7 sur 8 · rangement dans la médiathèque ») and in the PAST once it is done (« copié dans
la zone de tri », « rangé dans la médiathèque »). A rung waiting, stopped or
set aside keeps its past-tense name. The journey sheet names every rung, whichever its state, so
it keeps the past-tense list.

THE CURRENT RUNG, RE-READ OUT LOUD: it was the first cell not passed. A rung
the row never lived now precedes the passed ones, so the current rung is the one
in motion, waiting or stopped, else the one after the last passed — on the card
and on the sheet alike.
"""
import asyncio
import json
import pathlib

from common import ACTED, PANEL_IN, SETTLED, Journal, open_desktop, open_page, browser_channel, chrome_launch_args
from playwright.async_api import async_playwright

# The narrowest phone the harness measures (`responsive.py`'s PHONES), where the strip's dots give way
# to the figure that never shrinks.
NARROW = {"viewport": {"width": 320, "height": 844}}
# The journey sheet's two named states whose cards stand behind its dim on a desktop window: the ones the
# pull request's captures show (control round c4, finding 3).
SHEET_STATES = ("sheet-journey", "sheet-journey-posters-failed")
# The ruled order of the ladder, by the keys its names are written under.
RUNGS = ["requested", "searched", "grabbed", "downloading", "arrived",
         "identified", "shelved", "verified"]
# Where the cards on the ladder are drawn: what is in flight, and what waits for
# the operator's hand.
LADDER_STATES = ("acq-card-rungs", "acq-todo-loaded")
# The rungs the real rows stand on across those two lists. RE-AIMED OUT LOUD:
# « vérifié dans Plex » left it — only a DISAGREEING Plex match waits there, and
# no real row carries one; the eight are held whole on the journey sheet.
REACHED = {"downloading", "arrived", "identified", "shelved"}
# The four lines the sheet opens « rangé dans la médiathèque » into (row 867).
# RE-AIMED OUT LOUD: the three steps and « enrichi »'s three parts are four flat
# lines now, the metadata merging the posters. R411 holds their states.
STEPS = ["sorted", "metadata", "trailer", "shelved"]
# The rows the seeds say were dropped in the staging area by hand.
SEEDS = pathlib.Path(__file__).resolve().parents[1] / "design/src/mocks/seeds"
DROPPED = {row["title"] for name in ("stuck.json", "stuck-loaded.json")
           for row in json.loads((SEEDS / name).read_text(encoding="utf-8"))
           if row.get("droppedByHand")}
# The queue's rows stopped on the scrape: blocked on « identifié ».
BLOCKED_ROWS = {row["title"] for row in json.loads((SEEDS / "blocked.json").read_text(encoding="utf-8"))}
# The time a sheet draws for a rung nobody recorded one for.
NO_TIME = "—"
# The state of a rung the row has not reached, or never lived.
PENDING = "pending"


def named(rung):
    """The rung's name as a card draws it, bare or waiting on his answer.

    Args:
        rung: The name the card drew.

    Returns:
        The rung's own name: ruling 30 draws a rung waiting on the operator's
        answer as « <rung> — à confirmer », and that is still that rung.
    """
    template = LADDER.get("toConfirm", "")
    head, _, tail = template.partition("{{rung}}")
    if rung and template and rung.startswith(head) and rung.endswith(tail):
        return rung[len(head):len(rung) - len(tail)]
    return rung


def current_of(states):
    """The index of the rung a ladder stands on.

    Args:
        states: The rungs' states, in order.

    Returns:
        The rung in motion, waiting or stopped; else the one after the last
        passed; the last when every one is passed.
    """
    # RE-AIMED OUT LOUD: a rung never lived (`skipped`, a direct add's start) is
    # not where a ladder stands, like one not reached — the card's own rule.
    active = next((index for index, state in enumerate(states)
                   if state not in ("done", PENDING, "skipped")), None)
    if active is not None:
        return active
    passed = max((index for index, state in enumerate(states) if state == "done"), default=-1)
    return min(passed + 1, len(states) - 1)

WORDS = json.loads((pathlib.Path(__file__).resolve().parents[1]
                    / "design/src/i18n/fr.json").read_text(encoding="utf-8"))
LADDER = WORDS["surfaces"].get("ladder", {"rungs": {}, "steps": {}, "step": "", "figure": ""})
# RE-AIMED (2026-10-01): a done rung with no time recorded now says « fait »;
# « demandé » and « cherché » passed owe their TIME, so the word is refused too.
DONE_WORD = WORDS["surfaces"]["ladder"].get("doneUntimed")

CARDS = """() => [...document.querySelectorAll('#view [data-part="card"]')]
  .filter(card => card.querySelector('[data-part="card/strip"]'))
  .map(card => {
    const strip = card.querySelector('[data-part="card/strip"]');
    const cells = [...strip.querySelectorAll('[data-part="card/step"]')];
    const rung = card.querySelector('[data-part="card/meta"] [data-part="chip"]');
    // THE DRAWN FIGURE, never the copy the state line keeps for a screen reader: that copy is
    // visually hidden (`sr-only`) and says the figure whether or not it is drawn anywhere.
    const row = card.querySelector('[data-part="card/strip-row"]');
    const figure = row ? row.querySelector(':scope > .frac') : null;
    const said = card.querySelector('[data-part="card/meta"] > span:first-child');
    const box = (node) => { const r = node.getBoundingClientRect(); return {left: r.left, right: r.right, top: r.top, bottom: r.bottom}; };
    const stripBox = box(strip);
    const figureBox = figure ? box(figure) : null;
    const rowBox = row ? box(row) : null;
    return {
      title: card.querySelector('[data-part="card/title"]').textContent,
      acquisition: window.__seedKeyOf(card) || card.querySelector('[data-part="card/title"]').textContent,
      cells: cells.length,
      states: cells.map(cell => cell.dataset.state),
      overflow: strip.scrollWidth > strip.clientWidth + 1,
      rung: rung ? rung.textContent : null,
      rungWhole: rung ? rung.scrollWidth <= rung.clientWidth + 1 : false,
      figure: figure ? figure.textContent : null,
      said: said && said.dataset.part === 'card/figure-said' ? said.textContent : null,
      // THE LAYOUT: where the drawn figure stands against the strip it counts, and whether its row
      // holds it. `onLine` is one row: the two boxes share some height (a wrapped figure sits below).
      atEnd: figureBox ? figureBox.left >= stripBox.right - 0.5 : false,
      onLine: figureBox ? figureBox.top < stripBox.bottom && stripBox.top < figureBox.bottom : false,
      inRow: figureBox && rowBox ? figureBox.right <= rowBox.right + 0.5 && figureBox.left >= rowBox.left - 0.5 : false,
      rowOverflow: row ? row.scrollWidth > row.clientWidth + 1 : true,
      drawn: figure ? Math.round(figureBox.left) + '→' + Math.round(figureBox.right) + ' beside the strip ' +
        Math.round(stripBox.left) + '→' + Math.round(stripBox.right) : 'no drawn figure',
      reason: (card.querySelector('[data-part="card/reason"]') || {}).textContent || null,
    };
  })"""

SHEET = """() => [...document.querySelectorAll('#sheet[data-open] [data-part="key-value"]')]
  .map(row => ({
    name: row.firstElementChild.textContent,
    value: row.lastElementChild.textContent.trim(),
    tone: row.querySelector('[data-part="status-dot"]')?.dataset.tone ?? null,
    // THE TONE READ BY VALUE: the sheet emits it computed, and the one literal
    // emitter of this value went with the Arrivées page.
    done: row.querySelector('[data-part="status-dot"]')?.dataset.tone === 'success',
  }))"""


async def go(page, journal, state):
    """Asks for a named state, and holds that it exists rather than crashing."""
    answer = await page.evaluate(
        "(id)=>{try{window.__go(id);return null}catch(error){return String(error)}}", state)
    journal.check(f"the named state {state} exists", answer is None, answer or "")


def rung_name(key):
    """The name a rung is drawn under on the journey sheet (always the past tense)."""
    return LADDER["rungs"].get(key, key)


def chip_name(key, state):
    """The name a card's chip draws a rung under, by the rung's state.

    Args:
        key: The rung's key.
        state: The rung's state on the card or the sheet.

    Returns:
        The past-tense name of a finished rung, the present-tense one of any other.
    """
    if state == "done":
        return rung_name(key)
    return LADDER["rungsInProgress"].get(key, key)


def step_name(key):
    """The name a step of « rangé » is drawn under, as its line spells it."""
    return LADDER["step"].replace("{{name}}", LADDER["steps"].get(key, key))


def expected_figure(card):
    """The figure a ladder card must say: « étape n sur 8 », n its current cell's position.

    Args:
        card: A card as `CARDS` read it, its `states` filled.

    Returns:
        The figure's words, from the one template the i18n resources hold.
    """
    return LADDER["figure"].replace(
        "{{position}}", str(current_of(card["states"]) + 1)).replace("{{count}}", str(len(RUNGS)))


def check_figure_drawn(journal, card, where):
    """Holds the figure DRAWN at the strip's end, on its line, in a row that does not overflow.

    The visually hidden copy the state line keeps for a screen reader says the figure whether or not
    it is drawn anywhere, so this reads the drawn one (`.frac` of the strip's row) and then the other.

    Args:
        journal: The rule's journal.
        card: A card as `CARDS` read it.
        where: What was read — the width and the state — for the verdict's words.
    """
    wanted = expected_figure(card)
    journal.check(
        f"{where}: « {card['title']} » draws « {wanted} » at the strip's end, on its line, in a row that holds it",
        card["figure"] == wanted and card["said"] == wanted and card["atEnd"] and card["onLine"]
        and card["inRow"] and not card["rowOverflow"] and card["cells"] == len(RUNGS) and not card["overflow"],
        f"drawn={card['figure']!r} said={card['said']!r} {card['drawn']} atEnd={card['atEnd']} "
        f"onLine={card['onLine']} inRow={card['inRow']} rowOverflow={card['rowOverflow']}")


async def read_cards(page, journal, state, wait=SETTLED):
    """Asks for a state and reads the ladder cards it draws.

    Args:
        page: The page.
        journal: The rule's journal.
        state: The named state.
        wait: What to wait after asking.

    Returns:
        The cards `CARDS` reads, in the state's order.
    """
    await go(page, journal, state)
    await page.wait_for_timeout(wait)
    return await page.evaluate(CARDS)


async def main():
    journal = Journal("R207 — one ladder, read by the card and the journey sheet")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        context, page = await open_page(browser)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))

        cards = []
        for state in LADDER_STATES:
            await go(page, journal, state)
            await page.wait_for_timeout(SETTLED)
            cards += [{**card, "state": state} for card in await page.evaluate(CARDS)]
        journal.check("cards on the ladder are drawn", len(cards) >= 6, str(len(cards)))
        for card in cards:
            journal.check(
                f"« {card['title']} » draws eight cells, no overflow",
                card["cells"] == len(RUNGS) and not card["overflow"],
                f"{card['cells']} cells, overflow={card['overflow']}")
            card["current"] = current_of(card["states"])
            position = card["current"]
            journal.check(
                f"« {card['title']} » names its current rung whole, after its figure",
                named(card["rung"]) == chip_name(RUNGS[position], card["states"][position]) and card["rungWhole"]
                and card["figure"] == expected_figure(card),
                f"figure={card['figure']!r} rung={card['rung']!r} whole={card['rungWhole']}")
            check_figure_drawn(journal, card, f"at 390 px, {card['state']}")
        reached = {RUNGS[card["current"]] for card in cards}
        journal.check("the real rows reach the rungs they stand on across « En vol » and « À traiter » (RULINGS 2)",
                      REACHED <= reached, f"{sorted(reached, key=RUNGS.index)} — wanted at least {sorted(REACHED, key=RUNGS.index)}")

        # THE FIGURE AT THE NARROWEST PHONE: the dots give way, the figure stays whole beside them.
        narrow, narrow_page = await open_page(browser, **NARROW)
        narrow_page.on("pageerror", lambda error: errors.append(str(error)))
        narrow_cards = 0
        for state in LADDER_STATES:
            for card in await read_cards(narrow_page, journal, state):
                check_figure_drawn(journal, card, f"at 320 px, {state}")
                narrow_cards += 1
        journal.check("cards on the ladder are drawn at 320 px", narrow_cards >= 6, str(narrow_cards))
        await narrow.close()

        # THE SAME ON A DESKTOP WINDOW, and BEHIND THE JOURNEY SHEET'S DIM (control round c4, finding 3):
        # the cards the sheet's captures show behind it are drawn by the same `cardMarkup`, so their figure
        # stands at the strip's end there too, not beside the chip.
        desktop, desk = await open_desktop(browser)
        desk.on("pageerror", lambda error: errors.append(str(error)))
        for state in LADDER_STATES:
            for card in await read_cards(desk, journal, state):
                check_figure_drawn(journal, card, f"at 1440 px, {state}")
        for state in SHEET_STATES:
            behind = await read_cards(desk, journal, state, wait=PANEL_IN + SETTLED)
            open_sheet = await desk.evaluate("()=>!!document.querySelector('#sheet[data-open]')")
            journal.check(f"at 1440 px, {state}: the sheet is open and cards stand behind its dim",
                          open_sheet and len(behind) >= 1, f"open={open_sheet} cards={len(behind)}")
            for card in behind:
                check_figure_drawn(journal, card, f"at 1440 px behind the sheet, {state}")
        await desktop.close()

        # THE AGREEMENT: the sheet opened on each card's medium names its rung,
        # in the state that drew the card.
        drawn_in = LADDER_STATES[-1]
        for card in cards:
            if card["state"] != drawn_in:
                drawn_in = card["state"]
                await go(page, journal, drawn_in)
                await page.wait_for_timeout(SETTLED)
            await page.evaluate(f"()=>window.__ladderOf({json.dumps(card['acquisition'])}).then((id)=>window.__panel.produce('ladder', id))")
            await page.wait_for_timeout(PANEL_IN)
            rows = await page.evaluate(SHEET)
            ladder_rows = [row for row in rows if row["name"] in
                           {rung_name(key) for key in RUNGS}]
            # The sheet's pips: passed, not reached (neutral), or where it stands.
            sheet_states = ["done" if row["done"] else PENDING if row["tone"] == "neutral" else "now"
                            for row in ladder_rows]
            # The sheet names the rung in the past; the card's chip tenses it by its state.
            sheet_at = current_of(sheet_states) if ladder_rows else None
            # The sheet's pips tell passed, to come or "now" for every other state, so the tense is the
            # card's own state: what is compared is WHICH rung each names.
            current = (chip_name(next((key for key in RUNGS if rung_name(key) == ladder_rows[sheet_at]["name"]), ""),
                                 card["states"][card["current"]])
                       if ladder_rows else None)
            journal.check(
                f"« {card['title']} »: the sheet's current rung is the card's",
                current is not None and current == named(card["rung"]),
                f"sheet={current!r} card={card['rung']!r}")
            # ONE SOURCE FOR THE STEPS TOO: past « rangé », its three steps are
            # passed — read from the answer, never from a list of the sheet's own.
            asked = [row for row in ladder_rows if row["name"] in (rung_name("requested"), rung_name("searched"))]
            journal.check(
                f"« {card['title']} »: « demandé » and « cherché », passed, carry their time",
                len(asked) == 2 and all(row["value"] not in (NO_TIME, DONE_WORD) for row in asked if row["done"]),
                str([row["name"] for row in asked if row["done"] and row["value"] in (NO_TIME, DONE_WORD)]))
            if card["current"] > RUNGS.index("shelved") or all(state == "done" for state in card["states"]):
                steps = [row for row in rows if row["name"] in {step_name(key) for key in STEPS}]
                journal.check(
                    f"« {card['title']} »: past « rangé », the sheet's three steps are passed",
                    len(steps) == len(STEPS) and all(row["done"] for row in steps), str(steps))
            await page.evaluate("()=>window.__panel.close()")
            await page.wait_for_timeout(ACTED)

        # A FOLDER DROPPED BY HAND starts at « arrivé », in both worlds.
        await go(page, journal, "acq-card-requester")
        await page.wait_for_timeout(SETTLED)
        dropped = [card for card in cards + await page.evaluate(CARDS) if card["title"] in DROPPED]
        journal.check(
            "a folder dropped by hand passed no rung before « arrivé »",
            # ONE SUBJECT, said out loud: the game folder, the second, was never an
            # acquisition card (the sort files it « autre ») and left the seeds.
            bool(DROPPED) and len({card["title"] for card in dropped}) >= 1
            and all(not any(state == "done" for state in card["states"][:RUNGS.index("arrived")])
                    for card in dropped),
            str([(card["title"], card["states"][:RUNGS.index("arrived")]) for card in dropped]))

        # THE ORDER, and « rangé » opened from the same answer.
        await page.evaluate("()=>window.__go('sheet-journey')")
        await page.wait_for_timeout(PANEL_IN)
        rows = [row["name"] for row in await page.evaluate(SHEET)]
        wanted = []
        for key in RUNGS:
            wanted.append(rung_name(key))
            if key == "shelved":
                wanted.extend(step_name(step) for step in STEPS)
        journal.check("the sheet draws the eight rungs in the ruled order, « rangé dans la médiathèque » "
                      "opened into its four lines right under it",
                      rows[:len(wanted)] == wanted, str(rows))

        # THE REASON, in full, under a blocked rung.
        await go(page, journal, "acq-card-blocked")
        await page.wait_for_timeout(SETTLED)
        # RE-AIMED OUT LOUD: « À traiter » also holds a card blocked on its LAST
        # rung (a Plex match to confirm); this hold reads the cards stopped on
        # « identifié ». A POSITIVE SUBJECT (round one, A12): it filtered the
        # cards blocked there and then asserted they were — true of any list.
        # It reads the rows the queue's seed says are stopped on the scrape.
        stopped = await page.evaluate(CARDS)
        blocked = [card for card in stopped if card["title"] in BLOCKED_ROWS]
        journal.check(
            "a card stopped on « identifié » is blocked there, with its reason in full",
            len(blocked) == len(BLOCKED_ROWS) and bool(blocked) and all(
                len(card["states"]) == len(RUNGS)
                and card["states"][RUNGS.index("identified")] == "blocked"
                and card["rung"] == chip_name("identified", "blocked")
                and card["reason"] for card in blocked),
            str([(card["title"], card["rung"], bool(card["reason"])) for card in blocked]))

        journal.check("no JS error", not errors, str(errors))
        await context.close()
        await browser.close()
    journal.summary()


if __name__ == "__main__":
    asyncio.run(main())
