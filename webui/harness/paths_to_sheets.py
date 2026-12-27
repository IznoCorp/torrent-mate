"""R122 — NE-DOIT-PAS-9: no medium is drawn without a path to its sheet.

THE CLAUSE. « ne jamais afficher un média sans chemin vers sa fiche ».
`product-intent-map.md` reads it `partly`: the FIVE poster galleries
`harness/gallery.py` names are served, and the LIST ROWS — a follow row, an
arrival row, a search result, a torrent's row — and the galleries outside those five are
**unproved**. This rule is that instrument, written with the producers that draw them.

WHAT A « PATH » IS, and this is the whole difficulty. It is not one attribute.
A medium is reachable when tapping it or long-pressing it leads to its sheet,
and the interface spells that in three ways, all of them contracts the
document-level delegation reads:

  * `data-mediasheet` — the direct act, « Voir la fiche »
  * `data-panel` — a long press raises the medium's panel, which carries the
    act above. A row reachable only this way is still reachable, and refusing
    it would be refusing the interface's own gesture vocabulary.
  * `data-go`/`data-navgo` to a media path — the frame's navigation.

A ROW THAT CARRIES NONE OF THE THREE IS A DEAD END, and that is what this rule
refuses.

WHAT IT DOES NOT READ, said before what it does: whether every path LANDS. That
is `gallery.py`'s subject on the five it names. This rule reads REACHABILITY,
on the surfaces it does not cover — which is the half the clause map calls unproved.

ONE LANDING IT DOES READ: OF TWO MEDIA OF ONE TITLE, EACH OPENS ITS OWN SHEET.
A twin of a drawn medium — its title, another provider's number — is put into
the list the surface reads, both are opened by a finger, from the poster and
from the panel's « Voir la fiche », and the addresses reached must name the two
numbers. The acts named the title alone and both opened the first one's sheet
(2026-12-27).

AND IT READS THE ROWS THAT NAME A MEDIUM, never every row on the page. A
section heading, a pill, a counter and a guidance sentence name no medium and
owe no path; a rule that demanded one of them would be refused by the first
honest surface it met.
"""
import asyncio
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from common import ACTED, Journal, PANEL_IN, PANEL_OUT, SETTLED, open_page, browser_channel, chrome_launch_args

from playwright.async_api import async_playwright

# THE SURFACES THIS RULE COVERS, each named with why it is not somebody else's.
# `gallery.py` holds the five poster galleries; these are the LIST rows and the
# two galleries outside them, which is exactly what the clause map calls
# unproved.
#
# AND EACH IS READ WHERE IT IS DRAWN. A page's rows are in `#view`; a SCREEN's
# are in its own body, drawn over the page. B-555: the search results were read
# in `#view` — the « En cours » cards UNDER the add screen — so « a search
# result » held green over the wrong subject until « En cours » had none left.
PAGE = "#view"
SURFACES = (
    ("acq-follows-list", "a follow row", PAGE),
    ("acq-follows-group", "a follow row, grouped", PAGE),
    ("acq-now-loaded", "an acquisition in flight", PAGE),
    # RE-AIMED OUT LOUD: the Arrivées page's loaded state left with it and takes NO
    # successor. Its folders are « À traiter »'s in the same world, measured
    # there: one row names a medium, the two others wear `data-nonmedia` —
    # nobody identified them, and they owe no sheet — which is under this
    # rule's floor of rows. An identified arrival is a card of « En cours »,
    # read by acq-now-loaded above.
    ("lib-list", "a library row", PAGE),
    ("acq-add-results", "a search result", '[data-region="screen-add/body"]'),
    # RE-AIMED OUT LOUD: the « Torrents » tab of « Trackers » draws one row per
    # download entry, and each names a medium — its title is a path like any
    # other list row's.
    ("torrents-list", "a torrent's row", PAGE),
)

