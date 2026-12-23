"""R196 — « + » opens a fresh add screen, and « Identifier » still seeds the folder (B-340).

WHAT THE OPERATOR SAW. After a resolution's manual search, « + » opened the add
screen with the release name still in the field — « 0 résultat affiché sur 0
trouvé » — and the strip « 2 médias ajoutés » left over from an earlier visit.
The button handed the last entry query back in, and what the screen had added
was cleared only by the named states and the initial store.

WHAT THE OPERATOR EXPECTS. « + » opens a FRESH screen: an empty query, the
follow mode, nothing added. « Identifier » from a resolution keeps seeding the
folder's name, as it does.

THE WALK is the one the screenshot came from — back from the search, back from
the resolution under it (the search stacks, DECIDED 2 = A), over to
Acquisition by its tab, where « + » lives — taken by a finger from one
named state and never driven again in between — a named state resets the store,
and a reset in the middle would wipe the very leftovers this rule is about.

  i1. « IDENTIFIER » SEEDS THE FOLDER. From a resolution, the manual search
      opens the add screen in the identify mode with the folder's name in the
      field.
  f1. « + » AFTER IT OPENS EMPTY, in the follow mode — the screenshot itself.
  a1. A RESULT IS REALLY ADDED: the footer strip exists. Held before the second
      opening, or the three holds after it would prove nothing about leftovers.
  f2. « + » AGAIN: THE FIELD IS EMPTY, not the query just typed.
  f3. AND THE MODE IS FOLLOW.
  f4. AND NO STRIP SAYS WHAT A PREVIOUS VISIT ADDED.
  f5. AND THE SAME SEARCH TYPED AGAIN MARKS NO RESULT DONE — no row wears the
      check its earlier visit put on it. Held with the rows counted, so an
      answer that drew nothing cannot pass it.
  r0. AT REST THE EMPTY SCREEN OFFERS NO RECENT SEARCH (row 762): the product's
      list starts empty — a seeded one drew three searches he never made — and
      the note points to none.
  r1. THE EMPTY SCREEN OFFERS THE RECENT SEARCHES its note points to (B-314),
      on `acq-add-recent`, which seeds them: the chips are the store's own
      list, and there is at least one. The store's key was renamed `recent`
      and the screen kept reading `recents`, so the chips were gone under a
      note reading « Vos recherches récentes sont au-dessus » — the example
      the operator tried the flow with.
  r2. AND A FINGER ON ONE RUNS IT: the field takes the chip's words and
      results are drawn.
"""
import asyncio
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from common import ACTED, PANEL_IN, SETTLED, Journal, open_page, browser_channel, chrome_launch_args

from playwright.async_api import async_playwright

# « À TRAITER » WITH A FOLDER STUCK FOR A RESOLUTION — RE-AIMED OUT LOUD from
# the Arrivées page, which dies; the folder is the same kind, the tab its home.
START_STATE = "acq-todo-dense"
QUERY = "star wars"
# The add screen at rest with recent searches seeded (`states/acquisition.ts`): the product's own list starts empty.
RECENT_STATE = "acq-add-recent"
WORDS = json.loads((pathlib.Path(__file__).resolve().parents[1] / "design/src/i18n/fr.json").read_text(encoding="utf-8"))
# What the empty screen's note says with recent searches above it, and with none.
RECENT_NOTE = WORDS["screens"]["add"]["emptyBody"]
NO_RECENT_NOTE = WORDS["screens"]["add"]["emptyBodyNoRecent"]

# The empty add screen: the chips it offers, the store's own list, and its note.
RECENT = """()=>({
  offered: [...document.querySelectorAll('[data-part="screen"][data-open] .sugg button')]
    .map((chip) => chip.textContent.trim()),
  stored: [...(window.__store.read().state.recent || [])],
  note: document.querySelector('[data-part="screen"][data-open] [data-part="empty-state"]')?.textContent ?? ''})"""

