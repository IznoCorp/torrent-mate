"""R82 — Back retraces the path taken (§ 16).

The address model is R69's: what a page IS, what a dial is, and the boot seams
that write them. This rule holds the other half — WHERE BACK GOES. § 16
engraves it, and the shape it forbids is the one a web application betrays
itself with: a stack that grows with every tab tapped, so leaving means backing
over every page one merely passed through, and a Back meant to close a screen
undoes a sort instead.

The stack this holds to is the entry page plus at most one. Pages REPLACE each
other, settings REPLACE, and only an arrival — a screen, a panel — stacks.
Under all of it sits a floor, and under the floor the exit guard.

What this holds to:

1. A page opened COLD has a floor under it. The entry beneath a top-level page
   is the home page's own, so one Back lands there rendered, with the exit
   guard still one entry further down. Without that entry the same Back spends
   the guard, and whoever opened a link to the library is one gesture from
   leaving the application.
2. The not-found surface's own way out RECORDS rather than steps back, AND
   THE ENTRY IT WRITES IS THE FLOOR. A 404 arrival has no floor — the entry one
   down IS the exit guard — so the page switch that surface offers must write a
   new entry. Arming the guard on an arrival nobody made as a back would leave
   the document on the very next gesture, from the one surface whose whole
   purpose is to offer a way out. What that switch lays is a home entry, and
   every later switch has to reuse it: read off the arrival instead of off the
   writes, the floor was laid and the interface never knew, so five tab round
   trips read a depth of fourteen and twelve Backs to the exit. And that floor
   can be BACKED OFF, which the boot's own never can: the reader who steps
   below it is under a not-found arrival again, and the way out has to record
   there a second time rather than step onto the guard.
3. (c) Switching a top-level page STACKS NOTHING. Three pages walked leave
   exactly one entry behind, the entry page's own, so a Back from any of them
   lands there rendered with the guard still beneath — and tapping the entry
   page's own tab steps back onto that floor rather than laying a second copy
   of it down. The switches made from a LAYER obey the same rule for a bar
   page: the drawer used to give the destination the LAYER's entry, leaving the
   abandoned page's entry sandwiched underneath and three Backs to leave.
   RE-AIMED OUT LOUD: Profil, which the account menu opens, is a page that
   STACKS (§ 16 as amended) — its first Back gives the médiathèque back.
4. (d) The exit guard arms at the TOP and nowhere else. A Back from another
   page does not arm it; a Back from the entry page does. Read on the engine's
   own `armedExit`, because the address alone says nothing: a guard that arms
   one page too early answers the same address as one that does not.
5. (e) A setting leaves NO entry. A lens and an inner tab each write the
   address and leave the history depth exactly as it was, and one Back
   afterwards never UNDOES the setting. What that Back reaches is not the same
   on both, which is why the hold names what they share: from the library it
   leaves the surface, and from the acquisition tab — a setting made ON the
   entry page — it reaches the exit guard, the entry page being where the stack
   ends.
   RE-AIMED: a maintenance TOPIC was the third walk, and it is not a setting.
   A topic is a deliberate ARRIVAL — it pushes its entry and draws its own
   back, the way a screen does — so « leaves no entry » asserted exactly the
   defect that made a rubric impossible to leave. That shape is held by R165
   (`topics.py`), over both pages that have rubrics; the property held here is
   unchanged for the two walks that remain settings. A stack of settings is
   what makes Back undo a sort where the reader meant to leave the screen.
6. (a) A Back returns to the REAL ORIGIN, setting and all. Opening a sheet from
   a filtered library and backing off it lands on that filtered library, never
   on the page's root; opening a panel from the add screen's search and backing
   off it lands on the search. This is § 16 rule 1 said the way the reader
   feels it, and it is the hold rule 3 would break if it were applied without
   it — sending the reader who came from a search to the library.

The six are SEPARATE on purpose, and WHAT EACH READS beyond the address is not
the same — « every hold reads `history.length` and `armedExit` » is what this
paragraph used to claim, and it was neither true nor needed. Groups 2 and 3
read both, and they are the ones that hold a STACK SHAPE. Groups 1 and 4 read
`armedExit` alone: what they hold is where the guard is, and a depth says
nothing about that. Group 5 reads `history.length` alone: a setting is held by
the entry it did not leave behind. Group 6 reads both over the sheet and
NEITHER over the search, where the hold is what the Back gave back — the screen
still standing, the query still typed.

What none of them reads is the address ALONE, and that is the part that
mattered: a rule exercising only the cold load let two defects through under
green holds, because the destination's address is right whichever stack was
built under it.

RE-AIMED, said out loud: the sheet is opened with the identity a tap carries, which the engine's resolver no longer supplies. The engine's sheet table and
its resolvers are gone; the reads below ask `window.__addressOf` / `__sheetOf` /
`__carriedFor` — the seed the served read answers from, published by the harness
driver — and the hold count is unchanged.

RE-AIMED OUT LOUD: Système left the bottom bar (ruling 15); the page-switch
walks read the bar's own pages off the bar instead of a written list.

RE-AIMED OUT LOUD, § 16 AS AMENDED (#635, #643; the navigation lot): « the
entry page plus at most one » is the shape the BAR's pages keep, and only
theirs. The menu's pages and every link inside a page STACK, and a page
revisited moves to the top of the trail (DECIDED 1, 2026-09-30). Two holds say
so, and they are the lot's:

- R-navigation-b (B-577): cold `/system`, a finger on the Réglages row, ONE
  Retour lands on Système — red on `c6291e416`, where the row REPLACED.
- R-navigation-a: every edge of `docs/features/maquette-navigation/DESIGN.md`
  § 1, walked by finger from a cold address (the table is `navigation_edges.py`,
  one copy), and where each Retour lands; an edge a later phase repairs is
  asserted as it lands TODAY, and marked owed. Its completeness holds read the
  source: an emitter of a page switch no edge names fails it, and so does a
  `page` written into the store outside the three verbs. The named states that
  lay a trail replay it on Retour.
"""
import asyncio
import json
import re

from common import (
    ACTED,
    HOME,
    HOME_PAGE,
    LIBRARY,
    PAGE_PATHS,
    PANEL_IN,
    PHONE,
    PROTOTYPE,
    ROOT,
    SETTLED,
    browser_channel, chrome_launch_args,
)
from navigation_edges import DESIGN_EDGES, EDGES, NAMED_TRAILS
from playwright.async_api import async_playwright

# THE BAR'S OWN PAGES, the entry page left out: which pages are tabs is the
# bar's decision, read off the bar, never written down here.
BAR_PAGES = """()=>[...document.querySelectorAll('#nav button[data-page]')]
  .map(button => button.dataset.page).filter(page => page !== state.page)"""