# A ROW THAT NAMES A MEDIUM. Read from the markup's own vocabulary rather than
# from a class: `data-panel` and `data-mediasheet` carry a TITLE, `data-tile`
# and `data-add` name a medium by position in a list the page draws.
NAMING = """(scope)=>{
  // `card`, `tile` AND `torrents/row` — RE-AIMED OUT LOUD, from « card and
  // tile, and no third »: the « Torrents » tab's row is the third, a row that
  // names a medium. A bare `[data-part="row"]` is still emitted nowhere, and
  // `check-markup-contracts` refuses it — a value selected and emitted nowhere
  // is a rule selecting nothing.
  const rows = [...document.querySelectorAll(
    `${scope} [data-part="card"], ${scope} [data-part="tile"], ${scope} [data-part="torrents/row"]`)];
  // WHICH BRANCH CARRIED THE ROW, not merely whether one did. A disjunction
  // reports the same green whether all four of its arms answer or only one
  // does, and « only one does » is a rule that has quietly narrowed to a single
  // attribute without anyone reading it — measured here: every row on all six
  // surfaces was carried by one branch alone. The carrier is named and tallied,
  // so the narrowing sits on the GREEN line where a reader meets it.
  const carrier = (node) => {
    if (node.matches('[data-mediasheet], [data-panel]')) return "self/sheet";
    if (node.matches('[data-tile], [data-add], [data-sug]')) return "self/list";
    if (node.querySelector('[data-mediasheet], [data-panel]')) return "descendant";
    if (node.closest('[data-go], [data-navgo]')) return "ancestor";
    return null;
  };
  // A ROW THAT NAMES NO IDENTIFIED MEDIUM OWES NO SHEET, and the markup says
  // which: `data-nonmedia` is what an arrival wears while it is still a folder
  // nobody has identified. Demanding a path from it would be demanding a link
  // to a sheet that does not exist, which is the same broken promise read from
  // the other side.
  const named = rows.filter((node) => (node.textContent || '').trim().length > 0
    && !('nonmedia' in node.dataset));
  const dead = named.filter((node) => carrier(node) === null);
  const by = {};
  for (const node of named) {
    const which = carrier(node);
    if (which) by[which] = (by[which] || 0) + 1;
  }
  return {
    drawn: named.length,
    kinds: {card: rows.filter((n) => n.dataset.part === "card").length,
            tile: rows.filter((n) => n.dataset.part === "tile").length,
            row: rows.filter((n) => n.dataset.part === "torrents/row").length},
    by,
    // THE COUNT AND THE SAMPLE ARE TWO THINGS. They used to be one: the list
    // was sliced to four and its length was then printed as the number of dead
    // ends, so a wholly dead surface of twelve rows reported « 4 dead of 12 »
    // and a reader had no way to tell a partial failure from a total one.
    deadCount: dead.length,
    dead: dead.slice(0, 4).map(
      (node) => (node.textContent || '').replace(/[ \\n\\t]+/g, ' ').trim().slice(0, 60)),
  };}"""


# WHERE A TWIN IS PUT: the state, the read that serves the list, the list within it.
TWINS = (
    ("acq-follows-list", "a follow", "/api/v1/acquisition/followed", ""),
    ("discover-full", "a suggestion", "/api/v1/acquisition/suggestions", "suggestions"),
    ("acq-now-loaded", "a card of the queue", "/api/v1/acquisition/to-handle", "inFlight"),
    ("torrents-list", "a torrent", "/api/v1/acquisition/downloads", "downloads"),
)

# THE TWIN OF THE FIRST IDENTIFIED MEDIUM OF THE LIST, right after it. Every id it carries is its own.
PUT_A_TWIN = """([address, list])=>{
  let put = null;
  for (const [key, data] of window.__queries.getQueriesData({queryKey: [address]})) {
    const rows = list === "" ? data : data?.[list];
    if (!Array.isArray(rows)) continue;
    const at = rows.findIndex((row) => row.ids && (row.ids.tvdb || row.ids.tmdb));
    if (at < 0) continue;
    const twin = {...rows[at], ids: Object.fromEntries(Object.keys(rows[at].ids).map((name) => [name, '99000' + name.length])),
      ...('journeyId' in rows[at] ? {journeyId: 'tunnel-twin', acquisitionId: null} : {}),
      ...('id' in rows[at] ? {id: 'twin'} : {}),
      ...('infoHash' in rows[at] ? {infoHash: 'ab'.repeat(20)} : {})};
    const both = [...rows.slice(0, at + 1), twin, ...rows.slice(at + 1)];
    window.__queries.setQueryData(key, list === "" ? both : {...data, [list]: both});
    put = {title: twin.title, mine: Object.values(rows[at].ids).map(String), twin: Object.values(twin.ids).map(String)};
  }
  return put;}"""

# THE NTH CARD OF A TITLE, and a place on its poster or its body.
CARD_OF = """([title, nth, part])=>{
  const cards = [...document.querySelectorAll('#view [data-part="card"]')]
    .filter((card) => card.querySelector('[data-mediasheet]')?.dataset.mediasheet === title);
  const node = cards[nth]?.querySelector(part);
  if (!node) return {drawn: cards.length};
  node.scrollIntoView({block: 'center', behavior: 'instant'});
  const box = node.getBoundingClientRect();
  return {drawn: cards.length, x: box.left + box.width / 2, y: box.top + Math.min(box.height / 2, 40)};}"""