# THE ADD SCREEN AS DRAWN: its mode is in its key, its query in its field.
SCREEN = """()=>{
  const screen = document.querySelector('[data-part="screen"][data-open][data-key^="add:"]');
  const field = document.querySelector('#addq');
  const rows = screen ? [...screen.querySelectorAll('[data-panel^="add:"]')] : [];
  return {
    open: !!screen,
    key: screen ? screen.dataset.key : null,
    query: field ? field.value : null,
    strip: !!document.querySelector('[data-part="add/foot"]'),
    rows: rows.length,
    done: rows.filter((row) => row.textContent.includes('\\u2713')).length,
  };
}"""

# THE FIRST CARD FOOT THAT OFFERS A RESOLUTION, aimed at by its own centre.
RESOLVE_AIM = """()=>{
  const foot = [...document.querySelectorAll('[data-part="card/foot"]')]
    .find((one) => one.textContent.includes('R\\u00e9soudre'));
  if (!foot) return {found: false};
  foot.scrollIntoView({block: 'center'});
  const box = foot.getBoundingClientRect();
  return {found: true, x: box.left + box.width / 2, y: box.top + box.height / 2};
}"""


async def tap(page, selector):
    """Taps the first element a selector finds, by a finger at its own centre."""
    await page.evaluate("""(selector)=>document.querySelector(selector)
      ?.scrollIntoView({block: 'center'})""", selector)
    await page.wait_for_timeout(SETTLED)
    aim = await page.evaluate("""(selector) => {
      const one = document.querySelector(selector);
      if (!one) return {found: false};
      const box = one.getBoundingClientRect();
      const x = box.left + box.width / 2;
      const y = box.top + box.height / 2;
      const hit = document.elementFromPoint(x, y);
      return {found: true, x, y,
              reachable: !!hit && (hit === one || one.contains(hit)),
              covering: hit === null ? 'nothing' : hit.tagName};
    }""", selector)
    aim["tapped"] = bool(aim.get("found") and aim.get("reachable"))
    if aim["tapped"]:
        await page.touchscreen.tap(aim["x"], aim["y"])
        await page.wait_for_timeout(ACTED)
    return aim


async def tap_the_add_button(page):
    """Goes to Acquisition by its tab, waits for « + » to be drawn, then taps it.

    « + » is Acquisition's alone, so the walk takes the tab a finger takes; and
    a message hides it for as long as it is shown.
    """
    await tap(page, '[data-part="shell/tab-bar"] [data-page="acq"]')
    for _ in range(20):
        if await page.evaluate("()=>{const fab=document.querySelector('#fab');"
                               "return !!fab && !fab.hidden;}"):
            break
        await page.wait_for_timeout(250)
    return await tap(page, "#fab")


async def type_query(page, query):
    """Types a query into the add screen's field and waits for the answer."""
    await page.fill("#addq", query)
    await page.wait_for_timeout(ACTED + SETTLED)