# The medium the sheet walk opens, by the title the library really carries: a
# sheet asked for under a name nothing holds opens nothing at all, and the walk
# would then measure that refusal instead of the return it exists for.
SHEET_TITLE = "Silo (2023)"

# The settings held by (e), one per page that carries one: what to tap is READ
# off the running interface, because a lens, a tab or a topic is the engine's
# vocabulary and a value written down here measures nothing the day it moves.
# Each reader answers the selector to tap and the query that setting should
# write, or null when the page offers none — which is a fixture this rule has
# to report rather than a walk it silently skips.
SETTING_WALKS = (
    ("the library lens", "media", "lib",
     """()=>{const found = [...document.querySelectorAll('[data-lens]')]
          .map((node) => node.dataset.lens).find((value) => value && value !== 'cat');
        return found ? ['[data-lens="' + found + '"]', 'lens=' + found] : null;}"""),
    ("the acquisition tab", "acquisition", "acq",
     # RE-AIMED OUT LOUD: the tab a plain arrival opens is « Suivis » now, then
     # the last one opened; the walk takes the first tab that is not the one
     # SELECTED, rather than the first that is not « En cours ».
     """()=>{const found = [...document.querySelectorAll('[data-acqtab]')]
          .filter((node) => node.getAttribute('aria-selected') !== 'true')
          .map((node) => node.dataset.acqtab).find((value) => value);
        return found ? ['[data-acqtab="' + found + '"]', 'tab=' + found] : null;}"""),
)

# What the add screen is left showing after a Back off a panel it opened.
SEARCH_BACK = """() => ({
  open: !!document.querySelector('[data-part="screen"][data-open]'),
  field: (document.querySelector('#addq') || {}).value || '',
})"""

WHERE = """() => ({
  page: state.page,
  tab: state.acqTab,
  lens: state.libLens,
  mode: state.libMode,
  empty: (document.querySelector('#view [data-part="empty-state"] b') || {}).textContent || '',
  notFound: state.notFound || '',
})"""


async def switch_to(pg, page, through_drawer):
    """Switches the top-level page, by the tab bar or through the drawer.

    The two are the same rule and different writes — the tab bar settles the
    page's own entry, the drawer settles the layer's — so a hold about the
    stack has to be able to ask for either.

    Args:
        pg: The page being driven.
        page: The page id to switch to.
        through_drawer: Whether to go through the drawer rather than the tab
            bar, opening it first as a finger has to.
    """
    if through_drawer:
        await pg.tap("[data-drawer]")
        await pg.wait_for_timeout(420)
        await pg.tap(f'#drawer [data-navgo="{page}"]')
        await pg.wait_for_timeout(620)
        return
    await pg.tap(f'#nav button[data-page="{page}"]')
    await pg.wait_for_timeout(400)


async def open_page(b, url=PROTOTYPE):
    """Opens the prototype AT AN ADDRESS, past the startup screen."""
    ctx = await b.new_context(**PHONE)
    pg = await ctx.new_page()
    errors = []
    pg.on("pageerror", lambda e: errors.append(str(e)))
    await pg.goto(url, wait_until="load")
    await pg.evaluate("()=>window.__loadingDone?.()")
    await pg.evaluate("()=>document.querySelector('#toastx')?.click()")
    await pg.wait_for_timeout(280)
    return ctx, pg, errors


def path(url):
    """The path part of an address."""
    return url.split("?", 1)[0].split("http://127.0.0.1:8899", 1)[-1] or "/"


def query(url):
    """The query part of an address, or '' when it carries none."""
    return url.split("?", 1)[1] if "?" in url else ""


# ── R-navigation-a and R-navigation-b — every edge, and where its Retour lands ──

# DESIGN § 0.2's command, read from the source: every line that names a page a
# tap leads to, or writes one into the store. A comment line is no emitter.
EMITTER_LINE = re.compile(
    r'(data-(page|go|navgo)=|"data-(page|go|navgo)"|target: \{ go: |store\.write\(\{ page'
    r'|writeUiState\(\{ page|followLink\?\.\()')
EMITTER_VALUE = (
    re.compile(r'data-(page|go|navgo)=\{?"?([\w.]+)'),
    re.compile(r'"data-(page|go|navgo)":\s*"?([\w.]+)'),
    re.compile(r'target: \{ (go): "(\w+)"'),
    re.compile(r'(followLink)\?\.\("(\w+)"'),
    re.compile(r'(?:store\.write|writeUiState)\(\{ page(?::\s*"(\w+)")?'),
)
# The three verbs that switch a page; their own writes are the switch itself.
VERBS_FILE = "app/frame-verbs.ts"


def emitters():
    """Every emitter under `design/src`, as `<path>:<kind>=<value>`, sorted.

    Returns:
        The names; a page write is `write=<page>`, the verbs' own `write=`.
    """
    found = []
    source = ROOT / "design" / "src"
    for path in sorted(source.rglob("*.ts*")):
        relative = path.relative_to(source).as_posix()
        if ".test." in relative or relative.startswith("harness/"):
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            if not EMITTER_LINE.search(line) or re.match(r"\s*//", line):
                continue
            for pattern in EMITTER_VALUE:
                match = pattern.search(line)
                if match is None:
                    continue
                if pattern is EMITTER_VALUE[-1]:
                    found.append(f"{relative}:write={match.group(1) or ''}")
                else:
                    found.append(f"{relative}:{match.group(1)}={match.group(2)}")
                break
    return sorted(found)


STOP = """() => ({address: location.pathname, query: location.search, page: state.page,
  armed: Boolean(window.armedExit), sheet: Boolean(window.__panel?.isOpen?.())})"""


def stop_matches(wanted, seen):
    """Whether a landing read off the page is the stop a row expects.

    Args:
        wanted: `(address, page, armed[, sheet])` — see `navigation_edges`.
        seen: What `STOP` read, or None when the document was left.

    Returns:
        The verdict.
    """
    if seen is None:
        return False
    address, page, armed, *sheet = wanted
    if address.endswith("*"):
        where = seen["address"].startswith(address[:-1])
    elif address.endswith("?"):
        where = seen["address"] == address[:-1] and seen["query"] == ""
    else:
        where = seen["address"] == address
    return (where and seen["page"] == page and seen["armed"] == armed
            and (not sheet or seen["sheet"] == sheet[0]))


def said(seen):
    """A landing, in one short line."""
    if seen is None:
        return "the document was left"
    return (f"{seen['address']}{seen['query']} page={seen['page']}"
            f"{' ARMED' if seen['armed'] else ''}{' +panel' if seen['sheet'] else ''}")


