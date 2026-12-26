"""R-season-recovery-b and -g (the row) — « Demandée » on both sheets, until the library.

The operator's Q5 = A: the row of a season whose whole recovery is launched says « Demandée » on the
series sheet AND the follow sheet, followed or not, until the season reaches the library; Q17 = A: one
mark at a time — « En file — pipeline en cours » while the ask waits, then « Demandée ». RE-AIMED
(operator, 2026-12-23, answer A of row 867, replacing Q19): who launched it is not drawn — no « auto »
on the cards nor « Demandée · auto » on a season's sheet.

WHAT IT HOLDS:

  R-season-recovery-b  Silo S03 (followed) reads « Demandée » on the media sheet AND the follow
                       panel, the act « Récupérer la saison 3 » withdrawn; the one-off (R158's subject,
                       not followed) the same on its sheet; still « Demandée » when the pack has
                       arrived in the staging area and when the card is stopped in « À traiter »; gone
                       once the season is shelved, the fraction then `7/7`; while the ask waits on
                       the pipeline, « En file » and no « Demandée » (one mark at a time), and once the
                       pipeline is idle again the ask is taken: « Demandée », « En file » gone, with no
                       reload; on the SERIES sheet the mark sits in the row's head, visible with the
                       season folded, as on the follow sheet; while the season's recovery runs, the
                       follow's own status and acts say so — no « En attente de torrent », no
                       « Chercher maintenant », no « Aucune release conforme » on its Suivis card.
  R-season-recovery-g  the row's half: on the two automatic subjects the row's ONE chip reads
                       « Demandée », as on the manual subject — no « auto » on any of them.
  R-season-recovery-h  the row's head (row 420): the mark and its rung never stand between the count
                       and the shortfall — the count and « N manquant(s) » share the line « Saison n »
                       opens, as on every season, and the mark leads the count on that line or takes
                       a line of its own under it; on the media sheet and the follow panel, on a
                       phone and on a desktop.
"""
import asyncio

from common import PANEL_IN, SETTLED, Journal, open_desktop, open_page, browser_channel, chrome_launch_args
from playwright.async_api import async_playwright

REQUESTED = "Demandée"  # french-ok: the row's mark, asserted as drawn
WAITING = "En file"  # french-ok: the queued mark's words, asserted as drawn
PENDING = "En attente de torrent"  # french-ok: the follow's status while nothing is taken, asserted absent
SEARCH_NOW = "Chercher maintenant"  # french-ok: the follow's search act, asserted absent
NO_RELEASE = "Aucune release conforme"  # french-ok: the Suivis card's reason, asserted absent

# The row's « Demandée » on the series sheet with its season FOLDED — drawn, and visible.
FOLDED = """([title, season]) => {
  const mark = document.querySelector(`[data-asked-season="${CSS.escape(title + '|' + season)}"]`);
  const row = mark ? mark.closest('[data-part="season"]') : null;
  if (!row) return {found: false};
  if (row.open) row.querySelector('summary').click();
  return {found: true, open: row.open, inHead: !!mark.closest('summary'),
          visible: mark.checkVisibility({visibilityProperty: true, opacityProperty: true})};
}"""

# The follow sheet's own status and acts, and its Suivis card's reason.
FOLLOW = """(title) => {
  const heading = [...document.querySelectorAll('#sheetin [data-part="sheet/title"]')]
    .find((one) => one.textContent.trim() === title);
  const head = heading ? heading.parentElement : null;
  const card = [...document.querySelectorAll('#view [data-part="card"]')]
    .find((one) => ((one.querySelector('[data-part="card/title"]') || {}).textContent || '').trim() === title);
  return {
    found: !!head,
    status: head ? [...head.querySelectorAll(':scope > [data-part="chip"]')].map((one) => one.textContent.trim()) : [],
    acts: [...document.querySelectorAll('#sheetin [data-part="sheet/action"]')].map((one) => one.textContent.trim()),
    card: !!card,
    reason: card ? ((card.querySelector('[data-part="card/reason"]') || {}).textContent || '') : '',
  };
}"""

