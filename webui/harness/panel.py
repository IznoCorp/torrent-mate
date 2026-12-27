"""R56 — ONE bottom panel, and its shape follows the facts it is given.

The card and the tile were each reduced to a single builder taking a descriptor
of facts. The panel had not been: `openSheet` took ready-made markup, so every
surface assembled its own — three head shapes had grown that way, two of them
out of inline styles, which belong to no stylesheet and are therefore exported
nowhere. A second builder had also appeared for « whatever the first does not
recognise », and it offered six buttons of which three led nowhere at all. That
is what a fallback builder becomes: never the one being looked at, so never the
one being fixed.

An envelope guarantees nothing about what it carries. This script checks the
guarantees a builder CAN make:

  · no caller hands markup to the panel;
  · nothing inside a panel is positioned by an inline style;
  · every panel has exactly one heading;
  · every action in a panel has a destination, or says why it has none;
  · a block type nobody declared is refused rather than drawn empty.

The builder and the verb have MOVED: the constructor is the component
`design/src/ui/panel/index.tsx`, and a producer opens a panel by calling
the shell's `window.__panel.open(descripteur)` rather than the engine's own
`openSheet(panneauHTML({…}))`. The two source checks below follow them there.
What they hold is unchanged — one constructor, no second one, and every caller
handing FACTS rather than markup — and the behavioural checks that follow are
untouched: they read the panel as drawn, and a panel is a panel wherever it is
built.

THE BLOCK KINDS ARE NO LONGER A CLOSED SWITCH, and that adds one failure mode
this rule now holds. The two kinds that know a domain — the season matrix and
the setting field — live with those domains and REGISTER themselves with the
panel's contract, so the panel imports no feature. A registration has three
ends: the kind declared in `PanelBlockMap`, the `registerBlock` call that says
what draws it, and — for a kind outside `ui/panel` — the boot import that makes
that file evaluate at all. Nothing imports a block module otherwise: a panel is
opened by a legacy producer through `window.__panel`, never by a component
holding a reference to the block. Two of the three ends present is a panel that
throws on a kind it declares, and it throws where the PRODUCER wrote it, far
from the file that forgot.

RE-AIMED, said out loud: the sheet's address was read from `addressIdsFor`, and the in-app door is opened with the identity a tap carries. The engine's sheet table and
its resolvers are gone; the reads below ask `window.__addressOf` / `__sheetOf` /
`__carriedFor` — the seed the served read answers from, published by the harness
driver — and the hold count is unchanged.

RE-AIMED when the follows took the contract's names: a follow's title, kind and
status are read as `title`, `kind` and `status` (and `owned`), where they were
the engine's `t`, `k` and `st`. The holds and what they compare are unchanged.
"""
import asyncio
import json
import pathlib
import re

from common import PHONE, PROTOTYPE, Journal, design_source, open_page, browser_channel, chrome_launch_args
from playwright.async_api import async_playwright

# WHAT THE VEILLE'S VERB SAYS WHEN IT IS ACCEPTED, read from the resources.
WATCH_LAUNCHED = json.loads(
    (pathlib.Path(__file__).resolve().parent.parent / "design" / "src" / "i18n" / "fr.json")
    .read_text(encoding="utf-8"))["verbs"].get("system", {}).get("watchLaunched")

ROOT = pathlib.Path(__file__).resolve().parent.parent

# The file that boots the application, relative to `design/src`. This rule
# reads it to answer « does anything make this block's module evaluate? », and
# that can only be answered in the file that starts everything. It is named
# once, here: read inline, a move of the shell crashes this rule instead of
# adjusting it — which is exactly what happened the day the shell moved into
# `app/`, and the contract tier does not run this rule, so only the full
# suite before the merge said so.
# WHERE THE BOOT NAMES WHAT THE FEATURES CONTRIBUTE. It was `app/shell.tsx`,
# and the list moved to a file of its own because it gains an entry
# per feature converted while the shell may only lose lines. A pointer that
# silently misses its target is how a rule goes quiet; this one fell loudly,
# which is the arrangement working.
BOOT_FILE = "app/panel-contributions.ts"

# What the boot logs when an addressed panel was accepted and then failed to
# open. A value the address model REFUSES never reaches the opener, so this
# text appearing at all is a subject that got through without being held —
# which is why it is worth quoting in a fallen hold's message. It is EVIDENCE
# and not the measure: the same catch raises the engine's navigation-failure
# flag, and a flag survives the day someone rewords the line.
REOPEN_CRASH = "reopening the addressed panel failed"

# The medium whose SCREEN a panel is opened over. The screen's own address is
# derived from the running application rather than written here — it is keyed
# on a provider id — but the title is the one the fixture holds.
SHEET_TITLE = "Silo (2023)"
# The same medium as the follow catalogue names it: a screen and a follow are
# two surfaces onto one thing, and they do not spell it the same way.
FOLLOW_TITLE = "Silo"

# The page a panel is opened over in the buried-entry walk, and the one the
# Back must land back on. It is a tab, so the walk can leave it by tapping
# another one — which is the only door that closes a layer without popping.
BURIED_FROM = "acq"

_journal = None


def check(name, condition, detail=""):
    """Records one executed check and its verdict, in the shared journal."""
    return _journal.check(name, condition, detail)


# Every panel this interface can open, and how to reach it without knowing
# which screen draws which.
PANELS = [
    ("complete follow", "followsheet-complete", None),
    ("follow with holes", "followsheet-gaps", None),
    ("journey", "sheet-journey", None),
    ("watch", "sheet-more", None),
    ("user menu", "sheet-user", None),
    ("suggestion", "discover-full", '#view [data-panel^="sug:"]'),
    # The add screen left `#screen` for a real route (`/add`, rendered
    # inside `#coquille`) — its results live under `[data-part="screen"][data-open]` now.
    ("search result", "acq-add-results", '[data-part="screen"][data-open] [data-panel^="add:"]'),
    ("library sort", "lib-grid", "[data-sort]"),
]