async def main():
    """Walks the screenshot's journey and reads the add screen at each opening."""
    journal = Journal("R196 — « + » opens a fresh add screen, « Identifier » still seeds")
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        context, page = await open_page(browser)
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(str(error)))

        await page.evaluate("(id)=>window.__go(id)", START_STATE)
        await page.wait_for_timeout(SETTLED)
        aim = await page.evaluate(RESOLVE_AIM)
        if aim["found"]:
            await page.touchscreen.tap(aim["x"], aim["y"])
            await page.wait_for_timeout(ACTED)
        manual = await tap(page, "[data-manual]")
        identify = await page.evaluate(SCREEN)
        journal.check("« Identifier » opens the identify mode with the folder's name seeded",
                      manual["tapped"] and identify["key"] == "add:identify"
                      and bool(identify["query"]),
                      f"resolution {aim.get('found')}, manual {manual}, screen {identify}")

        # RE-AIMED OUT LOUD (DECIDED 2 = A, the navigation lot): the search
        # STACKS over the resolution, so its Retour gives the resolution back,
        # and the resolution's own Retour gives back the list.
        back = await tap(page, '[data-part="screen/back"]')
        if back["tapped"]:
            back = await tap(page, '[data-part="screen"][data-open] [data-part="screen/back"]')
        opened = await tap_the_add_button(page)
        first = await page.evaluate(SCREEN)
        journal.check("« + » after it opens empty, in the follow mode",
                      back["tapped"] and opened["tapped"] and first["key"] == "add:follow"
                      and first["query"] == "",
                      f"back {back.get('tapped')}, + {opened}, screen {first}")

        await type_query(page, QUERY)
        panel = await tap(page, '[data-part="screen"][data-open] [data-panel^="add:"]')
        await page.wait_for_timeout(PANEL_IN)
        act = await tap(page, "#sheet [data-add]")
        confirm = await page.evaluate("()=>!!document.querySelector('#dlg[data-open] [data-confirmadd]')")
        if confirm:
            await tap(page, "#dlg [data-confirmadd]")
        added = await page.evaluate(SCREEN)
        journal.check("a result is really added: the footer strip exists",
                      panel["tapped"] and act["tapped"] and added["strip"],
                      f"panel {panel.get('tapped')}, act {act}, confirm {confirm}, screen {added}")

        back = await tap(page, '[data-part="screen/back"]')
        opened = await tap_the_add_button(page)
        again = await page.evaluate(SCREEN)
        journal.check("« + » again: the field is empty, not the query just typed",
                      back["tapped"] and opened["tapped"] and again["open"] and again["query"] == "",
                      f"back {back.get('tapped')}, + {opened.get('tapped')}, query {again['query']!r}")
        journal.check("and the mode is follow",
                      again["key"] == "add:follow", f"key {again['key']}")
        journal.check("and no strip says what a previous visit added",
                      again["open"] and not again["strip"], f"screen {again}")

        resting = await page.evaluate(RECENT)
        journal.check("at rest the empty screen offers no recent search, and its note points to none (row 762)",
                      resting["offered"] == [] and resting["stored"] == [] and NO_RECENT_NOTE in resting["note"]
                      and RECENT_NOTE not in resting["note"], f"{resting}")

        await type_query(page, QUERY)
        retyped = await page.evaluate(SCREEN)
        journal.check("and the same search typed again marks no result done",
                      retyped["rows"] > 0 and retyped["done"] == 0,
                      f"{retyped['rows']} row(s), {retyped['done']} marked done")

        # THE RECENT SEARCHES ARE A NAMED STATE'S: the product's list starts empty and nothing records a search
        # yet, so the state seeds them. Driven LAST: a named state resets the store, and the holds above are
        # about what a visit leaves behind.
        await page.evaluate("(id)=>window.__go(id)", RECENT_STATE)
        await page.wait_for_timeout(SETTLED)
        recent = await page.evaluate(RECENT)
        journal.check("the empty screen offers the recent searches its note points to (B-314)",
                      len(recent["offered"]) > 0 and recent["offered"] == recent["stored"]
                      and RECENT_NOTE in recent["note"],
                      f"chips {recent['offered']}, store {recent['stored']}, note {recent['note']!r}")
        chip = await tap(page, '[data-part="screen"][data-open] .sugg button')
        await page.wait_for_timeout(SETTLED)
        searched = await page.evaluate(SCREEN)
        journal.check("and a finger on one runs it — its words in the field, results drawn",
                      chip["tapped"] and bool(recent["offered"])
                      and searched["query"] == recent["offered"][0] and searched["rows"] > 0,
                      f"chip {chip.get('tapped')}, query {searched['query']!r}, {searched['rows']} row(s)")

        await browser.close()
    journal.summary(errors)


if __name__ == "__main__":
    asyncio.run(main())