# The season row of one series' season, on whatever surface is up: its marks, its act, its fraction.
ROW = """([title, season]) => {
  // THE ROWS ON SCREEN: a panel closed by the next state leaves its rows in the tree, hidden.
  const rows = [...document.querySelectorAll('[data-part="season"]')].filter((row) => row.checkVisibility({
    visibilityProperty: true, opacityProperty: true})).filter((row) => {
    const act = row.querySelector('[data-grab-season], [data-asked-season]');
    const value = act ? (act.dataset.grabSeason || act.dataset.askedSeason) : '';
    if (value) return value === title + '|' + season;
    const figure = ((row.querySelector('summary') || {}).textContent || '').match(/\\d+/);
    return figure && Number(figure[0]) === season;
  });
  if (!rows.length) return {found: false};
  const row = rows[rows.length - 1];
  const summary = (row.querySelector('summary') || {}).textContent || '';
  const infoChips = [...row.querySelectorAll('[data-tone="info"]')].map((one) => one.textContent.trim());
  return {
    found: true,
    asked: [...row.querySelectorAll('[data-part="season/asked"]')].map((one) => one.textContent.trim()),
    queued: [...row.querySelectorAll('[data-part="season/queued"]')].map((one) => one.textContent.trim()),
    infoChips,
    act: !!row.querySelector(`[data-grab-season="${CSS.escape(title + '|' + season)}"]`),
    fraction: (summary.match(/\\d+\\/\\d+/) || [''])[0],
  };
}"""

# The head of one series' season row on screen: where its count, its shortfall and its mark stand.
HEAD = """([title, season]) => {
  const marks = [...document.querySelectorAll(`[data-asked-season="${CSS.escape(title + '|' + season)}"]`)]
    .filter((one) => one.checkVisibility({visibilityProperty: true, opacityProperty: true}));
  const summary = marks.length ? marks[marks.length - 1].closest('summary') : null;
  if (!summary) return {found: false};
  const box = (element) => {
    const rect = element.getBoundingClientRect();
    return {left: Math.round(rect.left), right: Math.round(rect.right), top: Math.round(rect.top),
            bottom: Math.round(rect.bottom)};
  };
  const count = summary.querySelector('.sfr');
  const shortfall = summary.querySelector('[data-part="season/missing"]');
  const mark = summary.querySelector('[data-part="season/asked"]');
  const standing = summary.querySelector('[data-part="season/standing"]');
  return {found: !!(count && shortfall && mark), count: count && box(count), shortfall: shortfall && box(shortfall),
          mark: mark && box(mark), standing: standing && box(standing)};
}"""


def head_holds(head):
    """Whether a season row's head keeps its count's line: count and shortfall on it, the mark not between.

    Args:
        head: What `HEAD` read.

    Returns:
        True when the count and the shortfall share one line, and the mark (and its rung) either
        ends before the count on that line or stands on a line below it.
    """
    if not head.get("found"):
        return False
    count, shortfall = head["count"], head["shortfall"]
    if abs(shortfall["top"] - count["top"]) > 4 or shortfall["left"] < count["right"]:
        return False
    for part in (head["mark"], head.get("standing")):
        if part is None:
            continue
        below = part["top"] >= count["bottom"]
        if not below and part["right"] > count["left"]:
            return False
    return True


async def at(page, state, title, season, panel=None):
    """Asks for a state (raising the follow panel over it when named) and reads the row."""
    await page.evaluate("(id)=>window.__go(id)", state)
    await page.wait_for_timeout(SETTLED * 2)
    if panel:
        await page.evaluate("(title)=>window.__panel.produce('media', title)", panel)
        await page.wait_for_timeout(PANEL_IN + SETTLED)
    return await page.evaluate(ROW, [title, season])