async def opened_by(page, state, address, inside, nth, through_panel):
    """Opens the sheet of one of two media of a title, by a finger.

    Args:
        page: The page.
        state: The named state.
        address: The read that serves the list.
        inside: The list within the answer, or an empty string.
        nth: Which of the two, 0 for the one drawn, 1 for its twin.
        through_panel: Whether the finger goes by the panel's « Voir la fiche ».

    Returns:
        The twin put in, and the path reached.
    """
    await page.evaluate("(id)=>window.__go(id)", state)
    # « Découvrir » in its list, where a card has a poster and a body.
    await page.evaluate("()=>window.__store.write({sugMode: 'list'})")
    await page.evaluate("()=>window.__mocks?.quiet()")
    await page.wait_for_timeout(SETTLED)
    put = await page.evaluate(PUT_A_TWIN, [address, inside])
    await page.wait_for_timeout(SETTLED)
    if put is None:
        return None, "no list held"
    aim = [put["title"], nth, '[data-part="card/body"]' if through_panel else "[data-mediasheet]"]
    await page.evaluate(CARD_OF, aim)
    await page.wait_for_timeout(SETTLED)
    at = await page.evaluate(CARD_OF, aim)
    if "x" not in at:
        return put, f"{at['drawn']} card(s) of the title"
    await page.touchscreen.tap(at["x"], at["y"])
    await page.wait_for_timeout(PANEL_IN + 700)
    if through_panel:
        act = await page.query_selector("#sheetin [data-mediasheet]")
        if act is None:
            return put, "a panel with no « Voir la fiche »"
        await act.scroll_into_view_if_needed()
        box = await act.bounding_box()
        await page.touchscreen.tap(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        await page.wait_for_timeout(PANEL_OUT + ACTED)
    return put, await page.evaluate("()=>location.pathname")


async def twins_open_their_own_sheet(page, journal):
    """Of two media of one title, each opens its own sheet, from its poster and from its panel.

    Args:
        page: The page.
        journal: Where the holds are recorded.
    """
    for state, what, address, inside in TWINS:
        for through_panel in (False, True):
            reached = []
            for nth in (0, 1):
                put, path = await opened_by(page, state, address, inside, nth, through_panel)
                reached.append((put, path))
            by = "its panel's « Voir la fiche »" if through_panel else "its poster"
            journal.check(
                f"{what}, two media of one title: {by} opens each one's own sheet",
                all(put is not None and path.startswith("/media/")
                    and path.rsplit("/", 1)[-1] in put[one]
                    for (put, path), one in zip(reached, ("mine", "twin"), strict=True)),
                f"{[path for _, path in reached]}")


async def main():
    journal = Journal("R122 — NE-DOIT-PAS-9: every medium has a path to its sheet")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        context, page = await open_page(browser)
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(str(error)))

        for state, what, scope in SURFACES:
            await page.evaluate("(id)=>window.__go(id)", state)
            await page.evaluate("()=>window.__mocks?.quiet()")
            await page.wait_for_timeout(SETTLED)
            read = await page.evaluate(NAMING, scope)
            # THE FLOOR IS NOT DECORATION. A surface that draws nothing has no
            # dead end either, and « 0 of 0 reachable » is the vacuous pass this
            # rule would otherwise report on the day a state stops rendering.
            carriers = ", ".join(f"{name} {count}" for name, count
                                 in sorted(read["by"].items())) or "none"
            journal.check(
                f"{state} really draws rows, so « {what} » has a subject",
                read["drawn"] >= 3,
                f"{read['drawn']} row(s) — card {read['kinds']['card']}, "
                f"tile {read['kinds']['tile']}, row {read['kinds']['row']}")
            journal.check(
                f"every {what} carries a path to its sheet (NE-DOIT-PAS-9)",
                not read["deadCount"],
                f"{read['deadCount']} dead of {read['drawn']} — carried by "
                f"{carriers}{': ' + str(read['dead']) if read['dead'] else ''}")

        await twins_open_their_own_sheet(page, journal)

        journal.check("no JS error along the walk", not errors, str(errors))
        await context.close()
        await browser.close()
    journal.summary()


if __name__ == "__main__":
    asyncio.run(main())