async def step(pg, instruction):
    """Makes one finger step of a walk — the vocabulary is `navigation_edges`'."""
    kind, _, argument = instruction.partition(":")
    if kind == "bar":
        await pg.tap(f'#nav button[data-page="{argument}"]')
        await pg.wait_for_timeout(ACTED)
    elif kind == "menu":
        await pg.tap("[data-drawer]")
        await pg.wait_for_timeout(PANEL_IN)
        await pg.tap(f'#drawer [data-navgo="{argument}"]')
        await pg.wait_for_timeout(ACTED)
    elif kind == "tap":
        await pg.locator(argument).first.tap(timeout=6000)
        await pg.wait_for_timeout(ACTED)
    elif kind == "tapif":
        if await pg.locator(argument).count():
            await pg.locator(argument).first.tap(timeout=6000)
            await pg.wait_for_timeout(ACTED)
    elif kind == "press":
        box = await pg.locator(argument).first.bounding_box()
        await pg.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        await pg.mouse.down()
        await pg.wait_for_timeout(
            await pg.evaluate("()=>window.__gestures.press.milliseconds") + 200)
        await pg.mouse.up()
        await pg.wait_for_timeout(PANEL_IN)
    elif kind == "fill":
        selector, _, text = argument.partition("|")
        await pg.fill(selector, text)
        await pg.wait_for_timeout(ACTED)
    elif kind == "js":
        await pg.evaluate(f"()=>{argument}")
        await pg.wait_for_timeout(SETTLED)
    elif kind == "reload":
        await pg.reload(wait_until="load")
        await pg.evaluate("()=>window.__loadingDone?.()")
        await pg.evaluate("()=>document.querySelector('#toastx')?.click()")
        await pg.wait_for_timeout(SETTLED)
    else:
        raise ValueError(f"no such step: {instruction}")


async def walk_edge(b, row, stops):
    """Walks one row from its cold address, then Retour as many times as it has stops.

    Args:
        b: The browser.
        row: The row, from `navigation_edges.EDGES`.
        stops: How many Retours to read.

    Returns:
        `(landing, seen, trouble)`: the landing of the last step, the landing
        after each Retour, and what went wrong on the way (a JS error, a failed
        navigation write, a step that could not be made), or "".
    """
    ctx, pg, errors = await open_page(b, PROTOTYPE + row.get("start", HOME.lstrip("/")))
    trouble = ""
    landing, seen = None, []
    try:
        for instruction in row["walk"]:
            await step(pg, instruction)
        landing = await pg.evaluate(STOP)
        for _ in range(stops):
            await pg.go_back()
            await pg.wait_for_timeout(ACTED)
            seen.append(await pg.evaluate(STOP) if pg.url.startswith(PROTOTYPE) else None)
            if seen[-1] is None:
                break
        if pg.url.startswith(PROTOTYPE) and await pg.evaluate("()=>window.__navEchec"):
            trouble = "a navigation write failed"
    except Exception as error:  # a step the finger could not make is the verdict
        trouble = f"{type(error).__name__}: {str(error).splitlines()[0]}"
    if errors:
        trouble = f"{trouble} JS errors {errors}".strip()
    await ctx.close()
    return landing, seen, trouble


async def hold_b577(b, journal):
    """R-navigation-b — Système → Réglages → Retour lands on Système (B-577)."""
    ctx, pg, errors = await open_page(b, PROTOTYPE + PAGE_PATHS["sys"].lstrip("/"))
    await pg.locator('[data-part="topic"][data-page="cfg"]').first.tap()
    await pg.wait_for_timeout(ACTED)
    drawn = await pg.evaluate(STOP)
    await pg.go_back()
    await pg.wait_for_timeout(ACTED)
    back = await pg.evaluate(STOP) if pg.url.startswith(PROTOTYPE) else None
    journal.check(
        "R-navigation-b (B-577): a finger on Système's Réglages row, then ONE Retour, "
        "lands on Système drawn — never Acquisition, the guard untouched",
        drawn["page"] == "cfg" and stop_matches((PAGE_PATHS["sys"], "sys", False), back),
        f"Réglages drawn: {drawn['page'] == 'cfg'} · Retour → {said(back)}")
    journal.check("R-navigation-b: no JS error", not errors, str(errors))
    await ctx.close()


async def hold_the_named_trails(b, journal):
    """R-navigation-a — a named state that lays a trail replays it on Retour."""
    for state_id, expected in NAMED_TRAILS:
        ctx, pg, errors = await open_page(b)
        await pg.evaluate("(id)=>window.__go(id)", state_id)
        await pg.wait_for_timeout(ACTED)
        seen = []
        for _ in expected:
            await pg.go_back()
            await pg.wait_for_timeout(ACTED)
            seen.append(await pg.evaluate(STOP) if pg.url.startswith(PROTOTYPE) else None)
            if seen[-1] is None:
                break
        journal.check(
            f"R-navigation-a: « {state_id} » replays its trail on Retour",
            not errors and len(seen) == len(expected)
            and all(got is None if want is None else stop_matches(want, got)
                    for want, got in zip(expected, seen)),
            " → ".join(said(one) for one in seen) + (f" · {errors}" if errors else ""))
        await ctx.close()


async def hold_the_edges(b, journal):
    """R-navigation-a — every edge of DESIGN § 1 walked, and where each Retour lands."""
    named = {row["edge"] for row in EDGES}
    journal.check(
        "R-navigation-a: every edge DESIGN § 1 classifies has a walk",
        set(DESIGN_EDGES) <= named, f"missing {sorted(set(DESIGN_EDGES) - named)}")
    found = [name for name in emitters() if not name.startswith(f"{VERBS_FILE}:")]
    claimed = {name for row in EDGES for name in row["emits"]}
    journal.check(
        "R-navigation-a: every emitter of a page switch is an edge the table names",
        set(found) <= claimed, f"unclassified {sorted(set(found) - claimed)}")
    journal.check(
        "R-navigation-a: every emitter the table names is still in the source",
        claimed <= set(found), f"gone {sorted(claimed - set(found))}")
    writes = [name for name in found if ":write=" in name]
    journal.check(
        "R-navigation-a: nothing but the three verbs writes `page` into the store",
        not writes, f"{writes}")
    for row in EDGES:
        expected = row["stops"]
        landing, seen, trouble = await walk_edge(b, row, len(expected))
        landed = "landing" not in row or stop_matches(row["landing"], landing)
        walked = " → ".join(row["walk"]) or "cold"
        start = row.get("start", HOME.lstrip("/"))
        journal.check(
            f"R-navigation-a {row['edge']}: /{start} · {walked} — Retour lands on "
            + " → ".join(said(dict(zip(("address", "query", "page", "armed", "sheet"),
                                       (stop[0], "", stop[1], stop[2],
                                        stop[3] if len(stop) > 3 else False))))
                         for stop in expected),
            not trouble and landed and len(seen) == len(expected)
            and all(stop_matches(want, got) for want, got in zip(expected, seen)),
            f"landing {said(landing)} · Retour → {' → '.join(said(one) for one in seen)}"
            + (f" · {trouble}" if trouble else ""))