async def main():
    """Runs the rule."""
    journal = Journal("R-season-recovery-b, -g — « Demandée » on both sheets, until the library")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        context, page = await open_page(browser)
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))

        for state, where in (("season-row-requested-sheet", "the media sheet"),
                             ("season-row-requested-panel", "the follow panel")):
            row = await at(page, state, "Silo", 3)
            journal.check(f"R-b: Silo S03, followed, reads « Demandée » on {where}, the act withdrawn",
                          row.get("asked") == [REQUESTED] and not row.get("act"), str(row))
        row = await at(page, "season-row-requested-one-off", "Les aventures de Tintin", 3)
        journal.check("R-b: the one-off (not followed) reads « Demandée » on its sheet, the act withdrawn",
                      row.get("asked") == [REQUESTED] and not row.get("act"), str(row))
        for state in ("season-card-arrived", "season-card-blocked"):
            row = await at(page, state, "Silo", 3, panel="Silo")
            journal.check(f"R-b: at {state} the follow panel still reads « Demandée »",
                          row.get("asked") == [REQUESTED], str(row))
        for state in ("season-recovery-shelved-sheet", "season-recovery-shelved-panel"):
            row = await at(page, state, "Silo", 3)
            journal.check(f"R-b: at {state} the mark is gone and the row reads 7/7",
                          row.get("found") and not row.get("asked") and row.get("fraction") == "7/7", str(row))
        row = await at(page, "season-row-queued", "Silo", 3)
        journal.check("R-b: while the ask waits, « En file » and no « Demandée » — one mark at a time",
                      len(row.get("queued", [])) == 1 and WAITING in row["queued"][0] and not row.get("asked"),
                      str(row))
        # THE TRANSITION, with no reload: the pipeline goes idle and the supervisor admits the pass
        # that waited, which is the event the served mark (`searchQueued`) is read again on.
        await page.evaluate("()=>{window.__mocks.setPipelineState('idle');"
                            "window.__mocks.stream.emit('PipelineEnded', {});"
                            "window.__mocks.stream.emit('RunAdmitted', {kind: 'acquisition'});}")
        await page.wait_for_timeout(SETTLED * 3)
        row = await page.evaluate(ROW, ["Silo", 3])
        journal.check("R-b: once the pipeline is idle again, « Demandée » replaces « En file » — no reload",
                      row.get("asked") == [REQUESTED] and not row.get("queued"), str(row))

        # ONE PLACE ON BOTH SHEETS: the row's head, visible with the season folded.
        await at(page, "season-row-requested-sheet", "Silo", 3)
        await page.evaluate(FOLDED, ["Silo", 3])  # the first read folds the season, as a finger does
        await page.wait_for_timeout(SETTLED)
        folded = await page.evaluate(FOLDED, ["Silo", 3])
        journal.check("R-b: on the series sheet, « Demandée » sits in the row's head, visible with the season folded",
                      folded.get("found") and not folded.get("open") and folded.get("inHead")
                      and folded.get("visible"), str(folded))

        # THE FOLLOW SAYS WHAT RUNS: its season's pack downloads, nothing is searched.
        await at(page, "season-row-requested-panel", "Silo", 3)
        follow = await page.evaluate(FOLLOW, "Silo")
        journal.check("R-b: while the recovery runs, the follow sheet reads no « En attente de torrent » and "
                      "offers no « Chercher maintenant »; its Suivis card says no « Aucune release conforme »",
                      follow.get("found") and follow.get("card") and PENDING not in follow.get("status", [])
                      and follow.get("status") and SEARCH_NOW not in follow.get("acts", [])
                      and NO_RELEASE not in follow.get("reason", ""), str(follow))

        for state in ("season-row-requested-automatic-sheet", "season-row-requested-automatic-panel"):
            row = await at(page, state, "Silo", 3)
            journal.check(f"R-g: at {state} the row's ONE chip reads « Demandée », no « auto »",
                          row.get("asked") == [REQUESTED] and row.get("infoChips") == [REQUESTED], str(row))
        row = await at(page, "season-row-requested-sheet", "Silo", 3)
        journal.check("R-g: a manual recovery's row carries no « auto »",
                      not any("auto" in chip for chip in row.get("infoChips", [])), str(row))

        # THE HEAD KEEPS THE COUNT'S LINE, with a rung beside the mark (arrived) and with none.
        for case, panel in (("season-card-arrived", "Silo"), ("season-row-requested-sheet", None)):
            await at(page, case, "Silo", 3, panel=panel)
            head = await page.evaluate(HEAD, ["Silo", 3])
            journal.check(f"R-h: at {case}, on a phone, the count and « 1 manquant » share the head's line and "
                          "the mark does not stand between them", head_holds(head), str(head))

        journal.check("no JS error", not errors, str(errors))
        await context.close()
        context, page = await open_desktop(browser)
        for case, panel in (("season-card-arrived", "Silo"), ("season-row-requested-sheet", None)):
            await at(page, case, "Silo", 3, panel=panel)
            head = await page.evaluate(HEAD, ["Silo", 3])
            journal.check(f"R-h: at {case}, on a desktop, the count and « 1 manquant » share the head's line and "
                          "the mark does not stand between them", head_holds(head), str(head))
        await context.close()
        await browser.close()
    journal.summary()


if __name__ == "__main__":
    asyncio.run(main())