# Whether a screen route is mounted and open. Hosted in a triple-quoted string
# rather than escaped inside a double-quoted one: a naming attribute written
# with a backslash is invisible to the markup-contract arm, which reads the
# harness as raw text — the selection would then be held by nothing.
SCREEN_UP = """() => !!document.querySelector('[data-part="screen"][data-open]')"""

READ = """() => {
  const p = document.querySelector('#sheetin');
  const inline = [...p.querySelectorAll('[style]')]
    .map(e => e.tagName + '.' + e.className);
  const actions = [...p.querySelectorAll('[data-part="sheet/action"]')].map(b => ({
    text: (b.textContent || '').trim().slice(0, 34),
    data: Object.keys(b.dataset).length,
    disabled: b.disabled}));
  return {empty: (p.textContent || '').trim().length < 8,
          titles: p.querySelectorAll('[data-part="sheet/title"]').length,
          inline, actions,
          unknown: [...p.querySelectorAll('*')].filter(e =>
            e.tagName === 'DIV' && e.className === '').length};
}"""



def side_effect_imports(path):
    """The local modules one file imports for their side effect, RESOLVED.

    Read on the text with its comments blanked, so a dead import is exactly as
    dead here as a deleted one, and returned as resolved paths rather than as
    the strings the importer happened to type.

    Args:
        path: The importing file.

    Yields:
        Each existing local module it imports for a side effect.
    """
    text = re.sub(r"/\*.*?\*/", " ", path.read_text(encoding="utf-8"), flags=re.S)
    text = re.sub(r"//[^\n]*", " ", text)
    for specifier in re.findall(r'\bimport\s+"([^"]+)"', text):
        if not specifier.startswith("."):
            continue
        target = (path.parent / specifier).resolve()
        for candidate in (target.with_suffix(".ts"), target.with_suffix(".tsx"),
                          target / "index.ts", target / "index.tsx"):
            if candidate.is_file():
                yield candidate
                break


def boot_reach(source_root):
    """Every source the boot's side-effect imports reach, as resolved paths.

    THE BOOT NAMES ONE MODULE PER FEATURE and a feature gathers its own
    siblings, so « imported at boot » is a question about REACH rather than
    about one file's text. One level of indirection is followed — enough for
    the arrangement that exists, and shallow enough that a reader can say what
    it read.

    THIS USED TO RETURN THE TEXT, and the caller looked for the module's name
    inside it. Two things answered that needle without being an import: a
    COMMENTED-OUT import — measured, and the hold stayed green over it — and
    any file of the same basename anywhere in the tree. A path either is in the
    reach or it is not, and that is a fact this returns rather than a string a
    reader searches.

    Args:
        source_root: `design/src`.

    Returns:
        The set of resolved paths the boot reaches, itself included.
    """
    boot_path = (source_root / BOOT_FILE).resolve()
    reached = {boot_path}
    for named in side_effect_imports(boot_path):
        reached.add(named)
        reached.update(side_effect_imports(named))
    return reached


def block_kind_ends():
    """Reads the three ends of every panel block kind, from the sources.

    A kind is DECLARED in `PanelBlockMap` — in the contract itself for the
    kinds that know no domain, in a `declare module` augmentation for a
    feature's own. It is REGISTERED by a `registerBlock("kind", …)` call. And
    when it is registered outside `ui/panel`, the file holding that call must
    be IMPORTED at boot, because nothing else imports it.

    Returns:
        `(declared, registered, unimported)` — the set of kinds declared, the
        set registered, and the registering files outside `ui/panel` that the
        shell does not import.
    """
    source_root = ROOT / "design" / "src"
    declared, registered, unimported = set(), set(), []
    boot = boot_reach(source_root)
    for file in sorted(source_root.rglob("*.ts")) + sorted(source_root.rglob("*.tsx")):
        text = file.read_text(encoding="utf-8")
        # A `PanelBlockMap` body, wherever it is declared or augmented. Its
        # entries are `kind: {…}` at one level of nesting.
        for body in re.findall(r"interface PanelBlockMap\s*\{(.*?)\n\}", text, re.S):
            declared |= set(re.findall(r"^\s{2,4}([A-Za-z_][A-Za-z0-9_]*)\s*:", body, re.M))
        calls = re.findall(r'registerBlock\(\s*"([^"]+)"', text)
        registered |= set(calls)
        if calls and "ui/panel" not in file.as_posix():
            stem = file.relative_to(source_root).as_posix().rsplit(".", 1)[0]
            # READ AGAINST WHAT THE BOOT REACHES, not against the boot's own
            # text. A feature with more than one panel gathers its siblings in a
            # module of its own and the boot names that module — so a file
            # imported one level down IS imported at boot, and a reader that
            # stopped at the first file called it absent. The answer is this
            # file's own resolved path, present in the reach or absent from it.
            if file.resolve() not in boot:
                unimported.append(stem)
    return declared, registered, unimported