async def main():
    from common import Journal

    journal = Journal("R82 — Back retraces the path taken")

    async with async_playwright() as p:
        b = await p.chromium.launch(channel=browser_channel(), args=chrome_launch_args())

        # ── 1. the floor under a page opened cold ──────────────────────────
        # The entry beneath a top-level page is the home page's own, so one
        # Back lands there, rendered, with the exit guard still one entry
        # further down. Without that entry the same Back spends the guard, and
        # the operator who opened a link to the library is one gesture from
        # leaving the application.
        ctx, pg, errors = await open_page(b, PROTOTYPE + "media")
        await pg.go_back()
        await pg.wait_for_timeout(500)
        floor = await pg.evaluate(WHERE)
        armed = await pg.evaluate("()=>window.armedExit")
        journal.check(
            "a Back from a page opened cold lands on the home page, rendered, "
            "and does not reach the exit guard",
            path(pg.url) == HOME and floor["page"] == HOME_PAGE and not armed,
            f"{path(pg.url)} · page={floor['page']} · armedExit={armed}")
        journal.check("no JS error backing off a page opened cold", not errors, str(errors))
        await ctx.close()

        # ── 2. the not-found page's way out does not spend the guard ───────
        # A not-found arrival has no floor under it — the address rule holds
        # that, and it stands — so the page switch its own control offers
        # cannot step BACK onto one: the entry one down is the exit guard, and
        # arming it on an arrival nobody made as a back leaves the document on
        # the very next gesture, from the one surface whose whole purpose is to
        # offer a way out. The switch records instead, and the three
        # measurements below are what says so: the depth GREW, the guard is
        # untouched, and the address as typed is still one back away.
        wrong = PROTOTYPE + "nimportequoi"
        ctx, pg, errors = await open_page(b, wrong)
        depth = await pg.evaluate("()=>history.length")
        await pg.tap(f'[data-go="{HOME_PAGE}"]')
        await pg.wait_for_timeout(420)
        armed = await pg.evaluate("()=>window.armedExit")
        after = await pg.evaluate("()=>history.length")
        journal.check(
            "the not-found page's own way out RECORDS, and leaves the exit guard alone",
            path(pg.url) == HOME and not armed and after - depth == 1,
            f"{pg.url} · armedExit={armed} · history.length {depth} -> {after}")
        await pg.go_back()
        await pg.wait_for_timeout(500)
        # Read through the DEPARTURE, never past it. The defect this walk
        # exists for ends with the document gone, and an interface read on a
        # page that has left raises where it should name what happened — a
        # crash is a failure nobody can read.
        returned = await pg.evaluate(WHERE) if pg.url.startswith(PROTOTYPE) else None
        journal.check(
            "one Back off it returns to the address as typed, on the surface made for it",
            returned is not None
            and path(pg.url) == "/nimportequoi" and query(pg.url) == ""
            and returned["page"] == "404" and returned["notFound"] == "/nimportequoi",
            f"{pg.url} · {returned if returned else 'the document was left'}")
        if returned is not None:
            await pg.go_back()
            await pg.wait_for_timeout(500)
        armed = (await pg.evaluate("()=>window.armedExit")
                 if pg.url.startswith(PROTOTYPE) else None)
        journal.check("and only the NEXT Back arms the exit guard",
                      bool(armed), f"armedExit={armed} at {pg.url}")
        journal.check("no JS error leaving the not-found page by its own control",
                      not errors, str(errors))
        await ctx.close()

        # AND THE FLOOR THAT ESCAPE LAID IS KEPT. The entry it writes IS a home
        # entry — the reader is standing on it — so the switches that follow
        # step back onto it instead of laying another one down every time. What
        # says so is the DEPTH ACROSS TWO ROUND TRIPS and the way back, never
        # the address: the destination answers the same whether the stack under
        # it grew or not, which is how a floor laid by a gesture the interface
        # did not record cost fourteen entries and twelve Backs to the exit.
        # Both doors are walked, because they settle different entries: the tab
        # bar the page's own, the drawer the layer's.
        for wanted, through_drawer in (("the tab bar", False), ("the drawer", True)):
            ctx, pg, errors = await open_page(b, wrong)
            if through_drawer:
                await switch_to(pg, HOME_PAGE, True)
            else:
                await pg.tap(f'[data-go="{HOME_PAGE}"]')
                await pg.wait_for_timeout(420)
            await switch_to(pg, "lib", through_drawer)
            await switch_to(pg, HOME_PAGE, through_drawer)
            first = await pg.evaluate("()=>history.length")
            await switch_to(pg, "lib", through_drawer)
            await switch_to(pg, HOME_PAGE, through_drawer)
            second = await pg.evaluate("()=>history.length")
            journal.check(
                f"a second round trip through {wanted} after the escape lays nothing"
                " the first did not",
                second == first and path(pg.url) == HOME,
                f"history.length {first} -> {second} · {pg.url}")
            await pg.go_back()
            await pg.wait_for_timeout(520)
            typed = (await pg.evaluate(WHERE) if pg.url.startswith(PROTOTYPE) else None)
            journal.check(
                f"and one Back off {wanted}'s round trips is still the address as typed",
                typed is not None and path(pg.url) == "/nimportequoi"
                and typed["page"] == "404",
                f"{pg.url} · {typed if typed else 'the document was left'}")
            if typed is not None:
                await pg.go_back()
                await pg.wait_for_timeout(520)
            armed = (await pg.evaluate("()=>window.armedExit")
                     if pg.url.startswith(PROTOTYPE) else None)
            journal.check(
                f"and the exit guard is still the entry below it, two Backs from {wanted}",
                bool(armed), f"armedExit={armed} at {pg.url}")
            journal.check(f"no JS error round-tripping through {wanted} after the escape",
                          not errors, str(errors))
            await ctx.close()

        # AND A FORWARD OVER THAT FLOOR IS NOT A DESCENT. Back+Forward is the
        # pair every platform offers, and it RETRACES: the page a Forward lands
        # on was already reached with the floor beneath it, so the floor is
        # still there. Read on a flag lowered by any pop, that Forward looks
        # exactly like the Back under the floor above it — and the next switch
        # then lays a SECOND floor, two entries per cycle, one extra Back per
        # cycle walked to leave. Only the DEPTH ACROSS CYCLES says so: every
        # address along the walk is right whichever stack was built under it.
        ctx, pg, errors = await open_page(b, wrong)
        await pg.tap(f'[data-go="{HOME_PAGE}"]')
        await pg.wait_for_timeout(460)
        first = None
        for turn in range(4):
            await switch_to(pg, "lib", False)
            await pg.go_back()
            await pg.wait_for_timeout(520)
            await pg.go_forward()
            await pg.wait_for_timeout(520)
            await switch_to(pg, HOME_PAGE, False)
            if not turn:
                first = await pg.evaluate("()=>history.length")
        cycled = await pg.evaluate("()=>history.length")
        journal.check(
            "three more Back+Forward cycles after the escape lay nothing the first did not",
            cycled == first and path(pg.url) == HOME,
            f"history.length {first} -> {cycled} · {pg.url}")
        await pg.go_back()
        await pg.wait_for_timeout(520)
        retraced = await pg.evaluate(WHERE) if pg.url.startswith(PROTOTYPE) else None
        journal.check(
            "and one Back off the cycles is still the address as typed",
            retraced is not None and path(pg.url) == "/nimportequoi"
            and retraced["page"] == "404",
            f"{pg.url} · {retraced if retraced else 'the document was left'}")
        if retraced is not None:
            await pg.go_back()
            await pg.wait_for_timeout(520)
        armed = (await pg.evaluate("()=>window.armedExit")
                 if pg.url.startswith(PROTOTYPE) else None)
        journal.check(
            "and the exit guard is still the entry below it, two Backs from the cycles",
            bool(armed), f"armedExit={armed} at {pg.url}")
        journal.check("no JS error stepping forward over the floor the escape laid",
                      not errors, str(errors))
        await ctx.close()

        # AND A BACK GOES UNDER THAT FLOOR, which the round trips above cannot
        # see: they never step below the entry the escape wrote. The floor of a
        # not-found arrival is not the boot's — it is wherever a switch laid
        # one — so backing past it puts the reader under a not-found arrival
        # again, and the way out has to record there a second time. Left
        # standing, it steps onto the exit guard and arms it on a tap, which is
        # this surface's own defect reached by a Back instead of by a boot.
        ctx, pg, errors = await open_page(b, wrong)
        await pg.tap(f'[data-go="{HOME_PAGE}"]')
        await pg.wait_for_timeout(420)
        await switch_to(pg, "lib", False)
        for _ in range(2):
            await pg.go_back()
            await pg.wait_for_timeout(520)
        under = await pg.evaluate(WHERE) if pg.url.startswith(PROTOTYPE) else None
        journal.check(
            "two Backs off the escape return UNDER the floor it laid",
            under is not None and path(pg.url) == "/nimportequoi"
            and under["page"] == "404",
            f"{pg.url} · {under if under else 'the document was left'}")
        await pg.tap(f'[data-go="{HOME_PAGE}"]')
        await pg.wait_for_timeout(520)
        armed = (await pg.evaluate("()=>window.armedExit")
                 if pg.url.startswith(PROTOTYPE) else None)
        journal.check(
            "and the way out RECORDS there a second time, guard untouched",
            path(pg.url) == HOME and not armed, f"{pg.url} · armedExit={armed}")
        journal.check("no JS error taking the not-found page's way out twice",
                      not errors, str(errors))
        await ctx.close()

        # And the same Back onto a page that was reached BEFORE any floor
        # existed — the drawer's own switch off the not-found surface, which
        # lays no home entry at all. It looks exactly like a page standing on a
        # floor, and the tab bar must still reach the entry page from it rather
        # than step back onto the address as typed.
        ctx, pg, errors = await open_page(b, wrong)
        await switch_to(pg, "lib", True)
        await switch_to(pg, HOME_PAGE, False)
        await switch_to(pg, "lib", False)
        for _ in range(2):
            await pg.go_back()
            await pg.wait_for_timeout(520)
        early = await pg.evaluate(WHERE) if pg.url.startswith(PROTOTYPE) else None
        journal.check(
            "two Backs reach the page the drawer opened before any floor was laid",
            early is not None and path(pg.url) == LIBRARY and early["page"] == "lib",
            f"{pg.url} · {early if early else 'the document was left'}")
        await switch_to(pg, HOME_PAGE, False)
        armed = (await pg.evaluate("()=>window.armedExit")
                 if pg.url.startswith(PROTOTYPE) else None)
        journal.check(
            "and the tab bar reaches the entry page from it, not the address as typed",
            path(pg.url) == HOME and not armed, f"{pg.url} · armedExit={armed}")
        journal.check("no JS error switching page off a floorless one",
                      not errors, str(errors))
        await ctx.close()

        # ── 3. (c) a page switch writes the address and stacks nothing ─────
        # The three pages are walked in one go, and what is measured is the
        # DEPTH: under the model the stack is the entry page plus at most one,
        # so three pages leave exactly one entry behind. Backing over the
        # pages one visited is the gesture no platform offers and the one a
        # web application betrays itself with.
        #
        # RE-AIMED OUT LOUD: the pages walked are read off the BAR, never
        # written here — Système left it (ruling 15), and a list written down
        # would hold a walk nobody can take the day a page leaves or joins it.
        ctx, pg, errors = await open_page(b)
        depth = await pg.evaluate("()=>history.length")
        tabs = await pg.evaluate(BAR_PAGES)
        for page in tabs:
            await pg.tap(f'#nav button[data-page="{page}"]')
            await pg.wait_for_timeout(340)
        walked = await pg.evaluate("()=>history.length")
        last = await pg.evaluate("(page)=>state.page===page", tabs[-1]) if tabs else False
        journal.check("after the bar's pages, the address is the last one's",
                      len(tabs) >= 2 and last, f"{tabs} · {pg.url}")
        journal.check(
            "and walking the bar's top-level pages left exactly ONE entry behind",
            walked - depth == 1, f"history.length {depth} -> {walked}")
        await pg.go_back()
        await pg.wait_for_timeout(420)
        landed = await pg.evaluate(WHERE)
        armed = await pg.evaluate("()=>window.armedExit")
        journal.check(
            "one Back lands on the entry page, rendered, with the guard still beneath it",
            path(pg.url) == HOME and query(pg.url) == ""
            and landed["page"] == HOME_PAGE and not armed,
            f"{pg.url} · page={landed['page']} · armedExit={armed}")
        journal.check("no JS error during the backs", not errors, str(errors))
        # The flag's general meaning, read once over an ordinary walk rather
        # than over an injected failure: pages, a dial and two backs have all
        # written the address, and none of those writes was refused. Nothing
        # ever clears the flag back to false, so this reads the whole walk.
        journal.check("no navigation write failed during the walk",
                      await pg.evaluate("()=>window.__navEchec") is False,
                      f"__navEchec={await pg.evaluate('()=>window.__navEchec')}")
        await ctx.close()

        # And the same Back from each of the other pages, one at a time: a
        # walk that only ever measures the LAST page tells nothing about the
        # ones before it, and « lands on the entry page » is a promise every
        # page makes.
        for page in tabs:
            ctx, pg, errors = await open_page(b)
            await pg.tap(f'#nav button[data-page="{page}"]')
            await pg.wait_for_timeout(340)
            await pg.go_back()
            await pg.wait_for_timeout(500)
            landed = await pg.evaluate(WHERE)
            armed = await pg.evaluate("()=>window.armedExit")
            journal.check(
                f"a Back from « {page} » lands on the entry page too, guard untouched",
                path(pg.url) == HOME and landed["page"] == HOME_PAGE and not armed,
                f"{pg.url} · page={landed['page']} · armedExit={armed}")
            journal.check(f"no JS error backing off « {page} »", not errors, str(errors))
            await ctx.close()

        # And the entry page's own tab, which is the one direction that must
        # not write at all: the floor is already one entry down, so it is
        # stepped BACK onto. Pushing or replacing there would leave two
        # acquisition entries and a Back that changes nothing on screen.
        ctx, pg, errors = await open_page(b)
        await pg.tap('#nav button[data-page="lib"]')
        await pg.wait_for_timeout(340)
        await pg.tap('#nav button[data-page="acq"]')
        await pg.wait_for_timeout(500)
        home_again = await pg.evaluate(WHERE)
        journal.check(
            "tapping the entry page's own tab steps back onto the floor",
            path(pg.url) == HOME and query(pg.url) == "" and home_again["page"] == HOME_PAGE,
            f"{pg.url} · page={home_again['page']}")
        await pg.go_back()
        await pg.wait_for_timeout(500)
        armed = await pg.evaluate("()=>window.armedExit")
        journal.check(
            "and the very next Back arms the exit guard — nothing was laid down twice",
            bool(armed), f"armedExit={armed} at {path(pg.url)}")
        journal.check("no JS error stepping back onto the entry page", not errors, str(errors))
        await ctx.close()

        # AND THE SAME RULE FOR A SWITCH MADE FROM A LAYER, which is where it
        # was being broken: the drawer and the account menu are the two page
        # switches a finger reaches while something is open over the page, and
        # both used to give the destination the LAYER's entry — leaving the
        # abandoned page's entry sandwiched underneath. Rule 2 verbatim forbids
        # the shape that produces: a Back from the destination landing on the
        # page one had just left, two entries for the same page, three Backs to
        # leave. The address alone shows none of it — the destination's own
        # address is right either way — so what is measured is the WALK BACK:
        # every stop the rule allows, in order, and then the guard.
        #
        # `history.length` is reported and not asserted on, because a traversal
        # cannot shrink it: rewinding to the floor leaves the abandoned entries
        # AHEAD, exactly as the entry page's own tab already does. What the rule
        # is about is the way back, and the stops below are it.
        for wanted, opening, tap, arriving, address, stops in (
            # Arriving home, the destination IS the floor, so there is no stop
            # between it and the guard.
            ("the drawer", "[data-drawer]", f'#drawer [data-navgo="{HOME_PAGE}"]',
             HOME_PAGE, HOME, ()),
            # RE-AIMED OUT LOUD (§ 16 as amended, the navigation lot): Profil
            # is a page the account menu STACKS, so the first stop is the
            # médiathèque the menu was opened from, then the entry page.
            ("the account menu", 'JS:window.__panel.produce("account")', '[data-go="profile"]',
             "profile", PAGE_PATHS["profile"], ((LIBRARY, "lib"), (HOME, HOME_PAGE))),
        ):
            ctx, pg, errors = await open_page(b, PROTOTYPE + LIBRARY.lstrip("/"))
            depth = await pg.evaluate("()=>history.length")
            if opening.startswith("JS:"):
                await pg.evaluate("()=>{" + opening[3:] + ";}")
            else:
                await pg.tap(opening)
            await pg.wait_for_timeout(420)
            await pg.tap(tap)
            await pg.wait_for_timeout(620)
            landed = await pg.evaluate(WHERE)
            armed = await pg.evaluate("()=>window.armedExit")
            after = await pg.evaluate("()=>history.length")
            journal.check(
                f"a page switch from {wanted} lands on its destination with the guard untouched",
                path(pg.url) == address and landed["page"] == arriving and not armed,
                f"{pg.url} · page={landed['page']} · armedExit={armed}"
                f" · history.length {depth} -> {after}")
            for stop_address, stop_page in stops:
                await pg.go_back()
                await pg.wait_for_timeout(520)
                stopped = (await pg.evaluate(WHERE)
                           if pg.url.startswith(PROTOTYPE) else None)
                armed = (await pg.evaluate("()=>window.armedExit")
                         if stopped else None)
                journal.check(
                    f"and the Backs off {wanted}'s destination walk the path back:"
                    f" {stop_page} at {stop_address}",
                    stopped is not None and path(pg.url) == stop_address
                    and stopped["page"] == stop_page and not armed,
                    f"{pg.url} · {stopped if stopped else 'the document was left'}"
                    f" · armedExit={armed}")
            await pg.go_back()
            await pg.wait_for_timeout(520)
            armed = (await pg.evaluate("()=>window.armedExit")
                     if pg.url.startswith(PROTOTYPE) else None)
            journal.check(
                f"and the guard is the next entry down, so {len(stops) + 1} Back(s) leave from {wanted}",
                bool(armed), f"armedExit={armed} at {pg.url}")
            journal.check(
                f"no navigation write failed switching page from {wanted}",
                pg.url.startswith(PROTOTYPE)
                and await pg.evaluate("()=>window.__navEchec") is False,
                f"at {pg.url}")
            journal.check(f"no JS error switching page from {wanted}",
                          not errors, str(errors))
            await ctx.close()

        # ── 4. (d) the exit guard arms at the TOP, and nowhere else ────────
        # The address says nothing here: a guard armed one page too early
        # answers exactly the same address as one that is not armed at all, so
        # the engine's own record is what is read, twice, in one walk.
        ctx, pg, errors = await open_page(b, PROTOTYPE + "media")
        await pg.go_back()
        await pg.wait_for_timeout(500)
        armed_off_page = await pg.evaluate("()=>window.armedExit")
        journal.check(
            "a Back from a page other than the entry page does NOT arm the exit guard",
            not armed_off_page, f"armedExit={armed_off_page} at {path(pg.url)}")
        await pg.go_back()
        await pg.wait_for_timeout(500)
        armed_at_home = await pg.evaluate("()=>window.armedExit")
        journal.check("and a Back from the entry page does",
                      bool(armed_at_home), f"armedExit={armed_at_home} at {path(pg.url)}")
        journal.check("no JS error walking down to the guard", not errors, str(errors))
        await ctx.close()

        # ── 5. (e) a setting leaves NO entry ───────────────────────────────
        # Two of them, on two pages, each read off the interface rather than
        # written down: what a lens or a tab is called is the engine's
        # business, and a value invented here would measure nothing when it
        # stops existing. Two holds each — the depth is unchanged, and the
        # Back afterwards never UNDOES the setting, which is the whole of what
        # a stack of settings costs. Named for what both share: the
        # acquisition tab is a setting made on the ENTRY page, so its Back
        # reaches the guard rather than another surface.
        for wanted, address, page, reader in SETTING_WALKS:
            ctx, pg, errors = await open_page(b, PROTOTYPE + address)
            found = await pg.evaluate(reader)
            if not journal.check(f"the interface offers {wanted} to set", bool(found), f"{found}"):
                await ctx.close()
                continue
            selector, expected = found
            depth = await pg.evaluate("()=>history.length")
            await pg.tap(selector)
            await pg.wait_for_timeout(420)
            after = await pg.evaluate("()=>history.length")
            journal.check(
                f"setting {wanted} writes the address and leaves NO entry behind",
                after == depth and query(pg.url) == expected,
                f"history.length {depth} -> {after} · {pg.url}")
            await pg.go_back()
            await pg.wait_for_timeout(500)
            landed = await pg.evaluate(WHERE)
            undone = landed["page"] == page and query(pg.url) == ""
            journal.check(
                f"and one Back off {wanted} never undoes it",
                not undone, f"page={landed['page']} at {pg.url}")
            journal.check(f"no JS error setting {wanted}", not errors, str(errors))
            await ctx.close()

        # ── 6. (a) a Back returns to the REAL ORIGIN, setting and all ──────
        # § 16 rule 1 read the way the reader feels it: whoever opened a sheet
        # from a filtered library comes back to that filtered library. It is
        # also the hold rule 3 would break if the parent were treated as a
        # destination rather than as a floor — the Back would go to the
        # library's root and the filter would be gone.
        ctx, pg, errors = await open_page(b, PROTOTYPE + "media?lens=inc")
        depth = await pg.evaluate("()=>history.length")
        await pg.evaluate(f"()=>window.__screens.mediaSheet({json.dumps(SHEET_TITLE)}, window.__carriedFor({json.dumps(SHEET_TITLE)}) ?? undefined)")
        await pg.wait_for_timeout(500)
        opened = await pg.evaluate("()=>history.length")
        journal.check(
            "opening a sheet from a filtered library stacks exactly one arrival",
            opened - depth == 1 and path(pg.url).startswith("/media/"),
            f"history.length {depth} -> {opened} · {pg.url}")
        await pg.go_back()
        await pg.wait_for_timeout(500)
        origin = await pg.evaluate(WHERE)
        armed = await pg.evaluate("()=>window.armedExit")
        journal.check(
            "and one Back returns to the library AS IT WAS FILTERED, not to its root",
            path(pg.url) == LIBRARY and query(pg.url) == "lens=inc"
            and origin["page"] == "lib" and origin["lens"] == "inc" and not armed,
            f"{pg.url} · page={origin['page']} lens={origin['lens']} armedExit={armed}")
        journal.check("no JS error backing off the sheet", not errors, str(errors))
        await ctx.close()

        # The same promise from the OTHER surface the constitution names: a
        # search. The add screen's own search REPLACES, so the entry the panel
        # is opened from is the search itself — and that is what a Back has to
        # give back, the screen still standing and the query still typed.
        ctx, pg, errors = await open_page(b, PROTOTYPE + "add?q=lucky")
        opened_panel = await pg.evaluate(
            """()=>{const card = document.querySelector(
                 '[data-part="card/body"][data-panel]');
               if (!card) return null; card.click(); return card.dataset.panel;}""")
        await pg.wait_for_timeout(450)
        panel_open = await pg.evaluate("()=>window.__panel.isOpen()")
        journal.check("a result of the add screen's search opens its panel",
                      bool(opened_panel) and panel_open,
                      f"panel={opened_panel!r} open={panel_open}")
        await pg.go_back()
        await pg.wait_for_timeout(500)
        search_back = await pg.evaluate(SEARCH_BACK)
        journal.check(
            "and one Back returns to the SEARCH it was opened from, screen still standing",
            path(pg.url) == "/add" and query(pg.url) == "q=lucky"
            and search_back["open"] and search_back["field"] == "lucky",
            f"{pg.url} · open={search_back['open']} field={search_back['field']!r}")
        journal.check("no JS error backing off the search's panel", not errors, str(errors))
        await ctx.close()

        # ── A COLD ADDRESSED REOPEN PUTS THE PANEL BACK, AND PUSHES NOTHING ──
        #
        # A Forward onto a layer entry finds the entry ALREADY recording the
        # panel — already `{layer: "sheet"}`, already carrying the panel's own
        # address — so the reopen must not push a second one. A duplicate is
        # spent by the next Back without taking the panel's address off, which
        # is a ladder with an invisible rung.
        #
        # THE PRODUCER'S OWN READ IS DROPPED BETWEEN THE BACK AND THE FORWARD,
        # and that is the whole of this hold. A producer whose subject has
        # landed opens SYNCHRONOUSLY, inside the window where the push is
        # suppressed, and every reading is then identical whether the
        # suppression travels or not. Cold, the producer asks first and opens a
        # beat later — after that window has shut — and the panel that came
        # back correctly leaves an entry behind it.
        #
        # ONE KEY, NEVER THE WHOLE CACHE, and the first version of this hold
        # cleared the whole cache and was a GREEN READING OF NOTHING on both
        # builds. The engine's addressed table asks `resolves` before it opens
        # anything, and the journey's `resolves` reads the LIBRARY and the
        # QUEUE — so an empty cache makes it answer no, the address is refused
        # with « the addressed panel names nothing this interface holds », and
        # the walk never reaches the suppression at all. What has to be cold is
        # the producer's own read and nothing else.
        #
        # The journey is the surface that guarantees the cold path: what it
        # needs is a function of its SUBJECT, so it is excluded from the boot's
        # prefill by construction and the first ask for any title is cold.
        reopen_context, reopen_page, errors = await open_page(b)
        # A FOLLOWED MEDIUM WITH NO JOURNEY OFFERS NONE (auditor, 2026-12-23, ruling on finding 11 b of
        # torrent-mate#1416): American Dad! is followed and carried by no card, no decision and no journey. A
        # sheet drawn by its title with every rung « à venir » was a state the server does not hold, so its follow
        # panel draws no « Voir le parcours » at all — absent, never present and dead.
        await reopen_page.evaluate("()=>window.__go('followsheet-complete')")
        await reopen_page.wait_for_timeout(500)
        unjourneyed = await reopen_page.evaluate(
            """()=>({open: window.__panel.isOpen(),
                     title: document.querySelector('#sheet h2, #sheet [data-title]')?.textContent ?? '',
                     journeys: document.querySelectorAll('#sheet [data-journey]').length})""")
        journal.check(
            "a followed medium no card, decision or journey carries offers no journey",
            unjourneyed["open"] and unjourneyed["journeys"] == 0,
            f"open={unjourneyed['open']} title={unjourneyed['title']!r} journeys={unjourneyed['journeys']}")
        # A FOLLOWED MEDIUM WITH A JOURNEY TO SHOW (served-state P2): the journey sheet is addressed by the id
        # its card serves, so the follow sheet offers « Voir le parcours » only over a medium a card carries —
        # Silo, followed and in flight. American Dad! (`followsheet-complete`) has no card: its sheet offers
        # no journey any more, where it offered one addressed by its title.
        await reopen_page.evaluate("()=>{window.__go('acq-now-loaded'); window.__panel.produce('media', 'Silo');}")
        await reopen_page.wait_for_timeout(500)
        reached = await reopen_page.evaluate(
            """()=>{const act = document.querySelector('#sheet [data-journey]');
               if (!act) return false; act.click(); return true;}""")
        await reopen_page.wait_for_timeout(600)
        opened = await reopen_page.evaluate(
            """()=>({open: window.__panel.isOpen(),
                    depth: history.length,
                    address: location.search})""")
        journal.check(
            "the journey opens from the follow sheet, at an address of its own",
            reached and opened["open"] and "panel=ladder" in opened["address"],
            f"reached={reached} open={opened['open']} {opened['address']!r}")

        await reopen_page.go_back()
        await reopen_page.wait_for_timeout(500)
        # RE-AIMED under the ladder's one shape: the journey is opened OVER the
        # follow sheet, and a layer left for an arrival keeps its entry — so one
        # Back closes the journey and PUTS BACK the sheet it was asked from. It
        # used to read « the panel is closed », which is the shape where the
        # follow sheet's entry was popped before the journey pushed its own.
        back = await reopen_page.evaluate(
            """()=>({open: window.__panel.isOpen(), address: location.search})""")
        journal.check(
            "one Back closes it and puts back the follow sheet it was opened from",
            back["open"] and "panel=follow" in back["address"]
            and "panel=ladder" not in back["address"],
            f"open={back['open']} {back['address']!r}")

        await reopen_page.evaluate(
            """()=>window.__queries.removeQueries(
                 {queryKey: ["/api/v1/acquisition/journeys"]})""")
        await reopen_page.go_forward()
        await reopen_page.wait_for_timeout(900)
        returned = await reopen_page.evaluate(
            """()=>({open: window.__panel.isOpen(), depth: history.length})""")
        journal.check(
            "and a Forward on a COLD cache puts it back on the entry that already "
            "records it, pushing nothing",
            returned["open"] and returned["depth"] == opened["depth"],
            f"open={returned['open']} · history.length {opened['depth']} -> "
            f"{returned['depth']}")
        journal.check("no JS error on the cold addressed reopen", not errors,
                      str(errors))
        await reopen_context.close()

        # ── AND A COLD ADDRESSED REOPEN IS NOT REFUSED FOR BEING COLD ───────
        #
        # The engine's addressed table asks whether the interface HOLDS the
        # subject before it opens anything, and a feature answers that from the
        # query cache. Before the producers moved, the same question was
        # answered from a fixture the engine had in hand, so cold and warm could
        # not differ — measured on a build of the base: a Forward onto an
        # evicted `setting:` entry reopens the panel there. A « no » the cache
        # cannot yet mean must therefore not be spent as a refusal: the address
        # would stay in the bar naming a panel that never comes back, which is
        # the URL and the interface disagreeing.
        #
        # THE SETTING IS THE SURFACE THAT SHOWS IT, and it is not the journey's
        # case: its need is a LIST, so the boot prefills it and only an eviction
        # makes it cold — which is what a reader meets after a long visit, and
        # what this walk does on purpose.
        reopen_context, reopen_page, errors = await open_page(b)
        await reopen_page.evaluate("(id)=>window.__go(id)", "settings-one")
        await reopen_page.wait_for_timeout(500)
        reached = await reopen_page.evaluate(
            """()=>{const one = document.querySelector('[data-setting]');
               if (!one) return false; one.click(); return true;}""")
        await reopen_page.wait_for_timeout(600)
        settled = await reopen_page.evaluate(
            """()=>({open: window.__panel.isOpen(), depth: history.length,
                    address: location.search})""")
        journal.check(
            "a setting opens at an address of its own",
            reached and settled["open"] and "panel=setting" in settled["address"],
            f"reached={reached} open={settled['open']} {settled['address']!r}")

        await reopen_page.go_back()
        await reopen_page.wait_for_timeout(500)
        # THE READ IS SLOWED BEFORE IT IS EVICTED, said out loud (L18): the page
        # under the panel redraws on every move of the cache (it reads the
        # account's rights), so an evicted read it shows is asked again at once.
        # Answering in 800 ms keeps it cold through the Forward, which is the
        # case this hold exists for — a reopen while the read is still out.
        await reopen_page.evaluate(
            """()=>window.__mocks.setOperationOutcome('readSettings', {latencyMilliseconds: 800})""")
        await reopen_page.evaluate(
            """()=>window.__queries.removeQueries(
                 {queryKey: ["/api/v1/config/schema"]})""")
        # THE EVICTION IS READ BACK, and this hold exists because the first
        # version dropped a key this interface does not have — the settings read
        # is `/api/v1/config/schema`, not `/api/v1/configuration` — so it walked a WARM
        # cache and passed whatever the seam did. A mutation is what caught it:
        # the repair removed, the hold stayed green.
        still_held = await reopen_page.evaluate(
            """()=>window.__queries.getQueryData(["/api/v1/config/schema"]) !== undefined""")
        journal.check(
            "the setting's own read is really cold before the Forward",
            not still_held, f"still in the cache: {still_held}")

        await reopen_page.go_forward()
        await reopen_page.wait_for_timeout(1200)
        settings_back = await reopen_page.evaluate(
            """()=>({open: window.__panel.isOpen(), depth: history.length,
                    address: location.search})""")
        journal.check(
            "and a Forward onto its EVICTED entry puts it back rather than "
            "refusing it for being cold",
            settings_back["open"]
            and settings_back["depth"] == settled["depth"]
            and "panel=setting" in settings_back["address"],
            f"open={settings_back['open']} · history.length {settled['depth']} -> "
            f"{settings_back['depth']} · {settings_back['address']!r}")
        journal.check("no JS error on the evicted addressed reopen", not errors,
                      str(errors))
        await reopen_context.close()

        await hold_b577(b, journal)
        await hold_the_edges(b, journal)
        await hold_the_named_trails(b, journal)

        await b.close()

    journal.summary()


if __name__ == "__main__":
    asyncio.run(main())