async def main():
    global _journal
    _journal = Journal("R56 — one single panel")

    # The callers, and the constructor this rule forbids coming back, are
    # both in the engine now — reading the fragment alone would count no
    # callers at all and still call it « no violation ».
    source = design_source()
    component = (ROOT / "design" / "src" / "ui" / "panel" / "index.tsx").read_text()

    # 1. No caller hands markup to the panel. Read on the SOURCE, because that
    #    is where a panel is asked for; the DOM only shows what came out. A
    #    descriptor is an OBJECT — a call opening on anything else (a string, a
    #    template literal, a variable holding ready-made markup) is an envelope.
    # BOTH SPELLINGS, because there are two and they are the same object. The
    # engine imports `panel` from `src/seams.ts` and says `panel.open(`;
    # anything reaching it as a global still says `window.__panel.open(`,
    # and the shell fills the one from the other. Counting only the global form
    # found ZERO callers the day the engine converted its 40 call sites — which
    # is what the « there really are callers » check below exists to notice,
    # and did.
    calls = re.findall(
        r"(?:window\.__)?panel\.open\(\s*(.{0,24})", source, re.S)
    not_facts = [a.strip()[:24] for a in calls if not a.lstrip().startswith("{")]
    check("no caller hands markup", not not_facts,
          " · ".join(not_facts))
    # AND THE PRODUCERS, which are how a panel is asked for. A
    # producer does not CALL `open`: it is registered against a kind and RETURNS
    # a descriptor, which `app/panel-host.ts` opens. Counting only the call form
    # read ZERO the day the producers moved — the same shape this hold caught
    # when the engine converted its forty call sites, one layer along, and the
    # reason the floor is here at all.
    registrations = re.findall(
        r'registerProducer\(\s*"([^"]+)"\s*,\s*(.{0,12})', source, re.S)
    envelopes = [f"{kind}: {rest.strip()[:12]}" for kind, rest in registrations
                 if not rest.lstrip().startswith("{")]
    check("no producer is registered as anything but a declaration",
          not envelopes, " · ".join(envelopes))
    check("there really are callers",
          len(calls) + len(registrations) >= 6,
          f"{len(calls)} call(s), {len(registrations)} producer(s)")

    # 2. One builder, not two. A fallback builder is the one that rots. The
    #    engine's own builder must not come back either: two constructors are
    #    two head shapes, whichever file they live in.
    check("one panel constructor and no other",
          component.count("export function PanelContent(") == 1
          and "function panneauHTML(" not in source
          and "openDetailSheetLegacy" not in source,
          "openDetailSheetLegacy still present"
          if "openDetailSheetLegacy" in source else
          "panneauHTML is back in the design's sources"
          if "function panneauHTML(" in source else
          f"{component.count('export function PanelContent(')} PanelContent")

    # 3. EVERY DECLARED KIND HAS A RENDERER, AND EVERY RENDERER IS REACHED.
    #    The switch is a registry now, so a kind can be declared with nothing
    #    drawing it, or drawn by a file nothing imports — two spellings of the
    #    same defect, and both throw at the PRODUCER rather than here.
    declared, registered, unimported = block_kind_ends()
    check("every declared block kind has a registered renderer",
          declared == registered,
          f"declared not registered: {sorted(declared - registered)} · "
          f"registered not declared: {sorted(registered - declared)}")
    check("every block module outside ui/panel is imported at boot",
          not unimported, ", ".join(unimported))
    check("there really are block kinds", len(declared) >= 5, f"{len(declared)} kinds")

    async with async_playwright() as p:
        b = await p.chromium.launch(channel=browser_channel(), args=chrome_launch_args())
        ctx, pg = await open_page(b)
        errors = []
        pg.on("pageerror", lambda e: errors.append(str(e)))
        # THE KEY THE FOLLOW IS TYPED BY (served-state P2): read off the served follow, never composed
        # here — a title in a typed address opens nothing.
        follow_key = await pg.evaluate("(t)=>window.__followKeyOf(t)", FOLLOW_TITLE)
        check("the follow the walks type is served, with its key", bool(follow_key), repr(follow_key))
        await pg.evaluate("()=>window.__measure(true)")

        empty, styles, titles, without_destination = [], [], [], []
        for name, state_, click in PANELS:
            await pg.evaluate("(s)=>window.__go(s)", state_)
            await pg.wait_for_timeout(320)
            if click:
                await pg.evaluate("(s)=>document.querySelector(s).click()", click)
                await pg.wait_for_timeout(320)
            r = await pg.evaluate(READ)
            if r["empty"]:
                empty.append(name)
            if r["inline"]:
                styles.append(f"{name}: {', '.join(r['inline'][:3])}")
            if r["titles"] != 1:
                titles.append(f"{name} ({r['titles']})")
            for action in r["actions"]:
                if action["data"] == 0 and not action["disabled"]:
                    without_destination.append(f"{name} : « {action['text']} »")

        check(f"the {len(PANELS)} panels open and carry content",
              not empty, ", ".join(empty))
        check("no inline style inside a panel", not styles, " · ".join(styles))
        check("one heading per panel", not titles, ", ".join(titles))
        # The exact defect the fallback builder shipped: a button that looks
        # like an action and answers nothing. A disabled one is allowed — it
        # says of itself that it does nothing yet.
        check("no action without a destination", not without_destination,
              " · ".join(without_destination))

        # 3. A block the builder does not know is REFUSED. Silence here would
        #    draw an empty panel and blame the data.
        refusal = await pg.evaluate("""()=>{try{
            window.__unknownPanel();
            return "no refusal";
          }catch(e){return String(e.message||e);}}""")
        # The message reads ENGLISH because it is a DEVELOPER message: it
        # reaches this harness and a console, never the interface, so the
        # no-French-in-code rule applies to it and the assertion follows it.
        check("an undeclared block is refused",
              "unknown panel block" in refusal, refusal)

        # 4. D1's THREE TIERS, applied. A panel whose subject is stable and
        #    nameable travels in the query and reopens on a reload; a layer
        #    with no subject writes no address at all and Back still closes
        #    it. An index into a list the engine regenerates is deliberately
        #    NOT addressable: after that list moves, such an address would
        #    reopen about something the operator never asked for.
        ctx2 = await b.new_context(**PHONE)
        pg2 = await ctx2.new_page()
        await pg2.goto(PROTOTYPE, wait_until="load")
        await pg2.evaluate("()=>window.__loadingDone?.()")
        await pg2.wait_for_timeout(300)

        await pg2.evaluate("()=>window.__panel.produce('media', 'Silo')")
        await pg2.wait_for_timeout(400)
        addressed = pg2.url
        check("an addressed panel writes its address",
              "panel=follow" in addressed, addressed)

        await pg2.go_back()
        await pg2.wait_for_timeout(400)
        check("and Back takes the address off with the panel",
              "panel=" not in pg2.url and not await pg2.evaluate("()=>window.__panel.isOpen()"),
              pg2.url)
        await ctx2.close()

        # The cold journey: the address alone must reopen it, or it is
        # decoration — written and never read.
        ctx3 = await b.new_context(**PHONE)
        pg3 = await ctx3.new_page()
        cold_errors = []
        pg3.on("pageerror", lambda e: cold_errors.append(str(e)))
        await pg3.goto(addressed, wait_until="load")
        await pg3.evaluate("()=>window.__loadingDone?.()")
        await pg3.wait_for_timeout(600)
        check("a reload at that address reopens the panel",
              await pg3.evaluate("()=>window.__panel.isOpen()"), pg3.url)
        check("no JS error reopening it cold", not cold_errors, str(cold_errors))
        await ctx3.close()

        # AN ADDRESS IS TYPED, PASTED AND KEPT FOR MONTHS, so the panel
        # parameter is the one part of an address the interface must be able to
        # DECLINE. Three shapes of refusal, and the same answer to all three:
        # the page underneath, with the parameter taken off — never a panel
        # built out of the value itself. The engine's producers answer for
        # anything they are handed (a medium nobody holds still gets a panel,
        # which is the right answer for the door inside the application), so
        # what is read here is that the URL door asks a question first.
        async def cold(query):
            """Opens the acquisition page cold at one panel query.

            A refused value is refused BEFORE the opener runs, so a load that
            reaches the opener at all is a subject that was never held — and
            the opener CRASHING is one of the ways that shows. What records
            that crash is the engine's own navigation-failure flag, raised by
            the catch around the reopen: the console line beside it says the
            same thing in words, and words get reworded, so the flag is what
            the holds read and the line is what they quote.

            Returns:
                `(url, open, title, errors, failed, notes)` — the address
                settled on, whether a panel is up, the title the panel
                descriptor names, any JS error the load raised, whether the
                engine recorded a navigation failure, and the reopen-crash
                lines the console carried. The flag is read after the boot has
                settled, so it answers for the whole load.
            """
            context = await b.new_context(**PHONE)
            page = await context.new_page()
            raised = []
            notes = []
            page.on("pageerror", lambda e: raised.append(str(e)))

            def note_reopen_crash(message):
                """Keeps the boot's reopen crash as evidence beside the flag."""
                if REOPEN_CRASH in message.text:
                    notes.append(message.text)

            page.on("console", note_reopen_crash)
            await page.goto(PROTOTYPE + "acquisition" + query, wait_until="load")
            await page.evaluate("()=>window.__loadingDone?.()")
            await page.wait_for_timeout(600)
            seen = (
                page.url,
                await page.evaluate("()=>window.__panel.isOpen()"),
                await page.evaluate(
                    "()=>(window.__store.read().state.panelDescriptor||{}).title||''"),
                raised,
                await page.evaluate("()=>window.__navEchec === true"),
                notes,
            )
            await context.close()
            return seen

        url, is_open, title, raised, failed, notes = await cold("?panel=follows")
        check("a panel value that is not kind:subject opens nothing",
              not is_open and "panel=" not in url and not raised and not failed,
              f"{url} · title={title!r} · {raised} · __navEchec={failed} · {notes}")

        url, is_open, title, raised, failed, notes = await cold("?panel=nobody:Silo")
        check("a panel kind the table does not carry opens nothing",
              not is_open and "panel=" not in url and not raised and not failed,
              f"{url} · title={title!r} · {raised} · __navEchec={failed} · {notes}")

        # The one that fabricated a medium: the producer's synthesised fallback
        # was reachable FROM AN ADDRESS, so any title at all opened a panel
        # describing a series this library has never heard of.
        unknown = "Ceci N'Existe Pas"  # french-ok: a title no source holds
        url, is_open, title, raised, failed, notes = await cold(
            "?panel=follow:" + unknown.replace(" ", "%20").replace("'", "%27"))
        check("a subject no source holds opens nothing, and names nothing",
              not is_open and "panel=" not in url and title != unknown
              and not raised and not failed,
              f"{url} · title={title!r} · {raised} · __navEchec={failed} · {notes}")

        # AND « HELD » IS EXACT MEMBERSHIP, which the value above cannot show:
        # it misses both of the ways a title used to be accepted without being
        # in any of the sources the opener matches. The media-sheet lookup was
        # once consulted here, and it is deliberately forgiving — it answers on
        # a prefix of more than six characters, and, reading a plain object by
        # bracket, it answers for every name `Object.prototype` carries. Each
        # of the four below is refused by exact membership and by nothing else.
        #
        # AND WHAT A SUBJECT THAT GOT THROUGH LOOKS LIKE IS NOT ALWAYS AN OPEN
        # PANEL. `constructor` reaches an opener that chokes on it before it
        # can draw anything, so the panel stays closed and the parameter comes
        # off the address exactly as a refusal would leave them — every visible
        # conjunct green over the defect the hold is named for. The engine's
        # navigation-failure flag is what separates the two, so it is read here
        # for all of them; the console line the same catch writes is quoted as
        # evidence and held by nothing, because a reworded line would otherwise
        # take the hold with it.
        for subject, wanted in (
            ("American", "a subject resolved only by a sheet's prefix opens nothing"),
            ("constructor",
             "a subject resolved only through Object.prototype opens nothing"),
            # A SHEET NOBODY HOLDS. « Silo (2023) » stood here — a sheet key whose
            # medium was followed as « Silo » and held nowhere under that key —
            # until B-688 made every owned sheet a library row: « Silo (2023) » is
            # now HELD, and its panel opens by right. No sheet key of the seed is
            # followed under another title without being held, so the subject is
            # a sheet the sheet lookup answers and no source holds.
            ("Grimsburg",
             "a sheet key no source holds opens nothing"),
            ("silo", "a subject that differs from a followed title by case opens nothing"),
        ):
            url, is_open, title, raised, failed, notes = await cold(
                "?panel=follow:" + subject.replace(" ", "%20"))
            check(wanted,
                  not is_open and "panel=" not in url and title != subject
                  and not raised and not failed,
                  f"{url} · title={title!r} · {raised} · __navEchec={failed} · {notes}")

        # THE GUARD IS NOT THE PANEL'S TO SPEND. Reopened cold, the panel used
        # to push its layer entry BEFORE the boot wrote the exit guard, so the
        # guard's marker landed on the panel's own entry: closing the panel
        # spent it, `panel=` never left the address, and the « one more back to
        # leave » warning could not arm at all. One Back closes the panel and
        # nothing else; the SECOND reaches the guard.
        ctx5 = await b.new_context(**PHONE)
        pg5 = await ctx5.new_page()
        walk_errors = []
        pg5.on("pageerror", lambda e: walk_errors.append(str(e)))
        await pg5.goto(PROTOTYPE + f"acquisition?panel=follow:{follow_key}",
                       wait_until="load")
        await pg5.evaluate("()=>window.__loadingDone?.()")
        await pg5.wait_for_timeout(600)
        check("a valid subject reopens the panel it names",
              await pg5.evaluate("()=>window.__panel.isOpen()")
              and await pg5.evaluate(
                  "()=>(window.__store.read().state.panelDescriptor||{}).title") == "Silo",
              pg5.url)
        await pg5.go_back()
        await pg5.wait_for_timeout(450)
        check("the first Back closes it and spends no guard",
              not await pg5.evaluate("()=>window.__panel.isOpen()")
              and "panel=" not in pg5.url
              and pg5.url.endswith("/acquisition")
              and not await pg5.evaluate("()=>window.armedExit"),
              f"{pg5.url} · armedExit={await pg5.evaluate('()=>window.armedExit')}")

        # AND HISTORY GOES BOTH WAYS. The Back leaves the panel's entry AHEAD,
        # and stepping forward onto it used to land on an address naming a
        # panel with nothing open — invariant 1 broken in the one direction
        # nothing walked, and a reload at that address brought back what the
        # gesture had not. The entry names the panel, so the panel comes back.
        await pg5.go_forward()
        await pg5.wait_for_timeout(500)
        check("a Forward onto the panel's own entry opens it again",
              await pg5.evaluate("()=>window.__panel.isOpen()")
              and await pg5.evaluate(
                  "()=>(window.__store.read().state.panelDescriptor||{}).title")
              == FOLLOW_TITLE
              and "panel=" in pg5.url,
              f"{pg5.url} · panel={await pg5.evaluate('()=>window.__panel.isOpen()')}")
        await pg5.go_back()
        await pg5.wait_for_timeout(500)
        check("and the Back after it closes the panel and takes its address off",
              not await pg5.evaluate("()=>window.__panel.isOpen()")
              and "panel=" not in pg5.url
              and pg5.url.endswith("/acquisition"),
              f"{pg5.url} · panel={await pg5.evaluate('()=>window.__panel.isOpen()')}")
        check("no JS error walking the panel's entry forward and back",
              not walk_errors, str(walk_errors))

        await pg5.go_back()
        await pg5.wait_for_timeout(450)
        check("and the second Back is the one that reaches the guard",
              bool(await pg5.evaluate("()=>window.armedExit")),
              f"{pg5.url} · armedExit={await pg5.evaluate('()=>window.armedExit')}")
        await ctx5.close()

        # AND A LAYER ENTRY CAN BE BURIED, which is the case the two walks above
        # cannot show: both stand on the panel's entry with the panel's own page
        # underneath. A tab tap made while a panel is up closes the panel
        # WITHOUT popping, then records the new page ON TOP of the panel's
        # entry. The tap is DRIVEN, not touched, and that is the honest reading
        # of what this walk proves: hit-tested at the design's own viewport,
        # every layer kind covers the centre of every tab button, so no finger
        # reaches a tab over a layer. `node.click()` does, and so will any
        # future surface that offers a page switch over one — which is the
        # shape the engine's step-over branch exists for. Backing over that
        # page lands on a layer entry whose panel closed long ago, on a page it
        # was never opened over: reopening it there raises the panel over the
        # wrong frame and settles an address naming the page underneath. It is
        # stepped over instead, and the arrival beneath is what one lands on.
        ctx10 = await b.new_context(**PHONE)
        pg10 = await ctx10.new_page()
        buried_errors = []
        pg10.on("pageerror", lambda e: buried_errors.append(str(e)))
        await pg10.goto(PROTOTYPE + "acquisition", wait_until="load")
        await pg10.evaluate("()=>window.__loadingDone?.()")
        await pg10.wait_for_timeout(600)
        await pg10.evaluate(f"()=>window.__panel.produce('media', {FOLLOW_TITLE!r})")
        await pg10.wait_for_timeout(500)
        # The tab the tap goes to is read off the BAR, never written down: which
        # pages are tabs is the bar's own decision, and a constant here would
        # hold a walk nobody can take the day one of them leaves it.
        buried_tab = await pg10.evaluate(
            f"()=>{{const b=Array.from(document.querySelectorAll('#nav button[data-page]'))"
            f".map(e=>e.dataset.page).filter(p=>p!=={BURIED_FROM!r});return b[0]||''}}")
        check("the bar offers a second tab to leave the panel's page by",
              bool(buried_tab), f"tab={buried_tab!r}")
        await pg10.evaluate(
            "(tab)=>document.querySelector(`#nav button[data-page=\"${tab}\"]`).click()",
            buried_tab)
        await pg10.wait_for_timeout(600)
        check("a tab tap over an open panel leaves the panel's entry buried",
              await pg10.evaluate("()=>window.__store.read().state.page") == buried_tab
              and not await pg10.evaluate("()=>window.__panel.isOpen()"),
              f"{pg10.url} · page="
              f"{await pg10.evaluate('()=>window.__store.read().state.page')}")
        await pg10.go_back()
        await pg10.wait_for_timeout(700)
        check("one Back steps over the buried entry onto the arrival beneath",
              await pg10.evaluate("()=>window.__store.read().state.page") == BURIED_FROM
              and not await pg10.evaluate("()=>window.__panel.isOpen()")
              and "panel=" not in pg10.url
              and pg10.url.endswith("/acquisition"),
              f"{pg10.url} · page="
              f"{await pg10.evaluate('()=>window.__store.read().state.page')}"
              f" · panel={await pg10.evaluate('()=>window.__panel.isOpen()')}")
        check("no JS error stepping over a buried layer entry",
              not buried_errors, str(buried_errors))
        await pg10.go_back()
        await pg10.wait_for_timeout(700)
        check("and the Back after that reaches the guard",
              bool(await pg10.evaluate("()=>window.armedExit")),
              f"{pg10.url} · armedExit={await pg10.evaluate('()=>window.armedExit')}")
        await ctx10.close()

        # AND THE SAME TAP TOWARDS THE ENTRY PAGE, which is the direction the
        # walk above cannot take: it leaves the entry page, and coming BACK to
        # it is the one page switch that steps onto the floor instead of
        # writing. A layer's entry is on top at that moment — the driven tap
        # closes the panel without popping — so stepping back would land on the
        # page being left, with the destination drawn over it. The destination
        # takes the layer's entry instead, and what is held is the outcome: the
        # entry page, its own address, no panel, and a Back that still has the
        # floor to find rather than the document to leave.
        ctx11 = await b.new_context(**PHONE)
        pg11 = await ctx11.new_page()
        towards_errors = []
        pg11.on("pageerror", lambda e: towards_errors.append(str(e)))
        await pg11.goto(PROTOTYPE + "maintenance", wait_until="load")
        await pg11.evaluate("()=>window.__loadingDone?.()")
        await pg11.wait_for_timeout(600)
        # A topic first: the actions are drawn inside one, so a page opened at
        # its root offers none and the walk would measure an empty selector.
        await pg11.evaluate(
            "()=>{const node = document.querySelector('[data-maintopic]');"
            " if (node) node.click();}")
        await pg11.wait_for_timeout(500)
        action = await pg11.evaluate(
            "()=>{const node = document.querySelector('[data-maintact]');"
            " if (!node) return ''; node.click(); return node.dataset.maintact;}")
        await pg11.wait_for_timeout(500)
        check("a maintenance action opens its panel over a page that is not the entry one",
              bool(action) and await pg11.evaluate("()=>window.__panel.isOpen()"),
              f"action={action!r} · {pg11.url}")
        await pg11.evaluate(
            f"()=>document.querySelector('#nav button[data-page=\"{BURIED_FROM}\"]').click()")
        await pg11.wait_for_timeout(700)
        check("a tab tap towards the entry page over an open panel lands on the entry page",
              await pg11.evaluate("()=>window.__store.read().state.page") == BURIED_FROM
              and not await pg11.evaluate("()=>window.__panel.isOpen()")
              and pg11.url.endswith("/acquisition"),
              f"{pg11.url} · page="
              f"{await pg11.evaluate('()=>window.__store.read().state.page')}"
              f" · panel={await pg11.evaluate('()=>window.__panel.isOpen()')}")
        await pg11.go_back()
        await pg11.wait_for_timeout(700)
        check("and the Back after it is still inside the application",
              pg11.url.startswith(PROTOTYPE), pg11.url)
        check("no JS error tapping the entry page's tab over a panel",
              not towards_errors, str(towards_errors))
        await ctx11.close()

        # AND THE PARAMETER IS RECOGNISED BY ITS NAME, not by the letters it
        # happens to be spelled with. A query name may be percent-encoded —
        # `%70anel` IS `panel` — and `URLSearchParams` decodes, so the reader
        # that opens the panel has always seen it. The reader that takes it
        # back off the arrival address compared raw text, so the panel reopened
        # AND its parameter survived the strip: the entry the first Back lands
        # on still named a panel, and a reload there brought back what the
        # gesture had just closed.
        ctx9 = await b.new_context(**PHONE)
        pg9 = await ctx9.new_page()
        encoded_errors = []
        pg9.on("pageerror", lambda e: encoded_errors.append(str(e)))
        await pg9.goto(PROTOTYPE + f"acquisition?%70anel=follow:{follow_key}",
                       wait_until="load")
        await pg9.evaluate("()=>window.__loadingDone?.()")
        await pg9.wait_for_timeout(600)
        check("a percent-encoded panel parameter reopens the panel it names",
              await pg9.evaluate("()=>window.__panel.isOpen()")
              and await pg9.evaluate(
                  "()=>(window.__store.read().state.panelDescriptor||{}).title")
              == FOLLOW_TITLE,
              f"{pg9.url} · panel={await pg9.evaluate('()=>window.__panel.isOpen()')}")
        await pg9.go_back()
        await pg9.wait_for_timeout(500)
        check("and one Back takes it off the address, however it was spelled",
              not await pg9.evaluate("()=>window.__panel.isOpen()")
              and "panel=" not in pg9.url.lower()
              and "%70anel=" not in pg9.url.lower()
              and pg9.url.endswith("/acquisition"),
              pg9.url)
        check("no JS error on a percent-encoded panel parameter",
              not encoded_errors, str(encoded_errors))
        await ctx9.close()

        # A PANEL OVER A SCREEN HANGS OFF THE SCREEN'S OWN PATH. The panel's
        # address used to be composed from the page UNDERNEATH, which under a
        # screen is the home page — so opening a panel over the media sheet
        # pushed the home page's path, the route stopped matching, and the
        # screen the operator had linked to unmounted behind the panel. Both
        # doors are read: the address, and the in-app open.
        # DERIVED from the running application, never written down: the media
        # sheet's address is keyed on a provider id, and a constant nothing
        # verifies against its source rots the day the fixture moves.
        ctx_ids = await b.new_context(**PHONE)
        pg_ids = await ctx_ids.new_page()
        await pg_ids.goto(PROTOTYPE, wait_until="load")
        await pg_ids.evaluate("()=>window.__loadingDone?.()")
        await pg_ids.wait_for_timeout(300)
        ids = await pg_ids.evaluate(f"()=>window.__addressOf({SHEET_TITLE!r})")
        await ctx_ids.close()
        check("the media sheet's own address ids are resolvable",
              bool(ids and ids.get("provider") and ids.get("id")), str(ids))
        screen_path = f"/media/{(ids or {}).get('provider')}/{(ids or {}).get('id')}"

        ctx6 = await b.new_context(**PHONE)
        pg6 = await ctx6.new_page()
        screen_errors = []
        pg6.on("pageerror", lambda e: screen_errors.append(str(e)))
        await pg6.goto(PROTOTYPE.rstrip("/") + screen_path + f"?panel=follow:{follow_key}",
                       wait_until="load")
        await pg6.evaluate("()=>window.__loadingDone?.()")
        await pg6.wait_for_timeout(650)
        check("a cold panel over a screen leaves the screen standing",
              await pg6.evaluate("()=>window.__panel.isOpen()")
              and await pg6.evaluate(
                  SCREEN_UP),
              f"{pg6.url} · panel={await pg6.evaluate('()=>window.__panel.isOpen()')}")
        check("and its address is the screen's path, with the panel in the query",
              screen_path in pg6.url and "panel=" in pg6.url, pg6.url)
        await pg6.go_back()
        await pg6.wait_for_timeout(500)
        check("one Back closes the panel and the screen is still there",
              not await pg6.evaluate("()=>window.__panel.isOpen()")
              and await pg6.evaluate(
                  SCREEN_UP)
              and pg6.url.endswith(screen_path),
              f"{pg6.url} · panel={await pg6.evaluate('()=>window.__panel.isOpen()')}")
        check("no JS error opening a panel over a screen cold",
              not screen_errors, str(screen_errors))
        await ctx6.close()

        # The same mechanism, through the door inside the application: the
        # sheet is opened by a verb, not by an address, and the panel opened
        # over it must leave it exactly as it found it.
        ctx7 = await b.new_context(**PHONE)
        pg7 = await ctx7.new_page()
        await pg7.goto(PROTOTYPE, wait_until="load")
        await pg7.evaluate("()=>window.__loadingDone?.()")
        await pg7.wait_for_timeout(300)
        await pg7.evaluate(f"()=>window.__screens.mediaSheet({SHEET_TITLE!r}, window.__carriedFor({SHEET_TITLE!r}) ?? undefined)")
        await pg7.wait_for_timeout(500)
        await pg7.evaluate(f"()=>window.__panel.produce('media', {FOLLOW_TITLE!r})")
        await pg7.wait_for_timeout(500)
        check("a panel opened in-app over a screen leaves the screen standing",
              await pg7.evaluate("()=>window.__panel.isOpen()")
              and await pg7.evaluate(
                  SCREEN_UP)
              and screen_path in pg7.url and "panel=" in pg7.url,
              f"{pg7.url} · panel={await pg7.evaluate('()=>window.__panel.isOpen()')}")
        await ctx7.close()

        # AND NEVER OVER AN ADDRESS NOBODY SERVES. The not-found page is not a
        # state anyone links to, so a panel asked for over it is asked for over
        # nothing: it is declined like any other value the interface cannot
        # honour, and the parameter comes off the address.
        ctx8 = await b.new_context(**PHONE)
        pg8 = await ctx8.new_page()
        await pg8.goto(PROTOTYPE + f"nimportequoi?panel=follow:{follow_key}",
                       wait_until="load")
        await pg8.evaluate("()=>window.__loadingDone?.()")
        await pg8.wait_for_timeout(650)
        check("a panel over an address nobody serves opens nothing",
              not await pg8.evaluate("()=>window.__panel.isOpen()")
              and "panel=" not in pg8.url
              and pg8.url.endswith("/nimportequoi"),
              f"{pg8.url} · panel={await pg8.evaluate('()=>window.__panel.isOpen()')}")
        await ctx8.close()

        # A menu has no subject, so it is tier 3: no address, Back still shuts
        # it. Reading the OTHER side of the same rule is what stops « every
        # layer writes an address » passing as « the tiers are applied ».
        ctx4 = await b.new_context(**PHONE)
        pg4 = await ctx4.new_page()
        await pg4.goto(PROTOTYPE, wait_until="load")
        await pg4.evaluate("()=>window.__loadingDone?.()")
        await pg4.wait_for_timeout(300)
        before = pg4.url
        await pg4.evaluate('()=>window.__panel.produce("account")')
        await pg4.wait_for_timeout(400)
        check("a transient layer writes NO address",
              pg4.url == before and await pg4.evaluate("()=>window.__panel.isOpen()"),
              f"{before} -> {pg4.url}")
        await pg4.go_back()
        await pg4.wait_for_timeout(400)
        check("and Back still closes it",
              not await pg4.evaluate("()=>window.__panel.isOpen()"), pg4.url)
        await ctx4.close()

        # ── the acquisition panels' acts that answer on the tap ────────────
        # Four acts no rule held by name: a followed medium's primary act, an
        # incomplete series' completion, the watch's run and the discover
        # surface's TMDB connection. Each is read by what the act LEAVES — the
        # panel shut, the page it lands on, the sentence it says — after its
        # delay, never by timing the delay itself.
        acquisition_context, acquisition_page = await open_page(b)
        acquisition_page.on("pageerror", lambda e: errors.append(str(e)))
        said = "()=>(document.querySelector('#toast')||{}).textContent || ''"
        panel_open = "()=>window.__panel.isOpen()"
        await acquisition_page.evaluate("()=>window.__go('acq-now-loaded')")
        await acquisition_page.wait_for_timeout(400)
        found = await acquisition_page.evaluate("""async ()=>{
          const found = {primary: null};
          for (const follow of (window.__followActions?.all() || [])) {
            window.__panel.produce('media', follow.title);
            await new Promise((resolve) => setTimeout(resolve, 200));
            const primary = document.querySelector('#sheet [data-sheetprim]');
            if (primary && found.primary === null) found.primary = primary.getAttribute('data-sheetprim');
            if (found.primary !== null) break;
          }
          window.__panel.close();
          return found;}""")
        await acquisition_page.wait_for_timeout(400)
        # An incomplete series is read from the named state that opens one: the
        # follows list carries no incomplete series in this scenario.
        await acquisition_page.evaluate("()=>window.__go('followsheet-gaps')")
        await acquisition_page.wait_for_timeout(500)
        # NOBODY FOLLOWS IT: the panel leads with the follow, which is what searches for its missing episodes.
        found["complete"] = await acquisition_page.evaluate(
            """()=>{const one = document.querySelector('#sheet [data-follow]');
                    return one ? one.getAttribute('data-follow') : null;}""")

        if check("a followed medium's panel offers its primary act",
                 found["primary"] is not None, str(found)):
            title, status = found["primary"].split("|", 1)
            await acquisition_page.evaluate("(t)=>window.__panel.produce('media', t)", title)
            await acquisition_page.wait_for_timeout(520)
            await acquisition_page.click("#sheet [data-sheetprim]")
            await acquisition_page.wait_for_timeout(700)
            closed = not await acquisition_page.evaluate(panel_open)
            message = await acquisition_page.evaluate(said)
            # RE-AIMED OUT LOUD: a search is queued like the grab (O-6 B) — the
            # act sends the follow's search and says it is « en file », with no
            # result (R237 holds the call, the answer and the read afterwards).
            expected = "récupéré" if status == "to_grab" else "en file"
            check("and its tap closes the panel and acts — the take recorded or the search said",
                  closed and expected in message,
                  f"{found['primary']}: closed={closed} said={message!r}")

        if check("an incomplete series nobody follows is offered « Suivre » on its panel",
                 found["complete"] is not None, str(found)):
            # OPENED AGAIN: the primary act above closed the panel it was read on.
            await acquisition_page.evaluate("()=>window.__go('followsheet-gaps')")
            await acquisition_page.wait_for_timeout(500)
            await acquisition_page.click("#sheet [data-follow]")
            await acquisition_page.wait_for_timeout(700)
            closed = not await acquisition_page.evaluate(panel_open)
            message = await acquisition_page.evaluate(said)
            follows = await acquisition_page.evaluate("()=>(window.__followActions?.all() || []).map((one) => one.title)")
            check("and its tap follows it, closes the panel and says so",
                  closed and found["complete"] in follows and found["complete"] in message,
                  f"{found['complete']}: closed={closed} said={message!r} follows={follows}")
            # FOLLOWED NOW, it offers « Compléter », which searches it.
            await acquisition_page.wait_for_timeout(400)
            await acquisition_page.evaluate("(t)=>window.__panel.produce('media', t)", found["complete"])
            await acquisition_page.wait_for_timeout(400)
            await acquisition_page.click("#sheet [data-complete]")
            await acquisition_page.wait_for_timeout(600)
            landed = await acquisition_page.evaluate(
                "()=>{const state = window.__store.read().state; return [state.page, state.acqTab];}")
            closed = not await acquisition_page.evaluate(panel_open)
            message = await acquisition_page.evaluate(said)
            check("and its tap lands on « Maintenant », closes the panel and says the search",
                  landed == ["acq", "now"] and closed and "en file" in message,
                  f"{found['complete']}: {landed} closed={closed} said={message!r}")

        await acquisition_page.evaluate("()=>window.__go('acq-now-loaded')")
        await acquisition_page.wait_for_timeout(400)
        await acquisition_page.click("[data-more]")
        await acquisition_page.wait_for_timeout(400)
        # RE-AIMED: the panel's button said a sentence and asked for nothing
        # (« Vérification lancée — 12 suivis balayés… », figures nobody measured); it
        # emits `data-watch-now` now, the levers' own verb, so what is held is
        # that the tap ASKS the server for a veille.
        if check("the watch's panel offers its run",
                 await acquisition_page.query_selector("#sheet [data-watch-now]") is not None):
            await acquisition_page.click("#sheet [data-watch-now]")
            await acquisition_page.wait_for_timeout(600)
            asked = await acquisition_page.evaluate(
                """()=>(window.__mocks?.answered?.() || [])
                  .filter((call) => call.operationId === "runDetection").map((call) => call.status)""")
            check("and its tap asks the server for a veille, and is answered",
                  asked == [202], f"runDetection answered {asked}")
            # DOIT-4: the answer is visible where the tap landed — the sheet
            # draws no run, so the verb's own message is what a person sees.
            message = await acquisition_page.evaluate(said)
            check("and the veille's answer is SAID on the sheet's surface",
                  bool(WATCH_LAUNCHED) and WATCH_LAUNCHED in message,
                  f"said {message!r}, expected {WATCH_LAUNCHED!r}")

        await acquisition_page.evaluate("()=>window.__go('discover-degraded')")
        await acquisition_page.wait_for_timeout(500)
        if check("the discover surface without TMDB offers the connection",
                 await acquisition_page.query_selector("[data-tmdb]") is not None):
            await acquisition_page.click("[data-tmdb]")
            await acquisition_page.wait_for_timeout(600)
            after = await acquisition_page.evaluate(
                """()=>({connected: window.__store.read().state.tmdb,
                        error: !!document.querySelector('[data-part="surface-error"]')})""")
            message = await acquisition_page.evaluate(said)
            check("and its tap connects TMDB and the surface leaves its error",
                  after["connected"] is True and not after["error"] and "TMDB connecté" in message,
                  f"{after} said={message!r}")
        await acquisition_context.close()

        check("no JS error", not errors, str(errors))
        await b.close()

    _journal.summary()


if __name__ == "__main__":
    asyncio.run(main())
